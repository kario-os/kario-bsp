#!/usr/bin/env python3
"""Test the SLIMbus channel removal, upstream's 099460e42aa8 in the 6T's
kernel, linux-sdm845, without a phone.

Report 019b (the OnePlus 6T): after a call, the ADSP's sleep count stopped
for good; unbinding the sound card and the SLIMbus controller and turning
Bluetooth off did not bring it back, a reboot did. At the recipe's tag the
Qualcomm NGD, the controller through which the AP uses the SLIMbus whose
manager is the ADSP, has enable_stream and no disable_stream: a stream's
start defines and activates its channels in the manager
(SLIM_USR_MC_DEF_ACT_CHAN), and the core's messages that would remove them
at its stop are core messages, which the NGD drops. A call's streams, the
WCD9340's RX and TX ports on the SLIMbus back ends, earpiece or speaker,
leave their channels active in the ADSP from the first call until a
reboot. Upstream's 099460e42aa8 (v7.4-rc1) adds disable_stream: a channel
control message that removes them, then a reconfiguration.

Checked: the recipe (the flashed kernel applies 0012, its only patch of
the files tests/slimchan/ has lines of, in a SRC_URI line of its own; the
kernels requiring it none, so 0012 once there too); 0012 is upstream's
commit on the tag's files; the tag's SLIMbus core, NGD and WCD934x stream code
(tests/slimchan/) with the recipe's patches, probed, and a call's streams
(the codec's DAIs' hw_params, trigger and hw_free) run on a fake bus
manager that keeps the channels the NGD's messages activate and remove:
with the patch no channel is active after a stop, after any number of
calls, after a pause; two channels on a port group removed together; the
start as before; the controller's runtime PM votes back to 0 after each
step. Without it the channels stay active from the first call on, while
the AP's votes are back to 0: the ADSP's side, which no unbind clears.
Given a Linux tree at the 6T's tag: the excerpts are its lines, the patch
takes its files to the blobs the patch names, the harness's values and the
machine driver's channel map are the tree's, the codec's DAI ops, hw_params
and mixer controls and the NGD's probe do what the harness does in their
place, and the 6T's SLIMbus back ends are on the WCD9340's AIF1 DAIs.

    slim-chan-test.py [<linux tree>]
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
SRC = os.path.join(HERE, "slimchan")
LAYER = os.path.join(ROOT, "meta-kario-sdm845")
RECIPE_DIR = os.path.join(LAYER, "recipes-kernel", "linux")
RECIPE = os.path.join(RECIPE_DIR, "linux-sdm845_7.1.bb")
TEST_RECIPES = [os.path.join(RECIPE_DIR, "linux-sdm845-%s_7.1.bb" % k) for k in ("alctest", "sleeptest")]
NGD_C = "drivers/slimbus/qcom-ngd-ctrl.c"
SLIMBUS_H = "drivers/slimbus/slimbus.h"
STREAM_C = "drivers/slimbus/stream.c"
MESSAGING_C = "drivers/slimbus/messaging.c"
LINUX_SLIMBUS_H = "include/linux/slimbus.h"
WCD934X_C = "sound/soc/codecs/wcd934x.c"
SDM845_C = "sound/soc/qcom/sdm845.c"
PATCH = "0012-slimbus-qcom-ngd-ctrl-Implement-disable_stream-callback.patch"
UPSTREAM = "099460e42aa8c2ff941d2650a047937073ef9f7f"
# tests/slimchan/'s excerpts: these lines of these files at this tag.
VENDORED_TAG = "sdm845-7.1-rc1-r0"
VENDORED_REV = "85f1df2a4ec71d7a91dd95a7a49f889d1595ffa8"
EXCERPTS = {
    NGD_C: (NGD_C, [(1, 178), (527, 622), (761, 1130), (1601, 1675)]),
    MESSAGING_C: (MESSAGING_C, [(1, 177)]),
    STREAM_C: (STREAM_C, [(1, 492)]),
    SLIMBUS_H: (SLIMBUS_H, [(1, 453)]),
    LINUX_SLIMBUS_H: (LINUX_SLIMBUS_H, [(1, 212)]),
    "sound/soc/codecs/wcd934x-chs.c": (WCD934X_C, [(41, 50), (81, 91), (310, 310), (330, 407), (495, 499)]),
    "sound/soc/codecs/wcd934x-slim.c": (WCD934X_C, [(1693, 1770), (1857, 1938)]),
}
EXCERPTED = sorted({path for path, _ in EXCERPTS.values()})
# 0012's index lines: the files at the tag and as the patch leaves them.
INDEX = {NGD_C: "1ed6be6e85d2..886c0aebc51e", SLIMBUS_H: "00a7f112574b..30899a6ba909"}
# The sha256 of the commit's 90 added lines, joined by newlines, from
# https://git.kernel.org/torvalds/p/099460e42aa8c2ff941d2650a047937073ef9f7f
UPSTREAM_CHANGES = "39499a51872c0eac9793bbb5995e6b6d91be76fb0f9d8e2998eaf892873d4b8e"

CYCLES = 100
CC = os.environ.get("CC", "cc")
# The Linux tree given, at the 6T's tag.
LINUX = None

Step = collections.namedtuple("Step", "step adsp logged active ports pm")

# A call's streams, as the 019b logs have them: the earpiece's or the
# speaker's downlink on the codec's RX0, the microphone on its TX7.
ROUTE = ["route:AIF1_PB:RX0", "route:AIF1_CAP:TX7"]
CALL = ["open:AIF1_PB", "open:AIF1_CAP", "start:AIF1_PB", "start:AIF1_CAP",
        "stop:AIF1_PB", "stop:AIF1_CAP", "close:AIF1_PB", "close:AIF1_CAP"]
START_PB = ["CONNECT_SINK la 0c port 16 ch 144", "DEF_ACT_CHAN la 0c ch 144", "RECONFIG_NOW la 0c"]
START_CAP = ["CONNECT_SRC la 0c port 7 ch 135", "DEF_ACT_CHAN la 0c ch 135", "RECONFIG_NOW la 0c"]
STOP_PB = ["CHAN_CTRL remove la 0c ch 144", "RECONFIG_NOW la 0c", "DISCONNECT_PORT la 0c port 16"]
STOP_CAP = ["CHAN_CTRL remove la 0c ch 135", "RECONFIG_NOW la 0c", "DISCONNECT_PORT la 0c port 7"]


def read(path):
    with open(path) as f:
        return f.read()


def recipe_var(text, name):
    m = re.search(r'^%s = "([^"]*)"' % re.escape(name), text, re.M)
    return m.group(1) if m else None


def recipe_patches(text):
    return re.findall(r'file://([^\s";\']+\.patch)', text)


def changed(patch):
    return re.findall(r"(?m)^\+\+\+ b/(\S+)$", read(os.path.join(RECIPE_DIR, "files", patch)))


def patches_of(patches, paths):
    """Those of patches that change one of paths."""
    return [p for p in patches if set(changed(p)) & set(paths)]


def changes(patch):
    """A patch's removed and added lines, in order."""
    return [l for l in read(os.path.join(RECIPE_DIR, "files", patch)).splitlines()
            if l.startswith(("+", "-")) and not l.startswith(("+++", "---"))]


def function(text, head):
    """The function whose definition starts with head, to its closing brace."""
    start = re.search(r"(?m)^%s[^;{]*\{" % re.escape(head), text).start()
    return text[start:text.index("\n}\n", start) + 3]


def kernel_version(tree):
    v = dict(re.findall(r"(?m)^(VERSION|PATCHLEVEL) = (\d+)$", read(os.path.join(tree, "Makefile"))))
    return "%s.%s" % (v["VERSION"], v["PATCHLEVEL"])


def blob(path):
    """A file's git blob id."""
    with open(path, "rb") as f:
        data = f.read()
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def build(tmp, name, patches):
    """Builds harness.c with the excerpts, patched with patches; returns the
    program. The excerpts' other headers are empty: fake-kernel.h has
    what they would declare."""
    tree = os.path.join(tmp, name)
    for f in list(EXCERPTS) + ["harness.c", "fake-kernel.h"]:
        os.makedirs(os.path.dirname(os.path.join(tree, f)), exist_ok=True)
        shutil.copy(os.path.join(SRC, f), os.path.join(tree, f))
    for p in patches:
        with open(os.path.join(RECIPE_DIR, "files", p)) as f:
            subprocess.run(["patch", "-p1", "--quiet", "--forward", "--no-backup-if-mismatch", "-d", tree],
                           stdin=f, check=True)
    stubs = os.path.join(tree, "stubs")
    for f in EXCERPTS:
        for header in re.findall(r"(?m)^#include <([^>]+)>", read(os.path.join(tree, f))):
            if header != "linux/slimbus.h":
                os.makedirs(os.path.dirname(os.path.join(stubs, header)), exist_ok=True)
                open(os.path.join(stubs, header), "w").close()
    prog = os.path.join(tmp, name + "-harness")
    subprocess.run(shlex.split(CC) + ["-std=gnu11", "-O2", "-Wall", "-Wextra", "-Werror", "-Wno-unused-parameter",
                                      "-Wno-sign-compare", "-Wno-missing-field-initializers",
                                      "-Wno-unused-const-variable", "-I", os.path.join(tree, "include"),
                                      "-I", stubs, "-o", prog, os.path.join(tree, "harness.c")], check=True)
    return prog


def run(prog, *steps):
    """[Step(step, [messages the manager received], [what was logged],
    [channels active in the manager], [port:channel connected], runtime PM votes)],
    the first the probe."""
    out = subprocess.run([prog, *steps], capture_output=True, text=True, timeout=60)
    if out.returncode != 0:
        raise AssertionError("harness exited %d: %s" % (out.returncode, out.stderr.strip()))
    got = []
    for line in out.stdout.splitlines():
        word = line.split()[0]
        if line.startswith("== "):
            got.append([line[3:], [], [], None, None, None])
        elif word == "adsp":
            got[-1][1].append(line[5:])
        elif word == "active":
            got[-1][3] = [int(c) for c in line.split()[1:]]
        elif word == "ports":
            got[-1][4] = line.split()[1:]
        elif word == "pm":
            got[-1][5] = int(line.split()[1])
        else:
            got[-1][2].append(line)
    return [Step(*g) for g in got]


class Recipes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.recipe = read(RECIPE)

    def test_vendored_source_is_the_recipes(self):
        self.assertEqual(recipe_var(self.recipe, "SDM845_TAG"), VENDORED_TAG,
                         "the recipe builds another tag: copy its lines into tests/slimchan/")
        self.assertEqual(recipe_var(self.recipe, "SRCREV_machine"), VENDORED_REV)

    def test_the_flashed_kernel_has_the_fix(self):
        self.assertEqual(patches_of(recipe_patches(self.recipe), EXCERPTED), [PATCH])
        self.assertEqual(changed(PATCH), [NGD_C, SLIMBUS_H])

    # Its own line, so that other changes to the list merge around it.
    def test_in_a_src_uri_line_of_its_own(self):
        self.assertEqual(re.findall(r"(?m)^.*%s.*$" % re.escape(PATCH), self.recipe),
                         ['SRC_URI += "file://%s"' % PATCH])

    # A kernel requiring linux-sdm845 that named 0012 again would apply it twice.
    def test_the_kernels_requiring_it_take_the_fix_from_it_alone(self):
        users = [p for p in sorted(glob.glob(os.path.join(RECIPE_DIR, "*.bb")))
                 if re.search(r"(?m)^require linux-sdm845_7\.1\.bb$", read(p))]
        self.assertLessEqual(set(TEST_RECIPES), set(users))
        for p in users:
            self.assertEqual(patches_of(recipe_patches(read(p)), EXCERPTED), [], p)


class Patch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = read(os.path.join(RECIPE_DIR, "files", PATCH))
        cls.head = cls.text.split("\n---\n")[0]

    def test_it_is_upstreams_099460e42aa8(self):
        self.assertTrue(self.text.startswith("From %s " % UPSTREAM))
        self.assertIn("\nFrom: Viken Dadhaniya <viken.dadhaniya@oss.qualcomm.com>\n", self.head)
        self.assertIn("\nSubject: [PATCH] slimbus: qcom-ngd-ctrl: Implement disable_stream callback\n", self.head)
        self.assertIn("\nSigned-off-by: Greg Kroah-Hartman <gregkh@linuxfoundation.org>\n", self.head)
        self.assertIn("\n[ Kario: on sdm845-mainline's sdm845-7.1-rc1-r0,", self.head)
        self.assertTrue(self.head.endswith("\nUpstream-Status: Backport [v7.4-rc1: %s]" % UPSTREAM))
        self.assertNotRegex(self.text, r"[^\x00-\x7f]")

    def test_on_the_tags_files(self):
        self.assertEqual(re.findall(r"(?m)^diff --git a/(\S+) b/\S+\nindex (\S+) 100644$", self.text),
                         list(INDEX.items()))

    def test_the_commits_changes(self):
        lines = changes(PATCH)
        self.assertEqual(len(lines), 90)
        self.assertEqual([l for l in lines if not l.startswith("+")], [])
        self.assertEqual(hashlib.sha256("\n".join(lines).encode()).hexdigest(), UPSTREAM_CHANGES)


class Channels(unittest.TestCase):
    """The tag's code with the recipe's patches (patched) and without
    (pristine), probed, then running a call's streams."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="slim-chan-test.")
        cls.addClassCleanup(shutil.rmtree, cls.tmp)
        patches = patches_of(recipe_patches(read(RECIPE)), EXCERPTED)
        cls.patched = build(cls.tmp, "patched", patches)
        cls.pristine = build(cls.tmp, "pristine", [])

    def assertQuiet(self, lines):
        self.assertEqual([(s.step, s.logged) for s in lines[1:] if s.logged], [], "logged")

    def test_the_controller_removes_the_channels(self):
        probe = run(self.patched)[0]
        self.assertEqual(probe, Step("probe", [], ["ops enable_stream disable_stream"], [], [], 0))

    def test_a_call_leaves_no_channel_active(self):
        lines = run(self.patched, *ROUTE + CALL)[3:]
        self.assertEqual(lines, [
            Step("open:AIF1_PB", [], [], [], [], 0),
            Step("open:AIF1_CAP", [], [], [], [], 0),
            Step("start:AIF1_PB", START_PB, [], [144], ["16:144"], 0),
            Step("start:AIF1_CAP", START_CAP, [], [135, 144], ["7:135", "16:144"], 0),
            Step("stop:AIF1_PB", STOP_PB, [], [135], ["7:135"], 0),
            Step("stop:AIF1_CAP", STOP_CAP, [], [], [], 0),
            Step("close:AIF1_PB", [], [], [], [], 0),
            Step("close:AIF1_CAP", [], [], [], [], 0)])

    # Each call takes 12 transaction ids of the 255: these wrap around.
    def test_any_number_of_calls(self):
        lines = run(self.patched, *ROUTE + CALL * CYCLES)
        self.assertQuiet(lines)
        calls = [lines[3 + i * len(CALL):3 + (i + 1) * len(CALL)] for i in range(CYCLES)]
        for call in calls:
            self.assertEqual([s.adsp for s in call], [[], [], START_PB, START_CAP, STOP_PB, STOP_CAP, [], []])
            self.assertEqual([s.active for s in call], [[], [], [144], [135, 144], [135], [], [], []])
        self.assertEqual({s.pm for s in lines}, {0})

    def test_two_channels_on_a_port_group(self):
        lines = run(self.patched, "route:AIF1_PB:RX0", "route:AIF1_PB:RX1", "open:AIF1_PB", "start:AIF1_PB",
                    "stop:AIF1_PB", "close:AIF1_PB")
        self.assertQuiet(lines)
        self.assertEqual(lines[4].adsp, ["CONNECT_SINK la 0c port 16 ch 144", "CONNECT_SINK la 0c port 17 ch 145",
                                         "DEF_ACT_CHAN la 0c ch 144 145", "RECONFIG_NOW la 0c"])
        self.assertEqual(lines[4].active, [144, 145])
        self.assertEqual(lines[5].adsp, ["CHAN_CTRL remove la 0c ch 144 145", "RECONFIG_NOW la 0c",
                                         "DISCONNECT_PORT la 0c port 16", "DISCONNECT_PORT la 0c port 17"])
        self.assertEqual(lines[5].active, [])

    def test_a_pause_removes_them_and_its_release_brings_them_back(self):
        lines = run(self.patched, "route:AIF1_PB:RX0", "open:AIF1_PB", "start:AIF1_PB", "pause:AIF1_PB",
                    "release:AIF1_PB", "stop:AIF1_PB")
        self.assertQuiet(lines)
        self.assertEqual([s.adsp for s in lines[3:]], [START_PB, STOP_PB, START_PB, STOP_PB])
        self.assertEqual([s.active for s in lines[3:]], [[144], [], [144], []])

    def test_the_start_as_before(self):
        steps = ROUTE + CALL[:4]
        self.assertEqual(run(self.patched, *steps)[1:], run(self.pristine, *steps)[1:])

    def test_without_the_patch_the_controller_cannot_remove_them(self):
        self.assertEqual(run(self.pristine)[0].logged, ["ops enable_stream"])

    # The runtime PM votes come back: the AP's side lets the controller
    # suspend, which does not remove the channels from the ADSP.
    def test_without_the_patch_the_channels_stay_active_from_the_first_call(self):
        lines = run(self.pristine, *ROUTE + CALL * CYCLES)
        self.assertQuiet(lines)
        calls = [lines[3 + i * len(CALL):3 + (i + 1) * len(CALL)] for i in range(CYCLES)]
        self.assertEqual([s.adsp for s in calls[0]], [[], [], START_PB, START_CAP, ["DISCONNECT_PORT la 0c port 16"],
                                                      ["DISCONNECT_PORT la 0c port 7"], [], []])
        self.assertEqual([s.active for s in calls[0]], [[], [], [144], [135, 144], [135, 144], [135, 144],
                                                         [135, 144], [135, 144]])
        for call in calls[1:]:
            self.assertEqual([s.adsp for s in call], [s.adsp for s in calls[0]])
            self.assertEqual([s.active for s in call], [[135, 144]] * len(CALL))
        self.assertEqual(lines[-1].ports, [])
        self.assertEqual({s.pm for s in lines}, {0})


class Tree(unittest.TestCase):
    """Given a Linux tree at the 6T's tag: the excerpts are its lines, the
    patch takes its files to the patch's blobs, and the code around the
    excerpts works as the harness has it."""

    def setUp(self):
        if not LINUX:
            self.skipTest("no Linux tree at 7.1 given")

    def source(self, path):
        return read(os.path.join(LINUX, path))

    def test_the_excerpts_are_the_trees_lines(self):
        for f, (path, ranges) in EXCERPTS.items():
            with open(os.path.join(LINUX, path)) as src:
                lines = src.readlines()
            want = "\n".join("".join(lines[a - 1:b]) for a, b in ranges)
            self.assertTrue(read(os.path.join(SRC, f)).endswith("\n\n" + want), f + " is not the tree's lines")

    def test_the_patch_takes_the_trees_files_to_their_blobs(self):
        with tempfile.TemporaryDirectory() as tmp:
            for path, index in INDEX.items():
                os.makedirs(os.path.dirname(os.path.join(tmp, path)), exist_ok=True)
                shutil.copy(os.path.join(LINUX, path), os.path.join(tmp, path))
                self.assertTrue(blob(os.path.join(tmp, path)).startswith(index.split("..")[0]), path)
            with open(os.path.join(RECIPE_DIR, "files", PATCH)) as f:
                subprocess.run(["patch", "-p1", "--quiet", "--fuzz=0", "--no-backup-if-mismatch", "-d", tmp],
                               stdin=f, check=True)
            for path, index in INDEX.items():
                self.assertTrue(blob(os.path.join(tmp, path)).startswith(index.split("..")[1]), path)

    def test_the_harness_values_are_the_trees(self):
        fake = re.findall(r"(?m)^#define (\w+)\s+(\d+)$", read(os.path.join(SRC, "fake-kernel.h")))
        errno = self.source("include/uapi/asm-generic/errno-base.h") + self.source("include/uapi/asm-generic/errno.h")
        where = [(r"E[A-Z]+$", errno),
                 (r"SNDRV_PCM_TRIGGER_", self.source("include/sound/pcm.h")),
                 (r"SLIMBUS_NAME_SIZE$", self.source("include/linux/mod_devicetable.h")),
                 (r"AIF\d_", self.source("include/dt-bindings/sound/qcom,wcd934x.h"))]
        checked = 0
        for name, value in fake:
            for pattern, text in where:
                if re.match(pattern, name):
                    self.assertTrue(re.search(r"(?m)^#define\s+%s\s+%s\b" % (name, value), text),
                                    "%s is not %s in the tree" % (name, value))
                    checked += 1
        self.assertEqual(checked, 21)
        self.assertIn(("SNDRV_PCM_STREAM_PLAYBACK", "0"), fake)
        self.assertIn(("SNDRV_PCM_STREAM_CAPTURE", "1"), fake)
        self.assertIn("\tSNDRV_PCM_STREAM_PLAYBACK = 0,\n\tSNDRV_PCM_STREAM_CAPTURE,\n",
                      self.source("include/uapi/sound/asound.h"))

    def test_the_machine_drivers_channel_map_is_the_harness(self):
        harness = read(os.path.join(SRC, "harness.c"))
        init = function(self.source(SDM845_C), "static int sdm845_dai_init(")
        for name in ("rx_ch", "tx_ch"):
            want = re.search(r"static const unsigned int %s\[\] = \{([^}]*)\};" % name, harness).group(1)
            got = re.search(r"unsigned int %s\[SLIM_MAX_[RT]X_PORTS\] = \{([^}]*)\};" % name, init)
            self.assertIsNotNone(got, name)
            self.assertEqual(re.findall(r"\d+", got.group(1)), re.findall(r"\d+", want), name)
        self.assertRegex(init, r"snd_soc_dai_set_channel_map\(codec_dai,\s*ARRAY_SIZE\(tx_ch\),\s*tx_ch,"
                               r"\s*ARRAY_SIZE\(rx_ch\),\s*rx_ch\);")

    # The harness's open is hw_params' SLIMbus part, after it sets the rate
    # and width; its route the mixer controls' list_add_tail; its probe's
    # port table and lists the codec's probe's.
    def test_the_codec_does_what_the_harness_does_in_its_place(self):
        wcd = self.source(WCD934X_C)
        ops = wcd[wcd.index("static const struct snd_soc_dai_ops wcd934x_dai_ops = {"):]
        ops = ops[:ops.index("\n};\n")]
        for op in ("hw_params", "hw_free", "trigger", "set_channel_map"):
            self.assertIn("\t.%s = wcd934x_%s,\n" % (op, op), ops)
        hw = function(wcd, "static int wcd934x_hw_params(")
        self.assertEqual(hw.count("wcd->dai[dai->id].sconfig.bps = params_width(params);"), 2)
        self.assertTrue(hw.endswith("\twcd->dai[dai->id].sconfig.rate = params_rate(params);\n\n"
                                    "\treturn wcd934x_slim_set_hw_params(wcd, &wcd->dai[dai->id], substream->stream);\n}\n"))
        self.assertIn("list_add_tail(&wcd->rx_chs[port_id].list,\n\t\t\t\t      &wcd->dai[aif_id].slim_ch_list);", wcd)
        self.assertIn("list_add_tail(&wcd->tx_chs[port_id].list,\n\t\t\t\t      &wcd->dai[dai_id].slim_ch_list);", wcd)
        self.assertIn("memcpy(wcd->rx_chs, wcd934x_rx_chs, sizeof(wcd934x_rx_chs));\n"
                      "\tmemcpy(wcd->tx_chs, wcd934x_tx_chs, sizeof(wcd934x_tx_chs));", wcd)
        self.assertIn("INIT_LIST_HEAD(&wcd->dai[i].slim_ch_list);", wcd)

    # The harness's of_qcom_slim_ngd_register() stands for the NGD device's
    # probe and the controller's registration.
    def test_the_ngd_does_what_the_harness_does_in_its_place(self):
        ngd = self.source(NGD_C)
        probe = function(ngd, "static int qcom_slim_ngd_probe(")
        self.assertIn("ctrl->ctrl.dev = dev;", probe)
        self.assertIn("platform_set_drvdata(pdev, ctrl);", probe)
        self.assertIn("idr_init(&ctrl->tid_idr);", function(self.source("drivers/slimbus/core.c"),
                                                              "int slim_register_controller("))
        self.assertRegex(ngd, r"(?m)^static int qcom_slim_ngd_ssr_notify\(struct notifier_block \*nb,\n"
                              r"\s+unsigned long action,\n\s+void \*data\)$")
        self.assertRegex(ngd, r"(?m)^static void slim_pd_status\(int state, char \*svc_path, void \*priv\)$")
        self.assertRegex(ngd, r"(?m)^static int of_qcom_slim_ngd_register\(struct device \*parent,\n"
                              r"\s+struct qcom_slim_ngd_ctrl \*ctrl\)$")

    def test_the_6ts_slimbus_back_ends_are_on_the_codecs_aif1(self):
        common = self.source("arch/arm64/boot/dts/qcom/sdm845-oneplus-common.dtsi")
        for port, dai in (("SLIMBUS_0_RX", 0), ("SLIMBUS_0_TX", 1)):
            self.assertRegex(common, r"cpu \{\n\t+sound-dai = <&q6afedai %s>;\n\t+\};\n\n\t+platform \{\n"
                                     r"[^}]*\};\n\n\t+codec \{\n\t+sound-dai = <&wcd9340 %d>;" % (port, dai))
        self.assertIn('compatible = "qcom,slim-ngd-v2.1.0";', self.source("arch/arm64/boot/dts/qcom/sdm845.dtsi"))


if __name__ == "__main__":
    while len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        arg = sys.argv.pop(1)
        if os.path.isfile(os.path.join(arg, "Makefile")) and kernel_version(arg) == "7.1":
            LINUX = arg
        else:
            sys.exit("%s: not a Linux tree at 7.1" % arg)
    unittest.main()
