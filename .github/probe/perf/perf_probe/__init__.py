# -*- coding: utf-8 -*-
"""CI only: measures how Krita feels with a big 8-bit document, in the real
Krita window, then quits. Results: $PROBE_OUT (JSON), also printed by the
workflow (.github/workflows/perf-probe.yml).

The document: PROBE_W x PROBE_H (default 6000x4000) RGBA 8-bit, a photo-like
background, three painted layers, three adjustment layers on top (Curves,
Hue/Saturation, Levels). The view is left at Krita's default zoom (the whole
image fits the window), the situation where Photoshop shows changes at
screen resolution.

Scenarios (each run a few times):
  slider     - 24 setFilter() calls on the Curves layer, 40 ms apart (a
               dragged slider in the plugin's Properties panel)
  opacity    - 24 setOpacity() calls on a painted layer, 40 ms apart
  visibility - the background toggled off and on
  move       - Move tool: press, 20 mouse moves 30 ms apart, release
  move_after_poll - the same, right after a tryBarrierLock()+unlock() (what
               the old plugin did every few hundred ms)

Measured for each:
  first_paint     - seconds from the first change to the first canvas repaint
  paints          - canvas repaints until the image is idle (many repaints
                    while a frame is computed = the image is shown tile by
                    tile: "flashing")
  idle_after      - seconds from the last change until Krita is idle
                    (everything computed at full resolution)
  freezes         - the longest gaps of the GUI thread (a 5 ms timer)
  frozen_total    - the sum of the gaps over 50 ms"""
import json
import os
import random
import time
import traceback

from krita import Extension, Krita
from PyQt5.QtCore import QEvent, QObject, QPoint, Qt, QTimer
from PyQt5.QtGui import QMouseEvent
from PyQt5.QtWidgets import QApplication, QWidget

W = int(os.environ.get("PROBE_W", "6000"))
H = int(os.environ.get("PROBE_H", "4000"))
OUT = os.environ.get("PROBE_OUT", os.path.expanduser("~/perf_probe.json"))
REPEAT = int(os.environ.get("PROBE_REPEAT", "3"))
SUITE = os.environ.get("PROBE_SUITE", "interactive")
EXTRA_LAYERS = int(os.environ.get("PROBE_EXTRA_LAYERS", "6"))
FILE_TYPES = os.environ.get("PROBE_FILE_TYPES", "kra,psd,tif,png").split(",")
pc = time.perf_counter
RES = {"size": [W, H], "errors": [], "runs": {}, "notes": []}


def save():
    with open(OUT, "w") as f:
        json.dump(RES, f, indent=1)


def idle(doc):
    if hasattr(doc, "isIdle"):
        return doc.isIdle()
    # the official Krita / older Krita PS: the lock test (resets Instant
    # Preview, but here it is only called after the measured action)
    if doc.tryBarrierLock():
        doc.unlock()
        return True
    return False


# ------------------------------------------------------------------ document
def photo_rows(seed, h0, h1):
    rnd = random.Random(seed)
    tile = bytearray(rnd.randbytes(512 * 4))
    tile[3::4] = b"\xff" * 512
    row = bytes(tile) * (W // 512) + bytes(tile[:(W % 512) * 4])
    out = bytearray()
    for y in range(h0, h1):
        k = (y * 7) % 512
        out += row[k * 4:] + row[:k * 4]
    return bytes(out)


def fill_photo(node, seed):
    step = 500
    for y in range(0, H, step):
        h = min(step, H - y)
        node.setPixelData(photo_rows(seed + y, y, y + h), 0, y, W, h)


def fill_part(node, seed, x0, y0, w, h):
    px = bytes(((seed * 40) & 255, (seed * 90) & 255, (seed * 150) & 255, 255))
    node.setPixelData(px * (w * h), x0, y0, w, h)


CAMERA_RAW = {"exposure": 0.3, "contrast": 10, "highlights": -30, "shadows": 25, "clarity": 30,
              "texture": 20, "dehaze": 15, "vibrance": 15, "sharp_amount": 40, "nr_lum": 20}


def image_diff(a, b):
    """mean / max absolute difference of the RGB of two same-size images
    (sampled), 0..255"""
    from PyQt5.QtGui import QImage
    a = a.convertToFormat(QImage.Format_RGB32)
    b = b.convertToFormat(QImage.Format_RGB32)
    w, h = min(a.width(), b.width()), min(a.height(), b.height())
    total, count, worst = 0, 0, 0
    for y in range(0, h, 7):
        for x in range(0, w, 7):
            pa, pb = a.pixel(x, y), b.pixel(x, y)
            d = max(abs(((pa >> s) & 255) - ((pb >> s) & 255)) for s in (0, 8, 16))
            total += d
            count += 1
            worst = max(worst, d)
    return {"mean": round(total / max(1, count), 2), "max": worst, "size": [w, h]}


def filter_layer(k, doc, name, fid, props):
    from krita import Selection
    f = k.filter(fid)
    cfg = f.configuration()
    for key, v in props.items():
        cfg.setProperty(key, v)
    f.setConfiguration(cfg)
    sel = Selection()
    sel.select(0, 0, W, H, 255)
    return doc.createFilterLayer(name, f, sel)


def process_memory_mb():
    """private bytes of this process (Windows), else resident size (Linux)"""
    try:
        import ctypes
        from ctypes import wintypes

        class PMC(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
                        ("PrivateUsage", ctypes.c_size_t)]
        pmc = PMC()
        pmc.cb = ctypes.sizeof(PMC)
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        get_info = k32.K32GetProcessMemoryInfo
        get_info.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
        get_info.restype = wintypes.BOOL
        if get_info(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
            return round(pmc.PrivateUsage / 1048576.0)
    except Exception:
        pass
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return round(int(line.split()[1]) / 1024.0)
    except Exception:
        pass
    return None


def build(k):
    doc = k.createDocument(W, H, "perf", "RGBA", "U8", "", 300.0)
    root = doc.rootNode()
    bg = root.childNodes()[0]
    fill_photo(bg, 1)
    above = bg
    painted = []
    for i in range(3):
        n = doc.createNode("Painted %d" % i, "paintlayer")
        root.addChildNode(n, above)
        fill_part(n, i + 2, W // 8 * (i + 1), H // 6 * (i + 1), W // 3, H // 3)
        painted.append(n)
        above = n
    adj = {}
    for name, fid, props in (("Curves", "perchannel", {"curve0": "0,0;0.5,0.55;1,1;"}),
                             ("Hue/Saturation", "hsvadjustment", {"s": 15}),
                             ("Levels", "levels", {})):
        n = filter_layer(k, doc, name, fid, props)
        root.addChildNode(n, above)
        adj[name] = n
        above = n
    doc.waitForDone()
    return doc, bg, painted, adj


# ------------------------------------------------------------------ helpers
def canvas_widget(win):
    best = None
    for w in win.qwindow().findChildren(QWidget):
        cls = w.metaObject().className()
        if "Canvas" in cls and w.isVisible() and ("OpenGL" in cls or "QPainter" in cls):
            if best is None or w.width() * w.height() > best.width() * best.height():
                best = w
    return best


class PaintCounter(QObject):
    def __init__(self):
        super(PaintCounter, self).__init__()
        self.times = []

    def eventFilter(self, obj, ev):
        if ev.type() in (QEvent.Paint, QEvent.UpdateRequest):
            self.times.append(pc())
        return False


class Probe(object):
    def __init__(self):
        self.steps = self.script()
        self.timer = QTimer()
        self.timer.setInterval(5)
        self.timer.timeout.connect(self.tick)
        self.gaps = []
        self.last = pc()
        self.counter = PaintCounter()

    def go(self, *_):
        try:
            wait = next(self.steps)
        except StopIteration:
            return self.finish()
        except Exception:
            RES["errors"].append(traceback.format_exc())
            return self.finish()
        QTimer.singleShot(int(wait * 1000), self.go)

    def finish(self):
        save()
        os._exit(0)

    def tick(self):
        now = pc()
        self.gaps.append(now - self.last)
        self.last = now

    # -------------------------------------------------------- measurement
    def start(self):
        self.gaps = []
        self.last = pc()
        self.counter.times = []
        self.timer.start()
        return pc()

    def wait_idle(self, doc, timeout=60):
        t_end = pc() + timeout
        while pc() < t_end:
            yield 0.02
            if idle(doc):
                return

    def result(self, t0, t_last, t_idle):
        self.timer.stop()
        paints = [t for t in self.counter.times if t >= t0]
        gaps = sorted(self.gaps, reverse=True)
        return {"first_paint": round(paints[0] - t0, 3) if paints else None,
                "paints": len(paints),
                "paints_after_last_change": len([t for t in paints if t > t_last]),
                "idle_after": round(t_idle - t_last, 3),
                "total": round(t_idle - t0, 3),
                "freezes": [round(g, 3) for g in gaps[:4]],
                "frozen_total": round(sum(g - 0.005 for g in self.gaps if g > 0.05), 3)}

    def record(self, name, r):
        RES["runs"].setdefault(name, []).append(r)
        save()

    # -------------------------------------------------------- scenarios
    def slider(self, doc, layer):
        k = Krita.instance()
        t0 = self.start()
        t_last = t0
        for i in range(24):
            v = 0.45 + 0.2 * abs(((i % 12) - 6) / 6.0)
            f = k.filter("perchannel")
            cfg = f.configuration()
            cfg.setProperty("curve0", "0,0;0.5,%.3f;1,1;" % v)
            f.setConfiguration(cfg)
            layer.setFilter(f)
            if not (RES["engine_level"] or 0) >= 2:
                doc.refreshProjection()       # what the plugin does there
            t_last = pc()
            yield 0.04
        yield from self.wait_idle(doc)
        self.record("slider", self.result(t0, t_last, pc()))

    def opacity(self, doc, layer):
        t0 = self.start()
        t_last = t0
        for i in range(24):
            layer.setOpacity(255 - (i % 12) * 15)
            if not hasattr(doc, "isIdle"):
                doc.refreshProjection()
            t_last = pc()
            yield 0.04
        layer.setOpacity(255)
        if not hasattr(doc, "isIdle"):
            doc.refreshProjection()
        yield from self.wait_idle(doc)
        self.record("opacity", self.result(t0, t_last, pc()))

    def visibility(self, doc, layer):
        for on in (False, True):
            t0 = self.start()
            layer.setVisible(on)
            if not hasattr(doc, "isIdle"):
                doc.refreshProjection()
            t_last = pc()
            yield from self.wait_idle(doc)
            self.record("visibility", self.result(t0, t_last, pc()))
            yield 1.0

    def cameraraw(self, doc, mask):
        """Camera Raw dialog: what its preview waits for. Old: the whole
        document at full resolution (idle_after). Krita PS engine 7: the
        dialog filters a small copy itself (fast_preview_ms)."""
        k = Krita.instance()
        t0 = self.start()
        t_last = t0
        for i in range(8):
            f = k.filter("pscameraraw")
            cfg = f.configuration()
            for key, v in CAMERA_RAW.items():
                cfg.setProperty(key, float(v))
            cfg.setProperty("exposure", 0.1 * i)
            f.setConfiguration(cfg)
            mask.setFilter(f)
            if (RES["engine_level"] or 0) < 6:
                doc.refreshProjection()
            t_last = pc()
            yield 0.06
        yield from self.wait_idle(doc)
        r = self.result(t0, t_last, pc())
        f = k.filter("pscameraraw")
        if hasattr(f, "applyToImage"):
            cfg = f.configuration()
            for key, v in CAMERA_RAW.items():
                cfg.setProperty(key, float(v))
            f.setConfiguration(cfg)
            src = doc.thumbnail(900, 600)
            times = []
            for i in range(5):
                t = pc()
                out = f.applyToImage(src, 3)
                times.append(round((pc() - t) * 1000, 1))
            r["fast_preview_ms"] = times
            r["fast_preview_ok"] = bool(out is not None and not out.isNull())
        self.record("cameraraw", r)

    def cameraraw_gpu(self, win):
        """Krita PS engine 10: Camera Raw on the GPU - WARP here (the runner
        has no GPU, WARP is Windows' software renderer, slower than the CPU
        code: the times only matter on a real GPU) against the CPU: the
        dialog's preview (Filter.applyToImage) and the canvas (a filter mask,
        rendered tile by tile by Krita's threads). The results must match."""
        from krita import Selection
        k = Krita.instance()
        app = QApplication.instance()
        w, h = 1500, 1000
        doc = k.createDocument(w, h, "crgpu", "RGBA", "U8", "", 300.0)
        bg = doc.rootNode().childNodes()[0]
        rnd = random.Random(5)
        tile = bytearray(rnd.randbytes(256 * 4))
        tile[3::4] = b"\xff" * 256
        for y0 in range(0, h, 100):
            rows = bytearray()
            for y in range(y0, y0 + 100):
                k0 = (y * 13) % 256
                row = (bytes(tile[k0 * 4:]) + bytes(tile[:k0 * 4])) * (w // 256 + 1)
                rows += row[:w * 4]
            bg.setPixelData(bytes(rows), 0, y0, w, 100)
        for i in range(12):
            px = bytes(((i * 40) & 255, (i * 90) & 255, (i * 150) & 255, 255))
            bg.setPixelData(px * (180 * 120), 60 + i * 110, 80 + (i % 5) * 170, 180, 120)
        props = dict(CAMERA_RAW)
        props.update({"vig_amount": -30, "grain_amount": 20, "temperature": 15, "nr_color": 30})

        def config():
            f = k.filter("pscameraraw")
            cfg = f.configuration()
            for key, v in props.items():
                cfg.setProperty(key, float(v))
            f.setConfiguration(cfg)
            return f

        def mode(m):
            k.writeSetting("", "psCameraRawGpu", m)

        def sample(data):
            return data[::28]                  # every 7th pixel

        r = {}
        try:
            sel = Selection()
            sel.select(0, 0, w, h, 255)
            mask = doc.createFilterMask("Camera Raw Filter", config(), sel)
            mode("off")
            bg.addChildNode(mask, None)
            yield from self.wait_idle(doc, 300)
            outs = {}
            for m in ("off", "warp", "off"):
                mode(m)
                yield 0.8                      # the filter reads the setting every 0.4 s
                t = pc()
                mask.setFilter(config())
                yield 0.3
                yield from self.wait_idle(doc, 600)
                r["canvas_%s_s" % m] = round(pc() - t, 2)
                yield 0.3
                r["status_%s" % m] = str(app.property("ps_cameraraw_gpu"))
                outs.setdefault(m, sample(bytes(doc.pixelData(0, 0, w, h))))
            a, b = outs["off"], outs["warp"]
            diffs = [abs(x - y) for x, y in zip(a, b)]
            r["canvas_gpu_vs_cpu"] = {"max": max(diffs), "mean": round(sum(diffs) / len(diffs), 4),
                                      "over1": sum(1 for d in diffs if d > 1)}
            src = bg.thumbnail(900, 600)
            imgs = {}
            for m in ("off", "warp"):
                mode(m)
                yield 0.8
                f = config()
                times = []
                for i in range(3):
                    t = pc()
                    imgs[m] = f.applyToImage(src, 0)
                    times.append(round((pc() - t) * 1000, 1))
                r["preview_%s_ms" % m] = times
                yield 0.3
                r["preview_status_%s" % m] = str(app.property("ps_cameraraw_gpu"))
            r["preview_gpu_vs_cpu"] = image_diff(imgs["off"], imgs["warp"])
        finally:
            mode("auto")
            doc.setModified(False)
            doc.close()
        self.record("cameraraw_gpu", r)

    def gpu_slider(self, doc, canvas):
        """Krita PS engine 9: a Curves layer on top of the image, dragged -
        the graphics card shows it (no image recompute while dragging), then
        Krita renders the exact result. Also compares the canvas during the
        preview with the canvas after the exact render."""
        from krita import Selection
        k = Krita.instance()
        f = k.filter("perchannel")
        sel = Selection()
        sel.select(0, 0, W, H, 255)
        top = doc.createFilterLayer("Top Curves", f, sel)
        doc.rootNode().addChildNode(top, None)
        yield from self.wait_idle(doc, 60)
        yield 1.0
        for rep in range(2):
            t0 = self.start()
            t_last = t0
            idle_during = 0
            for i in range(24):
                v = 0.4 + 0.3 * abs(((i % 12) - 6) / 6.0)
                f = k.filter("perchannel")
                cfg = f.configuration()
                cfg.setProperty("curve0", "0,0;0.5,%.3f;1,1;" % v)
                f.setConfiguration(cfg)
                top.setFilter(f)
                t_last = pc()
                yield 0.04
                if i > 4 and idle(doc):
                    idle_during += 1
            yield 0.1
            during = None
            try:
                during = canvas.grabFramebuffer() if hasattr(canvas, "grabFramebuffer") else canvas.grab().toImage()
            except Exception:
                pass
            yield from self.wait_idle(doc)
            yield 0.6                      # the exact render after the pause
            yield from self.wait_idle(doc)
            r = self.result(t0, t_last, pc())
            r["idle_while_dragging"] = idle_during
            app = QApplication.instance()
            r["preview_state"] = str(app.property("ps_gpu_preview"))
            r["canvas_state"] = str(app.property("ps_gpu_preview_canvas"))
            try:
                after = canvas.grabFramebuffer() if hasattr(canvas, "grabFramebuffer") else canvas.grab().toImage()
                if during is not None and not during.isNull() and not after.isNull():
                    r["preview_vs_exact"] = image_diff(during, after)
            except Exception:
                r["diff_error"] = traceback.format_exc()[-300:]
            self.record("gpu_slider", r)
            yield 1.0
        top.remove()
        yield from self.wait_idle(doc)

    def clip_toggle(self, doc, layer):
        """Alt+click clipping: Krita's "inherit alpha" toggle on a layer
        (what the plugin runs), on and off."""
        k = Krita.instance()
        act = k.action("toggle_layer_inherit_alpha")
        if act is None:
            RES["notes"].append("no toggle_layer_inherit_alpha action")
            return
        doc.setActiveNode(layer)
        yield 0.5
        for i in range(2):
            t0 = self.start()
            act.trigger()
            t_last = pc()
            yield from self.wait_idle(doc)
            self.record("clip_toggle", self.result(t0, t_last, pc()))
            yield 0.8

    def adjustment_stack(self, doc, above):
        """Krita PS engine 16 (0023): 8 more adjustment layers; build time,
        process memory, then painting on a layer above them and below them
        (8 patches of 600 x 600 each). KRITA_PS_INPLACE=0 runs the old way
        (a copy of the image per adjustment layer) for comparison."""
        k = Krita.instance()
        root = doc.rootNode()
        mem0 = process_memory_mb()
        t0 = self.start()
        made = []
        top = above
        for i, (fid, props) in enumerate((("levels", {}), ("perchannel", {"curve0": "0,0;0.5,0.6;1,1;"}),
                                          ("hsvadjustment", {"h": 10}), ("colorbalance", {}),
                                          ("levels", {}), ("perchannel", {"curve0": "0,0;0.5,0.45;1,1;"}),
                                          ("hsvadjustment", {"s": -10}), ("desaturate", {}))):
            n = filter_layer(k, doc, "Stack %d" % i, fid, props)
            root.addChildNode(n, top)
            made.append(n)
            top = n
        doc.refreshProjection()
        t_last = pc()
        yield from self.wait_idle(doc, timeout=300)
        r = self.result(t0, t_last, pc())
        r["memory_mb_before"] = mem0
        r["memory_mb_after"] = process_memory_mb()
        r["inplace_env"] = os.environ.get("KRITA_PS_INPLACE", "")
        self.record("adjustment_stack_build", r)

        # brush strokes (real partial updates, as when painting) on a layer
        # above the stack and on one under it
        canvas = canvas_widget(k.activeWindow())
        brush = k.action("KritaShape/KisToolBrush")
        for where, layer_above in (("paint_above", top), ("paint_below", above)):
            n = doc.createNode("Paint " + where, "paintlayer")
            root.addChildNode(n, layer_above)
            doc.setActiveNode(n)
            if brush is not None:
                brush.trigger()
            yield from self.wait_idle(doc)
            yield 0.5
            if canvas is None:
                RES["notes"].append("no canvas for brush strokes")
                n.remove()
                continue
            c = canvas.rect().center()

            def send(kind, pos, buttons):
                ev = QMouseEvent(kind, pos, canvas.mapToGlobal(pos), Qt.LeftButton, buttons, Qt.NoModifier)
                QApplication.sendEvent(canvas, ev)

            t0 = self.start()
            for stroke in range(3):
                start = c + QPoint(-200, -60 + stroke * 60)
                send(QEvent.MouseButtonPress, start, Qt.LeftButton)
                for i in range(1, 31):
                    yield 0.02
                    send(QEvent.MouseMove, start + QPoint(i * 13, (i % 5) * 4), Qt.LeftButton)
                send(QEvent.MouseButtonRelease, start + QPoint(390, 0), Qt.NoButton)
                yield 0.05
            t_last = pc()
            yield from self.wait_idle(doc, timeout=300)
            r = self.result(t0, t_last, pc())
            r["memory_mb"] = process_memory_mb()
            r["below_cache_env"] = os.environ.get("KRITA_PS_BELOW_CACHE", "")
            self.record("adjustment_stack_" + where, r)
            n.remove()
            yield from self.wait_idle(doc)

        for n in made:
            n.remove()
        yield from self.wait_idle(doc)

    def add_adjustment(self, doc, above):
        """The plugin's "new adjustment layer" (Curves), then Ctrl+Z."""
        try:
            from ps_tools import adjustments
        except Exception:
            RES["notes"].append("no ps_tools.adjustments")
            return
        k = Krita.instance()
        doc.setActiveNode(above)
        yield 0.5
        t0 = self.start()
        node = adjustments.create("curves")
        t_last = pc()
        yield from self.wait_idle(doc)
        r = self.result(t0, t_last, pc())
        r["call_s"] = round(t_last - t0, 3)
        self.record("add_adjustment", r)
        yield 0.5
        if node is not None:
            node.remove()
        yield from self.wait_idle(doc)

    def move(self, doc, canvas, name, poke_lock):
        k = Krita.instance()
        act = None
        for action_name in ("KritaTransform/KisToolMove", "KisToolMove", "move_tool"):
            act = k.action(action_name)
            if act is not None:
                break
        if act is None:
            RES["notes"].append("no Move tool action")
            return
        act.trigger()
        yield 0.5
        if poke_lock and doc.tryBarrierLock():
            doc.unlock()                       # the old plugin poll
        yield 0.3
        c = canvas.rect().center()
        t0 = self.start()

        def send(kind, pos, buttons):
            ev = QMouseEvent(kind, pos, canvas.mapToGlobal(pos), Qt.LeftButton, buttons, Qt.NoModifier)
            QApplication.sendEvent(canvas, ev)

        send(QEvent.MouseButtonPress, c, Qt.LeftButton)
        for i in range(1, 21):
            yield 0.03
            send(QEvent.MouseMove, c + QPoint(i * 6, i * 3), Qt.LeftButton)
        send(QEvent.MouseButtonRelease, c + QPoint(120, 60), Qt.NoButton)
        yield 0.3
        # the Move tool keeps its stroke open (successive drags = one undo
        # step) until another tool is picked
        brush = k.action("KritaShape/KisToolBrush")
        if brush is not None:
            brush.trigger()
        t_last = pc()
        yield from self.wait_idle(doc)
        self.record(name, self.result(t0, t_last, pc()))
        yield 0.5
        k.action("edit_undo").trigger()
        yield from self.wait_idle(doc)
        yield 0.5

    def first_change(self, doc, layer, name, poke_lock):
        """The first change after a pause: with poke_lock what the old plugin
        did every 0.3-3 s (tryBarrierLock + unlock: Krita throws away the
        Instant Preview copies of all layers and has to rebuild them before
        the first preview)."""
        k = Krita.instance()
        if poke_lock and doc.tryBarrierLock():
            doc.unlock()
        yield 0.5
        t0 = self.start()
        f = k.filter("perchannel")
        cfg = f.configuration()
        cfg.setProperty("curve0", "0,0;0.5,%.3f;1,1;" % (0.5 + 0.1 * random.random()))
        f.setConfiguration(cfg)
        layer.setFilter(f)
        if not (RES["engine_level"] or 0) >= 2:
            doc.refreshProjection()
        t_last = pc()
        yield from self.wait_idle(doc)
        self.record(name, self.result(t0, t_last, pc()))

    # -------------------------------------------------------- the whole test
    # -------------------------------------------------------- opening files
    def files_suite(self, win):
        """Saves a layered document as KRA / PSD / TIFF / PNG, closes it and
        opens each file the way File > Open does (openDocument + a view)."""
        from krita import InfoObject
        k = Krita.instance()
        t = pc()
        doc, bg, painted, adj = build(k)
        root = doc.rootNode()
        extra = []
        above = bg
        for i in range(EXTRA_LAYERS):
            n = doc.createNode("Photo %d" % i, "paintlayer")
            root.addChildNode(n, above)
            fill_photo(n, 100 + i)
            n.setOpacity(200)
            extra.append(n)
            above = n
        g = doc.createGroupLayer("Group")
        root.addChildNode(g, painted[-1])
        for i in range(2):
            n = doc.createNode("In group %d" % i, "paintlayer")
            g.addChildNode(n, None)
            fill_part(n, 20 + i, W // 5 * (i + 1), H // 5, W // 2, H // 2)
        m = doc.createTransparencyMask("Mask")
        painted[0].addChildNode(m, None)
        m.setPixelData(b"\x80" * (W * H), 0, 0, W, H)
        doc.waitForDone()
        RES["files_build_s"] = round(pc() - t, 1)
        RES["files_layers"] = len(list(root.findChildNodes("", True)))
        base = os.path.join(os.path.dirname(OUT), "perf_files")
        os.makedirs(base, exist_ok=True)
        doc.setBatchmode(True)
        paths = []
        for ext in FILE_TYPES:
            path = os.path.join(base, "big." + ext)
            t = pc()
            ok = doc.exportImage(path, InfoObject())
            rec = {"save_s": round(pc() - t, 2), "ok": bool(ok),
                   "mb": round(os.path.getsize(path) / 1e6, 1) if os.path.exists(path) else None}
            if ext in ("psd", "tif") and os.path.exists(path):
                import hashlib
                with open(path, "rb") as f:
                    rec["sha256"] = hashlib.sha256(f.read()).hexdigest()[:16]
            self.record("save_" + ext, rec)
            if ok and os.path.exists(path):
                paths.append((ext, path))
        doc.close()
        yield 3.0
        for rep in range(2):
            for ext, path in paths:
                try:
                    yield from self.open_one(win, ext, path)
                except Exception:
                    RES["errors"].append("open %s: %s" % (ext, traceback.format_exc()))
                    save()
                yield 2.0

    def open_one(self, win, ext, path):
        k = Krita.instance()
        t0 = self.start()
        d = k.openDocument(path)
        t1 = pc()
        if d is None:
            RES["errors"].append("could not open " + path)
            return
        v = win.addView(d)
        k.setActiveDocument(d)
        t2 = pc()
        yield from self.wait_idle(d, 120)
        t3 = pc()
        # what happens right after (the first polls of plugins, thumbnails)
        yield 4.0
        self.timer.stop()
        gaps = sorted(self.gaps, reverse=True)
        after = [g for g in self.gaps]
        r = {"open_s": round(t1 - t0, 2), "view_s": round(t2 - t1, 2),
             "idle_after_view_s": round(t3 - t2, 2), "total_s": round(t3 - t0, 2),
             "freezes": [round(g, 3) for g in gaps[:5]],
             "frozen_total_s": round(sum(g - 0.005 for g in after if g > 0.05), 2)}
        # the initial composition alone (Krita runs it inside openDocument)
        t = pc()
        d.refreshProjection()
        d.waitForDone()
        r["full_refresh_s"] = round(pc() - t, 2)
        self.record("open_" + ext, r)
        d.setModified(False)
        d.close()
        yield 1.0

    # -------------------------------------------------------- idle with many layers
    def many_layers_suite(self, win):
        """A document with many layers (groups, adjustment layers, masks):
        how much the GUI stutters while nothing happens (plugin polls, Krita
        timers), and what the plugin's periodic work costs."""
        from krita import Selection
        k = Krita.instance()
        w, h = 3000, 2000
        doc = k.createDocument(w, h, "many", "RGBA", "U8", "", 300.0)
        root = doc.rootNode()
        n_layers = 0
        for gi in range(15):
            g = doc.createGroupLayer("Group %d" % gi)
            root.addChildNode(g, None)
            for li in range(8):
                n = doc.createNode("L %d.%d" % (gi, li), "paintlayer")
                g.addChildNode(n, None)
                px = bytes(((gi * 17) & 255, (li * 31) & 255, 90, 255))
                n.setPixelData(px * (200 * 150), 100 * li, 80 * gi, 200, 150)
                n_layers += 1
                if li == 3:
                    m = doc.createTransparencyMask("Mask")
                    n.addChildNode(m, None)
            f = k.filter("hsvadjustment")
            sel = Selection()
            sel.select(0, 0, w, h, 255)
            a = doc.createFilterLayer("Hue %d" % gi, f, sel)
            g.addChildNode(a, None)
            n_layers += 1
        doc.waitForDone()
        win.addView(doc)
        k.setActiveDocument(doc)
        yield 3.0
        yield from self.wait_idle(doc, 60)
        RES["many_layers"] = n_layers
        # stutter while idle
        for rep in range(2):
            self.start()
            yield 10.0
            self.timer.stop()
            gaps = sorted(self.gaps, reverse=True)
            self.record("idle_stutter", {"max_gaps": [round(g, 3) for g in gaps[:6]],
                                         "gaps_over_30ms": len([g for g in self.gaps if g > 0.03]),
                                         "stalled_s": round(sum(g - 0.005 for g in self.gaps if g > 0.02), 3)})
        # the plugin's periodic work, called directly
        ext = [e for e in k.extensions() if type(e).__module__.startswith("ps_tools")]
        if ext:
            ext = ext[0]
            for name in ("_poll", "_auto_tick"):
                fn = getattr(ext, name, None)
                if fn is None:
                    continue
                times = []
                for i in range(30):
                    t = pc()
                    fn()
                    times.append((pc() - t) * 1000)
                    yield 0.02
                times.sort()
                rec = {"median_ms": round(times[len(times) // 2], 2),
                       "max_ms": round(times[-1], 2), "sum_ms": round(sum(times), 1)}
                if name == "_poll":
                    import cProfile
                    import io
                    import pstats
                    prof = cProfile.Profile()
                    prof.enable()
                    for i in range(20):
                        fn()
                    prof.disable()
                    out = io.StringIO()
                    pstats.Stats(prof, stream=out).sort_stats("cumulative").print_stats(25)
                    rec["profile"] = out.getvalue()[-6000:]
                self.record("plugin" + name, rec)
        doc.setModified(False)

    def script(self):
        k = Krita.instance()
        RES["version"] = k.version()
        RES["engine_level"] = QApplication.instance().property("ps_tools_engine")
        RES["extensions"] = [type(e).__module__ for e in k.extensions()]
        RES["settings"] = {key: k.readSetting("", key, "?") for key in
                           ("canvasState", "OpenGLRenderer", "useOpenGL", "levelOfDetailEnabled")}
        win = k.activeWindow()
        win.qwindow().showMaximized()
        yield 2.0
        if SUITE == "files":
            yield from self.files_suite(win)
            try:
                yield from self.many_layers_suite(win)
            except Exception:
                RES["errors"].append("many layers: " + traceback.format_exc())
            return
        t = pc()
        doc, bg, painted, adj = build(k)
        RES["build_s"] = round(pc() - t, 1)
        view = win.addView(doc)
        k.setActiveDocument(doc)
        yield 4.0
        yield from self.wait_idle(doc, 120)
        canvas = canvas_widget(win)
        RES["canvas_widget"] = canvas.metaObject().className() if canvas else None
        RES["canvas_size"] = [canvas.width(), canvas.height()] if canvas else None
        try:
            RES["zoom"] = view.canvas().zoomLevel()
        except Exception:
            pass
        RES["screen"] = [QApplication.primaryScreen().size().width(),
                         QApplication.primaryScreen().size().height()]
        if canvas is None:
            RES["errors"].append("no canvas widget")
            return
        canvas.installEventFilter(self.counter)
        save()
        yield 2.0
        for rep in range(REPEAT):
            for name, fn in (("slider", lambda: self.slider(doc, adj["Curves"])),
                             ("opacity", lambda: self.opacity(doc, painted[2])),
                             ("visibility", lambda: self.visibility(doc, bg))):
                try:
                    doc.setActiveNode(adj["Curves"] if name == "slider" else painted[2])
                    yield 1.0
                    yield from fn()
                    yield 1.0
                except Exception:
                    RES["errors"].append(name + ": " + traceback.format_exc())
                    save()
            for name, fn in (("gpu_slider", lambda: self.gpu_slider(doc, canvas)),
                             ("clip_toggle", lambda: self.clip_toggle(doc, painted[2])),
                             ("add_adjustment", lambda: self.add_adjustment(doc, painted[2])),
                             ("adjustment_stack", lambda: self.adjustment_stack(doc, adj["Levels"]))):
                try:
                    yield 1.0
                    yield from fn()
                except Exception:
                    RES["errors"].append(name + ": " + traceback.format_exc())
                    save()
            for name, poke in (("first_change", False), ("first_change_after_poll", True)):
                try:
                    yield 1.0
                    yield from self.first_change(doc, adj["Curves"], name, poke)
                except Exception:
                    RES["errors"].append(name + ": " + traceback.format_exc())
                    save()
            for name, poke in (("move", False), ("move_after_poll", True)):
                try:
                    doc.setActiveNode(painted[2])
                    yield 1.0
                    yield from self.move(doc, canvas, name, poke)
                except Exception:
                    RES["errors"].append(name + ": " + traceback.format_exc())
                    save()
        if "pscameraraw" in k.filters():
            try:
                from krita import Selection
                f = k.filter("pscameraraw")
                sel = Selection()
                sel.select(0, 0, W, H, 255)
                mask = doc.createFilterMask("Camera Raw Filter", f, sel)
                bg.addChildNode(mask, None)
                yield from self.wait_idle(doc, 120)
                for rep in range(2):
                    yield 1.0
                    yield from self.cameraraw(doc, mask)
            except Exception:
                RES["errors"].append("cameraraw: " + traceback.format_exc())
                save()
        if (RES["engine_level"] or 0) >= 10:
            try:
                yield from self.cameraraw_gpu(win)
            except Exception:
                RES["errors"].append("cameraraw_gpu: " + traceback.format_exc())
                save()
        doc.setModified(False)


class PerfProbeExtension(Extension):
    def setup(self):
        self.probe = Probe()
        Krita.instance().notifier().windowCreated.connect(
            lambda: QTimer.singleShot(8000, self.probe.go))
        QTimer.singleShot(1500000, lambda: (RES["errors"].append("timeout"), save(), os._exit(1)))

    def createActions(self, window):
        pass


Krita.instance().addExtension(PerfProbeExtension(Krita.instance()))
