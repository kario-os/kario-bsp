#!/usr/bin/env python3
"""Test that a hang of the OnePlus 6T's kernel leaves a record, without a
phone.

Nura's sdm845 configuration has no lockup or hung task detector, so a hang
left ramoops nothing kario's phone-lastboot could read at the next boot.
phone-fajita.cfg turns on the soft lockup detector, the hard lockup one
(the buddy kind: Nura's base has no pseudo-NMI, so there is no perf NMI)
and the hung task one; soft and hard lockups panic, so ramoops keeps the
panic's record and kario's phone-pstore.cfg restarts the phone; hung tasks
only warn. test_lockup is a module for the check on the phone.

Checked: the fragment sets them (linux-sdm845 checks every option it sets),
the panics only beside a pstore that keeps them, the hung task panic off;
with the Nura configuration the recipe pins (its checksum), what they
depend on is there and the hard lockup detector is the buddy kind; with a
kario checkout, its phone-pstore.cfg restarts the phone after the panic
and its phone-lastboot sets the panics back to warnings where pstore has
no backend; with a Linux tree at the recipe's tag, the tree's own Kconfig
(merge_config.sh, as kernel-yocto merges the fragments) resolves Nura's
configuration and the fragments to them. Fails on 056b7d4 (no detector in
the fragment).

    lockup-test.py [kario checkout] [Nura's sdm845 configuration] [Linux tree]
"""
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOP = os.path.dirname(HERE)
LINUX = os.path.join(TOP, "meta-kario-sdm845", "recipes-kernel", "linux")
FRAGMENT = os.path.join(LINUX, "files", "phone-fajita.cfg")
RECIPE = os.path.join(LINUX, "linux-sdm845_7.1.bb")
DETECTORS = {
    "CONFIG_SOFTLOCKUP_DETECTOR": "y",
    "CONFIG_HARDLOCKUP_DETECTOR": "y",
    "CONFIG_BOOTPARAM_SOFTLOCKUP_PANIC": "1",
    "CONFIG_BOOTPARAM_HARDLOCKUP_PANIC": "y",
    "CONFIG_DETECT_HUNG_TASK": "y",
    "CONFIG_DEFAULT_HUNG_TASK_TIMEOUT": "120",
    "CONFIG_BOOTPARAM_HUNG_TASK_PANIC": "0",
    "CONFIG_TEST_LOCKUP": "m",
}
PANICS = ("CONFIG_BOOTPARAM_SOFTLOCKUP_PANIC", "CONFIG_BOOTPARAM_HARDLOCKUP_PANIC")
# What they depend on (lib/Kconfig.debug); the buddy detector needs SMP,
# the perf one HAVE_PERF_EVENTS_NMI, which arm64 has only with pseudo-NMI.
NEEDS = {"CONFIG_DEBUG_KERNEL": "y", "CONFIG_SMP": "y", "CONFIG_MODULES": "y"}
# Resolved by the tree's Kconfig: the options without a prompt.
RESOLVED = dict(DETECTORS, CONFIG_LOCKUP_DETECTOR="y", CONFIG_HARDLOCKUP_DETECTOR_BUDDY="y",
                CONFIG_HARDLOCKUP_DETECTOR_PERF="n", CONFIG_HARDLOCKUP_DETECTOR_COUNTS_HRTIMER="y")
KARIO, DEFCONFIG, TREE = None, None, None


def read(*p):
    with open(os.path.join(*p)) as f:
        return f.read()


def config(text):
    """The options a configuration or fragment sets, "n" for "is not set"."""
    out = {}
    for line in text.splitlines():
        m = re.match(r"^(CONFIG_\w+)=(.*)$", line.strip()) or re.match(r"^# (CONFIG_\w+) is (not) set$", line.strip())
        if m:
            out[m.group(1)] = "n" if m.group(2) == "not" else m.group(2)
    return out


def nura():
    with open(DEFCONFIG, "rb") as f:
        raw = f.read()
    pinned = re.search(r'SRC_URI\[defconfig\.sha256sum\] = "([0-9a-f]{64})"', read(RECIPE)).group(1)
    if hashlib.sha256(raw).hexdigest() != pinned:
        raise AssertionError(f"{DEFCONFIG} is not the configuration linux-sdm845 pins")
    return raw.decode()


def kario_fragments():
    """The fragments the 6T's kernel merges after Nura's configuration, in
    order: meta-phone's (phone-kernel.inc, not the emulator's), then the
    recipe's (meta-phone's phone-qcom.cfg and phone-usb-console.cfg, this
    layer's phone-fajita.cfg)."""
    files = os.path.join(KARIO, "yocto", "meta-phone", "recipes-kernel", "linux")
    names = re.findall(r'^SRC_URI \+= "file://(phone-[\w-]+\.cfg)"', read(files, "phone-kernel.inc"), re.M)
    m = re.search(r'^SRC_URI \+= "(file://phone-qcom\.cfg.*?)"', read(RECIPE), re.M)
    names += [u[len("file://"):] for u in m.group(1).split()]
    return [FRAGMENT if n == "phone-fajita.cfg" else os.path.join(files, "files", n) for n in names]


class LockupTest(unittest.TestCase):
    def test_fragment(self):
        have = config(read(FRAGMENT))
        for opt, want in DETECTORS.items():
            self.assertEqual(have.get(opt), want, f"phone-fajita.cfg: {opt}")
        for opt in PANICS:
            self.assertEqual(have.get("CONFIG_PSTORE_RAM"), "y", f"{opt} without ramoops keeping the panic")
        self.assertIn("file://phone-fajita.cfg", read(RECIPE))

    def test_nura_configuration(self):
        if DEFCONFIG is None:
            self.skipTest("no Nura configuration given (the recipe's defconfig download)")
        base = config(nura())
        for opt, want in NEEDS.items():
            self.assertEqual(base.get(opt, "n"), want, opt)
        self.assertEqual(base.get("CONFIG_HAVE_HARDLOCKUP_DETECTOR_BUDDY"), "y")
        self.assertEqual(base.get("CONFIG_ARM64_PSEUDO_NMI", "n"), "n", "pseudo-NMI: the hard lockup detector would be the perf kind")

    def test_kario(self):
        if KARIO is None:
            self.skipTest("no kario checkout given")
        pstore = config(read(KARIO, "yocto", "meta-phone", "recipes-kernel", "linux", "files", "phone-pstore.cfg"))
        self.assertEqual(pstore.get("CONFIG_PANIC_TIMEOUT"), "5", "a lockup's panic would not restart the phone")
        lastboot = read(KARIO, "hal", "lastboot", "lastboot.go")
        for knob in ("softlockup_panic", "hardlockup_panic"):
            self.assertTrue(f'"{knob}"' in lastboot, f"kario's phone-lastboot leaves {knob} on without a pstore backend")

    def test_kconfig(self):
        if TREE is None or DEFCONFIG is None or KARIO is None:
            self.skipTest("needs a kario checkout, Nura's configuration and a Linux tree")
        tag = re.search(r'^SDM845_TAG = "(.*)"', read(RECIPE), re.M).group(1)
        head = subprocess.run(["git", "-C", TREE, "describe", "--tags", "--exact-match"], capture_output=True, text=True).stdout.strip()
        self.assertEqual(head, tag, f"{TREE} is not at the recipe's tag")
        tmp = tempfile.mkdtemp()
        try:
            base = os.path.join(tmp, "nura.config")
            with open(base, "w") as f:
                f.write(nura())
            env = dict(os.environ, ARCH="arm64")
            r = subprocess.run(["sh", os.path.join(TREE, "scripts", "kconfig", "merge_config.sh"), "-O", tmp, base] + kario_fragments(),
                               cwd=TREE, env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            got = config(read(tmp, ".config"))
            for opt, want in RESOLVED.items():
                self.assertEqual(got.get(opt, "n"), want, opt)
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    paths = [a for a in sys.argv[1:] if not a.startswith("-")]
    KARIO, DEFCONFIG, TREE = (paths + [None, None, None])[:3]
    unittest.main(argv=[a for a in sys.argv if a not in paths])
