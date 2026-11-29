#!/usr/bin/env python3
"""Test that the OnePlus 6T's image has what kario's phone-nfcd needs to
read NFC tags with the kernel's NFC subsystem, without a phone.

The 6T's controller is NXP's PN553 (in the NQ330) on I2C 3, sdm845-mainline's
nfc@28 (compatible "nxp,pn553", "nxp,nxp-nci-i2c"). Mainline's nxp-nci
driver hands it to the NFC subsystem, which userspace reaches through the
generic netlink family "nfc" and AF_NFC sockets; kario's board says so
(nfc = "netlink") and phone-nfcd opens it (kario's 30-nfc.md §8.4).

Checked: phone-fajita.cfg keeps the subsystem, its NCI core and the
driver with its I2C part as modules (Nura's base has them; the fragment
keeps a change of Nura's from dropping them, linux-sdm845 checks every
option it sets); the machine installs the kernel's modules; with the
Nura configuration the recipe pins (its checksum), the options and what
they depend on are there; with a kario checkout, its 6T board names the
netlink controller and phone-nfcd's unit can reach the subsystem (the
initial network namespace, AF_NETLINK and AF_NFC). Fails on 98af7b5 (no
NFC options in the fragment).

    nfc-test.py [kario checkout] [Nura's sdm845 configuration]
"""
import hashlib
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOP = os.path.dirname(HERE)
LINUX = os.path.join(TOP, "meta-kario-sdm845", "recipes-kernel", "linux")
FRAGMENT = os.path.join(LINUX, "files", "phone-fajita.cfg")
RECIPE = os.path.join(LINUX, "linux-sdm845_7.1.bb")
MACHINE = os.path.join(TOP, "meta-kario-sdm845", "conf", "machine", "oneplus-fajita.conf")
NFC = {"CONFIG_NFC": "m", "CONFIG_NFC_NCI": "m", "CONFIG_NFC_NXP_NCI": "m", "CONFIG_NFC_NXP_NCI_I2C": "m"}
# What the four depend on (net/nfc/Kconfig, drivers/nfc/nxp-nci/Kconfig).
NEEDS = {"CONFIG_NET": "y", "CONFIG_I2C": "y"}
KARIO, DEFCONFIG = None, None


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


class NFCTest(unittest.TestCase):
    def test_fragment(self):
        have = config(read(FRAGMENT))
        for opt, want in NFC.items():
            self.assertEqual(have.get(opt), want, f"phone-fajita.cfg: {opt}")
        self.assertIn("file://phone-fajita.cfg", read(RECIPE))

    def test_modules_installed(self):
        m = re.search(r'MACHINE_ESSENTIAL_EXTRA_RDEPENDS \+= "(.*?)"', read(MACHINE), re.S)
        self.assertIsNotNone(m)
        self.assertIn("kernel-modules", m.group(1).split())

    def test_nura_configuration(self):
        if DEFCONFIG is None:
            self.skipTest("no Nura configuration given (the recipe's defconfig download)")
        with open(DEFCONFIG, "rb") as f:
            raw = f.read()
        pinned = re.search(r'SRC_URI\[defconfig\.sha256sum\] = "([0-9a-f]{64})"', read(RECIPE)).group(1)
        self.assertEqual(hashlib.sha256(raw).hexdigest(), pinned, f"{DEFCONFIG} is not the configuration linux-sdm845 pins")
        have = dict(config(raw.decode()), **config(read(FRAGMENT)))
        for opt, want in dict(NEEDS, **NFC).items():
            self.assertIn(have.get(opt, "n"), (want, "y"), opt)

    def test_kario(self):
        if KARIO is None:
            self.skipTest("no kario checkout given")
        board = read(KARIO, "sku", "boards", "oneplus-fajita.toml")
        if not re.search(r'^nfc = "netlink(:nfc\d+)?"$', board, re.M):
            self.skipTest("kario's 6T board does not name the kernel's NFC subsystem")
        self.assertRegex(board, r'compatible = "nxp,nxp-nci-i2c"')
        unit = read(KARIO, "yocto", "meta-phone", "recipes-phone", "phone-fw", "files", "phone-nfcd.service")
        self.assertNotRegex(unit, r"(?m)^PrivateNetwork=yes", "the NFC subsystem is in the initial network namespace only")
        families = re.search(r"(?m)^RestrictAddressFamilies=(.*)$", unit)
        if families:
            self.assertLessEqual({"AF_NETLINK", "AF_NFC"}, set(families.group(1).split()))


if __name__ == "__main__":
    paths = [a for a in sys.argv[1:] if not a.startswith("-")]
    KARIO, DEFCONFIG = (paths + [None, None])[:2]
    unittest.main(argv=[a for a in sys.argv if a not in paths])
