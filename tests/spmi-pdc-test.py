#!/usr/bin/env python3
"""Test the sleep test kernel's device tree patch, without a phone.

At the recipe's tag sdm845.dtsi wires the SPMI PMIC arbiter's interrupt,
which carries the power key's, the RTC alarm's and the charger's, straight
to the GIC (GIC_SPI 481). The GIC is powered down in CX collapse, so once
the SoC gets there (the ALC test kernel) those interrupts wait in the
arbiter until something else wakes the SoC: item 18 of the oneplus6t-pmos
fix collection measured a 30 s alarm waking a 6T after 271 s. Its 0001
routes the interrupt through the PDC, which stays powered and wakes the
SoC: SPI 481 is PDC pin 1.

tests/spmipdc/sdm845.dtsi is the part of sdm845.dtsi at the recipe's tag
the patch changes. Checked: the flashed kernel has no patch of the
arbiter's interrupt and the sleep test kernel this one; patched, the
arbiter's one interrupt (periph_irq) is PDC pin 1, level high, and the
PDC's ranges take pin 1 to the GIC SPI it had (481); without the patch it
is that SPI on the root's interrupt parent, the GIC. Given a Linux tree at
the recipe's tag: the excerpt is its lines, the arbiter driver takes its
interrupt by that name and sets it to wake, and the 6T's device tree
built with the tree's dtc (built here: flex, bison, cc) has the arbiter's
interrupt parent the PDC, with no warning more than without the patch.
DTC=<path>: a dtc built from that tree (the kernel build's
scripts/dtc/dtc) instead.

  spmi-pdc-test.py [<linux tree>]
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
SRC = os.path.join(HERE, "spmipdc")
RECIPE_DIR = os.path.join(os.path.dirname(HERE), "meta-kario-sdm845", "recipes-kernel", "linux")
RECIPE = os.path.join(RECIPE_DIR, "linux-sdm845_7.1.bb")
TEST_RECIPE = os.path.join(RECIPE_DIR, "linux-sdm845-sleeptest_7.1.bb")
PATCH = "0009-arm64-dts-qcom-sdm845-route-the-SPMI-arbiter-interrupt-through-the-PDC.patch"
# tests/spmipdc/sdm845.dtsi is these lines of sdm845.dtsi at this tag.
VENDORED_TAG = "sdm845-7.1-rc1-r0"
VENDORED_REV = "85f1df2a4ec71d7a91dd95a7a49f889d1595ffa8"
VENDORED_LINES = [(34, 34), (5143, 5150), (5208, 5224)]
KERNEL_FILE = "arch/arm64/boot/dts/qcom/sdm845.dtsi"
BOARD_DTS = "arch/arm64/boot/dts/qcom/sdm845-oneplus-fajita.dts"
ARBITER = "drivers/spmi/spmi-pmic-arb.c"
SPI = 481
CC = os.environ.get("CC", "cc")
LINUX = None


def read(path):
    with open(path) as f:
        return f.read()


def recipe_var(text, name):
    m = re.search(r'^%s = "([^"]*)"' % name, text, re.M)
    return m.group(1) if m else None


def recipe_patches(text, path):
    """The recipe's patches that change path."""
    return [p for p in re.findall(r'file://([^\s";]+\.patch)', text)
            if ("+++ b/%s\n" % path) in read(os.path.join(RECIPE_DIR, "files", p))]


def apply(tree, patches):
    for p in patches:
        with open(os.path.join(RECIPE_DIR, "files", p)) as f:
            subprocess.run(["patch", "-p1", "--quiet", "--forward", "--no-backup-if-mismatch", "-F0", "-d", tree],
                           stdin=f, check=True)


def excerpt(tmp, name, patches):
    """tests/spmipdc/sdm845.dtsi with patches applied."""
    tree = os.path.join(tmp, name)
    src = os.path.join(tree, KERNEL_FILE)
    os.makedirs(os.path.dirname(src))
    shutil.copy(os.path.join(SRC, "sdm845.dtsi"), src)
    apply(tree, patches)
    return read(src)


def body(text, start):
    """What is between the brace before start and the one that closes it."""
    depth = 1
    for i in range(start, len(text)):
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        if depth == 0:
            return text[start:i]
    return text[start:]


def node(text, pattern):
    """The properties of the first node whose header matches pattern, without
    its subnodes; None without one."""
    m = re.search(r"^\s*%s \{\n" % pattern, text, re.M)
    if not m:
        return None
    block = body(text, m.end())
    sub = re.search(r"(?m)^\s*(?:\w+: )?[^\s=]+ \{$", block)
    return block[:sub.start()] if sub else block


def prop(block, name):
    """The cells of property name in a node's properties, as written; None without it."""
    m = re.search(r"^\s*%s = ([^;]*);" % re.escape(name), block, re.M)
    return m.group(1) if m else None


def pdc_pin_to_spi(pdc, pin):
    """The GIC SPI qcom,pdc-ranges takes pin to; None outside them."""
    for start, spi, count in re.findall(r"<(\d+) (\d+) (\d+)>", prop(pdc, "qcom,pdc-ranges")):
        if int(start) <= pin < int(start) + int(count):
            return int(spi) + pin - int(start)
    return None


def build_dtc(tmp):
    """$DTC, else the Linux tree's own dtc built in tmp; None without flex, bison or cc."""
    if os.environ.get("DTC"):
        return os.environ["DTC"]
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


def phandle(text, pattern):
    return re.search(r"phandle = <(\w+)>;", node(text, pattern)).group(1)


class SpmiPdc(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.recipe = read(RECIPE)
        cls.flashed = recipe_patches(cls.recipe, KERNEL_FILE)
        # The sleep test kernel's: the flashed kernel's, then its own.
        cls.own = recipe_patches(read(TEST_RECIPE), KERNEL_FILE)
        cls.tmp = tempfile.mkdtemp(prefix="spmi-pdc-test.")
        # The flashed kernel's patches change other nodes than the excerpt's.
        cls.patched = excerpt(cls.tmp, "patched", cls.own)
        cls.pristine = excerpt(cls.tmp, "pristine", [])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def test_vendored_source_is_the_recipes(self):
        self.assertEqual(recipe_var(self.recipe, "SDM845_TAG"), VENDORED_TAG,
                         "the recipe builds another tag: copy its sdm845.dtsi's lines into tests/spmipdc/sdm845.dtsi")
        self.assertEqual(recipe_var(self.recipe, "SRCREV_machine"), VENDORED_REV)

    def test_only_the_sleep_test_kernel_has_the_patch(self):
        self.assertNotIn(PATCH, self.flashed)
        self.assertEqual(self.own, [PATCH])

    def test_the_arbiters_interrupt_is_pdc_pin_1(self):
        spmi = node(self.patched, r"spmi_bus: spmi@c440000")
        self.assertEqual(prop(spmi, "interrupts-extended"), "<&pdc_intc 1 IRQ_TYPE_LEVEL_HIGH>")
        self.assertIsNone(prop(spmi, "interrupts"))
        self.assertIsNone(prop(spmi, "interrupt-parent"))
        self.assertEqual(prop(spmi, "interrupt-names"), '"periph_irq"')

    def test_pdc_pin_1_is_the_spi_it_had(self):
        pdc = node(self.patched, r"pdc_intc: interrupt-controller@b220000")
        self.assertEqual(prop(pdc, "#interrupt-cells"), "<2>")
        self.assertEqual(prop(pdc, "interrupt-parent"), "<&intc>")
        self.assertEqual(pdc_pin_to_spi(pdc, 1), SPI)
        self.assertEqual(prop(node(self.pristine, r"spmi_bus: spmi@c440000"), "interrupts"),
                         "<GIC_SPI %d IRQ_TYPE_LEVEL_HIGH>" % SPI)

    def test_without_the_patch_the_interrupt_goes_to_the_gic(self):
        spmi = node(self.pristine, r"spmi_bus: spmi@c440000")
        self.assertIsNone(prop(spmi, "interrupts-extended"))
        self.assertIsNone(prop(spmi, "interrupt-parent"))
        self.assertRegex(self.pristine, r"(?m)^\tinterrupt-parent = <&intc>;$")

    def test_the_excerpt_is_the_tags_lines(self):
        if not LINUX:
            self.skipTest("no Linux tree given")
        with open(os.path.join(LINUX, KERNEL_FILE)) as f:
            lines = f.readlines()
        want = "\n".join("".join(lines[a - 1:b]) for a, b in VENDORED_LINES)
        self.assertTrue(read(os.path.join(SRC, "sdm845.dtsi")).endswith("\n\n" + want))

    def test_the_arbiter_takes_its_interrupt_by_name_and_wakes_by_it(self):
        if not LINUX:
            self.skipTest("no Linux tree given")
        arb = read(os.path.join(LINUX, ARBITER))
        self.assertRegex(arb, r'(?:platform_get_irq_byname\(pdev|of_irq_get_byname\(\w+), "periph_irq"\)')
        self.assertRegex(arb, r"irq_set_irq_wake\(\w+->irq, on\)")

    def test_the_6ts_device_tree_has_the_pdc_as_the_arbiters_parent(self):
        if not LINUX:
            self.skipTest("no Linux tree given")
        dtc = build_dtc(self.tmp)
        if dtc is None:
            self.skipTest("no flex, bison or cc to build the tree's dtc")
        patched, warned = board_blob(self.tmp, dtc, "board-patched", self.flashed + self.own)
        pristine, warned_before = board_blob(self.tmp, dtc, "board-pristine", self.flashed)
        pdc = phandle(patched, r"interrupt-controller@b220000")
        spmi = node(patched, r"spmi@c440000")
        self.assertEqual(prop(spmi, "interrupts-extended"), "<%s 0x01 0x04>" % pdc)
        self.assertIsNone(prop(spmi, "interrupts"))
        gic = phandle(pristine, r"interrupt-controller@17a00000")
        self.assertEqual(prop(pristine, "interrupt-parent"), "<%s>" % gic, "the root's parent is not the GIC")
        old = node(pristine, r"spmi@c440000")
        self.assertEqual(prop(old, "interrupts"), "<0x00 %s 0x04>" % hex(SPI))
        self.assertIsNone(prop(old, "interrupt-parent"))
        self.assertEqual(warned - warned_before, collections.Counter(), "dtc warns of more with the patch")


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        LINUX = sys.argv.pop(1)
    unittest.main()
