#!/usr/bin/env python3
"""Test the QCM6490 phones' hardware watchdog without a kernel tree or a
phone: on Qualcomm's boot chain the hypervisor, Gunyah, owns the SoC's APSS
watchdog (sc7280.dtsi keeps its node reserved) and offers one of its own
over SMCCC. meta-kario-qcm6490's linux-yocto 6.18 takes Linux 7.2's
gunyah_wdt with qcom_scm's gunyah-wdt device (patches 0007, 0008) and
7.4-rc3's fix that arms it again on resume (0009); phone-qcm6490.cfg
builds it in.

Checked: the append applies the three after the carriers' trees, for the
machine only, as mails git am takes, each naming the upstream commit it
backports; 0007 adds upstream's lines, 0008's gunyah_wdt.c is
ca316e145c35's (7.2's but for the include 7.2's header split dropped),
0008 and 0009 together give 7.4-rc3's file but for that include and the
allocation; the option is built in and only this layer's patches define
it, nothing of it is in the 6T's layers. Run as a program against a fake
Gunyah (tests/gunyahwdt): qcom_scm registers gunyah-wdt only under
Gunyah's UUID and where no Qualcomm or SBSA watchdog node is enabled
(sc7280.dtsi's reserved one is not), the driver binds it, stops it,
takes 1 to 32 s, every one of them milliseconds Gunyah accepts (above
0x8000 reserved), resets when not pinged, stays off across a suspend and
is armed again on resume (without 0009 it stays off); without the
hypervisor's service the driver does not bind. No carrier tree touches
the APSS watchdog. Given a kario checkout: both QCM6490 boards'
[watchdog] max_timeout is the driver's, and their run-time and reboot
timeouts are taken. The kernel build, its .config and the dtbs are
checked on a build host. Fails on 3f27ee6 (no patches).

    qcm6490-gunyah-wdt-test.py [kario checkout]
"""
import hashlib
import importlib.util
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOP = os.path.dirname(HERE)
SRC = os.path.join(HERE, "gunyahwdt")
KERNEL = os.path.join(TOP, "meta-kario-qcm6490", "recipes-kernel", "linux")
FRAGMENT = os.path.join(KERNEL, "files", "phone-qcm6490.cfg")
TREES = "0001-arm64-dts-qcom-Add-Kario-s-QCM6490-reference-phones.patch"
SCM, DRIVER, RESUME = PATCHES = [
    "0007-firmware-qcom-scm-Register-gunyah-watchdog-device.patch",
    "0008-watchdog-Add-driver-for-Gunyah-Watchdog.patch",
    "0009-watchdog-gunyah_wdt-Re-enable-the-watchdog-on-resume.patch",
]
WDT, QCOM_SCM = "drivers/watchdog/gunyah_wdt.c", "drivers/firmware/qcom/qcom_scm.c"
KARIO = (os.path.abspath(sys.argv.pop(1))
         if __name__ == "__main__" and len(sys.argv) > 1 and not sys.argv[1].startswith("-") else None)
CC = os.environ.get("CC", "cc")

# The upstream commits, and gunyah_wdt.c's blob at each step: ca316e145c35's
# file, 7.2's (which also has 995832b2cebe, dropping the include for 7.2's
# <linux/device-id/*.h>) and 7.4-rc3's (also 4dd10fbbeb9c's
# devm_kzalloc_obj(), which 6.18 lacks).
UPSTREAM = {SCM: ("v7.2", "07b9712339e3ce1d183adef996c0f317adc9848d"),
            DRIVER: ("v7.2", "ca316e145c35d59bf1c0b48ff4e38091e19b80a8"),
            RESUME: ("v7.4-rc3", "f0dfc756bb46235068279755249131c2a7130111")}
AUTHORS = {SCM: "Hrishabh Rajput <hrishabh.rajput@oss.qualcomm.com>",
           DRIVER: "Hrishabh Rajput <hrishabh.rajput@oss.qualcomm.com>",
           RESUME: "Stanislav Aleksandrov <lightofmysoul@gmail.com>"}
CA316E1_BLOB = "49dfef459e847dbf9fa7cdf7efdedb0be08f8036"
V7_2_BLOB = "557a78306d18fbbb97834af73d541e43db2b4d73"
V7_4_RC3_BLOB = "35958594e17ca9c0e2e6e762879a1c248ab2ac0e"
MOD_DEVICETABLE = "#include <linux/mod_devicetable.h>\n"
ALLOCATION = ("\twdd = devm_kzalloc(dev, sizeof(*wdd), GFP_KERNEL);\n", "\twdd = devm_kzalloc_obj(dev, *wdd);\n")
# The sha256 of 07b9712339e3's changed lines ("+" and "-", in order).
SCM_CHANGES = "fc869f041919d87465d12fffe69dc212bbdfa1c7f4fe0d57e487abfaaeb0014e"
# What Gunyah answers ARM_SMCCC_VENDOR_HYP_CALL_UID with, and KVM.
GUNYAH_UUID = "c1d58fcd-a453-5fdb-9265-ce36673d5f14"
KVM_UUID = "28b46fb6-2ec5-11e9-a9ca-4b564d003a74"
# Gunyah's limit: milliseconds in 16 bits, those above 0x8000 reserved.
RESERVED_MS = 0x8000
BOARDS = ("qcm6490-ref", "qcm6490-flip")


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_")[:-3], os.path.join(HERE, name))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


carrier = load("qcm6490-carrier-dt-test.py")
nfc = load("qcm6490-nfc-test.py")


def read(*p):
    with open(os.path.join(*p), encoding="utf-8") as f:
        return f.read()


def patch(name):
    return read(KERNEL, "files", name)


def diffs(text):
    """A patch's files, path: its diff."""
    return {d.split("\n", 1)[0].split(" b/", 1)[1]: d for d in re.split(r"(?m)^diff --git ", text)[1:]}


def changes(text):
    """A diff's removed and added lines, in order."""
    return [l for l in text.splitlines() if l.startswith(("+", "-")) and not l.startswith(("+++", "---"))]


def added(diff):
    return "".join(l[1:] + "\n" for l in changes(diff) if l.startswith("+"))


def blob(text):
    data = text.encode()
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def apply(tmp, files, patches):
    """Writes files (path: text) under tmp, applies patches; returns the files as patched."""
    for path, text in files.items():
        os.makedirs(os.path.dirname(os.path.join(tmp, path)), exist_ok=True)
        with open(os.path.join(tmp, path), "w", encoding="utf-8") as f:
            f.write(text)
    for p in patches:
        with open(os.path.join(KERNEL, "files", p)) as f:
            subprocess.run(["patch", "-p1", "--quiet", "--forward", "--no-backup-if-mismatch", "-d", tmp],
                           stdin=f, check=True)
    return {path: read(tmp, path) for path in files}


def created_driver():
    return added(diffs(patch(DRIVER))[WDT])


def scm_functions():
    """0007's first hunk's lines: qcom_scm_gunyah_wdt_init() and _free()."""
    return added(re.split(r"(?m)^@@ ", diffs(patch(SCM))[QCOM_SCM])[1])


def build(tmp, name, driver):
    """Builds harness.c with this gunyah_wdt.c and 0007's functions; returns the program."""
    tree = os.path.join(tmp, name)
    src, scm = os.path.join(tree, WDT), os.path.join(tree, "qcom_scm_gunyah.c")
    include = os.path.join(tree, "include")
    os.makedirs(os.path.dirname(src))
    with open(src, "w") as f:
        f.write(driver)
    with open(scm, "w") as f:
        f.write(scm_functions())
    for h in re.findall(r"^#include <([^>]+)>", driver, re.M):
        os.makedirs(os.path.dirname(os.path.join(include, h)), exist_ok=True)
        with open(os.path.join(include, h), "w") as f:
            f.write('#include "fake-kernel.h"\n')
    prog = os.path.join(tmp, name + "-harness")
    # Linux builds without -Wsign-compare; get_timeleft() compares an int
    # with the timeout.
    subprocess.run(shlex.split(CC) + ["-std=gnu11", "-O2", "-Wall", "-Wextra", "-Wno-unused-parameter",
                                      "-Wno-sign-compare", "-Werror", "-I", include, "-I", SRC,
                                      '-DGUNYAH_WDT_C="%s"' % src, '-DSCM_C="%s"' % scm, "-o", prog,
                                      os.path.join(SRC, "harness.c")], check=True)
    return prog


def run(prog, *args):
    out = subprocess.run([prog, *args], capture_output=True, text=True, timeout=30)
    if out.returncode != 0:
        raise AssertionError("harness exited %d: %s" % (out.returncode, out.stderr.strip()))
    return out.stdout.splitlines()


def seconds(value):
    m = re.fullmatch(r"(\d+)(s|min)", value)
    return int(m.group(1)) * (60 if m.group(2) == "min" else 1)


class Append(unittest.TestCase):
    def test_the_machine_applies_them_after_the_trees(self):
        append = carrier.bb(read(KERNEL, "linux-yocto_%.bbappend"))
        uris = re.findall(r'(?m)^SRC_URI(\S*) = "([^"]*)"$', append)
        self.assertEqual({o for o, _ in uris}, {":append:kario-qcm6490"})
        patches = [u[len("file://"):] for _, v in uris for u in v.split() if u.endswith(".patch")]
        self.assertEqual(patches[0], TREES)
        first = patches.index(PATCHES[0])
        self.assertEqual(patches[first:first + len(PATCHES)], PATCHES)
        for p in PATCHES:
            self.assertTrue(os.path.isfile(os.path.join(KERNEL, "files", p)), p)

    # kernel-yocto applies a layer's patches with git am (kgit-s2q).
    def test_mails_git_am_takes_naming_the_upstream_commit(self):
        for p in PATCHES:
            with self.subTest(patch=p):
                text = patch(p)
                self.assertRegex(text, r"\AFrom [0-9a-f]{40} Mon Sep 17 00:00:00 2001\n"
                                       rf"From: {re.escape(AUTHORS[p])}\nDate: .+\nSubject: \[PATCH\] ")
                tag, commit = UPSTREAM[p]
                self.assertRegex(text, rf"(?m)^Upstream-Status: Backport \[{re.escape(tag)}: {commit}\]\n---\n")
                self.assertRegex(text, r"(?m)^\[ Kario: ")
                self.assertNotRegex(text, r"[\u4e00-\u9fff]")

    def test_each_patch_changes_its_files(self):
        self.assertEqual(set(diffs(patch(SCM))), {QCOM_SCM})
        self.assertEqual(set(diffs(patch(DRIVER))), {WDT, "drivers/watchdog/Kconfig", "drivers/watchdog/Makefile"})
        self.assertEqual(set(diffs(patch(RESUME))), {WDT})


class Source(unittest.TestCase):
    def test_qcom_scm_gets_upstreams_lines(self):
        lines = changes(diffs(patch(SCM))[QCOM_SCM])
        self.assertTrue(all(l.startswith("+") for l in lines))
        self.assertEqual(hashlib.sha256("".join(l + "\n" for l in lines).encode()).hexdigest(), SCM_CHANGES)
        self.assertIn("\tqcom_scm_qtee_init(scm);\n\n\t/* Initialize the Gunyah watchdog platform device. */\n"
                      "\tqcom_scm_gunyah_wdt_init(scm);\n\n\treturn 0;\n",
                      "".join(l[1:] + "\n" for l in diffs(patch(SCM))[QCOM_SCM].splitlines()
                              if l.startswith((" ", "+")) and not l.startswith("+++")))

    def test_the_driver_is_upstreams(self):
        driver = created_driver()
        self.assertEqual(blob(driver), CA316E1_BLOB)
        self.assertEqual(driver.count(MOD_DEVICETABLE), 1)
        self.assertEqual(blob(driver.replace(MOD_DEVICETABLE, "")), V7_2_BLOB)

    def test_with_the_fix_it_is_7_4_rc3s(self):
        with tempfile.TemporaryDirectory() as tmp:
            fixed = apply(tmp, {WDT: created_driver()}, [RESUME])[WDT]
        self.assertEqual(fixed.count(ALLOCATION[0]), 1)
        self.assertEqual(blob(fixed.replace(MOD_DEVICETABLE, "").replace(*ALLOCATION)), V7_4_RC3_BLOB)

    def test_kconfig_and_makefile(self):
        d = diffs(patch(DRIVER))
        self.assertEqual(added(d["drivers/watchdog/Kconfig"]).split("\thelp\n")[0],
                         'config GUNYAH_WATCHDOG\n\ttristate "Qualcomm Gunyah Watchdog"\n'
                         "\tdepends on ARCH_QCOM || COMPILE_TEST\n\tdepends on HAVE_ARM_SMCCC\n"
                         "\tselect WATCHDOG_CORE\n")
        self.assertEqual(added(d["drivers/watchdog/Makefile"]), "obj-$(CONFIG_GUNYAH_WATCHDOG) += gunyah_wdt.o\n")


class Config(unittest.TestCase):
    def test_the_fragment_builds_it_in(self):
        self.assertRegex(read(FRAGMENT), r"(?m)^CONFIG_GUNYAH_WATCHDOG=y$")
        self.assertNotRegex(carrier.bb(read(FRAGMENT)), r"CONFIG_QCOM_WDT")

    # The 6T's kernel (7.1) has no such option, and its SoC no Gunyah.
    def test_the_6ts_layers_have_none_of_it(self):
        for layer in ("meta-kario-sdm845", "meta-kario-qcom"):
            for d, _, names in os.walk(os.path.join(TOP, layer)):
                for n in names:
                    with open(os.path.join(d, n), "rb") as f:
                        self.assertNotRegex(f.read(), rb"(?i)gunyah", os.path.join(d, n))


class Watchdog(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="qcm6490-gunyah-wdt-test.")
        cls.addClassCleanup(shutil.rmtree, cls.tmp)
        driver = created_driver()
        fixed = apply(os.path.join(cls.tmp, "src"), {WDT: driver}, [RESUME])[WDT]
        cls.patched = build(cls.tmp, "patched", fixed)
        cls.pristine = build(cls.tmp, "pristine", driver)

    def gunyah(self, prog, *steps):
        return run(prog, f"--hyp={GUNYAH_UUID}", "scm", "probe", *steps)

    def test_qcom_scm_registers_it_under_gunyah_beside_the_reserved_node(self):
        self.assertEqual(self.gunyah(self.patched), [
            "scm: gunyah-wdt",
            "probe: rc 0; Gunyah Watchdog, min 1 s, max 32 s, timeout 32 s, options 0x8180, disabled",
        ])

    def test_no_device_where_a_watchdog_node_is_enabled_or_not_under_gunyah(self):
        for args in ([f"--hyp={GUNYAH_UUID}", "--node=qcom,kpss-wdt:okay"],
                     [f"--hyp={GUNYAH_UUID}", "--node=qcom,kpss-wdt:-"],
                     [f"--hyp={GUNYAH_UUID}", "--node=qcom,kpss-wdt:reserved", "--node=arm,sbsa-gwdt:okay"],
                     [f"--hyp={KVM_UUID}"], ["--hyp=none"]):
            with self.subTest(args=args):
                self.assertEqual(run(self.patched, *args, "scm", "probe"),
                                 ["scm: none", "probe: no device for gunyah-wdt"])
        self.assertEqual(run(self.patched, f"--hyp={GUNYAH_UUID}", "--node=qcom,kpss-wdt:disabled", "scm"),
                         ["scm: gunyah-wdt"])

    def test_without_the_hypervisors_service_the_driver_does_not_bind(self):
        self.assertEqual(run(self.patched, f"--hyp={GUNYAH_UUID}", "--no-service", "scm", "probe"),
                         ["scm: gunyah-wdt", "probe: rc -19"])

    def test_systemd_arms_it_and_a_hang_resets(self):
        self.assertEqual(self.gunyah(self.patched, "open", "settimeout:30", "elapse:29000", "ping", "timeleft",
                                     "elapse:29999", "elapse:1")[2:], [
            "open: rc 0; enabled, bite 32000 ms",
            "settimeout:30: rc 0; enabled, bite 30000 ms",
            "elapse:29000: rc 0; enabled, bite 30000 ms",
            "ping: rc 0; enabled, bite 30000 ms",
            "timeleft: rc 30; enabled, bite 30000 ms",
            "elapse:29999: rc 0; enabled, bite 30000 ms",
            "elapse:1: rc 0; enabled, bite 30000 ms; reset",
        ])

    # The watchdog core refuses what exceeds max_timeout; every timeout it
    # takes is a whole number of seconds Gunyah takes in milliseconds.
    def test_1_to_32_s(self):
        out = self.gunyah(self.patched, "open", *(f"settimeout:{n}" for n in range(1, 34)), "settimeout:0")[3:]
        for n in range(1, 33):
            self.assertEqual(out[n - 1], f"settimeout:{n}: rc 0; enabled, bite {n * 1000} ms")
        self.assertEqual(out[32:], ["settimeout:33: rc -22; enabled, bite 32000 ms",
                                    "settimeout:0: rc -22; enabled, bite 32000 ms"])
        self.assertLessEqual(32 * 1000, RESERVED_MS)
        self.assertGreater(33 * 1000, RESERVED_MS)

    def test_a_suspend_disarms_it_and_resume_arms_it_again(self):
        self.assertEqual(self.gunyah(self.patched, "open", "settimeout:30", "suspend", "elapse:40000", "resume",
                                     "ping", "elapse:30000")[3:], [
            "settimeout:30: rc 0; enabled, bite 30000 ms",
            "suspend: rc 0; disabled, bite 30000 ms",
            "elapse:40000: rc 0; disabled, bite 30000 ms",
            "resume: rc 0; enabled, bite 30000 ms",
            "ping: rc 0; enabled, bite 30000 ms",
            "elapse:30000: rc 0; enabled, bite 30000 ms; reset",
        ])

    def test_without_the_fix_it_stays_off_after_a_suspend(self):
        self.assertEqual(self.gunyah(self.pristine, "open", "settimeout:30", "suspend", "resume", "elapse:60000")[4:], [
            "suspend: rc 0; disabled, bite 30000 ms",
            "dev_err: gunyah_wdt_start: Failed to stop gunyah wdt -22",
            "resume: rc 0; disabled, bite 30000 ms",
            "elapse:60000: rc 0; disabled, bite 30000 ms",
        ])

    def test_a_magic_close_stops_it(self):
        self.assertEqual(self.gunyah(self.patched, "open", "close", "elapse:60000")[3:], [
            "close: rc 0; disabled, bite 32000 ms",
            "elapse:60000: rc 0; disabled, bite 32000 ms",
        ])

    def test_restart_bites_within_a_millisecond(self):
        self.assertEqual(self.gunyah(self.patched, "restart", "elapse:1")[2:], [
            "restart: rc 0; enabled, bite 1 ms",
            "elapse:1: rc 0; enabled, bite 1 ms; reset",
        ])


# The APSS watchdog stays the hypervisor's: no carrier tree enables it, and
# qcom_scm finds no available Qualcomm or SBSA watchdog node.
class Tree(unittest.TestCase):
    def test_no_carrier_tree_touches_the_apss_watchdog(self):
        trees = nfc.trees()["after"]
        self.assertEqual(set(trees), {nfc.DTSI, nfc.REF, nfc.FLIP})
        for path, text in trees.items():
            with self.subTest(tree=path):
                self.assertNotRegex(carrier.code(text), r"&watchdog\b|kpss-wdt|sbsa-gwdt|watchdog@")
        for p in sorted(os.listdir(os.path.join(KERNEL, "files"))):
            if p.endswith(".patch") and "-dts-" in p:
                with self.subTest(patch=p):
                    self.assertNotRegex(patch(p), r"&watchdog\b|kpss-wdt|sbsa-gwdt")


@unittest.skipUnless(KARIO, "no kario checkout")
class Kario(unittest.TestCase):
    def test_the_boards_watchdog_is_the_drivers(self):
        driver = created_driver()
        max_timeout = int(re.search(r"wdd->max_timeout = (\d+);", driver).group(1))
        self.assertNotIn("WDIOF_PRETIMEOUT", driver)
        with tempfile.TemporaryDirectory() as tmp:
            prog = build(tmp, "patched", apply(os.path.join(tmp, "src"), {WDT: driver}, [RESUME])[WDT])
            for b in BOARDS:
                with self.subTest(board=b):
                    w = tomllib.loads(read(KARIO, "sku", "boards", f"{b}.toml"))["watchdog"]
                    self.assertEqual(w["max_timeout"], max_timeout)
                    timers = [k for k in ("runtime", "reboot", "kexec") if w.get(k, "off") not in ("off", "default")]
                    self.assertEqual(timers, ["runtime", "reboot"])
                    for key in timers:
                        s = seconds(w[key])
                        self.assertLessEqual(s * 1000, RESERVED_MS)
                        self.assertEqual(run(prog, f"--hyp={GUNYAH_UUID}", "scm", "probe", "open",
                                             f"settimeout:{s}")[-1],
                                         f"settimeout:{s}: rc 0; enabled, bite {s * 1000} ms")


if __name__ == "__main__":
    unittest.main()
