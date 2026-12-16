# -*- coding: utf-8 -*-
"""Krita PS engine levels 11 and 12 (patches/0019, 0020): the plugin leaves
the Layers panel, clipping and masks to Krita's own C++ commands, and keeps
Blend If as a property of the layer (all four channels).

Run: python verification/test_layers_native.py"""
import os
import pathlib
import sys
import types
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "verification"))
import fake_krita                                # noqa: E402
fake_krita.install()
_pkg = types.ModuleType("ps_tools")
_pkg.__path__ = [str(ROOT / "ps_tools")]
sys.modules["ps_tools"] = _pkg
from fake_krita import Document, Node           # noqa: E402

from PyQt5.QtWidgets import QApplication         # noqa: E402
APP = QApplication.instance() or QApplication([])

from ps_tools import core                       # noqa: E402

LEVEL = [12]
core.engine_level = lambda: LEVEL[0]

from ps_tools import adjustments, clip, masks   # noqa: E402
from ps_tools import dialog                     # noqa: E402

krita = sys.modules["krita"]


class Action(object):
    def __init__(self, name, log):
        self.name, self.log = name, log

    def trigger(self):
        self.log.append(self.name)


class Actions(object):
    """Krita.instance().action(name): records what was triggered."""

    def __init__(self):
        self.log = []

    def __call__(self, name):
        return Action(name, self.log)


def blendif_node(node):
    """psBlendIf() / setPsBlendIf() of a Krita PS node, recording the calls."""
    node._bi = ""
    node.bi_calls = []

    def psBlendIf():
        return node._bi

    def setPsBlendIf(text, undoable=False):
        node._bi = text
        node.bi_calls.append((text, undoable))
    node.psBlendIf = psBlendIf
    node.setPsBlendIf = setPsBlendIf
    return node


def stack(doc, *names):
    """paint layers bottom to top under the root"""
    out, above = [], None
    for n in names:
        layer = Node(doc, n, "paintlayer")
        doc.root.addChildNode(layer, above)
        out.append(layer)
        above = layer
    return out


class EngineLevel(unittest.TestCase):
    def test_levels(self):
        LEVEL[0] = 10
        self.assertFalse(core.native_layers())
        self.assertFalse(core.native_blend_if_property())
        LEVEL[0] = 11
        self.assertTrue(core.native_layers())
        self.assertFalse(core.native_blend_if_property())
        LEVEL[0] = 12
        self.assertTrue(core.native_layers())
        self.assertTrue(core.native_blend_if_property())


class ClippingThroughKrita(unittest.TestCase):
    def setUp(self):
        LEVEL[0] = 11
        self.actions = Actions()
        krita.Krita.action = staticmethod(self.actions)

    def tearDown(self):
        del krita.Krita.action
        LEVEL[0] = 12

    def test_toggle_is_kritas_command(self):
        doc = Document()
        base, a = stack(doc, "Base", "A")
        clip.toggle(doc, a)
        self.assertEqual(self.actions.log, ["toggle_layer_inherit_alpha"])
        self.assertIs(doc.activeNode(), a)

    def test_toggle_with_the_mask_targeted(self):
        doc = Document()
        base, a = stack(doc, "Base", "A")
        mask = doc.createTransparencyMask("Mask")
        a.addChildNode(mask, None)
        clip.toggle(doc, mask)
        self.assertEqual(self.actions.log, ["toggle_layer_inherit_alpha"])
        self.assertIs(doc.activeNode(), a)

    def test_nothing_below(self):
        doc = Document()
        (only,) = stack(doc, "Only")
        with self.assertRaises(clip.ClipError):
            clip.toggle(doc, only)
        self.assertEqual(self.actions.log, [])

    def test_group_is_kritas_quick_group(self):
        clip.group_selected()
        self.assertEqual(self.actions.log, ["create_quick_group"])

    def test_no_watching(self):
        doc = Document()
        base, a = stack(doc, "Base", "A")
        clip._nat_migrated.add(clip._key(doc.rootNode()))
        clip._nat_neighbours.clear()
        self.assertFalse(clip.native_sync(doc))
        self.assertFalse(clip.native_sync(doc))
        self.assertEqual(clip._nat_neighbours, {})     # the stack is not even looked at

    def test_masks_maintain_keeps_copy(self):
        doc = Document()
        layer = Node(doc, "Curves", "filterlayer")
        doc.root.addChildNode(layer, None)
        mask = doc.createTransparencyMask("Mask")
        layer.addChildNode(mask, None)
        masks._migrated.add(masks._doc_key(doc))
        masks.maintain(doc, layer)
        self.assertEqual(layer.blendingMode(), "copy")    # the engine composites it right


class NewAdjustmentLayerClipping(unittest.TestCase):
    """the rule of kis_ps_layers.h (newLayerShouldClip) for the plugin's own
    new adjustment layers"""

    def test_rules(self):
        doc = Document()
        base, a, b, top = stack(doc, "Base", "A", "B", "Top")
        a.setInheritAlpha(True)
        b.setInheritAlpha(True)
        self.assertTrue(adjustments._clips_as_new(doc.root, base))   # between base and A
        self.assertTrue(adjustments._clips_as_new(doc.root, a))      # above a clipped layer
        self.assertTrue(adjustments._clips_as_new(doc.root, b))      # top of the stack
        self.assertFalse(adjustments._clips_as_new(doc.root, top))   # above the stack
        self.assertFalse(adjustments._clips_as_new(doc.root, None))  # at the bottom


class BlendIfText(unittest.TestCase):
    def test_round_trip(self):
        text = "Gray 0/0 255/255 | 128/140 255/255; Red 30/60 255/255 | 0/0 255/255"
        ch = core.blend_if_channels(text)
        self.assertEqual(ch["Gray"], ((0, 0, 255, 255), (128, 140, 255, 255)))
        self.assertEqual(ch["Red"], ((30, 60, 255, 255), (0, 0, 255, 255)))
        self.assertEqual(core.blend_if_text(ch), text)

    def test_neutral_channels_are_not_written(self):
        ch = {"Gray": (core.NEUTRAL, core.NEUTRAL), "Blue": ((0, 0, 200, 230), core.NEUTRAL)}
        self.assertEqual(core.blend_if_text(ch), "Blue 0/0 200/230 | 0/0 255/255")
        self.assertEqual(core.blend_if_text({}), "")

    def test_bad_text(self):
        self.assertEqual(core.blend_if_channels("nonsense; Gray 1/2"), {})


class PropertySession(unittest.TestCase):
    def setUp(self):
        LEVEL[0] = 12
        self.doc = Document()
        self.layer = blendif_node(Node(self.doc, "Layer", "paintlayer"))
        self.doc.root.addChildNode(self.layer, None)

    def test_live_then_one_undo_step(self):
        s = dialog.PropertyBlendIfSession(self.doc, self.layer)
        self.assertEqual(s.initial.channel, "Gray")
        s.apply(core.BlendIfSettings("Gray", core.NEUTRAL, (100, 120, 255, 255)))
        s.apply(core.BlendIfSettings("Red", (10, 20, 255, 255), core.NEUTRAL))
        final = "Gray 0/0 255/255 | 100/120 255/255; Red 10/20 255/255 | 0/0 255/255"
        self.assertEqual(self.layer.psBlendIf(), final)
        live = [c for c in self.layer.bi_calls if not c[1]]
        self.assertEqual(len(live), 2)
        s.finish(True, core.BlendIfSettings("Red", (10, 20, 255, 255), core.NEUTRAL))
        self.assertEqual(self.layer.bi_calls[-2:], [("", False), (final, True)])
        self.assertEqual(self.layer.psBlendIf(), final)

    def test_cancel_restores(self):
        self.layer._bi = "Blue 0/0 200/230 | 0/0 255/255"
        s = dialog.PropertyBlendIfSession(self.doc, self.layer)
        self.assertEqual(s.initial.channel, "Blue")
        s.apply(core.BlendIfSettings("Blue", (0, 0, 100, 150), core.NEUTRAL))
        s.finish(False, s.initial)
        self.assertEqual(self.layer.psBlendIf(), "Blue 0/0 200/230 | 0/0 255/255")
        self.assertFalse(any(u for _t, u in self.layer.bi_calls))

    def test_remove(self):
        self.layer._bi = "Gray 50/60 255/255 | 0/0 255/255"
        s = dialog.PropertyBlendIfSession(self.doc, self.layer)
        s.apply(core.BlendIfSettings("Gray", (70, 80, 255, 255), core.NEUTRAL))
        s.remove()
        self.assertEqual(self.layer.psBlendIf(), "")
        self.assertEqual(self.layer.bi_calls[-1], ("", True))

    def test_dialog_keeps_each_channel(self):
        self.layer._bi = "Gray 0/0 255/255 | 128/128 255/255; Green 40/50 255/255 | 0/0 255/255"
        s = dialog.PropertyBlendIfSession(self.doc, self.layer)
        dlg = dialog.BlendIfDialog(s)
        self.assertEqual(dlg.sl_under.values(), (128, 128, 255, 255))
        dlg.combo.setCurrentIndex(core.CHANNELS.index("Green"))
        self.assertEqual(dlg.sl_this.values(), (40, 50, 255, 255))
        self.assertEqual(dlg.sl_under.values(), core.NEUTRAL)
        dlg.combo.setCurrentIndex(core.CHANNELS.index("Gray"))
        self.assertEqual(dlg.sl_under.values(), (128, 128, 255, 255))
        dlg.reject()
        self.assertEqual(self.layer.psBlendIf(),
                         "Gray 0/0 255/255 | 128/128 255/255; Green 40/50 255/255 | 0/0 255/255")

    def test_has_blend_if(self):
        self.assertFalse(core.has_blend_if(self.layer))
        self.layer._bi = "Gray 0/0 255/255 | 1/1 255/255"
        self.assertTrue(core.has_blend_if(self.layer))


if __name__ == "__main__":
    unittest.main()
