#!/usr/bin/env python3
"""Test sim-phonebook (meta-kario-qcom's phone-qcom-phonebook) against a
qmicli stand-in that answers --uim-get-file-attributes and
--uim-read-record from a model of the card's files, printing what libqmi's
qmicli prints (its "Record size", "Record count" and "Read result" lines,
the bytes as two hex digits joined by colons, 26 to a tab-led line), and
logs every run.

Checked: a 2G SIM's book in DF_TELECOM; a USIM's global phone book, whose
EF_PBR names two EF_ADN files (a C0 outside the type 1 template does not
count), read before DF_TELECOM's and numbered on from one file to the
next; a USIM's own phone book when the card has no other; empty records
left out, an empty book exits 0 with nothing; upper-case and wrapped
bytes; a card without a phone book, whether qmicli fails or answers with
the card's "file not found", exits 1 with why on one line; no UIM client
and a record that cannot be read exit 1 with qmicli's error line; the
requests go through qmi-proxy to qrtr://0 unless given, a record's file
path with dashes and its length the file's record size.

    sim-phonebook-test.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(os.path.dirname(HERE), "meta-kario-qcom", "recipes-bsp", "phone-qcom", "files", "sim-phonebook")

# EF_ADN records (3GPP TS 31.102 4.4.2.3), as kario's telephonyd test
# decodes them: "Mum" +8613800138000, and the UCS2 name of two characters
# with 13800138000.
MUM = "4d756dffffffffffffffffffffff0891683108108300f0ffffffffff"
MAMA = "8059885988ffffffffffffffffff07813108108300f0ffffffffffff"
EMPTY = "ff" * 28

# FAKE_CARD: {"files": {"3F00,7F10,6F3A": [hex, ...]}, "missing": "error"
# or "sw", "no_client": bool, "bad_read": "<file>:<record>", "upper": bool}.
FAKE_QMICLI = r'''#!/usr/bin/env python3
import json, os, sys
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\n")
with open(os.environ["FAKE_CARD"]) as f:
    card = json.load(f)
args = sys.argv[1:]
dev = args[args.index("-d") + 1] if "-d" in args else "?"
if card.get("no_client"):
    print("error: couldn't create client for the 'uim' service: CID allocation failed in the CTL client: "
          "Transaction timed out", file=sys.stderr)
    sys.exit(1)

def name(path, sep):
    return ",".join(p[2:].upper() if p.lower().startswith("0x") else "?" for p in path.split(sep))

def missing(what):
    if card.get("missing") == "sw":
        print("[%s] Successfully %s from the UIM:\nCard result:\n\tSW1: '0x6a'\n\tSW2: '0x82'" % (dev, what))
        sys.exit(0)
    print("error: couldn't %s from the UIM: QMI protocol error (16): 'SimFileNotFound'" % what, file=sys.stderr)
    sys.exit(1)

for a in args:
    if a.startswith("--uim-get-file-attributes="):
        path = a.split("=", 1)[1]
        recs = card["files"].get(name(path, ","))
        if recs is None:
            missing("get '%s' file attributes" % path)
        size = len(recs[0]) // 2
        print("[%s] Successfully got file '%s' attributes from the UIM:" % (dev, path))
        print("Card result:\n\tSW1: '0x90'\n\tSW2: '0x00'\nFile attributes:")
        print("\tFile size: %d\n\tFile ID: %d\n\tFile type: linear-fixed\n\tRecord size: %d\n\tRecord count: %d"
              % (size * len(recs), int(name(path, ",").split(",")[-1], 16), size, len(recs)))
        print("\tRead security attributes: (false) pin1\n\tRaw: 82:05:42")
        sys.exit(0)
    if a.startswith("--uim-read-record="):
        kv = a.split("=", 1)[1]
        number = int(kv.split("record-number=")[1].split(",")[0])
        length = int(kv.split("record-length=")[1].split(",")[0])
        path = kv.split("file=")[1]
        assert "," not in path, path
        recs = card["files"].get(name(path, "-"))
        if recs is None or not 1 <= number <= len(recs):
            missing("read record file")
        if "%s:%d" % (name(path, "-"), number) == card.get("bad_read") or length != len(recs[0]) // 2:
            print("error: couldn't read record file from the UIM: QMI protocol error (82): 'AccessDenied'",
                  file=sys.stderr)
            sys.exit(1)
        data = bytes.fromhex(recs[number - 1])
        fmt = "%02X" if card.get("upper") else "%02x"
        cells = [fmt % b for b in data]
        lines = ["\t" + ":".join(cells[i:i + 26]) + (":" if i + 26 < len(cells) else "") for i in range(0, len(cells), 26)]
        print("[%s] Successfully read information from the UIM:" % dev)
        print("Card result:\n\tSW1: '0x90'\n\tSW2: '0x00'\nRead result:\n" + "\n".join(lines) + "\n")
        sys.exit(0)
print("error: no action", file=sys.stderr)
sys.exit(1)
'''


def pbr(*templates):
    """An EF_PBR record of these templates, (tag, [(tag, bytes), ...]), padded."""
    out = b""
    for tag, items in templates:
        body = b"".join(bytes([t, len(v)]) + v for t, v in items)
        out += bytes([tag, len(body)]) + body
    return (out + b"\xff" * (40 - len(out))).hex()


class SimPhonebook(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="sim-phonebook-test-")
        self.addCleanup(shutil.rmtree, self.dir)
        bin_dir = os.path.join(self.dir, "bin")
        os.makedirs(bin_dir)
        stand_ins = {os.path.join(bin_dir, "qmicli"): FAKE_QMICLI}
        # The phone's awk is busybox's: held to POSIX where the host's is GNU's.
        awk = shutil.which("awk")
        if "GNU Awk" in subprocess.run([awk, "--version"], capture_output=True, text=True).stdout:
            stand_ins[os.path.join(bin_dir, "awk")] = f'#!/bin/sh\nexec {awk} --posix "$@"\n'
        for path, text in stand_ins.items():
            with open(path, "w") as f:
                f.write(text)
            os.chmod(path, 0o755)
        self.log = os.path.join(self.dir, "log")
        self.card = os.path.join(self.dir, "card.json")
        self.env = dict(os.environ, PATH=bin_dir + os.pathsep + os.environ["PATH"], FAKE_LOG=self.log, FAKE_CARD=self.card)

    def run_it(self, *args, **card):
        card.setdefault("files", {})
        with open(self.card, "w") as f:
            json.dump(card, f)
        open(self.log, "w").close()
        return subprocess.run(["sh", SCRIPT, *args], env=self.env, capture_output=True, text=True, timeout=30)

    def runs(self):
        with open(self.log) as f:
            return f.read().splitlines()

    def test_sim(self):
        r = self.run_it(files={"3F00,7F10,6F3A": [MUM, EMPTY, MAMA]})
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, f"1 {MUM}\n3 {MAMA}\n", ""))
        self.assertEqual(self.runs(), [
            "-p -d qrtr://0 --uim-get-file-attributes=0x3F00,0x7F10,0x5F3A,0x4F30",
            "-p -d qrtr://0 --uim-get-file-attributes=0x3F00,0x7F10,0x6F3A",
            "-p -d qrtr://0 --uim-read-record=record-number=1,record-length=28,file=0x3F00-0x7F10-0x6F3A",
            "-p -d qrtr://0 --uim-read-record=record-number=2,record-length=28,file=0x3F00-0x7F10-0x6F3A",
            "-p -d qrtr://0 --uim-read-record=record-number=3,record-length=28,file=0x3F00-0x7F10-0x6F3A",
        ])

    def test_usim_global_book(self):
        first = pbr((0xA8, [(0xC0, b"\x4f\x3a\x01"), (0xC5, b"\x4f\x09\x05"), (0xC4, b"\x4f\x11\x02")]),
                    (0xA9, [(0xC0, b"\x4f\x50\x0a"), (0xCA, b"\x4f\x51\x0b")]),
                    (0xAA, [(0xC2, b"\x4f\x4a\x03")]))
        second = pbr((0xA8, [(0xC0, b"\x4f\x3b")]))
        files = {
            "3F00,7F10,5F3A,4F30": [first, second, "ff" * 40],
            "3F00,7F10,5F3A,4F3A": [MUM, EMPTY],
            "3F00,7F10,5F3A,4F3B": [EMPTY, MAMA],
            "3F00,7F10,5F3A,4F50": [MUM],
            "3F00,7F10,6F3A": [MUM, EMPTY],
        }
        r = self.run_it(files=files)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, f"1 {MUM}\n4 {MAMA}\n", ""))
        read = [run.split("file=")[1] for run in self.runs() if "read-record" in run]
        self.assertEqual(read, ["0x3F00-0x7F10-0x5F3A-0x4F30"] * 3 + ["0x3F00-0x7F10-0x5F3A-0x4f3a"] * 2 +
                         ["0x3F00-0x7F10-0x5F3A-0x4f3b"] * 2)

    def test_usim_own_book(self):
        r = self.run_it(files={"3F00,7FFF,5F3A,4F30": [pbr((0xA8, [(0xC0, b"\x4f\x3a")]))],
                               "3F00,7FFF,5F3A,4F3A": [EMPTY, MAMA]})
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, f"2 {MAMA}\n", ""))

    def test_empty_book(self):
        r = self.run_it(files={"3F00,7F10,6F3A": [EMPTY, EMPTY]})
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))

    def test_upper_case_wrapped(self):
        long_record = "4d756d" + "ff" * 23 + MUM[28:]
        r = self.run_it(files={"3F00,7F10,6F3A": [long_record]}, upper=True)
        self.assertEqual((r.returncode, r.stdout), (0, f"1 {long_record}\n"))

    def test_no_book(self):
        r = self.run_it(missing="sw")
        self.assertEqual((r.returncode, r.stdout), (1, ""))
        self.assertEqual(r.stderr.splitlines(), ["sim-phonebook: error: no phone book on the card"])
        r = self.run_it(missing="error")
        self.assertEqual((r.returncode, r.stdout), (1, ""))
        self.assertEqual(r.stderr.splitlines(), ["sim-phonebook: error: couldn't get '0x3F00,0x7FFF,0x5F3A,0x4F30' "
                                                 "file attributes from the UIM: QMI protocol error (16): 'SimFileNotFound'"])
        self.assertEqual(len(self.runs()), 3)

    def test_no_client(self):
        r = self.run_it(no_client=True)
        self.assertEqual((r.returncode, r.stdout), (1, ""))
        self.assertEqual(r.stderr.splitlines(), ["sim-phonebook: error: couldn't create client for the 'uim' service: "
                                                 "CID allocation failed in the CTL client: Transaction timed out"])

    def test_record_fails(self):
        r = self.run_it(files={"3F00,7F10,6F3A": [MUM, MAMA, MUM]}, bad_read="3F00,7F10,6F3A:2")
        self.assertEqual((r.returncode, r.stdout), (1, f"1 {MUM}\n"))
        self.assertEqual(r.stderr.splitlines(), ["sim-phonebook: error: couldn't read record file from the UIM: "
                                                 "QMI protocol error (82): 'AccessDenied'"])
        self.assertEqual(len([run for run in self.runs() if "read-record" in run]), 2)

    def test_device_given(self):
        r = self.run_it("qrtr://1", files={"3F00,7F10,6F3A": [MUM]})
        self.assertEqual(r.returncode, 0)
        self.assertEqual({run.split()[2] for run in self.runs()}, {"qrtr://1"})


if __name__ == "__main__":
    sys.exit(unittest.main())
