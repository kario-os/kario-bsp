#!/usr/bin/env python3
"""Test the kernel's q6voice.c as linux-sdm845 builds it (its patches
applied) against fakes of the kernel and the DSP, without a phone.

On the OnePlus 6T a call moved to the speaker went silent (report 009
§2.3): the DSP takes a voice path's ports when its CVP session is created,
at the start of the voice PCM, and q6voice.c only stored the port the
speaker's "QUAT_MI2S_RX Voice Mixer VoiceMMode1" wrote. tests/q6voice/ has
q6voice.c and q6voice.h of the tag the recipe builds; harness.c drives
them through calls and prints the DSP's commands, a step at a time.

Checked: a port changed during a call restarts the voice once with the
new ports, after the burst of writes an alsaucm run makes, and not at all
when the burst ends on the ports it has or a port is cleared; nothing
restarts without a call, or after the hang-up; a restart that fails leaves
nothing running, and the next port change or the hang-up cleans up; the
driver's removal cancels a pending restart; no session is left. Without
the patches the call stays on the earpiece.

    q6voice-test.py [cc]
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
SRC = os.path.join(HERE, "q6voice")
RECIPE_DIR = os.path.join(os.path.dirname(HERE), "meta-kario-sdm845", "recipes-kernel", "linux")
RECIPE = os.path.join(RECIPE_DIR, "linux-sdm845_7.1.bb")
# tests/q6voice/q6voice.[ch] are sound/soc/qcom/qdsp6/'s at this tag.
VENDORED_TAG = "sdm845-7.1-rc1-r0"
VENDORED_REV = "85f1df2a4ec71d7a91dd95a7a49f889d1595ffa8"
KERNEL_FILE = "sound/soc/qcom/qdsp6/q6voice.c"
CC = os.environ.get("CC", "cc")

EAR, SPEAKER = "0x4000", "0x1006"  # SLIMBUS_0_RX, QUATERNARY_MI2S_RX
QUEUE, RUN = "queue reroute in 100 ms", "run reroute"
STOP = ["mvm stop", "mvm detach cvp", "cvp disable"]
RELEASE = ["mvm release", "cvp release"]
TIMED_OUT = ["error: failed to restart path 6: -110"]


def cvp(rx):
    return ["cvp create path 6 tx 0x4001 rx %s" % rx, "cvp enable", "mvm attach cvp", "mvm start"]


def start(rx):
    return ["mvm create path 6"] + cvp(rx)


def restarting(rx):
    return "info: restarting path 6 on ports %s/3 (rx/tx)" % {EAR: 2, SPEAKER: 22}[rx]


def restart(rx):
    """The voice moved: the MVM session, the modem's end, stays."""
    return [restarting(rx)] + STOP + ["cvp release"] + cvp(rx)


EXPECTED = [
    ("call on the earpiece", start(EAR)),
    ("speaker", [QUEUE, RUN] + restart(SPEAKER)),
    ("a run of alsaucm sets the verb's port, then the speaker's again", [QUEUE, QUEUE, RUN]),
    ("earpiece again", [QUEUE, RUN] + restart(EAR)),
    ("the port cleared", [QUEUE, RUN, QUEUE, RUN]),
    ("hang up", [QUEUE] + STOP + RELEASE + [RUN]),
    ("a port set without a call", []),
    ("a call on the speaker from the start", start(SPEAKER) + STOP + RELEASE),
    ("a restart that fails, then hang up",
     start(EAR) + [QUEUE, RUN, restarting(SPEAKER)] + STOP
     + ["cvp release", "cvp create path 6 tx 0x4001 rx %s: timed out" % SPEAKER] + TIMED_OUT
     + ["mvm release"]),
    ("a restart that fails, then another port",
     start(SPEAKER) + [QUEUE, RUN, restarting(EAR)] + STOP
     + ["cvp release", "cvp create path 6 tx 0x4001 rx %s: timed out" % EAR] + TIMED_OUT
     + [QUEUE, RUN, restarting(SPEAKER)] + cvp(SPEAKER) + STOP + RELEASE),
    ("a restart that fails once its session is created, then the same port",
     start(SPEAKER) + [QUEUE, RUN, restarting(EAR)] + STOP + ["cvp release"] + cvp(EAR)[:3]
     + ["mvm start: timed out", "error: failed to start voice: -110"] + STOP + TIMED_OUT
     + [QUEUE, RUN, restarting(EAR), "cvp release"] + cvp(EAR) + STOP + RELEASE),
    ("removed during a call",
     start(EAR) + [QUEUE, "cancel reroute", "warn: q6voice_remove() called while path 6 is active"]
     + STOP + RELEASE),
    ("end", ["sessions alive: 0"]),
]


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
    """Builds harness.c with q6voice.c, patched with patches; returns the program."""
    tree = os.path.join(tmp, name)
    src = os.path.join(tree, KERNEL_FILE)
    os.makedirs(os.path.dirname(src))
    shutil.copy(os.path.join(SRC, "q6voice.c"), src)
    for p in patches:
        with open(os.path.join(RECIPE_DIR, "files", p)) as f:
            subprocess.run(["patch", "-p1", "--quiet", "--forward", "--no-backup-if-mismatch", "-d", tree],
                           stdin=f, check=True)
    include = os.path.join(tree, "include")
    with open(src) as f:
        headers = re.findall(r'^#include [<"]([^>"]+)[>"]', f.read(), re.M)
    for h in headers:
        os.makedirs(os.path.dirname(os.path.join(include, h)), exist_ok=True)
        with open(os.path.join(include, h), "w") as f:
            f.write('#include "fake-kernel.h"\n')
    prog = os.path.join(tmp, name + "-harness")
    subprocess.run(shlex.split(CC) + ["-std=gnu11", "-O2", "-Wall", "-Wextra", "-Wno-unused-parameter", "-Werror",
                    "-I", include, "-I", SRC, "-o", prog, src, os.path.join(SRC, "harness.c")], check=True)
    return prog


def steps(prog):
    out = subprocess.run([prog], capture_output=True, text=True, timeout=30)
    if out.returncode != 0:
        raise AssertionError("harness exited %d: %s" % (out.returncode, out.stderr.strip()))
    got, name = [], None
    for line in out.stdout.splitlines():
        if line.startswith("== "):
            name = line[3:]
            got.append((name, []))
        else:
            got[-1][1].append(line)
    return got


class Q6voice(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(RECIPE) as f:
            cls.recipe = f.read()
        cls.tmp = tempfile.mkdtemp(prefix="q6voice-test.")
        cls.patched = steps(build(cls.tmp, "patched", recipe_patches(cls.recipe, KERNEL_FILE)))
        cls.pristine = steps(build(cls.tmp, "pristine", []))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def test_vendored_source_is_the_recipes(self):
        self.assertEqual(recipe_var(self.recipe, "SDM845_TAG"), VENDORED_TAG,
                         "the recipe builds another tag: copy its q6voice.[ch] into tests/q6voice/")
        self.assertEqual(recipe_var(self.recipe, "SRCREV_machine"), VENDORED_REV)

    def test_steps(self):
        self.assertEqual([n for n, _ in self.patched], [n for n, _ in EXPECTED])
        for (name, got), (_, want) in zip(self.patched, EXPECTED):
            with self.subTest(step=name):
                self.assertEqual(got, want)

    def test_without_the_patches_the_call_stays_on_the_earpiece(self):
        pristine = dict(self.pristine)
        self.assertEqual(pristine["call on the earpiece"], start(EAR))
        self.assertEqual(pristine["speaker"], [])
        self.assertEqual(pristine["earpiece again"], [])


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        CC = sys.argv.pop(1)
    unittest.main()
