#!/usr/bin/env python3
"""Test the inbound side of SMP2P as linux-sdm845 builds it (its patches
applied), without a phone.

Every boot of the OnePlus 6T on v7.1-rc1 logs "qcom-q6v5-mss
4080000.remoteproc: Handover signaled, but it already happened" some
1.2 s after the modem is up (the cdsp's qcom_q6v5_pas too). SMP2P v2
(42c4cf5d4828) sets every inbound bit's last handled value to 0 on each
interrupt once the remote has negotiated SSR acks, where its message says
"when SSR is detected"; the next interrupt then takes every bit still set
for a new rising edge and runs its handler again. tests/smp2p/smp2p.c is
the part of smp2p.c of the tag the recipe builds from the interrupt to
the handlers; harness.c raises interrupts as the modem's edge does.

Checked: with the patches a set bit's handler runs once, an interrupt
that changes nothing runs none, and after the remote restarts every set
bit runs again and the restart is acked. Without the patches every
interrupt runs every set bit's handler again.

    smp2p-test.py [cc]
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
SRC = os.path.join(HERE, "smp2p")
RECIPE_DIR = os.path.join(os.path.dirname(HERE), "meta-kario-sdm845", "recipes-kernel", "linux")
RECIPE = os.path.join(RECIPE_DIR, "linux-sdm845_7.1.bb")
# tests/smp2p/smp2p.c is a part of smp2p.c at this tag.
VENDORED_TAG = "sdm845-7.1-rc1-r0"
VENDORED_REV = "85f1df2a4ec71d7a91dd95a7a49f889d1595ffa8"
KERNEL_FILE = "drivers/soc/qcom/smp2p.c"
CC = os.environ.get("CC", "cc")

# The modem's handover bit, then another bit of the same entry (its ready
# or an IPA bit), then interrupts with nothing new and a restart.
BOOT = ["set:0", "set:1", "irq", "restart", "irq", "clear:1", "set:1"]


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
    """Builds harness.c with tests/smp2p/smp2p.c, patched with patches; returns the program."""
    tree = os.path.join(tmp, name)
    src = os.path.join(tree, KERNEL_FILE)
    os.makedirs(os.path.dirname(src))
    shutil.copy(os.path.join(SRC, "smp2p.c"), src)
    for p in patches:
        with open(os.path.join(RECIPE_DIR, "files", p)) as f:
            subprocess.run(["patch", "-p1", "--quiet", "--forward", "--no-backup-if-mismatch", "-d", tree],
                           stdin=f, check=True)
    prog = os.path.join(tmp, name + "-harness")
    # Linux builds with -Wno-address-of-packed-member; smp2p.c takes the
    # address of a __packed item's value, an error under -Werror since GCC 9.
    subprocess.run(shlex.split(CC) + ["-std=gnu11", "-O2", "-Wall", "-Wextra", "-Wno-unused-parameter",
                                      "-Wno-address-of-packed-member", "-Werror", "-I", SRC, '-DSMP2P_C="%s"' % src,
                                      "-o", prog, os.path.join(SRC, "harness.c")], check=True)
    return prog


def run(prog, *steps):
    out = subprocess.run([prog, *steps], capture_output=True, text=True, timeout=30)
    if out.returncode != 0:
        raise AssertionError("harness exited %d: %s" % (out.returncode, out.stderr.strip()))
    return out.stdout.splitlines()


class Smp2pInbound(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(RECIPE) as f:
            cls.recipe = f.read()
        cls.tmp = tempfile.mkdtemp(prefix="smp2p-test.")
        cls.patched = build(cls.tmp, "patched", recipe_patches(cls.recipe, KERNEL_FILE))
        cls.pristine = build(cls.tmp, "pristine", [])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def test_vendored_source_is_the_recipes(self):
        self.assertEqual(recipe_var(self.recipe, "SDM845_TAG"), VENDORED_TAG,
                         "the recipe builds another tag: copy its smp2p.c's lines into tests/smp2p/smp2p.c")
        self.assertEqual(recipe_var(self.recipe, "SRCREV_machine"), VENDORED_REV)

    def test_a_patch_changes_smp2p_c(self):
        self.assertTrue(recipe_patches(self.recipe, KERNEL_FILE), "no patch of the recipe changes " + KERNEL_FILE)

    def test_each_rising_edge_runs_its_handler_once(self):
        self.assertEqual(run(self.patched, *BOOT), [
            "set:0: edges 0; ssr_ack 0",
            "set:1: edges 1; ssr_ack 0",
            "irq: edges -; ssr_ack 0",
            "restart: edges 0 1; ssr_ack 1",
            "irq: edges -; ssr_ack 1",
            "clear:1: edges -; ssr_ack 1",
            "set:1: edges 1; ssr_ack 1",
        ])

    def test_a_remote_without_ssr_acks_is_as_before(self):
        steps = ["set:0", "set:1", "irq", "clear:1", "set:1"]
        want = [
            "set:0: edges 0; ssr_ack 0",
            "set:1: edges 1; ssr_ack 0",
            "irq: edges -; ssr_ack 0",
            "clear:1: edges -; ssr_ack 0",
            "set:1: edges 1; ssr_ack 0",
        ]
        self.assertEqual(run(self.patched, "--no-ssr-ack", *steps), want)
        self.assertEqual(run(self.pristine, "--no-ssr-ack", *steps), want)

    def test_without_the_patches_every_interrupt_repeats_the_set_bits(self):
        self.assertEqual(run(self.pristine, *BOOT), [
            "set:0: edges 0; ssr_ack 0",
            "set:1: edges 0 1; ssr_ack 0",
            "irq: edges 0 1; ssr_ack 0",
            "restart: edges 0 1; ssr_ack 1",
            "irq: edges 0 1; ssr_ack 1",
            "clear:1: edges 0; ssr_ack 1",
            "set:1: edges 0 1; ssr_ack 1",
        ])


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        CC = sys.argv.pop(1)
    unittest.main()
