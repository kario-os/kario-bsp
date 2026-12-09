#!/usr/bin/env python3
"""Test that the OnePlus 6T's machine builds for its own processor, without
building it.

Image 016 to 017b: the browser's web process died of SIGILL on
libfontconfig's udot, ARMv8.2's optional dot product instruction
(DOTPROD). The machine took oe-core's cortexa75-cortexa55 tune, whose
-mcpu=cortex-a75.cortex-a55 lets GCC use it; the 6T's Kryo 385 has none
(its /proc/cpuinfo lists no asimddp, kario's docs/39-oneplus-6t.md
§14.29). The machine takes kario's meta-phone kryo385 tune instead
(conf/machine/include/tune-kryo385.inc): with a kario checkout, that tune
gives GCC (and clang) the Kryo 385 without DOTPROD in a package
architecture of its own, kario's board for the machine lists the phone's
features without asimddp and runs the image check of them on every image
(tools/sku.py's kas overlay), and the web test's QEMU image takes the same
tune. Fails on 03f2ed5 (cortexa75-cortexa55).

    tune-test.py [kario checkout]
"""
import os
import re
import sys
import tomllib
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
MACHINE = os.path.join(os.path.dirname(HERE), "meta-kario-sdm845", "conf", "machine", "oneplus-fajita.conf")
TUNE = "conf/machine/include/tune-kryo385.inc"
KARIO = os.path.abspath(sys.argv.pop(1)) if __name__ == "__main__" and len(sys.argv) > 1 else None


def read(*p):
    with open(os.path.join(*p), encoding="utf-8") as f:
        return f.read()


class Tune(unittest.TestCase):
    def test_the_machine_takes_kryo385(self):
        machine = read(MACHINE)
        code = [l for l in machine.splitlines() if not l.lstrip().startswith("#")]
        self.assertIn('DEFAULTTUNE ?= "kryo385"', code)
        self.assertIn(f"require {TUNE}", code)
        self.assertEqual([l for l in code if "tune-" in l and TUNE not in l], [])
        self.assertNotIn("cortexa75-cortexa55", "\n".join(code))

    @unittest.skipUnless(KARIO, "no kario checkout")
    def test_kario_has_the_tune_and_checks_the_image(self):
        kario = KARIO
        tune = read(kario, "yocto", "meta-phone", TUNE)
        self.assertIn('KRYO385_MCPU = "cortex-a75.cortex-a55+nodotprod"', tune)
        self.assertIn('KRYO385_MCPU:toolchain-clang = "cortex-a55+nodotprod"', tune)
        self.assertIn('-mcpu=${KRYO385_MCPU}', tune)
        self.assertRegex(tune, r'(?m)^ARMPKGARCH:tune-kryo385\s+= "kryo385"$')
        board = tomllib.loads(read(kario, "sku", "boards", "oneplus-fajita.toml"))
        self.assertEqual(board["machine"], "oneplus-fajita")
        self.assertNotIn("asimddp", board["cpu"]["features"])
        self.assertIn("lrcpc", board["cpu"]["features"])
        self.assertTrue(os.path.isfile(os.path.join(kario, "yocto", "meta-phone", "classes-recipe", "phone-cpucheck.bbclass")))
        webtune = read(kario, "yocto", "meta-phone-webtest", "conf", "machine", "include", "arm", "armv8a", "tune-cortexa57.inc")
        self.assertIn(f"require {TUNE}", webtune)


if __name__ == "__main__":
    unittest.main()
