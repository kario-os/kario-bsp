#!/usr/bin/env python3
"""Test ims-status (meta-kario-qcom's phone-qcom-ims) against a qmicli stand-in
that answers --imsa-get-ims-registration-status as libqmi 1.38's does over
QRTR, or fails as it does on a modem without the IMSA service.

Checked: each of libqmi's registration states comes out as the one word
phone-telephonyd reads (telephonyd/src/ims.hpp), exit 0; a failing qmicli
or an answer without a state exits 1 with why on one line; the device is
qrtr://0 unless given.

    ims-status-test.py
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(os.path.dirname(HERE), "meta-kario-qcom", "recipes-bsp", "phone-qcom", "files", "ims-status")

# FAKE_ANSWER: "fail" or a state; FAKE_LOG gets the arguments.
FAKE_QMICLI = r'''#!/bin/sh
echo "$*" >> "$FAKE_LOG"
case $FAKE_ANSWER in
fail)
	echo "error: couldn't create client for the 'imsa' service: CID allocation failed in the CTL client: Transaction timed out" >&2
	exit 1 ;;
none)
	echo "[$2] IMS registration:" ;;
*)
	echo "[$2] IMS registration:"
	printf "\t    Status: '%s'\n\tTechnology: 'wwan'\n" "$FAKE_ANSWER" ;;
esac
'''


class ImsStatus(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="ims-status-test-")
        self.addCleanup(shutil.rmtree, self.dir)
        os.makedirs(os.path.join(self.dir, "bin"))
        with open(os.path.join(self.dir, "bin", "qmicli"), "w") as f:
            f.write(FAKE_QMICLI)
        os.chmod(os.path.join(self.dir, "bin", "qmicli"), 0o755)
        self.log = os.path.join(self.dir, "log")

    def run_it(self, answer, *args):
        env = dict(os.environ, PATH=os.path.join(self.dir, "bin") + os.pathsep + os.environ["PATH"],
                   FAKE_ANSWER=answer, FAKE_LOG=self.log)
        return subprocess.run(["sh", SCRIPT, *args], env=env, capture_output=True, text=True, timeout=10)

    def test_states(self):
        for state in ("registered", "registering", "not-registered", "limited-registered"):
            r = self.run_it(state)
            self.assertEqual((r.returncode, r.stdout, r.stderr), (0, state + "\n", ""), state)
        with open(self.log) as f:
            self.assertEqual(f.readline().strip(), "-d qrtr://0 --imsa-get-ims-registration-status")

    def test_device_given(self):
        self.assertEqual(self.run_it("registered", "qrtr://1").returncode, 0)
        with open(self.log) as f:
            self.assertEqual(f.read().split()[1], "qrtr://1")

    def test_qmicli_fails(self):
        r = self.run_it("fail")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stdout, "")
        self.assertEqual(r.stderr.splitlines(), ["ims-status: error: couldn't create client for the 'imsa' service: "
                                                 "CID allocation failed in the CTL client: Transaction timed out"])

    def test_no_state(self):
        for answer in ("none", "unknown-state"):
            r = self.run_it(answer)
            self.assertEqual((r.returncode, r.stdout), (1, ""), answer)
            self.assertIn("no registration status", r.stderr)


if __name__ == "__main__":
    sys.exit(unittest.main())
