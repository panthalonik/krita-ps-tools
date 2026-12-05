/*
 *  Camera Raw Filter on the GPU: the Direct3D 11 backend (Windows).
 *
 *  Compute shaders (cs_5_0, feature level 11_0: any DirectX 11 GPU, and WARP,
 *  Windows' software rasterizer, which the tests use on machines without a
 *  GPU). Krita's canvas keeps its own device (ANGLE); this one is separate
 *  and only computes.
 *
 *  d3d11.dll, dxgi.dll and d3dcompiler_47.dll are loaded at run time (all
 *  three come with Windows 10 / 11, Krita ships d3dcompiler_47.dll as well):
 *  nothing to link, and without them the filter just stays on the CPU.
 *  The shaders are compiled on first use and kept in
 *  %LOCALAPPDATA%\krita-ps\shaders (compiling takes a moment, loading not).
 *
 *  Plain C++ and Win32, no Krita / Qt dependencies (the tests use it too).
 *
 *  SPDX-License-Identifier: GPL-2.0-or-later
 */
#ifndef PS_CAMERARAW_D3D11_H
#define PS_CAMERARAW_D3D11_H

#include "ps_cameraraw_gpu.h"

#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <d3d11.h>
#include <d3dcompiler.h>
#include <dxgi.h>

#include <cstdio>
#include <string>
#include <vector>

namespace ps {
namespace cr {
namespace gpu {

namespace d3d11detail {

// The HLSL side of ps_cameraraw_gpu_kernels.h
static const char *const kPrelude =
    "#define FN\n"
    "#define OUTF out float\n"
    "#define OUTI out int\n"
    "#define INOUTF inout float\n"
    "#define PS_PIXEL const int W = PSI(0); const int H = PSI(1); const int x = int(tid.x); "
    "const int y = int(tid.y); if (x >= W || y >= H) return; const int i = y * W + x;\n"
    "cbuffer Params : register(b0) { int4 Pi[4]; float4 Pf[32]; };\n"
    "int psi(int k) { int4 v = Pi[k >> 2]; int c = k & 3; return c == 0 ? v.x : (c == 1 ? v.y : (c == 2 ? v.z : v.w)); }\n"
    "float psf(int k) { float4 v = Pf[k >> 2]; int c = k & 3; return c == 0 ? v.x : (c == 1 ? v.y : (c == 2 ? v.z : v.w)); }\n"
    "#define PSI(k) psi(k)\n"
    "#define PSF(k) psf(k)\n"
    "RWStructuredBuffer<float> B0 : register(u0);\n"
    "RWStructuredBuffer<float> B1 : register(u1);\n"
    "RWStructuredBuffer<float> B2 : register(u2);\n"
    "RWStructuredBuffer<float> B3 : register(u3);\n"
    "RWStructuredBuffer<float> B4 : register(u4);\n"
    "RWStructuredBuffer<float> B5 : register(u5);\n"
    "RWStructuredBuffer<float> B6 : register(u6);\n"
    "RWStructuredBuffer<float> B7 : register(u7);\n";

#define PS_GPU_COMMON(...) static const char *const kCommon = #__VA_ARGS__;
#define PS_GPU_KERNEL(name, ...)
#include "ps_cameraraw_gpu_kernels.h"
#undef PS_GPU_COMMON
#undef PS_GPU_KERNEL

struct KernelText {
    const char *name;
    const char *body;
};
#define PS_GPU_COMMON(...)
#define PS_GPU_KERNEL(name, ...) {#name, #__VA_ARGS__},
static const KernelText kKernels[] = {
#include "ps_cameraraw_gpu_kernels.h"
};
#undef PS_GPU_COMMON
#undef PS_GPU_KERNEL

template<class T>
inline void release(T *&p)
{
    if (p) p->Release();
    p = nullptr;
}

inline unsigned long long fnv1a(const std::string &s)
{
    unsigned long long h = 1469598103934665603ull;
    for (unsigned char c : s) {
        h ^= c;
        h *= 1099511628211ull;
    }
    return h;
}

typedef HRESULT(WINAPI *CompileFn)(LPCVOID, SIZE_T, LPCSTR, const D3D_SHADER_MACRO *, ID3DInclude *, LPCSTR,
                                   LPCSTR, UINT, UINT, ID3DBlob **, ID3DBlob **);
typedef HRESULT(WINAPI *CreateFactoryFn)(REFIID, void **);

inline std::string narrow(const wchar_t *w)
{
    std::string s;
    for (; *w; w++) s += (*w < 128) ? char(*w) : '?';
    return s;
}

} // namespace d3d11detail

class D3D11Backend : public Backend
{
public:
    /// The device on the hardware adapter with the most video memory (none:
    /// nullptr), or on WARP. info: the adapter's name, or why it failed.
    static D3D11Backend *create(bool warp, std::string *info)
    {
        D3D11Backend *b = new D3D11Backend();
        std::string why;
        if (!b->init(warp, why)) {
            if (info) *info = why;
            delete b;
            return nullptr;
        }
        // every shader now (from the cache: milliseconds; the first time
        // about a second): a compiler problem means the CPU from the start,
        // not a failure in the middle of a render
        for (int k = 0; k < KernelCount; k++) {
            if (!b->shader(k)) {
                if (info) *info = b->m_error;
                delete b;
                return nullptr;
            }
        }
        if (info) *info = b->m_adapter;
        return b;
    }

    ~D3D11Backend() override
    {
        using d3d11detail::release;
        for (Plane &p : m_planes) {
            release(p.uav);
            release(p.buf);
        }
        release(m_staging);
        release(m_params);
        for (ID3D11ComputeShader *&s : m_shaders) release(s);
        release(m_ctx);
        release(m_dev);
    }

    const std::string &adapter() const { return m_adapter; }
    const std::string &lastError() const { return m_error; }
    /// A device error (removed, hung): the backend can not be used any more.
    bool broken() const { return m_broken; }

    bool begin(size_t n) override
    {
        if (m_broken) return false;
        if (n > m_capacity) {
            // grow by a margin: tiles differ a little in size
            const size_t cap = n + n / 4;
            if (cap * 4 > size_t(0x7fffffff)) return fail("plane too big");
            using d3d11detail::release;
            for (Plane &p : m_planes) {
                release(p.uav);
                release(p.buf);
            }
            release(m_staging);
            m_capacity = cap;
            D3D11_BUFFER_DESC d = {};
            d.ByteWidth = UINT(cap * 4);
            d.Usage = D3D11_USAGE_STAGING;
            d.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
            if (FAILED(m_dev->CreateBuffer(&d, nullptr, &m_staging))) return fail("staging buffer");
        }
        return true;
    }

    bool upload(int plane, const float *src, size_t n) override
    {
        Plane *p = at(plane);
        if (!p) return false;
        D3D11_BOX box = {0, 0, 0, UINT(n * 4), 1, 1};
        m_ctx->UpdateSubresource(p->buf, 0, &box, src, 0, 0);
        return true;
    }

    bool download(int plane, float *dst, size_t n) override
    {
        Plane *p = at(plane);
        if (!p) return false;
        D3D11_BOX box = {0, 0, 0, UINT(n * 4), 1, 1};
        m_ctx->CopySubresourceRegion(m_staging, 0, 0, 0, 0, p->buf, 0, &box);
        D3D11_MAPPED_SUBRESOURCE m = {};
        const HRESULT hr = m_ctx->Map(m_staging, 0, D3D11_MAP_READ, 0, &m);
        if (FAILED(hr)) return fail("map", hr);
        std::memcpy(dst, m.pData, n * 4);
        m_ctx->Unmap(m_staging, 0);
        return true;
    }

    bool dispatch(int kernel, int w, int h, const Params &par, const int *planes, int count) override
    {
        if (m_broken || w <= 0 || h <= 0) return !m_broken;
        ID3D11ComputeShader *cs = shader(kernel);
        if (!cs) return false;
        ID3D11UnorderedAccessView *uavs[MaxBindings] = {};
        for (int k = 0; k < count && k < MaxBindings; k++) {
            if (planes[k] < 0) continue;
            Plane *p = at(planes[k]);
            if (!p) return false;
            uavs[k] = p->uav;
        }
        D3D11_MAPPED_SUBRESOURCE m = {};
        const HRESULT hr = m_ctx->Map(m_params, 0, D3D11_MAP_WRITE_DISCARD, 0, &m);
        if (FAILED(hr)) return fail("constant buffer", hr);
        std::memcpy(m.pData, &par, sizeof(Params));
        m_ctx->Unmap(m_params, 0);
        m_ctx->CSSetShader(cs, nullptr, 0);
        m_ctx->CSSetConstantBuffers(0, 1, &m_params);
        m_ctx->CSSetUnorderedAccessViews(0, MaxBindings, uavs, nullptr);
        m_ctx->Dispatch(UINT((w + 15) / 16), UINT((h + 15) / 16), 1);
        if (++m_sinceFlush >= 64) {
            // keep the queue short: the GPU starts while the rest is recorded
            m_ctx->Flush();
            m_sinceFlush = 0;
        }
        return true;
    }

    void end() override
    {
        ID3D11UnorderedAccessView *none[MaxBindings] = {};
        m_ctx->CSSetUnorderedAccessViews(0, MaxBindings, none, nullptr);
        m_ctx->CSSetShader(nullptr, nullptr, 0);
        const HRESULT reason = m_dev->GetDeviceRemovedReason();
        if (FAILED(reason)) fail("device removed", reason);
    }

private:
    struct Plane {
        ID3D11Buffer *buf = nullptr;
        ID3D11UnorderedAccessView *uav = nullptr;
    };

    D3D11Backend() : m_shaders(KernelCount, nullptr), m_planes(MaxPlanes) {}

    bool fail(const char *what, HRESULT hr = S_OK)
    {
        char text[160];
        std::snprintf(text, sizeof(text), "%s (0x%08lx)", what, (unsigned long)hr);
        m_error = text;
        if (m_dev && FAILED(m_dev->GetDeviceRemovedReason())) m_broken = true;
        return false;
    }

    Plane *at(int plane)
    {
        if (m_broken || plane < 0 || plane >= MaxPlanes || !m_capacity) return nullptr;
        Plane &p = m_planes[plane];
        if (p.buf) return &p;
        D3D11_BUFFER_DESC d = {};
        d.ByteWidth = UINT(m_capacity * 4);
        d.Usage = D3D11_USAGE_DEFAULT;
        d.BindFlags = D3D11_BIND_UNORDERED_ACCESS;
        d.MiscFlags = D3D11_RESOURCE_MISC_BUFFER_STRUCTURED;
        d.StructureByteStride = 4;
        HRESULT hr = m_dev->CreateBuffer(&d, nullptr, &p.buf);
        if (FAILED(hr)) {
            fail("plane buffer (out of video memory?)", hr);
            return nullptr;
        }
        D3D11_UNORDERED_ACCESS_VIEW_DESC u = {};
        u.Format = DXGI_FORMAT_UNKNOWN;
        u.ViewDimension = D3D11_UAV_DIMENSION_BUFFER;
        u.Buffer.FirstElement = 0;
        u.Buffer.NumElements = UINT(m_capacity);
        hr = m_dev->CreateUnorderedAccessView(p.buf, &u, &p.uav);
        if (FAILED(hr)) {
            d3d11detail::release(p.buf);
            fail("plane view", hr);
            return nullptr;
        }
        return &p;
    }

    bool init(bool warp, std::string &why)
    {
        HMODULE d3d = LoadLibraryW(L"d3d11.dll");
        HMODULE dxgi = LoadLibraryW(L"dxgi.dll");
        HMODULE comp = LoadLibraryW(L"d3dcompiler_47.dll");
        if (!d3d || !dxgi || !comp) {
            why = "d3d11 / dxgi / d3dcompiler_47 not found";
            return false;
        }
        auto create = reinterpret_cast<PFN_D3D11_CREATE_DEVICE>(
            reinterpret_cast<void *>(GetProcAddress(d3d, "D3D11CreateDevice")));
        auto factoryFn = reinterpret_cast<d3d11detail::CreateFactoryFn>(
            reinterpret_cast<void *>(GetProcAddress(dxgi, "CreateDXGIFactory1")));
        m_compile = reinterpret_cast<d3d11detail::CompileFn>(
            reinterpret_cast<void *>(GetProcAddress(comp, "D3DCompile")));
        if (!create || !factoryFn || !m_compile) {
            why = "Direct3D entry points missing";
            return false;
        }
        const D3D_FEATURE_LEVEL level = D3D_FEATURE_LEVEL_11_0;
        IDXGIAdapter1 *best = nullptr;
        if (!warp) {
            IDXGIFactory1 *factory = nullptr;
            if (FAILED(factoryFn(__uuidof(IDXGIFactory1), reinterpret_cast<void **>(&factory)))) {
                why = "no DXGI factory";
                return false;
            }
            SIZE_T bestMemory = 0;
            IDXGIAdapter1 *a = nullptr;
            for (UINT i = 0; factory->EnumAdapters1(i, &a) != DXGI_ERROR_NOT_FOUND; i++) {
                DXGI_ADAPTER_DESC1 desc = {};
                a->GetDesc1(&desc);
                // software adapters (Microsoft Basic Render Driver = WARP)
                // are slower than the CPU code
                const bool software = (desc.Flags & DXGI_ADAPTER_FLAG_SOFTWARE) || desc.VendorId == 0x1414;
                if (!software && desc.DedicatedVideoMemory > bestMemory) {
                    if (best) best->Release();
                    best = a;
                    bestMemory = desc.DedicatedVideoMemory;
                    m_adapter = d3d11detail::narrow(desc.Description);
                } else {
                    a->Release();
                }
            }
            factory->Release();
            if (!best) {
                why = "no hardware GPU";
                return false;
            }
        }
        D3D_FEATURE_LEVEL got = D3D_FEATURE_LEVEL_11_0;
        const HRESULT hr = create(best, warp ? D3D_DRIVER_TYPE_WARP : D3D_DRIVER_TYPE_UNKNOWN, nullptr, 0,
                                  &level, 1, D3D11_SDK_VERSION, &m_dev, &got, &m_ctx);
        if (best) best->Release();
        if (FAILED(hr) || !m_dev || !m_ctx) {
            char text[96];
            std::snprintf(text, sizeof(text), "no Direct3D 11 device (0x%08lx)", (unsigned long)hr);
            why = text;
            return false;
        }
        if (warp) m_adapter = "WARP (software)";
        D3D11_BUFFER_DESC d = {};
        d.ByteWidth = UINT((sizeof(Params) + 15) / 16 * 16);
        d.Usage = D3D11_USAGE_DYNAMIC;
        d.BindFlags = D3D11_BIND_CONSTANT_BUFFER;
        d.CPUAccessFlags = D3D11_CPU_ACCESS_WRITE;
        if (FAILED(m_dev->CreateBuffer(&d, nullptr, &m_params))) {
            why = "no constant buffer";
            return false;
        }
        cacheDir();
        return true;
    }

    void cacheDir()
    {
        wchar_t base[MAX_PATH];
        const DWORD len = GetEnvironmentVariableW(L"LOCALAPPDATA", base, MAX_PATH);
        if (!len || len >= MAX_PATH) return;
        std::wstring dir = std::wstring(base) + L"\\krita-ps";
        CreateDirectoryW(dir.c_str(), nullptr);
        dir += L"\\shaders";
        CreateDirectoryW(dir.c_str(), nullptr);
        m_cacheDir = dir;
    }

    /// The kernel's compiled shader: from the cache, or compiled now.
    ID3D11ComputeShader *shader(int kernel)
    {
        if (kernel < 0 || kernel >= KernelCount) return nullptr;
        if (m_shaders[kernel]) return m_shaders[kernel];
        const d3d11detail::KernelText &kt = d3d11detail::kKernels[kernel];
        const std::string src = std::string(d3d11detail::kPrelude) + d3d11detail::kCommon +
                                "\n[numthreads(16, 16, 1)] void " + kt.name +
                                "(uint3 tid : SV_DispatchThreadID)\n" + kt.body + "\n";
        const UINT flags = D3DCOMPILE_OPTIMIZATION_LEVEL3;
        char key[64];
        std::snprintf(key, sizeof(key), "%016llx-%x", d3d11detail::fnv1a(src), flags);
        std::wstring file;
        if (!m_cacheDir.empty()) {
            file = m_cacheDir + L"\\cr-";
            for (const char *c = key; *c; c++) file += wchar_t(*c);
            file += L".cso";
        }
        std::vector<char> code;
        if (!file.empty()) {
            FILE *f = _wfopen(file.c_str(), L"rb");
            if (f) {
                std::fseek(f, 0, SEEK_END);
                const long size = std::ftell(f);
                std::fseek(f, 0, SEEK_SET);
                if (size > 0) {
                    code.resize(size_t(size));
                    if (std::fread(code.data(), 1, code.size(), f) != code.size()) code.clear();
                }
                std::fclose(f);
            }
        }
        ID3D11ComputeShader *cs = nullptr;
        if (!code.empty() && FAILED(m_dev->CreateComputeShader(code.data(), code.size(), nullptr, &cs))) {
            cs = nullptr;   // a stale cache file: compile again
        }
        if (!cs) {
            ID3DBlob *blob = nullptr, *errors = nullptr;
            const HRESULT hr = m_compile(src.data(), src.size(), kt.name, nullptr, nullptr, kt.name, "cs_5_0",
                                         flags, 0, &blob, &errors);
            if (FAILED(hr) || !blob) {
                m_error = std::string("compiling ") + kt.name + ": " +
                          (errors ? std::string(static_cast<const char *>(errors->GetBufferPointer()),
                                                errors->GetBufferSize())
                                  : std::string("failed"));
                d3d11detail::release(errors);
                d3d11detail::release(blob);
                return nullptr;
            }
            d3d11detail::release(errors);
            const HRESULT hc = m_dev->CreateComputeShader(blob->GetBufferPointer(), blob->GetBufferSize(),
                                                          nullptr, &cs);
            if (SUCCEEDED(hc) && !file.empty()) {
                // write next to it, then rename: never a half written file
                const std::wstring tmp = file + L".tmp";
                FILE *f = _wfopen(tmp.c_str(), L"wb");
                if (f) {
                    const bool okw = std::fwrite(blob->GetBufferPointer(), 1, blob->GetBufferSize(), f) ==
                                     blob->GetBufferSize();
                    std::fclose(f);
                    if (!okw || !MoveFileExW(tmp.c_str(), file.c_str(), MOVEFILE_REPLACE_EXISTING)) {
                        DeleteFileW(tmp.c_str());
                    }
                }
            }
            d3d11detail::release(blob);
            if (FAILED(hc)) {
                fail("creating a shader", hc);
                return nullptr;
            }
        }
        m_shaders[kernel] = cs;
        return cs;
    }

    ID3D11Device *m_dev = nullptr;
    ID3D11DeviceContext *m_ctx = nullptr;
    ID3D11Buffer *m_params = nullptr;
    ID3D11Buffer *m_staging = nullptr;
    std::vector<ID3D11ComputeShader *> m_shaders;
    std::vector<Plane> m_planes;
    size_t m_capacity = 0;
    int m_sinceFlush = 0;
    bool m_broken = false;
    std::string m_adapter, m_error;
    std::wstring m_cacheDir;
    d3d11detail::CompileFn m_compile = nullptr;
};

} // namespace gpu
} // namespace cr
} // namespace ps

#endif
