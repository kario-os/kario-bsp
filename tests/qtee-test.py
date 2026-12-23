#!/usr/bin/env python3
"""Test QTEE's pieces for the QCM6490 phones (meta-kario-qcm6490: the
kernel's qcomtee, meta-qcom's minkipc as recipes-security/minkipc's append
takes it, qtee-smoke), without building them or a phone.

Checked: the fragment builds TEE in and qcomtee as a module with QTEE's
shared memory bridge, none of it held built in for the initramfs; the
machine installs qtee_supplicant, and not minkipc's TAs, its test programs,
its RPMB provisioning tool, mount-tee-partition or qtee-smoke; the append
takes the TAs out, gives rpmb_client and the test programs packages of
their own and starts qtee_supplicant from /dev/tee0 alone (its udev rule,
which replaces minkipc's by name, names no RPMB device), not from
multi-user.target; the drop-in orders it before phone-keystored, pulls in
sfs_config, never gives up and has kario's -200 for the OOM killer.
qtee_supplicant runs as a system user and group of its own (the useradd
class), whose group exactly the RPMB nodes minkipc 1.2.10's listener opens
on UFS have (a second rule file, which starts nothing), with CAP_SYS_RAWIO
alone, in a sandbox that leaves QTEE's directories (the user's,
sfsconfig.service's too) and those devices, after udev settled. /dev/tee0
is a system group's for QTEE's clients, qteeclnt (the same class), which
qtee_supplicant joins and sfs_config does not. qtee-smoke, built with the
host's C compiler against a fake MinkTEEC (tests/qtee), pings the PKCS#11
TA as OP-TEE's TA checks it, tidies up and says how far it got at each
failure. With a kario checkout: phone-keystored's unit has that name and a
user of its own; no unit or drop-in of either tree puts anyone but
qtee_supplicant and sfs_config in the RPMB nodes' group, or anyone but
qtee_supplicant in QTEE's clients' (Kario has no QTEE TA, so keystored
opens no TEE on these phones), and these layers have no drop-in for
keystored; kario's QCM6490 kas file pins the meta-qcom whose minkipc the
append was written against. Fails on 32cfabb (no QTEE); the user, its
group and the sandbox on 6f1413f (qtee_supplicant as root); the RPMB nodes
and devices on b86290f (eMMC's too); QTEE's clients' group on b7cf0b2
(/dev/tee0 the supplicant's group's).

    qtee-test.py [kario checkout]
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
LAYER = os.path.join(ROOT, "meta-kario-qcm6490")
LAYERS = sorted(os.path.join(ROOT, n) for n in os.listdir(ROOT) if n.startswith("meta-"))
MACHINE = os.path.join(LAYER, "conf", "machine", "kario-qcm6490.conf")
FRAGMENT = os.path.join(LAYER, "recipes-kernel", "linux", "files", "phone-qcm6490.cfg")
MINKIPC = os.path.join(LAYER, "recipes-security", "minkipc")
APPEND = os.path.join(MINKIPC, "minkipc_%.bbappend")
DROP_IN = os.path.join(MINKIPC, "files", "qteesupplicant.service.d", "10-kario.conf")
SFS_DROP_IN = os.path.join(MINKIPC, "files", "sfsconfig.service.d", "10-kario.conf")
RULES = os.path.join(MINKIPC, "files", "99-qcomtee-udev.rules")
RPMB_RULES = os.path.join(MINKIPC, "files", "99-qcomtee-rpmb.rules")
SMOKE = os.path.join(LAYER, "recipes-security", "qtee-smoke")
FAKE = os.path.join(HERE, "qtee")
KARIO = os.path.abspath(sys.argv.pop(1)) if __name__ == "__main__" and len(sys.argv) > 1 else None
# The meta-qcom whose minkipc_1.2.10.bb (minkipc d60a85d) the append was
# written against: its packages, unit, udev rule and TA directory.
META_QCOM = "c791f2b7d050745ad83077e40a362c9b6c15fade"
# qtee_supplicant's user and its group, the RPMB nodes'.
USER = "qteesupplicant"
# QTEE's clients' group, /dev/tee0's: qtee_supplicant's, and
# phone-keystored's the day Kario has a QTEE TA.
CLIENTS = "qteeclnt"
KEYSTORED = "phone-keystored"
NO_QTEE_TA = (f"Kario has no QTEE TA, so {KEYSTORED} opens no TEE on the QCM6490 (keystore.SelectBackend: "
              f"\"no Kario TA\"); the day it has one, {KEYSTORED}.service.d/qtee.conf with "
              f"SupplementaryGroups={CLIENTS} comes with it, and kario's tools/svcaccess.py's /dev/tee0 row's "
              "needs names that TA")
# The nodes minkipc 1.2.10's RPMB listener opens on UFS, by subsystem:
# rpmb_ufs.c the UFS host's (queries) and the UFS RPMB unit's; not
# rpmb_emmc.c eMMC's, the module having no eMMC.
RPMB_NODES = {("bsg", "ufs-bsg0"), ("bsg", "0:0:0:49476")}
# Where its fs and gpfs listeners put QTEE's files (its PERSIST_PATH,
# DATA_PATH, and PERSIST_MOUNT_PATH, where they take the old /var/persist).
QTEE_FILES = ("/var/lib/tee/qtee_supplicant/", "/var/lib/qtee_supplicant/vendor/tzstorage/", "/var/lib/tee/")
# kario's places for services (docs/17 §5.6), as tests/oom-test.py.
PLACES = ("-900", "-200", "500")
PING_TYPES = 0x607


def read(*p):
    with open(os.path.join(*p), encoding="utf-8") as f:
        return f.read()


def code(text):
    """The text without comments, continuation lines joined."""
    return re.sub(r"\\\n", " ", "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#")))


def assigned(text, key):
    """The values bitbake assigns key in the text, each with its operator."""
    return re.findall(rf'^{re.escape(key)}\s*(\?\?=|\?=|\+=|:=|=)\s*"([^"]*)"', code(text), re.M)


def value(text, key):
    return " ".join(v for _, v in assigned(text, key)).split()


def directives(text, key):
    return [v.strip() for v in re.findall(rf"^{key}=(.*)$", text, re.M)]


def rules(path):
    """Each rule of a udev rules file as its (key, operator, value)s."""
    return [re.findall(r'([A-Z_]+(?:\{\w+\})?)\s*(==|!=|\+=|-=|:=|=)\s*"([^"]*)"', l)
            for l in code(read(path)).splitlines() if l.strip()]


def fragment(path):
    return dict(re.findall(r"^(CONFIG_\w+)=(\S+)$", read(path), re.M))


def joined(group, *tops):
    """The units and drop-ins under tops that put their service in group
    (Group=, SupplementaryGroups=), whatever name a recipe installs them
    by."""
    return sorted(os.path.join(d, n) for top in tops for d, _, ns in os.walk(top) for n in ns
                  if n.endswith((".service", ".conf"))
                  and any(group in v.split() for k in ("Group", "SupplementaryGroups")
                          for v in directives(code(read(d, n)), k)))


def members(group, *tops):
    """The recipes under tops whose useradd or groupmems parameters put a
    user in group (--gid, --groups), the group's own user aside."""
    out = set()
    for top in tops:
        for d, _, ns in os.walk(top):
            for n in ns:
                if not n.endswith((".bb", ".bbappend", ".inc", ".bbclass")):
                    continue
                for kind, params in re.findall(r'^(USERADD|GROUPMEMS)_PARAM\S*?\s*(?:\?\?|[?+:.])?=\s*"([^"]*)"',
                                               code(read(d, n)), re.M):
                    for words in (p.split() for p in params.split(";")):
                        named = words if kind == "GROUPMEMS" else words[:-1]
                        if any(group in re.split(r"[,=]", w) for w in named):
                            out.add(os.path.join(d, n))
    return sorted(out)


class Kernel(unittest.TestCase):
    def test_qcomtee_a_module_with_the_bridge(self):
        have = fragment(FRAGMENT)
        self.assertEqual(have.get("CONFIG_TEE"), "y")
        self.assertEqual(have.get("CONFIG_QCOMTEE"), "m")
        self.assertEqual(have.get("CONFIG_QCOM_TZMEM_MODE_SHMBRIDGE"), "y")
        self.assertNotIn("CONFIG_QCOM_TZMEM_MODE_GENERIC", have)

    def test_nothing_of_it_for_the_initramfs(self):
        kconfig = value(read(MACHINE), "PHONE_KERNEL_KCONFIG")
        self.assertEqual([o for o in kconfig if re.match(r"CONFIG_(TEE|QCOMTEE|QCOM_TZMEM)", o)], [])


class Machine(unittest.TestCase):
    def test_the_supplicant_and_nothing_else(self):
        rdepends = value(read(MACHINE), "MACHINE_ESSENTIAL_EXTRA_RDEPENDS")
        self.assertIn("minkipc-qteesupplicant", rdepends)
        for p in ("minkipc-ta", "minkipc-rpmb", "minkipc-tests", "mount-tee-partition", "qtee-smoke"):
            self.assertNotIn(p, rdepends)

    def test_qtee_smoke_in_no_image(self):
        for d, _, names in os.walk(LAYER):
            if d.startswith(SMOKE):
                continue
            for n in names:
                self.assertNotIn("qtee-smoke", code(read(d, n)), os.path.join(d, n))


class Append(unittest.TestCase):
    def setUp(self):
        self.text = read(APPEND)
        self.install = re.search(r"^do_install:append\(\) \{\n(.*?)^\}", self.text, re.M | re.S).group(1)

    def test_its_files_are_fetched_and_installed(self):
        fetched = re.findall(r"file://(\S+)", " ".join(value(self.text, "SRC_URI")))
        have = sorted(os.path.relpath(os.path.join(d, n), os.path.join(MINKIPC, "files"))
                      for d, _, ns in os.walk(os.path.join(MINKIPC, "files")) for n in ns)
        self.assertEqual(sorted(fetched), have)
        self.assertEqual(value(self.text, "FILESEXTRAPATHS:prepend"), ["${THISDIR}/files:"])
        files = value(self.text, "FILES:${PN}-qteesupplicant")
        for rel in have:
            with self.subTest(rel):
                unit = os.path.dirname(rel)
                if unit:
                    self.assertIn(f"${{UNPACKDIR}}/{rel} ${{D}}${{systemd_system_unitdir}}/{unit}/", self.install)
                    self.assertIn(f"${{systemd_system_unitdir}}/{unit}", files)
                    continue
                # Where meta-qcom's recipe has minkipc install its rule
                # (-DUDEV_DIR=${nonarch_libdir}/udev/rules.d); its own name
                # is in that package already.
                self.assertIn(f"${{UNPACKDIR}}/{rel} ${{D}}${{nonarch_libdir}}/udev/rules.d/", self.install)
                if rel != os.path.basename(RULES):
                    self.assertIn(f"${{nonarch_libdir}}/udev/rules.d/{rel}", files)
        self.assertIn("99-qcomtee-udev.rules", have)

    def test_a_user_and_group_of_its_own(self):
        inherits = " ".join(re.findall(r"^inherit\s+(.*)$", code(self.text), re.M)).split()
        self.assertIn("useradd", inherits)
        self.assertEqual(value(self.text, "USERADD_PACKAGES"), ["${PN}-qteesupplicant"])
        param = value(self.text, "USERADD_PARAM:${PN}-qteesupplicant")
        self.assertEqual(param[-1:], [USER])
        for flag in ("--system", "--user-group", "--no-create-home"):
            self.assertIn(flag, param)
        self.assertEqual(param[param.index("--shell") + 1], "/bin/false")
        # --user-group makes the group; the units say which others it joins.
        self.assertNotIn("--groups", param)

    def test_a_group_for_qtees_clients(self):
        # In the package whose rule gives it /dev/tee0. Numbered by useradd,
        # as the user: a device node is all it owns.
        got = assigned(self.text, "GROUPADD_PARAM:${PN}-qteesupplicant")
        self.assertEqual([op for op, _ in got], ["="], got)
        param = got[0][1].split()
        self.assertEqual(param[-1:], [CLIENTS])
        self.assertIn("--system", param)
        self.assertNotIn(";", got[0][1])

    def test_no_ta_and_no_partition_formatted(self):
        self.assertRegex(self.install, r"(?m)^\s*rm -rf \$\{D\}\$\{nonarch_base_libdir\}/qtee-tas/\*$")
        self.assertEqual(value(self.text, "RDEPENDS:${PN}:remove"), ["${PN}-ta"])
        self.assertEqual(value(self.text, "RRECOMMENDS:${PN}-qteesupplicant:remove"), ["mount-tee-partition"])
        files = value(self.text, "FILES:${PN}-qteesupplicant")
        self.assertIn("${nonarch_base_libdir}/qtee-tas", files)
        self.assertIn("${systemd_system_unitdir}/qteesupplicant.service.d", files)

    def test_rpmb_client_and_the_tests_apart(self):
        self.assertEqual(assigned(self.text, "PACKAGE_BEFORE_PN"), [("+=", "${PN}-rpmb ${PN}-tests")])
        self.assertEqual(value(self.text, "FILES:${PN}-rpmb"), ["${bindir}/rpmb_client"])
        self.assertEqual(value(self.text, "FILES:${PN}-tests"), ["${bindir}"])

    def test_started_by_dev_tee0_alone(self):
        self.assertEqual(value(self.text, "SYSTEMD_AUTO_ENABLE:${PN}-qteesupplicant"), ["disable"])
        rules = [l for l in code(read(RULES)).splitlines() if l.strip()]
        self.assertEqual(len(rules), 1, rules)
        self.assertRegex(rules[0], r'^SUBSYSTEM=="tee", KERNEL=="tee\[0-9\]\*", ')
        self.assertIn('TAG+="systemd"', rules[0])
        self.assertIn('ENV{SYSTEMD_WANTS}+="qteesupplicant.service"', rules[0])
        self.assertNotRegex(rules[0], r"(?i)bsg|rpmb|mmc")

    def test_dev_tee0_qtees_clients(self):
        (rule,) = rules(RULES)
        self.assertIn(("GROUP", "=", CLIENTS), rule)
        self.assertIn(("MODE", "=", "0660"), rule)
        self.assertEqual([k for k, _, _ in rule if k in ("OWNER", "GROUP", "MODE")], ["GROUP", "MODE"])
        # Not the RPMB nodes' group: a client in it would open them too.
        self.assertNotIn(CLIENTS, {v for r in rules(RPMB_RULES) for k, _, v in r if k == "GROUP"})

    def test_the_rpmb_nodes_its_groups_and_nothing_started(self):
        nodes = set()
        for rule in rules(RPMB_RULES):
            got = {(k, op): v for k, op, v in rule}
            self.assertEqual(len(got), len(rule), rule)
            with self.subTest(rule):
                self.assertEqual(got.pop(("GROUP", "=")), USER)
                self.assertEqual(got.pop(("MODE", "=")), "0660")
                nodes.add((got.pop(("SUBSYSTEM", "==")), got.pop(("KERNEL", "=="))))
                # No owner, no tag, no unit: 99-qcomtee-udev.rules alone
                # starts qtee_supplicant.
                self.assertEqual(got, {})
        self.assertEqual(nodes, RPMB_NODES)


class DropIn(unittest.TestCase):
    def test_before_phone_keystored(self):
        text = read(DROP_IN)
        self.assertEqual(directives(text, "Before"), ["phone-keystored.service"])
        self.assertEqual(directives(text, "Wants"), ["sfsconfig.service"])
        self.assertEqual(directives(text, "ExecStart"), [])

    def test_never_given_up_and_placed(self):
        text = read(DROP_IN)
        self.assertEqual(directives(text, "StartLimitIntervalSec")[-1:], ["0"])
        self.assertEqual(directives(text, "OOMScoreAdjust")[-1:], ["-200"])
        self.assertIn("-200", PLACES)
        self.assertEqual(directives(text, "RestartMaxDelaySec")[-1:], ["60"])

    def test_its_own_user_with_cap_sys_rawio_alone(self):
        text = read(DROP_IN)
        self.assertEqual(directives(text, "User"), [USER])
        self.assertEqual(directives(text, "Group"), [USER])
        self.assertEqual(directives(text, "DynamicUser"), [])
        self.assertEqual(directives(text, "AmbientCapabilities"), ["CAP_SYS_RAWIO"])
        self.assertEqual(directives(text, "CapabilityBoundingSet"), ["CAP_SYS_RAWIO"])
        # Each would take CAP_SYS_RAWIO from the RPMB listener on UFS.
        self.assertEqual(directives(text, "PrivateDevices"), [])
        self.assertEqual(directives(text, "PrivateUsers"), [])

    def test_sandboxed(self):
        text = read(DROP_IN)
        for key, want in (("ProtectSystem", "strict"), ("ProtectHome", "yes"), ("PrivateTmp", "yes"),
                          ("UMask", "0077"), ("DevicePolicy", "closed"), ("PrivateNetwork", "yes"),
                          ("RestrictAddressFamilies", "AF_UNIX"), ("NoNewPrivileges", "yes"),
                          ("ProtectClock", "yes"), ("ProtectKernelTunables", "yes"),
                          ("ProtectKernelModules", "yes"), ("ProtectKernelLogs", "yes"),
                          ("ProtectControlGroups", "yes"), ("ProtectHostname", "yes"),
                          ("ProtectProc", "invisible"), ("RestrictNamespaces", "yes"),
                          ("RestrictRealtime", "yes"), ("RestrictSUIDSGID", "yes"),
                          ("LockPersonality", "yes"), ("MemoryDenyWriteExecute", "yes"),
                          ("SystemCallArchitectures", "native"), ("SystemCallFilter", "@system-service"),
                          ("SystemCallErrorNumber", "EPERM")):
            with self.subTest(key):
                self.assertEqual(directives(text, key), [want])
        # /dev/tee0 and the RPMB nodes' majors (/proc/devices), no other:
        # not eMMC's RPMB (char-rpmb).
        self.assertEqual(sorted(directives(text, "DeviceAllow")), ["char-bsg rw", "char-tee rw"])
        self.assertEqual(directives(text, "InaccessiblePaths"), ["-/var/lib/phone -/run/phone"])
        # Writable: QTEE's directories, nothing else.
        self.assertEqual(directives(text, "ReadWritePaths"), [])
        (state,) = directives(text, "StateDirectory")
        for path in QTEE_FILES:
            self.assertTrue(any(path.startswith(f"/var/lib/{d}/") for d in state.split()), path)
        self.assertEqual(directives(text, "ProcSubset"), [], "the fs listener reads /proc/mounts")

    def test_after_udev_gave_the_nodes_its_group(self):
        self.assertEqual(directives(read(DROP_IN), "ExecStartPre"), ["-udevadm settle --timeout=5"])

    def test_one_of_qtees_clients(self):
        # It opens /dev/tee0 too (libminkadaptor's supplicant, DEV_TEE).
        self.assertEqual(directives(read(DROP_IN), "SupplementaryGroups"), [CLIENTS])

    def test_sfs_config_as_its_user(self):
        text = read(SFS_DROP_IN)
        self.assertEqual(directives(text, "User"), [USER])
        self.assertEqual(directives(text, "Group"), [USER])
        # sfs_config only makes QTEE's directories: no TEE.
        self.assertEqual(directives(text, "SupplementaryGroups"), [])
        self.assertEqual(directives(text, "StateDirectory"), directives(read(DROP_IN), "StateDirectory"))
        self.assertEqual(directives(text, "ExecStart"), [])


class Smoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="qtee-test-")
        cls.tool = os.path.join(cls.tmp, "qtee-smoke")
        cc = os.environ.get("CC", "cc")
        subprocess.run([cc, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-I", FAKE, "-o", cls.tool,
                        os.path.join(SMOKE, "files", "qtee-smoke.c"), os.path.join(FAKE, "fake-teec.c")], check=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def run_smoke(self, fake, *args):
        log = os.path.join(self.tmp, f"{fake}.log")
        if os.path.exists(log):
            os.remove(log)
        env = dict(os.environ, QTEE_FAKE=fake, QTEE_FAKE_LOG=log)
        r = subprocess.run([self.tool, *args], env=env, capture_output=True, text=True, timeout=30)
        calls = read(log).splitlines() if os.path.exists(log) else []
        return r.returncode, r.stdout + r.stderr, calls

    def test_the_ta_answers(self):
        rc, out, calls = self.run_smoke("none")
        self.assertEqual(rc, 0, out)
        self.assertIn("the PKCS#11 TA 0.1.0 answers", out)
        self.assertEqual(calls, ["init -", "open pkcs11 login=0 data=0 op=0",
                                 f"invoke 0 types=0x{PING_TYPES:x} ctrl=4:0 out=12 started=0", "close 1", "finalize 1"])

    def test_how_far_it_got(self):
        for fake, status, said, last in (
                ("nocontext", 3, "no context: MinkTEEC reached no QTEE (0xffff000e", "init -"),
                ("nota", 4, "0xffff0008 from QTEE (not found: /lib/qtee-tas", "finalize 1"),
                ("refused", 4, "no session with the PKCS#11 TA: 0xffff0001 from QTEE\n", "finalize 1"),
                ("dead", 5, "ping failed: 0xffff3024 from the TA", "finalize 1"),
                ("badrc", 5, "refused the ping: return code 0x00000007 (4 bytes)", "finalize 1"),
                ("short", 5, "version is 8 bytes, not 12", "finalize 1")):
            with self.subTest(fake):
                rc, out, calls = self.run_smoke(fake)
                self.assertEqual(rc, status, out)
                self.assertIn(said, out)
                self.assertEqual(calls[-1:], [last])
                self.assertEqual(sum(c.startswith("close") for c in calls), int(status == 5))

    def test_usage(self):
        rc, out, calls = self.run_smoke("none", "--frob")
        self.assertEqual(rc, 2)
        self.assertIn("usage", out)
        self.assertEqual(calls, [])

    def test_the_recipe(self):
        text = read(SMOKE, "qtee-smoke_0.1.bb")
        self.assertEqual(value(text, "DEPENDS"), ["minkipc"])
        self.assertRegex(code(text), r"qtee-smoke\.c -lminkteec\n")
        self.assertEqual(value(text, "RDEPENDS:${PN}"), ["minkipc-qteesupplicant"])
        self.assertEqual(value(text, "LICENSE"), ["Apache-2.0"])


@unittest.skipUnless(KARIO, "no kario checkout")
class Kario(unittest.TestCase):
    def test_phone_keystored_by_that_name(self):
        units = [n for _, _, ns in os.walk(os.path.join(KARIO, "yocto", "meta-phone")) for n in ns]
        self.assertIn("phone-keystored.service", units)

    def test_phone_keystored_a_user_of_its_own(self):
        (unit,) = [os.path.join(d, n) for d, _, ns in os.walk(os.path.join(KARIO, "yocto", "meta-phone"))
                   for n in ns if n == f"{KEYSTORED}.service"]
        text = code(read(unit))
        why = f"{KEYSTORED}'s user changed: check that {CLIENTS} still serves it on /dev/tee0"
        self.assertEqual(directives(text, "User")[-1:], [KEYSTORED], why)
        self.assertEqual(directives(text, "DynamicUser"), [], why)

    def test_phone_keystored_not_in_the_rpmb_nodes_group(self):
        tops = (os.path.join(KARIO, "yocto"), *LAYERS)
        why = f"{USER} is the RPMB nodes' group: QTEE's clients have /dev/tee0's, {CLIENTS}"
        self.assertEqual(joined(USER, *tops), sorted([DROP_IN, SFS_DROP_IN]), why)
        self.assertEqual(members(USER, *tops), [], why)

    def test_qtees_clients_the_supplicant_alone(self):
        tops = (os.path.join(KARIO, "yocto"), *LAYERS)
        self.assertEqual(joined(CLIENTS, *tops), [DROP_IN], NO_QTEE_TA)
        self.assertEqual(members(CLIENTS, *tops), [], NO_QTEE_TA)
        drop_ins = [os.path.join(d, n) for top in LAYERS for d, ds, ns in os.walk(top) for n in ds + ns
                    if f"{KEYSTORED}.service.d" in n
                    or (n.endswith((".bb", ".bbappend", ".inc")) and f"{KEYSTORED}.service.d" in code(read(d, n)))]
        self.assertEqual(drop_ins, [], NO_QTEE_TA)

    def test_the_meta_qcom_it_was_written_against(self):
        kas = read(KARIO, "yocto", "kas", "phone-qcm6490.yml")
        block = re.search(r"^  meta-qcom:\n((?:    .*\n)+)", kas, re.M).group(1)
        self.assertIn(f"commit: {META_QCOM}", block,
                      "meta-qcom moved: check minkipc's packages, unit, udev rule and TAs against the append, "
                      "then META_QCOM")
        self.assertIn("yocto/kas/phone-qemuarm64.yml", kas)
        # minkipc is in meta-qcom's dynamic layer for meta-oe.
        self.assertRegex(read(KARIO, "yocto", "kas", "phone-qemuarm64.yml"), r"(?m)^\s+meta-oe:$")


if __name__ == "__main__":
    unittest.main()
