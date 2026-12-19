#!/usr/bin/env python3
"""Test the sleep test kernel's RPMh patch, without a phone.

rpmh_write() and rpmh_write_batch() at the recipe's tag wait 10 s for the
RSC's TX done, then return -ETIMEDOUT, giving back the request (on
rpmh_write()'s stack; kfree()'d by rpmh_write_batch()) while the TCS still
holds it: the TX done, when it comes, completes freed memory. Item 18 of
the oneplus6t-pmos fix collection saw that oops after a deep-sleep wake on
a OnePlus 6T, and its 0003 has both keep waiting, with a warning.

Checked: the flashed kernel has no patch of rpmh.c and the sleep test
kernel this one alone; and tests/alcvote/rpmh.c (the tag's) with the
recipe's patches of it, on an RSC answering at once, late or never: with
the patch a late TX done is waited for and the call returns 0 with
nothing left in the TCS, and one that never comes leaves the caller
waiting for ever after one warning (on the 6T's kernel the hung task
detector then only warns, phone-fajita.cfg); without it the call returns
-110 with the TCS still holding the requests. What it cannot show:
whether the RSC's TX done is ever that late, and what a caller stuck
waiting does to the phone.

    rpmh-timeout-test.py [cc]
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
ROOT = os.path.dirname(HERE)
SRC = os.path.join(HERE, "rpmhtimeout")
ALCVOTE = os.path.join(HERE, "alcvote")
RECIPE_DIR = os.path.join(ROOT, "meta-kario-sdm845", "recipes-kernel", "linux")
RECIPE = os.path.join(RECIPE_DIR, "linux-sdm845_7.1.bb")
TEST_RECIPE = os.path.join(RECIPE_DIR, "linux-sdm845-sleeptest_7.1.bb")
PATCH = "0008-soc-qcom-rpmh-keep-waiting-after-a-TX-done-timeout.patch"
KERNEL_FILE = "drivers/soc/qcom/rpmh.c"
WARNING = "WARN rpmh: no TX done after 10000 ms for addr %s, waiting"
CC = os.environ.get("CC", "cc")


def read(path):
    with open(path) as f:
        return f.read()


def recipe_patches(text):
    return re.findall(r'file://([^\s";]+\.patch)', text)


def patches_of(patches, path):
    """Those of patches that change path."""
    return [p for p in patches if ("+++ b/%s\n" % path) in read(os.path.join(RECIPE_DIR, "files", p))]


def apply(tmp, name, patches):
    """tests/alcvote/rpmh.c with patches applied, in a tree under tmp; its path."""
    src = os.path.join(tmp, name, KERNEL_FILE)
    os.makedirs(os.path.dirname(src))
    shutil.copy(os.path.join(ALCVOTE, "rpmh.c"), src)
    for p in patches:
        with open(os.path.join(RECIPE_DIR, "files", p)) as f:
            subprocess.run(["patch", "-p1", "--quiet", "--forward", "--no-backup-if-mismatch", "-F0",
                            "-d", os.path.join(tmp, name)], stdin=f, check=True)
    return src


def build(tmp, name, src):
    prog = os.path.join(tmp, name + "-harness")
    subprocess.run(shlex.split(CC) + ["-std=gnu11", "-O2", "-Wall", "-Wextra", "-Wno-unused-parameter",
                                      "-Wno-sign-compare", "-Wno-pointer-sign", "-Werror", "-I", ALCVOTE,
                                      '-DRPMH_C="%s"' % src, "-o", prog, os.path.join(SRC, "harness.c")],
                   check=True)
    return prog


def run(prog, *steps):
    out = subprocess.run([prog, *steps], capture_output=True, text=True, timeout=30)
    if out.returncode != 0:
        raise AssertionError("harness exited %d: %s" % (out.returncode, out.stderr.strip()))
    return out.stdout.splitlines()


def function(text, head):
    start = re.search(r"(?m)^%s[^;{]*\{" % re.escape(head), text).start()
    return text[start:text.index("\n}\n", start) + 3]


class Recipes(unittest.TestCase):
    def test_only_the_sleep_test_kernel_patches_rpmh_c(self):
        self.assertEqual(patches_of(recipe_patches(read(RECIPE)), KERNEL_FILE), [])
        self.assertEqual(patches_of(recipe_patches(read(TEST_RECIPE)), KERNEL_FILE), [PATCH])

    def test_the_patch_changes_rpmh_c_alone(self):
        self.assertEqual(re.findall(r"(?m)^\+\+\+ b/(\S+)$", read(os.path.join(RECIPE_DIR, "files", PATCH))),
                         [KERNEL_FILE])


class Timeout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="rpmh-timeout-test.")
        cls.patched_src = apply(cls.tmp, "patched", patches_of(recipe_patches(read(TEST_RECIPE)), KERNEL_FILE))
        cls.patched = build(cls.tmp, "patched", cls.patched_src)
        cls.pristine = build(cls.tmp, "pristine", apply(cls.tmp, "pristine", []))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def test_the_two_functions_no_longer_time_out(self):
        text = read(self.patched_src)
        for head in ("int rpmh_write(", "int rpmh_write_batch("):
            body = function(text, head)
            self.assertNotIn("ETIMEDOUT", body, head)
            self.assertNotIn("goto exit", body, head)
            self.assertIn("wait_for_completion(&", body, head)
        self.assertIn("\treturn 0;\n}\nEXPORT_SYMBOL_GPL(rpmh_write);", text)

    def test_an_answered_write_is_as_before(self):
        want = [
            "write: sent 0x30010; returned 0",
            "batch: sent 0x30010; sent 0x30014; returned 0",
        ]
        self.assertEqual(run(self.patched, "write", "batch"), want)
        self.assertEqual(run(self.pristine, "write", "batch"), want)

    def test_a_late_tx_done_is_waited_for(self):
        self.assertEqual(run(self.patched, "write-late", "batch-late"), [
            "write-late: sent 0x30010; %s; late TX done 0x30010; returned 0" % (WARNING % "0x30010"),
            "batch-late: sent 0x30010; sent 0x30014; %s; late TX done 0x30014; late TX done 0x30010; returned 0"
            % (WARNING % "0x30014"),
        ])

    def test_a_tx_done_that_never_comes_hangs_the_caller(self):
        self.assertEqual(run(self.patched, "write-never", "write"), [
            "write-never: sent 0x30010; %s; waits forever" % (WARNING % "0x30010"),
        ])

    def test_without_the_patch_the_tcs_keeps_what_was_given_back(self):
        self.assertEqual(run(self.pristine, "write-late", "batch-late", "write-never"), [
            "write-late: sent 0x30010; WARN_ON; returned -110; the TCS still holds 1",
            "batch-late: sent 0x30010; sent 0x30014; WARN_ON; returned -110; the TCS still holds 2",
            "write-never: sent 0x30010; WARN_ON; returned -110; the TCS still holds 1",
        ])


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        CC = sys.argv.pop(1)
    unittest.main()
