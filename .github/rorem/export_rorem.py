#!/usr/bin/env python3
"""
Krita PS: RORem (Robust Object Remover, Li et al. 2025; Apache-2.0) for the
Content-Aware Fill / Remove of Krita, as ONNX models run by ONNX Runtime
(DirectML on the GPU) inside Krita - KisPsAiInpaint.

RORem is an SDXL-inpainting UNet fine-tuned for object removal; the 4-step
version adds an LCM LoRA. Exported here:

  rorem_unet.onnx (+ rorem_unet.onnx.data)  fp16, LoRA fused, the prompt's
      embeddings built in; inputs  sample [1, 9, h, w] (latents, mask,
      masked image latents), timestep [1] (float), time_ids [1, 6];
      output  noise [1, 4, h, w]
  rorem_vae_encoder.onnx   fp16 (sdxl-vae-fp16-fix)  image [1, 3, H, W] in
      -1..1 -> latent mean [1, 4, H/8, W/8] (not scaled)
  rorem_vae_decoder.onnx   fp16  latents [1, 4, h, w] (already divided by
      the scaling factor) -> image [1, 3, H, W] in -1..1
  rorem.json               the schedule (per step: timestep, alphas, LCM
      scalings, noise or not), the scaling factor, sizes and SHA-256 of
      the files

The pipeline Krita runs (KisPsAiInpaint.cpp) is the one of diffusers'
StableDiffusionXLInpaintPipeline with its Euler scheduler (or LCM), strength
0.99, guidance 1, latents from the VAE's mean; reimplemented in numpy here
(reference_pipeline) and checked against diffusers on the same noise. The
schedules (12, 20, 30 steps) go into rorem.json as numbers of one form for
any scheduler (see schedule()).

--tiny builds random small models (no downloads) to test this script.
"""

import argparse
import hashlib
import json
import math
import os
import sys
import time

import numpy as np
import torch

PROMPT = ("4K, high quality, masterpiece, Highly detailed, Sharp focus, Professional, "
          "photorealistic, realistic")
STRENGTH = 0.99


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


# ----------------------------------------------------------------- models

def tiny_pipeline():
    from diffusers import (AutoencoderKL, LCMScheduler, StableDiffusionXLInpaintPipeline,
                           UNet2DConditionModel)
    from transformers import (CLIPTextConfig, CLIPTextModel, CLIPTextModelWithProjection,
                              CLIPTokenizer)
    torch.manual_seed(0)
    unet = UNet2DConditionModel(
        sample_size=32, in_channels=9, out_channels=4, layers_per_block=1,
        block_out_channels=(32, 64), down_block_types=("DownBlock2D", "CrossAttnDownBlock2D"),
        up_block_types=("CrossAttnUpBlock2D", "UpBlock2D"), attention_head_dim=(2, 4),
        use_linear_projection=True, addition_embed_type="text_time",
        addition_time_embed_dim=8, transformer_layers_per_block=(1, 2),
        projection_class_embeddings_input_dim=80, cross_attention_dim=64)
    vae = AutoencoderKL(block_out_channels=[32, 64], in_channels=3, out_channels=3,
                        down_block_types=["DownEncoderBlock2D", "DownEncoderBlock2D"],
                        up_block_types=["UpDecoderBlock2D", "UpDecoderBlock2D"],
                        latent_channels=4, sample_size=128, scaling_factor=0.13025)
    cfg = CLIPTextConfig(bos_token_id=0, eos_token_id=2, hidden_size=32, intermediate_size=37,
                         layer_norm_eps=1e-05, num_attention_heads=4, num_hidden_layers=5,
                         pad_token_id=1, vocab_size=1000, hidden_act="gelu", projection_dim=32)
    te = CLIPTextModel(cfg)
    te2 = CLIPTextModelWithProjection(cfg)
    tok = CLIPTokenizer.from_pretrained("hf-internal-testing/tiny-random-clip") \
        if os.environ.get("TINY_TOKENIZER") else None
    sched = LCMScheduler(beta_start=0.00085, beta_end=0.012, beta_schedule="scaled_linear",
                         timestep_spacing="leading", steps_offset=1)
    pipe = StableDiffusionXLInpaintPipeline(vae=vae, text_encoder=te, text_encoder_2=te2,
                                            tokenizer=tok, tokenizer_2=tok, unet=unet,
                                            scheduler=sched, requires_aesthetics_score=False)
    return pipe


def real_pipeline(args):
    """RORem's UNet (with the LCM LoRA fused in, if given), the SDXL-inpainting
    VAE, text encoders and scheduler; the prompt's embeddings computed, then
    the text encoders let go (the runner has 16 GB, and swap)"""
    from diffusers import (AutoencoderKL, LCMScheduler, StableDiffusionXLInpaintPipeline,
                           UNet2DConditionModel)
    import gc
    unet = UNet2DConditionModel.from_pretrained(args.unet, torch_dtype=torch.float32)
    log("RORem UNet", args.unet, sum(p.numel() for p in unet.parameters()) / 1e9, "G params")
    vae = AutoencoderKL.from_pretrained(args.base, subfolder="vae", torch_dtype=torch.float32)
    pipe = StableDiffusionXLInpaintPipeline.from_pretrained(
        args.base, unet=unet, vae=vae, torch_dtype=torch.float32)
    prompt_embeds, _, pooled, _ = pipe.encode_prompt(
        PROMPT, device="cpu", num_images_per_prompt=1, do_classifier_free_guidance=False)
    pipe.text_encoder = None
    pipe.text_encoder_2 = None
    gc.collect()
    if args.scheduler == "lcm":
        pipe.scheduler = LCMScheduler.from_config(pipe.scheduler.config)
    if args.lora:
        log("LCM LoRA", args.lora)
        path, name = args.lora, None
        if os.path.isfile(path):
            path, name = os.path.dirname(path), os.path.basename(path)
        else:
            files = [f for f in os.listdir(path) if f.endswith(".safetensors")]
            if len(files) == 1:
                name = files[0]
        pipe.load_lora_weights(path, weight_name=name)
        pipe.fuse_lora()
        pipe.unload_lora_weights()
    pipe.register_to_config(requires_aesthetics_score=False)
    log("scheduler", type(pipe.scheduler).__name__)
    return pipe, prompt_embeds, pooled


# -------------------------------------------------------- the pipeline

def schedule(pipe, steps_n):
    """diffusers' inpainting pipeline (strength 0.99) with the pipeline's
    scheduler as numbers, in one form for every scheduler:
      latents = p * image_latents + q * noise
      per step:  eps = unet(latents * s, t);  latents = a * latents + b * eps + c * noise"""
    import diffusers
    sch = pipe.scheduler
    sch.set_timesteps(steps_n)
    init = min(int(steps_n * STRENGTH), steps_n)
    t_start = max(steps_n - init, 0)
    all_ts = [float(t) for t in sch.timesteps]
    out = []
    if isinstance(sch, diffusers.LCMScheduler):
        ac = sch.alphas_cumprod
        t0 = int(all_ts[t_start])
        first = dict(p=math.sqrt(float(ac[t0])), q=math.sqrt(1 - float(ac[t0])))
        for k in range(t_start, len(all_ts)):
            t = int(all_ts[k])
            prev = int(all_ts[k + 1]) if k + 1 < len(all_ts) else t
            a_t = float(ac[t])
            a_prev = float(ac[prev]) if prev >= 0 else float(sch.final_alpha_cumprod)
            c_skip, c_out = sch.get_scalings_for_boundary_condition_discrete(t)
            c_skip, c_out = float(c_skip), float(c_out)
            noisy = k != steps_n - 1
            g = math.sqrt(a_prev) if noisy else 1.0
            out.append(dict(t=float(t), s=1.0, a=g * (c_out / math.sqrt(a_t) + c_skip),
                            b=-g * c_out * math.sqrt(1 - a_t) / math.sqrt(a_t),
                            c=math.sqrt(1 - a_prev) if noisy else 0.0))
    elif isinstance(sch, diffusers.EulerDiscreteScheduler):
        sig = [float(v) for v in sch.sigmas]
        first = dict(p=1.0, q=sig[t_start])
        for k in range(t_start, len(all_ts)):
            out.append(dict(t=all_ts[k], s=1.0 / math.sqrt(sig[k] ** 2 + 1.0), a=1.0,
                            b=sig[k + 1] - sig[k], c=0.0))
    else:
        raise SystemExit("scheduler %s: not supported" % type(sch).__name__)
    return dict(steps=steps_n, init=first, step=out)


def reference_pipeline(unet_fn, enc_fn, dec_fn, sched, scaling, image, mask, noises, f=8):
    """What Krita does, in numpy. image: float32 [H, W, 3] in 0..1, mask:
    [H, W] 0/1, noises: the initial noise and one per noisy step."""
    H, W = mask.shape
    x = image.transpose(2, 0, 1)[None] * 2.0 - 1.0
    m = (mask >= 0.5).astype(np.float32)
    masked = x * (1.0 - m)[None, None]
    image_latents = enc_fn(x) * scaling
    masked_latents = enc_fn(masked) * scaling
    h, w = H // f, W // f
    # nearest: torch.nn.functional.interpolate's default
    ys = (np.arange(h) * H // h)
    xs = (np.arange(w) * W // w)
    mlat = m[ys][:, xs][None, None].astype(np.float32)
    lat = sched["init"]["p"] * image_latents + sched["init"]["q"] * noises[0]
    ni = 1
    time_ids = np.array([[H, W, 0, 0, H, W]], np.float32)
    for st in sched["step"]:
        inp = np.concatenate([lat * st["s"], mlat, masked_latents], axis=1)
        eps = unet_fn(inp, np.array([st["t"]], np.float32), time_ids)
        lat = st["a"] * lat + st["b"] * eps
        if st["c"]:
            lat = lat + st["c"] * noises[ni]
            ni += 1
    out = dec_fn(lat / scaling)
    return np.clip((out[0].transpose(1, 2, 0) + 1.0) / 2.0, 0.0, 1.0)


class UnetForOnnx(torch.nn.Module):
    def __init__(self, unet, prompt_embeds, pooled):
        super().__init__()
        self.unet = unet
        self.register_buffer("prompt_embeds", prompt_embeds)
        self.register_buffer("pooled", pooled)

    def forward(self, sample, timestep, time_ids):
        return self.unet(sample, timestep, encoder_hidden_states=self.prompt_embeds,
                         added_cond_kwargs={"text_embeds": self.pooled, "time_ids": time_ids},
                         return_dict=False)[0]


class Encoder(torch.nn.Module):
    def __init__(self, vae):
        super().__init__()
        self.vae = vae

    def forward(self, image):
        return self.vae.encode(image).latent_dist.mean


class Decoder(torch.nn.Module):
    def __init__(self, vae):
        super().__init__()
        self.vae = vae

    def forward(self, latents):
        return self.vae.decode(latents, return_dict=False)[0]


def export(module, inputs, names, outputs, axes, path, external):
    r"""to \p path; a big model (over 2 GB) exported into a folder of its own
    first (one file per tensor), then saved with all its weights in one
    file next to it (path + ".data")"""
    import shutil
    log("export", path)
    kw = dict(input_names=names, output_names=outputs, dynamic_axes=axes, opset_version=17,
              do_constant_folding=True)
    target = path
    if external:
        tmp = path + ".tmp"
        shutil.rmtree(tmp, ignore_errors=True)
        os.makedirs(tmp)
        target = os.path.join(tmp, "model.onnx")
    try:
        torch.onnx.export(module, inputs, target, dynamo=False, **kw)
    except TypeError:
        torch.onnx.export(module, inputs, target, **kw)
    if external:
        import onnx
        model = onnx.load(target, load_external_data=True)
        onnx.save_model(model, path, save_as_external_data=True, all_tensors_to_one_file=True,
                        location=os.path.basename(path) + ".data", size_threshold=1024)
        del model
        shutil.rmtree(tmp, ignore_errors=True)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 24), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--tiny", action="store_true")
    ap.add_argument("--base", default="diffusers/stable-diffusion-xl-1.0-inpainting-0.1")
    ap.add_argument("--unet", help="RORem UNet (diffusers folder)")
    ap.add_argument("--lora", help="RORem LCM LoRA (folder or file)")
    ap.add_argument("--vae16", default="madebyollin/sdxl-vae-fp16-fix")
    ap.add_argument("--image", help="a test image")
    ap.add_argument("--mask", help="its mask")
    ap.add_argument("--res", type=int, default=512)
    ap.add_argument("--split", type=int, default=1900 * 1024 * 1024)
    ap.add_argument("--skip-reference", action="store_true")
    ap.add_argument("--scheduler", choices=["euler", "lcm"], default="euler")
    ap.add_argument("--schedules", default="12,20,30", help="step counts offered in Krita")
    ap.add_argument("--default-steps", type=int, default=20)
    ap.add_argument("--check-steps", type=int, default=8, help="steps of the check against diffusers")
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)
    torch.set_grad_enabled(False)

    if args.tiny:
        pipe = tiny_pipeline()
        if args.scheduler == "euler":
            from diffusers import EulerDiscreteScheduler
            pipe.scheduler = EulerDiscreteScheduler.from_config(pipe.scheduler.config)
        prompt_embeds = torch.randn(1, 77, 64)
        pooled = torch.randn(1, 32)
    else:
        pipe, prompt_embeds, pooled = real_pipeline(args)
    check = schedule(pipe, args.check_steps)
    log("schedule (check)", json.dumps(check))
    scaling = float(pipe.vae.config.scaling_factor)

    log("prompt embeds", tuple(prompt_embeds.shape), tuple(pooled.shape))

    res = 64 if args.tiny else args.res
    if args.image:
        from PIL import Image
        img = Image.open(args.image).convert("RGB").resize((res, res), Image.BICUBIC)
        msk = Image.open(args.mask).convert("L").resize((res, res), Image.NEAREST)
        image = np.asarray(img, np.float32) / 255.0
        mask = (np.asarray(msk, np.float32) / 255.0 >= 0.5).astype(np.float32)
    else:
        yy, xx = np.mgrid[0:res, 0:res] / res
        image = np.stack([yy, xx, 0.5 + 0.5 * np.sin(xx * 20)], -1).astype(np.float32)
        mask = ((xx - 0.5) ** 2 + (yy - 0.5) ** 2 < 0.06).astype(np.float32)

    unet = pipe.unet.eval()
    vae = pipe.vae.eval()

    # ---- the reference: diffusers vs the numpy pipeline (fp32, CPU)
    if not args.skip_reference:
        import diffusers.pipelines.stable_diffusion_xl.pipeline_stable_diffusion_xl_inpaint as mod
        mod.retrieve_latents = lambda out, generator=None, sample_mode="sample": out.latent_dist.mode()
        noises = []
        orig_randn = mod.randn_tensor

        def rec_randn(*a, **k):
            t = orig_randn(*a, **k)
            noises.append(t.float().numpy().copy())
            return t
        mod.randn_tensor = rec_randn
        import diffusers.schedulers.scheduling_lcm as lcm
        lcm.randn_tensor = rec_randn
        from PIL import Image
        g = torch.Generator().manual_seed(1234)
        t0 = time.time()
        out = pipe(prompt_embeds=prompt_embeds, pooled_prompt_embeds=pooled,
                   image=Image.fromarray((image * 255).round().astype(np.uint8)),
                   mask_image=Image.fromarray((mask * 255).astype(np.uint8)),
                   height=res, width=res, guidance_scale=1.0, num_inference_steps=args.check_steps,
                   strength=STRENGTH, generator=g, output_type="np").images[0]
        log("diffusers", time.time() - t0, "s; noises", len(noises))
        img8 = (image * 255).round() / 255.0

        def unet_fn(s, t, ids):
            return unet(torch.from_numpy(s), torch.from_numpy(t), encoder_hidden_states=prompt_embeds,
                        added_cond_kwargs={"text_embeds": pooled, "time_ids": torch.from_numpy(ids)},
                        return_dict=False)[0].numpy()
        ours = reference_pipeline(unet_fn, lambda x: vae.encode(torch.from_numpy(x).float()).latent_dist.mean.numpy(),
                                  lambda z: vae.decode(torch.from_numpy(z).float(), return_dict=False)[0].numpy(),
                                  check, scaling, img8, mask, noises, pipe.vae_scale_factor)
        diff = np.abs(ours - out).max()
        log("numpy pipeline vs diffusers: max diff", diff)
        if diff > 0.02:
            sys.exit("the reimplementation does not match diffusers")
        from PIL import Image as I
        I.fromarray((out * 255).round().astype(np.uint8)).save(os.path.join(args.out, "check_diffusers.png"))

    # ---- export: in fp32 (fast on the CPU, checked there), then to fp16
    if not args.tiny:
        from diffusers import AutoencoderKL
        log("VAE (fp16-fix)", args.vae16)
        vae16 = AutoencoderKL.from_pretrained(args.vae16, torch_dtype=torch.float32).eval()
    else:
        vae16 = vae
    half = not args.tiny or bool(os.environ.get("TINY_FP16"))
    if not args.tiny:
        pipe.vae = None
        del vae
        import gc
        gc.collect()
    wrap = UnetForOnnx(unet, prompt_embeds, pooled).eval()
    lh = res // pipe.vae_scale_factor
    s = torch.randn(1, 9, lh, lh)
    t = torch.tensor([check["step"][0]["t"]])
    ids = torch.tensor([[res, res, 0, 0, res, res]], dtype=torch.float32)
    external = not args.tiny or bool(os.environ.get("TINY_EXTERNAL"))
    unet_path = os.path.join(args.out, "rorem_unet.onnx")
    export(wrap, (s, t, ids), ["sample", "timestep", "time_ids"], ["noise"],
           {"sample": {2: "h", 3: "w"}, "noise": {2: "h", 3: "w"}}, unet_path, external=external)
    enc_path = os.path.join(args.out, "rorem_vae_encoder.onnx")
    dec_path = os.path.join(args.out, "rorem_vae_decoder.onnx")
    export(Encoder(vae16), (torch.randn(1, 3, res, res),), ["image"], ["latent"],
           {"image": {2: "H", 3: "W"}, "latent": {2: "h", 3: "w"}}, enc_path, external=False)
    export(Decoder(vae16), (torch.randn(1, 4, lh, lh),), ["latents"], ["image"],
           {"latents": {2: "h", 3: "w"}, "image": {2: "H", 3: "W"}}, dec_path, external=False)

    # ---- the ONNX models (fp32) run the same pipeline; the UNet at another size
    import onnxruntime as ort
    so = ort.SessionOptions()
    su = ort.InferenceSession(unet_path, so, providers=["CPUExecutionProvider"])
    f = pipe.vae_scale_factor
    hh, ww = lh + 8, max(8, lh - 16)
    smp = torch.randn(1, 9, hh, ww)
    tt = torch.tensor([check["step"][0]["t"]])
    ii = torch.tensor([[hh * f, ww * f, 0, 0, hh * f, ww * f]], dtype=torch.float32)
    ref = wrap(smp, tt, ii).float().numpy()
    got = su.run(None, {"sample": smp.numpy(), "timestep": tt.numpy(), "time_ids": ii.numpy()})[0]
    err = np.abs(got - ref).max()
    log("UNet %dx%d latents: ONNX vs torch max diff %.4f (scale %.3f)" % (hh, ww, err, np.abs(ref).max()))
    if err > 0.05 * max(1.0, np.abs(ref).max()):
        sys.exit("the ONNX UNet does not take other sizes")
    import gc
    se = ort.InferenceSession(enc_path, so, providers=["CPUExecutionProvider"])
    sd = ort.InferenceSession(dec_path, so, providers=["CPUExecutionProvider"])
    if args.skip_reference:
        rng = np.random.default_rng(5)
        noises = [rng.standard_normal((1, 4, lh, lh)).astype(np.float32) for _ in range(len(check["step"]) + 1)]
    t0 = time.time()
    onnx_out = reference_pipeline(
        lambda a, b, c: su.run(None, {"sample": a, "timestep": b, "time_ids": c})[0],
        lambda x: se.run(None, {"image": x.astype(np.float32)})[0],
        lambda z: sd.run(None, {"latents": z.astype(np.float32)})[0],
        check, scaling, image, mask, noises, pipe.vae_scale_factor)
    log("ONNX pipeline (fp32)", time.time() - t0, "s")
    if not args.skip_reference:
        d = np.abs(onnx_out - out)
        log("ONNX (fp32, fp16-fix VAE) vs diffusers: mean diff %.4f, max %.4f" % (d.mean(), d.max()))
        if d.mean() > 0.02:
            sys.exit("the ONNX pipeline does not match diffusers")
    from PIL import Image as I
    I.fromarray((onnx_out * 255).round().astype(np.uint8)).save(os.path.join(args.out, "check_onnx.png"))
    del su, se, sd
    gc.collect()

    if half:
        # exported again in fp16 (traced at a small size: the CPU is slow in
        # fp16, and the sizes are free anyway)
        for pth in (unet_path, unet_path + ".data", enc_path, dec_path):
            if os.path.exists(pth):
                os.remove(pth)
        wrap = UnetForOnnx(unet.half(), prompt_embeds.half(), pooled.half()).eval()
        small = max(8, 16 // max(1, 8 // pipe.vae_scale_factor))
        export(wrap, (torch.randn(1, 9, small, small, dtype=torch.float16),
                      torch.tensor([check["step"][0]["t"]], dtype=torch.float16),
                      torch.tensor([[small * f, small * f, 0, 0, small * f, small * f]], dtype=torch.float16)),
               ["sample", "timestep", "time_ids"], ["noise"],
               {"sample": {2: "h", 3: "w"}, "noise": {2: "h", 3: "w"}}, unet_path, external=external)
        del wrap
        vae16 = vae16.half()
        export(Encoder(vae16), (torch.randn(1, 3, small * f, small * f, dtype=torch.float16),), ["image"], ["latent"],
               {"image": {2: "H", 3: "W"}, "latent": {2: "h", 3: "w"}}, enc_path, external=False)
        export(Decoder(vae16), (torch.randn(1, 4, small, small, dtype=torch.float16),), ["latents"], ["image"],
               {"latents": {2: "h", 3: "w"}, "image": {2: "H", 3: "W"}}, dec_path, external=False)
        if args.tiny:       # (on the CPU only the tiny one: fp16 there is slow)
            su = ort.InferenceSession(unet_path, so, providers=["CPUExecutionProvider"])
            se = ort.InferenceSession(enc_path, so, providers=["CPUExecutionProvider"])
            sd = ort.InferenceSession(dec_path, so, providers=["CPUExecutionProvider"])
            h16 = reference_pipeline(
                lambda a, b, c: su.run(None, {"sample": a.astype(np.float16), "timestep": b.astype(np.float16),
                                              "time_ids": c.astype(np.float16)})[0].astype(np.float32),
                lambda x: se.run(None, {"image": x.astype(np.float16)})[0].astype(np.float32),
                lambda z: sd.run(None, {"latents": z.astype(np.float16)})[0].astype(np.float32),
                check, scaling, image, mask, noises, pipe.vae_scale_factor)
            log("fp16 vs fp32 ONNX: max diff %.4f" % np.abs(h16 - onnx_out).max())

    # ---- the manifest; the big file in parts (GitHub: < 2 GB a file)
    files = []
    for name in ("rorem_unet.onnx", "rorem_unet.onnx.data", "rorem_vae_encoder.onnx", "rorem_vae_decoder.onnx"):
        p = os.path.join(args.out, name)
        if not os.path.exists(p):
            continue
        size = os.path.getsize(p)
        entry = dict(name=name, size=size, sha256=sha256(p), parts=[])
        if size > args.split:
            with open(p, "rb") as f:
                k = 0
                while True:
                    chunk = f.read(args.split)
                    if not chunk:
                        break
                    part = "%s.part%d" % (name, k)
                    with open(os.path.join(args.out, part), "wb") as g:
                        g.write(chunk)
                    entry["parts"].append(dict(name=part, size=len(chunk),
                                               sha256=hashlib.sha256(chunk).hexdigest()))
                    k += 1
            os.remove(p)
        files.append(entry)
    schedules = {str(n): schedule(pipe, n) for n in [int(v) for v in args.schedules.split(",")]}
    manifest = dict(model="RORem-mixed (SDXL-inpainting), %s" % args.scheduler, version=2,
                    schedules=schedules, default_steps=args.default_steps,
                    license="Apache-2.0 (RORem), CreativeML Open RAIL++-M (SDXL), MIT (sdxl-vae-fp16-fix)",
                    prompt=PROMPT, scaling_factor=scaling, strength=STRENGTH,
                    dtype="float16" if half else "float32", files=files)
    with open(os.path.join(args.out, "rorem.json"), "w") as f:
        json.dump(manifest, f, indent=1)
    log("done:", json.dumps([(e["name"], e["size"], len(e["parts"])) for e in files]))


if __name__ == "__main__":
    main()
