#!/usr/bin/env python3
"""Test that the QCM6490 phones can release the audio subsystem's core
votes while nothing plays, off by default, without a phone.

The ADSP keeps the LPASS core powered while one of q6afe's vote clocks,
LPASS_HW_MACRO_VOTE or LPASS_HW_DCODEC_VOTE, is prepared. linux-yocto
6.18, the phones' kernel, has four holders of both on the reference
phones, each from probe to removal: the LPASS LPI pin controller and the
VA, RX and TX macros; the flip's tree enables no macro, leaving the pin
controller. With the machine's PHONE_QCM6490_LPASS_PM = "1" the kernel
takes upstream's f0c565076d56, b719ede389d8 and d798af0a0f27 (v7.2,
0014-0016: the pin controller's clocks under the PM clock code, its
register accesses under runtime PM) and Kario's 0017 (the macros take the
votes in runtime resume and drop them in runtime suspend); by default it
takes neither, until a board's A/B hour (kario's 46-qcm6490-checklist.md
§10.3) has compared the two.

Checked: the recipes (the machine's switch, "0"; the four patches in the
append only with "1", after the others; for kario-qcm6490 alone; the only
patches of the layer touching these files, named by no other layer; the
reference phones' and the flip's LPASS nodes); the patches (upstream's
three as backports of their commits, Kario's one, their files and lines);
and 6.18.54's code (tests/lpasspm/linux-yocto-6.18/: the LPI pin
controller's files whole, the rest excerpts) with the patches and without:
the series applies exactly to the LPI files, leaving the blobs the patches
name; the pin controller's register accesses each under runtime PM, its
probe leaving it suspended. Built into tests/lpasspm/harness.c with
6.18.54's PM clock code and q6afe's vote clocks, probed with the phones'
devicetree clocks: without the patches both votes stay held with nothing
playing, by four holders each on the reference phones and one on the flip
(docs/46 §10.1's expectation); with 0014-0016 alone by the three macros
on the reference phones and none on the flip; with all four by none, the
VA macro suspending once RX and TX have (they take its fsgen), any use
taking both again; the macros' register cache as before; a clock failing
in a resume leaves nothing held. Given a kario checkout: its kernel tree
pin is the excerpts' commit and its patch check counts patches named in
inline Python. Given a Linux tree at 6.18.54: the excerpts are its lines,
the patches apply to its files with neither offset nor fuzz, and the
macros' probes and removals, the clock core's runtime PM, PM_CLK and the
SoC's LPI node are as the harness has them.

    lpass-pm-test.py [<kario checkout>] [<linux tree>]
"""
import glob
import hashlib
import json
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
SRC = os.path.join(HERE, "lpasspm")
EXCERPT = os.path.join(SRC, "linux-yocto-6.18")
QCM_LAYER = os.path.join(ROOT, "meta-kario-qcm6490")
QCM_MACHINE = os.path.join(QCM_LAYER, "conf", "machine", "kario-qcm6490.conf")
QCM_KERNEL = os.path.join(QCM_LAYER, "recipes-kernel", "linux")
QCM_APPEND = os.path.join(QCM_KERNEL, "linux-yocto_%.bbappend")
QCM_DTS_PATCH = "0001-arm64-dts-qcom-Add-Kario-s-QCM6490-reference-phones.patch"
SWITCH = "PHONE_QCM6490_LPASS_PM"
# Upstream's, with their commits (v7.2), then Kario's.
LPI_PATCHES = {
    "0014-pinctrl-qcom-lpass-lpi-Enable-runtime-PM-hooks-on-LPASS-LPI-SoCs.patch":
        ("f0c565076d56407b4a1b9e75328df0f3adaa0194", "pinctrl: qcom: lpass-lpi: Enable runtime PM hooks on LPASS LPI SoCs"),
    "0015-pinctrl-qcom-lpass-lpi-Switch-to-PM-clock-framework-for-runtime-PM.patch":
        ("b719ede389d8a6b3fb24d3a6641fec2e46d8ff36", "pinctrl: qcom: lpass-lpi: Switch to PM clock framework for runtime PM"),
    "0016-pinctrl-qcom-lpass-lpi-drop-unused-runtime-PM-write-helper.patch":
        ("d798af0a0f271e6d1e000e9fed579d25317091c3", "pinctrl: qcom: lpass-lpi: drop unused runtime-PM write helper"),
}
MACRO_PATCH = "0017-ASoC-codecs-lpass-macro-Drop-the-macro-and-dcodec-votes-in-runtime-suspend.patch"
PATCHES = list(LPI_PATCHES) + [MACRO_PATCH]
QCOM = "drivers/pinctrl/qcom/"
LPI_C = QCOM + "pinctrl-lpass-lpi.c"
VARIANTS = ["sc7280", "sc8280xp", "sdm660", "sm4250", "sm6115", "sm8250", "sm8450", "sm8550", "sm8650"]
LPI_FILES = [QCOM + "Kconfig", LPI_C] + [QCOM + "pinctrl-%s-lpass-lpi.c" % v for v in VARIANTS]
MACROS = {"va": "sound/soc/codecs/lpass-va-macro.c", "rx": "sound/soc/codecs/lpass-rx-macro.c",
          "tx": "sound/soc/codecs/lpass-tx-macro.c"}
# The excerpts: these lines of these files at the commit oe-core's
# linux-yocto_6.18.bb builds qemuarm64 from, at the openembedded-core
# kario's yocto/kas/phone-qemuarm64.yml pins; LPI_FILES are whole.
QCM_VERSION = "6.18.54"
QCM_RECIPE = "meta/recipes-kernel/linux/linux-yocto_6.18.bb"
QCM_REV = "8372c22a7d24c8fa15b62e13c1b5524a94caf9dc"
EXCERPTS = {
    "lpass-va-macro.c": (MACROS["va"], [(1683, 1727)]),
    "lpass-rx-macro.c": (MACROS["rx"], [(3973, 4023)]),
    "lpass-tx-macro.c": (MACROS["tx"], [(2402, 2453)]),
    "clock_ops.c": ("drivers/base/power/clock_ops.c", [(23, 260), (389, 398), (470, 531)]),
    "clk.c": ("drivers/clk/clk.c", [(1418, 1422)]),
    "q6dsp-lpass-clocks.c": ("sound/soc/qcom/qdsp6/q6dsp-lpass-clocks.c", [(103, 106)]),
}
# The macros' blobs at QCM_REV.
MACRO_BLOBS = {"va": "38e8b190d5c2", "rx": "a8fc842cc94e", "tx": "8cf8a9b68796"}
VOTES = ["LPASS_HW_MACRO_VOTE", "LPASS_HW_DCODEC_VOTE"]
CC = os.environ.get("CC", "cc")
KARIO = None
LINUX = None


def read(path):
    with open(path) as f:
        return f.read()


def recipe_var(text, name):
    m = re.search(r'^%s = "([^"]*)"' % re.escape(name), text, re.M)
    return m.group(1) if m else None


def code(text):
    """A recipe's lines without comments, continuations joined."""
    return re.sub(r"\\\n", " ", "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#")))


def patch_text(patch):
    return read(os.path.join(QCM_KERNEL, "files", patch))


def changed(patch):
    return re.findall(r"(?m)^\+\+\+ b/(\S+)$", patch_text(patch))


def subject(patch):
    """The patch's subject, unfolded."""
    m = re.search(r"(?m)^Subject: \[PATCH\] (.*(?:\n .*)*)", patch_text(patch))
    return m.group(1).replace("\n ", " ")


def indexes(patch):
    """The patch's files with their blobs before and after."""
    return re.findall(r"(?m)^diff --git a/(\S+) b/\S+\nindex (\w+)\.\.(\w+) 100644$", patch_text(patch))


def evaluate(value, **values):
    """A value's ${@...} as bitbake expands it, d.getVar giving values."""
    class Data:
        def getVar(self, name):
            return values.get(name)
    return re.sub(r"\$\{@([^}]*)\}", lambda e: str(eval(e.group(1), {}, {"d": Data()})), value)


def applied(**values):
    """The kernel patches the machine's append applies, in order, values
    (local.conf's, a kas overlay's) over the machine's."""
    have = {SWITCH: machine_default()}
    have.update(values)
    out = []
    for v in re.findall(r'(?m)^SRC_URI:append:kario-qcm6490 = "(.*)"$', code(read(QCM_APPEND))):
        out += re.findall(r"file://(\S+\.patch)", evaluate(v, **have))
    return out


def machine_default():
    m = re.search(r'(?m)^%s \?\?= "([^"]*)"$' % SWITCH, read(QCM_MACHINE))
    return m.group(1) if m else None


def named(text):
    """Every patch a recipe names, inline Python's whatever its condition."""
    return re.findall(r"file://([^\s'\";]+\.patch)", text)


def blob(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def file_blob(path):
    with open(path, "rb") as f:
        return blob(f.read())


def function(text, head):
    """The function whose definition starts with head, to its closing brace."""
    start = re.search(r"(?m)^%s[^;{]*\{" % re.escape(head), text).start()
    return text[start:text.index("\n}\n", start) + 3]


def functions(text):
    """Each function of a C file: its name and text."""
    return {m.group(1): function(text, m.group(0))
            for m in re.finditer(r"(?m)^(?:static |inline |int |void |bool |u32 |const )+[\w *]*?\b(\w+)\(", text)
            if re.match(r"[^;{]*\{", text[m.end():])}


def kernel_version(tree):
    v = dict(re.findall(r"(?m)^(VERSION|PATCHLEVEL|SUBLEVEL) = (\d+)$", read(os.path.join(tree, "Makefile"))))
    return "%s.%s" % (v["VERSION"], v["PATCHLEVEL"]), v["SUBLEVEL"]


def dts_node(label):
    """The clock names and clocks the phones' shared dtsi gives &label."""
    patch = patch_text(QCM_DTS_PATCH)
    dtsi = patch[patch.index("+++ b/arch/arm64/boot/dts/qcom/qcm6490-kario.dtsi"):]
    body = re.search(r"(?ms)^\+&%s \{\n(.*?)^\+\};" % label, dtsi).group(1).replace("\n+", "\n")
    clocks = [c.split()[1] if c.startswith("&q6afecc") else c[1:]
              for c in re.findall(r"<([^>]+)>", re.search(r"clocks = ([^;]+);", body).group(1))]
    names = re.findall(r'"([^"]+)"', re.search(r"clock-names = ([^;]+);", body).group(1))
    return ["%s=%s" % nc for nc in zip(names, clocks)]


def enabled(board, label):
    """Whether the board's devicetree sets &label's status "okay"."""
    patch = patch_text(QCM_DTS_PATCH)
    start = patch.index("+++ b/arch/arm64/boot/dts/qcom/qcm6490-kario-%s.dts" % board)
    dts = patch[start:patch.index("\ndiff --git", start)]
    return re.search(r'(?m)^\+&%s \{\n\+\tstatus = "okay";$' % label, dts) is not None


def probes(board):
    """The harness's probes of the board's LPASS devices: the pin controller,
    then the macros its tree enables (VA first: RX and TX take its fsgen)."""
    out = ["probe", "lpi"] + dts_node("lpass_tlmm")
    for m in ("va", "rx", "tx"):
        if enabled(board, "lpass_%s_macro" % m):
            out += ["probe", m] + dts_node("lpass_%s_macro" % m)
    return out


def idle(board):
    """Nothing playing: each device's autosuspend expired, RX and TX first."""
    out = []
    for m in ("rx", "tx", "va"):
        if enabled(board, "lpass_%s_macro" % m):
            out += ["suspend", m]
    return out + ["suspend", "lpi"]


def apply(tree, patches):
    """patch's output for each of patches, as it applies them to tree."""
    for p in patches:
        with open(os.path.join(QCM_KERNEL, "files", p)) as f:
            out = subprocess.run(["patch", "-p1", "--forward", "--fuzz=0", "--no-backup-if-mismatch", "-d", tree],
                                 stdin=f, capture_output=True, text=True)
        if out.returncode:
            raise AssertionError("%s does not apply: %s" % (p, out.stdout + out.stderr))
        yield out.stdout


def excerpt_tree(tmp, patches):
    """The excerpts at their paths under tmp, patched with patches."""
    for path in LPI_FILES:
        os.makedirs(os.path.join(tmp, os.path.dirname(path)), exist_ok=True)
        shutil.copy(os.path.join(EXCERPT, "whole", os.path.basename(path)), os.path.join(tmp, path))
    for name, (path, _) in EXCERPTS.items():
        os.makedirs(os.path.join(tmp, os.path.dirname(path)), exist_ok=True)
        shutil.copy(os.path.join(EXCERPT, name), os.path.join(tmp, path))
    return "".join(apply(tmp, patches))


def lpi_pm_clk(tree):
    """Whether the tree's LPI pin controller is the harness's LPI_PM_CLK one:
    its clocks on its PM clock list, its SoC's driver's runtime PM pm_clk's."""
    core = read(os.path.join(tree, LPI_C))
    sc7280 = read(os.path.join(tree, QCOM + "pinctrl-sc7280-lpass-lpi.c"))
    pm_clk = ("of_pm_clk_add_clks(dev)" in core and "clk_bulk" not in core
              and "RUNTIME_PM_OPS(pm_clk_suspend, pm_clk_resume, NULL)" in sc7280
              and ".pm = pm_ptr(&lpi_pinctrl_pm_ops)," in sc7280)
    held = "ret = clk_bulk_prepare_enable(MAX_LPI_NUM_CLKS, pctrl->clks);" in function(core, "int lpi_pinctrl_probe(")
    assert pm_clk != held, "the LPI pin controller is neither the harness's"
    return pm_clk


def build(tmp, name, patches):
    """Builds harness.c with the excerpts, patched with patches; returns the
    program."""
    tree = os.path.join(tmp, name)
    excerpt_tree(tree, patches)
    prog = os.path.join(tmp, name + "-harness")
    files = {"VA_C": MACROS["va"], "RX_C": MACROS["rx"], "TX_C": MACROS["tx"],
             "CLOCK_OPS_C": EXCERPTS["clock_ops.c"][0], "CLK_C": EXCERPTS["clk.c"][0],
             "Q6DSP_C": EXCERPTS["q6dsp-lpass-clocks.c"][0]}
    subprocess.run(shlex.split(CC) + ["-std=gnu11", "-O2", "-Wall", "-Wextra", "-Wno-unused-parameter",
                                      "-Wno-sign-compare", "-Werror", "-DLPI_PM_CLK=%d" % lpi_pm_clk(tree)]
                   + ['-D%s="%s"' % (k, os.path.join(tree, v)) for k, v in files.items()]
                   + ["-o", prog, os.path.join(SRC, "harness.c")], check=True)
    return prog


def run(prog, *steps):
    """Each step's state, as the harness prints it."""
    out = subprocess.run([prog, *steps], capture_output=True, text=True, timeout=30)
    if out.returncode != 0:
        raise AssertionError("harness exited %d: %s" % (out.returncode, out.stderr.strip()))
    return [json.loads(l) for l in out.stdout.splitlines()]


def holders(state):
    return {v: state["clocks"].get(v, {}).get("prepare", 0) for v in VOTES}


class Recipes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.append = read(QCM_APPEND)

    def test_off_by_default(self):
        self.assertEqual(machine_default(), "0")
        base = applied()
        self.assertEqual(base, applied(**{SWITCH: "0"}))
        self.assertEqual(base, applied(**{SWITCH: None}))
        self.assertEqual([p for p in base if p in PATCHES], [])

    # The layer's patches are those of the append with every machine switch
    # on (PHONE_QCM6490_UFS_OPP's, _RPMH_WAIT's and _ICE's too).
    def test_the_switch_takes_the_four_after_the_others(self):
        base = applied()
        self.assertEqual(applied(**{SWITCH: "1"}), base + PATCHES)
        every = {s: "1" for s in re.findall(r"d\.getVar\('(\w+)'\) == '1'", code(self.append))}
        self.assertEqual(applied(**every)[:len(base + PATCHES)], base + PATCHES)
        self.assertEqual(sorted(applied(**every)), sorted(f for f in os.listdir(os.path.join(QCM_KERNEL, "files"))
                                                          if f.endswith(".patch")))

    def test_each_named_once_under_the_switch(self):
        for p in PATCHES:
            lines = [l for l in code(self.append).splitlines() if p in l]
            self.assertEqual(lines, ["SRC_URI:append:kario-qcm6490 = \"${@' file://%s' if d.getVar('%s') == '1' "
                                     "else ''}\"" % (p, SWITCH)])

    # QEMU's image builds the same linux-yocto without this append's lines.
    def test_for_the_machine_alone(self):
        self.assertEqual(set(re.findall(r"(?m)^SRC_URI(\S*) =", code(self.append))), {":append:kario-qcm6490"})

    def test_the_switch_is_the_machines(self):
        users = []
        for path in glob.glob(os.path.join(ROOT, "meta-*", "**", "*"), recursive=True):
            if os.path.isfile(path) and not path.endswith(".patch"):
                with open(path, "rb") as f:
                    if SWITCH.encode() in f.read():
                        users.append(os.path.relpath(path, ROOT))
        self.assertEqual(sorted(users), sorted(os.path.relpath(p, ROOT) for p in (QCM_MACHINE, QCM_APPEND)))

    def test_no_other_layer_takes_them(self):
        users = []
        for path in glob.glob(os.path.join(ROOT, "meta-*", "**", "*"), recursive=True):
            if os.path.isfile(path) and not path.startswith(QCM_LAYER + os.sep):
                with open(path, "rb") as f:
                    data = f.read()
                users += [os.path.relpath(path, ROOT) for p in PATCHES if p.encode() in data]
        self.assertEqual(users, [])

    def test_no_other_patch_of_the_layer_touches_their_files(self):
        files = set(LPI_FILES) | set(MACROS.values())
        others = [p for p in named(self.append) if p not in PATCHES and files & set(changed(p))]
        self.assertEqual(others, [])
        self.assertEqual(sorted(set(f for p in PATCHES for f in changed(p))), sorted(files))

    # The reference phones' tree enables the three macros, the flip's none;
    # the pin controller (enabled in sc7280.dtsi) and each macro take both
    # votes.
    def test_the_phones_lpass_nodes(self):
        for m in ("va", "rx", "tx"):
            self.assertTrue(enabled("ref", "lpass_%s_macro" % m))
            self.assertFalse(enabled("flip", "lpass_%s_macro" % m))
            self.assertLessEqual({"macro=LPASS_HW_MACRO_VOTE", "dcodec=LPASS_HW_DCODEC_VOTE"},
                                 set(dts_node("lpass_%s_macro" % m)))
        self.assertEqual(dts_node("lpass_tlmm"), ["core=LPASS_HW_MACRO_VOTE", "audio=LPASS_HW_DCODEC_VOTE"])
        self.assertEqual([c for c in dts_node("lpass_rx_macro") if c.startswith("fsgen=")], ["fsgen=lpass_va_macro"])


class Patch(unittest.TestCase):
    def test_upstreams_backported(self):
        for p, (commit, title) in LPI_PATCHES.items():
            with self.subTest(patch=p):
                head = patch_text(p).split("\n---\n")[0]
                self.assertTrue(head.startswith("From %s Mon Sep 17 00:00:00 2001\n" % commit))
                self.assertIn("\nFrom: Ajay Kumar Nandam <ajay.nandam@oss.qualcomm.com>\n", head)
                self.assertEqual(subject(p), title)
                self.assertRegex(head, r"\nSigned-off-by: Linus Walleij <[^>]+>\n")
                self.assertTrue(head.endswith("\nUpstream-Status: Backport [v7.2: %s]" % commit))

    def test_karios_own(self):
        text = patch_text(MACRO_PATCH)
        head = text.split("\n---\n")[0]
        self.assertIn("\nFrom: The Kario Authors <dev@kario.invalid>\n", head)
        self.assertEqual(subject(MACRO_PATCH), "ASoC: codecs: lpass-macro: Drop the macro and dcodec votes in runtime suspend")
        self.assertIn("\n[ Kario: ", head)
        self.assertIn(SWITCH, head)
        self.assertRegex(head, r"\nUpstream-Status: Pending \[[^\n]*\]$")
        for p in PATCHES:
            self.assertNotRegex(patch_text(p), r"[\u4e00-\u9fff]")

    def test_their_files(self):
        self.assertEqual(changed(PATCHES[0]), [QCOM + "pinctrl-%s-lpass-lpi.c" % v for v in VARIANTS])
        self.assertEqual(changed(PATCHES[1]), [QCOM + "Kconfig", LPI_C])
        self.assertEqual(changed(PATCHES[2]), [LPI_C])
        self.assertEqual(changed(MACRO_PATCH), [MACROS["rx"], MACROS["tx"], MACROS["va"]])

    def test_on_6_18_54s_macros(self):
        self.assertEqual({f: a for f, a, _ in indexes(MACRO_PATCH)}, {MACROS[m]: b for m, b in MACRO_BLOBS.items()})

    # Each macro's hunks in its runtime suspend and resume alone.
    def test_kario_changes_the_runtime_pm_alone(self):
        hunks = re.findall(r"(?m)^@@ [^@]+ @@ static int (\w+)\(", patch_text(MACRO_PATCH))
        self.assertEqual(hunks, ["%s_macro_runtime_%s" % (m, s) for m in ("rx", "tx", "va")
                                 for s in ("suspend", "resume", "resume")])


class Excerpt(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="lpass-pm-test.")
        cls.addClassCleanup(shutil.rmtree, cls.tmp)
        cls.pristine = os.path.join(cls.tmp, "pristine")
        excerpt_tree(cls.pristine, [])
        cls.patched = os.path.join(cls.tmp, "patched")
        cls.out = excerpt_tree(cls.patched, PATCHES)

    def source(self, tree, path):
        return read(os.path.join(tree, path))

    # The LPI files whole: the blobs each patch names, before and after.
    def test_the_series_leaves_the_lpi_files_as_the_patches_name(self):
        first, last = {}, {}
        for p in LPI_PATCHES:
            for f, a, b in indexes(p):
                first.setdefault(f, a)
                last[f] = b
        self.assertEqual(sorted(first), sorted(LPI_FILES))
        for f in LPI_FILES:
            with self.subTest(file=f):
                self.assertTrue(file_blob(os.path.join(self.pristine, f)).startswith(first[f]))
                self.assertTrue(file_blob(os.path.join(self.patched, f)).startswith(last[f]))
        self.assertNotRegex(self.out, r"fuzz")

    def test_without_them_the_pin_controller_holds_its_clocks(self):
        self.assertFalse(lpi_pm_clk(self.pristine))
        self.assertNotIn(".pm", self.source(self.pristine, QCOM + "pinctrl-sc7280-lpass-lpi.c"))
        core = self.source(self.pristine, LPI_C)
        self.assertIn("clk_bulk_disable_unprepare(MAX_LPI_NUM_CLKS, pctrl->clks);", function(core, "void lpi_pinctrl_remove("))
        self.assertNotIn("pm_runtime", core)

    def test_with_them_its_clocks_are_pm_clocks(self):
        self.assertTrue(lpi_pm_clk(self.patched))
        probe = function(self.source(self.patched, LPI_C), "int lpi_pinctrl_probe(")
        calls = ["devm_pm_clk_create(dev)", "of_pm_clk_add_clks(dev)", "pm_runtime_set_autosuspend_delay(dev, 100)",
                 "pm_runtime_use_autosuspend(dev)", "devm_pm_runtime_enable(dev)"]
        self.assertEqual(sorted(calls, key=probe.index), calls)
        self.assertLess(probe.index("devm_pm_runtime_enable(dev)"), probe.index("devm_gpiochip_add_data("))
        # Left suspended, its clocks unprepared, until an access.
        for call in ("pm_runtime_set_active", "pm_runtime_get_noresume", "pm_runtime_get_sync", "clk_prepare"):
            self.assertNotIn(call, probe)
        self.assertNotRegex(function(self.source(self.patched, LPI_C), "void lpi_pinctrl_remove("), r"clk|pm_")
        kconfig = self.source(self.patched, QCOM + "Kconfig")
        self.assertIn("\tdepends on PM_CLK\n", kconfig[kconfig.index("config PINCTRL_LPASS_LPI\n"):][:400])

    # Each SoC's driver: the PM clock code its runtime PM.
    def test_every_socs_driver_has_pm_clocks_runtime_pm(self):
        for v in VARIANTS:
            with self.subTest(soc=v):
                text = self.source(self.patched, QCOM + "pinctrl-%s-lpass-lpi.c" % v)
                self.assertIn("static const struct dev_pm_ops lpi_pinctrl_pm_ops = {\n"
                              "\tRUNTIME_PM_OPS(pm_clk_suspend, pm_clk_resume, NULL)\n};\n", text)
                self.assertEqual(text.count(".pm = pm_ptr(&lpi_pinctrl_pm_ops),"), 1)
        self.assertIn('.name = "qcom-sc7280-lpass-lpi-pinctrl",',
                      self.source(self.patched, QCOM + "pinctrl-sc7280-lpass-lpi.c"))

    # The registers are the LPASS core's: each access holds a runtime PM
    # reference, taken before it.
    def test_every_register_access_under_runtime_pm(self):
        core = self.source(self.patched, LPI_C)
        raw = re.compile(r"\b(ioread32|iowrite32|lpi_gpio_read_reg|lpi_gpio_write_reg)\(")
        helpers = {"lpi_gpio_reg", "lpi_gpio_read_reg", "lpi_gpio_write_reg"}
        users = {}
        for name, text in functions(core).items():
            body = text[text.index("{"):]
            m = raw.search(body)
            if m and name not in helpers:
                users[name] = text
                with self.subTest(function=name):
                    get = body.find("pm_runtime_resume_and_get(")
                    self.assertTrue(0 <= get < m.start())
                    self.assertIn("return pm_runtime_put_autosuspend(", body)
            elif "lpi_gpio_read(" in body and name != "lpi_gpio_read":
                users[name] = text
        self.assertEqual(sorted(users), ["lpi_config_get", "lpi_config_set", "lpi_config_set_slew_rate",
                                         "lpi_gpio_dbg_show_one", "lpi_gpio_get", "lpi_gpio_read", "lpi_gpio_set_mux"])
        self.assertNotIn("lpi_gpio_write(", core)
        self.assertIn("ret = pm_runtime_resume_and_get(state->dev);", function(core, "static int lpi_gpio_read("))

    # Kario's: the votes taken first in resume, dropped last in suspend, an
    # error releasing what the resume took; the register cache as before.
    def test_the_macros_runtime_pm(self):
        for m, path in MACROS.items():
            with self.subTest(macro=m):
                text = self.source(self.patched, path)
                suspend = function(text, "static int %s_macro_runtime_suspend(" % m)
                resume = function(text, "static int %s_macro_runtime_resume(" % m)
                self.assertTrue(suspend.endswith("\tclk_disable_unprepare(%s->dcodec);\n\tclk_disable_unprepare(%s->macro);"
                                                 "\n\n\treturn 0;\n}\n" % (m, m)))
                takes = re.findall(r"clk_prepare_enable\(%s->(\w+)\)" % m, resume)
                self.assertEqual(takes[:2], ["macro", "dcodec"])
                self.assertEqual(takes, ["macro", "dcodec", "mclk", "npl"] + ([] if m == "va" else ["fsgen"]))
                self.assertTrue(resume.endswith("err_mclk:\n\tclk_disable_unprepare(%s->dcodec);\nerr_dcodec:\n"
                                                "\tclk_disable_unprepare(%s->macro);\n\n\treturn ret;\n}\n" % (m, m)))
                before = self.source(self.pristine, path)
                for call in ("regcache_cache_only(%s->regmap, true);\n\tregcache_mark_dirty(%s->regmap);" % (m, m),
                             "regcache_cache_only(%s->regmap, false);\n\tregcache_sync(%s->regmap);" % (m, m)):
                    self.assertIn(call, before)
                    self.assertIn(call, text)


class Votes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="lpass-pm-test.")
        cls.addClassCleanup(shutil.rmtree, cls.tmp)
        cls.pristine = build(cls.tmp, "pristine", [])
        cls.lpi = build(cls.tmp, "lpi", list(LPI_PATCHES))
        cls.patched = build(cls.tmp, "patched", PATCHES)

    def idle(self, prog, board, *steps):
        lines = run(prog, *probes(board), *idle(board), *steps)
        for l in lines:
            self.assertEqual([e for e in l["log"] if e.startswith("WARN")], [], l["step"])
        return lines

    # docs/46 §10.1: today's kernel, four holders of each vote on the
    # reference phones and one on the flip.
    def test_without_the_patches_the_votes_stay_held(self):
        for board, n in (("ref", 4), ("flip", 1)):
            with self.subTest(board=board):
                state = self.idle(self.pristine, board)[-1]
                self.assertEqual(state["votes"], {v: True for v in VOTES})
                self.assertEqual(holders(state), {v: n for v in VOTES})
                self.assertEqual(state["log"], ["lpi: no runtime PM"])

    def test_with_the_pin_controllers_alone_the_macros_hold_them(self):
        for board, n in (("ref", 3), ("flip", 0)):
            with self.subTest(board=board):
                state = self.idle(self.lpi, board)[-1]
                self.assertEqual(state["votes"], {v: n > 0 for v in VOTES})
                self.assertEqual(holders(state), {v: n for v in VOTES})

    def test_with_all_four_nothing_playing_holds_them(self):
        for board in ("ref", "flip"):
            with self.subTest(board=board):
                lines = self.idle(self.patched, board)
                self.assertEqual(lines[-1]["votes"], {v: False for v in VOTES})
                self.assertEqual({c: v["prepare"] + v["enable"] for c, v in lines[-1]["clocks"].items()},
                                 {c: 0 for c in lines[-1]["clocks"]})
                self.assertEqual({d: v["active"] for d, v in lines[-1]["devices"].items()},
                                 {d: False for d in lines[-1]["devices"]})
                self.assertEqual([l["rc"] for l in lines], [0] * len(lines))

    # The pin controller: no vote after its probe; an access takes both
    # until its autosuspend.
    def test_the_pin_controller_votes_while_accessed(self):
        lines = run(self.patched, *probes("flip"), "access", "lpi", "suspend", "lpi")
        self.assertEqual([holders(l) for l in lines], [{v: n for v in VOTES} for n in (0, 1, 0)])
        self.assertEqual([l["devices"]["lpi"]["active"] for l in lines], [False, True, False])

    # The PM clock code unprepares a clock at runtime suspend only when it
    # has no enable op, as q6afe's vote clocks have not.
    def test_pm_clocks_unprepare_clocks_without_enable_ops_alone(self):
        state = run(self.patched, "probe", "lpi", "core=gate:test", "audio=LPASS_HW_DCODEC_VOTE",
                    "access", "lpi", "suspend", "lpi")[-1]
        self.assertEqual(state["clocks"], {"gate:test": {"prepare": 1, "enable": 0},
                                           "LPASS_HW_DCODEC_VOTE": {"prepare": 0, "enable": 0}})

    # RX and TX hold the VA macro's fsgen, so the VA macro resumed: it
    # suspends once they have.
    def test_the_va_macro_suspends_after_rx_and_tx(self):
        lines = run(self.patched, *probes("ref"), "suspend", "va", "suspend", "rx", "suspend", "va",
                    "suspend", "tx", "suspend", "va", "suspend", "lpi")
        self.assertEqual([(l["step"], l["log"]) for l in lines if l["log"]],
                         [("suspend va", ["va: in use"]), ("suspend va", ["va: in use"])])
        self.assertEqual(lines[-1]["votes"], {v: False for v in VOTES})

    # Sound starting again: the RX macro resumed by its consumer, the VA
    # macro by RX's fsgen; both votes again until both suspend.
    def test_a_use_takes_the_votes_again(self):
        lines = self.idle(self.patched, "ref", "resume", "rx", "suspend", "rx", "suspend", "va")
        self.assertEqual(holders(lines[-3]), {v: 2 for v in VOTES})
        self.assertEqual(lines[-3]["votes"], {v: True for v in VOTES})
        self.assertEqual({d: v["active"] for d, v in lines[-3]["devices"].items()},
                         {"lpi": False, "va": True, "rx": True, "tx": False})
        self.assertEqual(holders(lines[-1]), {v: 0 for v in VOTES})

    def test_the_register_cache_as_before(self):
        for prog in (self.pristine, self.patched):
            lines = run(prog, *probes("ref"), *idle("ref"), "resume", "tx")
            self.assertEqual({m: (v["cache_only"], v["dirty"], v["syncs"]) for m, v in lines[-2]["devices"].items()
                              if m != "lpi"}, {m: (True, True, 0) for m in ("va", "rx", "tx")})
            self.assertEqual(lines[-1]["devices"]["tx"], {"active": True, "usage": 0, "cache_only": False,
                                                          "dirty": False, "syncs": 1})

    # A clock failing in a resume: the macro stays suspended holding
    # nothing; the next resume and suspend are as ever.
    def test_a_failed_resume_holds_nothing(self):
        tx = dict(c.split("=") for c in dts_node("lpass_tx_macro"))
        for clock, error in ((tx["macro"], "macro"), (tx["dcodec"], "dcodec"), (tx["mclk"], "mclk"),
                             (tx["npl"], "npl"), (tx["fsgen"], "fsgen")):
            with self.subTest(clock=clock):
                lines = self.idle(self.patched, "ref", "fail", clock, "resume", "tx", "suspend", "va",
                                  "resume", "tx", "suspend", "tx", "suspend", "va")
                failed = lines[-5]
                self.assertEqual((failed["rc"], failed["log"]), (-5, ["tx: unable to prepare %s" % error]))
                self.assertFalse(failed["devices"]["tx"]["active"])
                self.assertEqual(holders(lines[-4]), {v: 0 for v in VOTES})
                self.assertEqual(holders(lines[-3]), {v: 2 for v in VOTES})
                self.assertEqual({c: v["prepare"] for c, v in lines[-1]["clocks"].items()},
                                 {c: 0 for c in lines[-1]["clocks"]})


class Kario(unittest.TestCase):
    def setUp(self):
        if not KARIO:
            self.skipTest("no kario checkout")

    def test_its_kernel_tree_is_the_excerpts_commit(self):
        ks = read(os.path.join(KARIO, "tools", "kernel-src.py"))
        self.assertEqual(recipe_var(ks, "COMMIT"), QCM_REV,
                         "kario's linux-yocto moved: copy its lines into tests/lpasspm/linux-yocto-6.18/")
        self.assertEqual(recipe_var(ks, "RECIPE"), QCM_RECIPE)

    # Its patch check: a patch named in inline Python is named.
    def test_its_patch_check_counts_the_switchs_patches(self):
        check = read(os.path.join(KARIO, "scripts", "yocto-check.py"))
        self.assertIn('v = re.sub(r"\\$\\{@[^}]*\\}", lambda m: " ".join(re.findall(r"file://[^\\s\'\\"]+", '
                      'm.group(0))), v)', check)


class Qcm6490Tree(unittest.TestCase):
    def setUp(self):
        if not LINUX:
            self.skipTest("no Linux tree at 6.18 given")

    def source(self, path):
        return read(os.path.join(LINUX, path))

    def test_it_is_6_18_54(self):
        self.assertEqual(".".join(kernel_version(LINUX)), QCM_VERSION)

    def test_the_excerpts_are_the_trees_lines(self):
        for path in LPI_FILES:
            self.assertEqual(read(os.path.join(EXCERPT, "whole", os.path.basename(path))), self.source(path), path)
        for name, (path, ranges) in EXCERPTS.items():
            lines = self.source(path).splitlines(True)
            want = "\n".join("".join(lines[a - 1:b]) for a, b in ranges)
            self.assertTrue(read(os.path.join(EXCERPT, name)).endswith("\n\n" + want), name)

    def test_the_patches_apply_to_its_files_exactly(self):
        with tempfile.TemporaryDirectory() as tmp:
            for path in LPI_FILES + list(MACROS.values()):
                os.makedirs(os.path.join(tmp, os.path.dirname(path)), exist_ok=True)
                shutil.copy(os.path.join(LINUX, path), os.path.join(tmp, path))
            self.assertNotRegex("".join(apply(tmp, PATCHES)), r"offset|fuzz")
            for f, _, b in indexes(MACRO_PATCH):
                self.assertTrue(file_blob(os.path.join(tmp, f)).startswith(b))

    # The harness's probes: the clocks in this order, the device active;
    # the fsgen and mclk outputs registered with runtime PM enabled.
    def test_the_macros_probes_are_the_harnesss(self):
        for m, path in MACROS.items():
            with self.subTest(macro=m):
                probe = function(self.source(path), "static int %s_macro_probe(" % m)
                takes = re.findall(r"clk_prepare_enable\(%s->(\w+)\)" % m, probe)
                self.assertEqual(takes, ["macro", "dcodec", "mclk", "npl"] + ([] if m == "va" else ["fsgen"]))
                self.assertLess(probe.index("pm_runtime_set_active(dev);"), probe.index("pm_runtime_enable(dev);"))
                out = "va_macro_register_fsgen_output(va)" if m == "va" else "%s_macro_register_mclk_output(%s)" % (m, m)
                self.assertLess(probe.index("pm_runtime_enable(dev);"), probe.index(out))
        self.assertIn('{ .compatible = "qcom,sc7280-lpass-va-macro", .data = &sc7280_va_data },', self.source(MACROS["va"]))
        self.assertRegex(self.source(MACROS["va"]), r"sc7280_va_data = \{[^}]*\.has_npl_clk = false,")

    # Their removals release every clock: the driver core resumes a device
    # before its remove.
    def test_a_removal_finds_the_macro_resumed(self):
        for m, path in MACROS.items():
            remove = function(self.source(path), "static void %s_macro_remove(" % m)
            for clk in ("macro", "dcodec", "mclk"):
                self.assertIn("clk_disable_unprepare(%s->%s);" % (m, clk), remove)
        release = function(self.source("drivers/base/dd.c"), "static void __device_release_driver(")
        self.assertLess(release.index("pm_runtime_get_sync(dev);"), release.index("device_remove(dev);"))

    # docs/46 §10.3's unbinding cannot reach the macros.
    def test_the_macros_cannot_be_unbound(self):
        for m, path in MACROS.items():
            self.assertIn(".suppress_bind_attrs = true,", self.source(path), m)
        self.assertNotIn("suppress_bind_attrs", self.source(QCOM + "pinctrl-sc7280-lpass-lpi.c"))

    # The harness's clock core: a provider resumed for the first prepare of
    # its clock, released at the last unprepare.
    def test_the_clock_cores_runtime_pm_is_the_harnesss(self):
        clk = self.source("drivers/clk/clk.c")
        prepare = function(clk, "static int clk_core_prepare(")
        self.assertIn("\tif (core->prepare_count == 0) {\n\t\tret = clk_pm_runtime_get(core);", prepare)
        self.assertLess(prepare.index("clk_core_prepare(core->parent)"), prepare.index("core->ops->prepare(core->hw)"))
        unprepare = function(clk, "static void clk_core_unprepare(")
        self.assertLess(unprepare.index("core->ops->unprepare(core->hw)"), unprepare.index("clk_pm_runtime_put(core);"))
        self.assertIn("if (dev && pm_runtime_enabled(dev)) {\n\t\tcore->rpm_enabled = true;",
                      function(clk, "static void clk_pm_runtime_init("))

    def test_pm_clk_is_built_with_pm_and_clocks(self):
        self.assertIn("config PM_CLK\n\tdef_bool y\n\tdepends on PM && HAVE_CLK\n", self.source("kernel/power/Kconfig"))

    # sc7280.dtsi leaves the LPI node enabled: the flip's pin controller
    # probes too.
    def test_the_socs_lpi_node_is_enabled(self):
        dtsi = self.source("arch/arm64/boot/dts/qcom/sc7280.dtsi")
        node = dtsi[dtsi.index("lpass_tlmm: pinctrl@33c0000 {"):]
        node = node[:node.index("\n\t\t};\n")]
        self.assertIn('compatible = "qcom,sc7280-lpass-lpi-pinctrl";', node)
        self.assertNotIn("status", node)


if __name__ == "__main__":
    while len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        arg = sys.argv.pop(1)
        if os.path.isfile(os.path.join(arg, "tools", "kernel-src.py")):
            KARIO = os.path.abspath(arg)
        elif os.path.isfile(os.path.join(arg, "Makefile")) and kernel_version(arg)[0] == "6.18":
            LINUX = arg
        else:
            sys.exit("%s: neither a kario checkout nor a Linux tree at 6.18" % arg)
    unittest.main()
