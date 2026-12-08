#!/usr/bin/env python3
"""Test that the OnePlus 6T's bring-up image has iw, without building it.

Report 011: the 5 GHz network of an AX6000 router never authenticated
while its 2.4 GHz network joined. What decides 5 GHz is the regulatory
domain cfg80211 holds the radio to and the access point's channel and
width, and the image had nothing to show them: `iw reg get` and
`iw dev wlan0 scan dump` are the tester's steps (kario's
docs/39-oneplus-6t.md, section 14.25).

    wifi-diag-test.py
"""
import os
import re
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
MACHINE = os.path.join(os.path.dirname(HERE), "meta-kario-sdm845", "conf", "machine", "oneplus-fajita.conf")


def rdepends(text):
    m = re.search(r'^MACHINE_ESSENTIAL_EXTRA_RDEPENDS \+= "(.*?)"$', text, re.M | re.S)
    return m.group(1) if m else None


class WifiDiag(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(MACHINE) as f:
            cls.machine = f.read()

    def test_bringup_image_has_iw(self):
        deps = rdepends(self.machine)
        self.assertIsNotNone(deps, "no MACHINE_ESSENTIAL_EXTRA_RDEPENDS in the machine")
        bringup = re.search(r"\$\{@'([^']*)' if d\.getVar\('PHONE_BRINGUP'\) == '1' else ''\}", deps)
        self.assertIsNotNone(bringup, "no bring-up packages in the machine's RDEPENDS")
        self.assertIn("iw", bringup.group(1).split())

    def test_bringup_is_on_by_default(self):
        self.assertRegex(self.machine, r'(?m)^PHONE_BRINGUP \?\?= "1"$')

    def test_regulatory_database_is_installed(self):
        self.assertIn("wireless-regdb-static", rdepends(self.machine).split())


if __name__ == "__main__":
    unittest.main()
