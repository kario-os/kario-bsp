#!/usr/bin/env python3
"""Test that calls and SMS wake a suspended QCM6490 phone, GLINK's channels
being wakeup-capable in its kernel, without a phone.

phone-qcom-wake's udev rule (meta-kario-qcom) writes "enabled" into
power/wakeup of the modem's IPCRTR channel, the GLINK rpmsg device QRTR
runs on: every call, SMS and QMI indication comes over it. The 6T's
kernel, sdm845-mainline's fork, makes every GLINK channel wakeup-capable,
enabling none, and each message on an enabled one a hard wakeup event
(Casey Connolly's e4766e848a63). linux-yocto 6.18, the QCM6490 phones'
kernel, has neither call (nor has mainline, v7.4-rc7 included): the
channel has no power/wakeup, the rule enables nothing, and a suspended
phone hears of a call or an SMS only at its next timed wake (kario's
28-battery.md §13.2). The machine's append applies the commit as 0012.

Checked: the recipes (0012 for kario-qcm6490 alone, on qemuarm64's
linux-yocto, the only patch of the layer touching rpmsg, named by no other
layer; the 6T's kernel at the fork's tag, with no rpmsg patch; the machine
installs the rule for its modem); the patch (the fork's commit, its author
and changed lines, on 6.18.54's file); and 6.18.54's code
(tests/glinkwake/linux-yocto-6.18/, its excerpt) with the append's rpmsg
patches and without, built into tests/glinkwake/harness.c over the wakeup
core: with the patch a channel the modem opens has power/wakeup,
"disabled"; the rule, for the machine's modem, enables IPCRTR alone; each
whole message on it is then one wakeup event, which ends s2idle; the other
channels, a channel without the rule and a failed registration wake
nothing. The rule leaves the ADSP's PMIC_RTR_ADSP_APPS off, where its
battery manager's notifications and replies come, and a message there
wakes nothing (a charger wakes the phone by the battery manager's device,
charger-wake-test.py). Without it no channel has power/wakeup, the rule's
write fails and a message reaches QRTR without waking the phone. Given a
kario checkout: its kernel tree pin is the excerpt's commit. Given a Linux
tree at 6.18.54 (told apart from the 6T's by its version): the excerpt is
its lines, the patch applies to its file with neither offset nor fuzz,
and the wakeup core, the rpmsg devices' names, the SMEM edge and its
interrupt, and sc7280.dtsi's modem and ADSP are as the harness has them.
Given one at the 6T's tag: its GLINK has the patch's lines.

    glink-wake-test.py [<kario checkout>] [<linux tree>...]
"""
import fnmatch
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
SRC = os.path.join(HERE, "glinkwake")
QCM_LAYER = os.path.join(ROOT, "meta-kario-qcm6490")
QCM_KERNEL = os.path.join(QCM_LAYER, "recipes-kernel", "linux")
QCM_APPEND = os.path.join(QCM_KERNEL, "linux-yocto_%.bbappend")
QCM_MACHINE = os.path.join(QCM_LAYER, "conf", "machine", "kario-qcm6490.conf")
QCM_PATCH = "0012-rpmsg-glink-Make-the-channels-wakeup-capable.patch"
SDM845_KERNEL = os.path.join(ROOT, "meta-kario-sdm845", "recipes-kernel", "linux")
SDM845_RECIPE = os.path.join(SDM845_KERNEL, "linux-sdm845_7.1.bb")
PHONE_QCOM = os.path.join(ROOT, "meta-kario-qcom", "recipes-bsp", "phone-qcom")
RULE = os.path.join(PHONE_QCOM, "files", "60-phone-qcom-wake.rules.in")
GLINK_C = "drivers/rpmsg/qcom_glink_native.c"
# tests/glinkwake/linux-yocto-6.18/'s excerpt: these lines of GLINK_C at
# the commit oe-core's linux-yocto_6.18.bb builds qemuarm64 from, at the
# openembedded-core kario's yocto/kas/phone-qemuarm64.yml pins.
QCM_VERSION = "6.18.54"
QCM_RECIPE = "meta/recipes-kernel/linux/linux-yocto_6.18.bb"
QCM_REV = "8372c22a7d24c8fa15b62e13c1b5524a94caf9dc"
QCM_SRC = os.path.join(SRC, "linux-yocto-6.18", "qcom_glink_native.c")
QCM_RANGES = [(35, 45), (75, 84), (105, 129), (163, 196), (595, 619), (898, 1014), (1626, 1705)]
# GLINK_C's blobs at QCM_REV and as 0012 leaves it.
QCM_BLOBS = ("7605fde9e678976a9e80f561ba2daa9618288205", "3a61beca045742131d02539b230dc356594ff092")
# The 6T's kernel: sdm845-mainline's tag, which has the commit.
FORK_TAG = "sdm845-7.1-rc1-r0"
FORK_REV = "85f1df2a4ec71d7a91dd95a7a49f889d1595ffa8"
FORK_COMMIT = "e4766e848a63134348262e9af884d2f08d790fe1"
# Channels the harness opens beside IPCRTR, as the modem's edge has more.
OTHER = "DIAG"
# The ADSP on sc7280.dtsi and its battery manager's channel, which
# pmic_glink binds: the rule leaves it off (charger-wake-test.py).
ADSP = "3700000.remoteproc"
ADSP_CHANNEL = "PMIC_RTR_ADSP_APPS"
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


def patch_text(patch, d=QCM_KERNEL):
    return read(os.path.join(d, "files", patch))


def changed(patch, d=QCM_KERNEL):
    return re.findall(r"(?m)^\+\+\+ b/(\S+)$", patch_text(patch, d))


def rpmsg_patches(patches, d=QCM_KERNEL):
    """Those of patches that change a file under drivers/rpmsg/."""
    return [p for p in patches if any(f.startswith("drivers/rpmsg/") for f in changed(p, d))]


def changes(patch):
    """The patch's removed and added lines, in order."""
    return [l for l in patch_text(patch).splitlines()
            if l.startswith(("+", "-")) and not l.startswith(("+++", "---"))]


def blob(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def function(text, head):
    """The function whose definition starts with head, to its closing brace."""
    start = re.search(r"(?m)^%s[^;{]*\{" % re.escape(head), text).start()
    return text[start:text.index("\n}\n", start) + 3]


def kernel_version(tree):
    """A Linux tree's VERSION.PATCHLEVEL and SUBLEVEL."""
    v = dict(re.findall(r"(?m)^(VERSION|PATCHLEVEL|SUBLEVEL) = (\d+)$", read(os.path.join(tree, "Makefile"))))
    return "%s.%s" % (v["VERSION"], v["PATCHLEVEL"]), v["SUBLEVEL"]


def modem():
    return recipe_var(read(QCM_MACHINE), "PHONE_QCOM_MODEM_RPROC")


def rule_glob():
    """The rule's KERNEL match as the machine's phone-qcom installs it."""
    return re.search(r'KERNEL=="([^"]+)"', read(RULE)).group(1).replace("@MODEM@", modem())


def apply(tree, patches, *extra):
    """patch's output for each of patches, as it applies them to tree."""
    direction = list(extra) if "--reverse" in extra else ["--forward", *extra]
    for p in patches:
        with open(os.path.join(QCM_KERNEL, "files", p)) as f:
            out = subprocess.run(["patch", "-p1", "--fuzz=0", "--no-backup-if-mismatch", "-d", tree, *direction],
                                 stdin=f, capture_output=True, text=True)
        if out.returncode:
            raise AssertionError("%s does not apply: %s" % (p, out.stdout + out.stderr))
        yield out.stdout


def build(tmp, name, patches):
    """Builds harness.c with the excerpt, patched with patches; returns the
    program."""
    tree = os.path.join(tmp, name)
    os.makedirs(os.path.dirname(os.path.join(tree, GLINK_C)))
    shutil.copy(QCM_SRC, os.path.join(tree, GLINK_C))
    list(apply(tree, patches))
    prog = os.path.join(tmp, name + "-harness")
    subprocess.run(shlex.split(CC) + ["-std=gnu11", "-O2", "-Wall", "-Wextra", "-Wno-unused-parameter",
                                      "-Wno-sign-compare", "-Werror", "-I", SRC,
                                      '-DGLINK_C="%s"' % os.path.join(tree, GLINK_C),
                                      "-o", prog, os.path.join(SRC, "harness.c")], check=True)
    return prog


def run(prog, *steps, rproc=None):
    """Each step's state, as the harness prints it, on the edge of the
    modem or of rproc."""
    out = subprocess.run([prog, "--edge", (rproc or modem()) + ":glink-edge", *steps], capture_output=True,
                         text=True, timeout=30)
    if out.returncode != 0:
        raise AssertionError("harness exited %d: %s" % (out.returncode, out.stderr.strip()))
    return [json.loads(l) for l in out.stdout.splitlines()]


class Recipes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.append = read(QCM_APPEND)

    def test_the_machine_applies_it(self):
        self.assertEqual(re.findall(r"(?m)^SRC_URI\S*.*%s.*$" % re.escape(QCM_PATCH), self.append),
                         ['SRC_URI:append:kario-qcm6490 = " file://%s"' % QCM_PATCH])
        self.assertEqual(changed(QCM_PATCH), [GLINK_C])

    def test_no_other_patch_of_the_layer_changes_rpmsg(self):
        self.assertEqual(rpmsg_patches(recipe_patches(self.append)), [QCM_PATCH])

    # QEMU's image builds the same linux-yocto without this append's lines.
    def test_for_the_machine_alone(self):
        self.assertEqual(set(re.findall(r"(?m)^SRC_URI(\S*) =", self.append)), {":append:kario-qcm6490"})

    def test_the_kernel_is_qemuarm64s_linux_yocto(self):
        self.assertEqual(recipe_var(read(QCM_MACHINE), "PREFERRED_PROVIDER_virtual/kernel"), "linux-yocto")
        self.assertEqual(recipe_var(self.append, "KMACHINE:kario-qcm6490"), "qemuarm64")
        self.assertEqual(recipe_var(self.append, "SRCREV_machine:kario-qcm6490"), "${SRCREV_machine:qemuarm64}")

    def test_no_other_layer_takes_it(self):
        users = []
        for path in glob.glob(os.path.join(ROOT, "meta-*", "**", "*"), recursive=True):
            if os.path.isfile(path) and not path.startswith(QCM_LAYER + os.sep):
                with open(path, "rb") as f:
                    if QCM_PATCH.encode() in f.read():
                        users.append(os.path.relpath(path, ROOT))
        self.assertEqual(users, [])

    # The 6T's kernel has the commit in its source.
    def test_the_6ts_kernel_is_the_forks_tag_with_no_rpmsg_patch(self):
        text = read(SDM845_RECIPE)
        self.assertEqual(recipe_var(text, "SDM845_TAG"), FORK_TAG)
        self.assertEqual(recipe_var(text, "SRCREV_machine"), FORK_REV)
        for recipe in glob.glob(os.path.join(SDM845_KERNEL, "*.bb*")):
            self.assertEqual(rpmsg_patches(recipe_patches(read(recipe)), SDM845_KERNEL), [], recipe)

    def test_the_machine_installs_the_rule_for_its_modem(self):
        deps = re.findall(r'(?ms)^MACHINE_ESSENTIAL_EXTRA_RDEPENDS \+= "(.*?)"', read(QCM_MACHINE))
        self.assertIn("phone-qcom-wake", " ".join(deps).replace("\\", " ").split())
        self.assertEqual(modem(), "4080000.remoteproc")
        recipe = read(os.path.join(PHONE_QCOM, "phone-qcom_0.1.bb"))
        self.assertIn("sed 's|@MODEM@|${PHONE_QCOM_MODEM_RPROC}|' ${S}/60-phone-qcom-wake.rules.in > "
                      "${D}${nonarch_base_libdir}/udev/rules.d/60-phone-qcom-wake.rules", recipe)
        self.assertRegex(read(RULE), r'(?m)^ACTION=="add", SUBSYSTEM=="rpmsg", KERNEL=="@MODEM@:glink-edge\.IPCRTR\.\*", '
                                     r'ATTR\{power/wakeup\}="enabled"$')


class Patch(unittest.TestCase):
    def test_it_is_the_forks_commit(self):
        text = patch_text(QCM_PATCH)
        head = text.split("\n---\n")[0]
        self.assertTrue(text.startswith("From %s " % FORK_COMMIT))
        self.assertIn("\nFrom: Casey Connolly <casey.connolly@linaro.org>\nDate: Tue, 17 Jan 2023 14:24:13 +0000\n"
                      "Subject: [PATCH] rpmsg: qcom: glink: support waking up on channel rx\n", head)
        self.assertIn("\nSigned-off-by: Casey Connolly <casey.connolly@linaro.org>\n"
                      "Signed-off-by: David Heidelberg <david@ixit.cz>\n", head)
        self.assertRegex(head, r"\n\[ Kario: sdm845-mainline's commit %s\n" % FORK_COMMIT[:12])
        self.assertIn(FORK_TAG, head)
        self.assertRegex(head, r"\nUpstream-Status: Pending \[[^\n]*\]$")
        self.assertNotRegex(text, r"[\u4e00-\u9fff]")

    def test_on_6_18_54s_file(self):
        self.assertEqual(re.findall(r"(?m)^diff --git a/(\S+) b/\S+\nindex (\S+) 100644$", patch_text(QCM_PATCH)),
                         [(GLINK_C, "%s..%s" % (QCM_BLOBS[0][:12], QCM_BLOBS[1][:12]))])

    def test_a_hunk_in_each_function(self):
        self.assertEqual(re.findall(r"(?m)^@@ [^@]+ @@ static int (\w+)\(", patch_text(QCM_PATCH)),
                         ["qcom_glink_rx_data", "qcom_glink_rx_open"])

    # None enabled by default: power/wakeup is user space's to write.
    def test_it_makes_the_channels_capable_and_enables_none(self):
        lines = changes(QCM_PATCH)
        self.assertEqual([l for l in lines if l.startswith("-")], [])
        code = [l[1:].strip() for l in lines if l[1:].strip() and not l[1:].strip().startswith(("/*", "*"))]
        self.assertEqual(code, ["pm_wakeup_ws_event(channel->ept.rpdev->dev.power.wakeup, 0,", "true);",
                                "device_set_wakeup_capable(&rpdev->dev, true);"])

    def test_it_applies_to_the_excerpt(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, os.path.dirname(GLINK_C)))
            shutil.copy(QCM_SRC, os.path.join(tmp, GLINK_C))
            list(apply(tmp, [QCM_PATCH]))
            text = read(os.path.join(tmp, GLINK_C))
        rx_data = function(text, "static int qcom_glink_rx_data(")
        self.assertRegex(rx_data, r"qcom_glink_rx_done\(glink, channel, intent\);\n\n\t\tpm_wakeup_ws_event\(")
        rx_open = function(text, "static int qcom_glink_rx_open(")
        self.assertRegex(rx_open, r"ret = rpmsg_register_device\(rpdev\);\n\t\tif \(ret\)\n\t\t\tgoto rcid_remove;"
                                  r"\n\n\t\t/\*[^/]*\*/\n\t\tdevice_set_wakeup_capable\(&rpdev->dev, true\);\n\n"
                                  r"\t\tchannel->rpdev = rpdev;")


class Rule(unittest.TestCase):
    def test_its_comment_names_the_qcm6490s_patch(self):
        comment = "".join(l for l in read(RULE).splitlines(True) if l.startswith("#"))
        self.assertIn("meta-kario-qcm6490's patch %s" % QCM_PATCH[:4], comment)

    # There every message would be a wakeup event, the replies to battery
    # reads too; a charger wakes the phone by the battery manager's device.
    def test_it_leaves_the_adsps_channel_off(self):
        rules = [l for l in read(RULE).splitlines() if l.strip() and not l.startswith("#")]
        self.assertEqual(len(rules), 1)
        self.assertFalse(fnmatch.fnmatchcase("%s:glink-edge.%s.-1.-1" % (ADSP, ADSP_CHANNEL), rule_glob()))
        comment = " ".join(" ".join(l[1:] for l in read(RULE).splitlines() if l.startswith("#")).split())
        self.assertIn("(%s) stays off" % ADSP_CHANNEL, comment)
        self.assertIn("meta-kario-qcm6490's patch 0013", comment)


class Wake(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="glink-wake-test.")
        cls.addClassCleanup(shutil.rmtree, cls.tmp)
        cls.patched = build(cls.tmp, "patched", rpmsg_patches(recipe_patches(read(QCM_APPEND))))
        cls.pristine = build(cls.tmp, "pristine", [])
        cls.glob = rule_glob()
        cls.device = modem() + ":glink-edge.IPCRTR.-1.-1"

    def call(self, prog, *steps):
        """The modem opens IPCRTR and OTHER, the rule runs, QRTR and a
        driver bind; then steps."""
        return run(prog, "open", "IPCRTR", "1", "open", OTHER, "2", "udev", self.glob,
                   "probe", "IPCRTR", "probe", OTHER, *steps)

    def test_a_channel_the_modem_opens_can_wake_but_does_not(self):
        lines = run(self.patched, "open", "IPCRTR", "1")
        self.assertEqual(lines[0]["channels"]["IPCRTR"],
                         {"device": self.device, "wakeup": "disabled", "events": 0, "wakeup_count": 0, "msgs": 0})
        self.assertEqual(lines[0]["log"], [])

    def test_the_rule_enables_ipcrtr_alone(self):
        lines = run(self.patched, "open", "IPCRTR", "1", "open", OTHER, "2", "udev", self.glob)
        state = lines[-1]["channels"]
        self.assertEqual((state["IPCRTR"]["wakeup"], state[OTHER]["wakeup"]), ("enabled", "disabled"))
        self.assertEqual(lines[-1]["log"], [])

    def test_a_message_on_ipcrtr_wakes_the_suspended_phone(self):
        lines = self.call(self.patched, "suspend", "data", "IPCRTR", "100", "1")
        self.assertEqual(lines[-2]["wakeups"], 0)
        self.assertEqual(lines[-1]["wakeups"], 1)
        self.assertEqual(lines[-1]["channels"]["IPCRTR"],
                         {"device": self.device, "wakeup": "enabled", "events": 1, "wakeup_count": 1, "msgs": 1})
        self.assertEqual(lines[-1]["log"], [])

    def test_each_message_is_one_event(self):
        lines = self.call(self.patched, "suspend", *["data", "IPCRTR", "64", "1"] * 10, "resume",
                          "data", "IPCRTR", "64", "1")
        ipcrtr = [(l["wakeups"], l["channels"]["IPCRTR"]["events"], l["channels"]["IPCRTR"]["wakeup_count"])
                  for l in lines if l["step"] == "data"]
        self.assertEqual(ipcrtr, [(n, n, min(n, 10)) for n in range(1, 12)])

    def test_a_message_in_fragments_is_one_event(self):
        lines = self.call(self.patched, "suspend", "data", "IPCRTR", "3000", "3")
        self.assertEqual(lines[-1]["wakeups"], 1)
        self.assertEqual((lines[-1]["channels"]["IPCRTR"]["events"], lines[-1]["channels"]["IPCRTR"]["msgs"]), (1, 1))
        self.assertEqual(lines[-1]["log"], [])

    def test_other_channels_wake_nothing(self):
        lines = self.call(self.patched, "suspend", "data", OTHER, "100", "1")
        self.assertEqual(lines[-1]["wakeups"], 0)
        self.assertEqual(lines[-1]["channels"][OTHER]["msgs"], 1)

    def test_without_the_rule_nothing_wakes(self):
        lines = run(self.patched, "open", "IPCRTR", "1", "probe", "IPCRTR", "suspend", "data", "IPCRTR", "100", "1")
        self.assertEqual(lines[-1]["wakeups"], 0)
        self.assertEqual(lines[-1]["channels"]["IPCRTR"],
                         {"device": self.device, "wakeup": "disabled", "events": 0, "wakeup_count": 0, "msgs": 1})

    def test_the_adsps_channel_wakes_nothing(self):
        lines = run(self.patched, "open", ADSP_CHANNEL, "1", "udev", self.glob, "probe", ADSP_CHANNEL,
                    "suspend", "data", ADSP_CHANNEL, "64", "1", rproc=ADSP)
        self.assertEqual(lines[-1]["wakeups"], 0)
        self.assertEqual(lines[-1]["channels"][ADSP_CHANNEL],
                         {"device": "%s:glink-edge.%s.-1.-1" % (ADSP, ADSP_CHANNEL), "wakeup": "disabled",
                          "events": 0, "wakeup_count": 0, "msgs": 1})
        self.assertEqual(lines[-1]["log"], [])

    def test_a_failed_registration_leaves_no_device(self):
        lines = run(self.patched, "fail-open", "IPCRTR", "1", "udev", self.glob)
        self.assertEqual(lines[0]["channels"]["IPCRTR"]["device"], None)
        self.assertEqual(lines[0]["log"], ["qcom_glink_rx_open returned -12"])
        self.assertEqual(lines[1]["log"], [])

    def test_without_the_patch_no_channel_can_wake(self):
        lines = self.call(self.pristine, "suspend", "data", "IPCRTR", "100", "1")
        self.assertEqual(lines[0]["channels"]["IPCRTR"]["wakeup"], None)
        self.assertEqual(lines[2]["log"], [self.device + ": writing power/wakeup: No such file or directory"])
        self.assertEqual(lines[-1]["wakeups"], 0)
        self.assertEqual(lines[-1]["channels"]["IPCRTR"],
                         {"device": self.device, "wakeup": None, "events": 0, "wakeup_count": 0, "msgs": 1})


class Pin(unittest.TestCase):
    def setUp(self):
        if not KARIO:
            self.skipTest("no kario checkout")

    def test_karios_kernel_tree_is_the_excerpts_commit(self):
        ks = read(os.path.join(KARIO, "tools", "kernel-src.py"))
        self.assertEqual(recipe_var(ks, "COMMIT"), QCM_REV,
                         "kario's linux-yocto moved: copy its lines into tests/glinkwake/linux-yocto-6.18/")
        self.assertEqual(recipe_var(ks, "RECIPE"), QCM_RECIPE)


class TreeCase(unittest.TestCase):
    kernel = None

    def setUp(self):
        self.linux = LINUX.get(self.kernel)
        if not self.linux:
            self.skipTest("no Linux tree at %s given" % self.kernel)

    def source(self, path):
        return read(os.path.join(self.linux, path))


class Qcm6490Tree(TreeCase):
    kernel = "6.18"

    def test_it_is_6_18_54(self):
        self.assertEqual(".".join(kernel_version(self.linux)), QCM_VERSION)

    def test_the_excerpt_is_the_trees_lines(self):
        with open(os.path.join(self.linux, GLINK_C)) as src:
            lines = src.readlines()
        want = "\n".join("".join(lines[a - 1:b]) for a, b in QCM_RANGES)
        self.assertTrue(read(QCM_SRC).endswith("\n\n" + want), "the excerpt is not the tree's lines")

    def test_the_patch_applies_to_its_file_exactly(self):
        with open(os.path.join(self.linux, GLINK_C), "rb") as f:
            self.assertEqual(blob(f.read()), QCM_BLOBS[0])
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, os.path.dirname(GLINK_C)))
            shutil.copy(os.path.join(self.linux, GLINK_C), os.path.join(tmp, GLINK_C))
            out = "".join(apply(tmp, [QCM_PATCH]))
            self.assertNotRegex(out, r"offset|fuzz")
            with open(os.path.join(tmp, GLINK_C), "rb") as f:
                self.assertEqual(blob(f.read()), QCM_BLOBS[1])

    # fake-kernel.h's pm_wakeup_ws_event(), power/wakeup and
    # events_check_enabled.
    def test_the_wakeup_core_is_the_harnesss(self):
        wakeup = self.source("drivers/base/power/wakeup.c")
        self.assertIn("\tif (!ws)\n\t\treturn;\n", function(wakeup, "void pm_wakeup_ws_event("))
        report = function(wakeup, "static void wakeup_source_report_event(")
        self.assertIn("\tif (events_check_enabled)\n\t\tws->wakeup_count++;\n", report)
        self.assertIn("\tif (hard)\n\t\tpm_system_wakeup();\n", report)
        self.assertIn("atomic_inc(&pm_abort_suspend);", function(wakeup, "void pm_system_wakeup("))
        self.assertIn("wakeup_sysfs_add(dev);", function(wakeup, "void device_set_wakeup_capable("))
        sysfs = self.source("drivers/base/power/sysfs.c")
        store = function(sysfs, "static ssize_t wakeup_store(")
        self.assertIn("\tif (!device_can_wakeup(dev))\n\t\treturn -EINVAL;\n", store)
        self.assertIn("device_set_wakeup_enable(dev, 1);", store)
        self.assertIn("device_can_wakeup(dev)\n\t\t\t  ? (device_may_wakeup(dev) ? _enabled : _disabled)\n\t\t\t  : \"\"",
                      function(sysfs, "static ssize_t wakeup_show("))

    # The rule's glob against the names the harness gives.
    def test_the_devices_are_named_as_the_harness_does(self):
        self.assertIn('dev_set_name(dev, "%s.%s.%d.%d", dev_name(dev->parent),\n\t\t     rpdev->id.name, rpdev->src, '
                      "rpdev->dst);", self.source("drivers/rpmsg/rpmsg_core.c"))
        self.assertIn('dev_set_name(dev, "%s:%pOFn", dev_name(parent->parent), node);',
                      self.source("drivers/rpmsg/qcom_glink_smem.c"))
        subdev = function(self.source("drivers/remoteproc/qcom_common.c"), "void qcom_add_glink_subdev(")
        self.assertIn("struct device *dev = &rproc->dev;", subdev)
        self.assertIn('of_get_child_by_name(dev->parent->of_node, "glink-edge");', subdev)

    # The harness's edge has intents, and the receive path runs in s2idle.
    def test_the_smem_edge_has_intents_and_its_interrupt_runs_suspended(self):
        smem = self.source("drivers/rpmsg/qcom_glink_smem.c")
        self.assertRegex(smem, r"devm_request_irq\(&smem->dev, smem->irq, qcom_glink_smem_intr,\s*IRQF_NO_SUSPEND")
        self.assertRegex(smem, r"qcom_glink_native_probe\(dev,\s*GLINK_FEATURE_INTENT_REUSE,\s*&rx_pipe->native, "
                               r"&tx_pipe->native,\s*false\);")

    def test_sc7280s_modem_has_the_machines_glink_edge(self):
        dtsi = self.source("arch/arm64/boot/dts/qcom/sc7280.dtsi")
        start = dtsi.index("remoteproc_mpss: remoteproc@%s {" % modem().split(".")[0])
        node = dtsi[start:dtsi.index("\n\t\t};\n", start)]
        self.assertRegex(node, r'\n\t\t\tglink-edge \{\n(?:\t\t\t\t.*\n)*?\t\t\t\tlabel = "modem";\n')

    def test_sc7280s_adsp_has_the_battery_managers_glink_edge(self):
        dtsi = self.source("arch/arm64/boot/dts/qcom/sc7280.dtsi")
        start = dtsi.index("remoteproc_adsp: remoteproc@%s {" % ADSP.split(".")[0])
        node = dtsi[start:dtsi.index("\n\t\t};\n", start)]
        self.assertRegex(node, r'\n\t\t\t(?:\w+: )?glink-edge \{\n(?:(?:\t\t\t\t.*)?\n)*?\t\t\t\tlabel = "lpass";\n')
        self.assertIn('{ "%s" },' % ADSP_CHANNEL, self.source("drivers/soc/qcom/pmic_glink.c"))


class ForkTree(TreeCase):
    kernel = "7.1"

    def test_its_glink_has_the_patchs_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, os.path.dirname(GLINK_C)))
            shutil.copy(os.path.join(self.linux, GLINK_C), os.path.join(tmp, GLINK_C))
            list(apply(tmp, [QCM_PATCH], "--reverse", "--dry-run"))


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
