#!/usr/bin/env python3
"""Test uim-select (meta-kario-qcom's phone-qcom-uim and phone-qcom-uim-watch)
against a simulated two-slot modem, without a phone: a qmicli stand-in
answers as libqmi 1.38's does over QRTR (the card status, the provisioning
session's changes, the slot status monitor), an mmcli stand-in as
ModemManager's, and both log every call.

Checked, run once as at boot: the session goes on slot 1's USIM, else on
the first slot with a USIM, else a SIM application (a 2G SIM's has no AID),
never an ISIM; a session open on the right slot is left alone; a card still
starting is waited for; a session on a card taken out or on slot 2 while
slot 1 has a SIM is closed and opened on the right slot; no SIM fails at
once, a modem that never answers after a minute, a refused session at once.

Checked, as the watcher: a SIM inserted while the phone runs gets its
session on the modem's slot status indication, the carrier's configuration
(pdc-select) and, when ModemManager failed the modem for a missing SIM
before the session was open, one new probe of it (inhibited and released;
none when ModemManager probes it by itself); a SIM taken out, a second SIM
in slot 2, slot 1's SIM taken out with a SIM in slot 2 and put back; a
modem that restarts, which closes the session and silences the monitor,
seen on the next poll; no SIM: one line, one card status a poll and nothing
else; the journal gets a line a change, never an ICCID.

    uim-select-test.py
"""
import fcntl
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
FILES = os.path.join(os.path.dirname(HERE), "meta-kario-qcom", "recipes-bsp", "phone-qcom", "files")
SCRIPT = os.path.join(FILES, "uim-select")

# The modem's state (FAKE_MODEM, JSON) is changed under a lock and replaced
# whole, by the test and by the stand-ins alike.
STATE = r'''
import fcntl, json, os


class State:
    def __enter__(self):
        self.path = os.environ["FAKE_MODEM"]
        self.lock = open(self.path + ".lock", "a")
        fcntl.flock(self.lock, fcntl.LOCK_EX)
        with open(self.path) as f:
            self.m = json.load(f)
        return self.m

    def __exit__(self, *exc):
        with open(self.path + ".new", "w") as f:
            json.dump(self.m, f)
        os.replace(self.path + ".new", self.path)
        fcntl.flock(self.lock, fcntl.LOCK_UN)
        self.lock.close()


def log(line):
    with open(os.environ["FAKE_LOG"], "a") as f:
        f.write(line + "\n")
'''
exec(STATE)

# The qmicli stand-in. A slot is {"card": "present" | "absent" | "error: ...",
# "apps": [{"type", "aid"}], "starting": looks before it lists its
# applications, "iccid"}; "session" is the primary GW session's slot (0:
# none); "down" card status calls fail (-1: all); "refuse" refuses every
# session; each "indications" bump has the monitors print one; a "boot"
# bump (the modem restarted) leaves the monitors running before it silent.
FAKE_QMICLI = "#!/usr/bin/env python3\n" + STATE + r'''
import signal, sys, time

args = sys.argv[1:]
log("qmicli " + " ".join(args))
dev = args[args.index("-d") + 1]
action = [a for a in args if a.startswith("--")][0]
CODE = {"sim": 1, "usim": 2, "ruim": 3, "csim": 4, "isim": 5}


def fail(text):
    sys.stderr.write("error: " + text + "\n")
    sys.exit(1)


def card_status(m):
    out = [f"[{dev}] Successfully got card status", "Provisioning applications:"]
    if m.get("session"):
        out.append(f"\tPrimary GW:   slot '{m['session']}', application '{m.get('session_app', 1)}'")
    else:
        out.append("\tPrimary GW:   session doesn't exist")
    out += ["\tPrimary 1X:   session doesn't exist", "\tSecondary GW: session doesn't exist",
            "\tSecondary 1X: session doesn't exist"]
    for i, s in enumerate(m["slots"], 1):
        out += [f"Slot [{i}]:", f"\tCard state: '{s.get('card', 'absent')}'",
                "\tUPIN state: 'not-initialized'", "\t\tUPIN retries: '0'", "\t\tUPUK retries: '0'"]
        if s.get("card") != "present" or s.get("listing") is False:
            continue
        for j, a in enumerate(s.get("apps", []), 1):
            out += [f"\tApplication [{j}]:", f"\t\tApplication type:  '{a['type']} ({CODE[a['type']]})'",
                    "\t\tApplication state: 'ready'", "\t\tApplication ID:"]
            # qmicli prints an AID of no bytes as nothing, not even its newline.
            if a.get("aid"):
                out += ["\t\t\t" + a["aid"], "\t\tPersonalization state: 'ready'"]
            else:
                out.append("\t\t\t\t\tPersonalization state: 'ready'")
            out += ["\t\tUPIN replaces PIN1: 'no'", "\t\tPIN1 state: 'disabled'", "\t\t\tPIN1 retries: '3'",
                    "\t\t\tPUK1 retries: '10'", "\t\tPIN2 state: 'enabled-not-verified'", "\t\t\tPIN2 retries: '3'",
                    "\t\t\tPUK2 retries: '10'"]
    return "\n".join(out)


if action == "--uim-get-card-status":
    with State() as m:
        down = m.get("down", 0)
        if down > 0:
            m["down"] = down - 1
        if not down:
            for s in m["slots"]:
                s["listing"] = s.get("starting", 0) <= 0
                if not s["listing"]:
                    s["starting"] -= 1
            text = card_status(m)
    if down:
        fail(f"couldn't open the QmiDevice: Couldn't open QRTR node: {dev}")
    print(text)
elif action.startswith("--uim-change-provisioning-session="):
    kv = dict(p.split("=", 1) for p in action.split("=", 1)[1].split(","))
    with State() as m:
        error = None
        if m.get("refuse"):
            error = "QMI protocol error (48): 'IncompatibleState'"
        elif kv.get("activate") == "no":
            if m.get("session"):
                m["session"] = 0
            else:
                error = "QMI protocol error (26): 'NoEffect'"
        elif m.get("session"):
            error = "QMI protocol error (48): 'IncompatibleState'"
        else:
            s = m["slots"][int(kv["slot"]) - 1]
            apps = s.get("apps", []) if s.get("card") == "present" else []
            found = [j for j, a in enumerate(apps, 1) if a.get("aid", "") == kv.get("aid", "")]
            if not found:
                error = "QMI protocol error (48): 'InvalidArgument'"
            else:
                m["session"] = int(kv["slot"])
                m["session_app"] = found[0]
    if error:
        fail("could not power off SIM: " + error)
    print(f"[{dev}] Successfully changed provisioning session")
elif action == "--uim-monitor-slot-status":
    with State() as m:
        boot = m.get("boot", 0)
        seen = m.get("indications", 0)
        m["monitors"] = m.get("monitors", 0) + 1
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    while True:
        time.sleep(0.02)
        with open(os.environ["FAKE_MODEM"]) as f:
            m = json.load(f)
        if m.get("boot", 0) != boot:
            continue
        while seen < m.get("indications", 0):
            seen += 1
            print(f"[{dev}] Received slot status indication:")
            for i, s in enumerate(m["slots"], 1):
                present = s.get("card") == "present"
                print(f"  Physical slot {i}:\n     Card status: {'present' if present else 'absent'}\n"
                      f"     Slot status: active\n    Logical slot: {i}")
                if present:
                    print(f"           ICCID: {s['iccid']}")
            sys.stdout.flush()
            log("qmicli: told of the slots' status")
else:
    fail(f"qmicli stand-in: {action} not simulated")
'''

# The mmcli stand-in: "mm" is ModemManager's one modem, {"path", "state",
# "reason"}, no path for none; each key-value read first takes the next of
# its "next" (ModemManager's own progress); an inhibition removes the modem
# until mmcli is stopped, then "after_inhibit" applies.
FAKE_MMCLI = "#!/usr/bin/env python3\n" + STATE + r'''
import signal, sys, time

args = sys.argv[1:]
log("mmcli " + " ".join(args))
if "-K" in args:
    with State() as m:
        mm = m.setdefault("mm", {})
        if mm.get("next"):
            mm.update(mm["next"].pop(0))
        mm = dict(mm)
    if not mm.get("path"):
        sys.stderr.write("error: couldn't find modem\n")
        sys.exit(1)
    for k, v in (("modem.dbus-path", mm["path"]), ("modem.generic.device", "qcom-soc"),
                 ("modem.generic.state", mm.get("state", "unknown")),
                 ("modem.generic.state-failed-reason", mm.get("reason") or "--")):
        print(f"{k:<48} : {v}")
elif "--inhibit" in args:
    with State() as m:
        mm = m["mm"]
        mm["inhibited"] = mm.get("inhibited", 0) + 1
        mm["path"] = None

    def stop(*_):
        with State() as m:
            m["mm"].update(m["mm"].get("after_inhibit", {}))
        log("mmcli: inhibition removed")
        sys.exit(0)

    signal.signal(signal.SIGTERM, stop)
    print("successfully inhibited device with uid 'qcom-soc'", flush=True)
    while True:
        time.sleep(1)
else:
    sys.stderr.write("mmcli stand-in: not simulated\n")
    sys.exit(2)
'''

USIM1 = {"type": "usim", "aid": "A0:00:00:00:87:10:02:FF:44:FF:12:89:00:00:01:00"}
ISIM1 = {"type": "isim", "aid": "A0:00:00:00:87:10:04:FF:44:FF:12:89:00:00:01:00"}
USIM2 = {"type": "usim", "aid": "A0:00:00:00:87:10:02:FF:86:FF:03:89:00:00:02:00"}
SIM2G = {"type": "sim"}
ICCID1 = "89000000000000000011"
ICCID2 = "89000000000000000022"
EMPTY = {"card": "absent"}


def card(*apps, iccid=ICCID1, starting=0):
    return {"card": "present", "apps": list(apps), "iccid": iccid, "starting": starting}


class Phone:
    """A temporary directory with uim-select, pdc-select's stand-in beside it,
    the stand-ins on PATH, the modem's state and the call log."""

    def __init__(self):
        self.dir = tempfile.mkdtemp(prefix="uim-select-test-")
        self.bin = os.path.join(self.dir, "bin")
        self.libexec = os.path.join(self.dir, "libexec")
        self.run_dir = os.path.join(self.dir, "run")
        self.log = os.path.join(self.dir, "log")
        self.out = os.path.join(self.dir, "out")
        self.modem = os.path.join(self.dir, "modem.json")
        self.watcher = None
        os.makedirs(self.bin)
        os.makedirs(self.libexec)
        shutil.copy(SCRIPT, os.path.join(self.libexec, "uim-select"))
        sleep = shutil.which("sleep")
        stand_ins = {
            os.path.join(self.bin, "qmicli"): FAKE_QMICLI,
            os.path.join(self.bin, "mmcli"): FAKE_MMCLI,
            # A second of the script is 50 ms here.
            os.path.join(self.bin, "sleep"): f'#!/bin/sh\nexec {sleep} "$(echo "$1" | {shutil.which("awk")} \'{{ print $1 * 0.05 }}\')"\n',
            os.path.join(self.libexec, "pdc-select"): '#!/bin/sh\necho "pdc-select $*" >> "$FAKE_LOG"\n',
        }
        # The phone's awk is busybox's: held to POSIX where the host's is GNU's.
        awk = shutil.which("awk")
        if "GNU Awk" in subprocess.run([awk, "--version"], capture_output=True, text=True).stdout:
            stand_ins[os.path.join(self.bin, "awk")] = f'#!/bin/sh\nexec {awk} --posix "$@"\n'
        for path, text in stand_ins.items():
            with open(path, "w") as f:
                f.write(text)
            os.chmod(path, 0o755)
        self.env = dict(os.environ, PATH=self.bin + os.pathsep + os.environ["PATH"], FAKE_MODEM=self.modem,
                        FAKE_LOG=self.log, RUNTIME_DIRECTORY=self.run_dir)
        os.environ["FAKE_MODEM"] = self.modem
        os.environ["FAKE_LOG"] = self.log

    def set(self, **modem):
        with open(self.modem, "w") as f:
            json.dump(modem, f)
        open(self.log, "w").close()

    def change(self, **what):
        """Changes the modem as the watcher runs; indicate=True has the modem
        tell of it, as on a card inserted or taken out."""
        indicate = what.pop("indicate", False)
        with State() as m:
            for k, v in what.items():
                if k.startswith("slot"):
                    m["slots"][int(k[4:]) - 1] = v
                else:
                    m[k] = v
            if indicate:
                m["indications"] = m.get("indications", 0) + 1

    def state(self):
        with open(self.modem) as f:
            return json.load(f)

    def run(self):
        open(self.log, "w").close()
        r = subprocess.run(["sh", os.path.join(self.libexec, "uim-select"), "qrtr://0"], env=self.env,
                           capture_output=True, text=True, timeout=60)
        return r.returncode, r.stdout + r.stderr

    def watch(self, poll=20):
        out = open(self.out, "w")
        self.watcher = subprocess.Popen(["sh", os.path.join(self.libexec, "uim-select"), "--watch", "--poll", str(poll),
                                         "qrtr://0"], env=self.env, stdout=out, stderr=subprocess.STDOUT,
                                        start_new_session=True)
        out.close()

    def stop(self):
        if self.watcher:
            alive = self.watcher.poll() is None
            try:
                os.killpg(self.watcher.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            self.watcher.wait(timeout=10)
            self.watcher = None
            return alive
        return False

    def output(self):
        with open(self.out) as f:
            return f.read()

    def lines(self):
        return self.output().splitlines()

    def calls(self):
        with open(self.log) as f:
            return f.read().splitlines()

    def changes(self):
        return [c.split("=", 1)[1] for c in self.calls() if "--uim-change-provisioning-session=" in c]

    def wait(self, what, timeout=15):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if what():
                return True
            time.sleep(0.05)
        return False

    def remove(self):
        self.stop()
        shutil.rmtree(self.dir)


def opening(slot, app):
    return f"slot={slot},activate=yes,session-type=primary-gw-provisioning" + (f",aid={app['aid']}" if app.get("aid") else "")


CLOSING = "activate=no,session-type=primary-gw-provisioning"


def main():
    failed = []
    phone = Phone()

    def check(ok, what):
        print(("ok   " if ok else "FAIL ") + what)
        if not ok:
            failed.append(what)

    # Run once, as phone-qcom-uim at boot.
    phone.set(slots=[card(USIM1, ISIM1), EMPTY])
    rc, out = phone.run()
    check(rc == 0 and phone.changes() == [opening(1, USIM1)] and phone.state()["session"] == 1,
          f"a SIM in slot 1: the session on its USIM, not its ISIM ({rc}, {phone.changes()})")
    check("opened the primary provisioning session on the usim application in slot 1" in out, "and said so")

    rc, out = phone.run()
    check(rc == 0 and phone.changes() == [] and "is open on slot 1" in out, f"a session open already: left alone ({out.strip()!r})")

    phone.set(slots=[EMPTY, card(USIM2, iccid=ICCID2)])
    rc, out = phone.run()
    check(rc == 0 and phone.changes() == [opening(2, USIM2)], f"a SIM in slot 2 only: the session on slot 2 ({rc}, {out.strip()!r})")

    phone.set(slots=[card(USIM1), card(USIM2, iccid=ICCID2)])
    rc, out = phone.run()
    check(rc == 0 and phone.changes() == [opening(1, USIM1)], f"two SIMs: the session on slot 1 ({phone.changes()})")

    phone.set(slots=[card(SIM2G), EMPTY])
    rc, out = phone.run()
    check(rc == 0 and phone.changes() == [opening(1, SIM2G)] and phone.state()["session"] == 1,
          f"a 2G SIM: its SIM application, which has no AID ({rc}, {phone.changes()}, {out.strip()!r})")

    phone.set(slots=[card(SIM2G, USIM1), EMPTY])
    rc, out = phone.run()
    check(rc == 0 and phone.changes() == [opening(1, USIM1)], "a card with a SIM and a USIM application: the USIM")

    phone.set(slots=[{"card": "error: no-atr-received (3)"}, card(USIM2, iccid=ICCID2)])
    rc, out = phone.run()
    check(rc == 0 and phone.changes() == [opening(2, USIM2)], "a card in error in slot 1: slot 2's SIM")

    phone.set(slots=[card(USIM1, starting=3), card(USIM2, iccid=ICCID2)])
    rc, out = phone.run()
    looks = [c for c in phone.calls() if "--uim-get-card-status" in c]
    check(rc == 0 and phone.changes() == [opening(1, USIM1)] and len(looks) == 4,
          f"slot 1's card still starting: waited for, not passed over for slot 2 ({phone.changes()}, {len(looks)} looks)")

    phone.set(slots=[card(USIM1, starting=99), EMPTY])
    rc, out = phone.run()
    looks = [c for c in phone.calls() if "--uim-get-card-status" in c]
    check(rc == 1 and phone.changes() == [] and len(looks) == 12 and "no card with a USIM or SIM application" in out,
          f"a card that never lists an application: given up after ten looks ({rc}, {len(looks)} looks)")

    phone.set(slots=[EMPTY, EMPTY])
    rc, out = phone.run()
    looks = [c for c in phone.calls() if "--uim-get-card-status" in c]
    check(rc == 1 and phone.changes() == [] and len(looks) == 2 and "no card with a USIM or SIM application" in out,
          f"no SIM: fails at once, ModemManager not held back ({rc}, {len(looks)} looks)")

    phone.set(slots=[EMPTY, card(USIM2, iccid=ICCID2)], session=1)
    rc, out = phone.run()
    check(rc == 0 and phone.changes() == [CLOSING, opening(2, USIM2)] and phone.state()["session"] == 2
          and "closed the session on slot 1" in out,
          f"a session left on slot 1 whose card is gone: closed, opened on slot 2 ({phone.changes()})")

    phone.set(slots=[card(USIM1), card(USIM2, iccid=ICCID2)], session=2)
    rc, out = phone.run()
    check(rc == 0 and phone.changes() == [CLOSING, opening(1, USIM1)] and phone.state()["session"] == 1,
          f"two SIMs, the session on slot 2: moved to slot 1, ModemManager's ({phone.changes()})")

    phone.set(slots=[card(USIM1), EMPTY], down=3)
    rc, out = phone.run()
    check(rc == 0 and phone.changes() == [opening(1, USIM1)], "a modem that answers on the fourth try")

    phone.set(slots=[card(USIM1), EMPTY], down=-1)
    rc, out = phone.run()
    looks = [c for c in phone.calls() if "--uim-get-card-status" in c]
    check(rc == 1 and len(looks) == 30 and "does not answer on qrtr://0" in out, f"a modem that never answers: 30 tries ({len(looks)})")

    phone.set(slots=[card(USIM1), EMPTY], refuse=True)
    rc, out = phone.run()
    check(rc == 1 and "the modem refuses the session on the usim application in slot 1" in out, f"a refused session fails ({rc})")

    # The watcher, phone-qcom-uim-watch: started without a SIM.
    phone.set(slots=[EMPTY, EMPTY], mm={"path": "/org/freedesktop/ModemManager1/Modem/0", "state": "failed", "reason": "sim-missing"})
    phone.watch(poll=20)
    time.sleep(3.6)
    looks = [c for c in phone.calls() if "--uim-get-card-status" in c]
    check(phone.lines() == ["uim-select: no card with a USIM or SIM application: no session"],
          f"no SIM: one line, however many polls ({phone.lines()})")
    check(3 <= len(looks) <= 5 and phone.changes() == [] and not [c for c in phone.calls() if c.startswith(("mmcli", "pdc"))],
          f"no SIM: a card status a poll (1 s here), nothing else ({len(looks)} looks in 3.6 s)")
    check(phone.state().get("monitors", 0) >= 3, f"the slot status monitor started again on each poll ({phone.state().get('monitors')})")

    # A SIM inserted: the modem tells, the card lists its applications only
    # after a few looks; ModemManager failed the modem before the session.
    phone.change(mm={"path": "/org/freedesktop/ModemManager1/Modem/1", "state": "failed", "reason": "sim-missing",
                     "after_inhibit": {"path": "/org/freedesktop/ModemManager1/Modem/2", "state": "registered", "reason": None}})
    start = len(phone.lines())
    phone.change(slot1=card(USIM1, ISIM1, starting=2), indicate=True)
    ok = phone.wait(lambda: any("inhibition removed" in c for c in phone.calls()))
    calls = phone.calls()
    check(ok and phone.state()["session"] == 1 and "pdc-select qrtr://0" in calls,
          "a SIM inserted: its session opened on the indication, pdc-select run for its carrier")
    check(phone.state()["mm"].get("inhibited") == 1 and phone.state()["mm"]["state"] == "registered",
          f"ModemManager, which failed the modem before, probes it once more ({phone.state()['mm']})")
    check(phone.lines()[start:] == [
        "uim-select: opened the primary provisioning session on the usim application in slot 1",
        "uim-select: ModemManager gave up on the modem before the session was open: it probes it again"],
        f"two lines in the journal ({phone.lines()[start:]})")

    time.sleep(1.5)
    check(phone.state()["mm"].get("inhibited") == 1 and len(phone.lines()) == start + 2,
          "and nothing more on the next polls")

    # Taken out: the modem closes the session itself.
    start = len(phone.lines())
    phone.change(slot1=EMPTY, session=0, indicate=True)
    ok = phone.wait(lambda: len(phone.lines()) > start)
    time.sleep(1.2)
    check(ok and phone.lines()[start:] == ["uim-select: no card with a USIM or SIM application: no session"]
          and phone.state()["mm"].get("inhibited") == 1, f"the SIM taken out: one line ({phone.lines()[start:]})")

    # In again, ModemManager probing it by itself this time.
    phone.change(mm={"path": "/org/freedesktop/ModemManager1/Modem/3", "state": "failed", "reason": "sim-missing",
                     "next": [{"path": None}, {"path": "/org/freedesktop/ModemManager1/Modem/4", "state": "initializing"},
                              {"state": "enabling"}]})
    open(phone.log, "w").close()
    phone.change(slot1=card(USIM1), indicate=True)
    ok = phone.wait(lambda: phone.state()["mm"].get("state") == "enabling")
    time.sleep(0.5)
    check(ok and phone.state()["session"] == 1 and "inhibited" not in phone.state()["mm"],
          "in again, ModemManager probing it by itself: not touched")

    # A second SIM in slot 2: the session stays on slot 1.
    open(phone.log, "w").close()
    start = len(phone.lines())
    phone.change(slot2=card(USIM2, iccid=ICCID2), indicate=True)
    time.sleep(1.5)
    check(phone.changes() == [] and phone.state()["session"] == 1 and phone.lines()[start:] == [],
          f"a second SIM in slot 2: nothing changes ({phone.changes()}, {phone.lines()[start:]})")

    # Slot 1's taken out: slot 2's gets the session; put back, slot 1 again.
    phone.change(mm={"path": "/org/freedesktop/ModemManager1/Modem/5", "state": "registered", "reason": None})
    phone.change(slot1=EMPTY, session=0, indicate=True)
    ok = phone.wait(lambda: phone.state().get("session") == 2)
    check(ok and phone.changes() == [opening(2, USIM2)], f"slot 1's SIM taken out: slot 2's gets the session ({phone.changes()})")
    open(phone.log, "w").close()
    phone.change(slot1=card(USIM1), indicate=True)
    ok = phone.wait(lambda: phone.state().get("session") == 1)
    check(ok and phone.changes() == [CLOSING, opening(1, USIM1)], f"put back: the session moves to slot 1 ({phone.changes()})")

    # The modem restarts: the session is gone and the monitor deaf, no
    # indication comes; the next poll opens the session again.
    phone.wait(lambda: len(phone.calls()) and phone.calls()[-1].startswith("mmcli"), timeout=3)
    time.sleep(0.5)
    open(phone.log, "w").close()
    start = len(phone.lines())
    phone.change(session=0, boot=1)
    ok = phone.wait(lambda: phone.state().get("session") == 1, timeout=5)
    check(ok and phone.changes() == [opening(1, USIM1)], f"a modem restarted: the session opened again on the next poll ({phone.changes()})")
    time.sleep(0.3)
    open(phone.log, "w").close()
    phone.change(slot2=EMPTY, indicate=True)
    ok = phone.wait(lambda: "qmicli: told of the slots' status" in phone.calls(), timeout=2)
    check(ok, "and the monitor started again hears the modem's next indication")

    out = phone.output()
    check(ICCID1 not in out and ICCID2 not in out, "no ICCID in the journal")
    check(phone.stop(), "the watcher ran throughout")

    phone.set(slots=[EMPTY, EMPTY])
    os.makedirs(phone.run_dir, exist_ok=True)
    phone.watch(poll=20)
    time.sleep(0.5)
    for _ in range(5):
        phone.change(indicate=True)
    time.sleep(1.5)
    looks = [c for c in phone.calls() if "--uim-get-card-status" in c]
    check(len(looks) <= 30 and phone.lines() == ["uim-select: no card with a USIM or SIM application: no session"],
          f"five indications at once and no card: a few looks each, one line ({len(looks)} looks)")
    phone.stop()

    phone.remove()
    print("uim-select-test: " + (f"{len(failed)} failed" if failed else "all passed"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
