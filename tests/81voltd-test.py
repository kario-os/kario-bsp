#!/usr/bin/env python3
"""Test 81voltd's recipe (meta-kario-qcom's 81voltd) and its patches.

The recipe: its patches in SRC_URI in order and in files/, each with an
Upstream-Status, the first naming the SRCREV they were made on, only
81voltd's connection code (qvd-*) touched; the bearer's handlers
disconnected before the bearer is dropped; the backoff of a refused
Connect (5 s, doubled, at most 120 s); the unit still restarted on a
crash.

Without a phone (report 019 §4.4, modem-failure-0250.txt): 81voltd's
qvd-modem.c and qvd-connection.c at the recipe's SRCREV, patched, built
with tests/81voltd/harness.c (AddressSanitizer where the compiler has it)
and run under dbus-run-session against a fake ModemManager, the harness
playing the modem's IMS as qvd-server.c serves it. Checked, a scenario
each: report 019's crash (refused, stopped, ModemManager exits, abrupt);
ModemManager exiting with the connection up (the modem told the address
is gone, the old bearer not followed onto the next ModemManager's
Bearer/0: the data connection's); the bearer deleted by someone else,
then ModemManager exits; a refused Connect tried again after 5 s, then
10 s, the reason logged, a Stop ending the retries; a refused
CreateBearer not keeping the connection; two Start Connections before
the bearer comes; a modem that is not the QRTR one removed. None may
crash, report a use after free or log a critical.

The source: VOLTD_SRC (a tree at the SRCREV), or VOLTD_GIT (a clone or
bitbake's mirror), or kario's DL_DIR mirror under ~/yocto; VOLTD_OLD=1
leaves the patches out (each scenario then fails). Without the source,
libmm-glib (pkg-config mm-glib) or dbus-run-session those runs say SKIP;
`make 81voltd-check` runs them in a container that has them.

    81voltd-test.py [cc]
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
RECIPE_DIR = os.path.join(os.path.dirname(HERE), "meta-kario-qcom", "recipes-bsp", "81voltd")
HARNESS = os.path.join(HERE, "81voltd", "harness.c")
CC = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("CC", "cc")
MIRROR = os.path.expanduser("~/yocto/cache/downloads/git2/gitlab.nura.eco.modem.81voltd.git")
SCENARIOS = ["vanish", "vanish-active", "bearer-deleted", "refused", "create-refused", "two-starts", "no-qrtr"]


def recipe():
    names = [n for n in os.listdir(RECIPE_DIR) if re.fullmatch(r"81voltd_[\d.]+\.bb", n)]
    assert len(names) == 1, names
    with open(os.path.join(RECIPE_DIR, names[0])) as f:
        text = f.read()
    src_uri = re.search(r'^SRC_URI = "(.*?)"', text, re.S | re.M).group(1).replace("\\\n", " ").split()
    srcrev = re.search(r'^SRCREV = "([0-9a-f]{40})"', text, re.M).group(1)
    return src_uri, srcrev


def patches():
    return [u[len("file://"):] for u in recipe()[0] if u.startswith("file://") and u.endswith(".patch")]


def read(name):
    with open(os.path.join(RECIPE_DIR, "files", name)) as f:
        return f.read()


class Recipe(unittest.TestCase):
    def test_patches_listed(self):
        src_uri, _ = recipe()
        self.assertTrue(src_uri[0].startswith("git://"), src_uri)
        names = patches()
        self.assertEqual([n[:4] for n in names], ["0001", "0002"])
        self.assertEqual(src_uri[1:3], ["file://" + n for n in names])
        on_disk = sorted(n for n in os.listdir(os.path.join(RECIPE_DIR, "files")) if n.endswith(".patch"))
        self.assertEqual(on_disk, names)

    def test_headers(self):
        _, srcrev = recipe()
        for name in patches():
            head = read(name).split("\n---\n", 1)[0] + "\n"
            self.assertRegex(head, r"\nUpstream-Status: (Pending|Submitted) \[.+\]\n", name)
            self.assertRegex(head, r"\nFrom: The Kario Authors <dev@kario\.invalid>\n", name)
        self.assertIn("(%s)" % srcrev[:8], read(patches()[0]))

    def test_only_connections(self):
        for name in patches():
            files = re.findall(r"^\+\+\+ b/(\S+)", read(name), re.M)
            self.assertTrue(files, name)
            for f in files:
                self.assertRegex(f, r"^qvd-(connection|modem)\.[ch]$", name)

    # The crash's fix: the handlers go before the bearer, wherever it is dropped.
    def test_handlers_released(self):
        text = read(patches()[0])
        added = "\n".join(l[1:] for l in text.splitlines() if l.startswith("+"))
        release = re.search(r"static void release_bearer\(QVDConnection \*conn\)\n\{(.*?)\n\}", added, re.S)
        self.assertIsNotNone(release)
        body = release.group(1)
        self.assertLess(body.index("g_signal_handlers_disconnect_by_data(conn->bearer, conn);"),
                        body.index("g_clear_object(&conn->bearer);"))
        self.assertIn("-\tg_clear_object(&conn->bearer);\n+\trelease_bearer(conn);", text)
        self.assertIn(" \tqvd_connection_set_bearer(conn, bearer);\n+\tg_object_unref(bearer);\n", text)
        self.assertIn("+\tg_signal_handlers_disconnect_by_data(ctx->modem, ctx);", text)

    def test_backoff(self):
        text = read(patches()[1])
        self.assertIn("+#define CONNECT_RETRY_FIRST 5\n", text)
        self.assertIn("+#define CONNECT_RETRY_MAX 120\n", text)
        self.assertIn("CLAMP(conn->retry_wait * 2, CONNECT_RETRY_FIRST, CONNECT_RETRY_MAX)", text)

    def test_unit_restarts(self):
        with open(os.path.join(RECIPE_DIR, "files", "81voltd.service")) as f:
            unit = f.read()
        self.assertRegex(unit, r"\nRestart=on-failure\n")


def source(tmp):
    """81voltd's tree at the recipe's SRCREV, copied into tmp; None without one."""
    _, srcrev = recipe()
    dst = os.path.join(tmp, "src")
    if os.environ.get("VOLTD_SRC"):
        shutil.copytree(os.environ["VOLTD_SRC"], dst)
        return dst
    git = os.environ.get("VOLTD_GIT") or (MIRROR if os.path.isdir(MIRROR) else None)
    if not git or not shutil.which("git"):
        return None
    os.makedirs(dst)
    tar = subprocess.run(["git", "-C", git, "archive", srcrev], capture_output=True, check=True).stdout
    subprocess.run(["tar", "-x", "-C", dst], input=tar, check=True)
    return dst


class Connections(unittest.TestCase):
    binary = None
    old = False

    def run_scenario(self, name):
        env = dict(os.environ, G_DEBUG="fatal-criticals", G_SLICE="always-malloc",
                   ASAN_OPTIONS="detect_leaks=0:abort_on_error=1")
        try:
            r = subprocess.run(["dbus-run-session", "--", self.binary, name], capture_output=True, text=True,
                               env=env, timeout=120)
        except subprocess.TimeoutExpired as e:
            self.fail("%s: timed out:\n%s" % (name, e.stdout))
        out = r.stdout
        report = "%s (exit %d):\n%s%s" % (name, r.returncode, out, r.stderr[-6000:])
        self.assertEqual(r.returncode, 0, report)
        self.assertIn("PASS %s\n" % name, out, report)
        self.assertNotIn("AddressSanitizer", r.stderr, report)
        self.assertNotRegex(out, r"log: (CRITICAL|ERROR)", report)
        return out

    @staticmethod
    def times(out, what):
        return [float(l.split()[0]) for l in out.splitlines() if what in l]

    def test_vanish(self):
        out = self.run_scenario("vanish")
        self.assertIn("log: WARNING: ModemManager QRTR modem removed", out)

    def test_vanish_active(self):
        self.run_scenario("vanish-active")

    def test_bearer_deleted(self):
        out = self.run_scenario("bearer-deleted")
        self.assertIn("log: WARNING: Bearer removed remotely", out)

    def test_refused(self):
        out = self.run_scenario("refused")
        refused = self.times(out, "mm: Connect Bearer/0 (apn ims): refused")
        connected = self.times(out, "mm: Connect Bearer/0 (apn ims): 2001:db8::1")
        self.assertEqual(len(refused), 3, out)
        self.assertEqual(len(connected), 1, out)
        self.assertAlmostEqual(refused[1] - refused[0], 5, delta=1.5)
        self.assertAlmostEqual(connected[0] - refused[1], 10, delta=1.5)
        tries = [l for l in out.splitlines() if "err: Failed to connect" in l]
        self.assertEqual(len(tries), 3, out)
        for line, wait in zip(tries, (5, 10, 5)):
            self.assertIn("IPv6 only allowed", line)
            self.assertIn("/org/freedesktop/ModemManager1/Bearer/0 (IPv6)", line)
            self.assertTrue(line.endswith("trying again in %d s" % wait), line)

    def test_create_refused(self):
        self.run_scenario("create-refused")

    def test_two_starts(self):
        self.run_scenario("two-starts")

    def test_no_qrtr(self):
        self.run_scenario("no-qrtr")


def build(tmp):
    """The harness built on the source, patched unless VOLTD_OLD=1; the reason when it cannot be."""
    if subprocess.run(["pkg-config", "--exists", "mm-glib"], capture_output=True).returncode != 0:
        return None, "needs libmm-glib (pkg-config mm-glib)"
    if not shutil.which("dbus-run-session"):
        return None, "needs dbus-run-session"
    src = source(tmp)
    if src is None:
        return None, "no 81voltd source (VOLTD_SRC, VOLTD_GIT or %s)" % MIRROR
    if not Connections.old:
        for name in patches():
            subprocess.run(["patch", "-p1", "-F0", "--no-backup-if-mismatch", "-s", "-d", src,
                            "-i", os.path.join(RECIPE_DIR, "files", name)], check=True)
    flags = subprocess.run(["pkg-config", "--cflags", "--libs", "mm-glib"], capture_output=True, text=True,
                           check=True).stdout.split()
    binary = os.path.join(tmp, "harness")
    # C23 as GCC 15's default (Yocto's): qvd-modem.c uses true without <stdbool.h>.
    cmd = [CC, "-std=gnu2x", "-g", "-O1", "-Wall", "-Wno-unused", "-o", binary, "-I", src, HARNESS,
           os.path.join(src, "qvd-modem.c"), os.path.join(src, "qvd-connection.c")] + flags
    asan = ["-fsanitize=address", "-fno-omit-frame-pointer"]
    if subprocess.run(cmd[:1] + asan + cmd[1:], capture_output=True).returncode != 0:
        print("81voltd-test: no AddressSanitizer here; built without it")
        subprocess.run(cmd, check=True)
    else:
        subprocess.run(cmd[:1] + asan + cmd[1:], check=True)
    return binary, None


def main():
    Connections.old = os.environ.get("VOLTD_OLD") == "1"
    tmp = tempfile.mkdtemp(prefix="81voltd-test-")
    try:
        suite = unittest.TestLoader().loadTestsFromTestCase(Recipe)
        Connections.binary, why = build(tmp)
        if Connections.binary is None:
            print("81voltd-test: SKIP the runs against a fake ModemManager: %s; make 81voltd-check runs them in a container" % why)
        else:
            if Connections.old:
                print("81voltd-test: VOLTD_OLD=1: the source without the patches")
            suite.addTests(unittest.TestLoader().loadTestsFromTestCase(Connections))
        r = unittest.TextTestRunner(verbosity=2).run(suite)
        return 0 if r.wasSuccessful() else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
