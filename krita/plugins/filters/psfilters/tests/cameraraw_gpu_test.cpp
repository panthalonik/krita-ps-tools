// GPU Camera Raw (ps_cameraraw_gpu.h) against the CPU kernel (ps_cameraraw.h).
//
//   cameraraw_gpu_test [emu] [d3d11] [warp] [bench=N]
//
// emu:   the GPU kernels compiled as C++ and run on the CPU (any platform):
//        checks the pipeline (steps, crops, means, planes) and the kernels' maths
// d3d11: the real Direct3D 11 backend (Windows, built with -DPS_TEST_D3D11),
//        on the best hardware adapter, or on WARP (the software rasterizer)
//        with "warp" - GitHub's Windows runners have no GPU
// bench=N: also times an N x N image (CPU vs GPU)
//
// Every case runs on a synthetic photo-like image with a transparent margin,
// whole and as tiles with border() pixels of context (as Krita does), at
// level of detail 0 and 2; outputs are compared as 0..1 sRGB values.
#include "../ps_cameraraw.h"
#include "../ps_cameraraw_gpu.h"

#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <functional>
#include <string>
#include <thread>
#include <vector>

// ------------------------------------------------- the kernels as C++
namespace emu {
typedef unsigned int uint;
struct uint3 { uint x, y, z; };
static float *B0, *B1, *B2, *B3, *B4, *B5, *B6, *B7;
static ps::cr::gpu::Params P;
inline float max(float a, float b) { return a > b ? a : b; }
inline float min(float a, float b) { return a < b ? a : b; }
inline int max(int a, int b) { return a > b ? a : b; }
inline int min(int a, int b) { return a < b ? a : b; }
inline float abs(float v) { return std::fabs(v); }
inline float sqrt(float v) { return std::sqrt(v); }
inline float pow(float a, float b) { return std::pow(a, b); }
inline float floor(float v) { return std::floor(v); }
inline float cos(float v) { return std::cos(v); }
inline float sin(float v) { return std::sin(v); }
inline float atan2(float y, float x) { return std::atan2(y, x); }
inline bool isfinite(float v) { return std::isfinite(v); }
inline uint asuint(float v) { uint u; std::memcpy(&u, &v, 4); return u; }
inline float asfloat(uint u) { float v; std::memcpy(&v, &u, 4); return v; }
} // namespace emu

#define FN inline
#define OUTF float &
#define OUTI int &
#define INOUTF float &
#define PSI(k) (emu::P.i[k])
#define PSF(k) (emu::P.f[k])
#define PS_PIXEL                                                                                    \
    const int W = PSI(0);                                                                           \
    const int H = PSI(1);                                                                           \
    const int x = int(tid.x);                                                                       \
    const int y = int(tid.y);                                                                       \
    if (x >= W || y >= H) return;                                                                   \
    const int i = y * W + x;
#define PS_GPU_COMMON(...) __VA_ARGS__
#define PS_GPU_KERNEL(name, ...) inline void name(uint3 tid) __VA_ARGS__
namespace emu {
#include "../ps_cameraraw_gpu_kernels.h"
}
#undef PS_GPU_COMMON
#undef PS_GPU_KERNEL

#ifdef PS_TEST_D3D11
#include "../ps_cameraraw_d3d11.h"
#endif

using namespace ps::cr;

/// Runs the kernels on the CPU, a thread per band of rows.
class EmuBackend : public gpu::Backend
{
public:
    bool begin(size_t n) override {
        for (auto &p : m_planes) {
            if (p.size() < n) p.assign(n, std::nanf(""));
        }
        m_n = n;
        return true;
    }
    bool upload(int plane, const float *src, size_t n) override {
        std::copy(src, src + n, at(plane).begin());
        return true;
    }
    bool download(int plane, float *dst, size_t n) override {
        std::copy(at(plane).begin(), at(plane).begin() + n, dst);
        return true;
    }
    bool dispatch(int kernel, int w, int h, const gpu::Params &p, const int *planes, int count) override {
#define PS_EMU_FN(name) &emu::name,
        static void (*const fns[])(emu::uint3) = {PS_GPU_KERNEL_LIST(PS_EMU_FN)};
#undef PS_EMU_FN
        float **slots[8] = {&emu::B0, &emu::B1, &emu::B2, &emu::B3, &emu::B4, &emu::B5, &emu::B6, &emu::B7};
        for (int k = 0; k < 8; k++) *slots[k] = k < count && planes[k] >= 0 ? at(planes[k]).data() : nullptr;
        emu::P = p;
        dispatches++;
        const int threads = 8;
        std::vector<std::thread> pool;
        for (int t = 0; t < threads; t++) {
            pool.emplace_back([=]() {
                for (int y = t; y < h; y += threads) {
                    for (int x = 0; x < w; x++) fns[kernel](emu::uint3{emu::uint(x), emu::uint(y), 0u});
                }
            });
        }
        for (auto &th : pool) th.join();
        return true;
    }
    int dispatches = 0;

private:
    std::vector<float> &at(int plane) {
        if (int(m_planes.size()) <= plane) m_planes.resize(plane + 1);
        if (m_planes[plane].size() < m_n) m_planes[plane].assign(m_n, std::nanf(""));
        return m_planes[plane];
    }
    std::vector<std::vector<float>> m_planes;
    size_t m_n = 0;
};

// ------------------------------------------------- images
struct Image {
    int w = 0, h = 0;
    std::vector<float> px;   // RGBA, sRGB-encoded colour
};

static float frac(float v) { return v - std::floor(v); }

static Image synthetic(int w, int h)
{
    Image im;
    im.w = w;
    im.h = h;
    im.px.resize(size_t(w) * h * 4);
    uint32_t seed = 12345;
    auto rnd = [&]() {
        seed = seed * 1664525u + 1013904223u;
        return float(seed >> 8) / 16777216.0f;
    };
    for (int y = 0; y < h; y++) {
        for (int x = 0; x < w; x++) {
            float *p = &im.px[(size_t(y) * w + x) * 4];
            const float fx = float(x) / w, fy = float(y) / h;
            float r = 0.15f + 0.7f * fx, g = 0.2f + 0.6f * fy, b = 0.5f + 0.4f * std::sin(6.0f * fx + 3.0f * fy);
            if (fy < 0.25f) { r = 0.85f + 0.1f * fx; g = 0.9f; b = 0.97f; }            // bright sky
            if (fx > 0.6f && fy > 0.6f) { r *= 0.15f; g *= 0.12f; b *= 0.2f; }          // dark corner
            if (((x / 23) + (y / 17)) % 5 == 0) { r = 0.9f; g = 0.35f; b = 0.1f; }      // orange patches
            if (frac(fx * 7.3f) < 0.03f) { r = g = b = 0.02f; }                         // thin dark lines
            const float noise = (rnd() - 0.5f) * 0.06f;
            p[0] = clampf(r + noise, 0, 1);
            p[1] = clampf(g + noise * 0.8f, 0, 1);
            p[2] = clampf(b + noise * 1.2f, 0, 1);
            p[3] = 1.0f;
            if (x < 6 || y > h - 5) p[3] = 0.0f;                                         // transparent margin
            else if (x < 12) p[3] = 0.5f;
        }
    }
    return im;
}

typedef std::function<bool(const Settings &, Buffer &, const Frame &, const ToneLuts &, const Target &)> Engine;

/// Processes the image whole (tile 0) or as tiles, like cameraraw_cli.
static bool render(const Engine &engine, const Settings &s, const Image &im, int tile, int lod, Image &out)
{
    ToneLuts tone;
    tone.build(s);
    out = im;
    const int W = im.w, H = im.h;
    auto one = [&](int x, int y, int w, int h) {
        const int b = border(s, lod);
        const int bx0 = std::max(0, x - b), by0 = std::max(0, y - b);
        const int bx1 = std::min(W, x + w + b), by1 = std::min(H, y + h + b);
        Buffer buf;
        buf.width = bx1 - bx0;
        buf.height = by1 - by0;
        buf.x0 = bx0;
        buf.y0 = by0;
        const size_t n = size_t(buf.width) * buf.height;
        buf.r.resize(n); buf.g.resize(n); buf.b.resize(n); buf.a.resize(n);
        for (int yy = 0; yy < buf.height; yy++) {
            for (int xx = 0; xx < buf.width; xx++) {
                const float *p = &im.px[(size_t(by0 + yy) * W + (bx0 + xx)) * 4];
                const size_t i = size_t(yy) * buf.width + xx;
                buf.r[i] = srgbDecode(p[0]);
                buf.g[i] = srgbDecode(p[1]);
                buf.b[i] = srgbDecode(p[2]);
                buf.a[i] = p[3];
            }
        }
        Frame fr;
        fr.width = W;
        fr.height = H;
        fr.lod = lod;
        Target t;
        t.x = x; t.y = y; t.width = w; t.height = h;
        if (!engine(s, buf, fr, tone, t)) return false;
        for (int yy = y; yy < y + h; yy++) {
            for (int xx = x; xx < x + w; xx++) {
                const size_t i = size_t(yy - buf.y0) * buf.width + (xx - buf.x0);
                float *q = &out.px[(size_t(yy) * W + xx) * 4];
                q[0] = clampf(srgbEncode(std::max(0.0f, buf.r[i])), 0, 1);
                q[1] = clampf(srgbEncode(std::max(0.0f, buf.g[i])), 0, 1);
                q[2] = clampf(srgbEncode(std::max(0.0f, buf.b[i])), 0, 1);
                q[3] = buf.a[i];
            }
        }
        return true;
    };
    if (tile <= 0) return one(0, 0, W, H);
    for (int y = 0; y < H; y += tile) {
        for (int x = 0; x < W; x += tile) {
            if (!one(x, y, std::min(tile, W - x), std::min(tile, H - y))) return false;
        }
    }
    return true;
}

struct Diff {
    float max = 0, mean = 0;
    double over = 0;     // share of values more than 1/255 apart
    bool nan = false;
};

static Diff compare(const Image &a, const Image &b)
{
    Diff d;
    double sum = 0;
    size_t over = 0, n = 0;
    for (size_t i = 0; i < a.px.size(); i++) {
        if (!std::isfinite(b.px[i])) { d.nan = true; continue; }
        const float e = std::fabs(a.px[i] - b.px[i]);
        d.max = std::max(d.max, e);
        sum += e;
        if (e > 1.0f / 255.0f) over++;
        n++;
    }
    d.mean = float(sum / std::max<size_t>(1, n));
    d.over = double(over) / std::max<size_t>(1, n);
    return d;
}

struct Case {
    std::string name;
    Settings s;
    bool noisy = false;   // grain: a few pixels may land on another noise cell
};

static std::vector<Case> cases()
{
    std::vector<Case> v;
    auto add = [&](const std::string &name, std::function<void(Settings &)> f, bool noisy = false) {
        Case c;
        c.name = name;
        f(c.s);
        c.noisy = noisy;
        v.push_back(c);
    };
    add("exposure", [](Settings &s) { s.exposure = 0.7f; });
    add("white balance", [](Settings &s) { s.temperature = 35; s.tint = -20; });
    add("contrast+whites+blacks", [](Settings &s) { s.contrast = 40; s.whites = -30; s.blacks = 25; });
    add("parametric+point curves", [](Settings &s) {
        s.pcShadows = 30; s.pcHighlights = -40; s.pcLights = 20; s.pcDarks = -10;
        s.curveRgb = {{0, 0}, {0.3f, 0.25f}, {0.7f, 0.8f}, {1, 1}};
        s.curveRed = {{0, 0.05f}, {0.5f, 0.55f}, {1, 1}};
    });
    add("highlights+shadows", [](Settings &s) { s.highlights = -60; s.shadows = 70; });
    add("clarity+", [](Settings &s) { s.clarity = 50; });
    add("clarity-", [](Settings &s) { s.clarity = -60; });
    add("texture", [](Settings &s) { s.texture = 60; });
    add("texture-", [](Settings &s) { s.texture = -50; });
    add("dehaze+", [](Settings &s) { s.dehaze = 55; });
    add("dehaze-", [](Settings &s) { s.dehaze = -40; });
    add("vibrance+saturation", [](Settings &s) { s.vibrance = 45; s.saturation = 20; });
    add("saturation only", [](Settings &s) { s.saturation = -35; });
    add("color mixer", [](Settings &s) {
        s.mixHue[1] = 40; s.mixSat[1] = -30; s.mixLum[2] = 25; s.mixHue[5] = -20; s.mixSat[5] = 50;
    });
    add("black & white mix", [](Settings &s) { s.bw = 1; s.mixLum[0] = 40; s.mixLum[5] = -50; });
    add("color grading", [](Settings &s) {
        s.cgHue[0] = 220; s.cgSat[0] = 40; s.cgHue[2] = 40; s.cgSat[2] = 35; s.cgLum[1] = 15;
        s.cgBalance = 20; s.cgBlending = 70; s.cgSat[3] = 10; s.cgHue[3] = 300;
    });
    add("sharpen", [](Settings &s) { s.sharpAmount = 80; s.sharpRadius = 1.4f; s.sharpDetail = 40; });
    add("sharpen+masking", [](Settings &s) { s.sharpAmount = 120; s.sharpMasking = 50; });
    add("noise reduction", [](Settings &s) { s.nrLum = 60; s.nrLumContrast = 30; s.nrColor = 50; });
    add("grain", [](Settings &s) { s.grainAmount = 60; s.grainSize = 40; s.grainRoughness = 70; }, true);
    add("vignette highlight", [](Settings &s) { s.vigAmount = -60; s.vigHighlights = 40; });
    add("vignette color", [](Settings &s) { s.vigAmount = 50; s.vigStyle = 1; s.vigRoundness = -40; });
    add("vignette paint", [](Settings &s) { s.vigAmount = -45; s.vigStyle = 2; s.vigFeather = 20; });
    add("everything", [](Settings &s) {
        s.exposure = 0.3f; s.temperature = -15; s.contrast = 25; s.highlights = -40; s.shadows = 35;
        s.whites = 10; s.blacks = -10; s.clarity = 30; s.texture = 20; s.dehaze = 25; s.vibrance = 30;
        s.saturation = 10; s.mixHue[3] = 20; s.cgSat[1] = 20; s.cgHue[1] = 30; s.sharpAmount = 60;
        s.nrLum = 30; s.nrColor = 30; s.vigAmount = -30;
        s.curveGreen = {{0, 0}, {0.5f, 0.45f}, {1, 1}};
    });
    return v;
}

static bool cpuEngine(const Settings &s, Buffer &b, const Frame &f, const ToneLuts &t, const Target &tg)
{
    process(s, b, f, t, tg);
    return true;
}

static int checkBackend(const char *label, gpu::Backend &be)
{
    int failures = 0;
    const Image im = synthetic(173, 131);
    Engine engine = [&](const Settings &s, Buffer &b, const Frame &f, const ToneLuts &t, const Target &tg) {
        gpu::Pipeline pipe(be);
        return pipe.run(s, b, f, t, tg);
    };
    for (const Case &c : cases()) {
        for (int lod : {0, 2}) {
            for (int tile : {0, 64}) {
                Image ref, got;
                render(cpuEngine, c.s, im, tile, lod, ref);
                if (!render(engine, c.s, im, tile, lod, got)) {
                    std::printf("FAIL %s: %s lod=%d tile=%d: the backend failed\n", label, c.name.c_str(), lod, tile);
                    failures++;
                    continue;
                }
                const Diff d = compare(ref, got);
                const Diff effect = compare(im, ref);   // the case must change the image
                // 8-bit images: a difference below half a level never shows
                const bool ok = !d.nan && effect.max > 0.02f && (c.noisy ? (d.mean < 1.0f / 255.0f && d.over < 0.01)
                                                   : (d.max < 2.0f / 255.0f && d.over < 0.002));
                std::printf("%s %s: %-24s lod=%d tile=%-3d max=%.5f mean=%.6f >1/255: %.3f%% (effect %.3f)%s\n",
                            ok ? "ok  " : "FAIL", label, c.name.c_str(), lod, tile, d.max, d.mean, d.over * 100, effect.max,
                            d.nan ? " NaN!" : "");
                if (!ok) failures++;
            }
        }
    }
    return failures;
}

static void bench(const char *label, gpu::Backend &be, int size)
{
    const Image im = synthetic(size, size);
    Settings s = cases().back().s;
    auto time = [&](const Engine &e) {
        Image out;
        const auto t0 = std::chrono::steady_clock::now();
        render(e, s, im, 512, 0, out);
        return std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
    };
    Engine engine = [&](const Settings &st, Buffer &b, const Frame &f, const ToneLuts &t, const Target &tg) {
        gpu::Pipeline pipe(be);
        return pipe.run(st, b, f, t, tg);
    };
    time(engine);   // warm-up (shader compilation)
    const double cpu = time(cpuEngine), g = time(engine);
    std::printf("bench %s %dx%d, 512 tiles, everything on: cpu (1 thread) %.3f s, %s %.3f s\n", label, size, size,
                cpu, label, g);
}

int main(int argc, char **argv)
{
    bool emuOn = false, d3d = false, warp = false;
    int benchSize = 0;
    for (int i = 1; i < argc; i++) {
        const std::string a = argv[i];
        if (a == "emu") emuOn = true;
        else if (a == "d3d11") d3d = true;
        else if (a == "warp") warp = true;
        else if (a.rfind("bench=", 0) == 0) benchSize = std::atoi(a.c_str() + 6);
    }
    if (!emuOn && !d3d) emuOn = true;
    (void)warp;
    int failures = 0;
    if (emuOn) {
        EmuBackend be;
        failures += checkBackend("emu", be);
        std::printf("emu: %d dispatches\n", be.dispatches);
        if (benchSize > 0) bench("emu", be, benchSize);
    }
    if (d3d) {
#ifdef PS_TEST_D3D11
        std::string info;
        const auto t0 = std::chrono::steady_clock::now();
        gpu::D3D11Backend *be = gpu::D3D11Backend::create(warp, &info);
        std::printf("d3d11: %s (device + %d shaders: %.3f s)\n", info.c_str(), int(gpu::KernelCount),
                    std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count());
        if (!be) {
            std::printf("FAIL d3d11: no device\n");
            failures++;
        } else {
            failures += checkBackend(warp ? "warp" : "d3d11", *be);
            if (benchSize > 0) bench(warp ? "warp" : "d3d11", *be, benchSize);
            std::printf("d3d11 last error: %s\n", be->lastError().c_str());
            delete be;
        }
#else
        std::printf("FAIL: built without PS_TEST_D3D11\n");
        failures++;
#endif
    }
    std::printf("%s (%d failures)\n", failures ? "FAILED" : "PASSED", failures);
    return failures ? 1 : 0;
}
