#!/usr/bin/env python3
"""Test that the OnePlus 6T's kernel takes kario's kernel hardening
baseline, without a phone.

kario's phone-hardening.cfg (its 24-sku-framework.md §8.10.8) carries the
kernel's own hardening, which the emulator's and the QCM6490 phones'
linux-yocto take. Nura's sdm845 configuration has no hardened usercopy and
no memory zeroed on allocation, has user namespaces, and has KEXEC_FILE
without KEXEC_SIG, so root could kexec_file_load an unsigned kernel past
lockdown. linux-sdm845 merges the fragment after its own and asks kario's
kernel contract for "hardening": a .config lacking an item stops the
build, in the contract on tier 1 and in do_phone_kconfig for each line.

Checked: the recipe takes the fragment from kario's files-hardening/ in
the kario checkout the build takes meta-phone from (PHONE_FW_SRCDIR), as
its last fragment, and asks for "hardening"; the two test kernels take it
with the recipe; no layer here has a copy of it; with a kario checkout,
meta-phone's layer.conf sets PHONE_FW_SRCDIR, the fragment is there and
closes what Nura's configuration leaves open, and "hardening" is the item
kario's kernel contract knows. Fails on 5c0e19a (the recipe takes no
hardening fragment).

    hardening-test.py [kario checkout]
"""
import importlib.util
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOP = os.path.dirname(HERE)
LINUX = os.path.join(TOP, "meta-kario-sdm845", "recipes-kernel", "linux")
RECIPE = os.path.join(LINUX, "linux-sdm845_7.1.bb")
TEST_KERNELS = ("linux-sdm845-alctest_7.1.bb", "linux-sdm845-sleeptest_7.1.bb")
FRAGMENT = "phone-hardening.cfg"
FILES = os.path.join("yocto", "meta-phone", "recipes-kernel", "linux", "files-hardening")
# What Nura's configuration leaves open and the fragment closes.
CLOSES = {
    "CONFIG_HARDENED_USERCOPY": "y",
    "CONFIG_INIT_ON_ALLOC_DEFAULT_ON": "y",
    "CONFIG_KEXEC": "n",
    "CONFIG_KEXEC_FILE": "n",
    "CONFIG_USER_NS": "n",
}
KARIO = None


def read(*p):
    with open(os.path.join(*p)) as f:
        return f.read()


def joined(text):
    return re.sub(r"\\\n", " ", text)


def config(text):
    """The options a configuration or fragment sets, "n" for "is not set"."""
    out = {}
    for line in text.splitlines():
        m = re.match(r"^(CONFIG_\w+)=(.*)$", line.strip()) or re.match(r"^# (CONFIG_\w+) is (not) set$", line.strip())
        if m:
            out[m.group(1)] = "n" if m.group(2) == "not" else m.group(2)
    return out


def fragments(text):
    """The .cfg files a recipe's SRC_URI assignments name, in order."""
    out = []
    for value in re.findall(r'^SRC_URI\s*(?:\+=|=)\s*"([^"]*)"', joined(text), re.M):
        out += [u[len("file://"):] for u in value.split() if u.startswith("file://") and u.endswith(".cfg")]
    return out


class HardeningTest(unittest.TestCase):
    def test_recipe(self):
        text = read(RECIPE)
        self.assertEqual(fragments(text)[-1:], [FRAGMENT], f"linux-sdm845 does not merge {FRAGMENT} last")
        self.assertNotRegex(joined(text), r"(?m)^SRC_URI:(append|prepend|remove)\b.*\.cfg\b",
                            f"a fragment merged after {FRAGMENT}, or none of it")
        self.assertRegex(text, r'(?m)^FILESEXTRAPATHS:prepend := "\$\{PHONE_FW_SRCDIR\}/%s:"$' % re.escape(FILES))
        asked = " ".join(re.findall(r'(?m)^PHONE_KERNEL_KCONFIG:append = "(.*)"$', text)).split()
        self.assertIn("hardening", asked, "linux-sdm845 does not ask the kernel contract for the hardening")

    def test_test_kernels(self):
        # Each is linux-sdm845 with patches more, its hardening too.
        for name in TEST_KERNELS:
            text = read(LINUX, name)
            self.assertRegex(text, r"(?m)^require linux-sdm845_7\.1\.bb$", name)
            self.assertEqual(fragments(text), [], f"{name}: a fragment merged after {FRAGMENT}")
            self.assertNotRegex(text, r"phone-hardening|PHONE_KERNEL_KCONFIG|FILESEXTRAPATHS|SRC_URI:remove", name)

    def test_no_copy(self):
        # kario's tests hold its fragment to the contract; a copy here would drift from it.
        copies = [os.path.relpath(os.path.join(d, n), TOP)
                  for layer in sorted(os.listdir(TOP)) if layer.startswith("meta-")
                  for d, _, names in os.walk(os.path.join(TOP, layer)) for n in names if n == FRAGMENT]
        self.assertEqual(copies, [])

    def test_kario(self):
        if KARIO is None:
            self.skipTest("no kario checkout given")
        self.assertRegex(read(KARIO, "yocto", "meta-phone", "conf", "layer.conf"), r"(?m)^PHONE_FW_SRCDIR :?= ",
                         "meta-phone's layer.conf no longer names the kario checkout")
        have = config(read(KARIO, FILES, FRAGMENT))
        for opt, want in CLOSES.items():
            self.assertEqual(have.get(opt), want, f"kario's {FRAGMENT}: {opt}")
        spec = importlib.util.spec_from_file_location("kernel_contract", os.path.join(KARIO, "tools", "kernel-contract.py"))
        contract = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(contract)
        self.assertEqual(contract.HARDEN, "hardening", "kario's kernel contract asks for the hardening by another name")


if __name__ == "__main__":
    paths = [a for a in sys.argv[1:] if not a.startswith("-")]
    KARIO = (paths + [None])[0]
    unittest.main(argv=[a for a in sys.argv if a not in paths])
