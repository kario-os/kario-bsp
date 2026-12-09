#!/usr/bin/env python3
"""Test that the OnePlus 6T's USB as a device is built into its kernel,
without a phone.

The console over the cable and the A/B initramfs' debug hold (kario's
slot-init, phone.debug=hold) offer their serial shell through the 6T's USB
device controller. In the initramfs no module of the root file system can
load, so the controller's core, its Qualcomm glue, its PHY and the gadget
side are built in. Nura's sdm845 configuration has them so; phone-fajita.cfg
pins them, so that a later configuration cannot drop one unseen
(linux-sdm845 checks every option the fragment sets; on the phone the hold
would only say "no USB device controller after 30 s" on its screen).

Checked: the fragment pins them; Nura's configuration the recipe pins (its
checksum) has them already, so the pin changes nothing it builds; with a
kario checkout, its fragments build the gadget subsystem and its serial
function in and its slot-init's hold opens that function; with a Linux tree at the
recipe's tag, the 6T's device tree has that path (usb_1's glue and core in
peripheral mode, on the QUSB2 PHY alone), each node on it is matched by a
driver one of the pinned options builds, and the tree's own Kconfig
(merge_config.sh, as kernel-yocto merges the fragments) resolves Nura's
configuration and the fragments to them, also from a configuration that
has them as modules or the core host only. Fails on 7d1e737 (the fragment
pins none of them; from such a configuration the core is a module).

    usb-console-test.py [kario checkout] [Nura's sdm845 configuration] [Linux tree]
"""
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOP = os.path.dirname(HERE)
LINUX = os.path.join(TOP, "meta-kario-sdm845", "recipes-kernel", "linux")
FRAGMENT = os.path.join(LINUX, "files", "phone-fajita.cfg")
RECIPE = os.path.join(LINUX, "linux-sdm845_7.1.bb")
PINNED = {
    "CONFIG_USB_DWC3": "y",
    "CONFIG_USB_DWC3_DUAL_ROLE": "y",
    "CONFIG_USB_DWC3_QCOM": "y",
    "CONFIG_PHY_QCOM_QUSB2": "y",
}
# What kario's fragments add for it: the gadget subsystem (phone-usb.cfg)
# and the serial function the hold opens (phone-usb-console.cfg).
KARIO_SETS = {
    "phone-usb.cfg": {"CONFIG_USB_GADGET": "y"},
    "phone-usb-console.cfg": {"CONFIG_USB_CONFIGFS": "y", "CONFIG_USB_CONFIGFS_ACM": "y"},
}
CONSOLE = {o: v for sets in KARIO_SETS.values() for o, v in sets.items()}
# A later configuration that would lose the cable: the pinned options as
# modules, the core host only.
LATER = {
    "CONFIG_USB_GADGET": "m",
    "CONFIG_USB_DWC3": "m",
    "CONFIG_USB_DWC3_DUAL_ROLE": "n",
    "CONFIG_USB_DWC3_HOST": "y",
    "CONFIG_USB_DWC3_QCOM": "m",
    "CONFIG_PHY_QCOM_QUSB2": "m",
}
DTS = os.path.join("arch", "arm64", "boot", "dts", "qcom")
# The nodes on the 6T's USB path (sdm845.dtsi's labels) and the option
# whose driver matches each, in the driver's directory.
NODES = {
    "usb_1": ("CONFIG_USB_DWC3_QCOM", os.path.join("drivers", "usb", "dwc3")),
    "usb_1_dwc3": ("CONFIG_USB_DWC3", os.path.join("drivers", "usb", "dwc3")),
    "usb_1_hsphy": ("CONFIG_PHY_QCOM_QUSB2", os.path.join("drivers", "phy", "qualcomm")),
}
KARIO, DEFCONFIG, TREE = None, None, None


def read(*p):
    with open(os.path.join(*p)) as f:
        return f.read()


def config(text):
    """The options a configuration or fragment sets, "n" for "is not set"."""
    out = {}
    for line in text.splitlines():
        m = re.match(r"^(CONFIG_\w+)=(.*)$", line.strip()) or re.match(r"^# (CONFIG_\w+) is (not) set$", line.strip())
        if m:
            out[m.group(1)] = "n" if m.group(2) == "not" else m.group(2)
    return out


def nura():
    with open(DEFCONFIG, "rb") as f:
        raw = f.read()
    pinned = re.search(r'SRC_URI\[defconfig\.sha256sum\] = "([0-9a-f]{64})"', read(RECIPE)).group(1)
    if hashlib.sha256(raw).hexdigest() != pinned:
        raise AssertionError(f"{DEFCONFIG} is not the configuration linux-sdm845 pins")
    return raw.decode()


def kario_fragments():
    """The fragments the 6T's kernel merges after Nura's configuration, in
    order: meta-phone's (phone-kernel.inc, not the emulator's), then the
    recipe's (meta-phone's phone-qcom.cfg and phone-usb-console.cfg, this
    layer's phone-fajita.cfg)."""
    files = os.path.join(KARIO, "yocto", "meta-phone", "recipes-kernel", "linux")
    names = re.findall(r'^SRC_URI \+= "file://(phone-[\w-]+\.cfg)"', read(files, "phone-kernel.inc"), re.M)
    m = re.search(r'^SRC_URI \+= "(file://phone-qcom\.cfg.*?)"', read(RECIPE), re.M)
    names += [u[len("file://"):] for u in m.group(1).split()]
    return [FRAGMENT if n == "phone-fajita.cfg" else os.path.join(files, "files", n) for n in names]


def compatibles(dtsi, label):
    """The compatible strings of the node with this label."""
    m = re.search(r"^\s*%s: [\w@,.-]+ \{.*?^\s*compatible = ([^;]*);" % re.escape(label), dtsi, re.M | re.S)
    return re.findall(r'"([^"]+)"', m.group(1)) if m else []


def board(dtsi, label):
    """What the board's file sets on the node with this label."""
    m = re.search(r"^&%s \{\n(.*?)^\};" % re.escape(label), dtsi, re.M | re.S)
    return m.group(1) if m else ""


def sources(d, opt):
    """The C files of the tree's directory d that opt builds, by its Makefile."""
    mk = read(TREE, d, "Makefile")
    out = []
    for line in re.findall(r"^obj-\$\(%s\)\s*\+=\s*(.+)$" % opt, mk, re.M):
        for obj in (o[:-2] for o in line.split() if o.endswith(".o")):
            parts = re.findall(r"^%s-(?:y|objs)\s*[:+]?=\s*(.+)$" % re.escape(obj), mk, re.M)
            out += [os.path.join(TREE, d, f[:-2] + ".c") for p in parts for f in p.split() if f.endswith(".o")] or \
                [os.path.join(TREE, d, obj + ".c")]
    return [f for f in out if os.path.exists(f)]


def merged(base):
    """The tree's Kconfig resolving base and kario's fragments."""
    tmp = tempfile.mkdtemp()
    try:
        path = os.path.join(tmp, "base.config")
        with open(path, "w") as f:
            f.write(base)
        r = subprocess.run(["sh", os.path.join(TREE, "scripts", "kconfig", "merge_config.sh"), "-O", tmp, path] + kario_fragments(),
                           cwd=TREE, env=dict(os.environ, ARCH="arm64"), capture_output=True, text=True)
        if r.returncode:
            raise AssertionError(r.stdout + r.stderr)
        return config(read(tmp, ".config"))
    finally:
        shutil.rmtree(tmp)


def later(text):
    """Nura's configuration with LATER's values in place of its own."""
    lines = [l for l in text.splitlines() if not any(re.match(r"^(# )?%s[= ]" % o, l) for o in LATER)]
    lines += [f"# {o} is not set" if v == "n" else f"{o}={v}" for o, v in LATER.items()]
    return "\n".join(lines) + "\n"


class UsbConsoleTest(unittest.TestCase):
    def test_fragment(self):
        have = config(read(FRAGMENT))
        for opt, want in PINNED.items():
            self.assertEqual(have.get(opt), want, f"phone-fajita.cfg: {opt}")
        self.assertIn("file://phone-usb-console.cfg", read(RECIPE))
        self.assertIn("file://phone-fajita.cfg", read(RECIPE))

    def test_nura_configuration(self):
        if DEFCONFIG is None:
            self.skipTest("no Nura configuration given (the recipe's defconfig download)")
        base = config(nura())
        for opt, want in PINNED.items():
            self.assertEqual(base.get(opt, "n"), want, f"Nura's configuration: {opt}")
        self.assertEqual(base.get("CONFIG_USB", "n"), "y", "the core's dual role mode needs USB built in")

    def test_kario(self):
        if KARIO is None:
            self.skipTest("no kario checkout given")
        files = os.path.join(KARIO, "yocto", "meta-phone", "recipes-kernel", "linux", "files")
        for frag, sets in KARIO_SETS.items():
            have = config(read(files, frag))
            for opt, want in sets.items():
                self.assertEqual(have.get(opt), want, f"kario's {frag}: {opt}")
        self.assertIn(os.path.join(files, "phone-usb.cfg"), kario_fragments())
        hold = read(KARIO, "yocto", "meta-phone", "recipes-phone", "phone-ota", "files", "slot-init")
        self.assertIn("debug_hold()", hold)
        self.assertIn("/sys/class/udc/", hold, "kario's debug hold no longer waits for a USB device controller")
        self.assertIn("functions/acm.GS0", hold, "kario's debug hold no longer offers the gadget's serial function")

    def test_device_tree(self):
        if TREE is None:
            self.skipTest("needs a Linux tree")
        self.assertIn('#include "sdm845-oneplus-common.dtsi"', read(TREE, DTS, "sdm845-oneplus-fajita.dts"))
        soc, common = read(TREE, DTS, "sdm845.dtsi"), read(TREE, DTS, "sdm845-oneplus-common.dtsi")
        core = board(common, "usb_1_dwc3")
        self.assertIn('dr_mode = "peripheral";', core)
        self.assertEqual(re.findall(r"^\s*phys = (.*);", core, re.M), ["<&usb_1_hsphy>"],
                         "the 6T's USB is on more than the QUSB2 PHY: pin that PHY's driver too")
        for label in ("usb_1", "usb_1_hsphy"):
            self.assertIn('status = "okay";', board(common, label), label)
        for label, (opt, d) in NODES.items():
            compat = compatibles(soc, label)
            self.assertTrue(compat, f"sdm845.dtsi: no {label}")
            drivers = sources(d, opt)
            self.assertTrue(drivers, f"{d}/Makefile: nothing built by {opt}")
            self.assertTrue(any(f'"{c}"' in read(f) for f in drivers for c in compat),
                            f"{label} ({', '.join(compat)}): no driver {opt} builds matches it")

    def test_kconfig(self):
        if TREE is None or DEFCONFIG is None or KARIO is None:
            self.skipTest("needs a kario checkout, Nura's configuration and a Linux tree")
        tag = re.search(r'^SDM845_TAG = "(.*)"', read(RECIPE), re.M).group(1)
        head = subprocess.run(["git", "-C", TREE, "describe", "--tags", "--exact-match"], capture_output=True, text=True).stdout.strip()
        self.assertEqual(head, tag, f"{TREE} is not at the recipe's tag")
        for name, base in (("Nura's configuration", nura()), ("a later one", later(nura()))):
            got = merged(base)
            for opt, want in dict(PINNED, **CONSOLE).items():
                self.assertEqual(got.get(opt, "n"), want, f"{name} with the fragments: {opt}")


if __name__ == "__main__":
    paths = [a for a in sys.argv[1:] if not a.startswith("-")]
    KARIO, DEFCONFIG, TREE = (paths + [None, None, None])[:3]
    unittest.main(argv=[a for a in sys.argv if a not in paths])
