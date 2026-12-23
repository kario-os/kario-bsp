#!/usr/bin/env python3
"""Test that the console of the QCM6490 QWERTY, whose portrait panel is
mounted sideways, is turned upright (kario's 24-sku-framework.md §9.11),
without a kernel tree or a phone.

The renderer turns its frames a quarter clockwise onto the panel (the
SKU's rotate = 90); the console, fbcon's, is drawn on the panel's own axes,
so rescue mode's text and a boot-log image's console=tty0 read sideways.
fbcon=rotate:1 turns it a quarter clockwise too, but only in a kernel with
FRAMEBUFFER_CONSOLE_ROTATION, which arm64's defconfig leaves out (and
without which the panel's rotation = <90> in the SKU's tree, which DRM
hands fbcon as the same turn, does nothing either).

Checked: the A/B boot image's command line, expanded as bitbake does, has
fbcon=rotate:1 once for the machine's sideways SKUs, with the boot log and
without; the T9's, the flip's and a build's without a SKU are byte for
byte what they were before. The machine's fragment builds fbcon's rotation
in and its PHONE_KERNEL_KCONFIG holds the .config to it; no other fbcon
word on any machine's command line; nothing of it in the 6T's layers.
Given a kario checkout: the machine's sideways SKUs are exactly kario's
SKUs on the machine with rotate = 90, with the variables kario's
tools/sku.py writes into each SKU's kas overlay only those have the word,
their device tree overlay's panel has rotation = <90>, which DRM turns
fbcon the same way by, and fbcon's rotate:1 puts each character cell where
the renderer's turn puts the frame's; no fragment of meta-phone's sets
fbcon's rotation. Fails on edbd7f4 (no word, no rotation in the kernel).

    qcm6490-console-rotate-test.py [kario checkout]
"""
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOP = os.path.dirname(HERE)
LAYERS = ("meta-kario-qcom", "meta-kario-sdm845", "meta-kario-qcm6490")
LAYER = os.path.join(TOP, "meta-kario-qcm6490")
MACHINE = os.path.join(LAYER, "conf", "machine", "kario-qcm6490.conf")
FAJITA = os.path.join(TOP, "meta-kario-sdm845", "conf", "machine", "oneplus-fajita.conf")
KERNEL = os.path.join(LAYER, "recipes-kernel", "linux")
FRAGMENT = os.path.join(KERNEL, "files", "phone-qcm6490.cfg")
OPTION = "CONFIG_FRAMEBUFFER_CONSOLE_ROTATION"
WORD = "fbcon=rotate:1"
QWERTY = "ref-qwerty-qcm6490-4g"
T9 = "ref-t9-qcm6490-4g"
FLIP = "ref-flip-qcm6490-4g"
# The A/B boot image's command line before the word (edbd7f4), by
# PHONE_BOOT_LOG, with the machine's other defaults: the T9's, the flip's
# and a build's without a SKU must stay so, byte for byte.
BASE = {"0": "root=/dev/dm-0 console=ttyMSM0,115200 phone.gui=1 phone.layout=ab vt.global_cursor_default=0",
        "1": "root=/dev/dm-0 console=ttyMSM0,115200 phone.gui=1 phone.layout=ab console=tty0"}
BEFORE = {T9: BASE, None: BASE, "": BASE,
          FLIP: {k: v + " sharp_memory.fbdev_emulation=0" for k, v in BASE.items()}}
# The panel's rotation in a SKU's tree as Linux 6.18 hands it to fbcon:
# of_drm_get_panel_orientation() makes 90 RIGHT_UP, drm_client_rotation()
# DRM_MODE_ROTATE_270, which no plane turns, and drm_fb_helper's
# fbcon_rotate_hint FB_ROTATE_CW, fbcon=rotate:1.
PANEL_ROTATION_FBCON = {90: 1}
KARIO = os.path.abspath(sys.argv.pop(1)) if __name__ == "__main__" and len(sys.argv) > 1 else None


def read(*p):
    with open(os.path.join(*p), encoding="utf-8") as f:
        return f.read()


def code(text):
    """A bitbake file without comments, continuation lines joined."""
    return re.sub(r"\\\n", " ", "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#")))


def assignments(path):
    """A configuration file's NAME = "value" and NAME ??= "value", the
    latter only where NAME is not set otherwise."""
    hard, weak = {}, {}
    for m in re.finditer(r'^([A-Za-z0-9_]+)\s*(\?\?=|=)\s*"([^"]*)"\s*$', code(read(path)), re.M):
        (weak if m.group(2) == "??=" else hard)[m.group(1)] = m.group(3)
    return {**weak, **hard}


class Data:
    def __init__(self, values):
        self.values = values

    def getVar(self, name):
        return self.values.get(name)


def expand(value, values, depth=0):
    """${NAME} and ${@python} as bitbake expands them, for what these files use."""
    if depth > 10:
        raise ValueError("recursive expansion: " + value)

    def one(m):
        body = m.group(1)
        if body.startswith("@"):
            return str(eval(body[1:], {"d": Data(values)}))
        return expand(values.get(body, m.group(0)), values, depth + 1)

    return re.sub(r"\$\{(@[^}]*|[A-Za-z0-9_]+)\}", one, value)


def expanded(path, name, **values):
    """A machine's variable as bitbake expands it, the SKU overlay's and
    local.conf's values over the machine's."""
    have = {**assignments(path), **values}
    return expand(have.get(name, ""), have)


def abboot(boot_log=None, **sku):
    values = dict(sku, **({"PHONE_BOOT_LOG": boot_log} if boot_log is not None else {}))
    return expanded(MACHINE, "PHONE_ABBOOT_CMDLINE", **values)


def fragment(path):
    out = {}
    for line in read(path).splitlines():
        if m := re.match(r"(CONFIG_\w+)=(\S+)$", line):
            out[m.group(1)] = m.group(2)
        elif m := re.match(r"# (CONFIG_\w+) is not set$", line):
            out[m.group(1)] = "n"
    return out


def rotate_skus():
    return assignments(MACHINE)["PHONE_ROTATE_SKUS"].split()


class CommandLine(unittest.TestCase):
    def test_the_qwerty_has_the_word(self):
        for boot_log in (None, "0", "1"):
            with self.subTest(boot_log=boot_log):
                self.assertEqual(abboot(boot_log, PHONE_SKU=QWERTY), BASE[boot_log or "0"] + " " + WORD)

    def test_the_t9_and_the_flip_are_byte_for_byte_as_before(self):
        for sku, before in BEFORE.items():
            for boot_log in (None, "0", "1"):
                with self.subTest(sku=sku, boot_log=boot_log):
                    self.assertEqual(abboot(boot_log, PHONE_SKU=sku), before[boot_log or "0"])

    # The machine's other switches leave the word as it is.
    def test_with_the_sync_state_timeout(self):
        words = abboot("1", PHONE_SKU=QWERTY, PHONE_QCM6490_SYNC_STATE_TIMEOUT="1").split()
        self.assertEqual(words.count(WORD), 1)
        self.assertIn("fw_devlink.sync_state=timeout", words)
        self.assertIn("console=tty0", words)

    def test_only_the_sideways_skus(self):
        self.assertEqual(rotate_skus(), [QWERTY])

    def test_no_other_fbcon_word_on_any_command_line(self):
        for layer in LAYERS:
            d = os.path.join(TOP, layer, "conf", "machine")
            for n in sorted(os.listdir(d)) if os.path.isdir(d) else []:
                with self.subTest(machine=n):
                    words = re.findall(r"\bfbcon=\S*?(?=['\" ]|$)", code(read(d, n)), re.M)
                    self.assertEqual(words, [WORD] if n == "kario-qcm6490.conf" else [])


class Kernel(unittest.TestCase):
    def test_the_fragment_builds_fbcons_rotation_in(self):
        self.assertEqual(fragment(FRAGMENT).get(OPTION), "y")
        append = code(read(KERNEL, "linux-yocto_%.bbappend"))
        self.assertRegex(append, r'(?m)^SRC_URI:append:kario-qcm6490 = "[^"]*\bfile://phone-qcm6490\.cfg\b')

    # The kernel contract task holds the .config to it: without it the
    # word turns nothing, and nothing says so.
    def test_the_contract_holds_it(self):
        for ice in ("0", "1"):
            with self.subTest(ice=ice):
                need = dict(i.split("=", 1) for i in
                            expanded(MACHINE, "PHONE_KERNEL_KCONFIG", PHONE_QCM6490_ICE=ice).split())
                self.assertEqual(need.get(OPTION), "y")


class SixT(unittest.TestCase):
    def test_nothing_of_it_in_the_6ts_layers(self):
        for layer in ("meta-kario-sdm845", "meta-kario-qcom"):
            for d, _, names in os.walk(os.path.join(TOP, layer)):
                for n in names:
                    with open(os.path.join(d, n), "rb") as f:
                        self.assertNotRegex(f.read(), rb"fbcon=rotate|FRAMEBUFFER_CONSOLE_ROTATION|PHONE_ROTATE",
                                            os.path.join(d, n))

    def test_the_6ts_command_lines_are_without_it(self):
        for name in ("PHONE_BOOTIMG_CMDLINE", "PHONE_ABBOOT_CMDLINE"):
            for boot_log in (None, "1"):
                with self.subTest(name=name, boot_log=boot_log):
                    values = dict(PHONE_SKU="oneplus-fajita-t9", **({"PHONE_BOOT_LOG": boot_log} if boot_log else {}))
                    words = expanded(FAJITA, name, **values).split()
                    self.assertIn("console=ttyMSM0,115200", words)
                    self.assertEqual([w for w in words if w.startswith("fbcon=")], [])


# Where a frame's pixel (x, y) lands on the panel, the frame height rows
# tall (kario's paint/src/kms.rs turned()).
TURNED = re.compile(r"pub fn turned\(x: usize, y: usize, height: usize\) -> \(usize, usize\) \{\s*"
                    r"\(height - 1 - y, x\)\s*\}")


def renderer(x, y, height):
    return (height - 1 - y, x)


def fbcon_cw_cell(col, row, xres, font_w, font_h):
    """The panel's rectangle (x0, y0, x1, y1) fbcon=rotate:1 draws the
    console's cell in, on a panel xres pixels wide (6.18's fbcon_cw.c,
    cw_putcs())."""
    x0, y0 = xres - (row + 1) * font_h, col * font_w
    return (x0, y0, x0 + font_h, y0 + font_w)


@unittest.skipUnless(KARIO, "no kario checkout")
class Kario(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["KARIO_BSP_LAYERS"] = ":".join(os.path.join(TOP, l) for l in LAYERS)
        sys.path.insert(0, os.path.join(KARIO, "tools"))
        import sku
        cls.sku = sku

    def machines_skus(self):
        """{SKU: its resolved description} of kario's SKUs on this machine."""
        out = {}
        for s in self.sku.names("skus"):
            r = self.sku.resolve(s)
            if r["board"].get("machine") == "kario-qcm6490":
                out[s] = r
        return out

    def test_the_skus_with_rotate_90(self):
        skus = self.machines_skus()
        self.assertLessEqual({T9, QWERTY, FLIP}, set(skus))
        self.assertLessEqual({r["rotate"] for r in skus.values()}, {0, *PANEL_ROTATION_FBCON})
        self.assertEqual(sorted(s for s, r in skus.items() if r["rotate"]), sorted(rotate_skus()))

    # The word by the variables of the SKU's own kas overlay (PHONE_SKU).
    def test_by_the_skus_kas_overlay(self):
        for s, r in self.machines_skus().items():
            with self.subTest(sku=s):
                kas = self.sku.kas(r)
                self.assertRegex(kas, r"(?m)^machine: kario-qcm6490$")
                values = dict(re.findall(r'^    ([A-Z_]+) = "([^"]*)"$', kas, re.M))
                self.assertEqual(values.get("PHONE_SKU"), s)
                for boot_log in ("0", "1"):
                    words = abboot(boot_log, **values).split()
                    self.assertEqual(words.count(WORD), 1 if r["rotate"] else 0, " ".join(words))

    # The kernel hands fbcon the panel's rotation in the tree as a hint
    # the word overrides: the two say the same.
    def test_the_panels_rotation_in_the_tree_says_the_same(self):
        n = int(WORD.rsplit(":", 1)[1])
        for s, r in self.machines_skus().items():
            with self.subTest(sku=s):
                rotation = re.findall(r"^\t\trotation = <(\d+)>;$", self.sku.overlay(r), re.M)
                if r["rotate"]:
                    self.assertEqual([PANEL_ROTATION_FBCON[int(v)] for v in rotation], [n])
                else:
                    self.assertEqual(rotation, [])

    # fbcon=rotate:1 puts each of the console's cells where the renderer's
    # turn puts the same cell of a frame: the console's top along the
    # panel's right edge, its left along the panel's top.
    def test_the_console_turns_as_the_renderers_frames(self):
        self.assertRegex(read(KARIO, "paint", "src", "kms.rs"), TURNED)
        self.assertEqual(WORD, "fbcon=rotate:1")
        panel = (480, 640)
        frame_h = panel[0]
        for font_w, font_h in ((8, 16), (16, 32), (32, 32)):
            cols, rows = panel[1] // font_w, panel[0] // font_h
            for col, row in ((0, 0), (cols - 1, 0), (0, rows - 1), (cols - 1, rows - 1), (cols // 2, rows // 3)):
                with self.subTest(font=(font_w, font_h), cell=(col, row)):
                    x0, y0, x1, y1 = fbcon_cw_cell(col, row, panel[0], font_w, font_h)
                    for fx, fy in ((col * font_w, row * font_h), ((col + 1) * font_w - 1, (row + 1) * font_h - 1)):
                        px, py = renderer(fx, fy, frame_h)
                        self.assertTrue(x0 <= px < x1 and y0 <= py < y1, (fx, fy, px, py, (x0, y0, x1, y1)))

    def test_no_fragment_of_meta_phones_sets_it(self):
        linux = os.path.join(KARIO, "yocto", "meta-phone", "recipes-kernel", "linux")
        for d in sorted(os.listdir(linux)):
            if d.startswith("files") and os.path.isdir(os.path.join(linux, d)):
                for n in sorted(os.listdir(os.path.join(linux, d))):
                    if n.endswith(".cfg"):
                        with self.subTest(fragment=f"{d}/{n}"):
                            self.assertNotIn(OPTION, fragment(os.path.join(linux, d, n)))


if __name__ == "__main__":
    unittest.main()
