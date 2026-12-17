# -*- coding: utf-8 -*-
"""CI only: checks the Photoshop Layers panel and layer commands of Krita PS
(engine level 11, krita/patches/0019) in the real Krita window, then quits.
Results: $PROBE_OUT (JSON), printed and judged by
.github/workflows/layers-probe.yml.

Every check builds its own small layer stack in one document and drives
Krita the way a user does: Krita's actions (the menu entries / shortcuts),
Ctrl+Z, and mouse clicks sent to the Layers docker."""
import json
import os
import time
import traceback

from krita import Extension, Krita
from PyQt5.QtCore import QEvent, QPoint, QPointF, Qt, QTimer
from PyQt5.QtGui import QKeyEvent, QImage, QMouseEvent
from PyQt5.QtWidgets import QApplication, QComboBox, QDockWidget, QTreeView, QWidget

W = H = 64
OUT = os.environ.get("PROBE_OUT", os.path.expanduser("~/layers_probe.json"))
RES = {"errors": [], "checks": {}, "engine_level": None}
pc = time.perf_counter


def save():
    with open(OUT, "w") as f:
        json.dump(RES, f, indent=1)


def check(name, ok, **info):
    info["ok"] = bool(ok)
    RES["checks"][name] = info
    save()


def act(name):
    a = Krita.instance().action(name)
    if a is None:
        raise RuntimeError("no action " + name)
    a.trigger()


def solid(node, r, g, b, a=255):
    node.setPixelData(bytes((b, g, r, a)) * (W * H), 0, 0, W, H)


def pixel(doc, x, y):
    b, g, r, a = bytes(doc.pixelData(x, y, 1, 1))[:4]
    return [r, g, b, a]


def names(parent):
    """child names, bottom to top"""
    return [c.name() for c in parent.childNodes()]


class Probe(object):
    def __init__(self):
        self.steps = self.script()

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

    # ------------------------------------------------------------ helpers
    def wait_idle(self, timeout=20):
        t_end = pc() + timeout
        while pc() < t_end:
            yield 0.05
            if self.doc.isIdle() if hasattr(self.doc, "isIdle") else True:
                yield 0.15
                return

    def fresh(self):
        """removes every layer: each check starts from an empty document"""
        for c in list(self.root.childNodes()):
            c.remove()
        yield from self.wait_idle()

    def paint(self, name, rgb=(128, 128, 128), above=None, parent=None):
        n = self.doc.createNode(name, "paintlayer")
        (parent or self.root).addChildNode(n, above)
        solid(n, *rgb)
        return n

    def activate(self, node):
        self.doc.setActiveNode(node)
        return 0.3

    def find(self, name, node=None):
        node = node or self.root
        for c in node.childNodes():
            if c.name() == name:
                return c
            r = self.find(name, c)
            if r is not None:
                return r
        return None

    def layers_view(self):
        qwin = Krita.instance().activeWindow().qwindow()
        dock = qwin.findChild(QDockWidget, "KisLayerBox")
        return dock.findChild(QTreeView, "listLayers") if dock else None

    def row_of(self, view, node):
        """the docker row (index) of a top-level node, found by name"""
        model = view.model()
        for r in range(model.rowCount()):
            idx = model.index(r, 0)
            if idx.data() == node.name():
                return idx
        return None

    def click(self, view, pos, mods=Qt.NoModifier):
        vp = view.viewport()
        for t in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease):
            ev = QMouseEvent(t, QPointF(pos), Qt.LeftButton,
                             Qt.LeftButton if t == QEvent.MouseButtonPress else Qt.NoButton, mods)
            QApplication.sendEvent(vp, ev)

    # ------------------------------------------------------------- checks
    def script(self):
        k = Krita.instance()
        yield 1.0
        RES["engine_level"] = QApplication.instance().property("ps_tools_engine")
        # the plugin shipped with Krita PS is the one in use (not a copy in
        # the user's folder) and it is on without being turned on
        try:
            import ps_tools, os
            path = os.path.abspath(ps_tools.__file__)
            user = os.path.abspath(os.environ.get("APPDATA") or os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~"))
            check("bundled_plugin", not path.lower().startswith(user.lower()) and not getattr(ps_tools, "USER_COPY", False)
                  and hasattr(ps_tools, "core"), path=path)
        except Exception:
            check("bundled_plugin", False, error=traceback.format_exc())
        self.doc = doc = k.createDocument(W, H, "layers probe", "RGBA", "U8", "", 72.0)
        win = k.activeWindow()
        win.addView(doc)
        yield 3.0
        self.root = doc.rootNode()
        view = self.layers_view()
        RES["layers_view"] = view is not None

        checks = [self.c_mask_folded, self.c_mask_thumbnail_clicks, self.c_delete_active_mask,
                  self.c_clip_undo, self.c_release_above, self.c_alt_click_boundary,
                  self.c_new_layer_in_stack, self.c_new_layer_above_group,
                  self.c_move_into_stack, self.c_move_out_of_stack, self.c_group_stack,
                  self.c_filter_on_mask, self.c_levels_on_mask, self.c_layer_to_mask_gray,
                  self.c_adjustment_mask_no_hole, self.c_apply_layer_mask,
                  self.c_mask_density, self.c_mask_feather, self.c_adjustment_white_mask,
                  self.c_adjustment_one_undo, self.c_rows_like_photoshop,
                  self.c_clear_adjustment, self.c_sampler_current_below,
                  self.c_adjustment_in_place, self.c_adjustment_in_place_edits,
                  self.c_object_selection, self.c_content_aware_fill,
                  self.c_below_cache, self.c_spot_healing, self.c_clone_current_below,
                  self.c_quick_selection, self.c_select_and_mask, self.c_adjustment_stack_added,
                  self.c_caf_railing, self.c_object_selection_lasso, self.c_remove_selected,
                  self.c_crop_snap, self.c_clarity_dehaze, self.c_group_toggle,
                  self.c_sampler_below_filters, self.c_sampler_group_mask,
                  self.c_remove_layers, self.c_generative_fill]
        only = os.environ.get("PROBE_ONLY")
        if only:        # (local runs) a comma-separated list of check names
            checks = [c for c in checks if c.__name__[2:] in only.split(",")]
        for c in checks:
            try:
                yield from self.fresh()
                yield from c(view)
            except Exception:
                check(c.__name__[2:], False, error=traceback.format_exc())
        doc.setModified(False)

    def c_mask_folded(self, view):
        """a layer mask is a thumbnail in its layer's row, not a row"""
        a = self.paint("A")
        yield self.activate(a)
        act("add_new_transparency_mask")
        yield from self.wait_idle()
        masks = [c for c in a.childNodes() if c.type() == "transparencymask"]
        idx = self.row_of(view, a)
        rows = view.model().rowCount(idx) if idx is not None else -1
        active = self.doc.activeNode()
        check("mask_folded", len(masks) == 1 and rows == 0 and idx is not None
              and active is not None and active.type() == "transparencymask"
              and view.currentIndex().data() == "A",
              masks=len(masks), rows_under_layer=rows,
              active=active.type() if active else None,
              current_row=view.currentIndex().data())

    def c_mask_thumbnail_clicks(self, view):
        """click on the mask thumbnail edits the mask, on the layer
        thumbnail the layer; clicking the row keeps editing the mask"""
        a = self.paint("A")
        yield self.activate(a)
        act("add_new_transparency_mask")
        yield from self.wait_idle()
        yield self.activate(a)
        idx = self.row_of(view, a)
        rect = view.visualRect(idx)
        h = rect.height()
        self.click(view, QPoint(rect.left() + int(h * 1.5), rect.center().y()))
        yield 0.5
        on_mask = self.doc.activeNode().type()
        self.click(view, QPoint(rect.left() + int(h * 2) + 40, rect.center().y()))   # the name
        yield 0.5
        after_row = self.doc.activeNode().type()
        self.click(view, QPoint(rect.left() + h // 2, rect.center().y()))
        yield 0.5
        on_layer = self.doc.activeNode().type()
        self.click(view, QPoint(rect.left() + int(h * 1.5), rect.center().y()), Qt.ShiftModifier)
        yield from self.wait_idle()
        mask = [c for c in a.childNodes() if c.type() == "transparencymask"][0]
        disabled = not mask.visible()
        check("mask_thumbnail_clicks",
              on_mask == "transparencymask" and after_row == "transparencymask"
              and on_layer == "paintlayer" and disabled,
              mask_click=on_mask, row_click=after_row, layer_click=on_layer,
              shift_click_disables=disabled)

    def c_delete_active_mask(self, view):
        """Delete with the mask being edited removes the mask, not the layer"""
        a = self.paint("A")
        yield self.activate(a)
        act("add_new_transparency_mask")
        yield from self.wait_idle()
        act("remove_layer")
        yield from self.wait_idle()
        kids = [c.type() for c in a.childNodes()] if self.find("A") else None
        check("delete_active_mask", kids == [], layer_kids=kids)

    def c_clip_undo(self, view):
        """Ctrl+Alt+G clips, Ctrl+Z undoes it in one step"""
        base = self.paint("Base")
        a = self.paint("A", above=base)
        yield self.activate(a)
        act("toggle_layer_inherit_alpha")
        yield from self.wait_idle()
        on = a.inheritAlpha()
        act("edit_undo")
        yield from self.wait_idle()
        undone = a.inheritAlpha()
        act("edit_redo")
        yield from self.wait_idle()
        check("clip_undo", on and not undone and a.inheritAlpha(),
              clipped=on, after_undo=undone, after_redo=a.inheritAlpha())

    def c_release_above(self, view):
        """Release Clipping Mask releases the layer and the clipped ones above"""
        base = self.paint("Base")
        a = self.paint("A", above=base)
        b = self.paint("B", above=a)
        a.setInheritAlpha(True)
        b.setInheritAlpha(True)
        yield from self.wait_idle()
        yield self.activate(a)
        act("toggle_layer_inherit_alpha")
        yield from self.wait_idle()
        released = (a.inheritAlpha(), b.inheritAlpha())
        act("edit_undo")
        yield from self.wait_idle()
        check("release_above", released == (False, False) and a.inheritAlpha() and b.inheritAlpha(),
              released=released, after_undo=(a.inheritAlpha(), b.inheritAlpha()))

    def c_alt_click_boundary(self, view):
        """Alt+click on the line between two layers clips the upper one"""
        base = self.paint("Base")
        a = self.paint("A", above=base)
        yield from self.wait_idle()
        ia, ib = self.row_of(view, a), self.row_of(view, base)
        ra, rb = view.visualRect(ia), view.visualRect(ib)
        y = (ra.bottom() + rb.top()) // 2
        self.click(view, QPoint(ra.center().x(), y), Qt.AltModifier)
        yield from self.wait_idle()
        check("alt_click_boundary", a.inheritAlpha() and not base.inheritAlpha(),
              upper_clipped=a.inheritAlpha(), rows=[ra.top(), ra.bottom(), rb.top(), rb.bottom()])

    def c_new_layer_in_stack(self, view):
        """a new layer made while a clipped layer is active is clipped"""
        base = self.paint("Base")
        a = self.paint("A", above=base)
        a.setInheritAlpha(True)
        yield from self.wait_idle()
        yield self.activate(a)
        act("add_new_paint_layer")
        yield from self.wait_idle()
        new = self.doc.activeNode()
        order = names(self.root)
        check("new_layer_in_stack", new is not None and new.name() not in ("A", "Base")
              and new.inheritAlpha() and order.index(new.name()) == order.index("A") + 1,
              new=new.name() if new else None, clipped=new.inheritAlpha() if new else None,
              order=order)

    def c_new_layer_above_group(self, view):
        """a new layer made while a group is active goes above the group"""
        self.paint("Bottom")
        g = self.doc.createGroupLayer("G")
        self.root.addChildNode(g, None)
        self.paint("Inside", parent=g)
        g.setCollapsed(False)
        yield from self.wait_idle()
        yield self.activate(g)
        act("add_new_paint_layer")
        yield from self.wait_idle()
        new = self.doc.activeNode()
        parent = new.parentNode() if new else None
        order = names(self.root)
        check("new_layer_above_group", new is not None and parent is not None
              and parent.uniqueId() == self.root.uniqueId()
              and order.index(new.name()) == order.index("G") + 1,
              order=order, inside=names(g))

    def c_move_into_stack(self, view):
        """a layer moved up between a base and its clipped layer is clipped,
        one Ctrl+Z puts it back unclipped"""
        p = self.paint("P")
        base = self.paint("Base", above=p)
        c = self.paint("C", above=base)
        c.setInheritAlpha(True)
        yield from self.wait_idle()
        yield self.activate(p)
        act("move_layer_up")
        yield from self.wait_idle()
        yield 1.0
        moved = names(self.root)
        clipped = p.inheritAlpha()
        act("edit_undo")
        yield from self.wait_idle()
        check("move_into_stack", moved == ["Base", "P", "C"] and clipped
              and names(self.root) == ["P", "Base", "C"] and not p.inheritAlpha(),
              after_move=moved, clipped=clipped, after_undo=names(self.root),
              clipped_after_undo=p.inheritAlpha())

    def c_move_out_of_stack(self, view):
        """a clipped layer moved above the stack is released"""
        base = self.paint("Base")
        c = self.paint("C", above=base)
        self.paint("T", above=c)
        c.setInheritAlpha(True)
        yield from self.wait_idle()
        yield self.activate(c)
        act("move_layer_up")
        yield from self.wait_idle()
        yield 1.0
        check("move_out_of_stack", names(self.root) == ["Base", "T", "C"] and not c.inheritAlpha(),
              order=names(self.root), clipped=c.inheritAlpha())

    def c_group_stack(self, view):
        """Ctrl+G on a clipped layer groups the whole stack"""
        self.paint("Under")
        base = self.paint("Base", above=self.find("Under"))
        c = self.paint("C", above=base)
        c.setInheritAlpha(True)
        yield from self.wait_idle()
        yield self.activate(c)
        act("create_quick_group")
        yield from self.wait_idle()
        yield 1.0
        group = c.parentNode()
        inside = names(group) if group is not None else None
        check("group_stack", group is not None and group.type() == "grouplayer"
              and inside == ["Base", "C"] and c.inheritAlpha(),
              top=names(self.root), inside=inside, clipped=c.inheritAlpha())

    def _mask_with(self, value):
        a = self.paint("A")
        mask = self.doc.createTransparencyMask("Mask")
        a.addChildNode(mask, None)
        mask.setPixelData(bytes([value]) * (W * H), 0, 0, W, H)
        return a, mask

    def c_filter_on_mask(self, view):
        """Invert works on a mask (as on a grayscale image)"""
        a, mask = self._mask_with(64)
        yield from self.wait_idle()
        Krita.instance().filter("invert").apply(mask, 0, 0, W, H)
        yield from self.wait_idle()
        v = bytes(mask.pixelData(5, 5, 1, 1))[0]
        check("filter_on_mask", abs(v - 191) <= 1, value=v, expected=191)

    def c_levels_on_mask(self, view):
        """Levels (a colour adjustment) works on a mask"""
        a, mask = self._mask_with(100)
        yield from self.wait_idle()
        f = Krita.instance().filter("levels")
        cfg = f.configuration()
        props = cfg.properties()
        # black point 0 -> 50 / 255 of the input: 100 -> about 61
        if "blackvalue" in props:
            cfg.setProperty("blackvalue", 50)
        else:
            cfg.setProperty("lightness", "0.196078;1;1;0;1")
        f.setConfiguration(cfg)
        f.apply(mask, 0, 0, W, H)
        yield from self.wait_idle()
        v = bytes(mask.pixelData(5, 5, 1, 1))[0]
        check("levels_on_mask", v < 95, value=v, before=100, props=sorted(props.keys())[:12])

    def c_layer_to_mask_gray(self, view):
        """a gray layer turned into a mask keeps its gray level (128 -> 128)"""
        self.paint("Under", rgb=(255, 255, 255))
        g = self.paint("Gray", rgb=(128, 128, 128), above=self.find("Under"))
        yield from self.wait_idle()
        yield self.activate(g)
        act("convert_to_transparency_mask")
        yield from self.wait_idle()
        found = []

        def walk(n):
            for c in n.childNodes():
                if c.type() == "transparencymask":
                    found.append(c)
                walk(c)
        walk(self.root)
        v = bytes(found[0].pixelData(5, 5, 1, 1))[0] if found else None
        check("layer_to_mask_gray", v is not None and abs(v - 128) <= 1, value=v, masks=len(found))

    def c_adjustment_mask_no_hole(self, view):
        """a mask on an adjustment layer ("Copy") only limits the adjustment"""
        from krita import Selection
        bg = self.paint("Bg", rgb=(200, 30, 30))
        f = Krita.instance().filter("invert")
        sel = Selection()
        sel.select(0, 0, W, H, 255)
        adj = self.doc.createFilterLayer("Invert", f, sel)
        self.root.addChildNode(adj, bg)
        mode = adj.blendingMode()
        mask = self.doc.createTransparencyMask("Mask")
        adj.addChildNode(mask, None)
        data = bytearray(W * H)
        for y in range(H):
            for x in range(W // 2, W):
                data[y * W + x] = 255
        mask.setPixelData(bytes(data), 0, 0, W, H)
        yield from self.wait_idle()
        self.doc.refreshProjection()
        yield from self.wait_idle()
        left, right = pixel(self.doc, 5, 5), pixel(self.doc, W - 5, 5)
        check("adjustment_mask_no_hole",
              left[3] == 255 and abs(left[0] - 200) <= 2 and right[3] == 255 and abs(right[0] - 55) <= 2,
              left=left, right=right, blending=mode)


    def c_apply_layer_mask(self, view):
        """Apply Layer Mask (Krita's Write as Alpha): the mask becomes the
        layer's transparency and is gone"""
        a = self.paint("A", rgb=(10, 200, 10))
        mask = self.doc.createTransparencyMask("Mask")
        a.addChildNode(mask, None)
        data = bytearray(W * H)
        for y in range(H):
            for x in range(W // 2, W):
                data[y * W + x] = 255
        mask.setPixelData(bytes(data), 0, 0, W, H)
        yield from self.wait_idle()
        yield self.activate(mask)
        act("split_alpha_write")
        yield from self.wait_idle()
        kids = [c.type() for c in a.childNodes()]
        left = bytes(a.pixelData(5, 5, 1, 1))[3]
        right = bytes(a.pixelData(W - 5, 5, 1, 1))[3]
        check("apply_layer_mask", kids == [] and left == 0 and right == 255,
              kids=kids, left_alpha=left, right_alpha=right)


    def _red_over_white(self, mask_bytes):
        self.paint("White", rgb=(255, 255, 255))
        red = self.paint("Red", rgb=(255, 0, 0), above=self.find("White"))
        mask = self.doc.createTransparencyMask("Mask")
        red.addChildNode(mask, None)
        mask.setPixelData(bytes(mask_bytes), 0, 0, W, H)
        return red, mask

    def c_mask_density(self, view):
        """Density 50 %: a black mask shows the layer at half; one undo step;
        kept in .kra"""
        if not hasattr(Krita.instance().activeDocument().rootNode(), "psMaskDensity"):
            check("mask_density", False, error="no Node.psMaskDensity (engine level < 13)")
            return
        red, mask = self._red_over_white(b"\x00" * (W * H))
        yield from self.wait_idle()
        hidden = pixel(self.doc, 5, 5)
        mask.setPsMaskDensity(50, True)
        yield from self.wait_idle()
        half = pixel(self.doc, 5, 5)
        act("edit_undo")
        yield from self.wait_idle()
        undone = (mask.psMaskDensity(), pixel(self.doc, 5, 5))
        act("edit_redo")
        yield from self.wait_idle()
        import tempfile
        path = os.path.join(tempfile.gettempdir(), "layers_probe_density.kra")
        self.doc.saveAs(path)
        yield from self.wait_idle()
        back = Krita.instance().openDocument(path)
        kept = None
        if back is not None:
            back.waitForDone()
            r = next((n for n in back.rootNode().childNodes() if n.name() == "Red"), None)
            m = next((c for c in r.childNodes() if c.type() == "transparencymask"), None) if r else None
            kept = m.psMaskDensity() if m is not None else None
            back.close()
        check("mask_density", hidden[1] > 250 and 115 <= half[1] <= 140 and half[0] > 250
              and undone[0] == 100 and undone[1][1] > 250 and kept == 50,
              hidden=hidden, half=half, after_undo=undone, kept_in_kra=kept)

    def c_mask_feather(self, view):
        """Feather blurs the mask edge while drawing (the mask stays sharp)"""
        if not hasattr(Krita.instance().activeDocument().rootNode(), "psMaskFeather"):
            check("mask_feather", False, error="no Node.psMaskFeather (engine level < 13)")
            return
        data = bytearray(W * H)
        for y in range(H):
            for x in range(W // 2, W):
                data[y * W + x] = 255
        red, mask = self._red_over_white(data)
        yield from self.wait_idle()
        x = W // 2 - 2
        sharp = pixel(self.doc, x, 20)
        mask.setPsMaskFeather(6.0)
        yield from self.wait_idle()
        soft = pixel(self.doc, x, 20)
        raw = bytes(mask.pixelData(x, 20, 1, 1))[0]
        check("mask_feather", sharp[1] > 250 and 30 < soft[1] < 245 and raw == 0,
              sharp=sharp, feathered=soft, mask_pixel=raw)


    def c_adjustment_white_mask(self, view):
        """a new adjustment layer (ps_tools' Layer > New Adjustment Layer) has a
        white layer mask, like Photoshop; the adjustment stays the active node"""
        import importlib
        try:
            adjustments = importlib.import_module("ps_tools.adjustments")
        except Exception:
            check("adjustment_white_mask", False, error="ps_tools not loaded")
            return
        base = self.paint("Base", rgb=(100, 150, 200))
        yield self.activate(base)
        node = adjustments.create("curves")
        yield from self.wait_idle()
        masks = [c for c in node.childNodes() if c.type() == "transparencymask"] if node else []
        value = bytes(masks[0].pixelData(5, 5, 1, 1))[0] if masks else None
        active = self.doc.activeNode()
        check("adjustment_white_mask", len(masks) == 1 and value == 255 and active is not None
              and active.type() == "filterlayer" and view.model().rowCount(self.row_of(view, node)) == 0,
              masks=len(masks), value=value, active=active.type() if active else None)
        if not masks:
            return

        # the GPU preview (0018) still takes it; a painted mask rules it out
        def preview_state():
            f = node.filter()
            cfg = f.configuration()
            cfg.setProperty("curve0", "0,0;0.5,0.%d;1,1;" % (40 + len(states)))
            f.setConfiguration(cfg)
            node.setFilter(f)
            return str(QApplication.instance().property("ps_gpu_preview"))
        states = []
        states.append(preview_state())
        yield from self.wait_idle()
        yield 2.0                       # the preview session ends (exact render)
        masks[0].setPixelData(bytes([0] * 100), 0, 0, 10, 10)
        yield from self.wait_idle()
        states.append(preview_state())
        yield from self.wait_idle()
        white_ok = states[0].startswith("on:") or states[0].endswith("layer: eligible")
        painted_ok = "has a mask" in states[1]
        check("gpu_preview_white_mask", white_ok and painted_ok, states=states)


    def c_adjustment_one_undo(self, view):
        """a new adjustment layer made with a selection: the selection is its
        mask, and one Ctrl+Z takes the whole layer away (Photoshop)"""
        import importlib
        from krita import Selection
        adjustments = importlib.import_module("ps_tools.adjustments")
        base = self.paint("Base", rgb=(100, 150, 200))
        yield self.activate(base)
        sel = Selection()
        sel.select(0, 0, W // 2, H, 255)
        self.doc.setSelection(sel)
        yield from self.wait_idle()
        node = adjustments.create("invert")
        yield from self.wait_idle()
        masks = [c for c in node.childNodes() if c.type() == "transparencymask"] if node else []
        left = bytes(masks[0].pixelData(2, 2, 1, 1))[0] if masks else None
        right = bytes(masks[0].pixelData(W - 3, 2, 1, 1))[0] if masks else None
        Krita.instance().action("edit_undo").trigger()
        yield from self.wait_idle()
        yield 0.5
        names = [c.name() for c in self.root.childNodes() if c.type() != "selectionmask"]
        Krita.instance().action("deselect").trigger()
        yield from self.wait_idle()
        check("adjustment_one_undo", len(masks) == 1 and left == 255 and right == 0 and names == ["Base"],
              masks=len(masks), left=left, right=right, after_undo=names)


    # ------------------------------------------------- engine 15 (0022)
    def c_rows_like_photoshop(self, view):
        """rows like Photoshop: group = folder slot (no thumbnail), adjustment
        layer = icon of its kind, "Normal" instead of "Copy"; screenshot of
        the panel next to the results"""
        import importlib
        from PyQt5.QtCore import Qt as _Qt
        adjustments = importlib.import_module("ps_tools.adjustments")
        base = self.paint("Base", rgb=(100, 150, 200))
        grp = self.doc.createGroupLayer("Group A")
        self.root.addChildNode(grp, base)
        self.paint("Inside", rgb=(10, 200, 10), parent=grp)
        gm = self.doc.createTransparencyMask("Mask")
        grp.addChildNode(gm, None)
        yield from self.wait_idle()
        yield self.activate(grp)
        adj = adjustments.create("levels")
        yield from self.wait_idle()
        yield 0.5
        model = view.model()
        rows = {}
        for r in range(model.rowCount()):
            idx = model.index(r, 0)
            rows[idx.data()] = idx
        adj_idx = rows.get(adj.name() if adj else "")
        info_role = None
        if adj_idx is not None:
            for role in range(_Qt.UserRole, _Qt.UserRole + 99):
                try:
                    v = adj_idx.data(role)
                except Exception:
                    continue
                if isinstance(v, dict) and "fill" in v:
                    info_role = role
                    break
        kinds = {}
        if info_role is not None:
            for name, idx in rows.items():
                kinds[name] = idx.data(info_role - 1)
        info = adj_idx.data(info_role) if (adj_idx is not None and info_role) else None
        dock = Krita.instance().activeWindow().qwindow().findChild(QDockWidget, "KisLayerBox")
        combo = dock.findChild(QComboBox, "cmbComposite") if dock else None
        blend_text = combo.currentText() if combo else None
        try:
            view.viewport().grab().save(os.path.join(os.path.dirname(OUT) or ".", "layers_rows.png"))
        except Exception:
            pass
        check("rows_like_photoshop",
              kinds.get("Group A") == 2 and kinds.get("Base") == 1 and adj is not None
              and kinds.get(adj.name()) == 3 and (info or {}).get("kind") == "levels"
              and adj.psAdjustmentKind() == "levels" and blend_text == "Normal"
              and adj.blendingMode() == "copy",
              kinds=kinds, info=str(info), blend_text=blend_text,
              blend=adj.blendingMode() if adj else None)

    def c_clear_adjustment(self, view):
        """Clear (Edit > Clear) on an adjustment layer does nothing (Krita
        cleared its built-in selection: the adjustment stopped working)"""
        import importlib
        adjustments = importlib.import_module("ps_tools.adjustments")
        base = self.paint("Base", rgb=(100, 150, 200))
        yield self.activate(base)
        node = adjustments.create("invert")
        yield from self.wait_idle()
        self.doc.refreshProjection()
        before = pixel(self.doc, 5, 5)
        yield self.activate(node)
        act("clear")
        yield from self.wait_idle()
        self.doc.refreshProjection()
        after = pixel(self.doc, 5, 5)
        check("clear_adjustment", before[:3] == [155, 105, 55] and after == before,
              before=before, after=after)

    def c_sampler_current_below(self, view):
        """Color Sampler: Sample "Current & Below" / "All Layers" from its
        options bar in the tool bar; brush controls hidden meanwhile"""
        k = Krita.instance()
        self.paint("Blue", rgb=(0, 0, 255))
        empty = self.doc.createNode("Empty", "paintlayer")
        self.root.addChildNode(empty, self.find("Blue"))
        self.paint("Red", rgb=(255, 0, 0), above=empty)
        yield from self.wait_idle()
        yield self.activate(empty)
        qwin = k.activeWindow().qwindow()
        k.action("KritaSelected/KisToolColorSampler").trigger()
        yield 1.0
        bar = qwin.findChild(QWidget, "psColorSamplerOptionsBar")
        composite = k.action("composite_actions")
        try:
            from PyQt5.QtWidgets import QToolBar
            tb = qwin.findChild(QToolBar, "BrushesAndStuff")
            if tb is not None:
                tb.grab().save(os.path.join(os.path.dirname(OUT) or ".", "toolbar_sampler.png"))
        except Exception:
            pass
        self.doc.refreshProjection()
        info = {"stack": names(self.root), "image": pixel(self.doc, 32, 32),
                "bar": bar is not None and bar.isVisible(),
                "brush_controls_hidden": composite is not None and not composite.isVisible()}
        canvas = None
        for w in qwin.findChildren(QWidget):
            cls = w.metaObject().className()
            if "Canvas" in cls and w.isVisible() and ("OpenGL" in cls or "QPainter" in cls):
                if canvas is None or w.width() * w.height() > canvas.width() * canvas.height():
                    canvas = w

        def sample(source):
            combos = bar.findChildren(QComboBox) if bar else []
            src = combos[1] if len(combos) > 1 else None
            if src is None:
                return None
            i = src.findData(source)
            src.setCurrentIndex(i)
            src.activated[int].emit(i)
            c = canvas.rect().center()
            for t, b in ((QEvent.MouseButtonPress, Qt.LeftButton), (QEvent.MouseButtonRelease, Qt.NoButton)):
                QApplication.sendEvent(canvas, QMouseEvent(t, QPointF(c), Qt.LeftButton, b, Qt.NoModifier))
            return True

        got = {}
        for name, source in (("all_layers", 0), ("current_and_below", 2), ("all_layers_again", 0)):
            if canvas is None or sample(source) is None:
                break
            yield from self.wait_idle()
            yield 0.5
            comps = k.activeWindow().activeView().foregroundColor().componentsOrdered()
            got[name] = [int(round(v * 255)) for v in comps[:3]]
        # the brush's sampling shortcut (Ctrl+click) follows the setting too
        combos = bar.findChildren(QComboBox) if bar else []
        if len(combos) > 1:
            i = combos[1].findData(2)
            combos[1].setCurrentIndex(i)
            combos[1].activated[int].emit(i)
        k.action("KritaShape/KisToolBrush").trigger()
        yield 0.8
        info["brush_controls_back"] = composite is not None and composite.isVisible()
        try:
            from krita import ManagedColor
            view_ = k.activeWindow().activeView()
            green = ManagedColor("RGBA", "U8", "")
            green.setComponents([0.0, 1.0, 0.0, 1.0])
            view_.setForeGroundColor(green)
            yield 0.3
            if canvas is not None:
                c = canvas.rect().center()
                qwin.activateWindow()
                qwin.raise_()
                yield 0.3
                canvas.setFocus(Qt.OtherFocusReason)
                yield 0.2
                info["focus"] = QApplication.focusWidget() is canvas
                QApplication.sendEvent(canvas, QMouseEvent(QEvent.MouseMove, QPointF(c), Qt.NoButton, Qt.NoButton, Qt.NoModifier))
                yield 0.2
                QApplication.sendEvent(canvas, QKeyEvent(QEvent.KeyPress, Qt.Key_Control, Qt.ControlModifier))
                yield 0.3
                for t, b in ((QEvent.MouseButtonPress, Qt.LeftButton), (QEvent.MouseButtonRelease, Qt.NoButton)):
                    QApplication.sendEvent(canvas, QMouseEvent(t, QPointF(c), Qt.LeftButton, b, Qt.ControlModifier))
                    yield 0.1
                QApplication.sendEvent(canvas, QKeyEvent(QEvent.KeyRelease, Qt.Key_Control, Qt.NoModifier))
                yield from self.wait_idle()
                yield 0.5
                comps = view_.foregroundColor().componentsOrdered()
                info["brush_ctrl_sample"] = [int(round(v * 255)) for v in comps[:3]]
        except Exception as e:
            info["brush_ctrl_sample_error"] = str(e)
        info.update(got)
        check("sampler_current_below",
              info["bar"] and info["brush_controls_hidden"] and info["brush_controls_back"]
              and got.get("current_and_below") == [0, 0, 255] and got.get("all_layers") == [255, 0, 0]
              and got.get("all_layers_again") == [255, 0, 0]
              and info.get("brush_ctrl_sample") == [0, 0, 255],
              **info)


    # ------------------------------------------------- engine 16 (0023)
    def c_adjustment_in_place(self, view):
        """adjustment layers keep no copy of the image (projection empty) and
        still render right: plain, under a painted layer, clipped, masked"""
        import importlib
        adjustments = importlib.import_module("ps_tools.adjustments")
        base = self.paint("Base", rgb=(100, 150, 200))
        yield self.activate(base)
        inv = adjustments.create("invert")
        yield from self.wait_idle()
        self.doc.refreshProjection()
        plain = pixel(self.doc, 5, 5)
        stored = bytes(inv.projectionPixelData(0, 0, W, H))
        copy_free = not any(stored)

        # a layer above, half covering: the adjustment below still applies
        top = self.doc.createNode("Top", "paintlayer")
        self.root.addChildNode(top, inv)
        half = bytearray(bytes((0, 0, 0, 0)) * (W * H))
        for y in range(H):
            for x in range(W // 2, W):
                half[(y * W + x) * 4:(y * W + x) * 4 + 4] = bytes((0, 255, 0, 255))   # green (BGRA)
        top.setPixelData(bytes(half), 0, 0, W, H)
        self.doc.refreshProjection()
        yield from self.wait_idle()
        under_top = [pixel(self.doc, 5, 5), pixel(self.doc, W - 5, 5)]

        # the layer below changes: the adjustment follows
        solid(base, 0, 0, 0)
        self.doc.refreshProjection()
        yield from self.wait_idle()
        follows = pixel(self.doc, 5, 5)

        # a black left half in its mask
        masks = [c for c in inv.childNodes() if c.type() == "transparencymask"]
        if masks:
            m = bytearray(b"\xff" * (W * H))
            for y in range(H):
                for x in range(W // 2):
                    m[y * W + x] = 0
            masks[0].setPixelData(bytes(m), 0, 0, W, H)
        self.doc.refreshProjection()
        yield from self.wait_idle()
        masked = [pixel(self.doc, 5, 5), pixel(self.doc, W // 2 - 5, 30)]
        check("adjustment_in_place",
              plain[:3] == [155, 105, 55] and copy_free
              and under_top[0][:3] == [155, 105, 55] and under_top[1][:3] == [0, 255, 0]
              and follows[:3] == [255, 255, 255] and masked[0][:3] == [0, 0, 0],
              plain=plain, copy_free=copy_free, under_top=under_top, follows=follows, masked=masked)

    def c_adjustment_in_place_edits(self, view):
        """clipped in-place adjustment changes only its base; Convert to Paint
        Layer and Merge Down still give the adjusted pixels"""
        import importlib
        adjustments = importlib.import_module("ps_tools.adjustments")
        bg = self.paint("Bg", rgb=(10, 20, 30))
        a = self.doc.createNode("A", "paintlayer")
        self.root.addChildNode(a, bg)
        left = bytearray(bytes((0, 0, 0, 0)) * (W * H))
        for y in range(H):
            for x in range(W // 2):
                left[(y * W + x) * 4:(y * W + x) * 4 + 4] = bytes((200, 150, 100, 255))   # (100,150,200)
        a.setPixelData(bytes(left), 0, 0, W, H)
        yield self.activate(a)
        inv = adjustments.create("invert")
        yield from self.wait_idle()
        inv.setInheritAlpha(True)
        self.doc.refreshProjection()
        yield from self.wait_idle()
        clipped = [pixel(self.doc, 5, 5), pixel(self.doc, W - 5, 5)]

        yield self.activate(inv)
        act("convert_to_paint_layer")
        yield from self.wait_idle()
        yield 0.5
        conv = self.doc.activeNode()
        conv_px = list(bytes(conv.pixelData(5, 5, 1, 1))[:4]) if conv else None
        conv_px = [conv_px[2], conv_px[1], conv_px[0], conv_px[3]] if conv_px else None
        Krita.instance().action("edit_undo").trigger()
        yield from self.wait_idle()
        yield 0.5

        inv2 = next((n for n in self.root.childNodes() if n.type() == "filterlayer"), None)
        if inv2 is not None:
            inv2.setInheritAlpha(False)
            yield self.activate(inv2)
            act("merge_layer")
            yield from self.wait_idle()
            yield 0.5
        merged = next((n for n in self.root.childNodes() if n.name() == "A"), None)
        merged_px = None
        if merged is not None:
            b, g, r, al = bytes(merged.pixelData(5, 5, 1, 1))[:4]
            merged_px = [r, g, b, al]
        check("adjustment_in_place_edits",
              clipped[0][:3] == [155, 105, 55] and clipped[1][:3] == [10, 20, 30]
              and conv_px is not None and conv_px[:3] == [155, 105, 55]
              and merged_px is not None and merged_px[:3] == [155, 105, 55],
              clipped=clipped, converted=conv_px, merged=merged_px,
              stack=names(self.root))


    # ------------------------------------------------- engine 17 (0024)
    def canvas_and_mapping(self):
        """the canvas widget, at 100 % with the image centre in its middle:
        image point -> widget point"""
        k = Krita.instance()
        win = k.activeWindow()
        kview = win.activeView()
        kview.canvas().setZoomLevel(1.0)
        kview.canvas().setPreferredCenter(QPointF(W / 2.0, H / 2.0))
        canvas = None
        for w in win.qwindow().findChildren(QWidget):
            cls = w.metaObject().className()
            if "Canvas" in cls and w.isVisible() and ("OpenGL" in cls or "QPainter" in cls):
                if canvas is None or w.width() * w.height() > canvas.width() * canvas.height():
                    canvas = w
        if canvas is None:
            return None, None
        c = canvas.rect().center()
        return canvas, (lambda x, y: QPointF(c.x() + (x - W / 2.0), c.y() + (y - H / 2.0)))

    def drag(self, canvas, a, b, steps=8):
        """a mouse drag; Krita compresses mouse moves, so they are spaced"""
        QApplication.sendEvent(canvas, QMouseEvent(QEvent.MouseMove, a, Qt.NoButton, Qt.NoButton, Qt.NoModifier))
        yield 0.05
        QApplication.sendEvent(canvas, QMouseEvent(QEvent.MouseButtonPress, a, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
        yield 0.05
        for i in range(1, steps + 1):
            p = QPointF(a.x() + (b.x() - a.x()) * i / steps, a.y() + (b.y() - a.y()) * i / steps)
            QApplication.sendEvent(canvas, QMouseEvent(QEvent.MouseMove, p, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
            yield 0.05
        QApplication.sendEvent(canvas, QMouseEvent(QEvent.MouseButtonRelease, b, Qt.LeftButton, Qt.NoButton, Qt.NoModifier))

    def c_object_selection(self, view):
        """Object Selection Tool: a rectangle around a red disc on a striped
        blue background selects the disc and not the background"""
        k = Krita.instance()
        bg = self.doc.createNode("Disc", "paintlayer")
        self.root.addChildNode(bg, None)
        data = bytearray(W * H * 4)
        import random
        rnd = random.Random(3)
        for y in range(H):
            for x in range(W):
                n = rnd.randint(0, 25)
                if (x - 32) ** 2 + (y - 32) ** 2 < 14 ** 2:
                    px = (30 + n, 40 + n, 200 + n // 2, 255)             # BGRA: red-ish
                else:
                    px = (200 + n // 2, 120 + n, (40 if (x // 4) % 2 else 70) + n, 255)
                data[(y * W + x) * 4:(y * W + x) * 4 + 4] = bytes(px)
        bg.setPixelData(bytes(data), 0, 0, W, H)
        self.doc.refreshProjection()
        yield from self.wait_idle()
        yield self.activate(bg)
        act("deselect")
        k.action("KisToolSelectObject").trigger()
        yield 0.8
        canvas, to_widget = self.canvas_and_mapping()
        yield 0.8
        if canvas is None:
            check("object_selection", False, error="no canvas")
            return
        win = k.activeWindow().qwindow()
        win.activateWindow()
        win.raise_()
        yield 0.3
        canvas.setFocus(Qt.OtherFocusReason)
        yield 0.2
        # where the image is on the canvas: the red disc (image 18..46) in a
        # screenshot of the canvas widget
        shot = canvas.grab().toImage()
        xs, ys = [], []
        for yy in range(0, shot.height(), 2):
            for xx in range(0, shot.width(), 2):
                c = shot.pixelColor(xx, yy)
                if c.red() > 170 and c.blue() < 110 and c.green() < 110:
                    xs.append(xx); ys.append(yy)
        if xs:
            sx = (max(xs) - min(xs)) / 27.0
            sy = (max(ys) - min(ys)) / 27.0
            ox, oy = min(xs) - 18.5 * sx, min(ys) - 18.5 * sy
            dpr = canvas.devicePixelRatioF() or 1.0
            to_widget = (lambda x, y: QPointF((ox + x * sx) / dpr, (oy + y * sy) / dpr))
        QApplication.instance().setProperty("ps_tools_probe", True)   # see KisToolSelectObject
        k.action("KisToolSelectObject").trigger()
        yield 0.5
        yield from self.drag(canvas, to_widget(12, 12), to_widget(52, 52))
        for _ in range(40):
            yield 0.2
            if self.doc.selection() is not None:
                break
        yield from self.wait_idle()
        sel = self.doc.selection()
        vals = {}
        if sel is not None:
            for name, (x, y) in (("centre", (32, 32)), ("disc_edge", (32, 20)), ("inside_rect_bg", (15, 15)),
                                 ("outside", (3, 3))):
                vals[name] = bytes(sel.pixelData(x, y, 1, 1))[0]
        k.action("KritaShape/KisToolBrush").trigger()
        act("deselect")
        yield 0.3
        check("object_selection", sel is not None and vals.get("centre") == 255 and vals.get("disc_edge", 0) > 128
              and vals.get("inside_rect_bg", 255) < 30 and vals.get("outside", 255) == 0, values=vals)


    def c_content_aware_fill(self, view):
        """Content-Aware Fill (selection bar / action): a red square on
        horizontal stripes is replaced by stripes - on a new layer above
        (engine 22: the layer stays as it was); one undo step"""
        from krita import Selection
        k = Krita.instance()
        layer = self.doc.createNode("Stripes", "paintlayer")
        self.root.addChildNode(layer, None)
        data = bytearray(W * H * 4)
        for y in range(H):
            for x in range(W):
                px = (30, 40, 200, 255) if (y // 6) % 2 else (200, 120, 40, 255)      # BGRA
                if 24 <= x < 40 and 24 <= y < 40:
                    px = (0, 0, 255, 255)                                          # red
                data[(y * W + x) * 4:(y * W + x) * 4 + 4] = bytes(px)
        layer.setPixelData(bytes(data), 0, 0, W, H)
        self.doc.refreshProjection()
        yield from self.wait_idle()
        yield self.activate(layer)
        sel = Selection()
        sel.select(24, 24, 16, 16, 255)
        self.doc.setSelection(sel)
        yield from self.wait_idle()
        before = names(self.root)
        k.action("ps_content_aware_fill").trigger()
        result = None
        for _ in range(60):
            yield 0.25
            r, g, b, a = pixel(self.doc, 32, 32)
            if not (r > 200 and g < 30 and b < 30):
                result = [r, g, b]
                break
        yield from self.wait_idle()
        added = [n for n in names(self.root) if n not in before]
        new = self.find(added[0]) if len(added) == 1 else None
        b, g, r, a = bytes(layer.pixelData(32, 32, 1, 1))[:4]
        layer_kept = r > 200 and g < 30 and b < 30
        outside_clear = new is not None and bytes(new.pixelData(2, 2, 1, 1))[3] == 0
        reds = 0
        stripes_ok = 0
        for y in range(24, 40):
            for x in range(24, 40):
                r, g, b, a = pixel(self.doc, x, y)
                if r > 200 and g < 30 and b < 30:
                    reds += 1
                expect = (200, 40, 30) if (y // 6) % 2 else (40, 120, 200)
                if abs(r - expect[0]) + abs(g - expect[1]) + abs(b - expect[2]) < 60:
                    stripes_ok += 1
        k.action("edit_undo").trigger()
        yield from self.wait_idle()
        yield 0.5
        r, g, b, a = pixel(self.doc, 32, 32)
        undone = r > 200 and g < 30 and b < 30 and names(self.root) == before
        act("deselect")
        yield from self.wait_idle()
        check("content_aware_fill", result is not None and reds == 0 and stripes_ok > 200 and undone
              and layer_kept and outside_clear and bool(added) and added[0].startswith("Content-Aware Fill"),
              centre=result, red_left=reds, stripes_ok=stripes_ok, of=256, undone=undone,
              new_layer=added, layer_kept=layer_kept, outside_clear=outside_clear)


    # ------------------------------------------------- engine 18 (0025)
    def c_below_cache(self, view):
        """painting with the image under the active layer kept (merger
        cache): brush strokes on a top layer and on a layer under it, with an
        in-place adjustment between - the image built step by step equals
        the image rendered again from scratch"""
        import importlib
        from krita import ManagedColor
        k = Krita.instance()
        adjustments = importlib.import_module("ps_tools.adjustments")
        bottom = self.paint("Bottom", rgb=(40, 90, 200))
        middle = self.doc.createNode("Middle", "paintlayer")
        self.root.addChildNode(middle, bottom)
        yield self.activate(middle)
        inv = adjustments.create("invert")                   # above Middle
        yield from self.wait_idle()
        # two more colour adjustments right above it (applied in one pass
        # when the layers under them change): one masked, one at 50 %
        yield self.activate(inv)
        lv = adjustments.create("levels")
        yield from self.wait_idle()
        f = k.filter("levels")
        cfg = lv.filter().configuration() if lv.filter() else f.configuration()
        props = cfg.properties()
        if "blackvalue" in props:
            cfg.setProperty("blackvalue", 60)
        else:
            cfg.setProperty("lightness", "0.235;1;1;0;1")
        f.setConfiguration(cfg)
        lv.setFilter(f)
        lm = [c for c in lv.childNodes() if c.type() == "transparencymask"]
        if lm:
            half = bytearray(b"\xff" * (W * H))
            for y in range(H):
                for x in range(W // 2):
                    half[y * W + x] = 0
            lm[0].setPixelData(bytes(half), 0, 0, W, H)
        yield self.activate(lv)
        inv2 = adjustments.create("invert")
        yield from self.wait_idle()
        inv2.setOpacity(128)
        top = self.doc.createNode("Top", "paintlayer")
        self.root.addChildNode(top, inv2)
        self.doc.refreshProjection()
        yield from self.wait_idle()

        win = k.activeWindow().qwindow()
        win.activateWindow()
        yield 0.3
        canvas = None
        for w in win.findChildren(QWidget):
            cls = w.metaObject().className()
            if "Canvas" in cls and w.isVisible() and ("OpenGL" in cls or "QPainter" in cls):
                if canvas is None or w.width() * w.height() > canvas.width() * canvas.height():
                    canvas = w
        if canvas is None:
            check("below_cache", False, error="no canvas")
            return
        canvas.setFocus(Qt.OtherFocusReason)
        k.action("KritaShape/KisToolBrush").trigger()
        yield 0.5
        kview = k.activeWindow().activeView()

        def color(r, g, b):
            c = ManagedColor("RGBA", "U8", "")
            c.setComponents([b / 255.0, g / 255.0, r / 255.0, 1.0])
            return c

        c = canvas.rect().center()
        strokes = ((top, (255, 0, 0), -30), (middle, (0, 255, 0), 0), (top, (255, 255, 0), 30),
                   (middle, (255, 0, 255), 15), (bottom, (90, 200, 60), -20), (top, (0, 255, 255), -10))
        for layer, rgb, dy in strokes:
            yield self.activate(layer)
            kview.setForeGroundColor(color(*rgb))
            yield 0.2
            yield from self.drag(canvas, QPointF(c.x() - 150, c.y() + dy), QPointF(c.x() + 150, c.y() + dy + 20), steps=12)
            yield from self.wait_idle()
            yield 0.3
        stepwise = bytes(self.doc.pixelData(0, 0, W, H))
        painted = [any(bytes(n.pixelData(0, 0, W, H))[3::4]) for n in (top, middle)]
        painted.append(bytes(bottom.pixelData(0, 0, W, H)) != bytes((200, 90, 40, 255)) * (W * H))
        self.doc.refreshProjection()
        yield from self.wait_idle()
        fresh = bytes(self.doc.pixelData(0, 0, W, H))
        diff = sum(1 for i in range(0, len(fresh), 4) if fresh[i:i + 4] != stepwise[i:i + 4])
        check("below_cache", all(painted) and diff == 0, painted=painted, differing_pixels=diff)


    # ------------------------------------------------- engine 19 (0026)
    def _stripes_with_red(self, name):
        layer = self.doc.createNode(name, "paintlayer")
        self.root.addChildNode(layer, None)
        data = bytearray(W * H * 4)
        for y in range(H):
            for x in range(W):
                px = (30, 40, 200, 255) if (y // 6) % 2 else (200, 120, 40, 255)      # BGRA
                if 28 <= x < 36 and 28 <= y < 36:
                    px = (0, 0, 255, 255)                                          # red
                data[(y * W + x) * 4:(y * W + x) * 4 + 4] = bytes(px)
        layer.setPixelData(bytes(data), 0, 0, W, H)
        self.doc.refreshProjection()
        return layer

    def _canvas_by_red(self, square=(28, 36)):
        """the canvas and image -> widget mapping, found from the red square"""
        k = Krita.instance()
        canvas, to_widget = self.canvas_and_mapping()
        yield 0.8
        if canvas is None:
            self._canvas = (None, None)
            return
        win = k.activeWindow().qwindow()
        win.activateWindow()
        win.raise_()
        yield 0.3
        canvas.setFocus(Qt.OtherFocusReason)
        yield 0.2
        shot = canvas.grab().toImage()
        xs, ys = [], []
        for yy in range(shot.height()):
            for xx in range(shot.width()):
                c = shot.pixelColor(xx, yy)
                if c.red() > 200 and c.blue() < 60 and c.green() < 60:
                    xs.append(xx); ys.append(yy)
        if xs:
            a, b = square
            sx = (max(xs) - min(xs) + 1) / float(b - a)
            sy = (max(ys) - min(ys) + 1) / float(b - a)
            ox, oy = min(xs) - a * sx, min(ys) - a * sy
            dpr = canvas.devicePixelRatioF() or 1.0
            to_widget = (lambda x, y: QPointF((ox + x * sx) / dpr, (oy + y * sy) / dpr))
        self._canvas = (canvas, to_widget)

    def _stripes_score(self, node, x0=28, x1=36):
        reds = ok = 0
        for y in range(x0, x1):
            for x in range(x0, x1):
                b, g, r, a = bytes(node.pixelData(x, y, 1, 1))[:4]
                if r > 200 and g < 30 and b < 30:
                    reds += 1
                expect = (200, 40, 30) if (y // 6) % 2 else (40, 120, 200)
                if a > 200 and abs(r - expect[0]) + abs(g - expect[1]) + abs(b - expect[2]) < 60:
                    ok += 1
        return reds, ok

    def c_spot_healing(self, view):
        """Spot Healing Brush: a stroke over a red square on stripes fills it
        with stripes (one undo step); with Sample "Current & Below" on an
        empty layer above, the stripes go into the empty layer"""
        from PyQt5.QtWidgets import QComboBox
        k = Krita.instance()
        layer = self._stripes_with_red("Stripes")
        yield from self.wait_idle()
        yield self.activate(layer)
        k.action("KritaShape/KisToolBrush").trigger()
        yield 0.3
        yield from self._canvas_by_red()
        canvas, to_widget = self._canvas
        if canvas is None:
            check("spot_healing", False, error="no canvas")
            return
        kview = k.activeWindow().activeView()
        k.action("KritaShape/KisToolSpotHealing").trigger()
        yield 0.6
        from PyQt5.QtWidgets import QCheckBox
        boxes = k.activeWindow().qwindow().findChildren(QCheckBox, "psContentAwareAi")
        check("ai_fill_available", bool(boxes) and boxes[0].isEnabled() and boxes[0].isChecked(),
              found=bool(boxes), enabled=bool(boxes) and boxes[0].isEnabled())
        kview.setBrushSize(14.0)
        yield 0.2

        def set_sample(i):
            for box in k.activeWindow().qwindow().findChildren(QComboBox, "psSpotHealingSample"):
                box.setCurrentIndex(i)

        def wait_not_red(node):
            for _ in range(60):
                yield 0.25
                b, g, r, a = bytes(node.pixelData(32, 32, 1, 1))[:4]
                if a > 0 and not (r > 200 and g < 30 and b < 30):
                    break
            yield from self.wait_idle()
            yield 0.3

        set_sample(0)
        yield 0.2
        yield from self.drag(canvas, to_widget(27, 32), to_widget(37, 32), steps=6)
        yield from wait_not_red(layer)
        reds, ok = self._stripes_score(layer)
        k.action("edit_undo").trigger()
        yield from self.wait_idle()
        yield 0.5
        b, g, r, a = bytes(layer.pixelData(32, 32, 1, 1))[:4]
        undone = r > 200 and g < 30 and b < 30

        # Current & Below, on an empty layer
        empty = self.doc.createNode("Heal", "paintlayer")
        self.root.addChildNode(empty, layer)
        yield from self.wait_idle()
        yield self.activate(empty)
        set_sample(1)
        yield 0.2
        yield from self.drag(canvas, to_widget(27, 32), to_widget(37, 32), steps=6)
        yield from wait_not_red(empty)
        reds2, ok2 = self._stripes_score(empty)
        b, g, r, a = bytes(layer.pixelData(32, 32, 1, 1))[:4]
        below_kept = r > 200 and g < 30 and b < 30
        b, g, r, a = bytes(empty.pixelData(2, 2, 1, 1))[:4]
        outside_empty = a == 0
        k.action("KritaShape/KisToolBrush").trigger()
        yield 0.3
        check("spot_healing", reds == 0 and ok > 50 and undone and reds2 == 0 and ok2 > 50
              and below_kept and outside_empty,
              current=dict(red_left=reds, stripes_ok=ok, of=64, undone=undone),
              current_and_below=dict(red_left=reds2, stripes_ok=ok2, below_kept=below_kept,
                                     outside_empty=outside_empty))

    def c_clone_current_below(self, view):
        """Clone brush with "Clone From Current & Below": a stroke on an
        empty layer above a blue layer copies the blue into it (source =
        the layers up to the painted one); without it nothing is copied"""
        from krita import Preset
        import re
        k = Krita.instance()
        presets = k.resources("preset")
        name = next((n for n in presets if "clone" in n.lower()), None)
        if name is None:
            check("clone_current_below", False, error="no clone preset", some=list(presets)[:10])
            return
        res = presets[name]
        preset = Preset(res)
        xml = preset.toXML()
        original_xml = xml

        def with_flag(xml, on):
            key = "Duplicateop/PsCurrentAndBelow"
            xml = re.sub(r'<param[^>]*name="%s"[^>]*>.*?</param>\s*' % re.escape(key), "", xml, flags=re.S)
            # the source right under the brush (no offset)
            xml = re.sub(r'OffsetX="[^"]*"', 'OffsetX="0"', xml, 1)
            xml = re.sub(r'OffsetY="[^"]*"', 'OffsetY="0"', xml, 1)
            return xml.replace("</Preset>", '<param type="string" name="%s"><![CDATA[%s]]></param>\n</Preset>'
                               % (key, "true" if on else "false"), 1)

        base = self.paint("Base", rgb=(40, 90, 200))
        target = self.doc.createNode("Clone", "paintlayer")
        self.root.addChildNode(target, base)
        red = self.doc.createNode("Red", "paintlayer")           # for the canvas mapping
        self.root.addChildNode(red, target)
        data = bytearray(W * H * 4)
        for y in range(28, 36):
            for x in range(28, 36):
                data[(y * W + x) * 4:(y * W + x) * 4 + 4] = bytes((0, 0, 255, 255))
        red.setPixelData(bytes(data), 0, 0, W, H)
        self.doc.refreshProjection()
        yield from self.wait_idle()
        yield self.activate(target)
        k.action("KritaShape/KisToolBrush").trigger()
        yield 0.3
        yield from self._canvas_by_red()
        canvas, to_widget = self._canvas
        red.setVisible(False)
        self.doc.refreshProjection()
        yield from self.wait_idle()
        if canvas is None:
            check("clone_current_below", False, error="no canvas")
            return
        kview = k.activeWindow().activeView()
        results = {}
        for on in (False, True):
            preset.fromXML(with_flag(xml, on))
            kview.activateResource(res)
            yield 0.4
            kview.setBrushSize(12.0)
            yield 0.2
            target.setPixelData(bytes(W * H * 4), 0, 0, W, H)
            yield from self.wait_idle()
            yield from self.drag(canvas, to_widget(10, 20), to_widget(54, 20), steps=10)
            yield from self.wait_idle()
            yield 0.3
            b, g, r, a = bytes(target.pixelData(32, 20, 1, 1))[:4]
            results["on" if on else "off"] = [r, g, b, a]
            results["painted_any"] = any(bytes(target.pixelData(0, 0, W, H))[3::4])
        preset.fromXML(original_xml)
        on, off = results["on"], results["off"]
        ok_on = on[3] > 200 and abs(on[0] - 40) + abs(on[1] - 90) + abs(on[2] - 200) < 40
        check("clone_current_below", ok_on and off[3] == 0, preset=name, **results)


    # ------------------------------------------------- engine 19 (0027)
    def c_quick_selection(self, view):
        """Quick Selection Tool: a short stroke inside a red square on a noisy
        striped background selects the square; a second stroke (no keys)
        inside a green square adds it, like Photoshop"""
        from PyQt5.QtWidgets import QWidget as _W
        import random
        k = Krita.instance()
        layer = self.doc.createNode("Objects", "paintlayer")
        self.root.addChildNode(layer, None)
        rnd = random.Random(5)
        data = bytearray(W * H * 4)
        for y in range(H):
            for x in range(W):
                n = rnd.randint(0, 20)
                if 14 <= x < 30 and 14 <= y < 30:
                    px = (20 + n // 2, 20 + n // 2, 235, 255)                  # red (BGRA)
                elif 40 <= x < 56 and 40 <= y < 56:
                    px = (40 + n // 2, 200 + n // 2, 40, 255)                  # green
                else:
                    v = (150 if (x // 3) % 2 else 120) + n
                    px = (v, v, v, 255)
                data[(y * W + x) * 4:(y * W + x) * 4 + 4] = bytes(px)
        layer.setPixelData(bytes(data), 0, 0, W, H)
        self.doc.refreshProjection()
        yield from self.wait_idle()
        yield self.activate(layer)
        act("deselect")
        k.action("KritaShape/KisToolBrush").trigger()
        yield 0.3
        yield from self._canvas_by_red(square=(14, 30))
        canvas, to_widget = self._canvas
        if canvas is None:
            check("quick_selection", False, error="no canvas")
            return
        k.action("KisToolSelectQuick").trigger()
        yield 0.6
        for w in k.activeWindow().qwindow().findChildren(_W, "psQuickSelectionSize"):
            w.setValue(6)
        yield 0.2

        def wait_selection(test):
            for _ in range(60):
                yield 0.25
                sel = self.doc.selection()
                if sel is not None and test(sel):
                    break
            yield from self.wait_idle()
            yield 0.3

        def at(x, y):
            sel = self.doc.selection()
            return bytes(sel.pixelData(x, y, 1, 1))[0] if sel is not None else -1

        yield from self.drag(canvas, to_widget(19, 22), to_widget(25, 22), steps=4)
        yield from wait_selection(lambda sel: bytes(sel.pixelData(22, 22, 1, 1))[0] > 0)
        first = dict(red_centre=at(22, 22), red_corner=at(15, 15), bg=at(5, 5), green=at(48, 48))
        yield from self.drag(canvas, to_widget(45, 48), to_widget(51, 48), steps=4)
        yield from wait_selection(lambda sel: bytes(sel.pixelData(48, 48, 1, 1))[0] > 0)
        second = dict(red_centre=at(22, 22), green_centre=at(48, 48), green_corner=at(54, 54),
                      bg=at(5, 5), bg_between=at(35, 35))
        k.action("KritaShape/KisToolBrush").trigger()
        act("deselect")
        yield 0.3
        ok = (first["red_centre"] == 255 and first["red_corner"] > 128 and first["bg"] == 0 and
              first["green"] == 0 and second["red_centre"] == 255 and second["green_centre"] == 255 and
              second["green_corner"] > 128 and second["bg"] == 0 and second["bg_between"] == 0)
        check("quick_selection", ok, first=first, second=second)


    def c_select_and_mask(self, view):
        """Select and Mask: a selection 8 px past the edge between a dark
        and a light half, refined with Radius 12, follows the colour edge;
        Output To Layer Mask makes a mask on the layer and deselects"""
        from krita import Selection
        from PyQt5.QtCore import QTimer
        from PyQt5.QtWidgets import QDialog as _D, QWidget as _W
        k = Krita.instance()
        layer = self.doc.createNode("Halves", "paintlayer")
        self.root.addChildNode(layer, None)
        data = bytearray(W * H * 4)
        for y in range(H):
            for x in range(W):
                v = 30 if x < 32 else 230
                data[(y * W + x) * 4:(y * W + x) * 4 + 4] = bytes((v, v, v, 255))
        layer.setPixelData(bytes(data), 0, 0, W, H)
        self.doc.refreshProjection()
        yield from self.wait_idle()
        yield self.activate(layer)

        def dialog():
            for w in QApplication.topLevelWidgets():
                if w.objectName() == "psSelectAndMask" and w.isVisible():
                    return w
            return None

        def run(output):
            sel = Selection()
            sel.select(0, 0, 40, H, 255)
            self.doc.setSelection(sel)
            yield from self.wait_idle()
            QTimer.singleShot(0, k.action("ps_select_and_mask").trigger)
            d = None
            for _ in range(40):
                yield 0.25
                d = dialog()
                if d is not None:
                    break
            if d is None:
                return False
            d.findChild(_W, "psSamRadius").setValue(12.0)
            for name in ("psSamSmooth", "psSamContrast", "psSamShift"):
                d.findChild(_W, name).setValue(0)
            d.findChild(_W, "psSamFeather").setValue(0.0)
            d.findChild(_W, "psSamOutput").setCurrentIndex(output)
            yield 0.8
            d.accept()
            for _ in range(40):
                yield 0.25
                if dialog() is None:
                    break
            yield from self.wait_idle()
            yield 0.5
            return True

        opened = yield from run(0)
        sel = self.doc.selection()
        vals = {}
        if sel is not None:
            for x in (20, 28, 31, 34, 37):
                vals[x] = bytes(sel.pixelData(x, 32, 1, 1))[0]
        opened2 = yield from run(1)
        masks = [c for c in layer.childNodes() if c.type() == "transparencymask"]
        mask_vals = {}
        if masks:
            for x in (20, 36):
                mask_vals[x] = bytes(masks[0].pixelData(x, 32, 1, 1))[0]
        deselected = self.doc.selection() is None
        act("deselect")
        ok = (opened and vals.get(20) == 255 and vals.get(28, 0) > 200 and vals.get(37, 255) < 40 and
              vals.get(34, 255) < 80 and opened2 and len(masks) == 1 and mask_vals.get(20) == 255 and
              mask_vals.get(36, 255) < 80 and deselected)
        check("select_and_mask", ok, selection=vals, layer_mask=mask_vals, masks=len(masks),
              deselected=deselected, opened=[opened, opened2])


    # ------------------------------------------------- engine 20 (0028)
    def c_adjustment_stack_added(self, view):
        """adjustment layers added one after another on top (the image under
        a new one is the level up to the previous one, kept by the merger):
        the image built step by step equals the image rendered again"""
        import importlib
        k = Krita.instance()
        adjustments = importlib.import_module("ps_tools.adjustments")
        base = self.doc.createNode("Photo", "paintlayer")
        self.root.addChildNode(base, None)
        data = bytearray(W * H * 4)
        for y in range(H):
            for x in range(W):
                data[(y * W + x) * 4:(y * W + x) * 4 + 4] = bytes(((x * 4) % 256, (y * 4) % 256, (x * y) % 256, 255))
        base.setPixelData(bytes(data), 0, 0, W, H)
        self.doc.refreshProjection()
        yield from self.wait_idle()
        yield self.activate(base)
        steps = []
        for i, (kind, params) in enumerate((("invert", None), ("levels", {"in_black": 60}), ("invert", None),
                                            ("hue_saturation", {"hue": 40}), ("invert", None))):
            try:
                node = adjustments.create(kind, params)
            except Exception:
                node = adjustments.create("invert")
            yield from self.wait_idle()
            if i == 1:
                lm = [c for c in node.childNodes() if c.type() == "transparencymask"]
                if lm:
                    half = bytearray(b"\xff" * (W * H))
                    for y in range(H // 2):
                        for x in range(W):
                            half[y * W + x] = 0
                    lm[0].setPixelData(bytes(half), 0, 0, W, H)
                    yield from self.wait_idle()
            if i == 3:
                node.setOpacity(160)
                yield from self.wait_idle()
            yield 0.3
            steps.append(bytes(self.doc.pixelData(0, 0, W, H)))
            yield self.activate(node)
        # a paint layer on top, painted, and one more adjustment over it
        top = self.doc.createNode("Paint", "paintlayer")
        self.root.addChildNode(top, None)
        dot = bytearray(W * H * 4)
        for y in range(20, 40):
            for x in range(20, 40):
                dot[(y * W + x) * 4:(y * W + x) * 4 + 4] = bytes((0, 200, 0, 255))
        top.setPixelData(bytes(dot), 0, 0, W, H)
        self.doc.refreshProjection()
        yield from self.wait_idle()
        yield self.activate(top)
        adjustments.create("invert")
        yield from self.wait_idle()
        yield 0.3
        stepwise = bytes(self.doc.pixelData(0, 0, W, H))
        self.doc.refreshProjection()
        yield from self.wait_idle()
        fresh = bytes(self.doc.pixelData(0, 0, W, H))
        diff = sum(1 for i in range(0, len(fresh), 4) if fresh[i:i + 4] != stepwise[i:i + 4])
        changed = all(steps[j] != steps[j - 1] for j in range(1, len(steps)))
        import hashlib
        check("adjustment_stack_added", diff == 0 and changed, differing_pixels=diff, steps_differ=changed,
              steps=[hashlib.md5(x).hexdigest()[:6] for x in steps])

    def c_caf_railing(self, view):
        """Content-Aware Fill over a railing (thin diagonal and horizontal
        bars) continues the bars instead of a flat patch"""
        from krita import Selection
        k = Krita.instance()
        layer = self.doc.createNode("Railing", "paintlayer")
        self.root.addChildNode(layer, None)
        data = bytearray(W * H * 4)
        def bar(x, y):
            if 24 <= y < 27 or 44 <= y < 47:
                return True
            if 24 <= y < 47 and (x % 16 in (0, 1)):
                return True
            if 24 <= y < 47:
                t = (y - 24) * 16 // 23
                if (x % 16) in (t, 15 - t):
                    return True
            return False
        for y in range(H):
            for x in range(W):
                px = (210, 225, 235, 255) if bar(x, y) else ((90, 95, 100, 255) if y >= 47 else (70, 60, 50, 255))
                data[(y * W + x) * 4:(y * W + x) * 4 + 4] = bytes(px)
        layer.setPixelData(bytes(data), 0, 0, W, H)
        original = bytes(data)
        self.doc.refreshProjection()
        yield from self.wait_idle()
        yield self.activate(layer)
        sel = Selection()
        sel.select(26, 14, 13, 44, 255)
        self.doc.setSelection(sel)
        yield from self.wait_idle()
        layer.setPixelData(bytes(b"\x00\x00\xff\xff" * (13 * 44)), 26, 14, 13, 44)    # a red post in front
        yield from self.wait_idle()
        k.action("ps_content_aware_fill").trigger()
        for _ in range(80):
            yield 0.25
            r, g, b, a = pixel(self.doc, 32, 35)
            if not (r > 200 and g < 30 and b < 30):
                break
        yield from self.wait_idle()
        self.doc.refreshProjection()
        yield from self.wait_idle()
        got = bytes(self.doc.pixelData(0, 0, W, H))
        bars = hits = 0
        for y in range(24, 47):
            for x in range(27, 38):
                i = (y * W + x) * 4
                if original[i] == 210:
                    bars += 1
                    if got[i] > 150:
                        hits += 1
        reds = sum(1 for y in range(14, 58) for x in range(26, 39)
                   if got[(y * W + x) * 4 + 2] > 200 and got[(y * W + x) * 4 + 1] < 30)
        act("deselect")
        check("caf_railing", reds == 0 and bars > 0 and hits >= 0.7 * bars, bar_pixels=bars, kept=hits, red_left=reds)


    # ------------------------------------------------- engine 21 (0031)
    def path_drag(self, canvas, points):
        """a mouse drag through several points (spaced moves)"""
        QApplication.sendEvent(canvas, QMouseEvent(QEvent.MouseMove, points[0], Qt.NoButton, Qt.NoButton, Qt.NoModifier))
        yield 0.05
        QApplication.sendEvent(canvas, QMouseEvent(QEvent.MouseButtonPress, points[0], Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
        yield 0.05
        for a, b in zip(points, points[1:]):
            for i in range(1, 4):
                p = QPointF(a.x() + (b.x() - a.x()) * i / 3, a.y() + (b.y() - a.y()) * i / 3)
                QApplication.sendEvent(canvas, QMouseEvent(QEvent.MouseMove, p, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
                yield 0.04
        QApplication.sendEvent(canvas, QMouseEvent(QEvent.MouseButtonRelease, points[-1], Qt.LeftButton, Qt.NoButton, Qt.NoModifier))

    def c_object_selection_lasso(self, view):
        """Object Selection, Mode Lasso: a lasso drawn around a red disc selects
        the disc; a red blob outside the lasso stays unselected"""
        import math
        import random
        from PyQt5.QtWidgets import QComboBox as _C
        k = Krita.instance()
        bg = self.doc.createNode("Lasso disc", "paintlayer")
        self.root.addChildNode(bg, None)
        data = bytearray(W * H * 4)
        rnd = random.Random(4)
        for y in range(H):
            for x in range(W):
                n = rnd.randint(0, 25)
                if (x - 32) ** 2 + (y - 32) ** 2 < 14 ** 2 or (3 <= x < 9 and 3 <= y < 9):
                    px = (30 + n, 40 + n, 200 + n // 2, 255)
                else:
                    px = (200 + n // 2, 120 + n, (40 if (x // 4) % 2 else 70) + n, 255)
                data[(y * W + x) * 4:(y * W + x) * 4 + 4] = bytes(px)
        bg.setPixelData(bytes(data), 0, 0, W, H)
        self.doc.refreshProjection()
        yield from self.wait_idle()
        yield self.activate(bg)
        act("deselect")
        k.action("KisToolSelectObject").trigger()
        yield 0.8
        canvas, to_widget = self.canvas_and_mapping()
        yield 0.8
        if canvas is None:
            check("object_selection_lasso", False, error="no canvas")
            return
        win = k.activeWindow().qwindow()
        win.activateWindow()
        win.raise_()
        yield 0.3
        canvas.setFocus(Qt.OtherFocusReason)
        yield 0.2
        shot = canvas.grab().toImage()
        xs, ys = [], []
        for yy in range(0, shot.height(), 2):
            for xx in range(0, shot.width(), 2):
                c = shot.pixelColor(xx, yy)
                if c.red() > 170 and c.blue() < 110 and c.green() < 110:
                    xs.append(xx); ys.append(yy)
        # the disc (18..46) - leave out the small blob near the corner
        xs2 = [x for x, y in zip(xs, ys)]
        if xs:
            big = sorted(zip(xs, ys), key=lambda p: (p[0] - sum(xs) / len(xs)) ** 2 + (p[1] - sum(ys) / len(ys)) ** 2)
            pts = big[: int(len(big) * 0.9)]
            bx = [p[0] for p in pts]; by = [p[1] for p in pts]
            cx, cy = (max(bx) + min(bx)) / 2.0, (max(by) + min(by)) / 2.0
            sx = (max(bx) - min(bx)) / 27.0
            sy = (max(by) - min(by)) / 27.0
            dpr = canvas.devicePixelRatioF() or 1.0
            to_widget = (lambda x, y: QPointF((cx + (x - 32) * sx) / dpr, (cy + (y - 32) * sy) / dpr))
        for box in win.findChildren(_C, "psObjectSelectionMode"):
            box.setCurrentIndex(1)
        yield 0.3
        ring = [to_widget(32 + 20 * math.cos(a * math.pi / 8), 32 + 20 * math.sin(a * math.pi / 8)) for a in range(17)]
        yield from self.path_drag(canvas, ring)
        for _ in range(40):
            yield 0.2
            if self.doc.selection() is not None:
                break
        yield from self.wait_idle()
        sel = self.doc.selection()
        vals = {}
        if sel is not None:
            for name, (x, y) in (("centre", (32, 32)), ("disc_edge", (32, 20)), ("bg_in_lasso", (32, 49)),
                                 ("blob_outside", (5, 5))):
                vals[name] = bytes(sel.pixelData(x, y, 1, 1))[0]
        for box in win.findChildren(_C, "psObjectSelectionMode"):
            box.setCurrentIndex(0)
        k.action("KritaShape/KisToolBrush").trigger()
        act("deselect")
        yield 0.3
        ok = (vals.get("centre") == 255 and vals.get("disc_edge", 0) > 128 and vals.get("bg_in_lasso", 255) == 0
              and vals.get("blob_outside", 255) == 0)
        check("object_selection_lasso", ok, **vals)


    def c_remove_selected(self, view):
        """Remove (selection bar): a red disc selected a little too tight on
        stripes is removed with its rim, the stripes go on, one undo step, and
        nothing is selected afterwards; the result on a new layer (engine 22)"""
        from krita import Selection
        k = Krita.instance()
        layer = self.doc.createNode("Remove", "paintlayer")
        self.root.addChildNode(layer, None)
        data = bytearray(W * H * 4)
        for y in range(H):
            for x in range(W):
                px = (30, 40, 200, 255) if (y // 6) % 2 else (200, 120, 40, 255)
                d2 = (x - 32) ** 2 + (y - 32) ** 2
                if d2 < 10 ** 2:
                    px = (0, 0, 255, 255)
                elif d2 < 11 ** 2:
                    px = (20, 20, 120, 255)                      # a dark rim, outside the selection
                data[(y * W + x) * 4:(y * W + x) * 4 + 4] = bytes(px)
        layer.setPixelData(bytes(data), 0, 0, W, H)
        self.doc.refreshProjection()
        yield from self.wait_idle()
        yield self.activate(layer)
        sel = Selection()
        mask = bytearray(W * H)
        for y in range(H):
            for x in range(W):
                if (x - 32) ** 2 + (y - 32) ** 2 < 10 ** 2:
                    mask[y * W + x] = 255
        sel.setPixelData(bytes(mask), 0, 0, W, H)
        self.doc.setSelection(sel)
        yield from self.wait_idle()
        before = names(self.root)
        k.action("ps_remove_selected").trigger()
        for _ in range(120):
            yield 0.25
            if self.doc.selection() is None:
                break
        yield from self.wait_idle()
        yield 0.3
        added = [n for n in names(self.root) if n not in before]
        got = bytes(self.doc.pixelData(0, 0, W, H))
        reds = rims = ok = total = 0
        for y in range(19, 46):
            for x in range(19, 46):
                d2 = (x - 32) ** 2 + (y - 32) ** 2
                if d2 >= 11 ** 2:
                    continue
                b, g, r = got[(y * W + x) * 4], got[(y * W + x) * 4 + 1], got[(y * W + x) * 4 + 2]
                total += 1
                reds += r > 235 and g < 20 and b < 20
                rims += 100 < r < 140 and g < 30 and b < 30
                expect = (200, 40, 30) if (y // 6) % 2 else (40, 120, 200)
                ok += abs(r - expect[0]) + abs(g - expect[1]) + abs(b - expect[2]) < 80
        deselected = self.doc.selection() is None
        for _ in range(2):                                     # the deselection, the fill
            k.action("edit_undo").trigger()
            yield from self.wait_idle()
            yield 0.3
        r, g, b, a = pixel(self.doc, 32, 32)
        undone = r > 235 and g < 20 and b < 20 and names(self.root) == before
        act("deselect")
        check("remove_selected", undone and reds == 0 and rims <= 2 and ok > 0.8 * total and deselected
              and len(added) == 1 and added[0].startswith("Remove"),
              red_left=reds, rim_left=rims, stripes_ok=ok, of=total, deselected=deselected, undone_fill=undone,
              new_layer=added)


    def c_crop_snap(self, view):
        """Crop Tool: a crop rectangle drawn to 1 px short of a pasted photo's
        corner snaps to its edges (Ctrl: no snapping)"""
        from PyQt5.QtWidgets import QSpinBox
        k = Krita.instance()
        bg = self.doc.createNode("Crop bg", "paintlayer")
        self.root.addChildNode(bg, None)
        bg.setPixelData(bytes((200, 200, 200, 255)) * (W * H), 0, 0, W, H)
        photo = self.doc.createNode("Pasted photo", "paintlayer")
        self.root.addChildNode(photo, None)
        pw, ph = 28, 28                                   # x 20..47, y 14..41
        photo.setPixelData(bytes((0, 0, 255, 255)) * (pw * ph), 20, 14, pw, ph)
        self.doc.refreshProjection()
        yield from self.wait_idle()
        yield self.activate(photo)
        k.action("KritaShape/KisToolBrush").trigger()
        yield 0.3
        # the red square for the canvas mapping: the photo (20..48)
        canvas, to_widget = self.canvas_and_mapping()
        yield 0.8
        if canvas is None:
            check("crop_snap", False, error="no canvas")
            return
        win = k.activeWindow().qwindow()
        win.activateWindow(); win.raise_()
        yield 0.3
        canvas.setFocus(Qt.OtherFocusReason)
        yield 0.2
        shot = canvas.grab().toImage()
        xs, ys = [], []
        for yy in range(shot.height()):
            for xx in range(shot.width()):
                c = shot.pixelColor(xx, yy)
                if c.red() > 200 and c.blue() < 60 and c.green() < 60:
                    xs.append(xx); ys.append(yy)
        if xs:
            sx = (max(xs) - min(xs) + 1) / 28.0
            sy = (max(ys) - min(ys) + 1) / 28.0
            ox, oy = min(xs) - 20 * sx, min(ys) - 14 * sy
            dpr = canvas.devicePixelRatioF() or 1.0
            to_widget = (lambda x, y: QPointF((ox + x * sx) / dpr, (oy + y * sy) / dpr))

        def crop_values():
            vals = {}
            for name in ("intX", "intY", "intWidth", "intHeight"):
                for box in win.findChildren(QSpinBox, name):
                    if box.isVisible() or name not in vals:
                        vals[name] = box.value()
            return vals

        k.action("KisToolCrop").trigger()
        yield 0.6
        yield from self.drag(canvas, to_widget(5.5, 5.5), to_widget(47.0, 41.0), steps=10)
        yield 0.5
        snapped = crop_values()
        k.action("KritaShape/KisToolBrush").trigger()
        yield 0.3
        k.action("KisToolCrop").trigger()
        yield 0.6
        # Ctrl held: no snapping
        a, b = to_widget(5.5, 5.5), to_widget(47.0, 41.0)
        QApplication.sendEvent(canvas, QMouseEvent(QEvent.MouseMove, a, Qt.NoButton, Qt.NoButton, Qt.NoModifier))
        yield 0.05
        QApplication.sendEvent(canvas, QMouseEvent(QEvent.MouseButtonPress, a, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
        yield 0.05
        for i in range(1, 11):
            p = QPointF(a.x() + (b.x() - a.x()) * i / 10, a.y() + (b.y() - a.y()) * i / 10)
            QApplication.sendEvent(canvas, QMouseEvent(QEvent.MouseMove, p, Qt.LeftButton, Qt.LeftButton, Qt.ControlModifier))
            yield 0.05
        QApplication.sendEvent(canvas, QMouseEvent(QEvent.MouseButtonRelease, b, Qt.LeftButton, Qt.NoButton, Qt.ControlModifier))
        yield 0.5
        free = crop_values()
        k.action("KritaShape/KisToolBrush").trigger()
        yield 0.3
        ok = (snapped.get("intX", -1) + snapped.get("intWidth", -1) == 48 and
              snapped.get("intY", -1) + snapped.get("intHeight", -1) == 42 and
              free.get("intX", -1) + free.get("intWidth", -1) != 48)
        check("crop_snap", ok, snapped=snapped, with_ctrl=free)


    def c_clarity_dehaze(self, view):
        """Krita PS: the Clarity / Dehaze layer is the native Camera Raw filter
        (live) with Clarity, Dehaze and Texture; zero = no change"""
        import importlib
        adjustments = importlib.import_module("ps_tools.adjustments")
        base = self.doc.createNode("Photo", "paintlayer")
        self.root.addChildNode(base, None)
        data = bytearray(W * H * 4)
        for y in range(H):
            for x in range(W):
                v = 90 + (60 if (x // 8 + y // 8) % 2 else 0) + x
                data[(y * W + x) * 4:(y * W + x) * 4 + 4] = bytes((min(255, v), min(255, v + 10), min(255, v + 20), 255))
        base.setPixelData(bytes(data), 0, 0, W, H)
        self.doc.refreshProjection()
        yield from self.wait_idle()
        yield self.activate(base)
        before = bytes(self.doc.pixelData(0, 0, W, H))
        node = adjustments.create("clarity", {"clarity": 60, "dehaze": 40, "texture": 0})
        yield from self.wait_idle()
        yield 0.3
        after = bytes(self.doc.pixelData(0, 0, W, H))
        fname = node.filter().name() if node is not None and node.type() == "filterlayer" else ""
        back = adjustments.params_from_node(self.doc, node, "clarity") if node is not None else {}
        changed = sum(1 for i in range(0, len(after), 4) if after[i:i + 3] != before[i:i + 3])
        adjustments.apply(self.doc, node, "clarity", {"clarity": 0, "dehaze": 0, "texture": 0})
        yield from self.wait_idle()
        yield 0.3
        zero = bytes(self.doc.pixelData(0, 0, W, H))
        off = max(abs(zero[i] - before[i]) for i in range(len(zero)))
        ok = (fname == "pscameraraw" and changed > W * H // 2 and back.get("clarity") == 60
              and back.get("dehaze") == 40 and off <= 2)
        check("clarity_dehaze", ok, filter=fname, changed=changed, params=back, zero_max_diff=off)

    def c_group_toggle(self, view):
        """a group hidden / shown with the eye (one command, the canvas
        updated at once when the image is idle): the image is right after
        each toggle and after undo"""
        import importlib
        adjustments = importlib.import_module("ps_tools.adjustments")
        bg = self.paint("BG", (40, 80, 120))
        group = self.doc.createGroupLayer("G")
        self.root.addChildNode(group, bg)
        self.paint("G1", (200, 30, 30), parent=group)
        yield from self.wait_idle()
        yield self.activate(group)
        adjustments.create("invert")
        yield from self.wait_idle()
        def centre():
            d = bytes(self.doc.pixelData(W // 2, H // 2, 1, 1))
            return (d[2], d[1], d[0])
        self.doc.refreshProjection()
        yield from self.wait_idle()
        shown = centre()
        yield self.activate(group)
        act("toggle_layer_visibility")
        yield from self.wait_idle()
        yield 0.3
        hidden = centre()
        act("edit_undo")
        yield from self.wait_idle()
        yield 0.3
        undone = centre()
        act("toggle_layer_visibility")
        yield from self.wait_idle()
        yield 0.3
        again = centre()
        ok = (shown == (55, 225, 225) and hidden == (215, 175, 135) and undone == shown and again == hidden)
        check("group_toggle", ok, shown=shown, hidden=hidden, again=again, undone=undone)

    def c_sampler_below_filters(self, view):
        """Current & Below through a filter that looks around (Clarity):
        with nothing above, it samples what the image shows"""
        import importlib
        k = Krita.instance()
        adjustments = importlib.import_module("ps_tools.adjustments")
        base = self.doc.createNode("Photo", "paintlayer")
        self.root.addChildNode(base, None)
        data = bytearray(W * H * 4)
        for y in range(H):
            for x in range(W):
                v = 70 if x < W // 2 + 3 else 190
                data[(y * W + x) * 4:(y * W + x) * 4 + 4] = bytes((v, v, v, 255))
        base.setPixelData(bytes(data), 0, 0, W, H)
        yield from self.wait_idle()
        yield self.activate(base)
        adjustments.create("clarity", {"clarity": 100, "dehaze": 0, "texture": 0})
        yield from self.wait_idle()
        top = self.doc.createNode("Top", "paintlayer")
        self.root.addChildNode(top, None)
        yield from self.wait_idle()
        yield self.activate(top)
        self.doc.refreshProjection()
        yield from self.wait_idle()
        shown = [pixel(self.doc, x, H // 2) for x in range(W // 2 - 2, W // 2 + 3)]
        qwin = k.activeWindow().qwindow()
        k.action("KritaSelected/KisToolColorSampler").trigger()
        yield 1.0
        bar = qwin.findChild(QWidget, "psColorSamplerOptionsBar")
        canvas = None
        for w in qwin.findChildren(QWidget):
            cls = w.metaObject().className()
            if "Canvas" in cls and w.isVisible() and ("OpenGL" in cls or "QPainter" in cls):
                if canvas is None or w.width() * w.height() > canvas.width() * canvas.height():
                    canvas = w
        combos = bar.findChildren(QComboBox) if bar else []
        got = None
        if canvas is not None and len(combos) > 1:
            i = combos[1].findData(2)
            combos[1].setCurrentIndex(i)
            combos[1].activated[int].emit(i)
            c = canvas.rect().center()
            for t, b in ((QEvent.MouseButtonPress, Qt.LeftButton), (QEvent.MouseButtonRelease, Qt.NoButton)):
                QApplication.sendEvent(canvas, QMouseEvent(t, QPointF(c), Qt.LeftButton, b, Qt.NoModifier))
            yield from self.wait_idle()
            yield 0.5
            comps = k.activeWindow().activeView().foregroundColor().componentsOrdered()
            got = [int(round(v * 255)) for v in comps[:3]]
        k.action("KritaShape/KisToolBrush").trigger()
        yield 0.5
        near = min((max(abs(a - b) for a, b in zip(got, s[:3])) for s in shown), default=999) if got else 999
        check("sampler_below_filters", got is not None and near <= 3, sampled=got, image_row=shown, diff=near)
    def c_sampler_group_mask(self, view):
        """Current & Below on a layer above adjustment layers, in a group
        with a mask (isolated and Pass Through): the colour the image shows"""
        results = {}
        for passthrough in (False, True):
            yield from self.fresh()
            got = {}
            yield from self._sampler_group_mask(passthrough, got)
            results["pass_through" if passthrough else "isolated"] = got
        check("sampler_group_mask", all(r.get("ok") for r in results.values()), **results)

    def _sampler_group_mask(self, passthrough, res):
        import importlib
        k = Krita.instance()
        adjustments = importlib.import_module("ps_tools.adjustments")
        self.paint("BG", (30, 60, 90))
        group = self.doc.createGroupLayer("G")
        self.root.addChildNode(group, self.find("BG"))
        if passthrough:
            group.setPassThroughMode(True)
        base = self.paint("Photo", (120, 160, 200), parent=group)
        yield from self.wait_idle()
        yield self.activate(group)
        act("add_new_transparency_mask")
        yield from self.wait_idle()
        gm = [c for c in group.childNodes() if c.type() == "transparencymask"]
        if gm:      # the right half hidden
            data = bytearray(b"\xff" * (W * H))
            for y in range(H):
                for x in range(W // 2 + 8, W):
                    data[y * W + x] = 0
            gm[0].setPixelData(bytes(data), 0, 0, W, H)
            yield from self.wait_idle()
        yield self.activate(base)
        adjustments.create("levels", dict(adjustments.defaults("levels"), in_black=40))
        yield from self.wait_idle()
        adjustments.create("hue_saturation", dict(adjustments.defaults("hue_saturation"), hue=30))
        yield from self.wait_idle()
        top = self.doc.createNode("Top", "paintlayer")
        group.addChildNode(top, None)
        yield from self.wait_idle()
        yield self.activate(top)
        self.doc.refreshProjection()
        yield from self.wait_idle()
        shown = pixel(self.doc, W // 2, H // 2)
        qwin = k.activeWindow().qwindow()
        k.action("KritaSelected/KisToolColorSampler").trigger()
        yield 1.0
        bar = qwin.findChild(QWidget, "psColorSamplerOptionsBar")
        canvas = None
        for w in qwin.findChildren(QWidget):
            cls = w.metaObject().className()
            if "Canvas" in cls and w.isVisible() and ("OpenGL" in cls or "QPainter" in cls):
                if canvas is None or w.width() * w.height() > canvas.width() * canvas.height():
                    canvas = w
        combos = bar.findChildren(QComboBox) if bar else []
        got = None
        if canvas is not None and len(combos) > 1:
            i = combos[1].findData(2)
            combos[1].setCurrentIndex(i)
            combos[1].activated[int].emit(i)
            c = canvas.rect().center()
            for t, b in ((QEvent.MouseButtonPress, Qt.LeftButton), (QEvent.MouseButtonRelease, Qt.NoButton)):
                QApplication.sendEvent(canvas, QMouseEvent(t, QPointF(c), Qt.LeftButton, b, Qt.NoModifier))
            yield from self.wait_idle()
            yield 0.5
            comps = k.activeWindow().activeView().foregroundColor().componentsOrdered()
            got = [int(round(v * 255)) for v in comps[:3]]
        k.action("KritaShape/KisToolBrush").trigger()
        yield 0.5
        diff = max(abs(a - b) for a, b in zip(got, shown[:3])) if got else 999
        res.update(ok=got is not None and diff <= 2, sampled=got, image=shown, stack=names(group))

    def c_remove_layers(self, view):
        """Remove over several layers (engine 22): stripes on one layer, a red
        object on another, an empty layer on top active - the object goes
        from the image (Current & Below), on a new layer above the empty
        one; the layers stay as they were"""
        from krita import Selection
        k = Krita.instance()
        bg = self.doc.createNode("Stripes", "paintlayer")
        self.root.addChildNode(bg, None)
        data = bytearray(W * H * 4)
        for y in range(H):
            for x in range(W):
                px = (30, 40, 200, 255) if (y // 6) % 2 else (200, 120, 40, 255)
                data[(y * W + x) * 4:(y * W + x) * 4 + 4] = bytes(px)
        bg.setPixelData(bytes(data), 0, 0, W, H)
        obj = self.doc.createNode("Object", "paintlayer")
        self.root.addChildNode(obj, None)
        obj.setPixelData(bytes(b"\x00\x00\xff\xff" * (14 * 14)), 25, 25, 14, 14)
        empty = self.doc.createNode("Empty", "paintlayer")
        self.root.addChildNode(empty, None)
        self.doc.refreshProjection()
        yield from self.wait_idle()
        yield self.activate(empty)
        sel = Selection()
        sel.select(24, 24, 16, 16, 255)
        self.doc.setSelection(sel)
        yield from self.wait_idle()
        before = names(self.root)
        k.action("ps_remove_selected").trigger()
        for _ in range(120):
            yield 0.25
            if self.doc.selection() is None:
                break
        yield from self.wait_idle()
        yield 0.3
        after = names(self.root)
        added = [n for n in after if n not in before]
        reds = ok = 0
        for y in range(24, 40):
            for x in range(24, 40):
                r, g, b, a = pixel(self.doc, x, y)
                reds += r > 200 and g < 30 and b < 30
                expect = (200, 40, 30) if (y // 6) % 2 else (40, 120, 200)
                ok += abs(r - expect[0]) + abs(g - expect[1]) + abs(b - expect[2]) < 80
        b, g, r, a = bytes(obj.pixelData(32, 32, 1, 1))[:4]
        object_kept = r > 200 and g < 30 and b < 30
        empty_kept = bytes(empty.pixelData(32, 32, 1, 1))[3] == 0
        above_empty = bool(added) and after.index(added[0]) == after.index("Empty") + 1
        active = self.doc.activeNode().name() if self.doc.activeNode() else None
        check("remove_layers", reds == 0 and ok > 200 and object_kept and empty_kept and above_empty
              and active == (added[0] if added else ""),
              red_left=reds, stripes_ok=ok, of=256, object_kept=object_kept, empty_kept=empty_kept,
              layers=after, active=active)

    def c_generative_fill(self, view):
        """Generative Fill (engine 26): a prompt (here without the dialog),
        the result on a new layer named after it above the active one; where
        the SDXL model isn't there (the CI), Content-Aware Fill fills"""
        from krita import Selection
        k = Krita.instance()
        bg = self.doc.createNode("Stripes", "paintlayer")
        self.root.addChildNode(bg, None)
        data = bytearray(W * H * 4)
        for y in range(H):
            for x in range(W):
                px = (30, 40, 200, 255) if (y // 6) % 2 else (200, 120, 40, 255)
                data[(y * W + x) * 4:(y * W + x) * 4 + 4] = bytes(px)
        bg.setPixelData(bytes(data), 0, 0, W, H)
        bg.setPixelData(bytes(b"\x00\x00\xff\xff" * (14 * 14)), 25, 25, 14, 14)
        self.doc.refreshProjection()
        yield from self.wait_idle()
        yield self.activate(bg)
        sel = Selection()
        sel.select(24, 24, 16, 16, 255)
        self.doc.setSelection(sel)
        yield from self.wait_idle()
        before = names(self.root)
        action = k.action("ps_generative_fill")
        action.setProperty("ps_prompt", "blue and orange stripes")
        try:
            action.trigger()
            for _ in range(240):
                yield 0.25
                if len(names(self.root)) > len(before):
                    break
        finally:
            action.setProperty("ps_prompt", None)
        yield from self.wait_idle()
        yield 0.3
        after = names(self.root)
        added = [n for n in after if n not in before]
        reds = 0
        for y in range(24, 40):
            for x in range(24, 40):
                r, g, b, a = pixel(self.doc, x, y)
                reds += r > 200 and g < 30 and b < 30
        b, g, r, a = bytes(bg.pixelData(32, 32, 1, 1))[:4]
        kept = r > 200 and g < 30 and b < 30
        check("generative_fill", reds == 0 and kept and len(added) == 1
              and added[0].startswith("blue and orange stripes")
              and after.index(added[0]) == after.index("Stripes") + 1,
              red_left=reds, layer_kept=kept, layers=after)


class LayersProbeExtension(Extension):
    def setup(self):
        self.probe = Probe()
        Krita.instance().notifier().windowCreated.connect(
            lambda: QTimer.singleShot(8000, self.probe.go))
        QTimer.singleShot(600000, lambda: (RES["errors"].append("timeout"), save(), os._exit(1)))

    def createActions(self, window):
        pass


Krita.instance().addExtension(LayersProbeExtension(Krita.instance()))
