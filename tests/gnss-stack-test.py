#!/usr/bin/env python3
"""The package list check of the OnePlus 6T's GPS: the 6T's image has every
part postmarketOS (Nura) runs for the GPS of its SDM845 phones, as read on
2026-12-01 in pmaports 166e98e (device-oneplus-fajita, soc-qcom,
firmware-oneplus-sdm845, linux-postmarketos-qcom-sdm845) and Alpine's aports
b5e3b11 (msm-modem, libqmi, modemmanager), without a phone.

The GNSS engine is the modem's (the MPSS): no kernel GNSS driver serves it
(Nura's kernel has the GNSS core and none of its drivers). The phone reaches
it over QRTR with QMI's LOC service, through ModemManager's Location
interface, which is kario's receiver of a board with gnss = "modemmanager"
(kario's location/mm.go). Checked:

- kernel (phone-fajita.cfg): the modem's remoteproc and sysmon, the shared
  memory rmtfs serves, QRTR and its transport, the protection domain mapper
  the modem asks when it starts, each y or m (the machine installs the
  kernel's modules); with the Nura configuration the recipe pins (its
  checksum) they are still set after the merge.
- firmware (firmware-oneplus-sdm845, the commit Nura's package 19 installs):
  the modem's mba.mbn and modem.mbn, and its domain lists.
- userspace, installed whatever the SKU (not under PHONE_BRINGUP or
  PHONE_IMS): qrtr, rmtfs, tqftpserv, ModemManager, libqmi with qmicli
  (Alpine's qmi-utils), and phone-qcom-gnss (soc-qcom-modem's
  modem-gnss.service: the engine unlocked for the phone's own sessions,
  every NMEA sentence), which needs libqmi and ModemManager.
- with a kario checkout: its 6T board reads the GPS through ModemManager
  (gnss and modem are "modemmanager").

Each check also runs on the 6T's files with one part taken out (a package,
or moved under PHONE_BRINGUP; an option unset; a firmware file) and must
refuse them: a machine without phone-qcom-gnss, as before weatherloc, fails.

    gnss-stack-test.py [kario checkout] [Nura's sdm845 configuration]
"""
import hashlib
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOP = os.path.dirname(HERE)
SDM845 = os.path.join(TOP, "meta-kario-sdm845")
MACHINE = os.path.join(SDM845, "conf", "machine", "oneplus-fajita.conf")
LINUX = os.path.join(SDM845, "recipes-kernel", "linux")
FRAGMENT = os.path.join(LINUX, "files", "phone-fajita.cfg")
KERNEL = os.path.join(LINUX, "linux-sdm845_7.1.bb")
FIRMWARE = os.path.join(SDM845, "recipes-bsp", "firmware-oneplus-sdm845", "firmware-oneplus-sdm845_19.bb")
PHONE_QCOM = os.path.join(TOP, "meta-kario-qcom", "recipes-bsp", "phone-qcom", "phone-qcom_0.1.bb")

# Nura's kernel options on the way to the modem's GNSS engine.
OPTIONS = ("CONFIG_QCOM_Q6V5_MSS", "CONFIG_QCOM_SYSMON", "CONFIG_QCOM_RMTFS_MEM",
           "CONFIG_QRTR", "CONFIG_QRTR_SMD", "CONFIG_QCOM_PD_MAPPER")
# The modem's files of those Nura's firmware-oneplus-sdm845 installs.
MODEM_FIRMWARE = ("mba.mbn", "modem.mbn", "modemr.jsn", "modemuw.jsn")
# The 6T's package for each part of Nura's.
PACKAGES = {
    "kernel-modules": "linux-postmarketos-qcom-sdm845's modules (the modem's remoteproc, sysmon)",
    "firmware-oneplus-sdm845": "firmware-oneplus-sdm845",
    "qrtr": "qrtr (libqrtr)",
    "rmtfs": "rmtfs (msm-modem-uim-selection's)",
    "tqftpserv": "tqftpserv (soc-qcom's)",
    "modemmanager": "modemmanager",
    "libqmi": "qmi-utils (qmicli, which modem-gnss.service runs)",
    "phone-qcom-gnss": "soc-qcom-modem's modem-gnss.service",
}
# What phone-qcom-gnss's scripts call: qmicli, and ModemManager first.
GNSS_NEEDS = ("libqmi", "modemmanager")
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


def installed(machine):
    """The packages a machine installs whatever the SKU: the words of its
    MACHINE_ESSENTIAL_EXTRA_RDEPENDS, without any ${...} (a variable such as
    PHONE_IMS_PACKAGES, or Python deciding on PHONE_BRINGUP)."""
    out = set()
    for m in re.finditer(r'^MACHINE_ESSENTIAL_EXTRA_RDEPENDS(?::append)?\s*(?:\+=|\.=|\?\?=|\?=|=)\s*"([^"]*)"',
                         re.sub(r"\\\n", " ", machine), re.M):
        out.update(re.sub(r"\$\{[^}]*\}", " ", m.group(1)).split())
    return out


def missing_packages(machine):
    have = installed(machine)
    return [p for p in PACKAGES if p not in have]


def missing_options(fragment):
    have = config(fragment)
    return [o for o in OPTIONS if have.get(o) not in ("y", "m")]


def missing_firmware(recipe):
    m = re.search(r'^FW_QCOM\s*=\s*"([^"]*)"', re.sub(r"\\\n", " ", recipe), re.M)
    have = m.group(1).split() if m else []
    return [f for f in MODEM_FIRMWARE if f not in have]


def word(name):
    return re.compile(rf"(?<![\w-]){re.escape(name)}(?![\w-])")


class GnssStack(unittest.TestCase):
    def test_packages(self):
        missing = missing_packages(read(MACHINE))
        self.assertEqual(missing, [], "oneplus-fajita.conf does not install, whatever the SKU: " +
                         "; ".join(f"{p} (Nura: {PACKAGES[p]})" for p in missing))

    def test_gnss_needs(self):
        m = re.search(r'^RDEPENDS:\$\{PN\}-gnss\s*=\s*"([^"]*)"', read(PHONE_QCOM), re.M)
        self.assertIsNotNone(m, "phone-qcom-gnss has no RDEPENDS")
        for need in GNSS_NEEDS:
            self.assertIn(need, m.group(1).split(), f"phone-qcom-gnss without {need}")

    def test_kernel(self):
        self.assertIn("file://phone-fajita.cfg", read(KERNEL))
        self.assertEqual(missing_options(read(FRAGMENT)), [], "phone-fajita.cfg: neither y nor m")

    def test_firmware(self):
        self.assertEqual(missing_firmware(read(FIRMWARE)), [], "firmware-oneplus-sdm845's FW_QCOM")

    def test_refuses_a_part_taken_out(self):
        machine, fragment, firmware = read(MACHINE), read(FRAGMENT), read(FIRMWARE)
        for p in PACKAGES:
            with self.subTest(package=p):
                self.assertIn(p, missing_packages(word(p).sub("", machine)))
        gnss = word("phone-qcom-gnss")
        bringup = "'phone-bringup libcamera-tools iw'"
        self.assertIn(bringup, machine)
        moved = gnss.sub("", machine).replace(bringup, bringup[:-1] + " phone-qcom-gnss'")
        self.assertIn("phone-qcom-gnss", missing_packages(moved), "installed only while bringing the phone up")
        moved = gnss.sub("", machine).replace('PHONE_IMS_PACKAGES = "', 'PHONE_IMS_PACKAGES = "phone-qcom-gnss ')
        self.assertIn("phone-qcom-gnss", missing_packages(moved), "installed only with PHONE_IMS")
        for o in OPTIONS:
            with self.subTest(option=o):
                gone = re.sub(rf"^{o}=.*\n", "", fragment, flags=re.M)
                self.assertIn(o, missing_options(gone))
                self.assertIn(o, missing_options(gone + f"# {o} is not set\n"))
        for f in MODEM_FIRMWARE:
            with self.subTest(firmware=f):
                self.assertIn(f, missing_firmware(word(f).sub("", firmware)))

    def test_nura_configuration(self):
        if DEFCONFIG is None:
            self.skipTest("no Nura configuration given (the recipe's defconfig download)")
        with open(DEFCONFIG, "rb") as f:
            raw = f.read()
        pinned = re.search(r'SRC_URI\[defconfig\.sha256sum\] = "([0-9a-f]{64})"', read(KERNEL)).group(1)
        self.assertEqual(hashlib.sha256(raw).hexdigest(), pinned, f"{DEFCONFIG} is not the configuration linux-sdm845 pins")
        merged = "".join(f"{o}={v}\n" for o, v in dict(config(raw.decode()), **config(read(FRAGMENT))).items() if v != "n")
        self.assertEqual(missing_options(merged), [])
        self.assertEqual(missing_options(raw.decode()), [], "Nura's own configuration")

    def test_kario(self):
        if KARIO is None:
            self.skipTest("no kario checkout given")
        board = read(KARIO, "sku", "boards", "oneplus-fajita.toml")
        for key in ("gnss", "modem"):
            self.assertRegex(board, rf'(?m)^{key} = "modemmanager"$', f"kario's 6T board: {key}")


if __name__ == "__main__":
    paths = [a for a in sys.argv[1:] if not a.startswith("-")]
    KARIO, DEFCONFIG = (paths + [None, None])[:2]
    unittest.main(argv=[a for a in sys.argv if a not in paths])
