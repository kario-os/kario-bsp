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
openmf (2026-12-25): Open Logical Channel with the slot alone (no AID,
no P2), answered with what the modem gives, 9000 at least; a card or
modem refusing a channel without an AID (noapplet), no channel free
(full), no card (nocard), anything else (failed); transmit and close on
it as on an applet's; --probe-mf. ecc (2026-12-25): EF_ECC (6FB7) read
in the primary provisioning session, the card status's application
saying which: a USIM's under ADF USIM (Get File Attributes, then Read
Record each, at most 16), a 2G SIM's under DF_GSM (Read Transparent,
five codes at most, category 00); each code's BCD digits and its
category in record order, empty records and codes with a digit A to E
left out (those on stderr), F ending a code; no EF_ECC (nofile), no
card (nocard, also when it leaves during the reading), no provisioning
session or one neither USIM nor SIM and other refusals (failed); the
answer within telephonyd's 10 s on a slow card; a line it does not know
refused; --probe-ecc.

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
READ_TRANSPARENT, READ_RECORD, GET_FILE_ATTRIBUTES = 0x0020, 0x0021, 0x0024
INTERNAL, INVALID_ARGUMENT, DEVICE_NOT_READY, INSUFFICIENT_RESOURCES, SIM_FILE_NOT_FOUND = 3, 48, 52, 68, 80
MISSING_ARGUMENT, NOT_SUPPORTED = 17, 94
FCI = 2
PURSE = "f04b4152494f5055525345"
SELECT = "6f0d840b" + PURSE  # the purse's FCI: its AID (ISO 7816-4 §7.1.1)
MF_FCP = "62088202782183023f00"  # the MF's FCP: a DF, file ID 3F00
# QMI's card sessions (session type: slot), the primary provisioning
# session, file types and application types.
CARD_SLOT_1, CARD_SLOT_2, CARD_SLOT_3 = 6, 7, 19
CARD_SESSIONS = {CARD_SLOT_1: 1, CARD_SLOT_2: 2, CARD_SLOT_3: 3, 20: 4, 21: 5}
PRIMARY_GW = 0
TRANSPARENT, LINEAR_FIXED = 0, 2
SIM, USIM, CSIM = 1, 2, 4
USIM_AID = "a0000000871002ff86ffff89ffffffff"
# EF_ECC's paths in QMI's form: ADF USIM, DF_GSM.
USIM_PATH, GSM_PATH = "003fff7f", "003f207f"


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


def bcd(code):
    """An emergency number's code as EF_ECC holds it: its digits (hex ones
    too), the low nibble first, F for the unused ones."""
    nibbles = [int(d, 16) for d in code.ljust(6, "f")]
    return bytes(nibbles[i] | nibbles[i + 1] << 4 for i in (0, 2, 4))


def ecc_record(code, alpha, category):
    """A USIM's EF_ECC record (TS 31.102 §4.2.21): the code, an alpha
    identifier of 10 bytes, the Emergency Service Category."""
    return bcd(code) + alpha.ljust(10, b"\xff") + bytes([category])


# A USIM's EF_ECC: an empty record among them.
ECC = [ecc_record("112", b"SOS", 0x00), ecc_record("110", b"Police", 0x01), b"\xff" * 14,
       ecc_record("120", b"Ambulance", 0x02), ecc_record("119", b"Fire", 0x04), ecc_record("999999", b"", 0x1f)]
ECC_OK = "ok 112/00 110/01 120/02 119/04 999999/1f"
# A 2G SIM's EF_ECC (TS 51.011 §10.3.27): four codes, one unused.
GSM_ECC = bcd("112") + bcd("911") + b"\xff" * 3 + bcd("08")
GSM_ECC_OK = "ok 112/00 911/00 08/00"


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
    takes. A channel without an AID: mf_refused the modem's answer
    refusing one (None: it opens one, the MF current), mf_answer the TLVs
    it gives beside the channel. app: the type of its application in the
    provisioning session (None: it has none); ecc its EF_ECC (None: no
    EF_ECC, refused as missing says): a USIM's records of ecc_type, a 2G
    SIM's bytes."""

    def __init__(self):
        self.present = True
        self.channels = set()
        self.at_mf = set()
        self.mf_refused = None
        self.mf_answer = [(0x11, b"\x90\x00")]
        self.dir = list(DIR)
        self.dir_type = LINEAR_FIXED
        self.missing = (SIM_FILE_NOT_FOUND, [(0x10, b"\x6a\x82")])
        self.leave_at = None
        self.slow = 0
        self.app = USIM
        self.ecc = list(ECC)
        self.ecc_type = LINEAR_FIXED

    def status(self):
        """Its part of Get Card Status: the card, its application."""
        apps = b""
        if self.present and self.app is not None:
            aid = bytes.fromhex(USIM_AID) if self.app == USIM else b""
            apps = bytes([self.app, 7, 0, 0, 0, 0, len(aid)]) + aid + bytes([0, 2, 3, 10, 2, 3, 10])
        return bytes([1 if self.present else 0, 0, 3, 10, 0, 1 if apps else 0]) + apps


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
            main = self.cards.get(self.session)
            gw = 0xFFFF if not main or not main.present or main.app is None else (self.session - 1) << 8
            cards = b"".join(c.status() for _, c in sorted(self.cards.items()))
            self.log.append(("card-status",))
            return 0, [(0x10, struct.pack("<HHHHB", gw, 0xFFFF, 0xFFFF, 0xFFFF, len(self.cards)) + cards)]
        if msg in (GET_FILE_ATTRIBUTES, READ_RECORD, READ_TRANSPARENT):
            return self.files(msg, t)
        slot = t[0x01][0]
        card = self.cards.get(slot)
        if msg == OPEN_LOGICAL_CHANNEL:
            aid = t[0x10][1:].hex() if 0x10 in t else None
            self.log.append(("open", slot, aid, t[0x11][0] if 0x11 in t else None))
            if not card or not card.present:
                return DEVICE_NOT_READY, []
            if aid is None and card.mf_refused:
                return card.mf_refused
            if aid is not None and aid != PURSE:
                return INTERNAL, [(0x11, b"\x6a\x82")]
            free = [n for n in (1, 2, 3) if n not in card.channels]
            if not free:
                return INSUFFICIENT_RESOURCES, []
            card.channels.add(free[0])
            if aid is None:
                card.at_mf.add(free[0])
                return 0, [(0x10, bytes([free[0]]))] + card.mf_answer
            select = bytes.fromhex(SELECT)
            return 0, [(0x10, bytes([free[0]])), (0x11, b"\x90\x00"), (0x12, bytes([len(select)]) + select)]
        if msg == SEND_APDU:
            n, apdu = t[0x10][0], t[0x02][2:]
            self.log.append(("apdu", slot, n, apdu.hex()))
            if not card or not card.present:
                return DEVICE_NOT_READY, []
            if n not in card.channels:
                return INVALID_ARGUMENT, []
            if n in card.at_mf and apdu[1:] == bytes.fromhex("a40004023f0000"):
                answer = bytes.fromhex(MF_FCP + "9000")
            else:
                answer = bytes.fromhex("000003e89000") if apdu[1:4] == b"\x5c\x00\x02" else b"\x90\x00"
            return 0, [(0x10, struct.pack("<H", len(answer)) + answer)]
        if msg == LOGICAL_CHANNEL:
            n = t[0x11][0]
            self.log.append(("close", slot, n))
            if not card or n not in card.channels:
                return INVALID_ARGUMENT, []
            card.channels.discard(n)
            card.at_mf.discard(n)
            return 0, []
        return INTERNAL, []

    # EF_DIR in the card's session on a slot (no AID), EF_ECC in the
    # provisioning session (no AID either): any other file, session or
    # application has none.
    def files(self, msg, t):
        session, aid = t[0x01][0], t[0x01][2:2 + t[0x01][1]].hex()
        fid, n = struct.unpack_from("<HB", t[0x02])
        path = t[0x02][3:3 + n].hex()
        number = None
        if msg == GET_FILE_ATTRIBUTES:
            self.log.append(("attributes", session, aid, path, fid))
        elif msg == READ_RECORD:
            number, length = struct.unpack_from("<HH", t[0x03])
            self.log.append(("record", session, aid, path, fid, number, length))
        else:
            offset, length = struct.unpack_from("<HH", t[0x03])
            self.log.append(("transparent", session, aid, path, fid, offset, length))
        slot = self.session if session == PRIMARY_GW else CARD_SESSIONS.get(session)
        card = self.cards.get(slot)
        if card and number is not None and number == card.leave_at:
            self.take_out(slot)
        if not card or not card.present:
            return DEVICE_NOT_READY, []
        if session == PRIMARY_GW:
            return self.ef_ecc(card, msg, aid, path, fid, number)
        if msg == READ_TRANSPARENT or aid or path != "003f" or fid != 0x2F00 or card.dir is None:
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

    # EF_ECC under the provisioning session's application: ADF USIM on a
    # USIM (linear fixed), DF_GSM on a 2G SIM (transparent). A read that
    # does not fit the file's structure gets the card's 6981.
    @staticmethod
    def ef_ecc(card, msg, aid, path, fid, number):
        if card.app not in (SIM, USIM):
            return DEVICE_NOT_READY, []
        if aid or path != (USIM_PATH if card.app == USIM else GSM_PATH) or fid != 0x6FB7 or card.ecc is None:
            return card.missing
        ok, wrong = (0x10, b"\x90\x00"), (INTERNAL, [(0x10, b"\x69\x81")])
        if card.app == SIM:
            if msg != READ_TRANSPARENT:
                return wrong
            time.sleep(card.slow)
            return 0, [ok, (0x11, struct.pack("<H", len(card.ecc)) + card.ecc)]
        linear = card.ecc_type == LINEAR_FIXED
        if msg == READ_TRANSPARENT:
            return wrong
        size = len(card.ecc[0]) if card.ecc else 0
        if msg == GET_FILE_ATTRIBUTES:
            attributes = struct.pack("<HHBHH", size * len(card.ecc), fid, card.ecc_type, size if linear else 0,
                                     len(card.ecc) if linear else 0)
            return 0, [ok, (0x11, attributes + bytes(5 * 3) + struct.pack("<H", 0))]
        time.sleep(card.slow)
        if not linear or not 1 <= number <= len(card.ecc):
            return INTERNAL, [(0x10, b"\x6a\x83")]
        record = card.ecc[number - 1]
        return 0, [ok, (0x11, struct.pack("<H", len(record)) + record)]

    def take_out(self, slot=1, present=False):
        self.cards[slot].present = present
        self.cards[slot].channels.clear()
        self.cards[slot].at_mf.clear()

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

    # No EF_DIR: SimFileNotFound or the card's 6A82 (a 2G SIM's 9404),
    # whichever the modem says. Other refusals are the modem's words, with
    # the card's status word when it gave one.
    def test_dir_nofile(self):
        t = Telephonyd(self.start())
        card = self.proxy.cards[1]
        card.dir = None
        for missing in ((SIM_FILE_NOT_FOUND, [(0x10, b"\x6a\x82")]), (SIM_FILE_NOT_FOUND, []), (INTERNAL, [(0x10, b"\x6a\x82")]),
                        (INTERNAL, [(0x10, b"\x94\x04")])):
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

    # openmf (kario's 30-nfc.md §6.2.1): Open Logical Channel with the slot
    # alone (TLVs 0x10 and 0x11 absent: no SELECT), answered with the
    # card's status word; transmit and close on that channel as on an
    # applet's, beside one.
    def test_openmf(self):
        t = Telephonyd(self.start())
        self.assertEqual(t.ask("openmf"), "ok 1 9000")
        self.assertEqual(self.proxy.asked("open"), [("open", 1, None, None)])
        self.assertEqual(t.ask("open " + PURSE, "transmit 1 01a40004023f0000", "transmit 2 825c000204"),
                         ["ok 2 %s9000" % SELECT, "ok %s9000" % MF_FCP, "ok 000003e89000"])
        self.assertEqual(self.proxy.asked("apdu"), [("apdu", 1, 1, "01a40004023f0000"), ("apdu", 1, 2, "825c000204")])
        self.assertEqual(t.ask("close 1"), "ok")
        self.until(lambda: self.proxy.asked("close"), "close")
        self.assertEqual(self.proxy.asked("close"), [("close", 1, 1)])
        self.assertEqual(t.ask("transmit 1 01a40004023f0000"), "err closed")
        self.assertEqual(len(self.proxy.asked("apdu")), 2)
        t.close()
        self.assertEqual(self.exits(), 0)
        self.assertEqual(self.proxy.asked("close")[-1], ("close", 1, 2))
        self.assertEqual(self.proxy.asked("release"), [("release", UIM, 7)])

    # What the modem gives with the channel: an answer before the status
    # word, a status word alone, nothing (9000); on the provisioning
    # session's slot.
    def test_openmf_answers(self):
        t = Telephonyd(self.start(slots=2, session=2))
        card, fcp = self.proxy.cards[2], bytes.fromhex(MF_FCP)
        card.mf_answer = [(0x11, b"\x90\x00"), (0x12, bytes([len(fcp)]) + fcp)]
        self.assertEqual(t.ask("openmf"), "ok 1 %s9000" % MF_FCP)
        card.mf_answer = [(0x11, b"\x62\x83")]
        self.assertEqual(t.ask("openmf"), "ok 2 6283")
        card.mf_answer = []
        self.assertEqual(t.ask("openmf"), "ok 3 9000")
        self.assertEqual({e[1] for e in self.proxy.asked("open")}, {2})
        self.assertFalse(self.proxy.cards[1].channels)

    # Refused: the card's status word of a command it does not take, or the
    # modem not carrying a request without an AID, noapplet with its words
    # on stderr; no channel free full; anything else the modem's words; no
    # card nocard without asking. The connection and its channel stay.
    def test_openmf_refusals(self):
        t = Telephonyd(self.start())
        self.assertEqual(t.ask("open " + PURSE), "ok 1 %s9000" % SELECT)
        card = self.proxy.cards[1]
        noapplet = [(MISSING_ARGUMENT, []), (INVALID_ARGUMENT, []), (NOT_SUPPORTED, []), (SIM_FILE_NOT_FOUND, []),
                    (INTERNAL, [(0x11, b"\x6a\x82")]), (INTERNAL, [(0x11, b"\x6d\x00")]), (INTERNAL, [(0x11, b"\x6e\x00")]),
                    (INTERNAL, [(0x11, b"\x69\x85")]), (INTERNAL, [(0x11, b"\x68\x82")])]
        for refused in noapplet:
            card.mf_refused = refused
            self.assertEqual(t.ask("openmf"), "err noapplet", refused)
        full = [(INSUFFICIENT_RESOURCES, []), (INTERNAL, [(0x11, b"\x6a\x81")]), (INTERNAL, [(0x11, b"\x68\x81")]),
                (INTERNAL, [(0x11, b"\x6a\x84")])]
        for refused in full:
            card.mf_refused = refused
            self.assertEqual(t.ask("openmf"), "err full", refused)
        card.mf_refused = (INTERNAL, [(0x11, b"\x6f\x00")])
        self.assertRegex(t.ask("openmf"), r"^err failed .+ \(the card: 6F00\)$")
        card.mf_refused = (INTERNAL, [(0x11, b"\x65\x81")])
        self.assertRegex(t.ask("openmf"), r"^err failed .+ \(the card: 6581\)$")
        card.mf_refused = (DEVICE_NOT_READY, [])
        self.assertRegex(t.ask("openmf"), r"^err failed \S")
        self.assertEqual([e[2:] for e in self.proxy.asked("open")[1:]], [(None, None)] * (len(noapplet) + len(full) + 3))
        self.assertEqual(t.ask("transmit 1 815c000204"), "ok 000003e89000")
        card.mf_refused = None
        self.assertEqual(t.ask("openmf", "openmf", "openmf"), ["ok 2 9000", "ok 3 9000", "err full"])
        self.proxy.take_out()
        asked = len(self.proxy.asked("open"))
        self.assertEqual(t.ask("openmf"), "err nocard")
        self.assertEqual(len(self.proxy.asked("open")), asked)
        t.close()
        self.assertEqual(self.exits(), 0)
        err = self.prog.stderr.read()
        self.assertEqual(err.count("no channel without an AID"), len(noapplet), err)
        self.assertIn("(the card: 6D00)", err)

    # Near misses of openmf refused as any line it does not know, without
    # asking the modem, the connection kept.
    def test_openmf_unknown(self):
        t = Telephonyd(self.start())
        for line in ("openmf 3f00", "openmf3f00", "OPENMF", " openmf", "open"):
            self.assertEqual(t.ask(line), "err failed unknown request", line)
        self.assertEqual({e[0] for e in self.proxy.log}, {"proxy-open", "allocate"})
        self.assertEqual(t.ask("openmf"), "ok 1 9000")

    # The tester's --probe-mf: openmf, each APDU on its channel with the
    # class byte given it, close; exit 0 only when the channel opened.
    def test_probe_mf(self):
        self.proxy = FakeProxy(self.name)
        r = subprocess.run([self.binary, "--probe-mf", "00A40004023F0000", "00a40004022f0000", "--proxy", self.name, "qrtr://0"],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["openmf", "ok 1 9000", "transmit 1 01a40004023f0000", "ok %s9000" % MF_FCP,
                                                 "transmit 1 01a40004022f0000", "ok 9000", "close 1", "ok"])
        self.assertEqual(self.proxy.asked("open"), [("open", 1, None, None)])
        self.assertEqual(self.proxy.asked("close"), [("close", 1, 1)])
        self.assertEqual(self.proxy.asked("release"), [("release", UIM, 7)])
        self.proxy.cards[1].mf_refused = (MISSING_ARGUMENT, [])
        r = subprocess.run([self.binary, "--probe-mf", "--proxy", self.name], capture_output=True, text=True, timeout=30)
        self.assertEqual((r.returncode, r.stdout.splitlines()), (1, ["openmf", "err noapplet"]))
        self.assertIn("no channel without an AID", r.stderr)
        r = subprocess.run([self.binary, "--probe-mf", "--probe-dir", "--proxy", self.name], capture_output=True, text=True, timeout=30)
        self.assertEqual((r.returncode, r.stdout), (1, ""))
        self.assertIn("--probe-mf [<apdu> ...]", r.stderr)

    # ecc on a USIM: EF_ECC under ADF USIM in the provisioning session (Get
    # File Attributes, then Read Record each), each code and its category
    # in record order, the empty record left out; no channel opened, a
    # connection's channel and dir beside it; at most 16 records, a record
    # of 4 bytes a code and its category without an alpha identifier.
    def test_ecc(self):
        t = Telephonyd(self.start())
        self.assertEqual(t.ask("ecc"), ECC_OK)
        self.assertEqual(self.proxy.asked("attributes"), [("attributes", PRIMARY_GW, "", USIM_PATH, 0x6FB7)])
        self.assertEqual(self.proxy.asked("record"), [("record", PRIMARY_GW, "", USIM_PATH, 0x6FB7, n, 14) for n in range(1, 7)])
        self.assertFalse(self.proxy.asked("open") + self.proxy.asked("apdu") + self.proxy.asked("transparent"))
        self.assertEqual(t.ask("open " + PURSE, "ecc", "dir", "transmit 1 815c000204"),
                         ["ok 1 %s9000" % SELECT, ECC_OK, DIR_OK, "ok 000003e89000"])
        card = self.proxy.cards[1]
        card.ecc = [b"\xff" * 4] * 3
        self.assertEqual(t.ask("ecc"), "ok")
        card.ecc = []
        self.assertEqual(t.ask("ecc"), "ok")
        card.ecc = [bcd("%d" % (100 + n)) + bytes([n]) for n in range(1, 19)]
        asked = len(self.proxy.asked("record"))
        self.assertEqual(t.ask("ecc"), "ok " + " ".join("%d/%02x" % (100 + n, n) for n in range(1, 17)))
        self.assertEqual([e[5:] for e in self.proxy.asked("record")[asked:]], [(n, 4) for n in range(1, 17)])
        t.close()
        self.assertEqual(self.exits(), 0)
        self.assertEqual(self.proxy.asked("close"), [("close", 1, 1)])
        self.assertEqual(self.proxy.asked("release"), [("release", UIM, 7)])
        self.assertNotIn("not BCD", self.prog.stderr.read())

    # The provisioning session on the second slot: read in that session,
    # the other card's files untouched.
    def test_ecc_session_slot(self):
        t = Telephonyd(self.start(slots=2, session=2))
        self.proxy.cards[1].ecc = None
        self.assertEqual(t.ask("ecc"), ECC_OK)
        self.assertEqual({e[1] for e in self.proxy.asked("attributes") + self.proxy.asked("record")}, {PRIMARY_GW})

    # ecc on a 2G SIM: EF_ECC under DF_GSM, read whole (Read Transparent),
    # its first five codes, category 00, unused ones left out.
    def test_ecc_gsm(self):
        t = Telephonyd(self.start())
        card = self.proxy.cards[1]
        card.app, card.ecc = SIM, GSM_ECC
        self.assertEqual(t.ask("ecc"), GSM_ECC_OK)
        self.assertEqual(self.proxy.asked("transparent"), [("transparent", PRIMARY_GW, "", GSM_PATH, 0x6FB7, 0, 0)])
        self.assertFalse(self.proxy.asked("attributes") + self.proxy.asked("record") + self.proxy.asked("open"))
        card.ecc = b"".join(bcd(n) for n in ("112", "911", "999", "000", "08", "118"))
        self.assertEqual(t.ask("ecc"), "ok 112/00 911/00 999/00 000/00 08/00")
        card.ecc = bcd("112") + b"\x11\x91"
        self.assertEqual(t.ask("ecc"), "ok 112/00")
        card.ecc = b"\xff" * 15
        self.assertEqual(t.ask("ecc"), "ok")
        self.assertEqual(t.ask("open " + PURSE), "ok 1 %s9000" % SELECT)

    # BCD as TS 31.102 has it: F ends a code (a digit after it not read);
    # a code with a digit A to E is no number, left out and said on stderr,
    # the other codes kept; a category as the card has it. On a USIM and on
    # a 2G SIM.
    def test_ecc_bcd(self):
        t = Telephonyd(self.start())
        card = self.proxy.cards[1]
        card.ecc = [ecc_record("112", b"SOS", 0x00), ecc_record("11a", b"", 0x01), ecc_record("1f2", b"", 0x02),
                    ecc_record("e", b"", 0x03), ecc_record("f11", b"", 0x04), ecc_record("911", b"", 0xff)]
        self.assertEqual(t.ask("ecc"), "ok 112/00 1/02 911/ff")
        card.app, card.ecc = SIM, bcd("1c2") + bcd("112") + bcd("f11") + bcd("99b999")
        self.assertEqual(t.ask("ecc"), "ok 112/00")
        t.close()
        self.assertEqual(self.exits(), 0)
        err = self.prog.stderr.read()
        self.assertEqual(err.count("is not BCD"), 4, err)
        self.assertIn("EF_ECC's code 2 is not BCD, left out: 11faff", err)
        self.assertIn("EF_ECC's code 4 is not BCD, left out: 999b99", err)

    # No EF_ECC: SimFileNotFound, the card's 6A82 or a 2G SIM's 9404,
    # whichever the modem says, on a USIM and on a 2G SIM. Other refusals
    # are the modem's words, with the card's status word when it gave one.
    def test_ecc_nofile(self):
        t = Telephonyd(self.start())
        card = self.proxy.cards[1]
        card.ecc = None
        for app in (USIM, SIM):
            card.app = app
            for missing in ((SIM_FILE_NOT_FOUND, [(0x10, b"\x6a\x82")]), (SIM_FILE_NOT_FOUND, []), (INTERNAL, [(0x10, b"\x6a\x82")]),
                            (INTERNAL, [(0x10, b"\x94\x04")])):
                card.missing = missing
                self.assertEqual(t.ask("ecc"), "err nofile", (app, missing))
            card.missing = (INTERNAL, [(0x10, b"\x69\x82")])
            self.assertRegex(t.ask("ecc"), r"^err failed .+ \(the card: 6982\)$")
            card.missing = (INTERNAL, [])
            self.assertRegex(t.ask("ecc"), r"^err failed \S")
        self.assertEqual(len(self.proxy.asked("attributes")), 6)
        self.assertEqual(len(self.proxy.asked("transparent")), 6)
        self.assertFalse(self.proxy.asked("record"))
        self.assertEqual(t.ask("open " + PURSE), "ok 1 %s9000" % SELECT)

    # No card: nocard without asking for the file; taken out while EF_ECC
    # is read: nocard, and the connection's channel on it gone.
    def test_ecc_nocard(self):
        t = Telephonyd(self.start())
        self.proxy.take_out()
        self.assertEqual(t.ask("ecc"), "err nocard")
        self.assertFalse(self.proxy.asked("attributes") + self.proxy.asked("transparent"))
        self.proxy.take_out(present=True)
        self.assertEqual(t.ask("open " + PURSE), "ok 1 %s9000" % SELECT)
        self.proxy.cards[1].leave_at = 2
        self.assertEqual(t.ask("ecc"), "err nocard")
        self.assertEqual([e[5] for e in self.proxy.asked("record")], [1, 2])
        self.assertEqual(t.ask("transmit 1 815c000204"), "err closed")
        self.assertFalse(self.proxy.asked("apdu"))
        self.proxy.cards[1].leave_at = None
        self.proxy.take_out(present=True)
        self.assertEqual(t.ask("ecc"), ECC_OK)

    # Refused before EF_ECC is read: no provisioning session (uim-select
    # not run), one neither USIM nor SIM. A USIM's EF_ECC not linear fixed,
    # or with records too short for a code and its category: refused, no
    # record asked.
    def test_ecc_refused(self):
        t = Telephonyd(self.start(1, 0))
        self.assertEqual(t.ask("ecc"), "err failed no provisioning session")
        self.proxy.session = 1
        card = self.proxy.cards[1]
        card.app = None
        self.assertEqual(t.ask("ecc"), "err failed no provisioning session")
        card.app = CSIM
        self.assertEqual(t.ask("ecc"), "err failed no USIM or SIM in the provisioning session: csim")
        self.assertFalse(self.proxy.asked("attributes") + self.proxy.asked("transparent"))
        card.app, card.ecc_type = USIM, TRANSPARENT
        self.assertEqual(t.ask("ecc"), "err failed EF_ECC is not a linear fixed file: transparent")
        card.ecc_type, card.ecc = LINEAR_FIXED, [bcd("112")] * 2
        self.assertEqual(t.ask("ecc"), "err failed EF_ECC's records are 3 bytes")
        self.assertFalse(self.proxy.asked("record"))
        card.ecc = list(ECC)
        self.assertEqual(t.ask("ecc"), ECC_OK)

    # A slow card: the answer still comes within telephonyd's 10 s, no
    # record asked once the time is up.
    def test_ecc_in_time(self):
        t = Telephonyd(self.start())
        card = self.proxy.cards[1]
        card.ecc = [ecc_record("11%d" % n, b"", n) for n in range(8)]
        card.slow = 3
        began = time.monotonic()
        line = t.ask("ecc")
        took = time.monotonic() - began
        self.assertRegex(line, r"^err failed \S")
        self.assertLess(took, 10)
        self.assertEqual([e[5] for e in self.proxy.asked("record")], [1, 2, 3])

    # A 2G SIM whose EF_ECC takes longer than that: the answer within 10 s.
    def test_ecc_gsm_in_time(self):
        t = Telephonyd(self.start())
        card = self.proxy.cards[1]
        card.app, card.ecc, card.slow = SIM, GSM_ECC, 12
        began = time.monotonic()
        line = t.ask("ecc")
        took = time.monotonic() - began
        self.assertRegex(line, r"^err failed \S")
        self.assertLess(took, 10)
        self.assertEqual(len(self.proxy.asked("transparent")), 1)

    # A line it does not know, ecc's near misses among them: refused
    # without asking the modem, the connection kept.
    def test_ecc_unknown(self):
        t = Telephonyd(self.start())
        for line in ("ecc 1", "ecc6fb7", "ECC", " ecc", "eccs", "ecc 6fb7 1", "read 6fb7"):
            self.assertEqual(t.ask(line), "err failed unknown request", line)
        self.assertEqual({e[0] for e in self.proxy.log}, {"proxy-open", "allocate"})
        self.assertEqual(t.ask("ecc"), ECC_OK)

    # The tester's --probe-ecc: ecc alone, through the same code, the
    # request and the answer printed; exit 0 only when EF_ECC read; with
    # anything else on its line, refused with the usage.
    def test_probe_ecc(self):
        self.proxy = FakeProxy(self.name)
        r = subprocess.run([self.binary, "--probe-ecc", "--proxy", self.name, "qrtr://0"], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["ecc", ECC_OK])
        self.assertFalse(self.proxy.asked("open") + self.proxy.asked("apdu"))
        self.assertEqual(self.proxy.asked("release"), [("release", UIM, 7)])
        self.proxy.cards[1].app, self.proxy.cards[1].ecc = SIM, GSM_ECC
        r = subprocess.run([self.binary, "--probe-ecc", "--proxy", self.name], capture_output=True, text=True, timeout=30)
        self.assertEqual((r.returncode, r.stdout.splitlines()), (0, ["ecc", GSM_ECC_OK]))
        self.proxy.cards[1].ecc = None
        r = subprocess.run([self.binary, "--probe-ecc", "--proxy", self.name], capture_output=True, text=True, timeout=30)
        self.assertEqual((r.returncode, r.stdout.splitlines()), (1, ["ecc", "err nofile"]))
        for extra in ([PURSE], ["--probe-dir"], ["--probe-mf"]):
            r = subprocess.run([self.binary, "--probe-ecc"] + extra + ["--proxy", self.name], capture_output=True, text=True, timeout=30)
            self.assertEqual((r.returncode, r.stdout), (1, ""), extra)
            self.assertIn("--probe-ecc alone", r.stderr)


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
