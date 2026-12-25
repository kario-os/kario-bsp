#!/usr/bin/env python3
"""Test the RPMh patch of the 6T's sleep test kernel and of the QCM6490
phones' kernel, without a phone.

rpmh_write() and rpmh_write_batch() at the recipe's tag wait 10 s for the
RSC's TX done, then return -ETIMEDOUT, giving back the request (on
rpmh_write()'s stack; kfree()'d by rpmh_write_batch()) while the TCS still
holds it: the TX done, when it comes, completes freed memory. Item 18 of
the oneplus6t-pmos fix collection saw that oops after a deep-sleep wake on
a OnePlus 6T, and its 0003 has both keep waiting, with a warning.
linux-yocto 6.18, the QCM6490 phones' kernel, has the same two functions;
the machine's append takes the 6T's patch as 0019 where its
PHONE_QCM6490_RPMH_WAIT is "1" (default "0"; tests/ufs-opp-test.py has
the recipes' other checks).

Checked: the flashed 6T kernel has no patch of rpmh.c and the sleep test
kernel this one alone; the QCM6490 append 0019 alone, under its switch,
the 6T's changes on 6.18.54's file; and each kernel's rpmh.c
(tests/alcvote/rpmh.c the 6T tag's, tests/rpmhtimeout/linux-yocto-6.18/
6.18.54's) with the patch and without, on an RSC answering at once, late
or never: with the patch a late TX done is waited for and the call
returns 0 with nothing left in the TCS, and one that never comes leaves
the caller waiting for ever after one warning (on the 6T's kernel the
hung task detector then only warns, phone-fajita.cfg); without it the
call returns -110 with the TCS still holding the requests. Given a kario
checkout: its kernel tree pin is the 6.18 excerpt's commit. Given a Linux
tree at 6.18.54: the excerpt is its lines and 0019 applies to its file
exactly. What it cannot show: whether the RSC's TX done is ever that
late, and what a caller stuck waiting does to the phone.

    rpmh-timeout-test.py [<cc>] [<kario checkout>] [<linux tree>]
"""
import hashlib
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
QCM_LAYER = os.path.join(ROOT, "meta-kario-qcm6490")
QCM_KERNEL = os.path.join(QCM_LAYER, "recipes-kernel", "linux")
QCM_APPEND = os.path.join(QCM_KERNEL, "linux-yocto_%.bbappend")
QCM_PATCH = "0019-soc-qcom-rpmh-keep-waiting-after-a-TX-done-timeout.patch"
QCM_SWITCH = "PHONE_QCM6490_RPMH_WAIT"
# tests/rpmhtimeout/linux-yocto-6.18/rpmh.c: these lines of rpmh.c at the
# commit oe-core's linux-yocto_6.18.bb builds qemuarm64 from, at the
# openembedded-core kario's yocto/kas/phone-qemuarm64.yml pins.
QCM_SRC = os.path.join(SRC, "linux-yocto-6.18", "rpmh.c")
QCM_VERSION = "6.18.54"
QCM_RECIPE = "meta/recipes-kernel/linux/linux-yocto_6.18.bb"
QCM_REV = "8372c22a7d24c8fa15b62e13c1b5524a94caf9dc"
QCM_LINES = (25, 502)
# 0019's index line: rpmh.c at QCM_REV and as it leaves it.
QCM_INDEX = ("8903ed956312", "5fadaff78870")
CC = os.environ.get("CC", "cc")
KARIO = None
LINUX = None


def read(path):
    with open(path) as f:
        return f.read()


def recipe_var(text, name):
    m = re.search(r'^%s = "([^"]*)"' % re.escape(name), text, re.M)
    return m.group(1) if m else None


def recipe_patches(text):
    return re.findall(r'file://([^\s";]+\.patch)', text)


def patches_of(patches, path, d=RECIPE_DIR):
    """Those of patches that change path."""
    return [p for p in patches if ("+++ b/%s\n" % path) in read(os.path.join(d, "files", p))]


def changes(text):
    """A patch's removed and added lines, in order."""
    return [l for l in text.splitlines() if l.startswith(("+", "-")) and not l.startswith(("+++", "---"))]


def code(text):
    """A recipe's lines without comments, continuations joined."""
    return re.sub(r"\\\n", " ", "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#")))


def evaluate(value, **values):
    """A value's ${@...} as bitbake expands it, d.getVar giving values."""
    class Data:
        def getVar(self, name):
            return values.get(name)
    return re.sub(r"\$\{@([^}]*)\}", lambda e: str(eval(e.group(1), {}, {"d": Data()})), value)


def qcm_applied(**values):
    """The kernel patches the QCM6490 append applies, values over the
    machine's switches."""
    have = dict(re.findall(r'(?m)^(PHONE_QCM6490_\w+) \?\?= "([^"]*)"$',
                           read(os.path.join(QCM_LAYER, "conf", "machine", "kario-qcm6490.conf"))))
    have.update(values)
    out = []
    for v in re.findall(r'(?m)^SRC_URI:append:kario-qcm6490 = "(.*)"$', code(read(QCM_APPEND))):
        out += re.findall(r"file://(\S+\.patch)", evaluate(v, **have))
    return out


def file_blob(path):
    with open(path, "rb") as f:
        data = f.read()
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def apply(tmp, name, patches, src=os.path.join(ALCVOTE, "rpmh.c"), d=RECIPE_DIR):
    """src with d's patches applied, in a tree under tmp; its path."""
    out = os.path.join(tmp, name, KERNEL_FILE)
    os.makedirs(os.path.dirname(out))
    shutil.copy(src, out)
    for p in patches:
        with open(os.path.join(d, "files", p)) as f:
            subprocess.run(["patch", "-p1", "--quiet", "--forward", "--no-backup-if-mismatch", "-F0",
                            "-d", os.path.join(tmp, name)], stdin=f, check=True)
    return out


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


def kernel_version(tree):
    v = dict(re.findall(r"(?m)^(VERSION|PATCHLEVEL|SUBLEVEL) = (\d+)$", read(os.path.join(tree, "Makefile"))))
    return "%s.%s" % (v["VERSION"], v["PATCHLEVEL"]), v["SUBLEVEL"]


class Recipes(unittest.TestCase):
    def test_only_the_sleep_test_kernel_patches_rpmh_c(self):
        self.assertEqual(patches_of(recipe_patches(read(RECIPE)), KERNEL_FILE), [])
        self.assertEqual(patches_of(recipe_patches(read(TEST_RECIPE)), KERNEL_FILE), [PATCH])

    def test_the_patch_changes_rpmh_c_alone(self):
        self.assertEqual(re.findall(r"(?m)^\+\+\+ b/(\S+)$", read(os.path.join(RECIPE_DIR, "files", PATCH))),
                         [KERNEL_FILE])


class Qcm6490Recipes(unittest.TestCase):
    def test_the_switch_alone_patches_rpmh_c(self):
        self.assertEqual(patches_of(qcm_applied(), KERNEL_FILE, QCM_KERNEL), [])
        self.assertEqual(patches_of(qcm_applied(**{QCM_SWITCH: "1"}), KERNEL_FILE, QCM_KERNEL), [QCM_PATCH])
        self.assertEqual(patches_of(recipe_patches(read(QCM_APPEND)), KERNEL_FILE, QCM_KERNEL), [QCM_PATCH])

    def test_the_patch_changes_rpmh_c_alone(self):
        self.assertEqual(re.findall(r"(?m)^\+\+\+ b/(\S+)$", read(os.path.join(QCM_KERNEL, "files", QCM_PATCH))),
                         [KERNEL_FILE])


class Qcm6490Patch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = read(os.path.join(QCM_KERNEL, "files", QCM_PATCH))
        cls.sdm845 = read(os.path.join(RECIPE_DIR, "files", PATCH))

    # The 6T's: its author, date, subject and message, a note of its own.
    def test_it_is_the_6ts(self):
        head = self.text.split("\n---\n")[0]
        theirs = self.sdm845.split("\n---\n")[0]
        self.assertTrue(self.text.startswith("From 0000000000000000000000000000000000000000 Mon Sep 17 00:00:00 2001\n"))
        self.assertEqual(head.split("\n", 1)[1].split("\n[ Kario: ")[0], theirs.split("\n", 1)[1].split("\n[ Kario: ")[0])
        note = head[head.index("[ Kario: "):]
        self.assertIn("kernel/0003 of item 18", note)
        self.assertIn("linux-yocto 6.18.54", note)
        self.assertIn(QCM_SWITCH, note)
        self.assertTrue(head.endswith("]\nUpstream-Status: Pending"))
        self.assertNotRegex(head, r"(?m)^Signed-off-by:")
        self.assertNotRegex(self.text, r"[\u4e00-\u9fff]")

    def test_its_changes_are_the_6ts(self):
        self.assertEqual(changes(self.text), changes(self.sdm845))
        hunks = re.compile(r"(?m)^@@ .*$")
        self.assertEqual(hunks.findall(self.text), hunks.findall(self.sdm845))

    def test_on_6_18_54s_file(self):
        self.assertEqual(re.findall(r"(?m)^diff --git a/(\S+) b/\S+\nindex (\w+)\.\.(\w+) 100644$", self.text),
                         [(KERNEL_FILE,) + QCM_INDEX])


class TimeoutCases:
    """The cases of a kernel: its harness built from its rpmh.c, patched
    (cls.patched, the source cls.patched_src) and pristine."""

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


class Timeout(TimeoutCases, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="rpmh-timeout-test.")
        cls.addClassCleanup(shutil.rmtree, cls.tmp)
        cls.patched_src = apply(cls.tmp, "patched", patches_of(recipe_patches(read(TEST_RECIPE)), KERNEL_FILE))
        cls.patched = build(cls.tmp, "patched", cls.patched_src)
        cls.pristine = build(cls.tmp, "pristine", apply(cls.tmp, "pristine", []))


class Qcm6490Timeout(TimeoutCases, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="rpmh-timeout-test.")
        cls.addClassCleanup(shutil.rmtree, cls.tmp)
        patches = patches_of(qcm_applied(**{QCM_SWITCH: "1"}), KERNEL_FILE, QCM_KERNEL)
        cls.patched_src = apply(cls.tmp, "patched", patches, QCM_SRC, QCM_KERNEL)
        cls.patched = build(cls.tmp, "patched", cls.patched_src)
        cls.pristine = build(cls.tmp, "pristine", apply(cls.tmp, "pristine", [], QCM_SRC, QCM_KERNEL))


class Qcm6490Pin(unittest.TestCase):
    def setUp(self):
        if not KARIO:
            self.skipTest("no kario checkout")

    def test_karios_kernel_tree_is_the_excerpts_commit(self):
        ks = read(os.path.join(KARIO, "tools", "kernel-src.py"))
        self.assertEqual(recipe_var(ks, "COMMIT"), QCM_REV,
                         "kario's linux-yocto moved: copy its rpmh.c into tests/rpmhtimeout/linux-yocto-6.18/")
        self.assertEqual(recipe_var(ks, "RECIPE"), QCM_RECIPE)


class Qcm6490Tree(unittest.TestCase):
    def setUp(self):
        if not LINUX:
            self.skipTest("no Linux tree at 6.18 given")

    def test_it_is_6_18_54(self):
        self.assertEqual(".".join(kernel_version(LINUX)), QCM_VERSION)

    def test_the_excerpt_is_the_trees_lines(self):
        lines = read(os.path.join(LINUX, KERNEL_FILE)).splitlines(True)
        a, b = QCM_LINES
        self.assertEqual(len(lines), b)
        self.assertTrue(read(QCM_SRC).endswith("\n\n" + "".join(lines[a - 1:b])))

    def test_0019_applies_to_its_file_exactly(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, os.path.dirname(KERNEL_FILE)))
            shutil.copy(os.path.join(LINUX, KERNEL_FILE), os.path.join(tmp, KERNEL_FILE))
            self.assertTrue(file_blob(os.path.join(tmp, KERNEL_FILE)).startswith(QCM_INDEX[0]))
            with open(os.path.join(QCM_KERNEL, "files", QCM_PATCH)) as f:
                out = subprocess.run(["patch", "-p1", "--forward", "--fuzz=0", "--no-backup-if-mismatch", "-d", tmp],
                                     stdin=f, capture_output=True, text=True)
            self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
            self.assertNotRegex(out.stdout, r"offset|fuzz")
            self.assertTrue(file_blob(os.path.join(tmp, KERNEL_FILE)).startswith(QCM_INDEX[1]))


if __name__ == "__main__":
    while len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        arg = sys.argv.pop(1)
        if os.path.isfile(os.path.join(arg, "tools", "kernel-src.py")):
            KARIO = os.path.abspath(arg)
        elif os.path.isfile(os.path.join(arg, "Makefile")) and kernel_version(arg)[0] == "6.18":
            LINUX = arg
        elif not os.path.isdir(arg):
            CC = arg
        else:
            sys.exit("%s: neither a kario checkout nor a Linux tree at 6.18" % arg)
    unittest.main()
