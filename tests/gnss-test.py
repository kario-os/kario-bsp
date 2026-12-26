#!/usr/bin/env python3
"""Test meta-kario-qcom's phone-qcom-gnss, gnss-setup and gnss-inject-position,
against a qmicli stand-in that answers the LOC requests as libqmi 1.38's
does over QRTR, with the engine starting locked for every session as the
OnePlus 6T's modem does (ModemManager's upstream commit 9c4aeeb), or fails
as it does before the modem's LOC service is up.

Checked: gnss-setup unlocks the engine for the phone's sessions and turns
every NMEA sentence on, then reads the lock back, exit 0; a missing LOC
service, a refused request or an engine still locked exits 1 with why on
one line; the device is qrtr://0 unless given. gnss-inject-position takes
the Shell's arguments (kario's shell/location_net.go: six decimals, whole
metres) and injects the position, exit 0; refuses one less precise than
the 1000 m qmicli states (exit 3) and bad arguments (exit 2) without asking
the modem; a refused or unanswered injection exits 1 with why. The recipe
installs both where their callers look and enables the unit after
ModemManager; the 6T's machine has the package.

    gnss-test.py
"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FILES = os.path.join(ROOT, "meta-kario-qcom", "recipes-bsp", "phone-qcom", "files")
RECIPE = os.path.join(ROOT, "meta-kario-qcom", "recipes-bsp", "phone-qcom", "phone-qcom_0.1.bb")
MACHINE = os.path.join(ROOT, "meta-kario-sdm845", "conf", "machine", "oneplus-fajita.conf")

# FAKE_ANSWER: "ok", "no-loc" (no LOC client), "lock-refused",
# "stays-locked" (the engine takes the request and keeps its lock),
# "inject-refused", "inject-silent" (no indication in time); FAKE_LOG gets
# the arguments; FAKE_STATE holds the engine's lock and NMEA types.
FAKE_QMICLI = r'''#!/bin/sh
echo "$*" >> "$FAKE_LOG"
dev= action= value= lat= lon=
while [ $# -gt 0 ]; do
	case $1 in
	-d) dev=$2; shift ;;
	--loc-set-engine-lock=*) action=set-lock value=${1#*=} ;;
	--loc-get-engine-lock) action=get-lock ;;
	--loc-set-nmea-types=*) action=set-nmea value=${1#*=} ;;
	--loc-inject-position-latitude=*) action=inject lat=${1#*=} ;;
	--loc-inject-position-longitude=*) lon=${1#*=} ;;
	*) echo "error: unexpected argument $1" >&2; exit 1 ;;
	esac
	shift
done
[ -f "$FAKE_STATE" ] || printf 'lock=all\nnmea=gga|gsa|gsv\n' > "$FAKE_STATE"
. "$FAKE_STATE"
if [ "$FAKE_ANSWER" = no-loc ]; then
	echo "error: couldn't create client for the 'loc' service: CID allocation failed in the CTL client: Transaction timed out" >&2
	exit 1
fi
case $action in
set-lock)
	case $value in none | mi | mt | all) ;; *) echo "error: failed to parse lock type: '$value'" >&2; exit 1 ;; esac
	if [ "$FAKE_ANSWER" = lock-refused ]; then
		echo "error: could not set engine lock: QMI protocol error (3): 'Internal'" >&2
		exit 1
	fi
	[ "$FAKE_ANSWER" = stays-locked ] || lock=$value
	echo "Successfully set engine lock" ;;
get-lock)
	echo "Successfully retrieved engine lock: $lock" ;;
set-nmea)
	[ "$value" = all ] || { echo "error: couldn't parse input string as NMEA types: '$value'" >&2; exit 1; }
	nmea=$value
	echo "Successfully set NMEA types" ;;
inject)
	[ -n "$lat" ] && [ -n "$lon" ] || { echo "error: correct values for both latitude and longitude has to be set." >&2; exit 1; }
	case $FAKE_ANSWER in
	inject-refused) echo "error: could not inject position: QMI protocol error (3): 'Internal'" >&2; exit 1 ;;
	inject-silent) echo "error: inject position operation failed: timeout" >&2; exit 1 ;;
	esac
	echo "Successfully inject position" ;;
esac
printf 'lock=%s\nnmea=%s\n' "$lock" "$nmea" > "$FAKE_STATE"
'''


def read(path):
    with open(path) as f:
        return f.read()


class Gnss(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="gnss-test-")
        self.addCleanup(shutil.rmtree, self.dir)
        os.makedirs(os.path.join(self.dir, "bin"))
        with open(os.path.join(self.dir, "bin", "qmicli"), "w") as f:
            f.write(FAKE_QMICLI)
        os.chmod(os.path.join(self.dir, "bin", "qmicli"), 0o755)
        self.log = os.path.join(self.dir, "log")
        self.state = os.path.join(self.dir, "state")

    def run_it(self, script, answer, *args):
        env = dict(os.environ, PATH=os.path.join(self.dir, "bin") + os.pathsep + os.environ["PATH"],
                   FAKE_ANSWER=answer, FAKE_LOG=self.log, FAKE_STATE=self.state)
        return subprocess.run(["sh", os.path.join(FILES, script), *args], env=env, capture_output=True, text=True, timeout=10)

    def runs(self):
        return read(self.log).splitlines() if os.path.exists(self.log) else []

    def engine(self):
        return dict(l.split("=", 1) for l in read(self.state).split())

    def test_setup_unlocks(self):
        r = self.run_it("gnss-setup", "ok")
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertIn("lock mt", r.stdout)
        self.assertEqual(self.engine(), {"lock": "mt", "nmea": "all"})
        self.assertEqual(self.runs(), ["-d qrtr://0 --loc-set-engine-lock=mt", "-d qrtr://0 --loc-set-nmea-types=all",
                                       "-d qrtr://0 --loc-get-engine-lock"])

    def test_setup_device_given(self):
        self.assertEqual(self.run_it("gnss-setup", "ok", "qrtr://1").returncode, 0)
        self.assertTrue(all(run.startswith("-d qrtr://1 ") for run in self.runs()))

    def test_setup_fails(self):
        for answer, why in (("no-loc", "couldn't create client for the 'loc' service"),
                            ("lock-refused", "could not set engine lock"),
                            ("stays-locked", "the engine is still locked (all)")):
            if os.path.exists(self.state):
                os.remove(self.state)
            r = self.run_it("gnss-setup", answer)
            self.assertEqual(r.returncode, 1, answer)
            self.assertEqual(r.stdout, "", answer)
            self.assertEqual(len(r.stderr.splitlines()), 1, (answer, r.stderr))
            self.assertTrue(r.stderr.startswith("gnss-setup: error") and why in r.stderr, (answer, r.stderr))

    def test_inject(self):
        r = self.run_it("gnss-inject-position", "ok", "22.543100", "114.057900", "25")
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))
        self.assertEqual(self.runs(), ["-d qrtr://0 --loc-inject-position-latitude=22.543100 --loc-inject-position-longitude=114.057900"])
        r = self.run_it("gnss-inject-position", "ok", "-33.868820", "-151.209300", "1000", "qrtr://1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.runs()[-1], "-d qrtr://1 --loc-inject-position-latitude=-33.868820 --loc-inject-position-longitude=-151.209300")

    def test_inject_refuses(self):
        r = self.run_it("gnss-inject-position", "ok", "22.5", "114.0", "1001")
        self.assertEqual(r.returncode, 3)
        self.assertIn("1000 m", r.stderr)
        for args in (("91", "114", "25"), ("22.5", "181", "25"), ("22.5", "114", "0"), ("north", "114", "25"),
                     ("22.5", "114"), ("22.5", "114", "25", "qrtr://0", "more"), ("1e2", "114", "25")):
            r = self.run_it("gnss-inject-position", "ok", *args)
            self.assertEqual(r.returncode, 2, args)
            self.assertIn("usage:", r.stderr, args)
        self.assertEqual(self.runs(), [], "the modem was asked")

    def test_inject_fails(self):
        for answer, why in (("no-loc", "'loc' service"), ("inject-refused", "could not inject position"),
                            ("inject-silent", "timeout")):
            r = self.run_it("gnss-inject-position", answer, "22.5", "114.0", "80")
            self.assertEqual(r.returncode, 1, answer)
            self.assertEqual(len(r.stderr.splitlines()), 1, (answer, r.stderr))
            self.assertTrue(r.stderr.startswith("gnss-inject-position: error") and why in r.stderr, (answer, r.stderr))

    def test_installed_where_looked_for(self):
        recipe = read(RECIPE)
        unit = read(os.path.join(FILES, "phone-qcom-gnss.service"))
        self.assertIn("install -m 0755 ${S}/gnss-inject-position ${D}${nonarch_libdir}/phone/", recipe)
        self.assertIn("${S}/gnss-setup ${D}${libexecdir}/phone-qcom/", recipe)
        self.assertIn("ExecStart=/usr/libexec/phone-qcom/gnss-setup qrtr://0\n", unit)
        for line in ("Requires=ModemManager.service", "After=ModemManager.service", "Type=oneshot", "Restart=on-failure",
                     "WantedBy=multi-user.target"):
            self.assertIn(line + "\n", unit)
        self.assertRegex(recipe, r'SYSTEMD_SERVICE:\$\{PN\}-gnss = "phone-qcom-gnss.service"')
        files = re.search(r'FILES:\$\{PN\}-gnss = "([^"]*)"', recipe).group(1)
        for f in ("${libexecdir}/phone-qcom/gnss-setup", "${nonarch_libdir}/phone/gnss-inject-position",
                  "${systemd_system_unitdir}/phone-qcom-gnss.service"):
            self.assertIn(f, files)
        self.assertRegex(read(MACHINE), r"MACHINE_ESSENTIAL_EXTRA_RDEPENDS \+= \"[^\"]*\bphone-qcom-gnss\b")


if __name__ == "__main__":
    unittest.main()
