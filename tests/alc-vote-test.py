#!/usr/bin/env python3
"""Test the ALC test kernel, linux-sdm845-alctest, without a phone.

The OnePlus 6T's boot loader leaves a vote on RPMh's ALC BCM, which no
interconnect node maps to, so Linux never drops it, and the SoC never
reaches CX collapse or AOSS sleep in suspend (kario's 39-oneplus-6t.md
§16.16: qcom_stats' aosd and cxsd at 0 all night). Michael Auer's patch,
v2 of 2026-11-20, replaces it when the BCM voter probes. It goes only into
the test kernel, for one night's fastboot boot; the flashed kernel,
linux-sdm845, stays as it is.

Checked: the recipes (the flashed kernel has no patch of bcm-voter.c and
stays the machine's; the test kernel is it with that one patch, under
names of its own, and nothing installs it), the patch as posted, and
tests/alcvote/bcm-voter.c (the tag's, with the recipe's patches of it) on
tests/alcvote/rpmh.c's cache: with the patch the voter's probe sends
(12, 0) active-only and no suspend writes ALC into the sleep or wake TCS
(the (0, 0) sleep and wake values are equal, which rpmh_flush() skips),
so (12, 0) holds while the apps subsystem sleeps; without it nothing
touches ALC.

    alc-vote-test.py [cc]
"""
import glob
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
SRC = os.path.join(HERE, "alcvote")
LAYER = os.path.join(ROOT, "meta-kario-sdm845")
RECIPE_DIR = os.path.join(LAYER, "recipes-kernel", "linux")
RECIPE = os.path.join(RECIPE_DIR, "linux-sdm845_7.1.bb")
TEST_RECIPE = os.path.join(RECIPE_DIR, "linux-sdm845-alctest_7.1.bb")
MACHINE = os.path.join(LAYER, "conf", "machine", "oneplus-fajita.conf")
PATCH = "0006-interconnect-qcom-bcm-voter-Clear-the-ALC-vote-left-by-the-bootloader.patch"
# tests/alcvote/{bcm-voter,rpmh}.c are files of this tag.
VENDORED_TAG = "sdm845-7.1-rc1-r0"
VENDORED_REV = "85f1df2a4ec71d7a91dd95a7a49f889d1595ffa8"
KERNEL_FILE = "drivers/interconnect/qcom/bcm-voter.c"
CC = os.environ.get("CC", "cc")


def read(path):
    with open(path) as f:
        return f.read()


def recipe_var(text, name):
    m = re.search(r'^%s = "([^"]*)"' % re.escape(name), text, re.M)
    return m.group(1) if m else None


def recipe_patches(text):
    return re.findall(r'file://([^\s";]+\.patch)', text)


def patches_of(patches, path):
    """Those of patches that change path."""
    return [p for p in patches if ("+++ b/%s\n" % path) in read(os.path.join(RECIPE_DIR, "files", p))]


def build(tmp, name, patches):
    """Builds harness.c with tests/alcvote/rpmh.c and bcm-voter.c, patched
    with patches; returns the program."""
    tree = os.path.join(tmp, name)
    src = os.path.join(tree, KERNEL_FILE)
    os.makedirs(os.path.dirname(src))
    shutil.copy(os.path.join(SRC, "bcm-voter.c"), src)
    for p in patches:
        with open(os.path.join(RECIPE_DIR, "files", p)) as f:
            subprocess.run(["patch", "-p1", "--quiet", "--forward", "--no-backup-if-mismatch", "-d", tree],
                           stdin=f, check=True)
    prog = os.path.join(tmp, name + "-harness")
    # Linux builds without -Wsign-compare and with -Wno-pointer-sign
    # (bcm-voter.c hands rpmh_write_batch() an int array for its u32 *).
    subprocess.run(shlex.split(CC) + ["-std=gnu11", "-O2", "-Wall", "-Wextra", "-Wno-unused-parameter",
                                      "-Wno-sign-compare", "-Wno-pointer-sign", "-Werror", "-I", SRC,
                                      '-DRPMH_C="%s"' % os.path.join(SRC, "rpmh.c"),
                                      '-DBCM_VOTER_C="%s"' % src,
                                      "-o", prog, os.path.join(SRC, "harness.c")], check=True)
    return prog


def run(prog, *steps):
    out = subprocess.run([prog, *steps], capture_output=True, text=True, timeout=30)
    if out.returncode != 0:
        raise AssertionError("harness exited %d: %s" % (out.returncode, out.stderr.strip()))
    return out.stdout.splitlines()


class Recipes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.recipe = read(RECIPE)
        cls.test_recipe = read(TEST_RECIPE)

    def test_vendored_source_is_the_recipes(self):
        self.assertEqual(recipe_var(self.recipe, "SDM845_TAG"), VENDORED_TAG,
                         "the recipe builds another tag: copy its bcm-voter.c and rpmh.c into tests/alcvote/")
        self.assertEqual(recipe_var(self.recipe, "SRCREV_machine"), VENDORED_REV)

    def test_the_flashed_kernel_has_no_patch_of_bcm_voter(self):
        self.assertEqual(patches_of(recipe_patches(self.recipe), KERNEL_FILE), [])
        self.assertNotIn(PATCH, self.recipe)

    def test_the_machine_kernel_is_linux_sdm845(self):
        self.assertEqual(recipe_var(read(MACHINE), "PREFERRED_PROVIDER_virtual/kernel"), "linux-sdm845")

    def test_the_test_kernel_is_linux_sdm845_and_the_patch(self):
        text = self.test_recipe
        self.assertRegex(text, r"(?m)^require linux-sdm845_7\.1\.bb$")
        self.assertEqual(re.findall(r"(?m)^SRC_URI\S*\s*\S*=", text), ["SRC_URI +="])
        self.assertEqual(recipe_patches(text), [PATCH])
        self.assertEqual(patches_of(recipe_patches(text), KERNEL_FILE), [PATCH])

    def test_the_test_kernel_has_names_of_its_own(self):
        text = self.test_recipe
        name = recipe_var(text, "KERNEL_PACKAGE_NAME")
        self.assertTrue(name and name != "kernel", "linux-sdm845-alctest would build packages named kernel")
        self.assertEqual(recipe_var(text, "PHONE_BOOTIMG_NAME"), "boot-${MACHINE}-alctest.img")
        self.assertRegex(text, r'(?m)^PHONE_BOOTIMG_CMDLINE:append = " kario\.alctest=1"$')
        self.assertEqual(re.findall(r"(?m)^(?:PROVIDES|RPROVIDES|PREFERRED_|KERNEL_IMAGETYPE)\S*.*$", text),
                         ['PROVIDES:remove = "virtual/kernel"'])

    def test_nothing_installs_the_test_kernel(self):
        name = recipe_var(self.test_recipe, "KERNEL_PACKAGE_NAME")
        users = []
        for path in glob.glob(os.path.join(ROOT, "meta-*", "**", "*"), recursive=True):
            if path == TEST_RECIPE or not path.endswith((".bb", ".bbappend", ".bbclass", ".inc", ".conf")):
                continue
            text = read(path)
            if "linux-sdm845-alctest" in text or name in text:
                users.append(os.path.relpath(path, ROOT))
        self.assertEqual(users, [])


class Patch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = read(os.path.join(RECIPE_DIR, "files", PATCH))
        cls.head = cls.text.split("\n---\n")[0]

    def test_it_is_auers_v2_as_posted(self):
        self.assertTrue(self.text.startswith("From: Michael Auer <mick@yoxcu.de>\n"))
        self.assertIn("Subject: [PATCH v2] interconnect: qcom: bcm-voter: Clear the ALC vote left by\n", self.head)
        self.assertIn("\nSigned-off-by: Michael Auer <mick@yoxcu.de>\n", self.head)
        self.assertIn("\nUpstream-Status: Submitted [https://patchew.org/linux/20261120122152.198114-1-mick@yoxcu.de/]",
                      self.head)

    def test_it_adds_to_bcm_voter_c_alone(self):
        diff = self.text.split("\ndiff --git ", 1)[1].rsplit("\n-- \n", 1)[0]
        self.assertEqual(re.findall(r"(?m)^\+\+\+ b/(\S+)$", diff), [KERNEL_FILE])
        self.assertEqual(re.findall(r"(?m)^-(?!-- a/)", diff), [])


class AlcVote(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="alc-vote-test.")
        cls.patched = build(cls.tmp, "patched", patches_of(recipe_patches(read(TEST_RECIPE)), KERNEL_FILE))
        cls.pristine = build(cls.tmp, "pristine", patches_of(recipe_patches(read(RECIPE)), KERNEL_FILE))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def test_the_probe_votes_12_0_active_only_and_it_holds_asleep(self):
        self.assertEqual(run(self.patched, "probe", "suspend"), [
            "probe: amc ALC (12, 0)",
            "suspend:",
            "asleep: ALC (12, 0)",
        ])

    def test_no_suspend_writes_alc_beside_another_resource(self):
        self.assertEqual(run(self.patched, "probe", "cx", "suspend", "cx", "suspend"), [
            "probe: amc ALC (12, 0)",
            "cx: amc cx.lvl 3",
            "suspend: sleep cx.lvl 0; wake cx.lvl 3",
            "cx: amc cx.lvl 3",
            "suspend:",
            "asleep: ALC (12, 0); cx.lvl 0",
        ])

    def test_a_soc_without_alc_in_cmd_db_is_as_before(self):
        steps = ["probe", "cx", "suspend"]
        want = [
            "probe:",
            "cx: amc cx.lvl 3",
            "suspend: sleep cx.lvl 0; wake cx.lvl 3",
            "asleep: cx.lvl 0",
        ]
        self.assertEqual(run(self.patched, "--no-alc", *steps), want)
        self.assertEqual(run(self.pristine, "--no-alc", *steps), want)

    def test_an_unanswered_vote_is_logged_and_stops_there(self):
        self.assertEqual(run(self.patched, "--no-answer", "probe", "suspend"), [
            "probe: amc ALC (12, 0) unanswered; dev_err Error sending ALC AMC RPMH request (-110)",
            "suspend:",
            "asleep: ALC boot loader's",
        ])

    def test_without_the_patch_the_boot_loaders_vote_stays(self):
        self.assertEqual(run(self.pristine, "probe", "cx", "suspend"), [
            "probe:",
            "cx: amc cx.lvl 3",
            "suspend: sleep cx.lvl 0; wake cx.lvl 3",
            "asleep: ALC boot loader's; cx.lvl 0",
        ])


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        CC = sys.argv.pop(1)
    unittest.main()
