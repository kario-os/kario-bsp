#!/usr/bin/env python3
"""Test that the OnePlus 6T's image has what kario's phone-nfcd needs to
read NFC tags with the kernel's NFC subsystem, without a phone.

The 6T's controller is NXP's PN553 (in the NQ330) on I2C 3, sdm845-mainline's
nfc@28 (compatible "nxp,pn553", "nxp,nxp-nci-i2c"). Mainline's nxp-nci
driver hands it to the NFC subsystem, which userspace reaches through the
generic netlink family "nfc" and AF_NFC sockets; kario's board says so
(nfc = "netlink") and phone-nfcd opens it (kario's 30-nfc.md §8.4).

Checked: phone-fajita.cfg keeps the subsystem, its NCI core and the
driver with its I2C part as modules (Nura's base has them; the fragment
keeps a change of Nura's from dropping them, linux-sdm845 checks every
option it sets); the machine installs the kernel's modules; with the
Nura configuration the recipe pins (its checksum), the options and what
they depend on are there; with a kario checkout, its 6T board names the
netlink controller, and phone-nfcd as the 6T's image runs it (kario's
shared unit, which every board runs, and the drop-ins kario's phone-sku
installs for each SKU of the 6T, merged as systemd merges them) can reach
the subsystem (the initial network namespace, AF_NETLINK and AF_NFC) but
no network (no IP or packet sockets), and phone-telephonyd, as kario's
unit runs it, reaches phone-qcom-uicc's socket (SIM1 as a secure element
goes through it) and nobody else does (it was root's 0600 when kario's
telephonyd left root). Fails on 98af7b5 (no NFC options in the fragment).

    nfc-test.py [kario checkout] [Nura's sdm845 configuration]
"""
import glob
import hashlib
import os
import re
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOP = os.path.dirname(HERE)
LINUX = os.path.join(TOP, "meta-kario-sdm845", "recipes-kernel", "linux")
FRAGMENT = os.path.join(LINUX, "files", "phone-fajita.cfg")
RECIPE = os.path.join(LINUX, "linux-sdm845_7.1.bb")
MACHINE = os.path.join(TOP, "meta-kario-sdm845", "conf", "machine", "oneplus-fajita.conf")
UICC_SOCKET = os.path.join(TOP, "meta-kario-qcom", "recipes-bsp", "phone-qcom", "files", "phone-qcom-uicc.socket")
NFC = {"CONFIG_NFC": "m", "CONFIG_NFC_NCI": "m", "CONFIG_NFC_NXP_NCI": "m", "CONFIG_NFC_NXP_NCI_I2C": "m"}
# What the four depend on (net/nfc/Kconfig, drivers/nfc/nxp-nci/Kconfig).
NEEDS = {"CONFIG_NET": "y", "CONFIG_I2C": "y"}
LAYERS = ("meta-kario-qcom", "meta-kario-sdm845")
# Outside a private network namespace a packet socket reaches the phone's
# networks as IP sockets do.
NETWORK = ("AF_INET", "AF_INET6", "AF_PACKET")
# kario's tools/sku.py gen for one SKU into a directory instead of kario's
# tree: phone-sku's files (files/) and the SKU's kas overlay (sku.yml).
GEN = """import sys
sys.path.insert(0, sys.argv[1])
import sku
sku.FILES, sku.OUT, sku.KAS = sys.argv[3] + "/files", sys.argv[3] + "/out", sys.argv[3] + "/sku.yml"
sku.gen(sys.argv[2], "HEAD")
"""
KARIO, DEFCONFIG = None, None


def read(*p):
    with open(os.path.join(*p)) as f:
        return f.read()


def keys(text):
    """A unit's assignments, the last of each key."""
    return dict(re.findall(r"^(\w+)=(.*?)\s*$", text, re.M))


def config(text):
    """The options a configuration or fragment sets, "n" for "is not set"."""
    out = {}
    for line in text.splitlines():
        m = re.match(r"^(CONFIG_\w+)=(.*)$", line.strip()) or re.match(r"^# (CONFIG_\w+) is (not) set$", line.strip())
        if m:
            out[m.group(1)] = "n" if m.group(2) == "not" else m.group(2)
    return out


def drop_ins(kario, sku):
    """phone-nfcd.service's drop-ins in the SKU's image, in the order systemd
    reads them: of the files kario's tools/sku.py gen writes for the SKU,
    those kario's phone-sku installs into phone-nfcd.service.d where the ifs
    around the install hold for the SKU's kas overlay."""
    with tempfile.TemporaryDirectory() as d:
        env = dict(os.environ, KARIO_BSP_LAYERS=":".join(os.path.join(TOP, layer) for layer in LAYERS))
        r = subprocess.run([sys.executable, "-B", "-c", GEN, os.path.join(kario, "tools"), sku, d],
                           env=env, capture_output=True, text=True)
        if r.returncode:
            raise AssertionError(f"kario's tools/sku.py gen {sku}: {r.stderr.strip()}")
        files = {n: read(d, "files", n) for n in os.listdir(os.path.join(d, "files"))}
        kas = dict(re.findall(r'^ +(\w+) = "([^"]*)"$', read(d, "sku.yml"), re.M))
    recipe = read(kario, "yocto", "meta-phone", "recipes-phone", "phone-sku", "phone-sku_0.1.bb")
    shell = re.findall(r"^[\w:-]+\(\) \{\n(.*?)^\}$", recipe, re.M | re.S)
    out, ifs = {}, []
    for line in "\n".join(shell).splitlines():
        s = line.strip()
        if re.match(r"if\b", s):
            m = re.fullmatch(r'if \[ "\$\{(\w+)\}" = "?([^" ]*)"? \]; then', s)
            ifs.append((s, m and kas.get(m.group(1), "") == m.group(2)))
        elif re.match(r"fi\b", s) and ifs:
            ifs.pop()
        m = re.search(r"\$\{S\}/([\w.-]+) \$\{D\}\$\{systemd_system_unitdir\}/phone-nfcd\.service\.d/([\w.-]+\.conf)$", s)
        if not m:
            continue
        unknown = [c for c, holds in ifs if holds is None]
        if unknown:
            raise AssertionError(f"kario's phone-sku installs {m.group(2)} under {unknown[0]!r}, which this test cannot tell")
        if all(holds for _, holds in ifs):
            if m.group(1) not in files:
                raise AssertionError(f"kario's phone-sku installs {m.group(1)} for {sku}, which tools/sku.py gen does not write")
            out[m.group(2)] = files[m.group(1)]
    return [out[n] for n in sorted(out)]


def sandbox(*units):
    """What systemd makes of PrivateNetwork and RestrictAddressFamilies in
    the [Service] sections of a unit and its drop-ins (systemd.exec(5)):
    (private network namespace, whether a family is allowed). The last
    PrivateNetwork counts. RestrictAddressFamilies' first list allows those
    families, or with ~ denies them; a later list of the same kind adds to
    it and one of the other kind takes from it; empty resets, none allows
    nothing."""
    private, allow, families, section = False, False, None, None
    for text in units:
        for line in text.splitlines():
            s = line.strip()
            if not s or s[0] in "#;":
                continue
            if s.startswith("["):
                section = s
                continue
            key, _, v = s.partition("=")
            key, v = key.strip(), v.strip()
            if section != "[Service]":
                continue
            if key == "PrivateNetwork":
                private = v.lower() in ("1", "yes", "y", "true", "t", "on")
            elif key == "RestrictAddressFamilies":
                if v in ("", "none"):
                    allow, families = v == "none", None
                    continue
                deny = v.startswith("~")
                if families is None:
                    allow, families = not deny, set()
                names = set(v.lstrip("~").split())
                families = families | names if deny != allow else families - names
    return private, lambda af: (not allow) if families is None else (af in families) == allow


class NFCTest(unittest.TestCase):
    def test_fragment(self):
        have = config(read(FRAGMENT))
        for opt, want in NFC.items():
            self.assertEqual(have.get(opt), want, f"phone-fajita.cfg: {opt}")
        self.assertIn("file://phone-fajita.cfg", read(RECIPE))

    def test_modules_installed(self):
        m = re.search(r'MACHINE_ESSENTIAL_EXTRA_RDEPENDS \+= "(.*?)"', read(MACHINE), re.S)
        self.assertIsNotNone(m)
        self.assertIn("kernel-modules", m.group(1).split())

    def test_nura_configuration(self):
        if DEFCONFIG is None:
            self.skipTest("no Nura configuration given (the recipe's defconfig download)")
        with open(DEFCONFIG, "rb") as f:
            raw = f.read()
        pinned = re.search(r'SRC_URI\[defconfig\.sha256sum\] = "([0-9a-f]{64})"', read(RECIPE)).group(1)
        self.assertEqual(hashlib.sha256(raw).hexdigest(), pinned, f"{DEFCONFIG} is not the configuration linux-sdm845 pins")
        have = dict(config(raw.decode()), **config(read(FRAGMENT)))
        for opt, want in dict(NEEDS, **NFC).items():
            self.assertIn(have.get(opt, "n"), (want, "y"), opt)

    def test_kario(self):
        if KARIO is None:
            self.skipTest("no kario checkout given")
        board = read(KARIO, "sku", "boards", "oneplus-fajita.toml")
        if not re.search(r'^nfc = "netlink(:nfc\d+)?"$', board, re.M):
            self.skipTest("kario's 6T board does not name the kernel's NFC subsystem")
        self.assertRegex(board, r'compatible = "nxp,nxp-nci-i2c"')
        unit = read(KARIO, "yocto", "meta-phone", "recipes-phone", "phone-fw", "files", "phone-nfcd.service")
        skus = sorted(os.path.basename(p).removesuffix(".toml") for p in glob.glob(os.path.join(KARIO, "sku", "skus", "*.toml"))
                      if re.search(r'^board = "oneplus-fajita"$', read(p), re.M))
        self.assertTrue(skus, "kario has no SKU of the 6T's board")
        for sku in skus:
            with self.subTest(sku=sku):
                private, allowed = sandbox(unit, *drop_ins(KARIO, sku))
                self.assertFalse(private, "the NFC subsystem is in the initial network namespace only")
                for af in ("AF_NETLINK", "AF_NFC"):
                    self.assertTrue(allowed(af), f"{af}: phone-nfcd reaches the NFC subsystem through it")
                for af in NETWORK:
                    self.assertFalse(allowed(af), f"{af}: phone-nfcd parses whatever tag is held to the phone and needs no network")

    def test_telephonyd_reaches_the_sims_channels(self):
        if KARIO is None:
            self.skipTest("no kario checkout given")
        unit = keys(read(KARIO, "yocto", "meta-phone", "recipes-phone", "phone-telephonyd", "files", "phone-telephonyd.service"))
        sock = keys(read(UICC_SOCKET))
        args = dict(re.findall(r"(--run-dir|--uicc-socket) (\S+)", unit.get("ExecStart", "")))
        self.assertEqual(sock.get("ListenStream"), args.get("--uicc-socket", args.get("--run-dir", "") + "/uicc.sock"),
                         "phone-qcom-uicc listens where kario's phone-telephonyd looks for it")
        mode = int(sock.get("SocketMode", "0666"), 8)
        self.assertEqual(mode & 0o007, 0, "only phone-telephonyd talks to the SIM's channels")
        user = unit.get("User", "root")
        if user == "root":
            return
        groups = {unit.get("Group", user)} | set(unit.get("SupplementaryGroups", "").split())
        owner, group = sock.get("SocketUser", "root"), sock.get("SocketGroup", "root")
        self.assertTrue((owner == user and mode & 0o600 == 0o600) or (group in groups and mode & 0o060 == 0o060),
                        f"phone-telephonyd runs as {user} ({' '.join(sorted(groups))}): the socket is {owner}:{group} {mode:04o}")

    # systemd.exec(5)'s rules for the assignments of a unit and its drop-ins.
    def test_sandbox(self):
        service = "[Unit]\nPrivateNetwork=no\n[Service]\nPrivateNetwork=yes\nRestrictAddressFamilies=AF_UNIX\n"
        for drop_in, private, allowed in (
            ("", True, {"AF_UNIX"}),
            ("[Service]\nPrivateNetwork=no\nRestrictAddressFamilies=AF_NETLINK AF_NFC\n", False, {"AF_UNIX", "AF_NETLINK", "AF_NFC"}),
            ("[Service]\nPrivateNetwork=\nRestrictAddressFamilies=\nRestrictAddressFamilies=AF_NFC\n", False, {"AF_NFC"}),
            ("[Service]\nRestrictAddressFamilies=\n", True, {"AF_UNIX", "AF_NETLINK", "AF_INET", "AF_INET6", "AF_NFC"}),
            ("[Service]\nRestrictAddressFamilies=none\n", True, set()),
            ("[Service]\nRestrictAddressFamilies=~AF_UNIX\n", True, set()),
            ("[Install]\nRestrictAddressFamilies=AF_INET\n", True, {"AF_UNIX"}),
            ("[Service]\nRestrictAddressFamilies=\nRestrictAddressFamilies=~AF_INET AF_INET6\nRestrictAddressFamilies=AF_INET6\n",
             True, {"AF_UNIX", "AF_NETLINK", "AF_INET6", "AF_NFC"}),
        ):
            with self.subTest(drop_in=drop_in):
                got_private, got = sandbox(service, drop_in)
                self.assertEqual(got_private, private)
                self.assertEqual({af for af in ("AF_UNIX", "AF_NETLINK", "AF_INET", "AF_INET6", "AF_NFC") if got(af)}, allowed)


if __name__ == "__main__":
    paths = [a for a in sys.argv[1:] if not a.startswith("-")]
    KARIO, DEFCONFIG = (paths + [None, None])[:2]
    unittest.main(argv=[a for a in sys.argv if a not in paths])
