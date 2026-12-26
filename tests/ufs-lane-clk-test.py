#!/usr/bin/env python3
"""Test the UFS clock fix, upstream f07317a8d57f, in the 6T's kernel,
linux-sdm845 (and so in both test kernels, which require it), and in the
QCM6490 phones' kernel, without a phone.

Report 018 (the OnePlus 6T, 35.7 hours up): the crystal, bi_tcxo, had been
enabled 1774 times more than disabled, every UFS clock about 1766 times,
and the SoC never reached AOSS sleep (kario's 39-oneplus-6t.md §16.16).
At the recipe's tag ufs-qcom takes all nine of the UFS host's clocks as
its lane clocks, ref_clk (bi_tcxo) among them, and enables them all in
ufs_qcom_enable_lane_clks(), which nothing keeps from running twice: each
runtime or system resume runs it from setup_clocks(on) while the link is
in hibern8 and again from ufs_qcom_resume(), and suspend disables them
once. Upstream f07317a8d57f (v7.4-rc1) has it enable only the three lane
clocks, and not twice. Report 019's third night, on the sleep test kernel
that then carried it: bi_tcxo 5 at the last suspend, where the two nights
before had 654 and 607, and no leak line.

The QCM6490 phones' kernel (machine kario-qcm6490) is oe-core's
linux-yocto 6.18.54, qemuarm64's branch and commit, whose ufs-qcom has
the same functions: sc7280.dtsi gives the UFS host eight clocks, ref_clk
RPMh's crystal among them, and without the fix the module never reaches
AOSS sleep (kario's 28-battery.md §13.2). The machine's append applies
the commit as 0011.

Checked: the recipes (the flashed kernel applies 0007, its only patch of
ufs-qcom, and the kernels requiring it none of ufs-qcom, so 0007 once
there too; the sleep test kernel is linux-sdm845 with 0006, 0008 and 0009
under names of its own, beside the ALC test kernel's, and nothing installs
it; the flashed kernel has none of those three; the QCM6490 append applies
0011 for its machine only, on qemuarm64's branch and commit, and no other
patch of the layer changes ufs-qcom); both
patches are upstream's, 0011 on 6.18.54's files with the 6T's 0007's
changes; and each kernel's excerpts (tests/ufslaneclk/ the 6T tag's
code with the recipe's patches of it, tests/ufslaneclk/linux-yocto-6.18/
6.18.54's with the append's) on clocks counting their enables, the
SoC's UFS clocks, through the core's calls for a probe, clock gating,
runtime suspend and resume and a host reset: with the patch every count
is 0 whenever UFS's clocks are off, after any number of cycles; without
it each resume and each reset leaves every one of them one higher. The
QCM6490 carriers' trees change none of the UFS host's clocks. Given a
kario checkout: its kernel tree pin (tools/kernel-src.py) is the commit
of the excerpts, linux-yocto_6.18.bb's at the openembedded-core of
yocto/kas/phone-qemuarm64.yml, which phone-qcm6490.yml takes. Given a
Linux tree at the 6T's tag or at 6.18.54 (told apart by its version):
the excerpts are its lines, the core and ufs-qcom call as the harness
does, and the SoC's UFS node has the clocks the harness takes, ref_clk
being RPMh's crystal, which no board changes.

    ufs-lane-clk-test.py [<kario checkout>] [<linux tree>...]
"""
import glob
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(HERE, "ufslaneclk")
LAYER = os.path.join(ROOT, "meta-kario-sdm845")
RECIPE_DIR = os.path.join(LAYER, "recipes-kernel", "linux")
RECIPE = os.path.join(RECIPE_DIR, "linux-sdm845_7.1.bb")
TEST_RECIPE = os.path.join(RECIPE_DIR, "linux-sdm845-sleeptest_7.1.bb")
ALC_RECIPE = os.path.join(RECIPE_DIR, "linux-sdm845-alctest_7.1.bb")
MACHINE = os.path.join(LAYER, "conf", "machine", "oneplus-fajita.conf")
UFS_C = "drivers/ufs/host/ufs-qcom.c"
UFS_H = "drivers/ufs/host/ufs-qcom.h"
UFSHCD_C = "drivers/ufs/core/ufshcd.c"
# The sleep test kernel's own, over linux-sdm845's.
PATCHES = {
    "0006-interconnect-qcom-bcm-voter-Clear-the-ALC-vote-left-by-the-bootloader.patch":
        ["drivers/interconnect/qcom/bcm-voter.c"],
    "0008-soc-qcom-rpmh-keep-waiting-after-a-TX-done-timeout.patch": ["drivers/soc/qcom/rpmh.c"],
    "0009-arm64-dts-qcom-sdm845-route-the-SPMI-arbiter-interrupt-through-the-PDC.patch":
        ["arch/arm64/boot/dts/qcom/sdm845.dtsi"],
}
UFS_PATCH = "0007-scsi-ufs-ufs-qcom-Enable-only-lane-clocks-in-lane-clock-APIs.patch"
# tests/ufslaneclk/'s excerpts: these lines of these files at this tag.
VENDORED_TAG = "sdm845-7.1-rc1-r0"
VENDORED_REV = "85f1df2a4ec71d7a91dd95a7a49f889d1595ffa8"
EXCERPTS = {
    "ufs-qcom.c": (UFS_C, [(345, 383), (741, 812), (1402, 1479)]),
    "ufs-qcom.h": (UFS_H, [(318, 353), (370, 372)]),
    "ufshcd.c": (UFSHCD_C, [(9672, 9738)]),
}
CLOCKS = ["core_clk", "bus_aggr_clk", "iface_clk", "core_clk_unipro", "ref_clk",
          "tx_lane0_sync_clk", "rx_lane0_sync_clk", "rx_lane1_sync_clk", "ice_core_clk"]
LANES = ["tx_lane0_sync_clk", "rx_lane0_sync_clk", "rx_lane1_sync_clk"]

QCM_LAYER = os.path.join(ROOT, "meta-kario-qcm6490")
QCM_KERNEL = os.path.join(QCM_LAYER, "recipes-kernel", "linux")
QCM_APPEND = os.path.join(QCM_KERNEL, "linux-yocto_%.bbappend")
QCM_MACHINE = os.path.join(QCM_LAYER, "conf", "machine", "kario-qcm6490.conf")
QCM_PATCH = "0011-scsi-ufs-ufs-qcom-Enable-only-lane-clocks-in-lane-clock-APIs.patch"
QCM_SRC = os.path.join(SRC, "linux-yocto-6.18")
# tests/ufslaneclk/linux-yocto-6.18/'s excerpts: these lines of these files
# at the commit oe-core's linux-yocto_6.18.bb builds qemuarm64 from, at the
# openembedded-core kario's yocto/kas/phone-qemuarm64.yml pins.
QCM_VERSION = "6.18.54"
QCM_RECIPE = "meta/recipes-kernel/linux/linux-yocto_6.18.bb"
QCM_REV = "8372c22a7d24c8fa15b62e13c1b5524a94caf9dc"
QCM_EXCERPTS = {
    "ufs-qcom.c": (UFS_C, [(344, 382), (719, 790), (1172, 1249)]),
    "ufs-qcom.h": (UFS_H, [(278, 311), (327, 329)]),
    "ufshcd.c": (UFSHCD_C, [(9341, 9407)]),
}
# 0011's index lines: the files at QCM_REV and as the patch leaves them.
QCM_INDEX = {UFS_C: "eba0e6617..68dc5a3a3", UFS_H: "380d02333..bad2dd769"}
# sc7280.dtsi's ufs_mem_hc: no ice_core_clk (ICE is a node of its own).
QCM_CLOCKS = CLOCKS[:-1]
CYCLES = 100
CC = os.environ.get("CC", "cc")
KARIO = None
# The Linux trees given, by kernel: "7.1" the 6T's tag, "6.18" linux-yocto.
LINUX = {}


def read(path):
    with open(path) as f:
        return f.read()


def recipe_var(text, name):
    m = re.search(r'^%s = "([^"]*)"' % re.escape(name), text, re.M)
    return m.group(1) if m else None


def recipe_patches(text):
    return re.findall(r'file://([^\s";]+\.patch)', text)


def changed(patch, d=RECIPE_DIR):
    return re.findall(r"(?m)^\+\+\+ b/(\S+)$", read(os.path.join(d, "files", patch)))


def patches_of(patches, paths, d=RECIPE_DIR):
    """Those of patches that change one of paths."""
    return [p for p in patches if set(changed(p, d)) & set(paths)]


def changes(patch, d):
    """A patch's removed and added lines, in order."""
    return [l for l in read(os.path.join(d, "files", patch)).splitlines()
            if l.startswith(("+", "-")) and not l.startswith(("+++", "---"))]


def build(tmp, name, patches, src=SRC, excerpts=EXCERPTS, d=RECIPE_DIR):
    """Builds harness.c with src's excerpts, patched with d's patches;
    returns the program."""
    tree = os.path.join(tmp, name)
    for f, (path, _) in excerpts.items():
        os.makedirs(os.path.dirname(os.path.join(tree, path)), exist_ok=True)
        shutil.copy(os.path.join(src, f), os.path.join(tree, path))
    for p in patches:
        with open(os.path.join(d, "files", p)) as f:
            subprocess.run(["patch", "-p1", "--quiet", "--forward", "--no-backup-if-mismatch", "-d", tree],
                           stdin=f, check=True)
    prog = os.path.join(tmp, name + "-harness")
    subprocess.run(shlex.split(CC) + ["-std=gnu11", "-O2", "-Wall", "-Wextra", "-Wno-unused-parameter",
                                      "-Wno-sign-compare", "-Werror", "-I", SRC,
                                      '-DUFS_QCOM_C="%s"' % os.path.join(tree, UFS_C),
                                      '-DUFS_QCOM_H="%s"' % os.path.join(tree, UFS_H),
                                      '-DUFSHCD_C="%s"' % os.path.join(tree, UFSHCD_C),
                                      "-o", prog, os.path.join(SRC, "harness.c")], check=True)
    return prog


def run(prog, *steps):
    """[(step, {clock: enable count}, [what was logged])]"""
    out = subprocess.run([prog, *steps], capture_output=True, text=True, timeout=30)
    if out.returncode != 0:
        raise AssertionError("harness exited %d: %s" % (out.returncode, out.stderr.strip()))
    lines = []
    for line in out.stdout.splitlines():
        step, rest = line.split(": ", 1)
        parts = rest.split("; ")
        counts = {c: int(n) for c, n in (kv.rsplit(" ", 1) for kv in parts[0].split(", "))}
        lines.append((step, counts, parts[1:]))
    return lines


def function(text, head):
    """The function whose definition starts with head, to its closing brace."""
    start = re.search(r"(?m)^%s[^;{]*\{" % re.escape(head), text).start()
    return text[start:text.index("\n}\n", start) + 3]


def callers(text, call):
    """The names of the functions in text that contain call."""
    out = set()
    for m in re.finditer(re.escape(call), text):
        prev = text.rfind("\n}\n", 0, m.start())
        out.add(re.search(r"(?m)^\w[\w\s*]*?\b(\w+)\(", text[prev + 1:m.start()]).group(1))
    return out


def ufs_node(dtsi):
    """The UFS host's node in a SoC's tree."""
    start = dtsi.index("ufs_mem_hc: ufshc@1d84000 {")
    return dtsi[start:dtsi.index("\n\t\t};\n", start)]


def board_ufs_blocks(text):
    """A board tree's &ufs_mem_hc blocks."""
    return [text[m.end():text.index("\n};\n", m.end())] for m in re.finditer(r"(?m)^&ufs_mem_hc \{\n", text)]


def kernel_version(tree):
    """A Linux tree's VERSION.PATCHLEVEL and SUBLEVEL."""
    v = dict(re.findall(r"(?m)^(VERSION|PATCHLEVEL|SUBLEVEL) = (\d+)$", read(os.path.join(tree, "Makefile"))))
    return "%s.%s" % (v["VERSION"], v["PATCHLEVEL"]), v["SUBLEVEL"]


class Recipes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.recipe = read(RECIPE)
        cls.test_recipe = read(TEST_RECIPE)

    def test_vendored_source_is_the_recipes(self):
        self.assertEqual(recipe_var(self.recipe, "SDM845_TAG"), VENDORED_TAG,
                         "the recipe builds another tag: copy its lines into tests/ufslaneclk/")
        self.assertEqual(recipe_var(self.recipe, "SRCREV_machine"), VENDORED_REV)

    def test_the_flashed_kernel_has_the_fix(self):
        self.assertEqual(patches_of(recipe_patches(self.recipe), [UFS_C, UFS_H]), [UFS_PATCH])
        self.assertEqual(changed(UFS_PATCH), [UFS_C, UFS_H])

    def test_the_flashed_kernel_has_none_of_the_sleep_tests_patches(self):
        flashed = recipe_patches(self.recipe)
        self.assertEqual([p for p in PATCHES if p in flashed], [])

    # A kernel requiring linux-sdm845 that named 0007 again would apply it twice.
    def test_the_kernels_requiring_it_take_the_fix_from_it_alone(self):
        users = [p for p in sorted(glob.glob(os.path.join(RECIPE_DIR, "*.bb")))
                 if re.search(r"(?m)^require linux-sdm845_7\.1\.bb$", read(p))]
        self.assertLessEqual({TEST_RECIPE, ALC_RECIPE}, set(users))
        for p in users:
            self.assertEqual(patches_of(recipe_patches(read(p)), [UFS_C, UFS_H]), [], p)

    def test_the_machine_kernel_is_linux_sdm845(self):
        self.assertEqual(recipe_var(read(MACHINE), "PREFERRED_PROVIDER_virtual/kernel"), "linux-sdm845")

    def test_the_sleep_test_kernel_is_linux_sdm845_and_three_patches(self):
        text = self.test_recipe
        self.assertRegex(text, r"(?m)^require linux-sdm845_7\.1\.bb$")
        self.assertEqual(set(re.findall(r"(?m)^SRC_URI\S*\s*\S*=", text)), {"SRC_URI +="})
        self.assertEqual(recipe_patches(text), list(PATCHES))
        for p, paths in PATCHES.items():
            self.assertEqual(changed(p), paths, p)

    def test_it_has_names_of_its_own(self):
        text = self.test_recipe
        self.assertEqual(recipe_var(text, "KERNEL_PACKAGE_NAME"), "kernel-sleeptest")
        self.assertEqual(recipe_var(text, "PHONE_BOOTIMG_NAME"), "boot-${MACHINE}-sleeptest.img")
        self.assertRegex(text, r'(?m)^PHONE_BOOTIMG_CMDLINE:append = " kario\.sleeptest=1"$')
        self.assertEqual(re.findall(r"(?m)^(?:PROVIDES|RPROVIDES|PREFERRED_|KERNEL_IMAGETYPE)\S*.*$", text),
                         ['PROVIDES:remove = "virtual/kernel"'])
        alc = read(ALC_RECIPE)
        for var in ("KERNEL_PACKAGE_NAME", "PHONE_BOOTIMG_NAME"):
            self.assertNotEqual(recipe_var(text, var), recipe_var(alc, var), var + " is the ALC test kernel's")

    def test_nothing_installs_it(self):
        users = []
        for path in glob.glob(os.path.join(ROOT, "meta-*", "**", "*"), recursive=True):
            if path == TEST_RECIPE or not path.endswith((".bb", ".bbappend", ".bbclass", ".inc", ".conf")):
                continue
            text = read(path)
            if "linux-sdm845-sleeptest" in text or "kernel-sleeptest" in text:
                users.append(os.path.relpath(path, ROOT))
        self.assertEqual(users, [])


class Qcm6490Recipes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.append = read(QCM_APPEND)

    def test_the_machine_applies_it(self):
        self.assertEqual(re.findall(r"(?m)^SRC_URI\S*.*%s.*$" % re.escape(QCM_PATCH), self.append),
                         ['SRC_URI:append:kario-qcm6490 = " file://%s"' % QCM_PATCH])
        self.assertEqual(changed(QCM_PATCH, QCM_KERNEL), [UFS_C, UFS_H])

    def test_no_other_patch_of_the_layer_changes_ufs_qcom(self):
        self.assertEqual(patches_of(recipe_patches(self.append), [UFS_C, UFS_H], QCM_KERNEL), [QCM_PATCH])

    # QEMU's image builds the same linux-yocto without this append's lines.
    def test_for_the_machine_alone(self):
        self.assertEqual(set(re.findall(r"(?m)^SRC_URI(\S*) =", self.append)), {":append:kario-qcm6490"})

    # The excerpts' commit is the one the machine builds while the append
    # takes qemuarm64's branch and commit and sets no version of its own.
    def test_the_kernel_is_qemuarm64s_linux_yocto(self):
        self.assertEqual(recipe_var(read(QCM_MACHINE), "PREFERRED_PROVIDER_virtual/kernel"), "linux-yocto")
        self.assertEqual(recipe_var(self.append, "KMACHINE:kario-qcm6490"), "qemuarm64")
        self.assertEqual(recipe_var(self.append, "KBRANCH:kario-qcm6490"), "${KBRANCH:qemuarm64}")
        self.assertEqual(recipe_var(self.append, "SRCREV_machine:kario-qcm6490"), "${SRCREV_machine:qemuarm64}")
        self.assertEqual(re.findall(r"(?m)^(?:SRCREV|LINUX_VERSION|PV|KBRANCH|PREFERRED_VERSION)\S*", self.append),
                         ["KBRANCH:kario-qcm6490", "SRCREV_machine:kario-qcm6490"])

    def test_no_other_layer_takes_it(self):
        users = []
        for path in glob.glob(os.path.join(ROOT, "meta-*", "**", "*"), recursive=True):
            if os.path.isfile(path) and not path.startswith(QCM_LAYER + os.sep):
                with open(path, "rb") as f:
                    if QCM_PATCH.encode() in f.read():
                        users.append(os.path.relpath(path, ROOT))
        self.assertEqual(users, [])


class UpstreamCommit:
    """The checks of a backport of f07317a8d57f: patch, its file in d."""

    def check_upstream(self, d, patch):
        text = read(os.path.join(d, "files", patch))
        head = text.split("\n---\n")[0]
        self.assertTrue(text.startswith("From f07317a8d57f382ec505597816271dd72ffa20c7 "))
        self.assertIn("\nFrom: Nitin Rawat <nitin.rawat@oss.qualcomm.com>\n", head)
        self.assertIn("\nSubject: [PATCH] scsi: ufs: ufs-qcom: Enable only lane clocks in lane clock\n APIs\n",
                      head)
        self.assertIn("\nReviewed-by: Manivannan Sadhasivam <manivannan.sadhasivam@oss.qualcomm.com>\n", head)
        self.assertIn("\nSigned-off-by: Martin K. Petersen (Oracle) <mkp@kernel.org>\n", head)
        self.assertTrue(head.endswith(
            "\nUpstream-Status: Backport [v7.4-rc1: f07317a8d57f382ec505597816271dd72ffa20c7]"))
        return text


class Patch(UpstreamCommit, unittest.TestCase):
    def test_it_is_upstreams_f07317a8d57f(self):
        self.check_upstream(RECIPE_DIR, UFS_PATCH)


class Qcm6490Patch(UpstreamCommit, unittest.TestCase):
    def test_it_is_upstreams_f07317a8d57f(self):
        text = self.check_upstream(QCM_KERNEL, QCM_PATCH)
        self.assertRegex(text, r"(?m)^\[ Kario: on linux-yocto 6\.18\.54 ")
        self.assertNotRegex(text, r"[\u4e00-\u9fff]")

    def test_on_6_18_54s_files(self):
        text = read(os.path.join(QCM_KERNEL, "files", QCM_PATCH))
        self.assertEqual(re.findall(r"(?m)^diff --git a/(\S+) b/\S+\nindex (\S+) 100644$", text),
                         list(QCM_INDEX.items()))

    # Both are the commit's hunks, each at its kernel's lines.
    def test_its_changes_are_the_6ts(self):
        self.assertEqual(changes(QCM_PATCH, QCM_KERNEL), changes(UFS_PATCH, RECIPE_DIR))


class LaneClockCases:
    """The cases of a kernel: clocks, the UFS node's clock-names; patched
    and pristine, its harness with and without the patches."""
    clocks = CLOCKS

    @classmethod
    def counts(cls):
        off = {c: 0 for c in cls.clocks}
        # The core holds each of its clocks once while on, ufs-qcom the lane clocks once more.
        on = {c: 2 if c in LANES else 1 for c in cls.clocks}
        return off, on

    def steps(self, prog, *steps):
        return run(prog, "--clocks", ",".join(self.clocks), *steps)

    def assertClean(self, lines):
        self.assertEqual([(s, logs) for s, _, logs in lines if logs], [], "logged")

    def test_after_probe_the_core_holds_its_clocks_and_ufs_qcom_the_lane_clocks(self):
        _, on = self.counts()
        self.assertEqual(self.steps(self.patched, "probe"), [("probe", on, [])])

    def test_runtime_cycles_leave_every_count_at_0_while_off(self):
        off, on = self.counts()
        lines = self.steps(self.patched, "probe", *["suspend", "resume"] * CYCLES, "suspend")
        self.assertClean(lines)
        self.assertEqual([c for s, c, _ in lines if s == "resume"], [on] * CYCLES)
        self.assertEqual([c for s, c, _ in lines if s == "suspend"], [off] * (CYCLES + 1))

    def test_clock_gating_leaves_every_count_at_0_while_gated(self):
        off, on = self.counts()
        lines = self.steps(self.patched, "probe", *["gate", "ungate"] * CYCLES, "gate")
        self.assertClean(lines)
        self.assertEqual([c for s, c, _ in lines if s == "ungate"], [on] * CYCLES)
        self.assertEqual([c for s, c, _ in lines if s == "gate"], [off] * (CYCLES + 1))

    def test_gating_suspend_and_resets_mixed(self):
        off, _ = self.counts()
        cycle = ["gate", "suspend", "resume", "reset", "gate", "ungate", "reset", "suspend", "resume"]
        lines = self.steps(self.patched, "probe", *cycle * CYCLES, "gate")
        self.assertClean(lines)
        self.assertEqual(lines[-1][1], off)

    def test_a_host_reset_leaves_the_counts(self):
        off, on = self.counts()
        lines = self.steps(self.patched, "probe", "reset", "reset", "suspend")
        self.assertEqual([c for _, c, _ in lines], [on, on, on, off])
        self.assertClean(lines)

    def test_a_failing_lane_clock_is_undone(self):
        off, on = self.counts()
        lines = self.steps(self.patched, "probe", "suspend", "lane-fail", "resume", "suspend")
        self.assertEqual(lines[2], ("lane-fail", off, ["ufs_qcom_enable_lane_clks returned -5"]))
        self.assertEqual(lines[3][1:], (on, []))
        self.assertEqual(lines[4][1:], (off, []))

    def test_one_lane_takes_no_rx_lane1_clock(self):
        off, on = self.counts()
        lines = self.steps(self.patched, "--lanes", "1", "probe", "suspend", "resume", "suspend")
        self.assertEqual(lines[0][1], dict(on, rx_lane1_sync_clk=1))
        self.assertEqual(lines[-1][1], off)
        self.assertClean(lines)

    def test_without_the_patch_each_resume_leaves_every_clock_one_higher(self):
        lines = self.steps(self.pristine, "probe", *["suspend", "resume"] * CYCLES, "suspend")
        self.assertEqual(lines[0][1], {c: 2 for c in self.clocks})
        resumes = [c for s, c, _ in lines if s == "resume"]
        self.assertEqual(resumes, [{c: 2 + k for c in self.clocks} for k in range(1, CYCLES + 1)])
        self.assertEqual(lines[-1][1], {c: CYCLES for c in self.clocks})

    def test_without_the_patch_gating_alone_leaks_nothing(self):
        off, _ = self.counts()
        lines = self.steps(self.pristine, "probe", *["gate", "ungate"] * CYCLES, "gate")
        self.assertEqual(lines[-1][1], off)

    def test_without_the_patch_a_host_reset_leaves_every_clock_one_higher(self):
        lines = self.steps(self.pristine, "probe", "reset", "suspend")
        self.assertEqual(lines[-1][1], {c: 1 for c in self.clocks})


class LaneClocks(LaneClockCases, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="ufs-lane-clk-test.")
        cls.addClassCleanup(shutil.rmtree, cls.tmp)
        cls.patched = build(cls.tmp, "patched", patches_of(recipe_patches(read(RECIPE)), [UFS_C, UFS_H]))
        cls.pristine = build(cls.tmp, "pristine", [])


class Qcm6490LaneClocks(LaneClockCases, unittest.TestCase):
    clocks = QCM_CLOCKS

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="ufs-lane-clk-test.")
        cls.addClassCleanup(shutil.rmtree, cls.tmp)
        patches = patches_of(recipe_patches(read(QCM_APPEND)), [UFS_C, UFS_H], QCM_KERNEL)
        cls.patched = build(cls.tmp, "patched", patches, QCM_SRC, QCM_EXCERPTS, QCM_KERNEL)
        cls.pristine = build(cls.tmp, "pristine", [], QCM_SRC, QCM_EXCERPTS, QCM_KERNEL)


# The carriers' trees (the patches' device trees) as on the Fairphone 5:
# sc7280.dtsi's clocks and lanes.
class Qcm6490Boards(unittest.TestCase):
    def test_no_carrier_tree_changes_the_ufs_hosts_clocks(self):
        blocks = 0
        for p in sorted(os.listdir(os.path.join(QCM_KERNEL, "files"))):
            if not p.endswith(".patch") or "-dts-" not in p:
                continue
            added = "".join(l[1:] + "\n" for l in changes(p, QCM_KERNEL) if l.startswith("+"))
            self.assertNotIn("ufshc@1d84000", added, p)
            for block in board_ufs_blocks(added):
                blocks += 1
                self.assertNotRegex(block, r"clock|lanes-per-direction", p + " changes the UFS clocks")
        self.assertGreater(blocks, 0, "no carrier tree enables UFS")


class Qcm6490Pin(unittest.TestCase):
    def setUp(self):
        if not KARIO:
            self.skipTest("no kario checkout")

    def test_karios_kernel_tree_is_the_excerpts_commit(self):
        ks = read(os.path.join(KARIO, "tools", "kernel-src.py"))
        self.assertEqual(recipe_var(ks, "COMMIT"), QCM_REV,
                         "kario's linux-yocto moved: copy its lines into tests/ufslaneclk/linux-yocto-6.18/")
        self.assertEqual(recipe_var(ks, "RECIPE"), QCM_RECIPE)
        kas = os.path.join(KARIO, "yocto", "kas")
        self.assertRegex(read(os.path.join(kas, "phone-qemuarm64.yml")),
                         r"(?m)^  openembedded-core:\n(?:    .*\n)*?    commit: %s$" % recipe_var(ks, "OE_CORE"))
        qcm = read(os.path.join(kas, "phone-qcm6490.yml"))
        self.assertRegex(qcm, r"(?m)^    - yocto/kas/phone-qemuarm64\.yml$")
        self.assertNotIn("openembedded-core", qcm)


class TreeCases:
    """Given a Linux tree at the kernel (kernel, LINUX's key): excerpts
    (src's) are its lines, and the code calls as the harness does."""

    def setUp(self):
        self.linux = LINUX.get(self.kernel)
        if not self.linux:
            self.skipTest("no Linux tree at %s given" % self.kernel)

    def source(self, path):
        return read(os.path.join(self.linux, path))

    def test_the_excerpts_are_the_trees_lines(self):
        for f, (path, ranges) in self.excerpts.items():
            with open(os.path.join(self.linux, path)) as src:
                lines = src.readlines()
            want = "\n".join("".join(lines[a - 1:b]) for a, b in ranges)
            self.assertTrue(read(os.path.join(self.src, f)).endswith("\n\n" + want), f + " is not the tree's lines")

    def test_ufs_qcom_calls_as_the_harness_does(self):
        text = self.source(UFS_C)
        init = function(text, "static int ufs_qcom_init(struct ufs_hba *hba)")
        order = [init.index(s) for s in ('if (!strcmp(clki->name, "core_clk_unipro"))',
                                         "err = ufs_qcom_init_lane_clks(host);",
                                         "ufs_qcom_setup_clocks(hba, true, POST_CHANGE);")]
        self.assertEqual(order, sorted(order))
        self.assertIn("clki->keep_link_active = true;", init)
        hce = function(text, "static int ufs_qcom_hce_enable_notify(")
        pre = hce[hce.index("case PRE_CHANGE:"):hce.index("case POST_CHANGE:")]
        self.assertIn("err = ufs_qcom_enable_lane_clks(host);", pre)
        self.assertEqual(callers(text, "ufs_qcom_enable_lane_clks(host)"),
                         {"ufs_qcom_hce_enable_notify", "ufs_qcom_resume", "ufs_qcom_setup_clocks"})
        # ufs_qcom_exit()'s is at removal, after the last count the harness prints.
        self.assertEqual(callers(text, "ufs_qcom_disable_lane_clks(host)"),
                         {"ufs_qcom_suspend", "ufs_qcom_setup_clocks", "ufs_qcom_exit"})

    def test_the_core_calls_as_the_harness_does(self):
        text = self.source(UFSHCD_C)

        def before(func, *calls):
            body = function(text, func)
            at = [body.index(c) for c in calls]
            self.assertEqual(at, sorted(at), func)

        before("static void ufshcd_gate_work(", "ufshcd_uic_hibern8_enter(hba);", "ufshcd_setup_clocks(hba, false);")
        before("static void ufshcd_ungate_work(", "ufshcd_setup_clocks(hba, true);", "ufshcd_uic_hibern8_exit(hba);")
        before("static int __ufshcd_wl_suspend(", "ufshcd_hold(hba);", "ufshcd_vops_suspend(hba, pm_op, PRE_CHANGE);",
               "ufshcd_link_state_transition(hba, req_link_state,", "ufshcd_vops_suspend(hba, pm_op, POST_CHANGE);")
        before("static int __ufshcd_wl_resume(", "ufshcd_vops_resume(hba, pm_op);", "ufshcd_uic_hibern8_exit(hba);")
        before("static int ufshcd_suspend(", "ufshcd_setup_clocks(hba, false);")
        before("static int ufshcd_resume(", "ufshcd_setup_clocks(hba, true);")
        before("static int ufshcd_hba_init(", "ufshcd_setup_clocks(hba, true);", "ufshcd_variant_hba_init(hba);")
        self.assertNotIn("ufshcd_setup_clocks", function(text, "static int ufshcd_host_reset_and_restore("))
        self.assertRegex(text, r"hba->rpm_lvl = ufs_get_desired_pm_lvl_for_dev_link_state\(\s*UFS_SLEEP_PWR_MODE,"
                               r"\s*UIC_LINK_HIBERN8_STATE\);")

    def check_ufs_node(self, dtsi, clocks):
        node = ufs_node(self.source(os.path.join("arch/arm64/boot/dts/qcom", dtsi)))
        names = re.search(r"clock-names\s*=\s*([^;]*);", node).group(1)
        self.assertEqual(re.findall(r'"([^"]+)"', names), clocks)
        refs = re.findall(r"<&(\w+) (\w+)>", re.search(r"\sclocks\s*=\s*([^;]*);", node).group(1))
        self.assertEqual(refs[clocks.index("ref_clk")], ("rpmhcc", "RPMH_CXO_CLK"))
        self.assertIn("lanes-per-direction = <2>;", node)

    def check_boards(self, *boards):
        for board in boards:
            for block in board_ufs_blocks(self.source(os.path.join("arch/arm64/boot/dts/qcom", board))):
                self.assertNotRegex(block, r"clock|lanes-per-direction", board + " changes the UFS clocks")


class Tree(TreeCases, unittest.TestCase):
    kernel = "7.1"
    src = SRC
    excerpts = EXCERPTS

    def test_the_6ts_ufs_node_has_the_nine_clocks(self):
        self.check_ufs_node("sdm845.dtsi", CLOCKS)
        self.check_boards("sdm845-oneplus-fajita.dts", "sdm845-oneplus-common.dtsi")


class Qcm6490Tree(TreeCases, unittest.TestCase):
    kernel = "6.18"
    src = QCM_SRC
    excerpts = QCM_EXCERPTS

    def test_it_is_6_18_54(self):
        self.assertEqual(".".join(kernel_version(self.linux)), QCM_VERSION)

    def test_sc7280s_ufs_node_has_the_eight_clocks(self):
        self.check_ufs_node("sc7280.dtsi", QCM_CLOCKS)
        self.check_boards("qcm6490-fairphone-fp5.dts")


if __name__ == "__main__":
    while len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        arg = sys.argv.pop(1)
        if os.path.isfile(os.path.join(arg, "tools", "kernel-src.py")):
            KARIO = os.path.abspath(arg)
        elif os.path.isfile(os.path.join(arg, "Makefile")) and kernel_version(arg)[0] in ("7.1", "6.18"):
            LINUX[kernel_version(arg)[0]] = arg
        else:
            sys.exit("%s: neither a kario checkout nor a Linux tree at 7.1 or 6.18" % arg)
    unittest.main()
