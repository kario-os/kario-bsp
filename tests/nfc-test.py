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
installs for each SKU of the 6T, merged as systemd merges them) reaches
the subsystem but no network (no IP or packet sockets) in either of
kario's two layouts: itself, with phone-sku's drop-in netlink.conf (the
initial network namespace, AF_NETLINK and AF_NFC), or through kario's
phone-nfcnetlink@.service, which phone-sku enables (phone-nfcnetlink.socket)
only where PHONE_SKU_NFC_NETLINK says the board's NFC is the subsystem and
which reaches it (the initial network namespace, AF_NETLINK and AF_NFC,
CAP_NET_ADMIN and no other capability) while phone-nfcd keeps its private
one, AF_UNIX alone and no capability; a tree with both or neither fails;
and phone-telephonyd, as kario's unit runs it, reaches phone-qcom-uicc's
socket (SIM1 as a secure element goes through it) and nobody else does
(it was root's 0600 when kario's telephonyd left root). Fails on 98af7b5
(no NFC options in the fragment).

    nfc-test.py [kario checkout] [Nura's sdm845 configuration]
"""
import functools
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
# kario's tools/sku.py checks a board's machine in them: the 6T's, and the
# QCM6490's for qcm6490-nfc-test.py, which reads its SKUs' drop-ins here.
LAYERS = ("meta-kario-qcom", "meta-kario-sdm845", "meta-kario-qcm6490")
FW = ("yocto", "meta-phone", "recipes-phone", "phone-fw", "files")
# Outside a private network namespace a packet socket reaches the phone's
# networks as IP sockets do.
NETWORK = ("AF_INET", "AF_INET6", "AF_PACKET")
# The kernel's (include/uapi/linux/capability.h): an unset bounding set,
# and a list with ~ besides those it names.
CAPABILITIES = (
    "CAP_CHOWN", "CAP_DAC_OVERRIDE", "CAP_DAC_READ_SEARCH", "CAP_FOWNER", "CAP_FSETID", "CAP_KILL", "CAP_SETGID",
    "CAP_SETUID", "CAP_SETPCAP", "CAP_LINUX_IMMUTABLE", "CAP_NET_BIND_SERVICE", "CAP_NET_BROADCAST", "CAP_NET_ADMIN",
    "CAP_NET_RAW", "CAP_IPC_LOCK", "CAP_IPC_OWNER", "CAP_SYS_MODULE", "CAP_SYS_RAWIO", "CAP_SYS_CHROOT",
    "CAP_SYS_PTRACE", "CAP_SYS_PACCT", "CAP_SYS_ADMIN", "CAP_SYS_BOOT", "CAP_SYS_NICE", "CAP_SYS_RESOURCE",
    "CAP_SYS_TIME", "CAP_SYS_TTY_CONFIG", "CAP_MKNOD", "CAP_LEASE", "CAP_AUDIT_WRITE", "CAP_AUDIT_CONTROL",
    "CAP_SETFCAP", "CAP_MAC_OVERRIDE", "CAP_MAC_ADMIN", "CAP_SYSLOG", "CAP_WAKE_ALARM", "CAP_BLOCK_SUSPEND",
    "CAP_AUDIT_READ", "CAP_PERFMON", "CAP_BPF", "CAP_CHECKPOINT_RESTORE",
)
# Where phone-nfcd reaches the subsystem through phone-nfcnetlink (kario's
# docs/17 §5.8): phone-fw's units, and the if in phone-sku that enables the
# socket for a board whose NFC is the subsystem alone.
HELPER, HELPER_SOCKET = "phone-nfcnetlink@.service", "phone-nfcnetlink.socket"
NFC_NETLINK_IF = re.compile(r'if \[ "\$\{PHONE_SKU_NFC_NETLINK\}" = "?1"? \]; then')
# kario's tools/sku.py gen for one SKU into a directory instead of kario's
# tree: a Yocto work directory (work/) with phone-sku's files
# (build/phone-sku/) and the SKU's lines of local.conf (build/conf/sku.conf);
# the stale places gen removes are the directory's too.
GEN = """import sys
sys.path.insert(0, sys.argv[1])
import sku
d = sys.argv[3]
sku.OUT, sku.STALE = d + "/out", (d + "/stale/files", d + "/stale/sku.yml")
sku.gen(sys.argv[2], d + "/work", "HEAD")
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


@functools.cache
def generated(kario, sku):
    """What kario's tools/sku.py gen writes for the SKU: phone-sku's files
    (name: text) and the variables its sku.conf sets."""
    with tempfile.TemporaryDirectory() as d:
        env = dict(os.environ, KARIO_BSP_LAYERS=":".join(os.path.join(TOP, layer) for layer in LAYERS))
        r = subprocess.run([sys.executable, "-B", "-c", GEN, os.path.join(kario, "tools"), sku, d],
                           env=env, capture_output=True, text=True)
        if r.returncode:
            raise AssertionError(f"kario's tools/sku.py gen {sku}: {r.stderr.strip()}")
        work = os.path.join(d, "work", "build")
        files = {n: read(work, "phone-sku", n) for n in os.listdir(os.path.join(work, "phone-sku"))}
        kas = dict(re.findall(r'^(\w+) = "([^"]*)"$', read(work, "conf", "sku.conf"), re.M))
    return files, kas


def phone_sku(kario, sku):
    """The lines of kario's phone-sku's shell functions, each with the ifs
    around it: (if, whether it holds for the SKU's sku.conf, None for an
    if this test cannot tell)."""
    _, kas = generated(kario, sku)
    recipe = read(kario, "yocto", "meta-phone", "recipes-phone", "phone-sku", "phone-sku_0.1.bb")
    shell = re.findall(r"^[\w:-]+\(\) \{\n(.*?)^\}$", recipe, re.M | re.S)
    ifs = []
    for line in "\n".join(shell).splitlines():
        s = line.strip()
        if re.match(r"if\b", s):
            m = re.fullmatch(r'if \[ "\$\{(\w+)\}" = "?([^" ]*)"? \]; then', s)
            ifs.append((s, m and kas.get(m.group(1), "") == m.group(2)))
        elif re.match(r"fi\b", s) and ifs:
            ifs.pop()
        else:
            yield s, list(ifs)


def drop_ins(kario, sku):
    """phone-nfcd.service's drop-ins in the SKU's image, name: text, in the
    order systemd reads them: of the files kario's tools/sku.py gen writes
    for the SKU, those kario's phone-sku installs into phone-nfcd.service.d
    where the ifs around the install hold for the SKU's sku.conf."""
    files, _ = generated(kario, sku)
    out = {}
    for s, ifs in phone_sku(kario, sku):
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
    return {n: out[n] for n in sorted(out)}


def enabled(kario, sku):
    """Where kario enables a unit in the SKU's image, unit: the ifs around
    each place, as phone_sku gives them: phone-sku's links into
    sockets.target.wants, and every recipe's SYSTEMD_SERVICE (none: any
    image with the package)."""
    out = {}
    for path in sorted(glob.glob(os.path.join(kario, "yocto", "meta-phone*", "**", "*.bb*"), recursive=True)):
        for v in re.findall(r'^SYSTEMD_SERVICE:\S+ [+?:.]?= "([^"]*)"', read(path), re.M):
            for unit in v.replace("\\", " ").split():
                out.setdefault(unit, []).append([])
    for s, ifs in phone_sku(kario, sku):
        m = re.fullmatch(r"ln -s \.\./([\w@.-]+) \$\{D\}\$\{systemd_system_unitdir\}/sockets\.target\.wants/\1", s)
        if m:
            out.setdefault(m.group(1), []).append(ifs)
    return out


def service(*units):
    """The assignments in the [Service] sections of a unit and its drop-ins,
    in the order systemd reads them: (key, value)."""
    for text in units:
        section = None
        for line in text.splitlines():
            s = line.strip()
            if not s or s[0] in "#;":
                continue
            if s.startswith("["):
                section = s
                continue
            key, _, v = s.partition("=")
            if section == "[Service]":
                yield key.strip(), v.strip()


def sandbox(*units):
    """What systemd makes of PrivateNetwork and RestrictAddressFamilies in
    the [Service] sections of a unit and its drop-ins (systemd.exec(5)):
    (private network namespace, whether a family is allowed). The last
    PrivateNetwork counts. RestrictAddressFamilies' first list allows those
    families, or with ~ denies them; a later list of the same kind adds to
    it and one of the other kind takes from it; empty resets, none allows
    nothing."""
    private, allow, families = False, False, None
    for key, v in service(*units):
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


def named(*units):
    """The address families the units name, and one none of them names:
    sandbox() allows a family no list names only where they deny."""
    return set(re.findall(r"\bAF_[A-Z0-9_]+", "\n".join(units))) | {"AF_NAMED_NOWHERE"}


def capabilities(key, *units):
    """What systemd makes of a capability set (CapabilityBoundingSet or
    AmbientCapabilities) in the [Service] sections of a unit and its
    drop-ins (systemd.exec(5)): the capabilities in it. Unset, the bounding
    set holds all of them and the ambient set none. A list with ~ means all
    but those it names. The first list replaces the unset set, and an empty
    one (or ~ alone) whatever came before; a later list adds to it, and one
    with ~ takes from it the capabilities it names."""
    have = None
    for k, v in service(*units):
        if k != key:
            continue
        invert = v.startswith("~")
        names = {n.upper() for n in (v[1:] if invert else v).split()}
        if have is None or not names:
            have = set(CAPABILITIES) - names if invert else names
        else:
            have = have - names if invert else have | names
    if have is None:
        return set(CAPABILITIES) if key == "CapabilityBoundingSet" else set()
    return have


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
        unit = read(KARIO, *FW, "phone-nfcd.service")
        skus = sorted(os.path.basename(p).removesuffix(".toml") for p in glob.glob(os.path.join(KARIO, "sku", "skus", "*.toml"))
                      if re.search(r'^board = "oneplus-fajita"$', read(p), re.M))
        self.assertTrue(skus, "kario has no SKU of the 6T's board")
        for sku in skus:
            with self.subTest(sku=sku):
                ins, helper = drop_ins(KARIO, sku), []
                if os.path.exists(os.path.join(KARIO, *FW, HELPER)):
                    helper.append(f"kario's phone-fw has {HELPER}")
                if HELPER_SOCKET in enabled(KARIO, sku):
                    helper.append(f"kario enables {HELPER_SOCKET}")
                if ins and helper:
                    self.fail(f"{sku}: phone-nfcd reaches the NFC subsystem both itself (phone-sku's drop-in "
                              f"phone-nfcd.service.d/{', '.join(ins)}) and through phone-nfcnetlink "
                              f"({' and '.join(helper)}): one layout or the other")
                if not ins and not helper:
                    self.fail(f"{sku}: phone-nfcd reaches the NFC subsystem neither itself (phone-sku installs no "
                              f"phone-nfcd.service.d/netlink.conf) nor through phone-nfcnetlink (kario has no {HELPER}, "
                              f"enables no {HELPER_SOCKET})")
                if ins:
                    self.nfcd_reaches_the_subsystem(unit, *ins.values())
                else:
                    self.nfcnetlink_reaches_it_for_nfcd(sku, unit)

    # The drop-in's layout (kario until phone-nfcnetlink).
    def nfcd_reaches_the_subsystem(self, *units):
        private, allowed = sandbox(*units)
        self.assertFalse(private, "the NFC subsystem is in the initial network namespace only")
        for af in ("AF_NETLINK", "AF_NFC"):
            self.assertTrue(allowed(af), f"{af}: phone-nfcd reaches the NFC subsystem through it")
        for af in NETWORK:
            self.assertFalse(allowed(af), f"{af}: phone-nfcd parses whatever tag is held to the phone and needs no network")

    # The helper's: phone-nfcd as every board runs it, phone-nfcnetlink
    # sending the subsystem's commands with CAP_NET_ADMIN for it.
    def nfcnetlink_reaches_it_for_nfcd(self, sku, unit):
        private, allowed = sandbox(unit)
        self.assertTrue(private, "phone-nfcd keeps its private network namespace: phone-nfcnetlink reaches the subsystem")
        self.assertEqual({af for af in named(unit) if allowed(af)}, {"AF_UNIX"},
                         "phone-nfcd parses whatever tag is held to the phone: AF_UNIX alone, to phone-nfcnetlink")
        for key in ("AmbientCapabilities", "CapabilityBoundingSet"):
            self.assertEqual(capabilities(key, unit), set(), f"phone-nfcd's {key}: phone-nfcnetlink holds CAP_NET_ADMIN")
        path = os.path.join(KARIO, *FW, HELPER)
        self.assertTrue(os.path.exists(path), f"kario enables {HELPER_SOCKET} but its phone-fw has no {HELPER}")
        helper = read(path)
        private, allowed = sandbox(helper)
        self.assertFalse(private, "the NFC subsystem is in the initial network namespace only")
        for af in ("AF_NETLINK", "AF_NFC"):
            self.assertTrue(allowed(af), f"{af}: phone-nfcnetlink reaches the NFC subsystem through it")
        for af in NETWORK:
            self.assertFalse(allowed(af), f"{af}: phone-nfcnetlink sends the NFC subsystem's commands and needs no network")
        for key in ("AmbientCapabilities", "CapabilityBoundingSet"):
            self.assertEqual(capabilities(key, helper), {"CAP_NET_ADMIN"},
                             f"phone-nfcnetlink's {key}: the subsystem asks CAP_NET_ADMIN of its commands, and nothing else")
        places = enabled(KARIO, sku).get(HELPER_SOCKET, [])
        self.assertTrue([ifs for ifs in places if all(holds for _, holds in ifs)],
                        f"kario's phone-sku does not enable {HELPER_SOCKET} for {sku}: {places}")
        for ifs in places:
            self.assertTrue([c for c, _ in ifs if NFC_NETLINK_IF.fullmatch(c)],
                            f"{HELPER_SOCKET} enabled outside phone-sku's if on PHONE_SKU_NFC_NETLINK: {ifs or 'every image'}")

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

    # A family no unit names stands for every other one.
    def test_named(self):
        for text, allowed in (("[Service]\nRestrictAddressFamilies=AF_UNIX\n", {"AF_UNIX"}),
                              ("[Service]\nRestrictAddressFamilies=AF_UNIX AF_BLUETOOTH\n", {"AF_UNIX", "AF_BLUETOOTH"}),
                              ("[Service]\nRestrictAddressFamilies=~AF_INET\n", {"AF_NAMED_NOWHERE"}),
                              ("[Service]\nPrivateNetwork=yes\n", {"AF_NAMED_NOWHERE"})):
            with self.subTest(unit=text):
                _, got = sandbox(text)
                self.assertEqual({af for af in named(text) if got(af)}, allowed)

    # systemd.exec(5)'s rules for a capability set over a unit and its drop-ins.
    def test_capabilities(self):
        every, bounding, ambient = set(CAPABILITIES), "CapabilityBoundingSet", "AmbientCapabilities"
        for units, key, want in (
            (["[Service]\nUser=phone-nfcd\n"], bounding, every),
            (["[Service]\nUser=phone-nfcd\n"], ambient, set()),
            (["[Service]\nCapabilityBoundingSet=\n"], bounding, set()),
            (["[Service]\nCapabilityBoundingSet=~CAP_SYS_ADMIN\n"], bounding, every - {"CAP_SYS_ADMIN"}),
            (["[Service]\nCapabilityBoundingSet=\n", "[Service]\nCapabilityBoundingSet=CAP_NET_ADMIN\n"], bounding, {"CAP_NET_ADMIN"}),
            (["[Service]\nCapabilityBoundingSet=CAP_NET_ADMIN CAP_NET_RAW\n",
              "[Service]\nCapabilityBoundingSet=~CAP_NET_RAW CAP_SYS_ADMIN\n"], bounding, {"CAP_NET_ADMIN"}),
            (["[Service]\nCapabilityBoundingSet=CAP_SYS_ADMIN\n",
              "[Service]\nCapabilityBoundingSet=\nCapabilityBoundingSet=cap_net_admin\n"], bounding, {"CAP_NET_ADMIN"}),
            (["[Service]\nCapabilityBoundingSet=\n", "[Service]\nCapabilityBoundingSet=~CAP_SYS_ADMIN\n"], bounding, set()),
            (["[Service]\nAmbientCapabilities=CAP_NET_ADMIN\n", "[Service]\nAmbientCapabilities=\n"], ambient, set()),
            (["[Service]\nAmbientCapabilities=CAP_NET_ADMIN\n", "[Install]\nAmbientCapabilities=CAP_SYS_ADMIN\n"],
             ambient, {"CAP_NET_ADMIN"}),
        ):
            with self.subTest(units=units, key=key):
                self.assertEqual(capabilities(key, *units), want)


if __name__ == "__main__":
    paths = [a for a in sys.argv[1:] if not a.startswith("-")]
    KARIO, DEFCONFIG = (paths + [None, None])[:2]
    unittest.main(argv=[a for a in sys.argv if a not in paths])
