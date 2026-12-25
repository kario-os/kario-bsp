#!/usr/bin/env python3
"""Test that a charger plugged in or pulled out wakes a suspended QCM6490
phone, and that nothing else its battery manager hears of does, without a
phone.

The QCM6490's ADSP runs the charger: a charger plugged in or pulled out
reaches Linux only as a message on GLINK's PMIC_RTR_ADSP_APPS channel, a
USB or wireless property notification of the ADSP's battery manager, which
pmic_glink passes to qcom_battmgr. linux-yocto 6.18, the phones' kernel,
reports no wakeup event for it (nor does linux-yocto's 7.2): the driver's
power_supply_changed() is a soft one, which does not end s2idle, so a
suspended phone hears of its charger only at its next wake. The machine's
append applies Kario's 0013: the battery manager's device,
pmic_glink.power-supply.0, the device of qcom-battmgr-usb and
qcom-battmgr-wls whose power/wakeup kario's hal/pm ChargersWake reads,
wakeup-capable and enabled, and each USB and wireless property
notification a hard wakeup event on it. Neither the battery's
notifications nor the replies to the driver's requests are one: the
channel itself stays off (glink-wake-test.py), as there every message
would wake the phone, the replies to the battery reads kario's power log
makes between reading the wakeup count and writing it back too.

Checked: the recipes (0013 for kario-qcm6490 alone, the only patch of the
layer touching qcom_battmgr, named by no other layer; the kernel builds
the battery manager); the patch (Kario's, on 6.18.54's file, a hunk in the
notification and one in the probe, its lines); and 6.18.54's code
(tests/chargerwake/linux-yocto-6.18/, its excerpt) with the append's
patches touching it and without, built into tests/chargerwake/harness.c
over the wakeup core and the power supply core, probed on the reference
phones' pmic-glink node: with the patch the battery manager's device has
power/wakeup, "enabled", so ChargersWake names the USB and wireless
supplies; a USB or wireless property notification is one wakeup event,
which ends s2idle or calls off a suspend whose count was read before it;
the battery's notifications are the battery supply's soft events alone,
which end no s2idle; the replies to battery and charger reads are no
event, between the count and its write-back too; with power/wakeup
"disabled" nothing wakes. Without it the device has no power/wakeup,
ChargersWake names no charger and nothing wakes. Given a kario checkout:
its kernel tree pin is the excerpt's commit, ChargersWake reads the
supplies' device's power/wakeup, and its standby report counts that
device's wakes as the charger's. Given a Linux tree at 6.18.54: the
excerpt is its lines, the patch applies to its file with neither offset
nor fuzz, and the wakeup core, s2idle, the power supply core, the
battery manager's device's name and pmic_glink are as the harness has
them.

    charger-wake-test.py [<kario checkout>] [<linux tree>]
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
SRC = os.path.join(HERE, "chargerwake")
QCM_LAYER = os.path.join(ROOT, "meta-kario-qcm6490")
QCM_KERNEL = os.path.join(QCM_LAYER, "recipes-kernel", "linux")
QCM_APPEND = os.path.join(QCM_KERNEL, "linux-yocto_%.bbappend")
QCM_CONFIG = os.path.join(QCM_KERNEL, "files", "phone-qcm6490.cfg")
QCM_PATCH = "0013-power-supply-qcom_battmgr-Wake-on-charger-plug-and-unplug.patch"
QCM_DTS_PATCH = "0001-arm64-dts-qcom-Add-Kario-s-QCM6490-reference-phones.patch"
BATTMGR_C = "drivers/power/supply/qcom_battmgr.c"
# tests/chargerwake/linux-yocto-6.18/'s excerpt: these lines of BATTMGR_C at
# the commit oe-core's linux-yocto_6.18.bb builds qemuarm64 from, at the
# openembedded-core kario's yocto/kas/phone-qemuarm64.yml pins.
QCM_VERSION = "6.18.54"
QCM_RECIPE = "meta/recipes-kernel/linux/linux-yocto_6.18.bb"
QCM_REV = "8372c22a7d24c8fa15b62e13c1b5524a94caf9dc"
QCM_SRC = os.path.join(SRC, "linux-yocto-6.18", "qcom_battmgr.c")
QCM_RANGES = [(20, 378), (430, 472), (975, 1001), (1100, 1124), (1195, 1228), (1371, 1625), (1627, 1745)]
# BATTMGR_C's blobs at QCM_REV and as 0013 leaves it.
QCM_BLOBS = ("7454ec0e996330f7deac300c961f2893fd3e0692", "b8b30aa16aa44ae3674b343b27752bdf302460c4")
# The battery manager's device and its power supplies, by type.
DEVICE = "pmic_glink.power-supply.0"
SUPPLIES = {"qcom-battmgr-bat": "Battery", "qcom-battmgr-usb": "USB", "qcom-battmgr-wls": "Wireless"}
# The firmware's notifications (NOTIF_*): USB and wireless property; the
# battery's property, status, info and charging state.
USB, WLS = "0x32", "0x34"
BATTERY = ["0x30", "0x80", "0x81", "0x83"]
# What kario's power log reads of these supplies between the count and its
# write-back (hal/powerlog's battery(), less charge_now, which the SM8350
# variant has not, and power.Read's chargers' online).
READS = [("bat", "capacity"), ("bat", "voltage_now"), ("bat", "current_now"), ("bat", "charge_full"),
         ("bat", "temp"), ("usb", "online"), ("wls", "online")]
CC = os.environ.get("CC", "cc")
KARIO = None
LINUX = None


def read(path):
    with open(path) as f:
        return f.read()


def recipe_var(text, name):
    m = re.search(r'^%s = "([^"]*)"' % re.escape(name), text, re.M)
    return m.group(1) if m else None


def recipe_patches(text):
    return re.findall(r'file://([^\s";]+\.patch)', text)


def patch_text(patch):
    return read(os.path.join(QCM_KERNEL, "files", patch))


def changed(patch):
    return re.findall(r"(?m)^\+\+\+ b/(\S+)$", patch_text(patch))


def battmgr_patches(patches):
    """Those of patches that change BATTMGR_C."""
    return [p for p in patches if BATTMGR_C in changed(p)]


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


def compatibles():
    """The compatibles of the reference phones' pmic-glink node."""
    m = re.search(r"(?m)^\+\tpmic-glink \{\n\+\t\tcompatible = ([^;\n]+);$", patch_text(QCM_DTS_PATCH))
    return " ".join(re.findall(r'"([^"]+)"', m.group(1)))


def chargers_wake(state):
    """What kario's hal/pm ChargersWake names: each supply but the battery
    whose device has power/wakeup."""
    return sorted(s for s, v in state["supplies"].items()
                  if v["type"] != "Battery" and state["devices"].get(v["device"], {}).get("wakeup") is not None)


def apply(tree, patches):
    """patch's output for each of patches, as it applies them to tree."""
    for p in patches:
        with open(os.path.join(QCM_KERNEL, "files", p)) as f:
            out = subprocess.run(["patch", "-p1", "--forward", "--fuzz=0", "--no-backup-if-mismatch", "-d", tree],
                                 stdin=f, capture_output=True, text=True)
        if out.returncode:
            raise AssertionError("%s does not apply: %s" % (p, out.stdout + out.stderr))
        yield out.stdout


def build(tmp, name, patches):
    """Builds harness.c with the excerpt, patched with patches; returns the
    program."""
    tree = os.path.join(tmp, name)
    os.makedirs(os.path.dirname(os.path.join(tree, BATTMGR_C)))
    shutil.copy(QCM_SRC, os.path.join(tree, BATTMGR_C))
    list(apply(tree, patches))
    prog = os.path.join(tmp, name + "-harness")
    subprocess.run(shlex.split(CC) + ["-std=gnu11", "-O2", "-Wall", "-Wextra", "-Wno-unused-parameter",
                                      "-Wno-sign-compare", "-Werror", "-I", SRC,
                                      '-DBATTMGR_C="%s"' % os.path.join(tree, BATTMGR_C),
                                      "-o", prog, os.path.join(SRC, "harness.c")], check=True)
    return prog


def run(prog, *steps):
    """Each step's state, as the harness prints it."""
    out = subprocess.run([prog, *steps], capture_output=True, text=True, timeout=30)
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
        self.assertEqual(changed(QCM_PATCH), [BATTMGR_C])

    def test_no_other_patch_of_the_layer_changes_the_battery_manager(self):
        self.assertEqual(battmgr_patches(recipe_patches(self.append)), [QCM_PATCH])

    # QEMU's image builds the same linux-yocto without this append's lines.
    def test_for_the_machine_alone(self):
        self.assertEqual(set(re.findall(r"(?m)^SRC_URI(\S*) =", self.append)), {":append:kario-qcm6490"})

    def test_no_other_layer_takes_it(self):
        users = []
        for path in glob.glob(os.path.join(ROOT, "meta-*", "**", "*"), recursive=True):
            if os.path.isfile(path) and not path.startswith(QCM_LAYER + os.sep):
                with open(path, "rb") as f:
                    if QCM_PATCH.encode() in f.read():
                        users.append(os.path.relpath(path, ROOT))
        self.assertEqual(users, [])

    def test_the_kernel_builds_the_battery_manager(self):
        self.assertIn("file://phone-qcm6490.cfg", self.append)
        for option in ("CONFIG_QCOM_PMIC_GLINK=m", "CONFIG_BATTERY_QCOM_BATTMGR=m"):
            self.assertRegex(read(QCM_CONFIG), r"(?m)^%s$" % re.escape(option))


class Patch(unittest.TestCase):
    def test_it_is_karios(self):
        text = patch_text(QCM_PATCH)
        head = text.split("\n---\n")[0]
        self.assertIn("\nFrom: The Kario Authors <dev@kario.invalid>\n", head)
        self.assertIn("\nSubject: [PATCH] power: supply: qcom_battmgr: Wake the system on charger plug\n"
                      " and unplug\n", head)
        self.assertIn("\n[ Kario: for the QCM6490 phones", head)
        self.assertRegex(head, r"\nUpstream-Status: Pending \[[^\n]*\]$")
        self.assertNotRegex(text, r"[\u4e00-\u9fff]")

    def test_on_6_18_54s_file(self):
        self.assertEqual(re.findall(r"(?m)^diff --git a/(\S+) b/\S+\nindex (\S+) 100644$", patch_text(QCM_PATCH)),
                         [(BATTMGR_C, "%s..%s" % (QCM_BLOBS[0][:12], QCM_BLOBS[1][:12]))])

    def test_a_hunk_in_the_notification_and_in_the_probe(self):
        self.assertEqual(re.findall(r"(?m)^@@ [^@]+ @@ static \w+ (\w+)\(", patch_text(QCM_PATCH)),
                         ["qcom_battmgr_notification", "qcom_battmgr_probe"])

    # The device enabled by default: power/wakeup is user space's to turn off.
    def test_its_lines(self):
        lines = changes(QCM_PATCH)
        self.assertEqual([l for l in lines if l.startswith("-")], [])
        code = [l[1:].strip() for l in lines if l[1:].strip() and not l[1:].strip().startswith(("/*", "*"))]
        self.assertEqual(code, ["pm_wakeup_hard_event(battmgr->dev);"] * 2 +
                         ["ret = devm_device_init_wakeup(dev);", "if (ret)",
                          'return dev_err_probe(dev, ret, "failed to init wakeup\\n");'])

    def test_it_applies_to_the_excerpt(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, os.path.dirname(BATTMGR_C)))
            shutil.copy(QCM_SRC, os.path.join(tmp, BATTMGR_C))
            list(apply(tmp, [QCM_PATCH]))
            text = read(os.path.join(tmp, BATTMGR_C))
        notification = function(text, "static void qcom_battmgr_notification(")
        for case, psy in (("NOTIF_USB_PROPERTY", "usb_psy"), ("NOTIF_WLS_PROPERTY", "wls_psy")):
            self.assertIn("\tcase %s:\n\t\tpower_supply_changed(battmgr->%s);\n"
                          "\t\tpm_wakeup_hard_event(battmgr->dev);\n\t\tbreak;\n" % (case, psy), notification)
        self.assertEqual(notification.count("pm_wakeup"), 2)
        self.assertNotIn("wakeup", function(text, "static void qcom_battmgr_sm8350_callback("))
        # The device can wake before the client registers, after which
        # notifications come.
        probe = function(text, "static int qcom_battmgr_probe(")
        self.assertLess(probe.index("devm_device_init_wakeup(dev)"), probe.index("pmic_glink_client_register("))


class Wake(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="charger-wake-test.")
        cls.addClassCleanup(shutil.rmtree, cls.tmp)
        cls.patched = build(cls.tmp, "patched", battmgr_patches(recipe_patches(read(QCM_APPEND))))
        cls.pristine = build(cls.tmp, "pristine", [])

    def call(self, prog, *steps):
        """pmic_glink adds the battery manager's device on the reference
        phones' node and qcom_battmgr probes it; then steps."""
        return run(prog, "probe", compatibles(), *steps)

    def test_the_battery_managers_device_can_wake_and_does(self):
        state = self.call(self.patched)[0]
        self.assertEqual(state["variant"], "SM8350")
        self.assertEqual(state["requests"], ["0x4"])
        self.assertEqual(state["devices"][DEVICE], {"wakeup": "enabled", "events": 0, "wakeup_count": 0, "active": False})
        self.assertEqual({s: (v["type"], v["device"]) for s, v in state["supplies"].items()},
                         {s: (t, DEVICE) for s, t in SUPPLIES.items()})
        self.assertEqual(state["log"], [])

    def test_chargers_wake_names_the_usb_and_wireless_supplies(self):
        self.assertEqual(chargers_wake(self.call(self.patched)[0]), ["qcom-battmgr-usb", "qcom-battmgr-wls"])

    def test_a_charger_plugged_in_or_pulled_out_wakes_the_suspended_phone(self):
        for code, supply in ((USB, "qcom-battmgr-usb"), (WLS, "qcom-battmgr-wls")):
            with self.subTest(notification=code):
                lines = self.call(self.patched, "count", "suspend", "notify", code)
                self.assertEqual((lines[-2]["suspended"], lines[-2]["wakeups"]), (True, 0))
                self.assertEqual(lines[-1]["wakeups"], 1)
                self.assertEqual(lines[-1]["devices"][DEVICE],
                                 {"wakeup": "enabled", "events": 1, "wakeup_count": 1, "active": False})
                self.assertEqual(lines[-1]["supplies"][supply]["uevents"], 1)
                self.assertEqual(lines[-1]["log"], [])

    def test_each_notification_is_one_event(self):
        lines = self.call(self.patched, "count", "suspend", *["notify", USB] * 3, "resume", "notify", WLS)
        events = [(l["wakeups"], l["devices"][DEVICE]["events"], l["devices"][DEVICE]["wakeup_count"])
                  for l in lines if l["step"] == "notify"]
        self.assertEqual(events, [(1, 1, 1), (2, 2, 2), (3, 3, 3), (4, 4, 3)])

    # The battery supply's soft event alone: the change is heard, the phone
    # sleeps on.
    def test_the_batterys_notifications_wake_nothing(self):
        lines = self.call(self.patched, "count", "suspend", *[s for code in BATTERY for s in ("notify", code)])
        self.assertEqual(lines[-1]["wakeups"], 0)
        self.assertEqual(lines[-1]["devices"][DEVICE]["events"], 0)
        self.assertEqual(lines[-1]["devices"]["qcom-battmgr-bat"]["events"], len(BATTERY))
        self.assertEqual(lines[-1]["supplies"]["qcom-battmgr-bat"]["uevents"], len(BATTERY))
        self.assertEqual([l["log"] for l in lines], [[]] * len(lines))

    def test_an_unknown_notification_wakes_nothing(self):
        lines = self.call(self.patched, "count", "suspend", "notify", "0x99")
        self.assertEqual(lines[-1]["wakeups"], 0)
        self.assertEqual(lines[-1]["log"], ["unknown notification: 0x99"])

    # kario's power log reads these after the count: their replies are no
    # event, so the count's write-back is taken.
    def test_reads_between_the_count_and_the_suspend_call_off_nothing(self):
        lines = self.call(self.patched, "count", *[s for r in READS for s in ("read", *r)], "suspend")
        reads = [l for l in lines if l["step"] == "read"]
        self.assertEqual([l["requests"] for l in reads], [["0x30"]] * 5 + [["0x32"], ["0x34"]])
        self.assertEqual([l["read"] for l in reads], [57, 3850000, -120000, 4400000, 250, 0, 0])
        self.assertEqual((lines[-1]["suspended"], lines[-1]["wakeups"]), (True, 0))
        self.assertEqual({d: v["events"] for d, v in lines[-1]["devices"].items()},
                         {DEVICE: 0, **{s: 0 for s in SUPPLIES}})
        self.assertEqual([l["log"] for l in lines], [[]] * len(lines))

    def test_a_charger_change_after_the_count_calls_off_the_suspend(self):
        lines = self.call(self.patched, "count", "notify", USB, "suspend")
        self.assertEqual(lines[-1]["suspended"], False)
        self.assertEqual(lines[-1]["log"], ["writing wakeup_count: Invalid argument"])

    # As without the patch: power_supply_changed()'s soft event.
    def test_a_battery_report_after_the_count_calls_off_the_suspend_as_before(self):
        for prog in (self.patched, self.pristine):
            lines = self.call(prog, "count", "notify", BATTERY[1], "suspend")
            self.assertEqual((lines[-1]["suspended"], lines[-1]["wakeups"]), (False, 0))
            self.assertEqual(lines[-1]["log"], ["writing wakeup_count: Invalid argument"])

    def test_with_power_wakeup_disabled_nothing_wakes(self):
        lines = self.call(self.patched, "write", DEVICE, "disabled", "count", "suspend", "notify", USB)
        self.assertEqual(lines[1]["devices"][DEVICE]["wakeup"], "disabled")
        self.assertEqual((lines[-1]["suspended"], lines[-1]["wakeups"]), (True, 0))
        self.assertEqual(lines[-1]["supplies"]["qcom-battmgr-usb"]["uevents"], 1)

    def test_without_the_patch_nothing_wakes(self):
        lines = self.call(self.pristine, "write", DEVICE, "enabled", "count", "suspend", "notify", USB)
        self.assertEqual(lines[0]["devices"][DEVICE]["wakeup"], None)
        self.assertEqual(chargers_wake(lines[0]), [])
        self.assertEqual(lines[1]["log"], [DEVICE + ": writing power/wakeup: No such file or directory"])
        self.assertEqual((lines[-1]["suspended"], lines[-1]["wakeups"]), (True, 0))
        self.assertEqual(lines[-1]["devices"]["qcom-battmgr-usb"]["events"], 1)
        self.assertEqual(lines[-1]["supplies"]["qcom-battmgr-usb"]["uevents"], 1)


class Kario(unittest.TestCase):
    def setUp(self):
        if not KARIO:
            self.skipTest("no kario checkout")

    def test_its_kernel_tree_is_the_excerpts_commit(self):
        ks = read(os.path.join(KARIO, "tools", "kernel-src.py"))
        self.assertEqual(recipe_var(ks, "COMMIT"), QCM_REV,
                         "kario's linux-yocto moved: copy its lines into tests/chargerwake/linux-yocto-6.18/")
        self.assertEqual(recipe_var(ks, "RECIPE"), QCM_RECIPE)

    # The patch's device is the supplies' "device".
    def test_chargers_wake_reads_the_supplies_devices_power_wakeup(self):
        wake = function(read(os.path.join(KARIO, "hal", "pm", "pm.go")), "func ChargersWake(")
        self.assertIn('filepath.Join(hal.SysRoot, "class", "power_supply", "*")', wake)
        self.assertIn('filepath.Join(d, "device", "power", "wakeup")', wake)
        self.assertIn('== "Battery"', wake)

    # The device's wakeup source is named after it.
    def test_the_standby_report_counts_its_wakes_as_the_chargers(self):
        m = re.search(r"chgRe\s*=\s*regexp\.MustCompile\(`([^`]*)`\)",
                      read(os.path.join(KARIO, "hal", "powerlog", "report.go")))
        self.assertRegex(DEVICE, m.group(1))


class Qcm6490Tree(unittest.TestCase):
    def setUp(self):
        if not LINUX:
            self.skipTest("no Linux tree at 6.18 given")

    def source(self, path):
        return read(os.path.join(LINUX, path))

    def test_it_is_6_18_54(self):
        self.assertEqual(".".join(kernel_version(LINUX)), QCM_VERSION)

    def test_the_excerpt_is_the_trees_lines(self):
        with open(os.path.join(LINUX, BATTMGR_C)) as src:
            lines = src.readlines()
        want = "\n".join("".join(lines[a - 1:b]) for a, b in QCM_RANGES)
        self.assertTrue(read(QCM_SRC).endswith("\n\n" + want), "the excerpt is not the tree's lines")

    def test_the_patch_applies_to_its_file_exactly(self):
        with open(os.path.join(LINUX, BATTMGR_C), "rb") as f:
            self.assertEqual(blob(f.read()), QCM_BLOBS[0])
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, os.path.dirname(BATTMGR_C)))
            shutil.copy(os.path.join(LINUX, BATTMGR_C), os.path.join(tmp, BATTMGR_C))
            out = "".join(apply(tmp, [QCM_PATCH]))
            self.assertNotRegex(out, r"offset|fuzz")
            with open(os.path.join(tmp, BATTMGR_C), "rb") as f:
                self.assertEqual(blob(f.read()), QCM_BLOBS[1])

    # fake-kernel.h's wakeup calls, wakeup count and power/wakeup.
    def test_the_wakeup_core_is_the_harnesss(self):
        h = self.source("include/linux/pm_wakeup.h")
        self.assertIn("static inline void pm_wakeup_hard_event(struct device *dev)\n{\n"
                      "\tpm_wakeup_dev_event(dev, 0, true);\n}\n", h)
        self.assertIn("static inline int devm_device_init_wakeup(struct device *dev)\n{\n"
                      "\tdevice_init_wakeup(dev, true);\n"
                      "\treturn devm_add_action_or_reset(dev, device_disable_wakeup, dev);\n}\n", h)
        self.assertIn("\tif (enable) {\n\t\tdevice_set_wakeup_capable(dev, true);\n"
                      "\t\treturn device_wakeup_enable(dev);\n\t}\n", function(h, "static inline int device_init_wakeup("))
        w = self.source("drivers/base/power/wakeup.c")
        self.assertIn("pm_wakeup_ws_event(dev->power.wakeup, msec, hard);", function(w, "void pm_wakeup_dev_event("))
        self.assertIn("\twakeup_source_report_event(ws, hard);\n\n\tif (!msec) {\n\t\twakeup_source_deactivate(ws);\n",
                      function(w, "void pm_wakeup_ws_event("))
        report = function(w, "static void wakeup_source_report_event(")
        for line in ("\tws->event_count++;\n", "\tif (events_check_enabled)\n\t\tws->wakeup_count++;\n",
                     "\tif (!ws->active)\n\t\twakeup_source_activate(ws);\n", "\tif (hard)\n\t\tpm_system_wakeup();\n"):
            self.assertIn(line, report)
        self.assertIn("cec = atomic_inc_return(&combined_event_count);", function(w, "static void wakeup_source_activate("))
        self.assertIn("cec = atomic_add_return(MAX_IN_PROGRESS, &combined_event_count);",
                      function(w, "static void wakeup_source_deactivate("))
        self.assertIn("wakeup_source_report_event(ws, false);", function(w, "void __pm_stay_awake("))
        self.assertIn("__pm_stay_awake(dev->power.wakeup);", function(w, "void pm_stay_awake("))
        self.assertIn("\tif (ws->active)\n\t\twakeup_source_deactivate(ws);\n", function(w, "void __pm_relax("))
        self.assertIn("__pm_relax(dev->power.wakeup);", function(w, "void pm_relax("))
        self.assertIn("ws = wakeup_source_register(dev, dev_name(dev));", function(w, "int device_wakeup_enable("))
        self.assertIn("\t*count = cnt;\n\treturn !inpr;\n", function(w, "bool pm_get_wakeup_count("))
        self.assertIn("\tif (cnt == count && inpr == 0) {\n\t\tsaved_count = count;\n\t\tevents_check_enabled = true;\n",
                      function(w, "bool pm_save_wakeup_count("))
        sysfs = self.source("drivers/base/power/sysfs.c")
        store = function(sysfs, "static ssize_t wakeup_store(")
        self.assertIn("\tif (!device_can_wakeup(dev))\n\t\treturn -EINVAL;\n", store)
        self.assertIn("device_set_wakeup_enable(dev, 1);", store)
        self.assertIn("device_can_wakeup(dev)\n\t\t\t  ? (device_may_wakeup(dev) ? _enabled : _disabled)\n\t\t\t  : \"\"",
                      function(sysfs, "static ssize_t wakeup_show("))

    # Only s2idle_wake(), which pm_system_wakeup() calls, ends s2idle_enter()'s
    # wait: a soft event does not.
    def test_only_a_hard_wakeup_event_ends_s2idle(self):
        suspend = self.source("kernel/power/suspend.c")
        self.assertIn("swait_event_exclusive(s2idle_wait_head,\n\t\t    s2idle_state == S2IDLE_STATE_WAKE);",
                      function(suspend, "static void s2idle_enter("))
        self.assertEqual(suspend.count("s2idle_state = S2IDLE_STATE_WAKE;"), 1)
        self.assertIn("s2idle_state = S2IDLE_STATE_WAKE;", function(suspend, "void s2idle_wake("))
        self.assertIn("\tatomic_inc(&pm_abort_suspend);\n\ts2idle_wake();\n",
                      function(self.source("drivers/base/power/wakeup.c"), "void pm_system_wakeup("))

    # fake-kernel.h's power_supply_changed() and the supplies' devices.
    def test_the_power_supply_core_is_the_harnesss(self):
        core = self.source("drivers/power/supply/power_supply_core.c")
        changed_fn = function(core, "void power_supply_changed(")
        self.assertIn("\tpsy->changed = true;\n\tpm_stay_awake(&psy->dev);\n", changed_fn)
        self.assertIn("\tschedule_work(&psy->changed_work);\n", changed_fn)
        work = function(core, "static void power_supply_changed_work(")
        self.assertIn("\t\tkobject_uevent(&psy->dev.kobj, KOBJ_CHANGE);\n", work)
        self.assertIn("\tif (likely(!psy->changed))\n\t\tpm_relax(&psy->dev);\n", work)
        self.assertIn("INIT_WORK(&psy->changed_work, power_supply_changed_work);", core)
        self.assertIn("rc = device_init_wakeup(dev, cfg ? !cfg->no_wakeup_source : true);", core)

    # The harness's name for the battery manager's device.
    def test_the_battery_managers_device_is_named_as_the_harness_does(self):
        self.assertIn('ret = dev_set_name(dev, "%s.%s.%d", modname, auxdev->name, auxdev->id);',
                      self.source("drivers/base/auxiliary.c"))
        self.assertIn("#define auxiliary_device_add(auxdev) __auxiliary_device_add(auxdev, KBUILD_MODNAME)",
                      self.source("include/linux/auxiliary_bus.h"))
        self.assertRegex(self.source("drivers/soc/qcom/Makefile"),
                         r"(?m)^obj-\$\(CONFIG_QCOM_PMIC_GLINK\)\s*\+=\s*pmic_glink\.o$")
        glink = self.source("drivers/soc/qcom/pmic_glink.c")
        self.assertIn('ret = pmic_glink_add_aux_device(pg, &pg->ps_aux, "power-supply");', glink)
        self.assertNotRegex(glink, r"aux(->|\.)id\b")

    # The harness's pmic_glink: on the reference phones' node, with the
    # battery manager among its clients; each message to the clients of its
    # owner; a client told the state as it registers; no wakeup event.
    def test_pmic_glink_is_the_harnesss(self):
        glink = self.source("drivers/soc/qcom/pmic_glink.c")
        self.assertIn('{ "PMIC_RTR_ADSP_APPS" },', glink)
        node = compatibles().split()
        self.assertEqual(node[-1], "qcom,pmic-glink")
        for compatible in node[:-1]:
            self.assertNotIn('"%s"' % compatible, glink)
        self.assertIn('{ .compatible = "qcom,pmic-glink", .data = &pmic_glink_sm8450_client_mask },', glink)
        self.assertIn("pmic_glink_sm8450_client_mask = BIT(PMIC_GLINK_CLIENT_BATT)", glink)
        self.assertIn("\t\tif (client->id == le32_to_cpu(hdr->owner))\n\t\t\tclient->cb(data, len, client->priv);\n",
                      function(glink, "static int pmic_glink_rpmsg_callback("))
        self.assertIn("client->pdr_notify(client->priv, pg->client_state);",
                      function(glink, "void pmic_glink_client_register("))
        self.assertNotRegex(glink, r"wakeup|pm_stay_awake|pm_relax")
        header = self.source("include/linux/soc/qcom/pmic_glink.h")
        self.assertIn("#define PMIC_GLINK_OWNER_BATTMGR\t32778\n", header)
        self.assertIn("struct pmic_glink_hdr {\n\t__le32 owner;\n\t__le32 type;\n\t__le32 opcode;\n};", header)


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
