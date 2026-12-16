#!/usr/bin/env python3
"""Exports Big-LaMa (Suvorov et al. 2021, Apache-2.0) to ONNX that takes an
image of ANY size (a multiple of 8), for Krita PS's AI Content-Aware Fill.

The official ONNX exports are fixed to 512 x 512 because LaMa's Fourier units
use torch.fft, which the exporter cannot write with a free size. Here every
FourierUnit computes its 2-D real FFT and inverse FFT as matrix products with
DFT matrices built from the size of the input at run time (cos / sin of an
outer product of ranges): plain MatMul / Cos / Sin in ONNX, any size, any
execution provider (CPU, DirectML).

Inputs:  image [1,3,H,W] RGB 0..1, mask [1,1,H,W] (1 = fill); H, W multiples of 8.
Output:  output [1,3,H,W] RGB 0..255 (the whole image as the network made it).

usage: export_lama.py <lama repo> <big-lama.pt (TorchScript) | big-lama dir (config.yaml, models/best.ckpt)> <out.onnx>
"""
import math
import sys
import types

import numpy as np
import torch
import torch.nn as nn


def stub_modules():
    """kornia / pytorch_lightning are imported by LaMa's modules but not used by the generator"""
    for name in ("kornia", "kornia.geometry", "kornia.geometry.transform", "pytorch_lightning"):
        if name not in sys.modules:
            try:
                __import__(name)
            except Exception:
                m = types.ModuleType(name)
                m.rotate = lambda *a, **k: None
                m.seed_everything = lambda *a, **k: None
                sys.modules[name] = m


def dft_mats(n, half, like):
    """cos / sin of 2*pi*i*k/n for i < n, k < n (or n//2+1 if half)"""
    k_count = n // 2 + 1 if half else n
    i = torch.arange(n, device=like.device).to(like.dtype)
    k = torch.arange(k_count, device=like.device).to(like.dtype)
    ang = (2.0 * math.pi / n) * torch.outer(i, k)
    return torch.cos(ang), torch.sin(ang)


def rfft2_ortho(x):
    """x [..., H, W] real -> (re, im) [..., H, W//2+1], like torch.fft.rfftn(dim=(-2,-1), norm='ortho')"""
    H, W = x.shape[-2], x.shape[-1]
    cw, sw = dft_mats(W, True, x)              # [W, K]
    re1 = x @ cw
    im1 = -(x @ sw)
    ch, sh = dft_mats(H, False, x)             # [H, H] (symmetric)
    # along H: Y[m] = sum_h X[h] e^{-2 pi i h m / H}
    re = torch.matmul(ch, re1) + torch.matmul(sh, im1)
    im = torch.matmul(ch, im1) - torch.matmul(sh, re1)
    scale = 1.0 / torch.sqrt(torch.tensor(float(1), dtype=x.dtype) * H * W)
    return re * scale, im * scale


def irfft2_ortho(re, im, H, W):
    """inverse of rfft2_ortho, like torch.fft.irfftn(s=(H, W), dim=(-2,-1), norm='ortho')"""
    ch, sh = dft_mats(H, False, re)
    # along H, inverse: Z[h] = sum_m Y[m] e^{+2 pi i h m / H}
    zr = torch.matmul(ch, re) - torch.matmul(sh, im)
    zi = torch.matmul(ch, im) + torch.matmul(sh, re)
    # along W from the half spectrum: x[w] = sum_k c_k (Zr cos - Zi sin)
    K = W // 2 + 1
    k = torch.arange(K, device=re.device).to(re.dtype)
    wv = torch.arange(W, device=re.device).to(re.dtype)
    ang = (2.0 * math.pi / W) * torch.outer(k, wv)          # [K, W]
    # c_0 = 1, c_{W/2} = 1 (W even), else 2 - as tensor operations, so that
    # the exported graph follows the size
    even = (1 - (W % 2)) * 1.0
    weight = 2.0 - (k == 0).to(re.dtype) - (k == (W // 2)).to(re.dtype) * even
    cos_kw = torch.cos(ang) * weight[:, None]
    sin_kw = torch.sin(ang) * weight[:, None]
    out = zr @ cos_kw - zi @ sin_kw
    scale = 1.0 / torch.sqrt(torch.tensor(float(1), dtype=re.dtype) * H * W)
    return out * scale


def fourier_unit_forward(self, x):
    batch = x.shape[0]
    if self.spatial_scale_factor is not None:
        orig_size = x.shape[-2:]
        x = nn.functional.interpolate(x, scale_factor=self.spatial_scale_factor,
                                      mode=self.spatial_scale_mode, align_corners=False)
    H, W = x.shape[-2], x.shape[-1]
    re, im = rfft2_ortho(x)                                   # (b, c, h, w/2+1)
    ffted = torch.stack((re, im), dim=2)                      # (b, c, 2, h, w/2+1)
    ffted = ffted.reshape(batch, -1, ffted.shape[-2], ffted.shape[-1])
    if self.spectral_pos_encoding:
        height, width = ffted.shape[-2:]
        coords_vert = torch.linspace(0, 1, height)[None, None, :, None].expand(batch, 1, height, width).to(ffted)
        coords_hor = torch.linspace(0, 1, width)[None, None, None, :].expand(batch, 1, height, width).to(ffted)
        ffted = torch.cat((coords_vert, coords_hor, ffted), dim=1)
    if self.use_se:
        ffted = self.se(ffted)
    ffted = self.conv_layer(ffted)
    ffted = self.relu(self.bn(ffted))
    ffted = ffted.reshape(batch, -1, 2, ffted.shape[-2], ffted.shape[-1])
    output = irfft2_ortho(ffted[:, :, 0], ffted[:, :, 1], H, W)
    if self.spatial_scale_factor is not None:
        output = nn.functional.interpolate(output, size=orig_size, mode=self.spatial_scale_mode, align_corners=False)
    return output


class Inpaint(nn.Module):
    def __init__(self, generator):
        super().__init__()
        self.generator = generator

    def forward(self, image, mask):
        x = torch.cat([image * (1 - mask), mask], dim=1)
        return self.generator(x) * 255.0


# Big-LaMa's generator (configs/training/big-lama: ffc_resnet_075 with 18 blocks)
BIG_LAMA = dict(input_nc=4, output_nc=3, ngf=64, n_downsampling=3, n_blocks=18, add_out_act="sigmoid",
                init_conv_kwargs=dict(ratio_gin=0, ratio_gout=0, enable_lfu=False),
                downsample_conv_kwargs=dict(ratio_gin=0, ratio_gout=0, enable_lfu=False),
                resnet_conv_kwargs=dict(ratio_gin=0.75, ratio_gout=0.75, enable_lfu=False))


def main():
    lama_repo, model_src, out = sys.argv[1:4]
    sys.path.insert(0, lama_repo)
    stub_modules()
    from saicinpainting.training.modules import ffc

    # the generator as trained: from the TorchScript release of Big-LaMa
    # (its weights, the same network), or from the original checkpoint
    if model_src.endswith(".pt"):
        gen_cfg = dict(BIG_LAMA)
        weights = torch.jit.load(model_src, map_location="cpu").state_dict()
    else:
        from omegaconf import OmegaConf
        cfg = OmegaConf.load(model_src + "/config.yaml")
        gen_cfg = OmegaConf.to_container(cfg.generator, resolve=True)
        gen_cfg.pop("kind")
        weights = torch.load(model_src + "/models/best.ckpt", map_location="cpu", weights_only=False)["state_dict"]
    generator = ffc.FFCResNetGenerator(**gen_cfg)
    state = {k[len("generator."):]: v for k, v in weights.items() if k.startswith("generator.")}
    generator.load_state_dict(state)
    generator.eval()
    model = Inpaint(generator).eval()

    # the DFT by matrices against torch.fft
    torch.manual_seed(0)
    for (h, w) in ((64, 64), (40, 72), (33, 50)):
        x = torch.randn(2, 3, h, w)
        ref = torch.fft.rfftn(x, dim=(-2, -1), norm="ortho")
        re, im = rfft2_ortho(x)
        err_f = max((re - ref.real).abs().max().item(), (im - ref.imag).abs().max().item())
        back = irfft2_ortho(re, im, h, w)
        err_b = (back - x).abs().max().item()
        print("dft check %dx%d: forward %.2e, round trip %.2e" % (h, w, err_f, err_b))
        assert err_f < 1e-3 and err_b < 1e-3

    rng = np.random.default_rng(1)
    image = torch.from_numpy(rng.random((1, 3, 256, 320), dtype=np.float32))
    mask = torch.zeros(1, 1, 256, 320)
    mask[:, :, 80:180, 100:220] = 1
    with torch.no_grad():
        reference = model(image, mask)
        ffc.FourierUnit.forward = fourier_unit_forward
        patched = model(image, mask)
    print("model with matrix DFT vs torch.fft: max diff %.4f (0..255)" % (patched - reference).abs().max().item())
    assert (patched - reference).abs().max().item() < 1.0

    torch.onnx.export(model, (image, mask), out, opset_version=17,
                      input_names=["image", "mask"], output_names=["output"],
                      dynamic_axes={"image": {2: "height", 3: "width"},
                                    "mask": {2: "height", 3: "width"},
                                    "output": {2: "height", 3: "width"}},
                      do_constant_folding=True, dynamo=False)

    import onnxruntime as ort
    sess = ort.InferenceSession(out, providers=["CPUExecutionProvider"])
    for (h, w) in ((256, 320), (512, 768), (1024, 640)):
        img = rng.random((1, 3, h, w), dtype=np.float32)
        m = np.zeros((1, 1, h, w), np.float32)
        m[:, :, h // 3: h // 3 * 2, w // 4: w // 2] = 1
        got = sess.run(None, {"image": img, "mask": m})[0]
        with torch.no_grad():
            want = model(torch.from_numpy(img), torch.from_numpy(m)).numpy()
        print("onnx %dx%d: shape %s, max diff %.4f" % (h, w, got.shape, np.abs(got - want).max()))
        assert got.shape == want.shape and np.abs(got - want).max() < 1.0
    print("ok:", out)


if __name__ == "__main__":
    main()
