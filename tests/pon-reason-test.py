#!/usr/bin/env python3
"""Test the line linux-sdm845's qcom-pon logs of the PMIC's power-on,
warm reset and power-off reasons (its patches applied), without a phone.

At sdm845-7.1-rc1-r0 no driver reads PM8998's reason registers, so after a
reset without a shutdown kario's phone-lastboot could not tell the power
key held to its S2 reset, the SoC dropping PS_HOLD (its watchdog, the
firmware) and a power loss apart. The patch has qcom-pon read them once at
probe and log one "PON reasons:" line: the registers, then whether the
boot is warm and the names of the set bits, by Qualcomm's downstream
qpnp-power-on driver (the patch's message says which parts). Checked on a
model of the registers (tests/ponreason/harness.c probes the tag's
qcom-pon.c with the recipe's patches as the 6T's pon@800 node): the line
for the 6T's resets and power-ons, the gen1 layout, nothing for other
subtypes, a register that cannot be read, the probe otherwise as before
(the same reboot mode, nothing written). With a kario checkout: kario's
hal/lastboot tests read the lines this driver logs for the 6T. Without
the patch nothing is logged.

    pon-reason-test.py [kario checkout] [Linux tree at the recipe's tag]
"""
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "ponreason")
RECIPE_DIR = os.path.join(os.path.dirname(HERE), "meta-kario-sdm845", "recipes-kernel", "linux")
RECIPE = os.path.join(RECIPE_DIR, "linux-sdm845_7.1.bb")
# tests/ponreason/qcom-pon.c is the whole file at this tag.
VENDORED_TAG = "sdm845-7.1-rc1-r0"
VENDORED_REV = "85f1df2a4ec71d7a91dd95a7a49f889d1595ffa8"
KERNEL_FILE = "drivers/power/reset/qcom-pon.c"
CC = os.environ.get("CC", "cc")
KARIO, TREE = None, None

DEVICE = "qcom-pon c440000.spmi:pmic@0:pon@800: "
GEN2 = "subtype=0x04 pon_reason1=0x%02x warm_reset_reason1=0x%02x off_reason=0x%02x poff_reason1=0x%02x " \
       "fault_reason1=0x%02x fault_reason2=0x%02x s3_reset_reason=0x%02x"
GEN2_READS = "805 8c0 8c2 8c7 8c5 8c8 8c9 8ca"
# The 6T (PM8998's PON, a gen2 primary): the registers as each way of
# ending a boot would leave them by downstream's map (not read on a
# phone), and the line.
SIXT = {
    "the power key held (S2, a hard reset)": (
        ["8c0=01", "8c7=80", "8c5=80"],
        GEN2 % (0x01, 0, 0x80, 0x80, 0, 0, 0) + " (cold; on: hard-reset; off: kpdpwr)"),
    "the SoC dropped PS_HOLD (a hard reset)": (
        ["8c0=01", "8c7=80", "8c5=02"],
        GEN2 % (0x01, 0, 0x80, 0x02, 0, 0, 0) + " (cold; on: hard-reset; off: ps-hold)"),
    "a warm reset": (
        ["8c0=01", "8c2=02", "8c7=80", "8c5=80"],
        GEN2 % (0x01, 0x02, 0x80, 0x80, 0, 0, 0) + " (warm; on: hard-reset; off: kpdpwr)"),
    "under-voltage, then the power key": (
        ["8c0=80", "8c7=40", "8c8=40"],
        GEN2 % (0x80, 0, 0x40, 0, 0x40, 0, 0) + " (cold; on: kpd; off: uvlo)"),
    "a sudden momentary power loss": (
        ["8c0=02"],
        GEN2 % (0x02, 0, 0, 0, 0, 0, 0) + " (cold; on: smpl; off: none)"),
    "the keys held to the S3 reset": (
        ["8c0=01", "8c7=20", "8ca=80"],
        GEN2 % (0x01, 0, 0x20, 0, 0, 0, 0x80) + " (cold; on: hard-reset; off: s3-kpdpwr-andor-resin)"),
}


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


def build(tmp, name, patches):
    """Builds harness.c with tests/ponreason/qcom-pon.c, patched with patches; returns the program."""
    tree = os.path.join(tmp, name)
    src = os.path.join(tree, KERNEL_FILE)
    os.makedirs(os.path.dirname(src))
    shutil.copy(os.path.join(SRC, "qcom-pon.c"), src)
    for p in patches:
        with open(os.path.join(RECIPE_DIR, "files", p)) as f:
            subprocess.run(["patch", "-p1", "--quiet", "--forward", "--no-backup-if-mismatch", "-d", tree],
                           stdin=f, check=True)
    inc = os.path.join(tmp, name + "-include")
    with open(src) as f:
        for h in re.findall(r"^#include <(linux/[\w-]+\.h)>", f.read(), re.M):
            if h != "linux/errno.h":
                os.makedirs(os.path.dirname(os.path.join(inc, h)), exist_ok=True)
                open(os.path.join(inc, h), "w").close()
    prog = os.path.join(tmp, name + "-harness")
    subprocess.run(shlex.split(CC) + ["-std=gnu11", "-O2", "-Wall", "-Wextra", "-Wno-unused-parameter", "-Werror",
                                      "-I", inc, "-I", SRC, "-include", os.path.join(SRC, "fake-kernel.h"),
                                      '-DQCOM_PON_C="%s"' % src, "-o", prog, os.path.join(SRC, "harness.c")],
                   check=True)
    return prog


def probe(prog, compatible, *regs):
    """The lines the probe logged (level, text) and its summary line."""
    out = subprocess.run([prog, compatible, *regs], capture_output=True, text=True, timeout=30)
    if out.returncode != 0:
        raise AssertionError("harness exited %d: %s" % (out.returncode, out.stderr.strip()))
    lines = out.stdout.splitlines()
    return [tuple(l.split(" ", 1)) for l in lines[:-1]], lines[-1]


class PonReasons(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(RECIPE) as f:
            cls.recipe = f.read()
        cls.tmp = tempfile.mkdtemp(prefix="pon-reason-test.")
        cls.patched = build(cls.tmp, "patched", recipe_patches(cls.recipe, KERNEL_FILE))
        cls.pristine = build(cls.tmp, "pristine", [])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def test_vendored_source_is_the_recipes(self):
        self.assertEqual(recipe_var(self.recipe, "SDM845_TAG"), VENDORED_TAG,
                         "the recipe builds another tag: copy its qcom-pon.c into tests/ponreason/")
        self.assertEqual(recipe_var(self.recipe, "SRCREV_machine"), VENDORED_REV)
        if not TREE:
            self.skipTest("no Linux tree given")
        with open(os.path.join(TREE, KERNEL_FILE), "rb") as a, open(os.path.join(SRC, "qcom-pon.c"), "rb") as b:
            self.assertEqual(a.read(), b.read(), "tests/ponreason/qcom-pon.c is not the tree's")

    def test_a_patch_changes_qcom_pon_c(self):
        self.assertTrue(recipe_patches(self.recipe, KERNEL_FILE), "no patch of the recipe changes " + KERNEL_FILE)

    def test_the_6t_reasons_in_one_line(self):
        for name, (regs, line) in SIXT.items():
            with self.subTest(name):
                logged, done = probe(self.patched, "qcom,pm8998-pon", "805=04", *regs)
                self.assertEqual(logged, [("info", DEVICE + "PON reasons: " + line)])
                self.assertEqual(done, "probe 0; reboot mode 1; writes 0; read " + GEN2_READS)

    def test_every_bit_named_where_downstream_names_it(self):
        logged, _ = probe(self.patched, "qcom,pm8998-pon", "805=04", "8c0=ff", "8c2=ff", "8c7=e0", "8c5=ff",
                          "8c8=ff", "8c9=ff", "8ca=ff")
        self.assertEqual(logged, [("info", DEVICE + "PON reasons: " + GEN2 % (0xff, 0xff, 0xe0, 0xff, 0xff, 0xff, 0xff) +
                                   " (warm; on: hard-reset,smpl,rtc,dc,usb,pon1,cbl,kpd; off: soft,ps-hold,pmic-wd,"
                                   "gp1,gp2,kpdpwr-and-resin,resin,kpdpwr,gp-fault0,gp-fault1,gp-fault2,gp-fault3,"
                                   "mbg-fault,ovlo,uvlo,avdd-rb,fault-n,pbs-watchdog,pbs-nack,restart-pon,otst3,"
                                   "s3-fault-n,s3-pbs-watchdog,s3-pbs-nack,s3-kpdpwr-andor-resin)")])

    def test_gen2_names_only_the_reasons_off_reason_points_to(self):
        logged, _ = probe(self.patched, "qcom,pm8998-pon", "805=04", "8c0=01", "8c7=80", "8c5=02", "8c8=40", "8ca=80")
        self.assertEqual(logged, [("info", DEVICE + "PON reasons: " + GEN2 % (0x01, 0, 0x80, 0x02, 0x40, 0, 0x80) +
                                   " (cold; on: hard-reset; off: ps-hold)")])

    def test_gen1_layout(self):
        logged, done = probe(self.patched, "qcom,pm8941-pon", "805=01", "808=80", "80b=10", "80d=20")
        self.assertEqual(logged, [("info", DEVICE + "PON reasons: subtype=0x01 pon_reason1=0x80 warm_reset_reason1=0x00 "
                                   "warm_reset_reason2=0x10 poff_reason1=0x00 poff_reason2=0x20 (warm; on: kpd; off: uvlo)")])
        self.assertEqual(done, "probe 0; reboot mode -1; writes 0; read 805 808 80a 80b 80c 80d")
        logged, _ = probe(self.patched, "qcom,pm8916-pon", "805=03", "808=01", "80c=02")
        self.assertEqual(logged, [("info", DEVICE + "PON reasons: subtype=0x03 pon_reason1=0x01 warm_reset_reason1=0x00 "
                                   "warm_reset_reason2=0x00 poff_reason1=0x02 poff_reason2=0x00 (cold; on: hard-reset; off: ps-hold)")])

    def test_other_subtypes_log_nothing(self):
        for subtype in ("00", "08", "09"):
            with self.subTest(subtype):
                logged, done = probe(self.patched, "qcom,pmk8350-pon", "805=" + subtype, "8c0=01")
                self.assertEqual(logged, [])
                self.assertEqual(done, "probe 0; reboot mode 1; writes 0; read 805")

    def test_a_register_that_cannot_be_read(self):
        for reg, reads in (("805", "805"), ("8c2", "805 8c0 8c2"), ("8ca", GEN2_READS)):
            with self.subTest(reg):
                logged, done = probe(self.patched, "qcom,pm8998-pon", "805=04", "8c0=01", "--fail=" + reg)
                self.assertEqual(logged, [("warn", DEVICE + "PON reasons: not read: -5")])
                self.assertEqual(done, "probe 0; reboot mode 1; writes 0; read " + reads)

    def test_the_probe_otherwise_as_before(self):
        for compatible, shift in (("qcom,pm8916-pon", 2), ("qcom,pm8941-pon", -1), ("qcom,pms405-pon", 2),
                                  ("qcom,pm8998-pon", 1), ("qcom,pmk8350-pon", 1)):
            with self.subTest(compatible):
                _, before = probe(self.pristine, compatible, "805=04")
                _, after = probe(self.patched, compatible, "805=04")
                self.assertEqual(before, "probe 0; reboot mode %d; writes 0; read " % shift)
                self.assertTrue(after.startswith("probe 0; reboot mode %d; writes 0; read 805" % shift), after)

    def test_without_the_patches_nothing_is_logged(self):
        for regs, _ in SIXT.values():
            self.assertEqual(probe(self.pristine, "qcom,pm8998-pon", "805=04", *regs)[0], [])

    def test_kario_reads_these_lines(self):
        if not KARIO:
            self.skipTest("no kario checkout given")
        path = os.path.join(KARIO, "hal", "lastboot", "pon_test.go")
        self.assertTrue(os.path.exists(path), "kario's hal/lastboot does not read the PON reasons (no pon_test.go)")
        with open(path) as f:
            text = f.read()
        for name, (_, line) in SIXT.items():
            with self.subTest(name):
                self.assertIn(DEVICE + "PON reasons: " + line, text, "kario's hal/lastboot tests lack the line")


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    sys.argv[1:] = [a for a in sys.argv[1:] if a.startswith("-")]
    KARIO = args[0] if len(args) > 0 else None
    TREE = args[1] if len(args) > 1 else None
    unittest.main()
