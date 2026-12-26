#!/usr/bin/env python3
"""Test the VHT capability ath10k gives mac80211, as linux-sdm845 builds
it (its patches applied), without a phone.

On the OnePlus 6T the 5 GHz network of an AX6000 router never joined
(report 011): every attempt ended with "send auth ... (try 3/3)" and
"authentication with ... timed out" within a second, while the router's
2.4 GHz network joined at once. WCN3990's firmware word claims 160 and
80+80 MHz (Supported Channel Width Set 2) with Extended NSS BW Support 1,
a reserved pair, on a chip without 160 MHz rates, and ath10k passes it on
as it is; mac80211 then brings a 160 MHz access point's channel up at
160 MHz before authenticating. tests/ath10k/mac.c is the part of mac.c of
the tag the recipe builds that makes the capability; harness.c prints it.

Checked: with the patches the WCN3990 word loses the channel width and
Extended NSS BW fields and nothing else (the value qcacld-3.0 puts on the
air on the same chip); hardware with 160 MHz rates keeps its word and its
highest rates. Without the patches the 160 MHz claim stays.

    ath10k-vht-test.py [cc]
"""
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "ath10k")
RECIPE_DIR = os.path.join(os.path.dirname(HERE), "meta-kario-sdm845", "recipes-kernel", "linux")
RECIPE = os.path.join(RECIPE_DIR, "linux-sdm845_7.1.bb")
# tests/ath10k/mac.c is a part of mac.c at this tag.
VENDORED_TAG = "sdm845-7.1-rc1-r0"
VENDORED_REV = "85f1df2a4ec71d7a91dd95a7a49f889d1595ffa8"
KERNEL_FILE = "drivers/net/wireless/ath/ath10k/mac.c"
CC = os.environ.get("CC", "cc")

# The word WCN3990 firmware reports (a capture of its association request:
# Supported Channel Width Set 2, Extended NSS BW Support 1), and QCA9984's
# highest 160 MHz rates in hw.c.
WCN3990 = "0x738139fa"
QCA9984_160 = ("1560", "1560")


def recipe_var(text, name):
    m = re.search(r'^%s = "([^"]*)"' % name, text, re.M)
    return m.group(1) if m else None


def recipe_patches(text, path):
    """The recipe's patches that change path."""
    out = []
    for p in re.findall(r'file://([^\s";]+\.patch)', text):
        with open(os.path.join(RECIPE_DIR, "files", p)) as f:
            if ("+++ b/%s\n" % path) in f.read():
                out.append(p)
    return out


def build(tmp, name, patches):
    """Builds harness.c with tests/ath10k/mac.c, patched with patches; returns the program."""
    tree = os.path.join(tmp, name)
    src = os.path.join(tree, KERNEL_FILE)
    os.makedirs(os.path.dirname(src))
    shutil.copy(os.path.join(SRC, "mac.c"), src)
    for p in patches:
        with open(os.path.join(RECIPE_DIR, "files", p)) as f:
            subprocess.run(["patch", "-p1", "--quiet", "--forward", "--no-backup-if-mismatch", "-d", tree],
                           stdin=f, check=True)
    glue = os.path.join(tree, "glue.c")
    with open(glue, "w") as f:
        f.write('#include "fake-kernel.h"\n#include "%s"\n'
                "struct ieee80211_sta_vht_cap ath10k_create_vht_cap_of(struct ath10k *ar)\n"
                "{\n\treturn ath10k_create_vht_cap(ar);\n}\n" % src)
    prog = os.path.join(tmp, name + "-harness")
    subprocess.run(shlex.split(CC) + ["-std=gnu11", "-O2", "-Wall", "-Wextra", "-Werror", "-I", SRC,
                                      "-o", prog, glue, os.path.join(SRC, "harness.c")], check=True)
    return prog


def vht(prog, word, rates=("0", "0")):
    out = subprocess.run([prog, word, *rates], capture_output=True, text=True, timeout=30)
    if out.returncode != 0:
        raise AssertionError("harness exited %d: %s" % (out.returncode, out.stderr.strip()))
    return out.stdout.strip()


class Ath10kVht(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(RECIPE) as f:
            cls.recipe = f.read()
        cls.tmp = tempfile.mkdtemp(prefix="ath10k-vht-test.")
        cls.patched = build(cls.tmp, "patched", recipe_patches(cls.recipe, KERNEL_FILE))
        cls.pristine = build(cls.tmp, "pristine", [])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def test_vendored_source_is_the_recipes(self):
        self.assertEqual(recipe_var(self.recipe, "SDM845_TAG"), VENDORED_TAG,
                         "the recipe builds another tag: copy its mac.c's lines into tests/ath10k/mac.c")
        self.assertEqual(recipe_var(self.recipe, "SRCREV_machine"), VENDORED_REV)

    def test_a_patch_changes_mac_c(self):
        self.assertTrue(recipe_patches(self.recipe, KERNEL_FILE), "no patch of the recipe changes " + KERNEL_FILE)

    def test_wcn3990_advertises_at_most_80_mhz(self):
        self.assertEqual(vht(self.patched, WCN3990),
                         "cap 0x338139f2 width 0 ext_nss 0 rx_highest 0 tx_highest 0")

    def test_hardware_with_160_mhz_rates_keeps_its_word(self):
        self.assertEqual(vht(self.patched, WCN3990, QCA9984_160),
                         "cap 0x738139fa width 2 ext_nss 1 rx_highest 1560 tx_highest 1560")
        self.assertEqual(vht(self.patched, "0x338139f6", QCA9984_160),
                         "cap 0x338139f6 width 1 ext_nss 0 rx_highest 1560 tx_highest 1560")

    def test_without_the_patches_wcn3990_claims_160_mhz(self):
        self.assertEqual(vht(self.pristine, WCN3990),
                         "cap 0x738139fa width 2 ext_nss 1 rx_highest 0 tx_highest 0")


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        CC = sys.argv.pop(1)
    unittest.main()
