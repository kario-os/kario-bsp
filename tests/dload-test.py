#!/usr/bin/env python3
"""Test that linux-sdm845's device tree names the register qcom_scm sets
the boot firmware's download mode in, without a phone.

The OnePlus 6T stopped in the "QUALCOMM CrashDump Mode" screen after a
hang (the owner's image 016; the black screen of kario docs/41 §13): its
firmware stops there on a reset while its download mode is on, keeping
the RAM for a dump that takes Qualcomm's tools, and goes no further
until the power key is held, so a panic's restart (kario's
CONFIG_PANIC_TIMEOUT=5) never reaches the next boot that reads ramoops.
qcom_scm writes the mode at probe, off unless qcom_scm.download_mode=
asks, and off again at a clean shutdown, but only through the TCSR
register the scm node's qcom,dload-mode names or the legacy SCM call;
sdm845.dtsi names no register. It is the vendor kernel's
"tcsr-boot-misc-detect" (OnePlus's sdm845.dtsi), which that kernel
writes the mode to when TrustZone lacks the SCM call.

tests/dload/sdm845.dtsi is the part of sdm845.dtsi at the recipe's tag
the patch changes. Checked: patched, qcom,dload-mode is that register,
inside the block it names, and the block overlaps no other; without the
patches no register is named. Given a Linux tree at the recipe's tag:
the driver as said, and the 6T's device tree built with the tree's dtc
(built here: flex, bison, cc) has the property and the block, with no
warning it lacked without the patches.

  dload-test.py [<linux tree>]
"""
import collections
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "dload")
RECIPE_DIR = os.path.join(os.path.dirname(HERE), "meta-kario-sdm845", "recipes-kernel", "linux")
RECIPE = os.path.join(RECIPE_DIR, "linux-sdm845_7.1.bb")
# tests/dload/sdm845.dtsi is a part of sdm845.dtsi at this tag.
VENDORED_TAG = "sdm845-7.1-rc1-r0"
VENDORED_REV = "85f1df2a4ec71d7a91dd95a7a49f889d1595ffa8"
KERNEL_FILE = "arch/arm64/boot/dts/qcom/sdm845.dtsi"
BOARD_DTS = "arch/arm64/boot/dts/qcom/sdm845-oneplus-fajita.dts"
SCM = "drivers/firmware/qcom/qcom_scm.c"
# TCSR_BOOT_MISC_DETECT: "tcsr-boot-misc-detect" in the sdm845.dtsi of
# OnePlus's kernel for the 6 and 6T (android_kernel_oneplus_sdm845,
# oneplus/SDM845_R_11.0, its restart@10ac000 node).
BOOT_MISC_DETECT = 0x1FD3000
CC = os.environ.get("CC", "cc")
LINUX = None


def recipe_var(text, name):
    m = re.search(r'^%s = "([^"]*)"' % name, text, re.M)
    return m.group(1) if m else None


def recipe_patches(text, path):
    """The recipe's patches that change path."""
    out = []
    for p in re.findall(r'file://([^\s";]+\.patch)', text):
        with open(os.path.join(RECIPE_DIR, "files", p)) as f:
            if ("+++ b/%s\n" % path) in f.read():
                out.append(p)
    return out


def apply(tree, patches):
    for p in patches:
        with open(os.path.join(RECIPE_DIR, "files", p)) as f:
            subprocess.run(["patch", "-p1", "--quiet", "--forward", "--no-backup-if-mismatch", "-F0", "-d", tree],
                           stdin=f, check=True)


def excerpt(tmp, name, patches):
    """tests/dload/sdm845.dtsi with patches applied."""
    tree = os.path.join(tmp, name)
    src = os.path.join(tree, KERNEL_FILE)
    os.makedirs(os.path.dirname(src))
    shutil.copy(os.path.join(SRC, "sdm845.dtsi"), src)
    apply(tree, patches)
    with open(src) as f:
        return f.read()


def body(text, start):
    """What is between the brace before start and the one that closes it."""
    depth = 1
    for i in range(start, len(text)):
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        if depth == 0:
            return text[start:i]
    return text[start:]


def node(text, pattern):
    """The body of the first node whose header matches pattern; None without one."""
    m = re.search(r"^\s*%s \{\n" % pattern, text, re.M)
    return body(text, m.end()) if m else None


def dload_register(text):
    """(the label qcom,dload-mode names, its offset) in a source's scm node."""
    m = re.search(r"qcom,dload-mode = <&(\w+) (\w+)>;", node(text, r"scm") or "")
    return (m.group(1), int(m.group(2), 0)) if m else None


def regs(text):
    """{label or node name: (base, size)} of the nodes with a reg of two cells each."""
    out = {}
    for m in re.finditer(r"^\s*(?:(\w+): )?([\w,-]+@[0-9a-f]+) \{\n", text, re.M):
        r = re.search(r"^\s*reg = <([^>]*)>;", body(text, m.end()), re.M)
        if r:
            c = [int(x, 0) for x in r.group(1).split()]
            out[m.group(1) or m.group(2)] = ((c[0] << 32) | c[1], (c[2] << 32) | c[3])
    return out


def build_dtc(tmp):
    """The Linux tree's own dtc, built in tmp; None without flex, bison or cc."""
    if not (shutil.which("flex") and shutil.which("bison") and shutil.which(shlex.split(CC)[0])):
        return None
    d = os.path.join(tmp, "dtc")
    shutil.copytree(os.path.join(LINUX, "scripts", "dtc"), d)
    subprocess.run(["flex", "-o", "dtc-lexer.lex.c", "dtc-lexer.l"], cwd=d, check=True)
    subprocess.run(["bison", "-d", "-o", "dtc-parser.tab.c", "dtc-parser.y"], cwd=d, check=True,
                   stderr=subprocess.DEVNULL)
    srcs = ["dtc.c", "flattree.c", "fstree.c", "data.c", "livetree.c", "treesource.c", "srcpos.c", "checks.c",
            "util.c", "dtc-lexer.lex.c", "dtc-parser.tab.c"]
    srcs += ["libfdt/" + f for f in sorted(os.listdir(os.path.join(d, "libfdt"))) if f.endswith(".c")]
    subprocess.run(shlex.split(CC) + ["-O1", "-DNO_YAML", "-I.", "-Ilibfdt", "-o", "dtc"] + srcs, cwd=d, check=True)
    return os.path.join(d, "dtc")


def board_blob(tmp, dtc, name, patches):
    """The 6T's device tree from LINUX with patches, back as source; and dtc's warnings without places."""
    tree = os.path.join(tmp, name)
    qcom = os.path.join(tree, os.path.dirname(KERNEL_FILE))
    shutil.copytree(os.path.join(LINUX, os.path.dirname(KERNEL_FILE)), qcom)
    apply(tree, patches)
    pre = os.path.join(tmp, name + ".dts.pp")
    subprocess.run(["cpp", "-nostdinc", "-undef", "-D__DTS__", "-x", "assembler-with-cpp",
                    "-I", os.path.join(LINUX, "include"), "-I", os.path.join(LINUX, "scripts", "dtc", "include-prefixes"),
                    "-I", qcom, "-o", pre, os.path.join(tree, BOARD_DTS)], check=True)
    blob = os.path.join(tmp, name + ".dtb")
    out = subprocess.run([dtc, "-I", "dts", "-O", "dtb", "-o", blob, pre], capture_output=True, text=True, check=True)
    warnings = collections.Counter(re.sub(r"^.*?: Warning", "Warning", l) for l in out.stderr.splitlines()
                                   if "Warning (" in l)
    back = subprocess.run([dtc, "-q", "-I", "dtb", "-O", "dts", blob], capture_output=True, text=True, check=True)
    return back.stdout, warnings


class Dload(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(RECIPE) as f:
            cls.recipe = f.read()
        cls.patches = recipe_patches(cls.recipe, KERNEL_FILE)
        cls.tmp = tempfile.mkdtemp(prefix="dload-test.")
        cls.patched = excerpt(cls.tmp, "patched", cls.patches)
        cls.pristine = excerpt(cls.tmp, "pristine", [])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def test_vendored_source_is_the_recipes(self):
        self.assertEqual(recipe_var(self.recipe, "SDM845_TAG"), VENDORED_TAG,
                         "the recipe builds another tag: copy its sdm845.dtsi's lines into tests/dload/sdm845.dtsi")
        self.assertEqual(recipe_var(self.recipe, "SRCREV_machine"), VENDORED_REV)

    def test_a_patch_changes_sdm845_dtsi(self):
        self.assertTrue(self.patches, "no patch of the recipe changes " + KERNEL_FILE)

    def test_dload_mode_is_the_boot_misc_detect_register(self):
        named = dload_register(self.patched)
        self.assertIsNotNone(named, "the scm node names no qcom,dload-mode")
        label, offset = named
        blocks = regs(self.patched)
        self.assertIn(label, blocks, "qcom,dload-mode names %s, which has no reg here" % label)
        base, size = blocks[label]
        self.assertEqual(base + offset, BOOT_MISC_DETECT, "0x%x, not the 6T's TCSR_BOOT_MISC_DETECT" % (base + offset))
        self.assertLessEqual(offset + 4, size, "the register is past the end of %s" % label)

    def test_the_block_overlaps_no_other(self):
        named = dload_register(self.patched)
        self.assertIsNotNone(named, "the scm node names no qcom,dload-mode")
        label = named[0]
        blocks = regs(self.patched)
        base, size = blocks[label]
        for other, (b, s) in blocks.items():
            if other != label:
                self.assertFalse(b < base + size and base < b + s, "%s overlaps %s" % (label, other))

    def test_without_the_patches_no_register_is_named(self):
        self.assertIsNone(dload_register(self.pristine))

    def test_the_driver_sets_the_mode_through_the_register(self):
        if not LINUX:
            self.skipTest("no Linux tree given")
        with open(os.path.join(LINUX, SCM)) as f:
            scm = f.read()
        # Off unless the command line asks: no initialiser, no Kconfig default.
        self.assertRegex(scm, r"(?m)^static u32 download_mode;$")
        self.assertIn('of_parse_phandle(np, "qcom,dload-mode", 0)', scm)
        probe = scm[scm.index("static int qcom_scm_probe("):scm.index("static void qcom_scm_shutdown(")]
        self.assertIn("qcom_scm_set_download_mode(download_mode);", probe)
        self.assertIn("qcom_scm_set_download_mode(QCOM_DLOAD_NODUMP);",
                      scm[scm.index("static void qcom_scm_shutdown("):])

    def test_the_6ts_device_tree_has_it(self):
        if not LINUX:
            self.skipTest("no Linux tree given")
        dtc = build_dtc(self.tmp)
        if dtc is None:
            self.skipTest("no flex, bison or cc to build the tree's dtc")
        patched, warned = board_blob(self.tmp, dtc, "board-patched", self.patches)
        pristine, warned_before = board_blob(self.tmp, dtc, "board-pristine", [])
        block = node(patched, r"syscon@1fc0000")
        self.assertIsNotNone(block, "no syscon@1fc0000 in the 6T's device tree")
        self.assertIn("reg = <0x00 0x1fc0000 0x00 0x30000>;", block)
        phandle = re.search(r"phandle = <(\w+)>;", block).group(1)
        m = re.search(r"qcom,dload-mode = <(\w+) (\w+)>;", node(patched, r"scm") or "")
        self.assertIsNotNone(m, "the 6T's scm node names no qcom,dload-mode")
        self.assertEqual(m.group(1), phandle)
        self.assertEqual(0x1FC0000 + int(m.group(2), 0), BOOT_MISC_DETECT)
        self.assertNotIn("qcom,dload-mode", pristine)
        self.assertEqual(warned - warned_before, collections.Counter(), "dtc warns of more with the patches")


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        LINUX = sys.argv.pop(1)
    unittest.main()
