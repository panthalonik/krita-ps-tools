#!/usr/bin/env python3
r"""
Krita PS: Generative Fill / Remove with an SDXL inpainting model
(RealVisXL V4.0 inpainting, CreativeML Open RAIL++-M) as ONNX, run by ONNX
Runtime (DirectML on the GPU) inside Krita - KisPsAiInpaint.cpp.

Exported here (fp16; checked first in fp32 on the CPU against diffusers):

  sdxl_unet.onnx (+ .data)  sample [B, 9, h, w] (latents, mask, masked
      image latents), timestep [1], encoder_hidden_states [B, 77, 2048],
      text_embeds [B, 1280], time_ids [B, 6] -> noise [B, 4, h, w]
  sdxl_text_encoder.onnx    input_ids [1, 77] (int64) -> hidden [1, 77, 768]
      (the penultimate layer, as SDXL uses it)
  sdxl_text_encoder_2.onnx  input_ids [1, 77] -> hidden [1, 77, 1280],
      text_embeds [1, 1280]
  sdxl_vae_encoder.onnx / sdxl_vae_decoder.onnx  (sdxl-vae-fp16-fix, MIT)
  vocab.json, merges.txt    the CLIP tokenizer (Krita tokenizes in C++)
  sdxl.json                 scheduler, defaults, tokenizer tests, files

The pipeline Krita runs is diffusers' StableDiffusionXLInpaintPipeline with
its Euler scheduler, classifier-free guidance and the VAE's mean as latents;
reimplemented in numpy here (reference_pipeline) and checked against
diffusers on the same noise. The Euler schedule is computed by Krita
(euler_schedule here is its twin, checked against diffusers too).

--tiny: random small models, no downloads (tests of this script).
"""

import argparse
import gzip
import hashlib
import json
import math
import os
import shutil
import sys
import time

import numpy as np
import torch

# the prompts Krita uses (KisPsAiInpaint.cpp has the same texts)
REMOVE_PROMPT = ("empty background, natural seamless continuation of the surroundings, "
                 "high detail, sharp focus, photo")
REMOVE_NEGATIVE = ("object, person, people, animal, text, watermark, logo, frame, blurry, "
                   "low quality, artifacts, painting, drawing, deformed")
FILL_SUFFIX = ", high detail, sharp focus, photo"
FILL_NEGATIVE = "blurry, low quality, artifacts, watermark, text, deformed"
STRENGTH = 0.99
GUIDANCE = 7.0
STEPS = 25


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


# ------------------------------------------------------------ tokenizer

def clip_vocab_files(out):
    """vocab.json + merges.txt from OpenAI's bpe_simple_vocab_16e6 (tiny
    tests; the real ones come with the model)"""
    import urllib.request
    src = os.environ.get("CLIP_BPE", "/tmp/clipref/CLIP/clip/bpe_simple_vocab_16e6.txt.gz")
    if not os.path.exists(src):
        src, _ = urllib.request.urlretrieve(
            "https://github.com/openai/CLIP/raw/main/clip/bpe_simple_vocab_16e6.txt.gz")
    merges = gzip.open(src).read().decode("utf-8").split("\n")[1:49152 - 256 - 2 + 1]
    merges = [tuple(m.split()) for m in merges]
    bs = list(range(ord("!"), ord("~") + 1)) + list(range(ord("¡"), ord("¬") + 1)) + \
        list(range(ord("®"), ord("ÿ") + 1))
    cs = bs[:]
    n = 0
    for b in range(256):
        if b not in bs:
            bs.append(b)
            cs.append(256 + n)
            n += 1
    vocab = [chr(c) for c in cs]
    vocab = vocab + [v + "</w>" for v in vocab]
    vocab += ["".join(m) for m in merges]
    vocab += ["<|startoftext|>", "<|endoftext|>"]
    with open(os.path.join(out, "vocab.json"), "w", encoding="utf-8") as f:
        json.dump({v: i for i, v in enumerate(vocab)}, f, ensure_ascii=False)
    with open(os.path.join(out, "merges.txt"), "w", encoding="utf-8") as f:
        f.write("#version: 0.2\n" + "\n".join(" ".join(m) for m in merges) + "\n")


TOKENIZER_TESTS = ["", "trees, green leaves, branches", "A red Hat on a CAT!!", "it's 3D-printed, isn't it?",
                   "zażółć gęślą jaźń", "  many   spaces\tand\nlines  ", REMOVE_PROMPT, REMOVE_NEGATIVE,
                   "word " * 90]


# ------------------------------------------------------------ models

def tiny_pipeline(tokdir):
    from diffusers import (AutoencoderKL, EulerDiscreteScheduler, StableDiffusionXLInpaintPipeline,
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
    cfg = CLIPTextConfig(bos_token_id=49406, eos_token_id=49407, hidden_size=32, intermediate_size=37,
                         layer_norm_eps=1e-05, num_attention_heads=4, num_hidden_layers=5,
                         pad_token_id=49407, vocab_size=49408, hidden_act="gelu", projection_dim=32,
                         attn_implementation="eager")
    te = CLIPTextModel(cfg)
    te2 = CLIPTextModelWithProjection(cfg)
    tok = CLIPTokenizer(os.path.join(tokdir, "vocab.json"), os.path.join(tokdir, "merges.txt"), model_max_length=77)
    tok2 = CLIPTokenizer(os.path.join(tokdir, "vocab.json"), os.path.join(tokdir, "merges.txt"), pad_token="!", model_max_length=77)
    sched = EulerDiscreteScheduler(beta_start=0.00085, beta_end=0.012, beta_schedule="scaled_linear",
                                   timestep_spacing="leading", steps_offset=1)
    return StableDiffusionXLInpaintPipeline(vae=vae, text_encoder=te, text_encoder_2=te2, tokenizer=tok,
                                            tokenizer_2=tok2, unet=unet, scheduler=sched,
                                            requires_aesthetics_score=False)


def real_pipeline(args):
    from diffusers import StableDiffusionXLInpaintPipeline
    from transformers import CLIPTextModel, CLIPTextModelWithProjection
    log("loading", args.model)
    # eager attention: the SDPA one exports to fp16 with mixed types
    # (the repository has the fp16 weights only: model.fp16.safetensors)
    te = CLIPTextModel.from_pretrained(args.model, subfolder="text_encoder", torch_dtype=torch.float32,
                                       attn_implementation="eager", variant="fp16")
    te2 = CLIPTextModelWithProjection.from_pretrained(args.model, subfolder="text_encoder_2",
                                                      torch_dtype=torch.float32, attn_implementation="eager",
                                                      variant="fp16")
    pipe = StableDiffusionXLInpaintPipeline.from_pretrained(args.model, text_encoder=te, text_encoder_2=te2,
                                                            torch_dtype=torch.float32, variant="fp16")
    pipe.register_to_config(requires_aesthetics_score=False)
    log("scheduler", type(pipe.scheduler).__name__, dict(pipe.scheduler.config))
    return pipe


# ------------------------------------------------------------ pipeline

def euler_schedule(n, strength):
    """diffusers' EulerDiscreteScheduler (scaled linear betas, leading
    spacing, steps offset 1) for n steps from strength, as
      latents = p * image_latents + q * noise
      per step: eps = unet(latents * s, t); latents = a * latents + b * eps
    (KisPsAiInpaint.cpp computes the same)"""
    b0, b1 = math.sqrt(0.00085), math.sqrt(0.012)
    prod, sig_all = 1.0, []
    for i in range(1000):
        b = b0 + (b1 - b0) * i / 999.0
        prod *= 1 - b * b
        sig_all.append(math.sqrt((1 - prod) / prod))
    ratio = 1000 // n
    ts = [(n - 1 - k) * ratio + 1 for k in range(n)]
    sig = [sig_all[t] for t in ts] + [0.0]
    start = max(n - min(int(n * strength), n), 0)
    if strength >= 1.0:
        init = dict(p=0.0, q=math.sqrt(sig[0] ** 2 + 1.0))
    else:
        init = dict(p=1.0, q=sig[start])
    return dict(init=init, step=[dict(t=float(ts[k]), s=1.0 / math.sqrt(sig[k] ** 2 + 1.0), a=1.0,
                                      b=sig[k + 1] - sig[k]) for k in range(start, n)])


def check_schedule(pipe):
    """euler_schedule against the pipeline's own scheduler"""
    sch = pipe.scheduler
    for n in (8, 20, 25):
        sch.set_timesteps(n)
        start = max(n - min(int(n * STRENGTH), n), 0)
        mine = euler_schedule(n, STRENGTH)
        ts = [float(t) for t in sch.timesteps[start:]]
        sg = [float(v) for v in sch.sigmas]
        err = max(abs(a["t"] - b) for a, b in zip(mine["step"], ts))
        err = max(err, abs(mine["init"]["q"] - sg[start]))
        err = max([err] + [abs(st["b"] - (sg[start + k + 1] - sg[start + k])) for k, st in enumerate(mine["step"])])
        log("Euler %d steps: max diff %.2e" % (n, err))
        if err > 1e-3 or len(ts) != len(mine["step"]):
            sys.exit("the Euler schedule does not match diffusers")


def reference_pipeline(unet_fn, enc_fn, dec_fn, sched, scaling, image, mask, noises, cond, uncond,
                       guidance, f=8, start_from_masked=False):
    """What Krita does, in numpy. image [H, W, 3] 0..1, mask [H, W] 0/1,
    cond / uncond: (embeddings [1, 77, D], pooled [1, P])"""
    H, W = mask.shape
    x = image.transpose(2, 0, 1)[None] * 2.0 - 1.0
    m = (mask >= 0.5).astype(np.float32)
    masked = x * (1.0 - m)[None, None]
    masked_latents = enc_fn(masked) * scaling
    image_latents = masked_latents if start_from_masked else enc_fn(x) * scaling
    h, w = H // f, W // f
    mlat = m[(np.arange(h) * H // h)][:, (np.arange(w) * W // w)][None, None].astype(np.float32)
    lat = sched["init"]["p"] * image_latents + sched["init"]["q"] * noises[0]
    ids = np.array([[H, W, 0, 0, H, W]] * 2, np.float32)
    emb = np.concatenate([uncond[0], cond[0]], 0)
    pooled = np.concatenate([uncond[1], cond[1]], 0)
    for st in sched["step"]:
        one = np.concatenate([lat * st["s"], mlat, masked_latents], axis=1)
        eps2 = unet_fn(np.concatenate([one, one], 0), np.array([st["t"]], np.float32), emb, pooled, ids)
        eps = eps2[0:1] + guidance * (eps2[1:2] - eps2[0:1])
        lat = st["a"] * lat + st["b"] * eps
    out = dec_fn(lat / scaling)
    return np.clip((out[0].transpose(1, 2, 0) + 1.0) / 2.0, 0.0, 1.0)


class UnetForOnnx(torch.nn.Module):
    def __init__(self, unet):
        super().__init__()
        self.unet = unet

    def forward(self, sample, timestep, encoder_hidden_states, text_embeds, time_ids):
        return self.unet(sample, timestep, encoder_hidden_states=encoder_hidden_states,
                         added_cond_kwargs={"text_embeds": text_embeds, "time_ids": time_ids},
                         return_dict=False)[0]


class TextEncoder(torch.nn.Module):
    def __init__(self, te):
        super().__init__()
        self.te = te

    def forward(self, input_ids):
        return self.te(input_ids, output_hidden_states=True).hidden_states[-2]


class TextEncoder2(torch.nn.Module):
    def __init__(self, te):
        super().__init__()
        self.te = te

    def forward(self, input_ids):
        out = self.te(input_ids, output_hidden_states=True)
        return out.hidden_states[-2], out[0]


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


def tokenize(tok, text):
    return tok(text, padding="max_length", max_length=77, truncation=True, return_tensors="np").input_ids.astype(np.int64)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--tiny", action="store_true")
    ap.add_argument("--model", default="OzzyGT/RealVisXL_V4.0_inpainting")
    ap.add_argument("--vae16", default="madebyollin/sdxl-vae-fp16-fix")
    ap.add_argument("--image")
    ap.add_argument("--mask")
    ap.add_argument("--res", type=int, default=512)
    ap.add_argument("--check-steps", type=int, default=8)
    ap.add_argument("--split", type=int, default=1900 * 1024 * 1024)
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)
    torch.set_grad_enabled(False)

    if args.tiny:
        clip_vocab_files(args.out)
        pipe = tiny_pipeline(args.out)
    else:
        pipe = real_pipeline(args)
        pipe.tokenizer.save_vocabulary(args.out)
    check_schedule(pipe)
    scaling = float(pipe.vae.config.scaling_factor)
    f = pipe.vae_scale_factor
    tok, tok2 = pipe.tokenizer, pipe.tokenizer_2
    tests = [dict(text=t, ids=tokenize(tok, t)[0].tolist(), ids2=tokenize(tok2, t)[0].tolist()) for t in TOKENIZER_TESTS]
    log("tokenizer pads:", tok.pad_token_id, tok2.pad_token_id)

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
    image = (image * 255).round() / 255.0
    unet, vae, te, te2 = pipe.unet.eval(), pipe.vae.eval(), pipe.text_encoder.eval(), pipe.text_encoder_2.eval()

    # ---- the reference: diffusers vs the numpy pipeline (fp32, CPU)
    import diffusers.pipelines.stable_diffusion_xl.pipeline_stable_diffusion_xl_inpaint as mod
    mod.retrieve_latents = lambda out, generator=None, sample_mode="sample": out.latent_dist.mode()
    noises = []
    orig_randn = mod.randn_tensor

    def rec_randn(*a, **k):
        t = orig_randn(*a, **k)
        noises.append(t.float().numpy().copy())
        return t
    mod.randn_tensor = rec_randn
    from PIL import Image
    prompt = "trees, green leaves" + FILL_SUFFIX
    pe, npe, pp, npp = pipe.encode_prompt(prompt, negative_prompt=FILL_NEGATIVE, device="cpu",
                                          num_images_per_prompt=1, do_classifier_free_guidance=True)
    g = torch.Generator().manual_seed(1234)
    t0 = time.time()
    out = pipe(prompt_embeds=pe, negative_prompt_embeds=npe, pooled_prompt_embeds=pp,
               negative_pooled_prompt_embeds=npp, image=Image.fromarray((image * 255).astype(np.uint8)),
               mask_image=Image.fromarray((mask * 255).astype(np.uint8)), height=res, width=res,
               guidance_scale=GUIDANCE, num_inference_steps=args.check_steps, strength=STRENGTH,
               generator=g, output_type="np").images[0]
    log("diffusers", round(time.time() - t0), "s")
    Image.fromarray((out * 255).round().astype(np.uint8)).save(os.path.join(args.out, "check_diffusers.png"))
    sched = euler_schedule(args.check_steps, STRENGTH)

    def unet_torch(s, t, e, p, i):
        return unet(torch.from_numpy(s), torch.from_numpy(t), encoder_hidden_states=torch.from_numpy(e),
                    added_cond_kwargs={"text_embeds": torch.from_numpy(p), "time_ids": torch.from_numpy(i)},
                    return_dict=False)[0].numpy()

    def embeds(text_fn, text):
        return text_fn(tokenize(tok, text), tokenize(tok2, text))

    def text_torch2(ids, ids2):
        h1 = te(torch.from_numpy(ids), output_hidden_states=True).hidden_states[-2]
        o2 = te2(torch.from_numpy(ids2), output_hidden_states=True)
        return (torch.cat([h1, o2.hidden_states[-2]], -1).numpy(), o2[0].numpy())
    cond = embeds(text_torch2, prompt)
    uncond = embeds(text_torch2, FILL_NEGATIVE)
    log("embeddings vs diffusers: %.2e" % np.abs(cond[0] - pe.numpy()).max())
    ours = reference_pipeline(unet_torch, lambda x: vae.encode(torch.from_numpy(x)).latent_dist.mean.numpy(),
                              lambda z: vae.decode(torch.from_numpy(z), return_dict=False)[0].numpy(),
                              sched, scaling, image, mask, noises, cond, uncond, GUIDANCE, f)
    d = np.abs(ours - out).max()
    log("numpy pipeline vs diffusers: max diff %.4f" % d)
    if d > 0.02:
        sys.exit("the reimplementation does not match diffusers")

    # ---- export, fp32
    if not args.tiny:
        from diffusers import AutoencoderKL
        vae16 = AutoencoderKL.from_pretrained(args.vae16, torch_dtype=torch.float32).eval()
    else:
        vae16 = vae
    lh = res // f
    D = pe.shape[-1]
    P = pp.shape[-1]
    external = not args.tiny or bool(os.environ.get("TINY_EXTERNAL"))
    paths = {k: os.path.join(args.out, "sdxl_%s.onnx" % k) for k in
             ("unet", "text_encoder", "text_encoder_2", "vae_encoder", "vae_decoder")}

    def export_all(dtype, small):
        u = UnetForOnnx(unet.to(dtype)).eval()
        sz = small or lh
        export(u, (torch.randn(2, 9, sz, sz, dtype=dtype), torch.tensor([sched["step"][0]["t"]], dtype=dtype),
                   torch.randn(2, 77, D, dtype=dtype), torch.randn(2, P, dtype=dtype),
                   torch.tensor([[sz * f, sz * f, 0, 0, sz * f, sz * f]] * 2, dtype=dtype)),
               ["sample", "timestep", "encoder_hidden_states", "text_embeds", "time_ids"], ["noise"],
               {"sample": {0: "b", 2: "h", 3: "w"}, "encoder_hidden_states": {0: "b"}, "text_embeds": {0: "b"},
                "time_ids": {0: "b"}, "noise": {0: "b", 2: "h", 3: "w"}}, paths["unet"], external)
        ids = torch.from_numpy(tokenize(tok, "a photo"))
        export(TextEncoder(te.to(dtype)).eval(), (ids,), ["input_ids"], ["hidden"], {}, paths["text_encoder"], False)
        export(TextEncoder2(te2.to(dtype)).eval(), (ids,), ["input_ids"], ["hidden", "text_embeds"], {},
               paths["text_encoder_2"], False)
        v = vae16.to(dtype)
        export(Encoder(v), (torch.randn(1, 3, sz * f, sz * f, dtype=dtype),), ["image"], ["latent"],
               {"image": {2: "H", 3: "W"}, "latent": {2: "h", 3: "w"}}, paths["vae_encoder"], False)
        export(Decoder(v), (torch.randn(1, 4, sz, sz, dtype=dtype),), ["latents"], ["image"],
               {"latents": {2: "h", 3: "w"}, "image": {2: "H", 3: "W"}}, paths["vae_decoder"], False)

    export_all(torch.float32, None)

    # ---- the ONNX models (fp32) run the same pipeline, from token ids on
    import onnxruntime as ort
    so = ort.SessionOptions()
    S = {k: ort.InferenceSession(p, so, providers=["CPUExecutionProvider"]) for k, p in paths.items()}

    def text_onnx(ids, ids2):
        h1 = S["text_encoder"].run(None, {"input_ids": ids})[0]
        h2, pooled = S["text_encoder_2"].run(None, {"input_ids": ids2})
        return (np.concatenate([h1, h2], -1), pooled)
    c1 = embeds(text_onnx, prompt)
    log("text encoders ONNX vs torch: %.2e" % np.abs(c1[0] - cond[0]).max())
    onnx_out = reference_pipeline(
        lambda s, t, e, p, i: S["unet"].run(None, {"sample": s, "timestep": t, "encoder_hidden_states": e,
                                                    "text_embeds": p, "time_ids": i})[0],
        lambda x: S["vae_encoder"].run(None, {"image": x.astype(np.float32)})[0],
        lambda z: S["vae_decoder"].run(None, {"latents": z.astype(np.float32)})[0],
        sched, scaling, image, mask, noises, c1, embeds(text_onnx, FILL_NEGATIVE), GUIDANCE, f)
    dd = np.abs(onnx_out - out)
    log("ONNX pipeline (fp32, fp16-fix VAE) vs diffusers: mean %.4f max %.4f" % (dd.mean(), dd.max()))
    Image.fromarray((onnx_out * 255).round().astype(np.uint8)).save(os.path.join(args.out, "check_onnx.png"))
    if dd.mean() > 0.03:
        sys.exit("the ONNX pipeline does not match diffusers")
    # another size, not square
    hh, ww = lh + 8, max(8, lh - 16)
    smp = np.random.default_rng(2).standard_normal((2, 9, hh, ww)).astype(np.float32)
    feed = {"sample": smp, "timestep": np.array([500.0], np.float32), "encoder_hidden_states": np.concatenate([c1[0]] * 2),
            "text_embeds": np.concatenate([c1[1]] * 2), "time_ids": np.array([[hh * f, ww * f, 0, 0, hh * f, ww * f]] * 2, np.float32)}
    ref = unet_torch(feed["sample"], feed["timestep"], feed["encoder_hidden_states"], feed["text_embeds"], feed["time_ids"])
    got = S["unet"].run(None, feed)[0]
    log("UNet %dx%d: ONNX vs torch %.4f (scale %.2f)" % (hh, ww, np.abs(got - ref).max(), np.abs(ref).max()))
    if np.abs(got - ref).max() > 0.05 * max(1.0, np.abs(ref).max()):
        sys.exit("the ONNX UNet does not take other sizes")
    del S
    import gc
    gc.collect()

    # ---- fp16 (traced small: fp16 on the CPU is slow)
    for p in list(paths.values()) + [paths["unet"] + ".data"]:
        if os.path.exists(p):
            os.remove(p)
    half = not args.tiny or bool(os.environ.get("TINY_FP16"))
    export_all(torch.float16 if half else torch.float32, 8 if args.tiny else 16)
    if args.tiny:
        S = {k: ort.InferenceSession(p, so, providers=["CPUExecutionProvider"]) for k, p in paths.items()}
        dt = np.float16 if half else np.float32
        c16 = (lambda ids, ids2: (np.concatenate([S["text_encoder"].run(None, {"input_ids": ids})[0],
                                                  S["text_encoder_2"].run(None, {"input_ids": ids2})[0]], -1).astype(np.float32),
                                  S["text_encoder_2"].run(None, {"input_ids": ids2})[1].astype(np.float32)))
        h16 = reference_pipeline(
            lambda s, t, e, p, i: S["unet"].run(None, {"sample": s.astype(dt), "timestep": t.astype(dt),
                                                        "encoder_hidden_states": e.astype(dt), "text_embeds": p.astype(dt),
                                                        "time_ids": i.astype(dt)})[0].astype(np.float32),
            lambda x: S["vae_encoder"].run(None, {"image": x.astype(dt)})[0].astype(np.float32),
            lambda z: S["vae_decoder"].run(None, {"latents": z.astype(dt)})[0].astype(np.float32),
            sched, scaling, image, mask, noises, embeds(c16, prompt), embeds(c16, FILL_NEGATIVE), GUIDANCE, f)
        log("final models vs fp32 ONNX: max %.4f" % np.abs(h16 - onnx_out).max())

    # ---- manifest; big files in parts (GitHub: < 2 GB a file)
    files = []
    names = ["sdxl_unet.onnx", "sdxl_unet.onnx.data", "sdxl_text_encoder.onnx", "sdxl_text_encoder_2.onnx",
             "sdxl_vae_encoder.onnx", "sdxl_vae_decoder.onnx", "vocab.json", "merges.txt"]
    for name in names:
        p = os.path.join(args.out, name)
        if not os.path.exists(p):
            continue
        size = os.path.getsize(p)
        entry = dict(name=name, size=size, sha256=sha256(p), parts=[])
        if size > args.split:
            with open(p, "rb") as fh:
                k = 0
                while True:
                    chunk = fh.read(args.split)
                    if not chunk:
                        break
                    part = "%s.part%d" % (name, k)
                    with open(os.path.join(args.out, part), "wb") as g2:
                        g2.write(chunk)
                    entry["parts"].append(dict(name=part, size=len(chunk), sha256=hashlib.sha256(chunk).hexdigest()))
                    k += 1
            os.remove(p)
        files.append(entry)
    manifest = dict(model="RealVisXL V4.0 inpainting (SDXL)", version=1, source=args.model,
                    license="CreativeML Open RAIL++-M (SDXL, RealVisXL), MIT (sdxl-vae-fp16-fix)",
                    scaling_factor=scaling, scheduler="euler", strength=STRENGTH, guidance=GUIDANCE, steps=STEPS,
                    remove_prompt=REMOVE_PROMPT, remove_negative=REMOVE_NEGATIVE, fill_suffix=FILL_SUFFIX,
                    fill_negative=FILL_NEGATIVE, bos=int(tok.bos_token_id), eos=int(tok.eos_token_id),
                    pad=int(tok.pad_token_id), pad2=int(tok2.pad_token_id), tokenizer_tests=tests,
                    dtype="float16" if half else "float32", files=files)
    with open(os.path.join(args.out, "sdxl.json"), "w") as fh:
        json.dump(manifest, fh, indent=1)
    log("done:", json.dumps([(e["name"], e["size"], len(e["parts"])) for e in files]))


if __name__ == "__main__":
    main()
