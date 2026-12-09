#!/usr/bin/env python3
"""Test that the services calls need on the 6T below ModemManager have their
place for the kernel's OOM killer (kario's docs/17 §5.6), without a phone.

kario's meta-phone places its own services and ModemManager: telephonyd and
ModemManager at -900, after every app and other service. Below them the
6T's calls need the modem's file servers (rmtfs and tqftpserv, meta-qcom's
units with phone-qcom's drop-in), its VoLTE bearers (81voltd), the SIM's
session as cards come and go and the modem restarts (phone-qcom-uim-watch)
and a call's sound (q6voiced, with this layer's drop-in). Left at 0, the
kernel chooses them by size beside the app in front.

Checked: each of them ends at -900 as systemd reads its unit and drop-ins
(the last OOMScoreAdjust counts), the recipes install those drop-ins for
those units, and every other long-running unit of the layers has one of
kario's places, so a new one cannot stay at 0 unnoticed.

    oom-test.py
"""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LAYERS = ("meta-kario-qcom", "meta-kario-sdm845")
BSP = os.path.join(ROOT, "meta-kario-qcom", "recipes-bsp")
PHONE_QCOM = os.path.join(BSP, "phone-qcom")
# Each unit of the modem chain and the files systemd reads for it, in order.
MODEM = {
    "81voltd.service": [os.path.join(BSP, "81voltd", "files", "81voltd.service")],
    "phone-qcom-uim-watch.service": [os.path.join(PHONE_QCOM, "files", "phone-qcom-uim-watch.service")],
    "rmtfs.service": [os.path.join(PHONE_QCOM, "files", "modem-restart.conf"), os.path.join(PHONE_QCOM, "files", "rmtfs-writable.conf")],
    "tqftpserv.service": [os.path.join(PHONE_QCOM, "files", "modem-restart.conf")],
    "q6voiced.service": [os.path.join(BSP, "q6voiced", "files", "10-kario.conf")],
}
# kario's places for services (docs/17 §5.6): the screen and calls, the
# other services, the stand-ins for cloud servers.
PLACES = ("-900", "-200", "500")


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def oom_score(text):
    """The OOMScoreAdjust systemd applies (the last one), None if unset."""
    got = re.findall(r"^OOMScoreAdjust=(.*)$", text, re.M)
    return got[-1].strip() if got else None


def units():
    out = {}
    for layer in LAYERS:
        for d, _, names in os.walk(os.path.join(ROOT, layer)):
            for n in names:
                if n.endswith(".service"):
                    out[n] = read(os.path.join(d, n))
    return out


class OOMScores(unittest.TestCase):
    def test_the_last_assignment_counts(self):
        self.assertIsNone(oom_score("[Service]\nRestart=always\n"))
        self.assertEqual(oom_score("[Service]\nOOMScoreAdjust=-200\n[Service]\nOOMScoreAdjust=-900\n"), "-900")

    def test_the_modem_chain(self):
        for unit, files in MODEM.items():
            self.assertEqual(oom_score("".join(read(f) for f in files)), "-900", unit)

    def test_the_drop_ins_reach_their_units(self):
        recipe = read(os.path.join(PHONE_QCOM, "phone-qcom_0.1.bb"))
        self.assertIn("file://modem-restart.conf", recipe)
        loop = re.search(r"for unit in ([^;]+); do\n(.*?)\n\s*done", recipe, re.S)
        self.assertIsNotNone(loop)
        self.assertEqual(sorted(loop.group(1).split()), ["rmtfs", "tqftpserv"])
        self.assertRegex(loop.group(2), r"modem-restart\.conf \$\{D\}\$\{systemd_system_unitdir\}/\$unit\.service\.d/")
        self.assertRegex(recipe, r"FILES:\$\{PN\}-uim = [^\n]*(?:\n[^\n]*)*rmtfs\.service\.d \$\{systemd_system_unitdir\}/tqftpserv\.service\.d")
        q6 = read(os.path.join(BSP, "q6voiced", "q6voiced_0.3.1.bb"))
        self.assertIn("file://10-kario.conf", q6)
        self.assertRegex(q6, r"10-kario\.conf \$\{D\}\$\{systemd_system_unitdir\}/q6voiced\.service\.d/")

    def test_every_long_running_unit_has_a_place(self):
        missing = {}
        for name, text in units().items():
            if re.findall(r"^Type=(\S+)", text, re.M)[-1:] == ["oneshot"]:
                continue
            score = oom_score(text)
            if score not in PLACES:
                missing[name] = score
        self.assertEqual(missing, {})


if __name__ == "__main__":
    unittest.main()
