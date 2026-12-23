#!/usr/bin/env python3
"""Test that fbcon and every other fbdev user keep to the QCM6490 flip's
inner panel (kario's 24-sku-framework.md §9.10.14), without a kernel tree
or a phone.

The flip's outer display, a Sharp memory LCD, is a DRM device of its own
(sharp-memory, a module) beside the inner panel's msm. Upstream's driver
gives it fbdev emulation (drm_client_setup()): DRM commits the
emulation's framebuffer to it whenever the renderer's last file closes;
fbcon, which takes framebuffers by their number, may take it (a boot-log
image's console=tty0), and so may whatever opens /dev/fbN. Which card's
framebuffer is fb0 is not fixed: msm's, built in, normally registers
before sharp-memory loads from the root, but only by that timing (an msm
supplier probing late, an inner panel that does not come up), so
fbcon=map: cannot name the inner one in every boot, and it leaves the
restore as it is; video=<connector>:d hides the connector from phone-paint
too. The kernel's
patch 0010 gives the driver a parameter, fbdev_emulation, true by default
as upstream's; the machine's command line sets
sharp_memory.fbdev_emulation=0 for the SKUs with that display alone.

Checked: the append applies the patch for the machine only, as a mail git
am takes; the patch changes sharp-memory.c alone, on 6.18's file: the
parameter, read-only and true by default, and drm_client_setup() only
where it is set; the command line's word names the module (the object's
name) and the parameter, and the fragment builds the driver (as a module
modprobe hands it the word from /proc/cmdline). The A/B boot image's
command line, expanded as bitbake does, has the word once for the flip's
SKU, with the boot log and without; for the candybars and a build without
a SKU it is what it was before (but the QWERTY's turned console,
qcm6490-console-rotate-test.py). No machine puts fbcon=map: or video= on
its command line; nothing of it is in the 6T's layers, whose command lines are
without the word. Given a kario checkout: the machine's SKUs with the
outer display are exactly those of kario's SKUs on the machine whose
outer_display is a sharp-memory panel (its option the fragment's, the
board's part driver the patched file), and with the variables kario's
tools/sku.py writes into each such SKU's kas overlay the flip's command
line has the word and the candybars' have not. Fails on 5d20f57 (no
patch, no word).

    qcm6490-outer-fbdev-test.py [kario checkout]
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
TREES = "0001-arm64-dts-qcom-Add-Kario-s-QCM6490-reference-phones.patch"
PATCH = "0010-drm-tiny-sharp-memory-Add-a-parameter-to-leave-out-f.patch"
DRIVER = "drivers/gpu/drm/tiny/sharp-memory.c"
OPTION = "CONFIG_TINYDRM_SHARP_MEMORY"
DRM_DRIVER = "sharp_memory_display"
# v6.18's sharp-memory.c (6.18.y's has a stable fix in the probe, away
# from the hunks).
V6_18_BLOB = "64272cd0f6e2261a309cb96f5848270a81d20be5"
WORD = "sharp_memory.fbdev_emulation=0"
FLIP = "ref-flip-qcm6490-4g"
CANDYBARS = ("ref-t9-qcm6490-4g", "ref-qwerty-qcm6490-4g")
# The QWERTY's sideways panel's word (qcm6490-console-rotate-test.py).
ROTATE = "fbcon=rotate:1"
# The A/B boot image's command line before the patch (5d20f57), by
# PHONE_BOOT_LOG, with the machine's other defaults (no
# fw_devlink.sync_state=timeout): the candybars' must stay so.
BEFORE = {"0": "root=/dev/dm-0 console=ttyMSM0,115200 phone.gui=1 phone.layout=ab vt.global_cursor_default=0",
          "1": "root=/dev/dm-0 console=ttyMSM0,115200 phone.gui=1 phone.layout=ab console=tty0"}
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


def cmdline(path, name, boot_log=None, **sku):
    """A machine's command line variable as bitbake expands it, with the
    SKU overlay's values and PHONE_BOOT_LOG (unset: the machine's)."""
    values = {**assignments(path), **sku}
    if boot_log is not None:
        values["PHONE_BOOT_LOG"] = boot_log
    return expand(values.get(name, ""), values).split()


def abboot(boot_log=None, **sku):
    return cmdline(MACHINE, "PHONE_ABBOOT_CMDLINE", boot_log, **sku)


def patch():
    return read(KERNEL, "files", PATCH)


def diffs(text):
    """A patch's files, path: its diff."""
    return {d.split("\n", 1)[0].split(" b/", 1)[1]: d for d in re.split(r"(?m)^diff --git ", text)[1:]}


def changes(diff):
    """A diff's removed and added lines, in order."""
    return [l for l in diff.splitlines() if l.startswith(("+", "-")) and not l.startswith(("+++", "---"))]


def hunks(diff):
    """A diff's hunks as (old, new) texts."""
    out = []
    for h in re.split(r"(?m)^@@ [^\n]*\n", diff)[1:]:
        lines = h.splitlines()
        out.append(("".join(l[1:] + "\n" for l in lines if l[:1] in (" ", "-")),
                    "".join(l[1:] + "\n" for l in lines if l[:1] in (" ", "+"))))
    return out


def outer_skus():
    """The machine's SKUs given the word."""
    return assignments(MACHINE)["PHONE_OUTER_SKUS"].split()


class Append(unittest.TestCase):
    def test_the_machine_applies_it_after_the_trees(self):
        append = code(read(KERNEL, "linux-yocto_%.bbappend"))
        self.assertRegex(append, rf'(?m)^SRC_URI:append:kario-qcm6490 = " file://{re.escape(PATCH)}"$')
        patches = [u[len("file://"):] for v in re.findall(r'(?m)^SRC_URI\S* = "([^"]*)"$', append)
                   for u in v.split() if u.endswith(".patch")]
        self.assertEqual(patches[0], TREES)
        self.assertEqual(patches.count(PATCH), 1)

    # kernel-yocto applies a layer's patches with git am (kgit-s2q).
    def test_a_mail_git_am_takes(self):
        text = patch()
        self.assertRegex(text, r"\AFrom [0-9a-f]{40} Mon Sep 17 00:00:00 2001\n"
                               r"From: The Kario Authors <dev@kario\.invalid>\nDate: .+\n"
                               r"Subject: \[PATCH\] drm/tiny: sharp-memory: ")
        self.assertRegex(text, r"(?m)^Upstream-Status: Inappropriate \[.+\]\n---\n")
        self.assertNotRegex(text, r"[\u4e00-\u9fff]")


class Source(unittest.TestCase):
    def test_it_changes_the_driver_alone_on_6_18s_file(self):
        d = diffs(patch())
        self.assertEqual(set(d), {DRIVER})
        self.assertRegex(d[DRIVER], rf"(?m)^index {V6_18_BLOB[:7]}\.\.[0-9a-f]+ 100644$")

    def test_the_parameter_is_read_only_and_true_by_default(self):
        added = "".join(l[1:] + "\n" for l in changes(diffs(patch())[DRIVER]) if l.startswith("+"))
        self.assertIn("static bool fbdev_emulation = true;\n"
                      "module_param(fbdev_emulation, bool, 0444);\n"
                      "MODULE_PARM_DESC(fbdev_emulation,\n", added)

    # The only change to the probe: the clients only where the parameter
    # says, right after the device is registered, as before.
    def test_the_clients_only_where_it_is_set(self):
        d = diffs(patch())[DRIVER]
        self.assertEqual([l for l in changes(d) if l.startswith("-")], ["-\tdrm_client_setup(drm, NULL);"])
        probe = [(old, new) for old, new in hunks(d) if "drm_client_setup" in old]
        self.assertEqual(len(probe), 1)
        old, new = probe[0]
        tail = '\t\treturn dev_err_probe(dev, ret, "Failed to register drm device.\\n");\n\n'
        self.assertIn(tail + "\tdrm_client_setup(drm, NULL);\n\n\treturn 0;\n}\n", old)
        self.assertIn(tail + "\tif (fbdev_emulation)\n\t\tdrm_client_setup(drm, NULL);\n\n\treturn 0;\n}\n", new)
        self.assertEqual(new.count("drm_client_setup"), 1)

    # A module's parameters on the command line are <its name>.<parameter>:
    # its name is the object's (sharp-memory.o), "-" as "_".
    def test_the_word_names_the_module_and_the_parameter(self):
        module = os.path.basename(DRIVER).removesuffix(".c").replace("-", "_")
        param = re.search(r"^\+module_param\((\w+), bool, 0444\);$", patch(), re.M).group(1)
        self.assertEqual(WORD, f"{module}.{param}=0")

    def test_the_fragment_builds_the_driver(self):
        self.assertRegex(read(FRAGMENT), rf"(?m)^{OPTION}=[ym]$")


class CommandLine(unittest.TestCase):
    def test_the_flip_has_the_word(self):
        for boot_log in (None, "0", "1"):
            with self.subTest(boot_log=boot_log):
                words = abboot(boot_log, PHONE_SKU=FLIP)
                self.assertEqual(words, BEFORE[boot_log or "0"].split() + [WORD])

    def test_the_candybars_are_as_before(self):
        for sku in CANDYBARS + (None, ""):
            for boot_log in (None, "1"):
                with self.subTest(sku=sku, boot_log=boot_log):
                    words = [w for w in abboot(boot_log, PHONE_SKU=sku) if w != ROTATE]
                    self.assertEqual(" ".join(words), BEFORE[boot_log or "0"])

    def test_only_the_skus_with_the_outer_display(self):
        self.assertEqual(outer_skus(), [FLIP])
        self.assertFalse(set(CANDYBARS) & set(outer_skus()))

    # fbcon=map: names framebuffers by a number the probe order gives;
    # video=<connector>:d hides the connector from user space too.
    def test_no_fbcon_map_or_video_on_any_command_line(self):
        for layer in LAYERS:
            d = os.path.join(TOP, layer, "conf", "machine")
            for n in sorted(os.listdir(d)) if os.path.isdir(d) else []:
                with self.subTest(machine=n):
                    self.assertNotRegex(code(read(d, n)), r"\b(fbcon=map:|video=)")


class SixT(unittest.TestCase):
    def test_nothing_of_it_in_the_6ts_layers(self):
        for layer in ("meta-kario-sdm845", "meta-kario-qcom"):
            for d, _, names in os.walk(os.path.join(TOP, layer)):
                for n in names:
                    with open(os.path.join(d, n), "rb") as f:
                        self.assertNotRegex(f.read(), rb"sharp_memory|fbdev_emulation|PHONE_OUTER", os.path.join(d, n))

    def test_the_6ts_command_lines_are_without_the_word(self):
        for name in ("PHONE_BOOTIMG_CMDLINE", "PHONE_ABBOOT_CMDLINE"):
            for boot_log in (None, "1"):
                with self.subTest(name=name, boot_log=boot_log):
                    words = cmdline(FAJITA, name, boot_log, PHONE_SKU="oneplus-fajita-t9")
                    self.assertIn("console=ttyMSM0,115200", words)
                    self.assertNotIn(WORD, words)


@unittest.skipUnless(KARIO, "no kario checkout")
class Kario(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["KARIO_BSP_LAYERS"] = ":".join(os.path.join(TOP, l) for l in LAYERS)
        sys.path.insert(0, os.path.join(KARIO, "tools"))
        import sku
        cls.sku = sku

    def machines_skus(self):
        """{SKU: its outer display or None} of kario's SKUs on this machine."""
        out = {}
        for s in self.sku.names("skus"):
            r = self.sku.resolve(s)
            if r["board"].get("machine") == "kario-qcm6490":
                out[s] = r.get("outer")
        return out

    def test_the_skus_with_a_sharp_memory_outer_display(self):
        skus = self.machines_skus()
        self.assertLessEqual({FLIP, *CANDYBARS}, set(skus))
        sharp = sorted(s for s, o in skus.items() if o and o["drm_driver"] == DRM_DRIVER)
        self.assertEqual(sharp, sorted(outer_skus()))
        self.assertEqual([s for s in CANDYBARS if skus[s]], [])
        self.assertEqual([s for s, o in skus.items() if o and o["drm_driver"] != DRM_DRIVER], [])

    def test_their_display_is_the_patched_driver(self):
        for s in outer_skus():
            with self.subTest(sku=s):
                r = self.sku.resolve(s)
                outer = r["outer"]
                self.assertEqual(outer["kconfig"], OPTION)
                parts = [p for p in r["board"]["part"]
                         if set(outer["compatible"]) & set(p["compatible"] if isinstance(p.get("compatible"), list)
                                                           else [p.get("compatible")])]
                self.assertEqual([p["driver"] for p in parts], [DRIVER])

    # The word by the variables of the SKU's own kas overlay (PHONE_SKU).
    def test_by_the_skus_kas_overlay(self):
        for s, outer in self.machines_skus().items():
            with self.subTest(sku=s):
                kas = self.sku.kas(self.sku.resolve(s))
                self.assertRegex(kas, r"(?m)^machine: kario-qcm6490$")
                values = dict(re.findall(r'^    ([A-Z_]+) = "([^"]*)"$', kas, re.M))
                self.assertEqual(values.get("PHONE_SKU"), s)
                words = abboot(**values)
                self.assertEqual(words.count(WORD), 1 if outer else 0, " ".join(words))


if __name__ == "__main__":
    unittest.main()
