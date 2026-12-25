#!/usr/bin/env python3
"""Test the QCM6490 candybars' NFC without a kernel tree or a phone: NXP's
SN220 as kario's phone-nfcd opens it, a raw NCI device (/dev/nxp-nci), and
its eSE's SPI device (/dev/p73), from NXP's out-of-tree drivers
(meta-kario-qcm6490's nxpnfc) and the candybars' tree (the kernel's patch
0006).

Checked: the recipe fetches NXP's two repositories over https at one
release tag, each pinned by its commit, under the GPL with its licence's
and headers' checksums, builds both drivers and signs them (phone-module)
for the machine alone, and applies every patch beside it, each a mail
naming its status; the patches make the I2C device the parent of
/dev/nxp-nci (phone-nfcd enables the controller's wake-up while NFC is on,
through /sys/dev/char/<major>:<minor>/device/power/wakeup), drop the exit path's
second unlock, and let the eSE probe without the interrupt and reset GPIOs
the SN220's design does without; the machine installs them; the kernel's
append applies 0006 after the other tree patches but 0023 (a ramoops region,
qcm6490-ramoops-test.py). With 0001, 0005, 0006 and 0023 as patch(1)
applies them: the candybars' tree has the controller on i2c9 at
0x28, its interrupt (level high, a wake-up source) and VEN on GPIOs 89 and
92, no download request pin, pin states for 89, 91 and 92, and an alias
making it 9-0028, the name its eSE's nxp,nfcc gives; the eSE on spi10 in
mode 0; the GPIOs free in the carriers' tree, TZ's and the QUP's; the
flip's tree has neither. Mainline's PN7150 driver is gone from the QCM6490
fragment; nothing of this is in the 6T's layers. Given a kario checkout:
the board's nfc is /dev/nxp-nci, its NFC part on those buses with those
GPIOs and its wiring clear of them, phone-nfcd runs as its own user
without a device policy, on each of the machine's SKUs as the shared unit
has it (no drop-in of kario's phone-sku, no phone-nfcnetlink.socket,
which is the 6T's), kario's udev rule gives it the node and the I2C
device's power/wakeup, which it writes (that the 6T's kas files do not
take the layer, qcm6490-q6voice-test.py checks). The build, the modules'
signatures and aliases and the dtb are checked on a build host. Fails on
4150e74 (no nxpnfc).

    qcm6490-nfc-test.py [kario checkout]
"""
import glob
import importlib.util
import os
import re
import subprocess
import sys
import tempfile
import tomllib
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOP = os.path.dirname(HERE)
LAYER = os.path.join(TOP, "meta-kario-qcm6490")
MACHINE = os.path.join(LAYER, "conf", "machine", "kario-qcm6490.conf")
KERNEL = os.path.join(LAYER, "recipes-kernel", "linux")
NXPNFC = os.path.join(LAYER, "recipes-kernel", "nxpnfc")
RECIPE = os.path.join(NXPNFC, "nxpnfc_17.07.00.bb")
FAJITA_CFG = os.path.join(TOP, "meta-kario-sdm845", "recipes-kernel", "linux", "files", "phone-fajita.cfg")
TREES, VOICE_DT, NFC_DT, RAMOOPS_DT = (
    "0001-arm64-dts-qcom-Add-Kario-s-QCM6490-reference-phones.patch",
    "0005-arm64-dts-qcom-qcm6490-kario-Add-the-ADSP-s-voice-se.patch",
    "0006-arm64-dts-qcom-qcm6490-kario-ref-Add-the-NFC-control.patch",
    "0023-arm64-dts-qcom-qcm6490-kario-Reserve-a-ramoops-region.patch",
)
NODE, LOCK, ESE = (
    "0001-nfc-Create-dev-nxp-nci-under-the-I2C-device.patch",
    "0002-nfc-Unlock-dev_ref_mutex-only-where-it-is-held.patch",
    "0003-ese-Probe-without-an-interrupt-or-reset-GPIO.patch",
)
DTS = "arch/arm64/boot/dts/qcom/"
DTSI, REF, FLIP = DTS + "qcm6490-kario.dtsi", DTS + "qcm6490-kario-ref.dts", DTS + "qcm6490-kario-flip.dts"
KARIO = (os.path.abspath(sys.argv.pop(1))
         if __name__ == "__main__" and len(sys.argv) > 1 and not sys.argv[1].startswith("-") else None)

REPOS = {"nfc": "github.com/NXPNFCProject/NXPNFC_I2CDriver.git", "ese": "github.com/NXPNFCProject/NXPESE_SPIDriver.git"}
# The controller's pins: the interrupt, VEN, CLKREQ (kario's board).
IRQ, VEN, CLKREQ = 89, 92, 91
# What the carriers' tree keeps from Linux: TZ's GPIOs (gpio-reserved-ranges
# <32 2>, <48 4>), i2c9's QUP pins (36, 37) and spi10's (40 to 43).
TAKEN = {32, 33, 48, 49, 50, 51, 36, 37, 40, 41, 42, 43}


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_")[:-3], os.path.join(HERE, name))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


carrier = load("qcm6490-carrier-dt-test.py")
bb, var, code, blocks, named_blocks = carrier.bb, carrier.var, carrier.code, carrier.blocks, carrier.named_blocks
sixt = load("nfc-test.py")


def read(*p):
    with open(os.path.join(*p), encoding="utf-8") as f:
        return f.read()


def diffs(text):
    """A patch's files, path: its diff."""
    return {d.split("\n", 1)[0].split(" b/", 1)[1]: d for d in re.split(r"(?m)^diff --git ", text)[1:]}


def hunks(diff):
    """A file's hunks: (header, body)."""
    parts = re.split(r"(?m)^(@@ -\d+(?:,\d+)? \+\d+(?:,\d+)? @@.*)$", diff)[1:]
    return list(zip(parts[::2], parts[1::2]))


def side(diff, mark):
    """The hunks' text before ("-") or after ("+") the change, hunk by hunk."""
    keep = (" ", mark)
    return ["".join(l[1:] + "\n" for l in body.strip("\n").split("\n") if l.startswith(keep)) for _, body in hunks(diff)]


def recipe():
    return read(RECIPE)


def src_uri():
    return var(recipe(), "SRC_URI").split()


def trees():
    """The carriers' tree files after 0001, 0005, 0006 and 0023, as patch(1)
    applies them (kernel-yocto's git am takes the same mails): {"before":
    after 0005, "after": after 0006 and 0023, the tree without a machine
    switch on}, each path: text."""
    out = {}
    with tempfile.TemporaryDirectory() as tmp:
        for path in (DTSI, REF, FLIP):
            os.makedirs(os.path.dirname(os.path.join(tmp, path)), exist_ok=True)
            with open(os.path.join(tmp, path), "w", encoding="utf-8") as f:
                f.write(carrier.added(path))
        for stage, ps in (("before", [VOICE_DT]), ("after", [NFC_DT, RAMOOPS_DT])):
            for p in ps:
                with open(os.path.join(KERNEL, "files", p)) as f:
                    subprocess.run(["patch", "-p1", "--quiet", "--forward", "--no-backup-if-mismatch", "-d", tmp],
                                   stdin=f, check=True)
            out[stage] = {path: read(tmp, path) for path in (DTSI, REF, FLIP)}
    return out


TREE = None


def tree(stage="after"):
    global TREE
    if TREE is None:
        TREE = trees()
    return TREE[stage]


def inside(dts, label):
    """The bodies of a label's blocks, stripped so that their first node is
    found too."""
    return "".join(blocks(dts, label)).strip()


def nfc_node(dts):
    found = [body for head, body in named_blocks(inside(dts, "&i2c9"), r"\w+: nfc@\w+") if head == "nfc: nfc@28"]
    return found[0] if len(found) == 1 else None


def ese_node(dts):
    found = blocks(inside(dts, "&spi10"), r"ese@0")
    return found[0] if len(found) == 1 else None


def pin_states(dts):
    """The tree's TLMM pin states, label: (pins, the body)."""
    out = {}
    for head, body in named_blocks(inside(dts, "&tlmm"), r"\w+: [\w-]+-state"):
        out[head.split(":")[0]] = (re.search(r'pins = "([^"]+)";', body).group(1), body)
    return out


class Mails(unittest.TestCase):
    """Every patch the recipe and the append apply: a mail git am and
    quilt take, its hunks adding up, naming its status."""

    def check(self, path, subject):
        text = read(path)
        self.assertRegex(text, r"\AFrom [0-9a-f]{40} Mon Sep 17 00:00:00 2001\n"
                               r"From: The Kario Authors <dev@kario\.invalid>\nDate: .+\nSubject: \[PATCH[ \d/]*\] ")
        self.assertIn(subject, " ".join(text.split("\n---\n", 1)[0].split()))
        self.assertRegex(text, r"(?m)^Upstream-Status: (Pending|Inappropriate \[.+\])$")
        self.assertNotRegex(text, r"[\u4e00-\u9fff]")
        for f, d in diffs(text).items():
            self.assertTrue(hunks(d), f)
            for head, body in hunks(d):
                old, new = (int(n or 1) for n in re.match(r"@@ -\d+,?(\d*) \+\d+,?(\d*)", head).groups())
                lines = body.strip("\n").split("\n")
                self.assertEqual(sum(l.startswith((" ", "-")) for l in lines), old, f"{path} {f} {head}")
                self.assertEqual(sum(l.startswith((" ", "+")) for l in lines), new, f"{path} {f} {head}")

    def test_the_drivers_patches(self):
        for p, subject in ((NODE, "nfc: Create /dev/nxp-nci under the I2C device"),
                           (LOCK, "nfc: Unlock dev_ref_mutex only where it is held"),
                           (ESE, "ese: Probe without an interrupt or reset GPIO")):
            with self.subTest(patch=p):
                self.check(os.path.join(NXPNFC, "files", p), subject)

    def test_the_trees_patch(self):
        self.check(os.path.join(KERNEL, "files", NFC_DT),
                   "arm64: dts: qcom: qcm6490-kario-ref: Add the NFC controller and its eSE")
        self.assertEqual(set(diffs(read(KERNEL, "files", NFC_DT))), {REF, DTSI})


class Recipe(unittest.TestCase):
    def test_nxps_tag_pinned_over_https(self):
        r = bb(recipe())
        tag = var(r, "NXP_TAG")
        self.assertRegex(tag, r"^NFC_AR_00_\w+_17\.07\.00_OpnSrc$")
        gits = {re.search(r";name=(\w+)", u).group(1): u for u in src_uri() if u.startswith("git://")}
        self.assertEqual(set(gits), set(REPOS))
        # The eSE's driver is its repository's ese directory, beside nfc/.
        dest = {"nfc": ("${BP}", None), "ese": ("${BP}/ese", "ese")}
        for name, repo in REPOS.items():
            with self.subTest(repo=name):
                u = gits[name]
                self.assertTrue(u.startswith(f"git://{repo};"), u)
                params = dict(p.split("=", 1) for p in u.split(";")[1:])
                self.assertEqual((params["protocol"], params["nobranch"], params["tag"]), ("https", "1", "${NXP_TAG}"))
                self.assertEqual((params["destsuffix"], params.get("subpath")), dest[name])
                self.assertRegex(var(r, f"SRCREV_{name}") or "", r"^[0-9a-f]{40}$")
        self.assertEqual(var(r, "S"), "${UNPACKDIR}/${BP}")
        self.assertNotIn("AUTOREV", r)
        self.assertNotRegex(" ".join(src_uri()), r"(?i)qcom|codeaurora|codelinaro")

    def test_the_gpl_with_its_checksums(self):
        r = bb(recipe())
        self.assertEqual(var(r, "LICENSE"), "GPL-2.0-or-later")
        files = dict(re.match(r"file://([^;]+)(?:;.*)?;md5=([0-9a-f]{32})$", e).groups()
                     for e in var(r, "LIC_FILES_CHKSUM").split())
        self.assertEqual(set(files), {"LICENSE.txt", "nfc/common.c", "ese/ese_spi.c"})

    def test_both_drivers_built_and_signed_for_the_machine(self):
        r = bb(recipe())
        inherits = " ".join(re.findall(r"(?m)^inherit (.+)$", r)).split()
        self.assertIn("phone-module", inherits)
        self.assertNotIn("module", inherits)
        self.assertEqual(var(r, "COMPATIBLE_MACHINE"), "kario-qcm6490")
        make = read(NXPNFC, "files", "Makefile")
        self.assertRegex(make, r"(?m)^OPTIONS := CONFIG_NXP_NFC_I2C=m CONFIG_NXP_ESE_P73=m$")
        for target in ("all", "modules_install"):
            self.assertRegex(make, rf"(?m)^{target}:\n\t\$\(MAKE\) -C \$\(KERNEL_SRC\) M=\$\(CURDIR\) \$\(OPTIONS\) ")
        kbuild = read(NXPNFC, "files", "Kbuild")
        self.assertRegex(kbuild, r"(?m)^obj-m \+= nfc/ ese/$")
        self.assertRegex(kbuild, r"(?m)^subdir-ccflags-y \+= -DCONFIG_NXP_NFC_I2C_MODULE$")

    def test_every_file_beside_it_is_fetched(self):
        uris = src_uri()
        files = sorted(os.listdir(os.path.join(NXPNFC, "files")))
        self.assertEqual(files, sorted([NODE, LOCK, ESE, "Makefile", "Kbuild"]))
        self.assertEqual([u[len("file://"):] for u in uris if u.endswith(".patch")], [NODE, LOCK, ESE])
        for f in ("Makefile", "Kbuild"):
            self.assertIn(f"file://{f};subdir=${{BP}}", uris)

    def test_the_node_is_under_the_i2c_device(self):
        d = diffs(read(NXPNFC, "files", NODE))
        self.assertEqual(set(d), {"nfc/common.c"})
        before, after = (" ".join("".join(side(d["nfc/common.c"], m)).split()) for m in "-+")
        self.assertIn("device_create(nfc_dev->nfc_class, NULL, nfc_dev->devno, nfc_dev, devname);", before)
        self.assertIn("device_create(nfc_dev->nfc_class, &nfc_dev->i2c_dev.client->dev, "
                      "nfc_dev->devno, nfc_dev, devname);", after)

    def test_one_unlock_for_one_lock(self):
        d = diffs(read(NXPNFC, "files", LOCK))
        self.assertEqual(set(d), {"nfc/common_ese.c"})
        before, after = side(d["nfc/common_ese.c"], "-")[0], side(d["nfc/common_ese.c"], "+")[0]
        self.assertIn("err:\n\tmutex_unlock(&nfc_dev->dev_ref_mutex);\n\treturn ret;\n}\n", before)
        self.assertIn("err:\n\treturn ret;\n}\n", after)
        changed = [l for l in d["nfc/common_ese.c"].splitlines()
                   if l.startswith(("+", "-")) and not l.startswith(("+++", "---"))]
        self.assertEqual(changed, ["-\tmutex_unlock(&nfc_dev->dev_ref_mutex);"])

    def test_the_ese_probes_without_its_gpios(self):
        d = diffs(read(NXPNFC, "files", ESE))
        self.assertEqual(set(d), {"ese/ese_spi.c", "ese/ese_reset.c"})
        spi = "".join(side(d["ese/ese_spi.c"], "+"))
        self.assertIn("#ifdef P61_IRQ_ENABLE\n\tif ((!gpio_is_valid(data->irq_gpio)))\n\t\treturn -EINVAL;\n#endif\n", spi)
        self.assertIn("\t\tif (gpio_is_valid(p61_dev->rst_gpio))\n\t\t\tgpio_free(p61_dev->rst_gpio);\n", spi)
        reset = "".join(side(d["ese/ese_reset.c"], "+"))
        self.assertIn("{\n\tint ret = 0;\n\n\tif (gpio_is_valid(platform_data->rst_gpio)) {\n", reset)


class Machine(unittest.TestCase):
    def test_the_machine_installs_them(self):
        self.assertIn("nxpnfc", var(read(MACHINE), "MACHINE_ESSENTIAL_EXTRA_RDEPENDS").split())

    # A patch named in inline Python counts whatever its condition, as in
    # kario's scripts/yocto-check.py; the tree without a machine switch on
    # is the one after NFC_DT and RAMOOPS_DT (tests/qcm6490-ramoops-test.py).
    def test_the_append_applies_the_tree_last(self):
        append = bb(read(KERNEL, "linux-yocto_%.bbappend"))
        values = re.findall(r'(?m)^SRC_URI:append:kario-qcm6490 = "([^"]*)"$', append)
        patches = [u[len("file://"):] for v in values for u in v.replace("'", " ").split() if u.endswith(".patch")]
        always = [u[len("file://"):] for v in values if "${@" not in v for u in v.split() if u.endswith(".patch")]
        self.assertEqual(patches[0], TREES)
        self.assertEqual([p for p in always if "-dts-" in p][-2:], [NFC_DT, RAMOOPS_DT])
        self.assertEqual(sorted(patches), sorted(f for f in os.listdir(os.path.join(KERNEL, "files")) if f.endswith(".patch")))

    def test_no_mainline_pn7150_driver(self):
        qcm = carrier.bb(read(KERNEL, "files", "phone-qcm6490.cfg"))
        self.assertNotRegex(qcm, r"CONFIG_NFC_NXP_NCI")
        self.assertNotRegex(read(KERNEL, "files", "phone-qcm6490.cfg"), r"PN7150")

    # The 6T keeps its own NFC: mainline's nxp-nci for its PN553.
    def test_the_6ts_layers_have_none_of_it(self):
        fajita = read(FAJITA_CFG)
        for opt in ("CONFIG_NFC=m", "CONFIG_NFC_NCI=m", "CONFIG_NFC_NXP_NCI=m", "CONFIG_NFC_NXP_NCI_I2C=m"):
            self.assertRegex(fajita, rf"(?m)^{opt}$")
        for layer in ("meta-kario-sdm845", "meta-kario-qcom"):
            for d, _, names in os.walk(os.path.join(TOP, layer)):
                for n in names:
                    with open(os.path.join(d, n), "rb") as f:
                        self.assertNotRegex(f.read(), rb"nxpnfc|nxp,sn-nci|nxp,p61|/dev/nxp-nci|/dev/p73",
                                            os.path.join(d, n))


class Tree(unittest.TestCase):
    def test_the_controller_on_i2c9(self):
        ref = tree()[REF]
        node = nfc_node(ref)
        self.assertIsNotNone(node, "no nfc: nfc@28 on i2c9")
        for prop in ('compatible = "nxp,sn-nci";', "reg = <0x28>;",
                     f"interrupts-extended = <&tlmm {IRQ} IRQ_TYPE_LEVEL_HIGH>;",
                     f"nxp,sn-irq = <&tlmm {IRQ} GPIO_ACTIVE_HIGH>;",
                     f"nxp,sn-ven-rstn = <&tlmm {VEN} GPIO_ACTIVE_HIGH>;",
                     'pinctrl-names = "default";', "wakeup-source;"):
            self.assertIn(prop, node)
        # The SN220 needs no download request pin; nothing else of the
        # driver's optional ones either.
        self.assertNotRegex(node, r"nxp,sn-dwl-req|nxp,sn-clkreq|nxp,sn-[a-z-]+-gpio")
        self.assertNotIn("nxp,", code(tree("before")[REF]))

    def test_its_pin_states(self):
        ref = tree()[REF]
        states = pin_states(ref)
        wanted = re.search(r"pinctrl-0 = ([^;]+);", nfc_node(ref)).group(1)
        labels = re.findall(r"<&(\w+)>", wanted)
        self.assertEqual(sorted(states[l][0] for l in labels), sorted(f"gpio{n}" for n in (IRQ, CLKREQ, VEN)))
        for l in labels:
            self.assertIn('function = "gpio";', states[l][1], l)
        int_state = [b for p, b in states.values() if p == f"gpio{IRQ}"][0]
        self.assertIn("bias-pull-down;", int_state)

    def test_its_gpios_are_free(self):
        before = tree("before")[REF] + tree("before")[DTSI]
        mine = {IRQ, VEN, CLKREQ}
        self.assertEqual(mine & carrier.tlmm_gpios(before), set())
        self.assertEqual(mine & TAKEN, set())
        self.assertIn("gpio-reserved-ranges = <32 2>, <48 4>;", code(tree()[DTSI]))

    # i2c_add_adapter numbers the bus by the alias; the eSE's driver finds
    # the controller by its I2C device's name, "<bus>-<address, %04x>".
    def test_the_ese_names_the_controller(self):
        ref = tree()[REF]
        aliases = dict(re.findall(r"i2c(\d+) = &(\w+);", "".join(blocks(ref, "aliases"))))
        self.assertEqual(aliases, {"9": "i2c9"})
        reg = int(re.search(r"reg = <(0x[0-9a-f]+)>;", nfc_node(ref)).group(1), 16)
        ese = ese_node(ref)
        self.assertIsNotNone(ese, "no ese@0 on spi10")
        self.assertIn(f'nxp,nfcc = "{int(*aliases)}-{reg:04x}";', ese)

    def test_the_ese_on_spi10_in_mode_0(self):
        ref = tree()[REF]
        self.assertTrue(carrier.enabled(ref, "spi10"))
        ese = ese_node(ref)
        for prop in ('compatible = "nxp,p61";', "reg = <0>;"):
            self.assertIn(prop, ese)
        hz = int(re.search(r"spi-max-frequency = <(\d+)>;", ese).group(1))
        self.assertLessEqual(hz, 25000000)
        self.assertNotRegex(ese, r"spi-cpha|spi-cpol|nxp,p61-irq|nxp,p61-rst")

    def test_the_flip_has_neither(self):
        flip = tree()[FLIP] + tree()[DTSI]
        self.assertNotIn("nxp,", code(flip))
        self.assertFalse(blocks(flip, "&spi10"))
        self.assertEqual(tree()[FLIP], tree("before")[FLIP])

    def test_the_carriers_comment(self):
        dtsi = carrier.comments(tree()[DTSI])
        self.assertNotIn("PN7150", dtsi)
        self.assertIn("NFC controller at 28", dtsi)


@unittest.skipUnless(KARIO, "no kario checkout")
class Kario(unittest.TestCase):
    def board(self, b):
        return read(KARIO, "sku", "boards", f"{b}.toml")

    def test_the_board(self):
        text = self.board("qcm6490-ref")
        b = tomllib.loads(text)
        self.assertEqual(b["nfc"], "nci:/dev/nxp-nci")
        parts = [p for p in b["part"] if p["kind"] == "nfc"]
        self.assertEqual(len(parts), 1)
        self.assertEqual(parts[0]["on"], {"i2c": "i2c9", "spi": "spi10"})
        self.assertIn("nxpnfc", parts[0]["name"])
        # The design's pins, which the board gives in the part's comment.
        lines = text.splitlines()
        end = lines.index('kind = "nfc"') - 1
        start = end
        while start and lines[start - 1].startswith("#"):
            start -= 1
        flat = " ".join(" ".join(l.lstrip("#") for l in lines[start:end]).split())
        for pattern, want in ((r"NCI host interface: (i2c\d+) at (0x[0-9a-f]+)", ("i2c9", "0x28")),
                              (r"IRQ: GPIO (\d+), level high", (str(IRQ),)),
                              (r"VEN \(enable, reset\): GPIO (\d+), active high", (str(VEN),)),
                              (r"CLKREQ on GPIO (\d+)", (str(CLKREQ),)),
                              (r"eSE: SPI on (spi\d+)", ("spi10",))):
            m = re.search(pattern, flat)
            self.assertTrue(m, f"kario's board no longer says {pattern!r}")
            self.assertEqual(m.groups(), want)
        self.assertIn("DWL_REQ: none", flat)
        gpios = {int(v.split()[1]) for v in b["wiring"].values() if v.startswith("tlmm ")}
        self.assertEqual(gpios & {IRQ, VEN, CLKREQ}, set())
        self.assertNotIn("nfc", tomllib.loads(self.board("qcm6490-flip")))

    # User phone-nfcd (kario's docs/17 §5.8) with no device policy, the node
    # (root's, 0600, as devtmpfs makes it) and the I2C device's power/wakeup
    # given to its group by kario's udev rule, /sys/devices writable.
    def test_phone_nfcd_opens_the_node(self):
        files = (KARIO, "yocto", "meta-phone", "recipes-phone", "phone-fw", "files")
        unit = read(*files, "phone-nfcd.service")
        keys = dict(l.split("=", 1) for l in unit.splitlines() if re.match(r"^\w+=", l))
        for k in ("DynamicUser", "DevicePolicy", "DeviceAllow", "PrivateDevices", "ProtectKernelTunables"):
            self.assertNotIn(k, keys)
        self.assertEqual(keys.get("ReadOnlyPaths", "").split(), ["/proc/sys", "/sys/kernel"])
        self.assertEqual(keys.get("User"), "phone-nfcd")
        rules = [l for l in read(*files, "60-phone-nfcd.rules").splitlines() if l.startswith('KERNEL=="nxp-nci"')]
        self.assertIn('GROUP="phone-nfcd", MODE="0660"', rules[0])
        self.assertIn("/bin/chgrp phone-nfcd /sys%p/device/power/wakeup", rules[1])
        wake = read(KARIO, "hal", "nfc", "wake.go")
        self.assertIn('filepath.Join(node, "device", "power", "wakeup")', wake)

    # That unit as it is on every SKU of the machine: phone-sku installs no
    # drop-in for it there (the 6T's netlink.conf lifted its network and
    # gave it CAP_NET_ADMIN and a device policy) and enables no
    # phone-nfcnetlink.socket (the 6T's, which replaced that drop-in:
    # nfc-test.py).
    def test_phone_nfcd_as_the_skus_run_it(self):
        skus = []
        for p in sorted(glob.glob(os.path.join(KARIO, "sku", "skus", "*.toml"))):
            board = tomllib.loads(read(p)).get("board")
            if board and tomllib.loads(self.board(board)).get("machine") == "kario-qcm6490":
                skus.append(os.path.basename(p).removesuffix(".toml"))
        self.assertTrue(skus, "kario has no SKU of the kario-qcm6490 machine")
        for s in skus:
            with self.subTest(sku=s):
                self.assertEqual(sixt.drop_ins(KARIO, s), {})
                places = sixt.enabled(KARIO, s).get(sixt.HELPER_SOCKET, [])
                self.assertEqual([ifs for ifs in places if all(holds is not False for _, holds in ifs)], [],
                                 f"{sixt.HELPER_SOCKET} is the 6T's alone (PHONE_SKU_NFC_NETLINK)")


if __name__ == "__main__":
    unittest.main()
