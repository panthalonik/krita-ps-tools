/*
 *  Camera Raw Filter on the GPU: the compute kernels.
 *
 *  One source, two compilers. ps_cameraraw_d3d11.h turns every kernel into
 *  text (the # operator) and compiles it as a Direct3D 11 compute shader
 *  (HLSL, cs_5_0); tests/cameraraw_gpu_test.cpp compiles the very same code
 *  as C++ and runs it on the CPU, so the whole GPU pipeline can be checked
 *  against ps::cr::process() anywhere, without a GPU.
 *
 *  Rules for the code below (it has to be valid HLSL and valid C++):
 *  - no preprocessor lines inside the macros, no string or char literals;
 *  - float / int / uint / bool only, float literals with the f suffix;
 *  - functions start with FN, out / inout parameters use OUTF / OUTI / INOUTF;
 *  - no variable may be named like an HLSL keyword or intrinsic (out, in,
 *    line, point, sample, linear, precise, shared, round, step, sign, ...);
 *  - a for loop's variable is not declared again later in the same function
 *    (HLSL lets it leak out of the loop).
 *
 *  Kernels: one thread per pixel of the current plane size W x H (PSI(0),
 *  PSI(1)). Planes are float buffers B0..B7 bound per dispatch, PSI(k) /
 *  PSF(k) the integer / float parameters.
 *
 *  Included several times with different macros: no include guard.
 *
 *  SPDX-License-Identifier: GPL-2.0-or-later
 */

PS_GPU_COMMON(

static const float gPi = 3.14159265358979f;
// OKLab hue angles (degrees) of the Color Mixer colours (as mixerHues())
static const float gHues[8] = {29.2f, 55.0f, 109.8f, 142.5f, 194.8f, 264.1f, 300.0f, 328.4f};

FN float gClamp(float v, float lo, float hi) { return v < lo ? lo : (v > hi ? hi : v); }

FN float gSmooth(float e0, float e1, float x)
{
    if (e1 <= e0) return x < e0 ? 0.0f : 1.0f;
    const float t = gClamp((x - e0) / (e1 - e0), 0.0f, 1.0f);
    return t * t * (3.0f - 2.0f * t);
}

FN float gDecode(float v)
{
    if (v <= 0.04045f) return v / 12.92f;
    return pow((v + 0.055f) / 1.055f, 2.4f);
}

FN float gEncode(float v)
{
    if (v <= 0.0031308f) return v * 12.92f;
    return 1.055f * pow(v, 1.0f / 2.4f) - 0.055f;
}

FN float gLuma(float r, float g, float b) { return 0.2126f * r + 0.7152f * g + 0.0722f * b; }

FN float gCbrt(float x)
{
    if (x == 0.0f || !isfinite(x)) return x;
    const float ax = abs(x);
    uint bits = asuint(ax);
    bits = bits / 3u + 709921077u;
    float y = asfloat(bits);
    y = y - (y * y * y - ax) / (3.0f * y * y);
    y = y - (y * y * y - ax) / (3.0f * y * y);
    return x < 0.0f ? -y : y;
}

FN void gToLab(float r, float g, float b, OUTF L, OUTF A, OUTF Bb)
{
    const float l = gCbrt(0.4122214708f * r + 0.5363325363f * g + 0.0514459929f * b);
    const float m = gCbrt(0.2119034982f * r + 0.6806995451f * g + 0.1073969566f * b);
    const float s = gCbrt(0.0883024619f * r + 0.2817188376f * g + 0.6299787005f * b);
    L = 0.2104542553f * l + 0.7936177850f * m - 0.0040720468f * s;
    A = 1.9779984951f * l - 2.4285922050f * m + 0.4505937099f * s;
    Bb = 0.0259040371f * l + 0.7827717662f * m - 0.8086757660f * s;
}

FN void gFromLab(float L, float A, float Bb, OUTF r, OUTF g, OUTF b)
{
    const float l1 = L + 0.3963377774f * A + 0.2158037573f * Bb;
    const float m1 = L - 0.1055613458f * A - 0.0638541728f * Bb;
    const float s1 = L - 0.0894841775f * A - 1.2914855480f * Bb;
    const float l = l1 * l1 * l1, m = m1 * m1 * m1, s = s1 * s1 * s1;
    r = 4.0767416621f * l - 3.3077115913f * m + 0.2309699292f * s;
    g = -1.2684380046f * l + 2.6097574011f * m - 0.3413193965f * s;
    b = -0.0041960863f * l - 0.7034186147f * m + 1.7076147010f * s;
}

// ---- grain (hash2 / hashUnit / valueNoise)
FN uint gHash(int x, int y, uint seed)
{
    uint h = uint(x) * 0x8da6b343u ^ uint(y) * 0xd8163841u ^ seed * 0xcb1ab31fu;
    h ^= h >> 13;
    h *= 0x5bd1e995u;
    h ^= h >> 15;
    return h;
}

FN float gHashUnit(int x, int y, uint seed)
{
    return float(gHash(x, y, seed) & 0xffffffu) / 16777215.0f * 2.0f - 1.0f;
}

FN float gNoise(float x, float y, float cell, uint seed)
{
    const float fx = x / cell, fy = y / cell;
    const int ix = int(floor(fx)), iy = int(floor(fy));
    float tx = fx - float(ix), ty = fy - float(iy);
    tx = tx * tx * (3.0f - 2.0f * tx);
    ty = ty * ty * (3.0f - 2.0f * ty);
    const float a = gHashUnit(ix, iy, seed), b = gHashUnit(ix + 1, iy, seed);
    const float c = gHashUnit(ix, iy + 1, seed), d = gHashUnit(ix + 1, iy + 1, seed);
    return (a + (b - a) * tx) + ((c + (d - c) * tx) - (a + (b - a) * tx)) * ty;
}

// ---- tone curve: B3 holds the three 4096 entry curves (red, green, blue)
FN float gLutAt(int off, float x)
{
    const int N = 4096;
    if (x <= 0.0f) return B3[off] + x * (B3[off + 1] - B3[off]) * float(N - 1);
    if (x >= 1.0f) return B3[off + N - 1] + (x - 1.0f) * (B3[off + N - 1] - B3[off + N - 2]) * float(N - 1);
    const float f = x * float(N - 1);
    const int j = min(N - 2, int(f));
    const float t = f - float(j);
    return B3[off + j] + (B3[off + j + 1] - B3[off + j]) * t;
}

// ---- colour: PSF(0) bw, 1 vibrance, 2 saturation, 3 cgBlending, 4 cgBalance,
// 5 mixer on, 6 grading on, 7 any B&W mix, 8.. mixHue[8], 16.. mixSat[8],
// 24.. mixLum[8], 32.. cgSat[4], 36.. cgLum[4], 40.. / 44.. cg hue direction a / b
FN void gMixerWeights(float h, OUTI i0, OUTI i1, OUTF w0, OUTF w1)
{
    i0 = 7;
    i1 = 0;
    for (int k = 0; k < 8; k++) {
        const int j = (k + 1) % 8;
        const float a = gHues[k], b = j != 0 ? gHues[j] : gHues[j] + 360.0f;
        float hh = h;
        if (k == 7 && hh < gHues[0]) hh += 360.0f;
        if (hh >= a && hh < b) {
            i0 = k;
            i1 = j;
            break;
        }
    }
    const float ha = gHues[i0], hb = i1 != 0 ? gHues[i1] : gHues[i1] + 360.0f;
    float h2 = h;
    if (i0 == 7 && h2 < gHues[0]) h2 += 360.0f;
    const float t = gClamp((h2 - ha) / max(1e-3f, hb - ha), 0.0f, 1.0f);
    w0 = 1.0f - t;
    w1 = t;
}

FN void gGrade(INOUTF L, INOUTF A, INOUTF Bb)
{
    if (PSF(6) == 0.0f) return;
    const float blend = gClamp(PSF(3) / 100.0f, 0.0f, 1.0f);
    const float bal = gClamp(PSF(4) / 100.0f, -1.0f, 1.0f);
    const float width = 0.08f + 0.55f * blend;
    const float m1 = 0.36f - 0.14f * bal, m2 = 0.70f - 0.14f * bal;
    const float Lc = gClamp(L, 0.0f, 1.0f);
    const float ws = 1.0f - gSmooth(m1 - width * 0.5f, m1 + width * 0.5f, Lc);
    const float wh = gSmooth(m2 - width * 0.5f, m2 + width * 0.5f, Lc);
    const float wm = gClamp(1.0f - ws - wh, 0.0f, 1.0f);
    for (int z = 0; z < 4; z++) {
        const float wz = z == 0 ? ws : (z == 1 ? wm : (z == 2 ? wh : 1.0f));
        if (wz <= 0.0f) continue;
        const float sat = PSF(32 + z), lum = PSF(36 + z);
        if (sat != 0.0f) {
            const float k = gClamp(sat / 100.0f, 0.0f, 1.0f) * 0.07f * wz;
            A += PSF(40 + z) * k;
            Bb += PSF(44 + z) * k;
        }
        if (lum != 0.0f) L += gClamp(lum / 100.0f, -1.0f, 1.0f) * 0.16f * wz;
    }
}

FN void gColor(INOUTF L, INOUTF A, INOUTF Bb)
{
    float C = sqrt(A * A + Bb * Bb);
    if (PSF(0) != 0.0f) {
        // Black & White: the B&W Mix sets how light each colour turns
        if (PSF(7) != 0.0f && C > 1e-4f) {
            float hb = atan2(Bb, A) * (180.0f / gPi);
            if (hb < 0.0f) hb += 360.0f;
            int j0 = 0, j1 = 0;
            float v0 = 0.0f, v1 = 0.0f;
            gMixerWeights(hb, j0, j1, v0, v1);
            const float lumB = (v0 * PSF(24 + j0) + v1 * PSF(24 + j1)) / 100.0f;
            const float chromaB = gClamp(C / 0.10f, 0.0f, 1.0f);
            L += lumB * 0.35f * chromaB * (lumB > 0.0f ? (1.0f - L) : L) * 1.6f;
        }
        A = 0.0f;
        Bb = 0.0f;
        gGrade(L, A, Bb);
        return;
    }
    const bool mixerOn = PSF(5) != 0.0f;
    const float vib = PSF(1), sat = PSF(2);
    if (!mixerOn && vib == 0.0f && sat != 0.0f) {
        const float k = max(0.0f, 1.0f + gClamp(sat / 100.0f, -1.0f, 1.0f));
        A *= k;
        Bb *= k;
        C *= k;
    }
    float h = 0.0f;
    if (mixerOn || vib != 0.0f) {
        h = atan2(Bb, A) * (180.0f / gPi);
        if (h < 0.0f) h += 360.0f;
    }
    bool changed = false;
    bool hueMoved = false;
    const float C0 = C;
    if (mixerOn && C > 1e-4f) {
        int i0 = 0, i1 = 0;
        float w0 = 0.0f, w1 = 0.0f;
        gMixerWeights(h, i0, i1, w0, w1);
        const float hueShift = (w0 * PSF(8 + i0) + w1 * PSF(8 + i1)) / 100.0f;
        const float satShift = (w0 * PSF(16 + i0) + w1 * PSF(16 + i1)) / 100.0f;
        const float lumShift = (w0 * PSF(24 + i0) + w1 * PSF(24 + i1)) / 100.0f;
        const float chroma = gClamp(C / 0.12f, 0.0f, 1.0f);
        h += hueShift * 30.0f * chroma;
        if (hueShift != 0.0f) hueMoved = true;
        C *= max(0.0f, 1.0f + satShift * (satShift > 0.0f ? 0.9f : 1.0f));
        L += lumShift * 0.22f * chroma * (lumShift > 0.0f ? (1.0f - L) : L) * 1.6f;
        changed = true;
    }
    if (sat != 0.0f && (mixerOn || vib != 0.0f)) {
        C *= max(0.0f, 1.0f + gClamp(sat / 100.0f, -1.0f, 1.0f));
        changed = true;
    }
    if (vib != 0.0f) {
        const float v = gClamp(vib / 100.0f, -1.0f, 1.0f);
        const float low = 1.0f - gClamp(C / 0.28f, 0.0f, 1.0f);
        float dh = abs(h - 55.0f);
        if (dh > 180.0f) dh = 360.0f - dh;
        const float skin = v > 0.0f ? 1.0f - 0.55f * (1.0f - gSmooth(0.0f, 35.0f, dh)) : 1.0f;
        C *= max(0.0f, 1.0f + v * (v > 0.0f ? 1.4f : 0.9f) * low * low * skin);
        changed = true;
    }
    if (changed && hueMoved) {
        const float hr = h * (gPi / 180.0f);
        A = C * cos(hr);
        Bb = C * sin(hr);
    } else if (changed) {
        const float k2 = C0 > 0.0f ? C / C0 : 0.0f;
        A *= k2;
        Bb *= k2;
    }
    gGrade(L, A, Bb);
}

)

// ------------------------------------------------------------ plumbing
// B1 = clamp(B0, 0, 1): the opacity weights of the means
PS_GPU_KERNEL(k_weight, {
    PS_PIXEL
    B1[i] = gClamp(B0[i], 0.0f, 1.0f);
})

// B2 = B0 * B1
PS_GPU_KERNEL(k_mul, {
    PS_PIXEL
    B2[i] = B0[i] * B1[i];
})

// B1 = B0 * B0
PS_GPU_KERNEL(k_sq, {
    PS_PIXEL
    B1[i] = B0[i] * B0[i];
})

// B1 = B0 cut out of a plane PSI(2) wide at PSI(3), PSI(4)
PS_GPU_KERNEL(k_crop, {
    PS_PIXEL
    B1[i] = B0[(y + PSI(4)) * PSI(2) + (x + PSI(3))];
})

// ------------------------------------------------------- box means (boxSum)
// B1 = sum of B0 over x-r..x+r (cut at the edges), r = PSI(2)
PS_GPU_KERNEL(k_box_h, {
    PS_PIXEL
    const int r = PSI(2);
    const int a = max(0, x - r), e = min(W - 1, x + r);
    float s = 0.0f;
    for (int k = a; k <= e; k++) s += B0[y * W + k];
    B1[i] = s;
})

// B1 = sum of B0 over y-r..y+r
PS_GPU_KERNEL(k_box_v, {
    PS_PIXEL
    const int r = PSI(2);
    const int a = max(0, y - r), e = min(H - 1, y + r);
    float s = 0.0f;
    for (int k = a; k <= e; k++) s += B0[k * W + x];
    B1[i] = s;
})

// B0 /= window size (every weight 1)
PS_GPU_KERNEL(k_div_count, {
    PS_PIXEL
    const int r = PSI(2);
    const float ix = 1.0f / float(min(W - 1, x + r) - max(0, x - r) + 1);
    const float iy = 1.0f / float(min(H - 1, y + r) - max(0, y - r) + 1);
    B0[i] *= ix * iy;
})

// B0 = B0 / B1 (weighted sums / sums of the weights), B2 where no weight
PS_GPU_KERNEL(k_div, {
    PS_PIXEL
    B0[i] = B1[i] > 1e-6f ? B0[i] / B1[i] : B2[i];
})

// ------------------------------------------------------- guided filter
// self guided: B0 mean(I), B1 mean(I^2) -> B2 a, B3 b; eps PSF(0)
PS_GPU_KERNEL(k_coef_self, {
    PS_PIXEL
    const float mI = B0[i], mII = B1[i];
    const float var = max(0.0f, mII - mI * mI);
    const float cov = mII - mI * mI;
    const float a = cov / (var + PSF(0));
    B2[i] = a;
    B3[i] = mI - a * mI;
})

// B0 mean(I), B1 mean(p), B2 mean(I p), B3 mean(I^2) -> B4 a, B5 b
PS_GPU_KERNEL(k_coef, {
    PS_PIXEL
    const float mI = B0[i], mp = B1[i];
    const float var = max(0.0f, B3[i] - mI * mI);
    const float cov = B2[i] - mI * mp;
    const float a = cov / (var + PSF(0));
    B4[i] = a;
    B5[i] = mp - a * mI;
})

// B3 = mean(a) I + mean(b): B0 mean(a), B1 I, B2 mean(b)
PS_GPU_KERNEL(k_gout, {
    PS_PIXEL
    B3[i] = B0[i] * B1[i] + B2[i];
})

// ------------------------------------------------------- local minimum
// B2 = min of B0 over x-r..x+r where the weight B1 > 0 (PSI(3): all opaque)
PS_GPU_KERNEL(k_min_h, {
    PS_PIXEL
    const int r = PSI(2);
    const bool opaque = PSI(3) != 0;
    const int a = max(0, x - r), e = min(W - 1, x + r);
    float v = 1e30f;
    for (int k = a; k <= e; k++) {
        const int j = y * W + k;
        if (opaque || B1[j] > 0.0f) v = min(v, B0[j]);
    }
    B2[i] = v;
})

// B2 = min of B0 over y-r..y+r, B1 where there was nothing
PS_GPU_KERNEL(k_min_v, {
    PS_PIXEL
    const int r = PSI(2);
    const int a = max(0, y - r), e = min(H - 1, y + r);
    float v = 1e30f;
    for (int k = a; k <= e; k++) v = min(v, B0[k * W + x]);
    B2[i] = v >= 1e30f ? B1[i] : v;
})

// ------------------------------------------------------- colour planes
// B0..B2 linear RGB -> B3..B5 OKLab; PSI(2): negative values to 0 first,
// PSI(3): the Color panel (vibrance, saturation, mixer, grading)
PS_GPU_KERNEL(k_lab, {
    PS_PIXEL
    float r = B0[i], g = B1[i], b = B2[i];
    if (PSI(2) != 0) {
        r = max(0.0f, r);
        g = max(0.0f, g);
        b = max(0.0f, b);
    }
    float L = 0.0f, A = 0.0f, Bb = 0.0f;
    gToLab(r, g, b, L, A, Bb);
    if (PSI(3) != 0) gColor(L, A, Bb);
    B3[i] = L;
    B4[i] = A;
    B5[i] = Bb;
})

// B0..B2 OKLab -> B3..B5 linear RGB
PS_GPU_KERNEL(k_rgb, {
    PS_PIXEL
    float r = 0.0f, g = 0.0f, b = 0.0f;
    gFromLab(B0[i], B1[i], B2[i], r, g, b);
    B3[i] = r;
    B4[i] = g;
    B5[i] = b;
})

// ------------------------------------------------------- the steps
// noise reduction, lightness: B0 L, B1 smoothed; PSF amount, keep, contrast
PS_GPU_KERNEL(k_nr_lum, {
    PS_PIXEL
    const float amount = PSF(0), keep = PSF(1), contrast = PSF(2);
    const float d = B0[i] - B1[i];
    B0[i] = B1[i] + d * (1.0f - amount * (0.85f - 0.45f * keep)) + d * contrast * 0.25f * amount;
})

// noise reduction, colour: B0 a, B1 b, B2 / B3 smoothed; PSF(0) amount
PS_GPU_KERNEL(k_nr_color, {
    PS_PIXEL
    B0[i] += (B2[i] - B0[i]) * PSF(0);
    B1[i] += (B3[i] - B1[i]) * PSF(0);
})

// white balance and exposure: B0..B2 *= PSF(0..2)
PS_GPU_KERNEL(k_wb, {
    PS_PIXEL
    B0[i] *= PSF(0);
    B1[i] *= PSF(1);
    B2[i] *= PSF(2);
})

// dehaze: B0..B2 RGB -> B3 dark channel, B4 guide
PS_GPU_KERNEL(k_dh_prep, {
    PS_PIXEL
    const float r = B0[i], g = B1[i], b = B2[i];
    B3[i] = max(0.0f, min(r, min(g, b)));
    B4[i] = gEncode(max(0.0f, gLuma(r, g, b)));
})

// dehaze: B0..B2 RGB, B3 haze; PSF(0) amount
PS_GPU_KERNEL(k_dh_apply, {
    PS_PIXEL
    const float amount = PSF(0);
    const float air = 0.96f;
    const float haze = gClamp(B3[i] / air, 0.0f, 1.0f);
    float r = B0[i], g = B1[i], b = B2[i];
    if (amount > 0.0f) {
        const float tr = max(0.2f, 1.0f - 0.95f * amount * haze);
        r = (r - air) / tr + air;
        g = (g - air) / tr + air;
        b = (b - air) / tr + air;
        const float lift = 1.0f + 0.08f * amount * haze;
        r = max(0.0f, r) * lift;
        g = max(0.0f, g) * lift;
        b = max(0.0f, b) * lift;
    } else {
        const float k = -amount * 0.45f * (0.45f + 0.55f * (1.0f - haze));
        r += (air * 0.92f - r) * k;
        g += (air * 0.94f - g) * k;
        b += (air - b) * k;
    }
    B0[i] = r;
    B1[i] = g;
    B2[i] = b;
})

// local tone: B0..B2 RGB -> B3 Y, B4 P, B5 P0
PS_GPU_KERNEL(k_tl_prep, {
    PS_PIXEL
    const float Y = max(0.0f, gLuma(B0[i], B1[i], B2[i]));
    const float P = gEncode(Y);
    B3[i] = Y;
    B4[i] = P;
    B5[i] = P;
})

// highlights / shadows: B0 P, B1 base; PSF(0) highlights, PSF(1) shadows
PS_GPU_KERNEL(k_hlsh, {
    PS_PIXEL
    const float base = B1[i];
    const float bb = gClamp(base, 0.0f, 1.0f);
    const float lo = sqrt(bb) * (1.0f - bb) * (1.0f - bb) * (1.0f - bb);
    const float hi = 0.45f * bb * bb * gSmooth(0.2f, 0.9f, bb) + 0.6f * max(0.0f, base - 1.0f);
    B0[i] += PSF(1) * 0.62f * lo + PSF(0) * 0.85f * hi;
})

// clarity: B0 P, B1 base; PSF(0) amount
PS_GPU_KERNEL(k_clarity, {
    PS_PIXEL
    const float c = PSF(0);
    const float mb = gClamp(B1[i], 0.0f, 1.0f);
    const float mid = 1.0f - (2.0f * mb - 1.0f) * (2.0f * mb - 1.0f);
    const float d = B0[i] - B1[i];
    B0[i] += (c > 0.0f ? 1.6f : 0.9f) * c * (0.35f + 0.65f * mid) * d;
})

// texture: B0 P, B1 blurred; PSF(0) amount
PS_GPU_KERNEL(k_texture, {
    PS_PIXEL
    const float t = PSF(0);
    float d = B0[i] - B1[i];
    d = d / (1.0f + abs(d) * 12.0f);
    B0[i] += (t > 0.0f ? 2.2f : 1.0f) * t * d;
})

// local tone back to linear: B0..B2 RGB, B3 Y, B4 P, B5 P0
PS_GPU_KERNEL(k_tl_back, {
    PS_PIXEL
    const float P = B4[i];
    if (P == B5[i]) return;
    const float Yn = gDecode(max(-0.05f, P));
    const float Y = B3[i];
    if (Y > 1e-5f) {
        const float k = max(0.0f, Yn) / Y;
        B0[i] *= k;
        B1[i] *= k;
        B2[i] *= k;
    } else {
        const float d = Yn - Y;
        B0[i] += d;
        B1[i] += d;
        B2[i] += d;
    }
})

// tone curve: B0..B2 RGB, B3 the curves
PS_GPU_KERNEL(k_curve, {
    PS_PIXEL
    B0[i] = gDecode(gLutAt(0, gEncode(max(0.0f, B0[i]))));
    B1[i] = gDecode(gLutAt(4096, gEncode(max(0.0f, B1[i]))));
    B2[i] = gDecode(gLutAt(8192, gEncode(max(0.0f, B2[i]))));
})

// sharpening: B0 L, B1 blurred L -> B2; PSF amount, limit, masking
PS_GPU_KERNEL(k_sharpen, {
    PS_PIXEL
    const float amount = PSF(0), limit = PSF(1), mask = PSF(2);
    float d = B0[i] - B1[i];
    d = d / (1.0f + abs(d) / limit);
    float m = 1.0f;
    if (mask > 0.0f) {
        const int xl = max(0, x - 1), xr = min(W - 1, x + 1);
        const int yu = max(0, y - 1), yd = min(H - 1, y + 1);
        const float gx = B1[y * W + xr] - B1[y * W + xl];
        const float gy = B1[yd * W + x] - B1[yu * W + x];
        const float gr = sqrt(gx * gx + gy * gy);
        const float t0 = mask * 0.06f;
        m = gSmooth(t0 * 0.5f, t0 * 1.5f + 1e-4f, gr);
    }
    B2[i] = B0[i] + amount * d * m;
})

// grain: B0 L; PSI(2), PSI(3) the plane's position; PSF amount, scale, cell, roughness
PS_GPU_KERNEL(k_grain, {
    PS_PIXEL
    const float amount = PSF(0), scale = PSF(1), cell = PSF(2), rough = PSF(3);
    const float fx = float(PSI(2) + x) * scale, fy = float(PSI(3) + y) * scale;
    float g = gNoise(fx, fy, cell, 17u);
    const float g2 = gNoise(fx + 31.7f, fy - 11.3f, cell * 2.7f, 91u);
    g = g * (1.0f - 0.55f * rough) + g2 * 0.75f * rough;
    const float Lc = gClamp(B0[i], 0.0f, 1.0f);
    const float mid = 0.25f + 3.0f * Lc * (1.0f - Lc);
    const float k = amount * 0.075f * mid / sqrt(max(1.0f, scale * scale / (cell * cell)));
    B0[i] += g * k;
})

// vignette: B0..B2 RGB; PSI(2), PSI(3) position, PSI(4) style, PSI(5..8) the
// image rect; PSF amount, roundness, midpoint, feather, highlights (sliders)
PS_GPU_KERNEL(k_vignette, {
    PS_PIXEL
    const float px = float(PSI(2) + x), py = float(PSI(3) + y);
    const int style = PSI(4);
    const float frx = float(PSI(5)), fry = float(PSI(6)), frw = float(PSI(7)), frh = float(PSI(8));
    const float amount = gClamp(PSF(0) / 100.0f, -1.0f, 1.0f);
    const float cx = frx + frw * 0.5f, cy = fry + frh * 0.5f;
    const float u = (px + 0.5f - cx) / (frw * 0.5f), v = (py + 0.5f - cy) / (frh * 0.5f);
    const float rnd = gClamp(PSF(1) / 100.0f, -1.0f, 1.0f);
    float d = 0.0f;
    if (rnd >= 0.0f) {
        const float m = min(frw, frh);
        const float uc = (px + 0.5f - cx) / (m * 0.5f), vc = (py + 0.5f - cy) / (m * 0.5f);
        const float de = sqrt(u * u + v * v), dc = sqrt(uc * uc + vc * vc) * 0.82f;
        d = de + (dc - de) * rnd;
    } else {
        const float p = 2.0f + (-rnd) * 8.0f;
        d = pow(pow(abs(u), p) + pow(abs(v), p), 1.0f / p);
    }
    const float midp = gClamp(PSF(2) / 100.0f, 0.0f, 1.0f);
    const float feather = gClamp(PSF(3) / 100.0f, 0.0f, 1.0f);
    const float r0 = 0.25f + midp * 0.95f;
    const float wd = 0.04f + feather * 1.1f;
    const float f = gSmooth(r0 - wd * 0.5f, r0 + wd * 0.5f, d) * abs(amount);
    if (f <= 0.0f) return;
    float r = B0[i], g = B1[i], b = B2[i];
    if (style == 2) {
        const float t = amount < 0.0f ? 0.0f : 1.0f;
        const float k = f * 0.85f;
        r += (t - r) * k;
        g += (t - g) * k;
        b += (t - b) * k;
    } else {
        const float Y = max(0.0f, gLuma(r, g, b));
        float prot = 1.0f;
        if (amount < 0.0f && PSF(4) > 0.0f) {
            prot = 1.0f - gClamp(PSF(4) / 100.0f, 0.0f, 1.0f) * gSmooth(0.35f, 0.9f, gEncode(Y));
        }
        if (style == 0) {
            if (amount < 0.0f) {
                const float k = pow(2.0f, -2.2f * f * prot);
                r *= k;
                g *= k;
                b *= k;
            } else {
                const float t = f * 0.75f;
                r += (1.0f - r) * t;
                g += (1.0f - g) * t;
                b += (1.0f - b) * t;
            }
        } else {
            float L = 0.0f, A = 0.0f, Bb = 0.0f;
            gToLab(r, g, b, L, A, Bb);
            L = amount < 0.0f ? L * (1.0f - 0.7f * f * prot) : L + (1.0f - L) * 0.7f * f;
            gFromLab(L, A, Bb, r, g, b);
        }
    }
    B0[i] = r;
    B1[i] = g;
    B2[i] = b;
})
