#!/usr/bin/env python3
"""Test the MI2S bit clock fixes, upstream's cef5d087d681 in the 6T's
kernel, linux-sdm845 (and so in the module both test kernels load), and
Kario's 0024 in the QCM6490 phones' kernel, without a phone.

Report 019-power (the OnePlus 6T, three nights, on the flashed kernel and
both test kernels): the ADSP asleep 0 % each night, its sleep count still
from about 18 s after boot, when audiod first opened the speaker, so the
SoC reached neither CX collapse nor AOSS sleep. At the recipe's tag
sdm845.c's back end startup enables the quaternary MI2S bit clock in the
ADSP for the speaker (the TFA9894 on QUATERNARY_MI2S_RX) and its shutdown
never disables it: from the first sound on the speaker, or a start the
amplifier refuses, as report 019's did without its container file, the
clock stays on until a reboot and the ADSP does not power collapse.
Upstream's cef5d087d681 (v7.4-rc1) counts the port's users and disables
the clock with the last.

The QCM6490 phones' kernel, oe-core's linux-yocto 6.18.54, runs sm8250.c
for their card (fairphone,fp5-sndcard): its startup enables the primary,
secondary or tertiary MI2S bit clock and its shutdown disables none; the
carriers' tree puts the loudspeaker's MAX98357A on PRIMARY_MI2S_RX.
Kario's 0024 disables the clock the startup enabled.

Checked: the recipes (the flashed kernel applies 0011, its only patch of
sdm845.c, and the kernels requiring it none, so 0011 once there too; the
driver a module, which the test kernels load from the image; the QCM6490
append applies 0024 for its machine only, and no other patch of the
layer changes sm8250.c); 0011 is upstream's commit on the tag's file,
0024 Kario's on 6.18.54's; each kernel's excerpts (tests/mi2sclk/ the
6T tag's, tests/mi2sclk/linux-yocto-6.18/ 6.18.54's) with the recipe's
patches, started and stopped in the ASoC core's order (a back end once
for all its front ends; the link's startup, then the DAIs'; a DAI's
refusal rolled back through the link's shutdown) on an ADSP whose clocks
are as the last command set them: with the patch every MI2S bit clock is
off once no stream plays on its port, after a start the codec refuses,
after any number of sounds, and after a call with a sound during it; the
other ports as before. Without it the clock stays on from the first
sound. The carriers' tree puts the MAX98357A on PRIMARY_MI2S_RX. Given a
kario checkout: its kernel tree pin is the commit of the 6.18.54
excerpts. Given a Linux tree at the 6T's tag or at 6.18.54 (told apart by
its version): the excerpts are its lines, the patch takes its file to the
blob the patch names, the ASoC core, q6afe and the harness's values are
as the harness has them, and the driver runs the startup and shutdown on
its back ends; at the tag, the 6T's speaker link is QUATERNARY_MI2S_RX.

    mi2s-clk-test.py [<kario checkout>] [<linux tree>...]
"""
import collections
import glob
import hashlib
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
SRC = os.path.join(HERE, "mi2sclk")
LAYER = os.path.join(ROOT, "meta-kario-sdm845")
RECIPE_DIR = os.path.join(LAYER, "recipes-kernel", "linux")
RECIPE = os.path.join(RECIPE_DIR, "linux-sdm845_7.1.bb")
TEST_RECIPES = [os.path.join(RECIPE_DIR, "linux-sdm845-%s_7.1.bb" % k) for k in ("alctest", "sleeptest")]
FAJITA_CFG = os.path.join(RECIPE_DIR, "files", "phone-fajita.cfg")
SDM845_C = "sound/soc/qcom/sdm845.c"
PATCH = "0011-ASoC-qcom-sdm845-Disable-the-quaternary-MI2S-bit-clock-on-shutdown.patch"
UPSTREAM = "cef5d087d6813d4c15847d0b71ecbd6c47c5f1d4"
# tests/mi2sclk/'s excerpt: these lines of sdm845.c at this tag.
VENDORED_TAG = "sdm845-7.1-rc1-r0"
VENDORED_REV = "85f1df2a4ec71d7a91dd95a7a49f889d1595ffa8"
EXCERPTS = {"sdm845.c": (SDM845_C, [(21, 43), (328, 490)])}
# 0011's index line: the file at the tag and as the patch leaves it.
INDEX = {SDM845_C: "cd8b2d43ad3a..4844d6220764"}
# The commit's changed lines, which 0011 has at the tag's line numbers.
UPSTREAM_CHANGES = [
    "+\tuint32_t quat_mi2s_clk_count;",
    "-\t\tsnd_soc_dai_set_sysclk(cpu_dai,",
    "-\t\t\tQ6AFE_LPASS_CLK_ID_QUAD_MI2S_IBIT,",
    "-\t\t\tMI2S_BCLK_RATE, SNDRV_PCM_STREAM_PLAYBACK);",
    "+\t\tif (++(data->quat_mi2s_clk_count) == 1) {",
    "+\t\t\tsnd_soc_dai_set_sysclk(cpu_dai,",
    "+\t\t\t\tQ6AFE_LPASS_CLK_ID_QUAD_MI2S_IBIT,",
    "+\t\t\t\tMI2S_BCLK_RATE, SNDRV_PCM_STREAM_PLAYBACK);",
    "+\t\t}",
    "-\tcase SLIMBUS_0_RX...SLIMBUS_6_TX:",
    "+",
    "+\t\tif (--(data->quat_mi2s_clk_count) == 0) {",
    "+\t\t\tsnd_soc_dai_set_sysclk(cpu_dai,",
    "+\t\t\t\tQ6AFE_LPASS_CLK_ID_QUAD_MI2S_IBIT,",
    "+\t\t\t\t0, SNDRV_PCM_STREAM_PLAYBACK);",
    "+\t\t}",
    "+\t\tbreak;",
    "+",
    "+\tcase SLIMBUS_0_RX...SLIMBUS_6_TX:",
]

QCM_LAYER = os.path.join(ROOT, "meta-kario-qcm6490")
QCM_KERNEL = os.path.join(QCM_LAYER, "recipes-kernel", "linux")
QCM_APPEND = os.path.join(QCM_KERNEL, "linux-yocto_%.bbappend")
QCM_TREES = "0001-arm64-dts-qcom-Add-Kario-s-QCM6490-reference-phones.patch"
SM8250_C = "sound/soc/qcom/sm8250.c"
QCM_PATCH = "0024-ASoC-qcom-sm8250-Disable-the-MI2S-bit-clocks-on-shutdown.patch"
QCM_SRC = os.path.join(SRC, "linux-yocto-6.18")
# tests/mi2sclk/linux-yocto-6.18/'s excerpt: these lines of sm8250.c at the
# commit oe-core's linux-yocto_6.18.bb builds qemuarm64 from, at the
# openembedded-core kario's yocto/kas/phone-qemuarm64.yml pins.
QCM_VERSION = "6.18.54"
QCM_RECIPE = "meta/recipes-kernel/linux/linux-yocto_6.18.bb"
QCM_REV = "8372c22a7d24c8fa15b62e13c1b5524a94caf9dc"
QCM_EXCERPTS = {"sm8250.c": (SM8250_C, [(19, 30), (75, 124)])}
QCM_INDEX = {SM8250_C: "ce5b0059207f..2f7d5ba21429"}

BCLK = 1536000
CYCLES = 100
CC = os.environ.get("CC", "cc")
KARIO = None
# The Linux trees given, by kernel: "7.1" the 6T's tag, "6.18" linux-yocto.
LINUX = {}

Step = collections.namedtuple("Step", "step afe logged on")


def read(path):
    with open(path) as f:
        return f.read()


def recipe_var(text, name):
    m = re.search(r'^%s = "([^"]*)"' % re.escape(name), text, re.M)
    return m.group(1) if m else None


def recipe_patches(text):
    return re.findall(r'file://([^\s";\']+\.patch)', text)


def changed(patch, d=RECIPE_DIR):
    return re.findall(r"(?m)^\+\+\+ b/(\S+)$", read(os.path.join(d, "files", patch)))


def patches_of(patches, paths, d=RECIPE_DIR):
    """Those of patches that change one of paths."""
    return [p for p in patches if set(changed(p, d)) & set(paths)]


def changes(patch, d):
    """A patch's removed and added lines, in order."""
    return [l for l in read(os.path.join(d, "files", patch)).splitlines()
            if l.startswith(("+", "-")) and not l.startswith(("+++", "---"))]


def function(text, head):
    """The function whose definition starts with head, to its closing brace."""
    start = re.search(r"(?m)^%s[^;{]*\{" % re.escape(head), text).start()
    return text[start:text.index("\n}\n", start) + 3]


def kernel_version(tree):
    """A Linux tree's VERSION.PATCHLEVEL and SUBLEVEL."""
    v = dict(re.findall(r"(?m)^(VERSION|PATCHLEVEL|SUBLEVEL) = (\d+)$", read(os.path.join(tree, "Makefile"))))
    return "%s.%s" % (v["VERSION"], v["PATCHLEVEL"]), v["SUBLEVEL"]


def blob(path):
    """A file's git blob id."""
    with open(path, "rb") as f:
        data = f.read()
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def build(tmp, name, patches, src, excerpts, d, sm8250=False):
    """Builds harness.c with src's excerpt, patched with d's patches;
    returns the program."""
    tree = os.path.join(tmp, name)
    for f, (path, _) in excerpts.items():
        os.makedirs(os.path.dirname(os.path.join(tree, path)), exist_ok=True)
        shutil.copy(os.path.join(src, f), os.path.join(tree, path))
    for p in patches:
        with open(os.path.join(d, "files", p)) as f:
            subprocess.run(["patch", "-p1", "--quiet", "--forward", "--no-backup-if-mismatch", "-d", tree],
                           stdin=f, check=True)
    (path, _), = excerpts.values()
    prog = os.path.join(tmp, name + "-harness")
    subprocess.run(shlex.split(CC) + ["-std=gnu11", "-O2", "-Wall", "-Wextra", "-Wno-unused-parameter", "-Werror",
                                      "-I", SRC, '-DMACHINE_C="%s"' % os.path.join(tree, path)]
                   + (["-DSM8250"] if sm8250 else []) + ["-o", prog, os.path.join(SRC, "harness.c")], check=True)
    return prog


def run(prog, *steps):
    """[Step(step, [(clock, freq) set in the ADSP], [what was logged], [clocks on after it])]"""
    out = subprocess.run([prog, *steps], capture_output=True, text=True, timeout=30)
    if out.returncode != 0:
        raise AssertionError("harness exited %d: %s" % (out.returncode, out.stderr.strip()))
    got = []
    for line in out.stdout.splitlines():
        if line.startswith("== "):
            got.append([line[3:], [], [], None])
        elif line.startswith("afe "):
            _, clock, freq = line.split()
            got[-1][1].append((clock, int(freq)))
        elif line.split()[0] == "on":
            got[-1][3] = line.split()[1:]
        else:
            got[-1][2].append(line)
    return [Step(*g) for g in got]


class Recipes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.recipe = read(RECIPE)

    def test_vendored_source_is_the_recipes(self):
        self.assertEqual(recipe_var(self.recipe, "SDM845_TAG"), VENDORED_TAG,
                         "the recipe builds another tag: copy its lines into tests/mi2sclk/")
        self.assertEqual(recipe_var(self.recipe, "SRCREV_machine"), VENDORED_REV)

    def test_the_flashed_kernel_has_the_fix(self):
        self.assertEqual(patches_of(recipe_patches(self.recipe), [SDM845_C]), [PATCH])
        self.assertEqual(changed(PATCH), [SDM845_C])

    # A kernel requiring linux-sdm845 that named 0011 again would apply it twice.
    def test_the_kernels_requiring_it_take_the_fix_from_it_alone(self):
        users = [p for p in sorted(glob.glob(os.path.join(RECIPE_DIR, "*.bb")))
                 if re.search(r"(?m)^require linux-sdm845_7\.1\.bb$", read(p))]
        self.assertLessEqual(set(TEST_RECIPES), set(users))
        for p in users:
            self.assertEqual(patches_of(recipe_patches(read(p)), [SDM845_C]), [], p)

    # The image installs the flashed kernel's modules, and a test kernel
    # booted with fastboot loads those: the fix reaches it from there.
    def test_the_driver_is_a_module(self):
        self.assertRegex(read(FAJITA_CFG), r"(?m)^CONFIG_SND_SOC_SDM845=m$")


class Qcm6490Recipes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.append = read(QCM_APPEND)

    def test_the_machine_applies_it(self):
        self.assertEqual(re.findall(r"(?m)^SRC_URI\S*.*%s.*$" % re.escape(QCM_PATCH), self.append),
                         ['SRC_URI:append:kario-qcm6490 = " file://%s"' % QCM_PATCH])
        self.assertEqual(changed(QCM_PATCH, QCM_KERNEL), [SM8250_C])

    def test_no_other_patch_of_the_layer_changes_sm8250(self):
        self.assertEqual(patches_of(recipe_patches(self.append), [SM8250_C], QCM_KERNEL), [QCM_PATCH])
        files = [p for p in os.listdir(os.path.join(QCM_KERNEL, "files")) if p.endswith(".patch")]
        self.assertEqual(patches_of(files, [SM8250_C], QCM_KERNEL), [QCM_PATCH])

    def test_no_other_layer_takes_it(self):
        users = []
        for path in glob.glob(os.path.join(ROOT, "meta-*", "**", "*"), recursive=True):
            if os.path.isfile(path) and not path.startswith(QCM_LAYER + os.sep):
                with open(path, "rb") as f:
                    if QCM_PATCH.encode() in f.read():
                        users.append(os.path.relpath(path, ROOT))
        self.assertEqual(users, [])

    def test_the_loudspeaker_is_on_primary_mi2s(self):
        added = "".join(l[1:] + "\n" for l in changes(QCM_TREES, QCM_KERNEL) if l.startswith("+"))
        self.assertIn('compatible = "fairphone,fp5-sndcard";', added)
        links = re.findall(r"(?ms)^\tspeaker-dai-link \{\n(.*?)^\t\};\n", added)
        self.assertEqual(len(links), 1, "one speaker link in the carriers' tree")
        self.assertRegex(links[0], r"codec \{\n\t+sound-dai = <&max98357a>;")
        self.assertRegex(links[0], r"cpu \{\n\t+sound-dai = <&q6afedai PRIMARY_MI2S_RX>;")


class Patch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = read(os.path.join(RECIPE_DIR, "files", PATCH))
        cls.head = cls.text.split("\n---\n")[0]

    def test_it_is_upstreams_cef5d087d681(self):
        self.assertTrue(self.text.startswith("From %s " % UPSTREAM))
        self.assertIn("\nFrom: Michael Auer <mick@yoxcu.de>\n", self.head)
        self.assertIn("\nSubject: [PATCH] ASoC: qcom: sdm845: Disable the quaternary MI2S bit clock on\n shutdown\n",
                      self.head)
        self.assertIn("\nSigned-off-by: Mark Brown <broonie@kernel.org>\n", self.head)
        self.assertIn("\n[ Kario: on sdm845-mainline's sdm845-7.1-rc1-r0,", self.head)
        self.assertTrue(self.head.endswith("\nUpstream-Status: Backport [v7.4-rc1: %s]" % UPSTREAM))

    def test_on_the_tags_file(self):
        self.assertEqual(re.findall(r"(?m)^diff --git a/(\S+) b/\S+\nindex (\S+) 100644$", self.text),
                         list(INDEX.items()))

    def test_the_commits_changes(self):
        self.assertEqual(changes(PATCH, RECIPE_DIR), UPSTREAM_CHANGES)


class Qcm6490Patch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = read(os.path.join(QCM_KERNEL, "files", QCM_PATCH))
        cls.head = cls.text.split("\n---\n")[0]

    def test_karios_own(self):
        self.assertTrue(self.head.startswith("From 0000000000000000000000000000000000000000 Mon Sep 17 00:00:00 2001\n"
                                             "From: The Kario Authors <dev@kario.invalid>\nDate: "))
        self.assertIn("\nSubject: [PATCH] ASoC: qcom: sm8250: Disable the MI2S bit clocks on shutdown\n", self.head)
        self.assertIn("\n[ Kario: ", self.head)
        self.assertRegex(self.head, r"\nUpstream-Status: Pending \[[^\n]*\]$")
        self.assertNotRegex(self.text, r"[\u4e00-\u9fff]")

    def test_on_6_18_54s_file(self):
        self.assertEqual(re.findall(r"(?m)^diff --git a/(\S+) b/\S+\nindex (\S+) 100644$", self.text),
                         list(QCM_INDEX.items()))

    def test_it_adds_to_the_shutdown_alone(self):
        self.assertEqual(re.findall(r"(?m)^@@ .*$", self.text),
                         ["@@ -119,6 +119,26 @@ static void sm8250_snd_shutdown(struct snd_pcm_substream *substream)"])
        self.assertEqual([l for l in changes(QCM_PATCH, QCM_KERNEL) if not l.startswith("+")], [])


class ClockCases:
    """The cases of a kernel: its speaker's port and bit clock, a port
    without one (the earpiece's); patched and pristine, its harness with
    and without the patches."""

    def assertQuiet(self, lines):
        self.assertEqual([(s.step, s.logged) for s in lines if s.logged], [], "logged")

    def test_a_sound_on_the_speaker_leaves_its_clock_off(self):
        lines = run(self.patched, "open:" + self.speaker, "close:" + self.speaker)
        self.assertEqual(lines, [Step("open " + self.speaker, [(self.clock, BCLK)], [], [self.clock]),
                                 Step("close " + self.speaker, [(self.clock, 0)], [], [])])

    def test_any_number_of_sounds(self):
        lines = run(self.patched, *["open:" + self.speaker, "close:" + self.speaker] * CYCLES)
        self.assertQuiet(lines)
        self.assertEqual([s.on for s in lines], [[self.clock], []] * CYCLES)
        self.assertEqual([s.afe for s in lines], [[(self.clock, BCLK)], [(self.clock, 0)]] * CYCLES)

    # Report 019's TFA9894 without its container file refused every start.
    def test_a_start_the_codec_refuses_leaves_it_off(self):
        lines = run(self.patched, "refused:" + self.speaker, "open:" + self.speaker, "close:" + self.speaker)
        self.assertEqual(lines[0], Step("refused " + self.speaker, [(self.clock, BCLK), (self.clock, 0)],
                                        ["error: %s: the codec's DAI refused to start" % self.speaker], []))
        self.assertEqual([s.on for s in lines[1:]], [[self.clock], []])

    # A call on the speaker and a sound during it: two front ends on the
    # back end, which the core starts with the first and stops with the last.
    def test_a_call_with_a_sound_during_it(self):
        lines = run(self.patched, *[s + self.speaker for s in ("open:", "open:", "close:", "close:")])
        self.assertQuiet(lines)
        self.assertEqual([s.on for s in lines], [[self.clock]] * 3 + [[]])
        self.assertEqual([s.afe for s in lines], [[(self.clock, BCLK)], [], [], [(self.clock, 0)]])

    def test_the_earpiece_has_no_clock_to_set(self):
        lines = run(self.patched, "open:" + self.earpiece, "close:" + self.earpiece)
        self.assertEqual(lines, [Step("open " + self.earpiece, [], [], []),
                                 Step("close " + self.earpiece, [], [], [])])

    def test_without_the_patch_the_clock_stays_on_from_the_first_sound(self):
        lines = run(self.pristine, *["open:" + self.speaker, "close:" + self.speaker] * CYCLES)
        self.assertEqual([s.on for s in lines], [[self.clock]] * (2 * CYCLES))
        self.assertEqual([s.afe for s in lines], [[(self.clock, BCLK)], []] * CYCLES)

    def test_without_the_patch_a_refused_start_leaves_it_on(self):
        self.assertEqual(run(self.pristine, "refused:" + self.speaker)[0].on, [self.clock])


class Clocks(ClockCases, unittest.TestCase):
    speaker, clock, earpiece = "QUATERNARY_MI2S_RX", "QUAD_MI2S_IBIT", "SLIMBUS_0_RX"

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="mi2s-clk-test.")
        cls.addClassCleanup(shutil.rmtree, cls.tmp)
        patches = patches_of(recipe_patches(read(RECIPE)), [SDM845_C])
        cls.patched = build(cls.tmp, "patched", patches, SRC, EXCERPTS, RECIPE_DIR)
        cls.pristine = build(cls.tmp, "pristine", [], SRC, EXCERPTS, RECIPE_DIR)

    # The primary MI2S ports share MCLK_1 and their bit clock, counted; the
    # quaternary TDM ports theirs.
    def test_the_other_ports_as_before(self):
        steps = ["open:PRIMARY_MI2S_RX", "open:PRIMARY_MI2S_TX", "close:PRIMARY_MI2S_RX", "close:PRIMARY_MI2S_TX",
                 "open:SECONDARY_MI2S_TX", "close:SECONDARY_MI2S_TX",
                 "open:QUATERNARY_TDM_RX_0", "open:QUATERNARY_TDM_TX_0", "close:QUATERNARY_TDM_RX_0",
                 "close:QUATERNARY_TDM_TX_0"]
        lines = run(self.patched, *steps)
        self.assertEqual(lines, run(self.pristine, *steps))
        self.assertQuiet(lines)
        self.assertEqual([s.on for s in lines], [["PRI_MI2S_IBIT", "MCLK_1"]] * 3 + [[]]
                         + [["SEC_MI2S_IBIT"], []] + [["QUAD_TDM_IBIT"]] * 3 + [[]])

    def test_the_speaker_beside_another_port(self):
        lines = run(self.patched, "open:QUATERNARY_MI2S_RX", "open:PRIMARY_MI2S_RX", "close:QUATERNARY_MI2S_RX",
                    "close:PRIMARY_MI2S_RX")
        self.assertEqual([s.on for s in lines], [["QUAD_MI2S_IBIT"], ["PRI_MI2S_IBIT", "QUAD_MI2S_IBIT", "MCLK_1"],
                                                 ["PRI_MI2S_IBIT", "MCLK_1"], []])


class Qcm6490Clocks(ClockCases, unittest.TestCase):
    speaker, clock, earpiece = "PRIMARY_MI2S_RX", "PRI_MI2S_IBIT", "RX_CODEC_DMA_RX_0"

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="mi2s-clk-test.")
        cls.addClassCleanup(shutil.rmtree, cls.tmp)
        patches = patches_of(recipe_patches(read(QCM_APPEND)), [SM8250_C], QCM_KERNEL)
        cls.patched = build(cls.tmp, "patched", patches, QCM_SRC, QCM_EXCERPTS, QCM_KERNEL, sm8250=True)
        cls.pristine = build(cls.tmp, "pristine", [], QCM_SRC, QCM_EXCERPTS, QCM_KERNEL, sm8250=True)

    def test_each_mi2s_port_releases_its_own_clock(self):
        lines = run(self.patched, "open:PRIMARY_MI2S_RX", "open:SECONDARY_MI2S_RX", "open:TERTIARY_MI2S_RX",
                    "close:SECONDARY_MI2S_RX", "close:PRIMARY_MI2S_RX", "close:TERTIARY_MI2S_RX")
        self.assertQuiet(lines)
        self.assertEqual([s.on for s in lines], [["PRI_MI2S_IBIT"], ["PRI_MI2S_IBIT", "SEC_MI2S_IBIT"],
                                                 ["PRI_MI2S_IBIT", "SEC_MI2S_IBIT", "TER_MI2S_IBIT"],
                                                 ["PRI_MI2S_IBIT", "TER_MI2S_IBIT"], ["TER_MI2S_IBIT"], []])


class Qcm6490Pin(unittest.TestCase):
    def setUp(self):
        if not KARIO:
            self.skipTest("no kario checkout")

    def test_karios_kernel_tree_is_the_excerpts_commit(self):
        ks = read(os.path.join(KARIO, "tools", "kernel-src.py"))
        self.assertEqual(recipe_var(ks, "COMMIT"), QCM_REV,
                         "kario's linux-yocto moved: copy its lines into tests/mi2sclk/linux-yocto-6.18/")
        self.assertEqual(recipe_var(ks, "RECIPE"), QCM_RECIPE)


class TreeCases:
    """Given a Linux tree at the kernel (kernel, LINUX's key): the excerpt
    (src's) is its lines, the patch takes its file to the patch's blob,
    and the code around the driver works as the harness has it."""

    def setUp(self):
        self.linux = LINUX.get(self.kernel)
        if not self.linux:
            self.skipTest("no Linux tree at %s given" % self.kernel)

    def source(self, path):
        return read(os.path.join(self.linux, path))

    def test_the_excerpt_is_the_trees_lines(self):
        for f, (path, ranges) in self.excerpts.items():
            with open(os.path.join(self.linux, path)) as src:
                lines = src.readlines()
            want = "\n".join("".join(lines[a - 1:b]) for a, b in ranges)
            self.assertTrue(read(os.path.join(self.src, f)).endswith("\n\n" + want), f + " is not the tree's lines")

    def test_the_patch_takes_the_trees_file_to_its_blob(self):
        (path, index), = self.index.items()
        old, new = index.split("..")
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.dirname(os.path.join(tmp, path)))
            shutil.copy(os.path.join(self.linux, path), os.path.join(tmp, path))
            self.assertTrue(blob(os.path.join(tmp, path)).startswith(old))
            with open(os.path.join(self.patch_dir, "files", self.patch)) as f:
                subprocess.run(["patch", "-p1", "--quiet", "--fuzz=0", "--no-backup-if-mismatch", "-d", tmp],
                               stdin=f, check=True)
            self.assertTrue(blob(os.path.join(tmp, path)).startswith(new))

    def test_the_core_starts_and_stops_a_back_end_as_the_harness_does(self):
        pcm = self.source("sound/soc/soc-pcm.c")

        def before(func, *calls):
            body = function(pcm, func)
            at = [body.index(c) for c in calls]
            self.assertEqual(at, sorted(at), func)

        before("static int __soc_pcm_open(", "ret = snd_soc_link_startup(substream);",
               "ret = snd_soc_dai_startup(dai, substream);", "soc_pcm_clean(rtd, substream, 1);")
        before("static int soc_pcm_clean(", "snd_soc_dai_shutdown(dai, substream, rollback);",
               "snd_soc_link_shutdown(substream, rollback);")
        self.assertIn("if (be->dpcm[stream].users++ != 0)", function(pcm, "int dpcm_be_dai_startup("))
        self.assertIn("if (--be->dpcm[stream].users != 0)", function(pcm, "void dpcm_be_dai_stop("))
        link = self.source("sound/soc/soc-link.c")
        self.assertIn("if (ret == 0)\n\t\tsoc_link_mark_push(rtd, substream, startup);",
                      function(link, "int snd_soc_link_startup("))
        self.assertIn("if (rollback && !soc_link_mark_match(rtd, substream, startup))\n\t\treturn;",
                      function(link, "void snd_soc_link_shutdown("))

    # Each set_sysclk of a CPU DAI is one clock set in the ADSP, enabled
    # unless its frequency is 0; nothing in the kernel counts them.
    def test_q6afe_sets_the_clock_as_the_harness_does(self):
        cases = ["case Q6AFE_LPASS_CLK_ID_PRI_MI2S_IBIT ... Q6AFE_LPASS_CLK_ID_QUI_MI2S_OSR:",
                 "case Q6AFE_LPASS_CLK_ID_MCLK_1 ... Q6AFE_LPASS_CLK_ID_INT_MCLK_1:",
                 "case Q6AFE_LPASS_CLK_ID_PRI_TDM_IBIT ... Q6AFE_LPASS_CLK_ID_QUIN_TDM_EBIT:"]
        afe = function(self.source("sound/soc/qcom/qdsp6/q6afe.c"), "int q6afe_port_set_sysclk(")
        for case in cases:
            self.assertRegex(afe, re.escape(case) + r"\n(?:\tcase [^\n]*\n)*\t\tcset\.clk_set_minor_version")
        self.assertRegex(afe, r"cset\.enable = !!freq;\n\t\tret = q6afe_set_lpass_clock_v2\(port, &cset\);")
        dai = function(self.source("sound/soc/qcom/qdsp6/q6afe-dai.c"), "static int q6afe_mi2s_set_sysclk(")
        for case in cases:
            self.assertRegex(dai, re.escape(case) + r"\n(?:\tcase [^\n]*\n)*\t\treturn q6afe_port_set_sysclk\(port, clk_id,")

    def test_the_harness_values_are_the_trees(self):
        fake = re.findall(r"(?m)^#define (\w+)\s+(\w+)$", read(os.path.join(SRC, "fake-kernel.h")))
        ports = self.source("include/dt-bindings/sound/qcom,q6dsp-lpass-ports.h")
        clocks = self.source("sound/soc/qcom/qdsp6/q6afe.h")
        checked = 0
        for name, value in fake:
            if name.startswith("Q6AFE_LPASS_CLK_ID_"):
                self.assertRegex(clocks, r"(?m)^#define %s\s+%s\s*$" % (name, value))
            elif re.match(r"(SLIMBUS|PRIMARY|SECONDARY|TERTIARY|QUATERNARY|RX_CODEC)_", name):
                self.assertRegex(ports, r"(?m)^#define %s\s+%s\s*$" % (name, value))
            else:
                continue
            checked += 1
        self.assertEqual(checked, 19)

    def test_the_driver_runs_them_on_its_back_ends(self):
        text = self.source(self.machine_c)
        ops = text[text.index("static const struct snd_soc_ops %s_be_ops = {" % self.driver):]
        ops = ops[:ops.index("\n};\n") + 1]
        self.assertIn("\t.startup = %s_snd_startup,\n" % self.driver, ops)
        self.assertIn("\t.shutdown = %s_snd_shutdown,\n" % self.driver, ops)
        self.assertIn("link->ops = &%s_be_ops;" % self.driver, text)


class Tree(TreeCases, unittest.TestCase):
    kernel, src, excerpts, index = "7.1", SRC, EXCERPTS, INDEX
    machine_c, driver, patch, patch_dir = SDM845_C, "sdm845", PATCH, RECIPE_DIR

    def test_the_6ts_speaker_is_quaternary_mi2s(self):
        dts = "arch/arm64/boot/dts/qcom/"
        common = self.source(dts + "sdm845-oneplus-common.dtsi")
        link = common[common.index("speaker_playback_dai: speaker-dai-link {"):]
        link = link[:link.index("\n\t};\n")]
        self.assertIn("sound-dai = <&q6afedai QUATERNARY_MI2S_RX>;", link)
        fajita = self.source(dts + "sdm845-oneplus-fajita.dts")
        self.assertRegex(fajita, r"(?m)^&speaker_playback_dai \{\n\tcodec \{\n\t\tsound-dai = <&tfa9894_codec 0>;")


class Qcm6490Tree(TreeCases, unittest.TestCase):
    kernel, src, excerpts, index = "6.18", QCM_SRC, QCM_EXCERPTS, QCM_INDEX
    machine_c, driver, patch, patch_dir = SM8250_C, "sm8250", QCM_PATCH, QCM_KERNEL

    def test_it_is_6_18_54(self):
        self.assertEqual(".".join(kernel_version(self.linux)), QCM_VERSION)

    def test_the_phones_card_is_this_drivers(self):
        self.assertIn('{ .compatible = "fairphone,fp5-sndcard",', self.source(SM8250_C))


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
