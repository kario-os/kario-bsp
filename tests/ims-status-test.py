#!/usr/bin/env python3
"""Test ims-status (meta-kario-qcom's phone-qcom-ims) against a qmicli stand-in
that answers the IMSA requests as libqmi 1.38's does over QRTR, through
qmi-proxy (-p) or not, or fails as it does on a modem without the IMSA
service.

The stand-in's IMSA refuses every request of a client not bound to a
subscription with InvalidOperation, as the OnePlus 6T's did (report 008);
a client outlives its qmicli run only through the proxy, kept with
--client-no-release-cid, until a run that names it (--client-cid) ends
without that flag.

Checked: each of libqmi's registration states comes out as the one word
phone-telephonyd reads (telephonyd/src/ims.hpp), exit 0, from a client
bound before it asks; a failing qmicli, a refused binding, a refused
request or an answer without a state exits 1 with why on one line; no
client is left kept in the proxy; the device is qrtr://0 unless given.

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

# FAKE_ANSWER: "fail" (no client), "bind-fails", "get-fails", "none" (no
# state in the answer) or a state; FAKE_LOG gets the arguments; FAKE_KEPT
# lists the clients the proxy keeps, "<cid> <bound>" a line.
FAKE_QMICLI = r'''#!/bin/sh
echo "$*" >> "$FAKE_LOG"
proxy=0 cid= keep=0 action= dev=
while [ $# -gt 0 ]; do
	case $1 in
	-p) proxy=1 ;;
	-d) dev=$2; shift ;;
	--client-cid=*) cid=${1#--client-cid=} ;;
	--client-no-release-cid) keep=1 ;;
	--imsa-bind=*) action=bind ;;
	--imsa-*) action=${1#--imsa-} ;;
	esac
	shift
done
touch "$FAKE_KEPT"
if [ "$FAKE_ANSWER" = fail ]; then
	echo "error: couldn't create client for the 'imsa' service: CID allocation failed in the CTL client: Transaction timed out" >&2
	exit 1
fi
bound=0
if [ -z "$cid" ]; then
	cid=$(($(wc -l < "$FAKE_KEPT") + 7))
elif grep -q "^$cid 1$" "$FAKE_KEPT"; then
	bound=1
fi
status=0
case $action in
bind)
	if [ "$FAKE_ANSWER" = bind-fails ]; then
		echo "error: couldn't bind to IMSA: QMI protocol error (70): 'InvalidOperation'" >&2
		status=1
	else
		bound=1
		echo "[$dev] IMSA bind successful"
	fi ;;
get-ims-registration-status)
	if [ "$bound" = 0 ] || [ "$FAKE_ANSWER" = get-fails ]; then
		echo "error: couldn't get IMS registration status: QMI protocol error (70): 'InvalidOperation'" >&2
		status=1
	elif [ "$FAKE_ANSWER" = none ]; then
		echo "[$dev] IMS registration:"
	else
		echo "[$dev] IMS registration:"
		printf "\t    Status: '%s'\n\tTechnology: 'wwan'\n" "$FAKE_ANSWER"
	fi ;;
esac
grep -v "^$cid " "$FAKE_KEPT" > "$FAKE_KEPT.new"; mv "$FAKE_KEPT.new" "$FAKE_KEPT"
if [ "$keep" = 1 ]; then
	[ "$proxy" = 1 ] && echo "$cid $bound" >> "$FAKE_KEPT"
	printf "[%s] Client ID not released:\n\tService: 'imsa'\n\t    CID: '%s'\n" "$dev" "$cid"
fi
exit $status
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
        self.kept = os.path.join(self.dir, "kept")

    def run_it(self, answer, *args):
        env = dict(os.environ, PATH=os.path.join(self.dir, "bin") + os.pathsep + os.environ["PATH"],
                   FAKE_ANSWER=answer, FAKE_LOG=self.log, FAKE_KEPT=self.kept)
        r = subprocess.run(["sh", SCRIPT, *args], env=env, capture_output=True, text=True, timeout=10)
        with open(self.kept) as f:
            self.assertEqual(f.read(), "", "clients left kept in the proxy")
        return r

    def runs(self):
        with open(self.log) as f:
            return f.read().splitlines()

    def test_states(self):
        for state in ("registered", "registering", "not-registered", "limited-registered"):
            r = self.run_it(state)
            self.assertEqual((r.returncode, r.stdout, r.stderr), (0, state + "\n", ""), state)
        self.assertEqual(self.runs()[:2], ["-p -d qrtr://0 --client-no-release-cid --imsa-bind=0",
                                           "-p -d qrtr://0 --client-cid=7 --imsa-get-ims-registration-status"])

    def test_device_given(self):
        self.assertEqual(self.run_it("registered", "qrtr://1").returncode, 0)
        self.assertEqual({run.split()[2] for run in self.runs()}, {"qrtr://1"})

    def test_qmicli_fails(self):
        r = self.run_it("fail")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stdout, "")
        self.assertEqual(r.stderr.splitlines(), ["ims-status: error: couldn't create client for the 'imsa' service: "
                                                 "CID allocation failed in the CTL client: Transaction timed out"])

    def test_bind_refused(self):
        r = self.run_it("bind-fails")
        self.assertEqual((r.returncode, r.stdout), (1, ""))
        self.assertEqual(r.stderr.splitlines(), ["ims-status: error: couldn't bind to IMSA: QMI protocol error (70): "
                                                 "'InvalidOperation'"])
        self.assertEqual(self.runs()[1:], ["-p -d qrtr://0 --client-cid=7 --imsa-noop"])

    def test_request_refused(self):
        r = self.run_it("get-fails")
        self.assertEqual((r.returncode, r.stdout), (1, ""))
        self.assertEqual(r.stderr.splitlines(), ["ims-status: error: couldn't get IMS registration status: "
                                                 "QMI protocol error (70): 'InvalidOperation'"])

    def test_no_state(self):
        for answer in ("none", "unknown-state"):
            r = self.run_it(answer)
            self.assertEqual((r.returncode, r.stdout), (1, ""), answer)
            self.assertIn("no registration status", r.stderr)


if __name__ == "__main__":
    sys.exit(unittest.main())
