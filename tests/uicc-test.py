#!/usr/bin/env python3
"""Test phone-qcom-uicc (meta-kario-qcom's phone-qcom-uicc) against a fake
qmi-proxy, without a phone: kario's board's SIM channel program (kario's
30-nfc.md §6.2, telephonyd/src/uicc_link.hpp) on the modem's UIM service.

Builds the program with libqmi-glib (1.36 or later, which has Open Logical
Channel, Send APDU and Logical Channel) and starts it as systemd does, with
its listening socket as fd 3 (LISTEN_FDS), and a qmi-proxy of its own on an
abstract socket (--proxy). The fake speaks QMUX to libqmi as qmi-proxy
does: Internal Proxy Open, Allocate CID and Release CID, and UIM's Get Card
Status, Open Logical Channel, Send APDU and Logical Channel for a card with
the purse applet kario's simulated card has, and three logical channels;
Get File Attributes and Read Record for its EF_DIR (2F00 under the MF, in
the card's session on the slot).

Checked: the APDU round trip (the SELECT's answer with its status word, the
APDU on the channel and slot it was opened on, the answer); the slot of the
primary provisioning session; refusals in kario's words (no such applet,
no channel free, a channel not open, a bad request) without asking the
modem where it need not; answers in the order of the requests; a channel
closed on the card when telephonyd closes it, and every channel of a
connection as it ends, a second connection's kept; the UIM client released
and the program gone once no connection is left; the card taken out with
a channel open (nocard, the channel gone, opens refused until it is back);
qmi-proxy going: the connection ends and the program exits; --probe, the
tester's. dir (kario's 30-nfc.md §6.2.1): EF_DIR's records in order, at
most 16, no channel opened; no EF_DIR (nofile), no card (nocard, also when
it leaves during the reading), an EF_DIR that is not linear fixed and
other refusals (failed); the answer within telephonyd's 10 s on a slow
card; a line it does not know refused, the connection kept; --probe-dir.

Without libqmi-glib 1.36 (pkg-config qmi-glib) it says SKIP; `make
uicc-check` runs it in a container that has it.

    uicc-test.py [cc]
"""
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(os.path.dirname(HERE), "meta-kario-qcom", "recipes-bsp", "phone-qcom", "files", "uicc.c")
CC = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("CC", "cc")

CTL, UIM = 0x00, 0x0B
PROXY_OPEN, ALLOCATE_CID, RELEASE_CID = 0xFF00, 0x0022, 0x0023
GET_CARD_STATUS, SEND_APDU, LOGICAL_CHANNEL, OPEN_LOGICAL_CHANNEL = 0x002F, 0x003B, 0x003F, 0x0042
READ_RECORD, GET_FILE_ATTRIBUTES = 0x0021, 0x0024
INTERNAL, INVALID_ARGUMENT, DEVICE_NOT_READY, INSUFFICIENT_RESOURCES, SIM_FILE_NOT_FOUND = 3, 48, 52, 68, 80
FCI = 2
PURSE = "f04b4152494f5055525345"
SELECT = "6f0d840b" + PURSE  # the purse's FCI: its AID (ISO 7816-4 §7.1.1)
# QMI's card sessions (session type: slot) and file types.
CARD_SLOT_1, CARD_SLOT_2, CARD_SLOT_3 = 6, 7, 19
CARD_SESSIONS = {CARD_SLOT_1: 1, CARD_SLOT_2: 2, CARD_SLOT_3: 3, 20: 4, 21: 5}
TRANSPARENT, LINEAR_FIXED = 0, 2


def template(aid, label):
    """An application template of EF_DIR (ETSI TS 102 221 §13.1)."""
    body = bytes([0x4F, len(aid)]) + aid + bytes([0x50, len(label)]) + label
    return bytes([0x61, len(body)]) + body


# EF_DIR as kario's simulated card has it: 32-byte records, the USIM's,
# a PKCS#15 application under an ISO/IEC 7816-15 AID, an unused one.
DIR = [template(bytes.fromhex("a0000000871002ff86ffff89ffffffff"), b"USIM").ljust(32, b"\xff"),
       template(bytes.fromhex("e828bd080f4b4152494f"), b"PKCS#15").ljust(32, b"\xff"),
       b"\xff" * 32]
DIR_OK = "ok " + " ".join(r.hex() for r in DIR)


def tlv(t, v):
    return struct.pack("<BH", t, len(v)) + v


def tlvs(body):
    out = {}
    while len(body) >= 3:
        t, n = struct.unpack_from("<BH", body)
        out[t] = body[3:3 + n]
        body = body[3 + n:]
    return out


class Card:
    """A card in a slot: present or not, the purse applet, three logical
    channels besides the basic one, and EF_DIR: its records (None: no
    EF_DIR, refused as missing says), its QMI file type; leave_at: the
    card taken out as that record is read; slow: seconds each record
    takes."""

    def __init__(self):
        self.present = True
        self.channels = set()
        self.dir = list(DIR)
        self.dir_type = LINEAR_FIXED
        self.missing = (SIM_FILE_NOT_FOUND, [(0x10, b"\x6a\x82")])
        self.leave_at = None
        self.slow = 0


class FakeProxy:
    """qmi-proxy as libqmi's clients see it, on its own abstract socket;
    log has each request it was asked, as a tuple."""

    def __init__(self, name, slots=1, session=1):
        self.name = name
        self.cards = {s: Card() for s in range(1, slots + 1)}
        self.session = session  # the primary provisioning session's slot, 0 for none
        self.log = []
        self.conns = []
        self.next_cid = 7
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind("\0" + name)
        self.sock.listen(4)
        threading.Thread(target=self.accept, daemon=True).start()

    def accept(self):
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            self.conns.append(c)
            threading.Thread(target=self.serve, args=(c,), daemon=True).start()

    def serve(self, c):
        buf = b""
        while True:
            try:
                data = c.recv(65536)
            except OSError:
                return
            if not data:
                return
            buf += data
            while len(buf) >= 3:
                assert buf[0] == 0x01, buf
                total = struct.unpack_from("<H", buf, 1)[0] + 1
                if len(buf) < total:
                    break
                frame, buf = buf[:total], buf[total:]
                try:
                    c.sendall(self.answer(frame))
                except OSError:
                    return

    def answer(self, frame):
        _, _, service, client = struct.unpack_from("<HBBB", frame, 1)
        if service == CTL:
            _, txn, msg, n = struct.unpack_from("<BBHH", frame, 6)
            t = tlvs(frame[12:12 + n])
            error, out = self.ctl(msg, t)
            head = struct.pack("<BB", 0x01, txn)
        else:
            _, txn, msg, n = struct.unpack_from("<BHHH", frame, 6)
            t = tlvs(frame[13:13 + n])
            error, out = self.uim(msg, t) if service == UIM else (INTERNAL, [])
            head = struct.pack("<BH", 0x02, txn)
        body = tlv(0x02, struct.pack("<HH", 1 if error else 0, error)) + b"".join(tlv(k, v) for k, v in out)
        qmi = head + struct.pack("<HH", msg, len(body)) + body
        return struct.pack("<BHBBB", 0x01, 5 + len(qmi), 0x80, service, client) + qmi

    def ctl(self, msg, t):
        if msg == PROXY_OPEN:
            self.log.append(("proxy-open", t[0x01].decode()))
            return 0, []
        if msg == ALLOCATE_CID:
            cid, self.next_cid = self.next_cid, self.next_cid + 1
            self.log.append(("allocate", t[0x01][0], cid))
            return 0, [(0x01, bytes([t[0x01][0], cid]))]
        if msg == RELEASE_CID:
            self.log.append(("release", t[0x01][0], t[0x01][1]))
            return 0, [(0x01, t[0x01])]
        return INTERNAL, []

    def uim(self, msg, t):
        if msg == GET_CARD_STATUS:
            gw = 0xFFFF if not self.session or not self.cards[self.session].present else (self.session - 1) << 8
            cards = b"".join(bytes([1 if c.present else 0, 0, 3, 10, 0, 0]) for _, c in sorted(self.cards.items()))
            self.log.append(("card-status",))
            return 0, [(0x10, struct.pack("<HHHHB", gw, 0xFFFF, 0xFFFF, 0xFFFF, len(self.cards)) + cards)]
        if msg in (GET_FILE_ATTRIBUTES, READ_RECORD):
            return self.ef_dir(msg, t)
        slot = t[0x01][0]
        card = self.cards.get(slot)
        if msg == OPEN_LOGICAL_CHANNEL:
            aid = t[0x10][1:].hex()
            self.log.append(("open", slot, aid, t[0x11][0] if 0x11 in t else None))
            if not card or not card.present:
                return DEVICE_NOT_READY, []
            if aid != PURSE:
                return INTERNAL, [(0x11, b"\x6a\x82")]
            free = [n for n in (1, 2, 3) if n not in card.channels]
            if not free:
                return INSUFFICIENT_RESOURCES, []
            card.channels.add(free[0])
            select = bytes.fromhex(SELECT)
            return 0, [(0x10, bytes([free[0]])), (0x11, b"\x90\x00"), (0x12, bytes([len(select)]) + select)]
        if msg == SEND_APDU:
            n, apdu = t[0x10][0], t[0x02][2:]
            self.log.append(("apdu", slot, n, apdu.hex()))
            if not card or not card.present:
                return DEVICE_NOT_READY, []
            if n not in card.channels:
                return INVALID_ARGUMENT, []
            answer = bytes.fromhex("000003e89000") if apdu[1:4] == b"\x5c\x00\x02" else b"\x90\x00"
            return 0, [(0x10, struct.pack("<H", len(answer)) + answer)]
        if msg == LOGICAL_CHANNEL:
            n = t[0x11][0]
            self.log.append(("close", slot, n))
            if not card or n not in card.channels:
                return INVALID_ARGUMENT, []
            card.channels.discard(n)
            return 0, []
        return INTERNAL, []

    # EF_DIR in the card's session on a slot (no AID): any other file,
    # session or application has none.
    def ef_dir(self, msg, t):
        session, aid = t[0x01][0], t[0x01][2:2 + t[0x01][1]].hex()
        fid, n = struct.unpack_from("<HB", t[0x02])
        path = t[0x02][3:3 + n].hex()
        number = None
        if msg == GET_FILE_ATTRIBUTES:
            self.log.append(("attributes", session, aid, path, fid))
        else:
            number, length = struct.unpack_from("<HH", t[0x03])
            self.log.append(("record", session, aid, path, fid, number, length))
        card = self.cards.get(CARD_SESSIONS.get(session))
        if card and number is not None and number == card.leave_at:
            self.take_out(CARD_SESSIONS[session])
        if not card or not card.present:
            return DEVICE_NOT_READY, []
        if aid or path != "003f" or fid != 0x2F00 or card.dir is None:
            return card.missing
        linear = card.dir_type == LINEAR_FIXED
        size = len(card.dir[0]) if card.dir else 0
        ok = (0x10, b"\x90\x00")
        if msg == GET_FILE_ATTRIBUTES:
            attributes = struct.pack("<HHBHH", size * len(card.dir), fid, card.dir_type, size if linear else 0,
                                     len(card.dir) if linear else 0)
            # The five security attributes (logic and attributes each), no raw FCP.
            return 0, [ok, (0x11, attributes + bytes(5 * 3) + struct.pack("<H", 0))]
        time.sleep(card.slow)
        if not linear or not 1 <= number <= len(card.dir):
            return INTERNAL, [(0x10, b"\x6a\x83")]
        record = card.dir[number - 1]
        return 0, [ok, (0x11, struct.pack("<H", len(record)) + record)]

    def take_out(self, slot=1, present=False):
        self.cards[slot].present = present
        self.cards[slot].channels.clear()

    # The listener shut down first: closing it alone leaves the name bound
    # while accept() waits on it.
    def gone(self):
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()
        for c in self.conns:
            try:
                c.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            c.close()

    def asked(self, kind):
        return [e for e in self.log if e[0] == kind]


class Telephonyd:
    """telephonyd's end of the socket (uicc_link.hpp): a line a request.
    The sockets a test leaves open are closed after it (left): kept by a
    failed test, they would push the next tests' listening socket past
    fd 9, which start()'s sh cannot move to fd 3."""
    left = []

    def __init__(self, path):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        Telephonyd.left.append(self.sock)
        self.sock.connect(path)
        self.sock.settimeout(15)
        self.buf = b""

    def line(self):
        while b"\n" not in self.buf:
            data = self.sock.recv(4096)
            if not data:
                return None
            self.buf += data
        line, self.buf = self.buf.split(b"\n", 1)
        return line.decode()

    def ask(self, *requests):
        self.sock.sendall("".join(r + "\n" for r in requests).encode())
        got = [self.line() for _ in requests]
        return got[0] if len(got) == 1 else got

    def close(self):
        self.sock.close()


class Test(unittest.TestCase):
    binary = None

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="uicc-test-")
        self.name = "kario-uicc-test-%d-%s" % (os.getpid(), os.path.basename(self.tmp))
        self.proxy = None
        self.prog = None

    def tearDown(self):
        if self.prog:
            if self.prog.poll() is None:
                self.prog.kill()
            self.prog.wait()
            if self.prog.returncode not in (0, -9):
                print("phone-qcom-uicc exited %d: %s" % (self.prog.returncode, self.prog.stderr.read()), file=sys.stderr)
            self.prog.stderr.close()
        while Telephonyd.left:
            Telephonyd.left.pop().close()
        if self.proxy:
            self.proxy.gone()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def start(self, slots=1, session=1, *args):
        self.proxy = FakeProxy(self.name, slots, session)
        path = os.path.join(self.tmp, "uicc.sock")
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        listener.bind(path)
        listener.listen(8)
        fd = listener.fileno()
        # As systemd starts it: the socket as fd 3, LISTEN_PID its own pid.
        move = "" if fd == 3 else "exec 3<&%d %d<&-; " % (fd, fd)
        self.prog = subprocess.Popen(["sh", "-c", move + 'LISTEN_PID=$$ LISTEN_FDS=1 exec "$0" "$@"', self.binary, "--proxy", self.name]
                                     + list(args), pass_fds=(fd,), stderr=subprocess.PIPE, text=True)
        listener.close()
        return path

    def exits(self):
        try:
            return self.prog.wait(5)
        except subprocess.TimeoutExpired:
            return None

    def until(self, pred, what):
        for _ in range(100):
            if pred():
                return
            time.sleep(0.05)
        self.fail("no %s (%s)" % (what, self.proxy.log))

    def test_round_trip(self):
        t = Telephonyd(self.start())
        self.assertEqual(t.ask("open " + PURSE), "ok 1 %s9000" % SELECT)
        self.assertEqual(self.proxy.log[:2], [("proxy-open", "qrtr://0"), ("allocate", UIM, 7)])
        self.assertEqual(self.proxy.asked("open"), [("open", 1, PURSE, FCI)])
        self.assertEqual(t.ask("transmit 1 815c000204"), "ok 000003e89000")
        self.assertEqual(self.proxy.asked("apdu"), [("apdu", 1, 1, "815c000204")])
        self.assertEqual(t.ask("close 1"), "ok")
        self.until(lambda: self.proxy.asked("close"), "close")
        self.assertEqual(self.proxy.asked("close"), [("close", 1, 1)])
        self.assertEqual(t.ask("transmit 1 815c000204", "close 1"), ["err closed", "err closed"])
        self.assertEqual(len(self.proxy.asked("apdu")), 1)
        t.close()
        self.assertEqual(self.exits(), 0)
        self.assertEqual(self.proxy.asked("release"), [("release", UIM, 7)])
        self.assertEqual(len(self.proxy.asked("allocate")), 1)

    def test_refusals(self):
        t = Telephonyd(self.start())
        self.assertEqual(t.ask("open a0000001515350"), "err noapplet")
        self.assertEqual(t.ask("open " + PURSE, "open " + PURSE, "open " + PURSE, "open " + PURSE),
                         ["ok 1 %s9000" % SELECT, "ok 2 %s9000" % SELECT, "ok 3 %s9000" % SELECT, "err full"])
        asked = len(self.proxy.log)
        for bad in ("open f04b", "open " + "00" * 17, "open zz00000000", "transmit 4 805c000204", "transmit 0 805c000204",
                    "transmit 20 805c000204", "transmit 1 805c00", "transmit 1", "hello", ""):
            self.assertTrue(t.ask(bad).startswith(("err failed", "err closed")), bad)
        self.assertEqual(len(self.proxy.log), asked)
        self.assertEqual(t.ask("transmit 4 805c000204"), "err closed")
        # In order, whatever the modem: a refusal before an answer after.
        self.assertEqual(t.ask("transmit 3 805c000204", "transmit 9 00", "transmit 2 805c000204"),
                         ["ok 000003e89000", "err closed", "ok 000003e89000"])

    # The channels of a connection closed on the card as it ends; another
    # connection's kept, and the client with them.
    def test_connections_end(self):
        path = self.start()
        a, b = Telephonyd(path), Telephonyd(path)
        self.assertEqual(a.ask("open " + PURSE, "open " + PURSE), ["ok 1 %s9000" % SELECT, "ok 2 %s9000" % SELECT])
        self.assertEqual(b.ask("open " + PURSE), "ok 3 %s9000" % SELECT)
        a.close()
        self.until(lambda: len(self.proxy.asked("close")) == 2, "a's channels closed")
        self.assertEqual(sorted(self.proxy.asked("close")), [("close", 1, 1), ("close", 1, 2)])
        self.assertEqual(self.proxy.cards[1].channels, {3})
        self.assertEqual(b.ask("transmit 3 835c000204"), "ok 000003e89000")
        self.assertFalse(self.proxy.asked("release"))
        self.assertIsNone(self.prog.poll())
        b.close()
        self.assertEqual(self.exits(), 0)
        self.assertEqual(self.proxy.asked("close")[-1], ("close", 1, 3))
        self.assertEqual(self.proxy.asked("release"), [("release", UIM, 7)])

    # Two slots, the provisioning session on the second: its card.
    def test_session_slot(self):
        t = Telephonyd(self.start(slots=2, session=2))
        self.assertEqual(t.ask("open " + PURSE), "ok 1 %s9000" % SELECT)
        self.assertEqual(t.ask("transmit 1 815c000204"), "ok 000003e89000")
        self.assertEqual((self.proxy.asked("open")[0][1], self.proxy.asked("apdu")[0][1]), (2, 2))
        t.close()
        self.assertEqual(self.exits(), 0)
        self.assertEqual(self.proxy.asked("close"), [("close", 2, 1)])

    # No session open (no USIM, or uim-select not run yet): --slot's card.
    def test_no_session(self):
        t = Telephonyd(self.start(2, 0, "--slot", "2"))
        self.assertEqual(t.ask("open " + PURSE), "ok 1 %s9000" % SELECT)
        self.assertEqual(self.proxy.asked("open")[0][1], 2)

    # The card taken out with a channel open: nocard, the channel gone,
    # opens refused until it is back.
    def test_card_out(self):
        t = Telephonyd(self.start())
        self.assertEqual(t.ask("open " + PURSE), "ok 1 %s9000" % SELECT)
        self.proxy.take_out()
        self.assertEqual(t.ask("transmit 1 815c000204"), "err nocard")
        self.assertEqual(t.ask("transmit 1 815c000204", "open " + PURSE), ["err closed", "err nocard"])
        self.assertEqual(len(self.proxy.asked("open")), 1)
        self.proxy.take_out(present=True)
        self.assertEqual(t.ask("open " + PURSE), "ok 1 %s9000" % SELECT)
        t.close()
        self.assertEqual(self.exits(), 0)
        self.assertEqual(self.proxy.asked("close"), [("close", 1, 1)])

    # qmi-proxy going (the modem gone): every connection ends, with its
    # channels, and the program exits.
    def test_proxy_gone(self):
        t = Telephonyd(self.start())
        self.assertEqual(t.ask("open " + PURSE), "ok 1 %s9000" % SELECT)
        self.proxy.gone()
        self.assertIsNone(t.line())
        self.assertEqual(self.exits(), 0)
        self.assertIn("qmi-proxy went", self.prog.stderr.read())

    # The tester's probe (kario's 39-oneplus-6t.md §14.81): one session
    # through the same code, the class byte given the channel, every line
    # printed; exit 0 only when the channel opened.
    def test_probe(self):
        self.proxy = FakeProxy(self.name)
        r = subprocess.run([self.binary, "--probe", PURSE, "805c000204", "00b0000000", "--proxy", self.name, "qrtr://0"],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["open " + PURSE, "ok 1 %s9000" % SELECT, "transmit 1 815c000204", "ok 000003e89000",
                                                 "transmit 1 01b0000000", "ok 9000", "close 1", "ok"])
        self.assertEqual(self.proxy.asked("close"), [("close", 1, 1)])
        self.assertEqual(self.proxy.asked("release"), [("release", UIM, 7)])
        r = subprocess.run([self.binary, "--probe", "a0000001515350", "--proxy", self.name], capture_output=True, text=True, timeout=30)
        self.assertEqual((r.returncode, r.stdout.splitlines()), (1, ["open a0000001515350", "err noapplet"]))

    # Started by hand, it serves --socket and keeps running without a
    # connection; the next takes a new client.
    def test_socket_given(self):
        self.proxy = FakeProxy(self.name)
        path = os.path.join(self.tmp, "by-hand.sock")
        self.prog = subprocess.Popen([self.binary, "--socket", path, "--proxy", self.name], stderr=subprocess.PIPE, text=True)
        self.until(lambda: os.path.exists(path), "the socket")
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        for cid in (7, 8):
            t = Telephonyd(path)
            self.assertEqual(t.ask("open " + PURSE), "ok 1 %s9000" % SELECT)
            t.close()
            self.until(lambda: ("release", UIM, cid) in self.proxy.log, "the client released")
        self.assertIsNone(self.prog.poll())

    # dir: EF_DIR's records in order, read in the card's session on the slot
    # (Get File Attributes, then Read Record each), through no channel; a
    # connection's channels go on beside it, as do another's.
    def test_dir(self):
        path = self.start()
        t, other = Telephonyd(path), Telephonyd(path)
        self.assertEqual(t.ask("dir"), DIR_OK)
        self.assertEqual(self.proxy.asked("attributes"), [("attributes", CARD_SLOT_1, "", "003f", 0x2F00)])
        self.assertEqual(self.proxy.asked("record"), [("record", CARD_SLOT_1, "", "003f", 0x2F00, n, 32) for n in (1, 2, 3)])
        self.assertFalse(self.proxy.asked("open") + self.proxy.asked("apdu"))
        self.assertEqual(other.ask("open " + PURSE), "ok 1 %s9000" % SELECT)
        self.assertEqual(t.ask("open " + PURSE, "dir", "transmit 2 825c000204"), ["ok 2 %s9000" % SELECT, DIR_OK, "ok 000003e89000"])
        self.assertEqual(other.ask("dir", "transmit 1 815c000204"), [DIR_OK, "ok 000003e89000"])
        self.proxy.cards[1].dir = []
        self.assertEqual(t.ask("dir"), "ok")
        t.close()
        self.until(lambda: self.proxy.asked("close"), "t's channel closed")
        self.assertEqual(self.proxy.asked("close"), [("close", 1, 2)])
        self.assertEqual(other.ask("transmit 1 815c000204"), "ok 000003e89000")
        other.close()
        self.assertEqual(self.exits(), 0)
        self.assertEqual(self.proxy.asked("release"), [("release", UIM, 7)])

    # The provisioning session's slot: its card session.
    def test_dir_session_slot(self):
        t = Telephonyd(self.start(slots=2, session=2))
        self.assertEqual(t.ask("dir"), DIR_OK)
        self.assertEqual({e[1] for e in self.proxy.asked("attributes") + self.proxy.asked("record")}, {CARD_SLOT_2})

    # No session: --slot's card session (QMI's numbers jump after slot 2).
    def test_dir_no_session(self):
        t = Telephonyd(self.start(3, 0, "--slot", "3"))
        self.assertEqual(t.ask("dir"), DIR_OK)
        self.assertEqual({e[1] for e in self.proxy.asked("attributes") + self.proxy.asked("record")}, {CARD_SLOT_3})

    # At most 16 records, each up to 255 bytes: telephonyd's longest line.
    def test_dir_most(self):
        t = Telephonyd(self.start())
        self.proxy.cards[1].dir = [bytes([n]) * 255 for n in range(1, 19)]
        line = t.ask("dir")
        self.assertEqual(line, "ok " + " ".join(r.hex() for r in self.proxy.cards[1].dir[:16]))
        self.assertEqual(len(line) + 1, 3 + 16 * (2 * 255 + 1))
        self.assertEqual([e[5] for e in self.proxy.asked("record")], list(range(1, 17)))

    # No EF_DIR: SimFileNotFound or the card's 6A82, whichever the modem
    # says. Other refusals are the modem's words, with the card's status
    # word when it gave one.
    def test_dir_nofile(self):
        t = Telephonyd(self.start())
        card = self.proxy.cards[1]
        card.dir = None
        for missing in ((SIM_FILE_NOT_FOUND, [(0x10, b"\x6a\x82")]), (SIM_FILE_NOT_FOUND, []), (INTERNAL, [(0x10, b"\x6a\x82")])):
            card.missing = missing
            self.assertEqual(t.ask("dir"), "err nofile", missing)
        card.missing = (INTERNAL, [(0x10, b"\x69\x82")])
        self.assertRegex(t.ask("dir"), r"^err failed .+ \(the card: 6982\)$")
        card.missing = (INTERNAL, [])
        self.assertRegex(t.ask("dir"), r"^err failed \S")
        self.assertFalse(self.proxy.asked("record"))
        self.assertEqual(t.ask("open " + PURSE), "ok 1 %s9000" % SELECT)

    # No card: nocard without asking for the file; taken out while EF_DIR
    # is read: nocard, and the connection's channel on it gone.
    def test_dir_nocard(self):
        t = Telephonyd(self.start())
        self.proxy.take_out()
        self.assertEqual(t.ask("dir"), "err nocard")
        self.assertFalse(self.proxy.asked("attributes"))
        self.proxy.take_out(present=True)
        self.assertEqual(t.ask("open " + PURSE), "ok 1 %s9000" % SELECT)
        self.proxy.cards[1].leave_at = 2
        self.assertEqual(t.ask("dir"), "err nocard")
        self.assertEqual([e[5] for e in self.proxy.asked("record")], [1, 2])
        self.assertEqual(t.ask("transmit 1 815c000204"), "err closed")
        self.assertFalse(self.proxy.asked("apdu"))
        self.proxy.cards[1].leave_at = None
        self.proxy.take_out(present=True)
        self.assertEqual(t.ask("dir"), DIR_OK)

    # A 2F00 that is not linear fixed is no EF_DIR to read: refused, no
    # record asked.
    def test_dir_not_linear_fixed(self):
        t = Telephonyd(self.start())
        self.proxy.cards[1].dir_type = TRANSPARENT
        self.assertEqual(t.ask("dir"), "err failed EF_DIR is not a linear fixed file: transparent")
        self.assertFalse(self.proxy.asked("record"))
        self.assertEqual(t.ask("open " + PURSE), "ok 1 %s9000" % SELECT)

    # A slow card: the answer still comes within telephonyd's 10 s, and no
    # record is asked once the time is up.
    def test_dir_in_time(self):
        t = Telephonyd(self.start())
        self.proxy.cards[1].dir = [bytes([n]) * 32 for n in range(1, 9)]
        self.proxy.cards[1].slow = 3
        began = time.monotonic()
        line = t.ask("dir")
        took = time.monotonic() - began
        self.assertRegex(line, r"^err failed \S")
        self.assertLess(took, 10)
        self.assertEqual([e[5] for e in self.proxy.asked("record")], [1, 2, 3])

    # A line it does not know, dir's near misses among them: refused
    # without asking the modem, the connection kept (kario's 30-nfc.md
    # §6.2.1).
    def test_unknown_request(self):
        t = Telephonyd(self.start())
        for line in ("dir 1", "dir2", "DIR", " dir", "read 2f00", "hello world"):
            self.assertEqual(t.ask(line), "err failed unknown request", line)
        self.assertEqual({e[0] for e in self.proxy.log}, {"proxy-open", "allocate"})
        self.assertEqual(t.ask("dir"), DIR_OK)
        self.assertEqual(t.ask("open " + PURSE), "ok 1 %s9000" % SELECT)

    # The tester's (kario's 45-6t-checklist.md §14.81 step 11): dir alone,
    # through the same code, the request and the answer printed; exit 0
    # only when EF_DIR read.
    def test_probe_dir(self):
        self.proxy = FakeProxy(self.name)
        r = subprocess.run([self.binary, "--probe-dir", "--proxy", self.name, "qrtr://0"], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["dir", DIR_OK])
        self.assertFalse(self.proxy.asked("open") + self.proxy.asked("apdu"))
        self.assertEqual(self.proxy.asked("release"), [("release", UIM, 7)])
        self.proxy.cards[1].dir = None
        r = subprocess.run([self.binary, "--probe-dir", "--proxy", self.name], capture_output=True, text=True, timeout=30)
        self.assertEqual((r.returncode, r.stdout.splitlines()), (1, ["dir", "err nofile"]))
        r = subprocess.run([self.binary, "--probe-dir", PURSE, "--proxy", self.name], capture_output=True, text=True, timeout=30)
        self.assertEqual((r.returncode, r.stdout), (1, ""))
        self.assertIn("--probe-dir alone", r.stderr)


def main():
    if subprocess.run(["pkg-config", "--atleast-version=1.36", "qmi-glib"], capture_output=True).returncode != 0:
        print("uicc-test: SKIP: needs libqmi-glib 1.36 or later (pkg-config qmi-glib); make uicc-check runs it in a container")
        return 0
    tmp = tempfile.mkdtemp(prefix="uicc-bin-")
    try:
        Test.binary = os.path.join(tmp, "phone-qcom-uicc")
        flags = subprocess.run(["pkg-config", "--cflags", "--libs", "qmi-glib", "gio-2.0"], capture_output=True, text=True, check=True)
        subprocess.run([CC, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-o", Test.binary, SRC] + flags.stdout.split(), check=True)
        r = unittest.main(argv=[sys.argv[0], "-v"], exit=False)
        return 0 if r.result.wasSuccessful() else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
