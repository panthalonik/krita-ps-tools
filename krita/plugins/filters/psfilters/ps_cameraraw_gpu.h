/*
 *  Camera Raw Filter on the GPU: the pipeline.
 *
 *  The same steps as ps::cr::process() (ps_cameraraw.h), in the same order
 *  and with the same crops, as a sequence of kernel dispatches on float
 *  planes (ps_cameraraw_gpu_kernels.h). The planes and the dispatches belong
 *  to a Backend: Direct3D 11 in Krita (ps_cameraraw_d3d11.h), a plain C++
 *  emulation in the tests.
 *
 *  Plain C++, no Krita / Qt dependencies.
 *
 *  SPDX-License-Identifier: GPL-2.0-or-later
 */
#ifndef PS_CAMERARAW_GPU_H
#define PS_CAMERARAW_GPU_H

#include "ps_cameraraw.h"

#include <cstring>
#include <initializer_list>
#include <map>
#include <vector>

namespace ps {
namespace cr {
namespace gpu {

#define PS_GPU_KERNEL_LIST(X)                                                                       \
    X(k_weight) X(k_mul) X(k_sq) X(k_crop) X(k_box_h) X(k_box_v) X(k_div_count) X(k_div)              \
    X(k_coef_self) X(k_coef) X(k_gout) X(k_min_h) X(k_min_v) X(k_lab) X(k_rgb) X(k_nr_lum)            \
    X(k_nr_color) X(k_wb) X(k_dh_prep) X(k_dh_apply) X(k_tl_prep) X(k_hlsh) X(k_clarity) X(k_texture) \
    X(k_tl_back) X(k_curve) X(k_sharpen) X(k_grain) X(k_vignette)

#define PS_GPU_ENUM(name) name,
enum Kernel { PS_GPU_KERNEL_LIST(PS_GPU_ENUM) KernelCount };
#undef PS_GPU_ENUM

inline const char *kernelName(int k)
{
#define PS_GPU_NAME(name) #name,
    static const char *const names[] = {PS_GPU_KERNEL_LIST(PS_GPU_NAME)};
#undef PS_GPU_NAME
    return k >= 0 && k < KernelCount ? names[k] : "";
}

/// The kernels' parameters, laid out like the shader's constant buffer
/// (int4 Pi[4]; float4 Pf[32]).
struct Params {
    int i[16];
    float f[128];
    Params() {
        std::memset(i, 0, sizeof(i));
        std::memset(f, 0, sizeof(f));
    }
};

static const int MaxPlanes = 32;
static const int MaxBindings = 8;
static const int CurveSize = LUT_SIZE * 3;

/// Planes of floats and kernel dispatches. Every plane holds at least the
/// number of floats given to begin() (and at least CurveSize).
class Backend
{
public:
    virtual ~Backend() {}
    /// Called before a run: the planes must hold n floats.
    virtual bool begin(size_t n) = 0;
    virtual bool upload(int plane, const float *src, size_t n) = 0;
    virtual bool download(int plane, float *dst, size_t n) = 0;
    /// One thread per pixel of w x h; planes[k] is bound to Bk (-1: none).
    virtual bool dispatch(int kernel, int w, int h, const Params &p, const int *planes, int count) = 0;
    /// After a run (success or not): lets the backend wait / release things.
    virtual void end() {}
};

/// One run of the filter on a backend.
class Pipeline
{
public:
    explicit Pipeline(Backend &be) : m_be(be) {}

    /// Like ps::cr::process(); false: the backend failed (buf is not changed).
    bool run(const Settings &s, Buffer &buf, const Frame &fr, const ToneLuts &tone, const Target &target)
    {
        if (!buf.width || !buf.height) return true;
        const int lod = fr.lod;
        const Radii rad = radii(s, lod);
        m_W = buf.width;
        m_H = buf.height;
        m_x0 = buf.x0;
        m_y0 = buf.y0;
        const size_t n0 = size_t(m_W) * m_H;
        m_ok = m_be.begin(n0 > size_t(CurveSize) ? n0 : size_t(CurveSize));
        m_used.assign(MaxPlanes, false);
        m_opaque = true;
        for (size_t i = 0; i < n0; i++) {
            if (buf.a[i] != 1.0f) { m_opaque = false; break; }
        }
        m_R = get(); m_G = get(); m_B = get(); m_A = get();
        if (m_ok) m_ok = m_be.upload(m_R, buf.r.data(), n0) && m_be.upload(m_G, buf.g.data(), n0) &&
                         m_be.upload(m_B, buf.b.data(), n0) && m_be.upload(m_A, buf.a.data(), n0);

        const int needSharpen = rad.sharpen;
        const int needTone = needSharpen + 2 * rad.toneGuide + 2 * rad.clarityGuide + rad.texture;
        const int needDehaze = needTone + rad.dehazeMin + 2 * rad.dehazeGuide;

        // ---- noise reduction
        if (s.nrLum > 0 || s.nrColor > 0) {
            beginStep();
            const int L = get(), A = get(), B = get();
            lab(L, A, B, false, false, s);
            if (s.nrLum > 0) {
                const float amount = clampf(s.nrLum / 100.0f, 0, 1);
                const float keep = clampf(s.nrLumDetail / 100.0f, 0, 1);
                const float contrast = clampf(s.nrLumContrast / 100.0f, 0, 1);
                const float e = 0.004f + amount * 0.05f * (1.15f - keep);
                const int sm = get();
                guidedSelf(L, sm, rad.nrLum, e * e);
                Params p;
                p.f[0] = amount; p.f[1] = keep; p.f[2] = contrast;
                k(k_nr_lum, p, {L, sm});
                put(sm);
            }
            if (s.nrColor > 0) {
                const float amount = clampf(s.nrColor / 100.0f, 0, 1);
                const float keep = clampf(s.nrColorDetail / 100.0f, 0, 1);
                const float e = 0.01f + 0.08f * (1.0f - keep);
                const int mI = get(), mII = get(), sa = get(), sb = get();
                guideMeans(L, mI, mII, rad.nrColor);
                guidedWith(L, A, sa, mI, mII, rad.nrColor, e * e);
                guidedWith(L, B, sb, mI, mII, rad.nrColor, e * e);
                Params p;
                p.f[0] = amount;
                k(k_nr_color, p, {A, B, sa, sb});
                put(mI); put(mII); put(sa); put(sb);
            }
            k(k_rgb, Params(), {L, A, B, m_R, m_G, m_B});
            put(L); put(A); put(B);
            endStep();
        }
        crop(target, needDehaze);

        // ---- white balance, exposure
        if (s.temperature != 0 || s.tint != 0 || s.exposure != 0) {
            const float t = clampf(s.temperature / 100.0f, -1, 1), ti = clampf(s.tint / 100.0f, -1, 1);
            float kr = std::pow(2.0f, 0.6f * t), kg = std::pow(2.0f, -0.36f * ti), kb = std::pow(2.0f, -0.6f * t);
            const float norm = luminance(kr, kg, kb);
            const float e = std::pow(2.0f, clampf(s.exposure, -5, 5));
            Params p;
            p.f[0] = kr / norm * e; p.f[1] = kg / norm * e; p.f[2] = kb / norm * e;
            k(k_wb, p, {m_R, m_G, m_B});
        }

        // ---- dehaze
        if (s.dehaze != 0) {
            beginStep();
            const int dark = get(), guide = get(), local = get(), t = get();
            k(k_dh_prep, Params(), {m_R, m_G, m_B, dark, guide});
            minimum(dark, local, rad.dehazeMin);
            const int mI = get(), mII = get();
            guideMeans(guide, mI, mII, rad.dehazeGuide);
            guidedWith(guide, local, t, mI, mII, rad.dehazeGuide, 0.002f);
            Params p;
            p.f[0] = clampf(s.dehaze / 100.0f, -1, 1);
            k(k_dh_apply, p, {m_R, m_G, m_B, t});
            put(dark); put(guide); put(local); put(t); put(mI); put(mII);
            endStep();
        }
        crop(target, needTone);

        // ---- highlights / shadows / clarity / texture
        if (s.highlights != 0 || s.shadows != 0 || s.clarity != 0 || s.texture != 0) {
            beginStep();
            const int Y = get(), P = get(), P0 = get(), base = get();
            k(k_tl_prep, Params(), {m_R, m_G, m_B, Y, P, P0});
            if (s.highlights != 0 || s.shadows != 0) {
                guidedSelf(P, base, rad.toneGuide, 0.02f);
                Params p;
                p.f[0] = clampf(s.highlights / 100.0f, -1, 1);
                p.f[1] = clampf(s.shadows / 100.0f, -1, 1);
                k(k_hlsh, p, {P, base});
            }
            if (s.clarity != 0) {
                guidedSelf(P, base, rad.clarityGuide, 0.008f);
                Params p;
                p.f[0] = clampf(s.clarity / 100.0f, -1, 1);
                k(k_clarity, p, {P, base});
            }
            if (s.texture != 0) {
                blur(P, base, rad.textureBlur);
                Params p;
                p.f[0] = clampf(s.texture / 100.0f, -1, 1);
                k(k_texture, p, {P, base});
            }
            k(k_tl_back, Params(), {m_R, m_G, m_B, Y, P, P0});
            put(Y); put(P); put(P0); put(base);
            endStep();
        }
        crop(target, needSharpen);

        // ---- tone curve
        if (tone.active) {
            const int lut = get();
            std::vector<float> curves(CurveSize);
            for (int ch = 0; ch < 3; ch++) {
                std::copy(tone.rgb[ch].begin(), tone.rgb[ch].begin() + LUT_SIZE, curves.begin() + ch * LUT_SIZE);
            }
            if (m_ok) m_ok = m_be.upload(lut, curves.data(), curves.size());
            k(k_curve, Params(), {m_R, m_G, m_B, lut});
            put(lut);
        }

        // ---- colour, sharpening, grain
        const bool col = s.colorActive();
        const bool sharpen = s.sharpAmount > 0;
        const bool grain = s.grainAmount > 0;
        if (col || sharpen || grain) {
            int L = get();
            const int A = get(), B = get();
            lab(L, A, B, true, col, s);
            if (sharpen) {
                beginStep();
                const int bl = get(), sharp = get();
                blur(L, bl, rad.sharpenBlur);
                Params p;
                p.f[0] = clampf(s.sharpAmount / 100.0f, 0, 1.5f) * 1.25f;
                const float det = clampf(s.sharpDetail / 100.0f, 0, 1);
                p.f[1] = 0.02f + 0.30f * det * det;
                p.f[2] = clampf(s.sharpMasking / 100.0f, 0, 1);
                k(k_sharpen, p, {L, bl, sharp});
                put(bl);
                put(L);
                L = sharp;
                endStep();
            }
            if (grain) {
                Params p;
                const float size = clampf(s.grainSize / 100.0f, 0, 1);
                p.f[0] = clampf(s.grainAmount / 100.0f, 0, 1);
                p.f[1] = float(1 << std::max(0, std::min(lod, 8)));
                p.f[2] = 0.7f + size * 3.5f;
                p.f[3] = clampf(s.grainRoughness / 100.0f, 0, 1);
                p.i[2] = m_x0;
                p.i[3] = m_y0;
                k(k_grain, p, {L});
            }
            k(k_rgb, Params(), {L, A, B, m_R, m_G, m_B});
            put(L); put(A); put(B);
        }
        crop(target, 0);

        // ---- vignette
        if (s.vigAmount != 0) {
            Params p;
            p.i[2] = m_x0; p.i[3] = m_y0; p.i[4] = s.vigStyle;
            p.i[5] = fr.x; p.i[6] = fr.y; p.i[7] = fr.width; p.i[8] = fr.height;
            p.f[0] = s.vigAmount; p.f[1] = s.vigRoundness; p.f[2] = s.vigMidpoint;
            p.f[3] = s.vigFeather; p.f[4] = s.vigHighlights;
            k(k_vignette, p, {m_R, m_G, m_B});
        }

        Buffer out;
        out.width = m_W;
        out.height = m_H;
        out.x0 = m_x0;
        out.y0 = m_y0;
        const size_t n = size_t(m_W) * m_H;
        out.r.resize(n); out.g.resize(n); out.b.resize(n); out.a.resize(n);
        if (m_ok) m_ok = m_be.download(m_R, out.r.data(), n) && m_be.download(m_G, out.g.data(), n) &&
                         m_be.download(m_B, out.b.data(), n) && m_be.download(m_A, out.a.data(), n);
        m_be.end();
        if (!m_ok) return false;
        std::swap(buf, out);
        return true;
    }

private:
    // ---- planes
    int get() {
        for (int i = 0; i < MaxPlanes; i++) {
            if (!m_used[i]) { m_used[i] = true; return i; }
        }
        m_ok = false;
        return 0;
    }
    void put(int plane) {
        if (plane >= 0 && plane < MaxPlanes) m_used[plane] = false;
    }

    /// Dispatch on the current plane size; the same plane twice is refused
    /// (one buffer bound to two slots).
    void k(int kernel, Params p, std::initializer_list<int> planes) { kSized(kernel, p, planes, m_W, m_H); }

    void kSized(int kernel, Params p, std::initializer_list<int> planes, int w, int h) {
        if (!m_ok) return;
        int ids[MaxBindings];
        int count = 0;
        for (int id : planes) {
            if (count >= MaxBindings) { m_ok = false; return; }
            for (int j = 0; j < count; j++) {
                if (id >= 0 && ids[j] == id) { m_ok = false; return; }
            }
            ids[count++] = id;
        }
        p.i[0] = w;
        p.i[1] = h;
        m_ok = m_be.dispatch(kernel, w, h, p, ids, count);
    }

    /// Means use the opacity of the step's pixels (like a Means object).
    void beginStep() {
        endStep();
        if (!m_opaque) {
            m_weight = get();
            k(k_weight, Params(), {m_A, m_weight});
        }
    }
    void endStep() {
        for (auto &d : m_den) put(d.second);
        m_den.clear();
        if (m_weight >= 0) put(m_weight);
        m_weight = -1;
    }

    void crop(const Target &t, int margin) {
        if (!t.valid()) return;
        const int x0 = std::max(m_x0, t.x - margin), y0 = std::max(m_y0, t.y - margin);
        const int x1 = std::min(m_x0 + m_W, t.x + t.width + margin);
        const int y1 = std::min(m_y0 + m_H, t.y + t.height + margin);
        if (x1 <= x0 || y1 <= y0) return;
        if (x0 == m_x0 && y0 == m_y0 && x1 - x0 == m_W && y1 - y0 == m_H) return;
        const int w = x1 - x0, h = y1 - y0;
        int *planes[4] = {&m_R, &m_G, &m_B, &m_A};
        for (int *pl : planes) {
            const int dst = get();
            Params p;
            p.i[2] = m_W;
            p.i[3] = x0 - m_x0;
            p.i[4] = y0 - m_y0;
            kSized(k_crop, p, {*pl, dst}, w, h);
            put(*pl);
            *pl = dst;
        }
        m_x0 = x0;
        m_y0 = y0;
        m_W = w;
        m_H = h;
    }

    // ---- the Means class on planes
    int den(int r) {
        auto it = m_den.find(r);
        if (it != m_den.end()) return it->second;
        const int t = get(), d = get();
        Params p;
        p.i[2] = r;
        k(k_box_h, p, {m_weight, t});
        k(k_box_v, p, {t, d});
        put(t);
        m_den[r] = d;
        return d;
    }

    void mean(int src, int dst, int r) {
        Params p;
        p.i[2] = r;
        const int t = get();
        if (m_opaque) {
            k(k_box_h, p, {src, t});
            k(k_box_v, p, {t, dst});
            k(k_div_count, p, {dst});
        } else {
            const int d = den(r);
            const int wx = get();
            k(k_mul, p, {src, m_weight, wx});
            k(k_box_h, p, {wx, t});
            k(k_box_v, p, {t, dst});
            k(k_div, p, {dst, d, src});
            put(wx);
        }
        put(t);
    }

    void blur(int src, int dst, const int rad[3]) {
        const int a = get(), b = get();
        mean(src, a, rad[0]);
        mean(a, b, rad[1]);
        mean(b, dst, rad[2]);
        put(a);
        put(b);
    }

    void coefficientsOut(int I, int q, int a, int b, int r) {
        const int ma = get();
        mean(a, ma, r);
        mean(b, a, r);
        k(k_gout, Params(), {ma, I, a, q});
        put(ma);
    }

    void guidedSelf(int I, int q, int r, float eps) {
        const int mI = get(), mII = get(), t = get(), a = get(), b = get();
        mean(I, mI, r);
        k(k_sq, Params(), {I, t});
        mean(t, mII, r);
        Params p;
        p.f[0] = eps;
        k(k_coef_self, p, {mI, mII, a, b});
        coefficientsOut(I, q, a, b, r);
        put(mI); put(mII); put(t); put(a); put(b);
    }

    void guideMeans(int I, int mI, int mII, int r) {
        const int t = get();
        mean(I, mI, r);
        k(k_sq, Params(), {I, t});
        mean(t, mII, r);
        put(t);
    }

    void guidedWith(int I, int p, int q, int mI, int mII, int r, float eps) {
        const int mp = get(), mIp = get(), t = get(), a = get(), b = get();
        mean(p, mp, r);
        k(k_mul, Params(), {I, p, t});
        mean(t, mIp, r);
        Params pa;
        pa.f[0] = eps;
        k(k_coef, pa, {mI, mp, mIp, mII, a, b});
        coefficientsOut(I, q, a, b, r);
        put(mp); put(mIp); put(t); put(a); put(b);
    }

    void minimum(int src, int dst, int r) {
        const int t = get();
        Params p;
        p.i[2] = r;
        p.i[3] = m_opaque ? 1 : 0;
        k(k_min_h, p, {src, m_opaque ? -1 : m_weight, t});
        k(k_min_v, p, {t, src, dst});
        put(t);
    }

    // ---- colour
    void lab(int L, int A, int B, bool clampNegative, bool color, const Settings &s) {
        Params p;
        p.i[2] = clampNegative ? 1 : 0;
        p.i[3] = color ? 1 : 0;
        if (color) {
            float *f = p.f;
            f[0] = s.bw;
            f[1] = s.vibrance;
            f[2] = s.saturation;
            f[3] = s.cgBlending;
            f[4] = s.cgBalance;
            bool mixerOn = false, grading = false, mixLum = false;
            for (int i = 0; i < 8; i++) {
                mixerOn = mixerOn || s.mixHue[i] != 0 || s.mixSat[i] != 0 || s.mixLum[i] != 0;
                mixLum = mixLum || s.mixLum[i] != 0;
                f[8 + i] = s.mixHue[i];
                f[16 + i] = s.mixSat[i];
                f[24 + i] = s.mixLum[i];
            }
            for (int z = 0; z < 4; z++) {
                grading = grading || s.cgSat[z] != 0 || s.cgLum[z] != 0;
                f[32 + z] = s.cgSat[z];
                f[36 + z] = s.cgLum[z];
                float da = 0, db = 0;
                if (s.cgSat[z] != 0) hueDirection(s.cgHue[z], da, db);
                f[40 + z] = da;
                f[44 + z] = db;
            }
            f[5] = mixerOn ? 1.0f : 0.0f;
            f[6] = grading ? 1.0f : 0.0f;
            f[7] = mixLum ? 1.0f : 0.0f;
        }
        k(k_lab, p, {m_R, m_G, m_B, L, A, B});
    }

    Backend &m_be;
    bool m_ok = true;
    bool m_opaque = true;
    int m_W = 0, m_H = 0, m_x0 = 0, m_y0 = 0;
    int m_R = -1, m_G = -1, m_B = -1, m_A = -1, m_weight = -1;
    std::vector<bool> m_used;
    std::map<int, int> m_den;
};

} // namespace gpu
} // namespace cr
} // namespace ps

#endif
