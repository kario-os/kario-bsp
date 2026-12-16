#!/usr/bin/env python3
"""Test the sleep test kernel, linux-sdm845-sleeptest, and its UFS clock
patch, without a phone.

Report 018 (the OnePlus 6T, 35.7 hours up): the crystal, bi_tcxo, had been
enabled 1774 times more than disabled, every UFS clock about 1766 times,
and the SoC never reached AOSS sleep (kario's 39-oneplus-6t.md §16.16).
At the recipe's tag ufs-qcom takes all nine of the UFS host's clocks as
its lane clocks, ref_clk (bi_tcxo) among them, and enables them all in
ufs_qcom_enable_lane_clks(), which nothing keeps from running twice: each
runtime or system resume runs it from setup_clocks(on) while the link is
in hibern8 and again from ufs_qcom_resume(), and suspend disables them
once. Upstream f07317a8d57f (v7.4-rc1) has it enable only the three lane
clocks, and not twice.

Checked: the recipes (the sleep test kernel is linux-sdm845 with patches
0006 to 0009 under names of its own, beside the ALC test kernel's, and
nothing installs it; the flashed kernel has none of 0007 to 0009); the
patch is upstream's; and tests/ufslaneclk/ (the tag's code with the
recipe's patches of it) on clocks counting their enables, through the
core's calls for a probe, clock gating, runtime suspend and resume and a
host reset: with the patch every count is 0 whenever UFS's clocks are
off, after any number of cycles; without it each resume and each reset
leaves all nine one higher. Given a Linux tree at the recipe's tag: the
excerpts are its lines, the core and ufs-qcom call as the harness does,
and the 6T's UFS node has the nine clocks, ref_clk being RPMh's crystal.

    ufs-lane-clk-test.py [<linux tree>]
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
PATCHES = {
    "0006-interconnect-qcom-bcm-voter-Clear-the-ALC-vote-left-by-the-bootloader.patch":
        ["drivers/interconnect/qcom/bcm-voter.c"],
    "0007-scsi-ufs-ufs-qcom-Enable-only-lane-clocks-in-lane-clock-APIs.patch": [UFS_C, UFS_H],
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
OFF = {c: 0 for c in CLOCKS}
# The core holds each of its clocks once while on, ufs-qcom the lane clocks once more.
ON = {c: 2 if c in LANES else 1 for c in CLOCKS}
CYCLES = 100
CC = os.environ.get("CC", "cc")
LINUX = None


def read(path):
    with open(path) as f:
        return f.read()


def recipe_var(text, name):
    m = re.search(r'^%s = "([^"]*)"' % re.escape(name), text, re.M)
    return m.group(1) if m else None


def recipe_patches(text):
    return re.findall(r'file://([^\s";]+\.patch)', text)


def changed(patch):
    return re.findall(r"(?m)^\+\+\+ b/(\S+)$", read(os.path.join(RECIPE_DIR, "files", patch)))


def patches_of(patches, paths):
    """Those of patches that change one of paths."""
    return [p for p in patches if set(changed(p)) & set(paths)]


def build(tmp, name, patches):
    """Builds harness.c with tests/ufslaneclk/'s excerpts, patched with
    patches; returns the program."""
    tree = os.path.join(tmp, name)
    for f, (path, _) in EXCERPTS.items():
        os.makedirs(os.path.dirname(os.path.join(tree, path)), exist_ok=True)
        shutil.copy(os.path.join(SRC, f), os.path.join(tree, path))
    for p in patches:
        with open(os.path.join(RECIPE_DIR, "files", p)) as f:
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


class Recipes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.recipe = read(RECIPE)
        cls.test_recipe = read(TEST_RECIPE)

    def test_vendored_source_is_the_recipes(self):
        self.assertEqual(recipe_var(self.recipe, "SDM845_TAG"), VENDORED_TAG,
                         "the recipe builds another tag: copy its lines into tests/ufslaneclk/")
        self.assertEqual(recipe_var(self.recipe, "SRCREV_machine"), VENDORED_REV)

    def test_the_flashed_kernel_has_none_of_the_sleep_tests_patches(self):
        flashed = recipe_patches(self.recipe)
        self.assertEqual([p for p in PATCHES if p in flashed], [])
        self.assertEqual(patches_of(flashed, [UFS_C, UFS_H]), [])

    def test_the_machine_kernel_is_linux_sdm845(self):
        self.assertEqual(recipe_var(read(MACHINE), "PREFERRED_PROVIDER_virtual/kernel"), "linux-sdm845")

    def test_the_sleep_test_kernel_is_linux_sdm845_and_four_patches(self):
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


class Patch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = read(os.path.join(RECIPE_DIR, "files", UFS_PATCH))
        cls.head = cls.text.split("\n---\n")[0]

    def test_it_is_upstreams_f07317a8d57f(self):
        self.assertTrue(self.text.startswith("From f07317a8d57f382ec505597816271dd72ffa20c7 "))
        self.assertIn("\nFrom: Nitin Rawat <nitin.rawat@oss.qualcomm.com>\n", self.head)
        self.assertIn("\nSubject: [PATCH] scsi: ufs: ufs-qcom: Enable only lane clocks in lane clock\n APIs\n",
                      self.head)
        self.assertIn("\nReviewed-by: Manivannan Sadhasivam <manivannan.sadhasivam@oss.qualcomm.com>\n", self.head)
        self.assertIn("\nSigned-off-by: Martin K. Petersen (Oracle) <mkp@kernel.org>\n", self.head)
        self.assertTrue(self.head.endswith(
            "\nUpstream-Status: Backport [v7.4-rc1: f07317a8d57f382ec505597816271dd72ffa20c7]"))


class LaneClocks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="ufs-lane-clk-test.")
        cls.patched = build(cls.tmp, "patched", patches_of(recipe_patches(read(TEST_RECIPE)), [UFS_C, UFS_H]))
        cls.pristine = build(cls.tmp, "pristine", patches_of(recipe_patches(read(RECIPE)), [UFS_C, UFS_H]))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def assertClean(self, lines):
        self.assertEqual([(s, logs) for s, _, logs in lines if logs], [], "logged")

    def test_after_probe_the_core_holds_its_clocks_and_ufs_qcom_the_lane_clocks(self):
        self.assertEqual(run(self.patched, "probe"), [("probe", ON, [])])

    def test_runtime_cycles_leave_every_count_at_0_while_off(self):
        steps = ["probe"] + ["suspend", "resume"] * CYCLES + ["suspend"]
        lines = run(self.patched, *steps)
        self.assertClean(lines)
        self.assertEqual([c for s, c, _ in lines if s == "resume"], [ON] * CYCLES)
        self.assertEqual([c for s, c, _ in lines if s == "suspend"], [OFF] * (CYCLES + 1))

    def test_clock_gating_leaves_every_count_at_0_while_gated(self):
        lines = run(self.patched, "probe", *["gate", "ungate"] * CYCLES, "gate")
        self.assertClean(lines)
        self.assertEqual([c for s, c, _ in lines if s == "ungate"], [ON] * CYCLES)
        self.assertEqual([c for s, c, _ in lines if s == "gate"], [OFF] * (CYCLES + 1))

    def test_gating_suspend_and_resets_mixed(self):
        cycle = ["gate", "suspend", "resume", "reset", "gate", "ungate", "reset", "suspend", "resume"]
        lines = run(self.patched, "probe", *cycle * CYCLES, "gate")
        self.assertClean(lines)
        self.assertEqual(lines[-1][1], OFF)

    def test_a_host_reset_leaves_the_counts(self):
        lines = run(self.patched, "probe", "reset", "reset", "suspend")
        self.assertEqual([c for _, c, _ in lines], [ON, ON, ON, OFF])
        self.assertClean(lines)

    def test_a_failing_lane_clock_is_undone(self):
        lines = run(self.patched, "probe", "suspend", "lane-fail", "resume", "suspend")
        self.assertEqual(lines[2], ("lane-fail", OFF, ["ufs_qcom_enable_lane_clks returned -5"]))
        self.assertEqual(lines[3][1:], (ON, []))
        self.assertEqual(lines[4][1:], (OFF, []))

    def test_one_lane_takes_no_rx_lane1_clock(self):
        lines = run(self.patched, "--lanes", "1", "probe", "suspend", "resume", "suspend")
        self.assertEqual(lines[0][1], dict(ON, rx_lane1_sync_clk=1))
        self.assertEqual(lines[-1][1], OFF)
        self.assertClean(lines)

    def test_without_the_patch_each_resume_leaves_all_nine_one_higher(self):
        steps = ["probe"] + ["suspend", "resume"] * CYCLES + ["suspend"]
        lines = run(self.pristine, *steps)
        self.assertEqual(lines[0][1], {c: 2 for c in CLOCKS})
        resumes = [c for s, c, _ in lines if s == "resume"]
        self.assertEqual(resumes, [{c: 2 + k for c in CLOCKS} for k in range(1, CYCLES + 1)])
        self.assertEqual(lines[-1][1], {c: CYCLES for c in CLOCKS})

    def test_without_the_patch_gating_alone_leaks_nothing(self):
        lines = run(self.pristine, "probe", *["gate", "ungate"] * CYCLES, "gate")
        self.assertEqual(lines[-1][1], OFF)

    def test_without_the_patch_a_host_reset_leaves_all_nine_one_higher(self):
        lines = run(self.pristine, "probe", "reset", "suspend")
        self.assertEqual(lines[-1][1], {c: 1 for c in CLOCKS})


class Tree(unittest.TestCase):
    def setUp(self):
        if not LINUX:
            self.skipTest("no Linux tree given")

    def test_the_excerpts_are_the_tags_lines(self):
        for f, (path, ranges) in EXCERPTS.items():
            with open(os.path.join(LINUX, path)) as src:
                lines = src.readlines()
            want = "\n".join("".join(lines[a - 1:b]) for a, b in ranges)
            self.assertTrue(read(os.path.join(SRC, f)).endswith("\n\n" + want), f + " is not the tag's lines")

    def test_ufs_qcom_calls_as_the_harness_does(self):
        text = read(os.path.join(LINUX, UFS_C))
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
        text = read(os.path.join(LINUX, UFSHCD_C))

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

    def test_the_6ts_ufs_node_has_the_nine_clocks(self):
        dtsi = read(os.path.join(LINUX, "arch/arm64/boot/dts/qcom/sdm845.dtsi"))
        start = dtsi.index("ufs_mem_hc: ufshc@1d84000 {")
        node = dtsi[start:dtsi.index("\n\t\t};\n", start)]
        names = re.search(r"clock-names\s*=\s*([^;]*);", node).group(1)
        self.assertEqual(re.findall(r'"([^"]+)"', names), CLOCKS)
        clocks = re.findall(r"<&(\w+) (\w+)>", re.search(r"\sclocks\s*=\s*([^;]*);", node).group(1))
        self.assertEqual(clocks[CLOCKS.index("ref_clk")], ("rpmhcc", "RPMH_CXO_CLK"))
        self.assertIn("lanes-per-direction = <2>;", node)
        for board in ("sdm845-oneplus-fajita.dts", "sdm845-oneplus-common.dtsi"):
            text = read(os.path.join(LINUX, "arch/arm64/boot/dts/qcom", board))
            for m in re.finditer(r"(?m)^&ufs_mem_hc \{\n", text):
                block = text[m.end():text.index("\n};\n", m.end())]
                self.assertNotRegex(block, r"clock|lanes-per-direction", board + " changes the UFS clocks")


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        LINUX = sys.argv.pop(1)
    unittest.main()
