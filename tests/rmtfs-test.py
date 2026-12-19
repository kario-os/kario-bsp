#!/usr/bin/env python3
"""Test that the OnePlus 6T's rmtfs lets the modem keep what it writes to
its own partitions, as on Android, without a phone.

meta-qcom's rmtfs.service (rmtfs 1.3's own unit) runs rmtfs -r -P -s: -r
keeps what the modem writes to modemst1, modemst2, fsg, fsc (and, on
OnePlus phones, oem_stanvbk and oem_dycnvbk) in rmtfs's memory, so every
boot started from what Android had left, and the carrier configuration
phone-qcom-pdc activates and the LTE attach APN kario's telephonyd sets
were gone at the next boot (kario's 39-oneplus-6t.md §3.5, §14.72). The
owner chose (2026-12-05) to back those partitions up first and then run
rmtfs as Android does.

Checked: phone-qcom-rmtfs-writable's drop-in resets ExecStart and runs
rmtfs with -P and -s and without -r, as rmtfs's getopt reads its options;
merged after meta-qcom's unit and phone-qcom's restart drop-in (as systemd
merges ExecStart and sorts the drop-ins) that is the one command left,
with the restart policy and the OOM place unchanged; the recipe installs
it into rmtfs.service.d in that package, which comes before phone-qcom-uim
(whose FILES take the rest of the directory) in PACKAGES, so the file is
its alone, and the package needs rmtfs; the 6T's machine installs it and
no other file of the layers names it; with a kario checkout, kario's
fajita-flash.sh reads an image holding the drop-in as one whose rmtfs
writes the modem's partitions and asks for the backup's whole copies of
them (its dry run), and one with meta-qcom's unit alone as read-only.
Fails on f18bc8c (no such drop-in: the 6T's rmtfs keeps -r).

    rmtfs-test.py [kario checkout]
"""
import gzip
import os
import re
import struct
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOP = os.path.dirname(HERE)
LAYERS = ("meta-kario-qcom", "meta-kario-sdm845")
PHONE_QCOM = os.path.join(TOP, "meta-kario-qcom", "recipes-bsp", "phone-qcom")
RECIPE = os.path.join(PHONE_QCOM, "phone-qcom_0.1.bb")
DROP_IN = os.path.join(PHONE_QCOM, "files", "rmtfs-writable.conf")
RESTART = os.path.join(PHONE_QCOM, "files", "modem-restart.conf")
MACHINE = os.path.join(TOP, "meta-kario-sdm845", "conf", "machine", "oneplus-fajita.conf")
PACKAGE = "phone-qcom-rmtfs-writable"
INSTALLED = "${systemd_system_unitdir}/rmtfs.service.d/20-phone-qcom-writable.conf"
# rmtfs 1.3's rmtfs.service.in as its Makefile installs it (RMTFS_PATH is
# its bindir, prefix /usr), which meta-qcom's recipe takes unchanged.
UPSTREAM = """[Unit]
Description=Qualcomm remotefs service
Before=NetworkManager.service
ConditionPathExists=/dev/qcom_rmtfs_mem1

[Service]
ExecStart=/usr/bin/rmtfs -r -P -s
Restart=always
RestartSec=1

[Install]
WantedBy=multi-user.target
"""
KARIO = None


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def options(command):
    """The options rmtfs's getopt ("o:S:Prsv") reads from a command line."""
    out, words = set(), command.split()[1:]
    i = 0
    while i < len(words):
        w = words[i]
        if w.startswith("-") and not w.startswith("--"):
            for j, c in enumerate(w[1:], 1):
                if c in "oS":
                    if j == len(w) - 1:
                        i += 1
                    break
                out.add(c)
        i += 1
    return out


def exec_start(*texts):
    """The ExecStart commands of a [Service] after a unit and its drop-ins,
    in order: an empty assignment drops those before it."""
    got = []
    for text in texts:
        section = None
        for line in text.splitlines():
            s = line.strip()
            if s.startswith("["):
                section = s
            elif section == "[Service]" and s.startswith("ExecStart="):
                v = s.split("=", 1)[1].strip()
                got = got + [v] if v else []
    return got


def bb_value(text, name):
    """A recipe's plain assignment to name, continuations joined."""
    m = re.search(rf'^{re.escape(name)}\s*=\s*"((?:[^"\\]|\\\n)*)"', text, re.M)
    return " ".join(m.group(1).replace("\\\n", " ").split()) if m else None


class Writable(unittest.TestCase):
    def test_options(self):
        self.assertEqual(options("/usr/bin/rmtfs -r -P -s"), {"r", "P", "s"})
        self.assertEqual(options("/usr/bin/rmtfs -Ps -o /var/lib/rmtfs"), {"P", "s"})
        self.assertEqual(options("/usr/bin/rmtfs -o/srv/rmtfs -s"), {"s"})
        self.assertEqual(options("/usr/bin/rmtfs -S r -P"), {"P"})

    def test_drop_in(self):
        text = read(DROP_IN)
        self.assertTrue(text.endswith("\n"))
        self.assertEqual(re.findall(r"^ExecStart=.*$", text, re.M)[:1], ["ExecStart="], "it resets the unit's ExecStart first")
        cmds = exec_start(text)
        self.assertEqual(len(cmds), 1, cmds)
        self.assertTrue(cmds[0].split()[0].endswith("/rmtfs"), cmds)
        self.assertEqual(options(cmds[0]), {"P", "s"}, "the partitions by name, the modem started and stopped by rmtfs; not -r")

    def test_merged(self):
        cmds = exec_start(UPSTREAM, read(RESTART), read(DROP_IN))
        self.assertEqual(cmds, ["/usr/bin/rmtfs -P -s"])
        self.assertEqual(exec_start(UPSTREAM, read(RESTART)), ["/usr/bin/rmtfs -r -P -s"], "without it: meta-qcom's -r")
        merged = read(RESTART) + read(DROP_IN)
        self.assertEqual(re.findall(r"^OOMScoreAdjust=(.*)$", merged, re.M)[-1:], ["-900"])
        self.assertEqual(re.findall(r"^StartLimitIntervalSec=(.*)$", merged, re.M), ["0"])
        self.assertFalse(re.search(r"^(Restart|OOMScoreAdjust|Start\w*)=", read(DROP_IN), re.M), "it changes ExecStart alone")

    def test_recipe(self):
        recipe = read(RECIPE)
        self.assertIn("file://rmtfs-writable.conf", bb_value(recipe, "SRC_URI"))
        self.assertRegex(recipe, r"install -m 0644 \$\{S\}/rmtfs-writable\.conf \$\{D\}" + re.escape(INSTALLED) + r"\n")
        self.assertIn("10-phone-qcom.conf", recipe)
        self.assertLess("10-phone-qcom.conf", os.path.basename(INSTALLED), "systemd reads it after the restart drop-in")
        packages = re.search(r'^PACKAGES =\+ "([^"]*)"', recipe, re.M).group(1).replace("${PN}", "phone-qcom").split()
        self.assertIn(PACKAGE, packages)
        self.assertLess(packages.index(PACKAGE), packages.index("phone-qcom-uim"))
        files = {p: (bb_value(recipe, "FILES:${PN}" + p[len("phone-qcom"):]) or "").split() for p in packages}
        self.assertEqual(files[PACKAGE], [INSTALLED])
        # bitbake gives a file to the first package in PACKAGES whose FILES
        # name it or a directory above it.
        def owner(path):
            for p in packages:
                if any(path == f or path.startswith(f.rstrip("/") + "/") for f in files[p]):
                    return p
            return None
        self.assertEqual(owner(INSTALLED), PACKAGE)
        self.assertEqual(owner("${systemd_system_unitdir}/rmtfs.service.d/10-phone-qcom.conf"), "phone-qcom-uim")
        self.assertEqual(bb_value(recipe, "RDEPENDS:${PN}-rmtfs-writable"), "rmtfs")

    def test_machine(self):
        rdeps = bb_value(read(MACHINE).replace("MACHINE_ESSENTIAL_EXTRA_RDEPENDS +=", "MACHINE_ESSENTIAL_EXTRA_RDEPENDS ="),
                         "MACHINE_ESSENTIAL_EXTRA_RDEPENDS")
        self.assertIn(PACKAGE, (rdeps or "").split(), "the 6T installs it")
        named = []
        for layer in LAYERS:
            for d, _, names in os.walk(os.path.join(TOP, layer)):
                for n in names:
                    p = os.path.join(d, n)
                    if p not in (RECIPE, MACHINE, DROP_IN) and ("rmtfs-writable" in read(p) or "rmtfs.service.d" in read(p)):
                        named.append(os.path.relpath(p, TOP))
        self.assertEqual(named, [], "only phone-qcom puts drop-ins into rmtfs.service.d, only the 6T takes this one")

    def test_kario(self):
        if KARIO is None:
            self.skipTest("no kario checkout given")
        script = os.path.join(KARIO, "yocto", "fajita-flash.sh")
        self.assertIn("--rmtfs-without-backup", read(script),
                      "kario's fajita-flash.sh does not check images whose rmtfs writes the modem's partitions: "
                      "kario's change (39-oneplus-6t.md §3.5) goes in before this one")
        with tempfile.TemporaryDirectory() as tmp:
            for name, units, want in (
                    ("rw", (UPSTREAM, read(DROP_IN)), "runs rmtfs writing the modem's partitions (ExecStart=/usr/bin/rmtfs -P -s): "
                                                      "the backup must hold a whole copy"),
                    ("ro", (UPSTREAM,), "# rmtfs does not write the modem's partitions (ExecStart=/usr/bin/rmtfs -r -P -s)")):
                d = os.path.join(tmp, name)
                os.makedirs(d)
                with open(os.path.join(d, "boot-oneplus-fajita.img"), "wb") as f:
                    f.write(boot_image())
                with open(os.path.join(d, "phone-image-oneplus-fajita.rootfs.ext4.sparse"), "wb") as f:
                    f.write(sparse(b"".join(u.encode() + b"\0" * 100 for u in units)))
                r = subprocess.run(["sh", script, "-n", "-d", d, "flash"], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn(want, r.stdout)


def newc(files):
    """A cpio archive (newc), padded to 512 bytes as phone-bootimg's is."""
    out = bytearray()
    for i, (name, data) in enumerate(files + [("TRAILER!!!", b"")], 1):
        nm = name.encode() + b"\0"
        out += b"070701" + b"".join(b"%08X" % v for v in (i, 0o100644, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(nm), 0))
        out += nm + b"\0" * (-(110 + len(nm)) % 4) + data + b"\0" * (-len(data) % 4)
    return bytes(out) + b"\0" * (-len(out) % 512)


def boot_image():
    """The 6T's userdata layout boot image as fajita-flash.sh looks at it:
    a version 0 header (pages of 4096 bytes) with phone.gui= in the command
    line, a kernel with the 6T's device tree appended, the ramdisk naming
    the layout before phone-initramfs."""
    kernel = b"\x1f\x8b kernel\xd0\x0d\xfe\xed\0compatible\0oneplus,fajita\0qcom,sdm845\0"
    ramdisk = newc([("etc/phone/layout", b"layout=userdata\n")]) + gzip.compress(b"070701 phone-initramfs" * 64)
    head = struct.pack("<8sIIIIIIIIII16s", b"ANDROID!", len(kernel), 0x8000, len(ramdisk), 0x1000000, 0, 0xf00000,
                       0x100, 4096, 0, 0, b"") + b"root=PARTLABEL=userdata phone.gui=1"
    page = lambda b: b + b"\0" * (-len(b) % 4096)
    return page(head) + page(kernel) + page(ramdisk)


def sparse(data):
    """An Android sparse image of one raw chunk holding data."""
    data += b"\0" * (-len(data) % 4096)
    blocks = len(data) // 4096
    return (struct.pack("<IHHHHIIII", 0xed26ff3a, 1, 0, 28, 12, 4096, blocks, 1, 0)
            + struct.pack("<HHII", 0xCAC1, 0, blocks, 12 + len(data)) + data)


if __name__ == "__main__":
    paths = [a for a in sys.argv[1:] if not a.startswith("-")]
    KARIO = (paths + [None])[0]
    unittest.main(argv=[a for a in sys.argv if a not in paths])
