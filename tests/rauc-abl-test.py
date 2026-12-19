#!/usr/bin/env python3
"""Where the bootloader keeps the slot (43-phone-partitions.md): RAUC's
backend rauc-abl over phone-abslot on a GPT disk image, with a model of ABL
choosing the slot at each boot. What phone-initramfs reads of it
(slot-abl) is kario's tools/slots_test.py's. rauc-abl reads and writes the
boot state with kario's slot-choose, from the kario checkout given.

    rauc-abl-test.py KARIO
"""
import hashlib
import importlib.util
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
QCOM = os.path.join(os.path.dirname(HERE), "meta-kario-qcom", "recipes-bsp", "phone-qcom", "files")
_spec = importlib.util.spec_from_file_location("abslot_test", os.path.join(HERE, "abslot-test.py"))
abslot_test = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(abslot_test)
KARIO = None


def whole(lines):
    """A boot state as kario's slot-choose writes it (state_save)."""
    return lines + "md5=" + hashlib.md5(lines.encode()).hexdigest() + "\n"


SS = 4096
ACTIVE, SUCCESSFUL, UNBOOTABLE = 0x04, 0x40, 0x80


def set_attrs(path, attrs):
    """Byte 6 of the attributes of the named entries, in both GPTs, CRCs
    made again: what the bootloader writes."""
    with open(path, "rb") as f:
        data = bytearray(f.read())
    for lba in (1, struct.unpack_from("<Q", data, SS + 32)[0]):
        h = lba * SS
        at, n, size = struct.unpack_from("<QII", data, h + 72)
        for i in range(n):
            e = at * SS + i * size
            name = data[e + 56:e + 128].decode("utf-16-le").rstrip("\0")
            if name in attrs:
                data[e + 48 + 6] = attrs[name]
        struct.pack_into("<I", data, h + 88, zlib.crc32(data[at * SS:at * SS + n * size]) & 0xffffffff)
        struct.pack_into("<I", data, h + 16, 0)
        struct.pack_into("<I", data, h + 16, zlib.crc32(data[h:h + 92]) & 0xffffffff)
    with open(path, "wb") as f:
        f.write(bytes(data))


@unittest.skipUnless(shutil.which(os.environ.get("CC", "cc")), "no C compiler")
class AblSlots(unittest.TestCase):
    """RAUC over phone-abslot (rauc-abl) on a GPT disk with boot_a and
    boot_b, and ABL as we read its source (FindBootableSlot: the active
    slot boots; one not yet successful spends a try, except in charger
    mode; one with none left is made unbootable and the other slot made
    active), which a phone has to confirm (39-oneplus-6t.md §14.13)."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.tool = os.path.join(cls.tmp, "phone-abslot")
        subprocess.run([os.environ.get("CC", "cc"), "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-o", cls.tool,
                        os.path.join(QCOM, "abslot.c")], check=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def setUp(self):
        if KARIO is None:
            self.skipTest("no kario checkout (rauc-abl-test.py KARIO): rauc-abl reads the boot state with its slot-choose")
        self.dir = tempfile.mkdtemp(dir=self.tmp)
        # The dm-verity devices open (slot-choose's state_running).
        self.devs = os.path.join(self.dir, "mapper")
        os.makedirs(self.devs)
        self.disk = os.path.join(self.dir, "disk.img")
        # As yocto/fajita-flash.sh leaves it: fastboot --set-active=a.
        abslot_test.make_disk(self.disk, SS, [("boot_a", 0x3f), ("boot_b", 0x3a), ("system_a", 0), ("system_b", 0)])
        self.cmdline = os.path.join(self.dir, "cmdline")
        self.abslot = f"{self.tool} --disk {self.disk} --sector-size {SS} --cmdline {self.cmdline}"

    def attrs(self):
        prim, back = abslot_test.read_gpts(self.disk, SS)
        self.assertEqual(prim, back)
        return {s: prim["boot_" + s] >> 48 & 0xff for s in "ab"}

    def boot(self, charger=False):
        """ABL picks the slot; phone-initramfs writes the slots as the boot
        state (the bootloader passes no slot suffix: root= is on the
        command line, 39-oneplus-6t.md §1). A boot ABL starts in charger
        mode spends no try (IsABRetryCountUpdateRequired; abl-kario's 0009
        has the try and androidboot.mode=charger go by one answer)."""
        a = self.attrs()
        slot = "a" if a["a"] & ACTIVE else "b"
        other = "b" if slot == "a" else "a"
        v = a[slot]
        if v & UNBOOTABLE or not (v & SUCCESSFUL or v & 0x38):
            set_attrs(self.disk, {"boot_" + slot: (v | UNBOOTABLE) & ~ACTIVE & ~0x38,
                                  "boot_" + other: a[other] | ACTIVE | 0x03 | (0 if a[other] & SUCCESSFUL else 0x38)})
            slot = other
            v = self.attrs()[slot]
        if not v & SUCCESSFUL and not charger:
            set_attrs(self.disk, {"boot_" + slot: v - 0x08})
        with open(self.cmdline, "w") as f:
            f.write("root=/dev/dm-0 phone.layout=ab" + (" androidboot.mode=charger" if charger else "") + "\n")
        out = subprocess.run(self.abslot.split() + ["slots"], capture_output=True, text=True, check=True).stdout
        with open(os.path.join(self.dir, "boot"), "w") as f:
            f.write(out)
        return slot

    def env(self, path=None):
        return {"PHONE_SLOTS": self.dir, "PHONE_ABSLOT": self.abslot, "PHONE_SLOT_DEVICES": self.devs,
                "PHONE_SLOT_CHOOSE": os.path.join(KARIO, "yocto", "meta-phone", "recipes-phone", "phone-ota", "files", "slot-choose"),
                "PATH": (path + os.pathsep if path else "") + os.environ["PATH"]}

    def rauc(self, *args):
        return subprocess.run(["sh", os.path.join(QCOM, "rauc-abl"), *args], capture_output=True, text=True, check=True,
                              env=self.env()).stdout.strip()

    def state(self):
        """The boot state's four lines, what older readers parse; once a
        change here wrote it, with its md5= line and its copy the same."""
        with open(os.path.join(self.dir, "boot")) as f:
            text = f.read()
        lines, md5, _ = text.partition("md5=")
        if md5:
            self.assertEqual(text, whole(lines))
            with open(os.path.join(self.dir, "boot.bak")) as f:
                self.assertEqual(f.read(), text)
        return lines

    def write(self, name, text):
        with open(os.path.join(self.dir, name), "w") as f:
            f.write(text)

    def install(self, slot):
        self.rauc("set-state", slot, "bad")
        self.rauc("set-primary", slot)

    def test_update_then_healthy(self):
        self.assertEqual(self.boot(), "a")
        self.assertEqual(self.rauc("get-current"), "a")
        self.rauc("set-state", "a", "good")  # phone-ota-good: rauc status mark-good
        self.assertEqual((self.rauc("get-state", "a"), self.rauc("get-state", "b")), ("good", "bad"))
        self.install("b")
        self.assertEqual(self.rauc("get-primary"), "b")
        # The active flag moved; the slot running is still a.
        self.assertEqual(self.rauc("get-current"), "a")
        self.assertEqual(self.state(), "slot=b\ngood=a\ntries=7\nbooted=a\n")
        self.assertEqual(self.boot(), "b")
        self.assertEqual(self.state(), "slot=b\ngood=a\ntries=6\nbooted=b\n")
        self.rauc("set-state", self.rauc("get-current"), "good")
        self.assertEqual(self.state(), "slot=b\ngood=b\ntries=0\nbooted=b\n")
        for _ in range(9):
            self.assertEqual(self.boot(), "b")

    def test_update_that_never_comes_up_rolls_back(self):
        self.boot()
        self.rauc("set-state", "a", "good")
        self.install("b")
        self.assertEqual([self.boot() for _ in range(7)], ["b"] * 7)  # never marked good
        self.assertEqual(self.boot(), "a")
        self.assertEqual(self.rauc("get-state", "b"), "bad")
        self.assertEqual(self.rauc("get-primary"), "a")
        self.assertEqual(self.state(), "slot=a\ngood=a\ntries=0\nbooted=a\n")
        self.assertEqual(self.boot(), "a")

    def test_a_charger_boot_spends_no_try(self):
        """43-phone-partitions.md §8.4: plugged in while off, the phone
        boots in charger mode as often as it is plugged in, and the update
        on trial keeps its tries; holding the power key reboots into a
        normal boot, which spends one."""
        self.boot()
        self.rauc("set-state", "a", "good")
        self.install("b")
        self.assertEqual([self.boot(charger=True) for _ in range(9)], ["b"] * 9)
        self.assertEqual(self.state(), "slot=b\ngood=a\ntries=7\nbooted=b\n")
        self.assertEqual(self.boot(), "b")
        self.assertEqual(self.state(), "slot=b\ngood=a\ntries=6\nbooted=b\n")
        self.assertEqual(self.boot(charger=True), "b")
        self.assertEqual(self.state(), "slot=b\ngood=a\ntries=6\nbooted=b\n")
        self.rauc("set-state", self.rauc("get-current"), "good")
        self.assertEqual(self.state(), "slot=b\ngood=b\ntries=0\nbooted=b\n")

    def test_a_slot_marked_bad_before_it_is_written(self):
        self.boot()
        self.rauc("set-state", "a", "good")
        self.rauc("set-state", "b", "bad")
        self.assertEqual(self.attrs()["b"] & UNBOOTABLE, UNBOOTABLE)
        self.assertEqual(self.rauc("get-primary"), "a")
        self.assertEqual(self.boot(), "a")  # an install cut short: b is never booted

    def test_the_slot_to_go_back_to_is_not_written_on_trial(self):
        """Running a new slot not yet marked successful, an install (rauc
        install from the command line; the Shell refuses one itself) would
        write the slot ABL falls back to. RAUC marks it bad before writing
        anything: that fails and the GPT stays as it was. install-on-trial,
        made by hand, lets the next one through, once; a slot marked good
        removes one left behind."""
        self.boot()
        self.rauc("set-state", "a", "good")
        self.install("b")
        self.assertEqual(self.boot(), "b")
        before = (self.attrs(), self.state())
        out = subprocess.run(["sh", os.path.join(QCOM, "rauc-abl"), "set-state", "a", "bad"], capture_output=True, text=True,
                             env=self.env())
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("slot b is on trial and slot a is the one to go back to: not marked bad", out.stderr)
        self.assertEqual((self.attrs(), self.state()), before)
        self.write("install-on-trial", "")
        self.rauc("set-state", "a", "bad")
        self.assertFalse(os.path.exists(os.path.join(self.dir, "install-on-trial")))
        self.assertEqual(self.attrs()["a"] & (UNBOOTABLE | SUCCESSFUL), UNBOOTABLE)
        self.write("install-on-trial", "")
        self.rauc("set-state", "b", "good")
        self.assertFalse(os.path.exists(os.path.join(self.dir, "install-on-trial")))


    def test_each_change_is_written_whole_with_its_copy(self):
        self.boot()
        for args in (("set-state", "a", "good"), ("set-state", "b", "bad"), ("set-primary", "b")):
            self.rauc(*args)
            with open(os.path.join(self.dir, "boot")) as f:
                self.assertIn("\nmd5=", f.read())
        self.assertEqual(self.state(), "slot=b\ngood=a\ntries=7\nbooted=a\n")

    def test_each_change_is_synced_before_its_rename(self):
        """The boot state is written whole: a power cut never leaves an
        empty file, which the Shell and the delta hook (phone-ota's reader)
        take as slot a, good a until the next change or boot writes it
        again. sync and mv stand in for a power cut in the slots' directory,
        as in kario's cmd/phone-ota-delta/durable_test.go: sync takes what it
        holds as on the disk, mv notes a file renamed there that the last
        sync did not see as it is."""
        slots, disk, bin = (os.path.join(self.dir, d) for d in ("slots", "synced", "bin"))
        torn = os.path.join(self.dir, "torn")
        os.makedirs(slots)
        os.makedirs(bin)
        mv, cp, rm, cmp = (shutil.which(t) for t in ("mv", "cp", "rm", "cmp"))
        for name, body in {"sync": f"{rm} -rf '{disk}' && {cp} -a '{slots}' '{disk}'\n",
                           "mv": f"case \"$1\" in '{slots}'/*) {cmp} -s \"$1\" '{disk}'/\"${{1#'{slots}'/}}\" || "
                                 f"echo \"${{2##*/}}\" >> '{torn}' ;; esac\nexec {mv} \"$@\"\n"}.items():
            with open(os.path.join(bin, name), "w") as f:
                f.write("#!/bin/sh\n" + body)
            os.chmod(os.path.join(bin, name), 0o755)
        self.boot()
        shutil.copy(os.path.join(self.dir, "boot"), os.path.join(slots, "boot"))
        env = dict(self.env(bin), PHONE_SLOTS=slots)
        for args in (("set-state", "a", "good"), ("set-state", "b", "bad"), ("set-primary", "b")):
            subprocess.run(["sh", os.path.join(QCOM, "rauc-abl"), *args], check=True, capture_output=True, env=env)
        for name in ("boot", "boot.bak"):
            with open(os.path.join(slots, name)) as f:
                self.assertEqual(f.read(), whole("slot=b\ngood=a\ntries=7\nbooted=a\n"))
        if os.path.exists(torn):
            with open(torn) as f:
                self.fail("renamed before it was synced: " + " ".join(f.read().split()))

    def test_a_damaged_state_reads_its_copy(self):
        """After set-primary moved the active flag the GPT no longer tells
        the slot running: with boot empty it comes from the copy, with both
        damaged from the dm-verity device open. Before, phone-abslot named
        the active slot, the one not running."""
        self.boot()
        self.rauc("set-state", "a", "good")
        self.rauc("set-primary", "b")
        self.write("boot", "")
        self.assertEqual((self.rauc("get-current"), self.rauc("get-primary")), ("a", "b"))
        self.rauc("set-state", "a", "good")
        self.assertEqual(self.state(), "slot=b\ngood=a\ntries=7\nbooted=a\n")
        self.write("boot", "slot=b\ngood=a\ntries=7\nbooted=b\nmd5=0\n")
        self.write("boot.bak", "slot=b\ngo")
        open(os.path.join(self.devs, "root_a"), "w").close()
        self.assertEqual(self.rauc("get-current"), "a")
        self.rauc("set-state", "a", "good")
        self.assertEqual(self.state(), "slot=b\ngood=a\ntries=7\nbooted=a\n")
        # An older initramfs's boot state (no md5= line, no copy) reads as before.
        self.write("boot", "slot=b\ngood=a\ntries=7\nbooted=a\n")
        os.remove(os.path.join(self.dir, "boot.bak"))
        os.remove(os.path.join(self.devs, "root_a"))
        self.assertEqual(self.rauc("get-current"), "a")


if __name__ == "__main__":
    paths = [a for a in sys.argv[1:] if not a.startswith("-")]
    KARIO = (paths + [None])[0]
    unittest.main(argv=[a for a in sys.argv if a not in paths])
