#!/usr/bin/env python3
"""Test that the OnePlus 6T's image has what kario's phone-camerad needs to
run its cameras through libcamera, without a phone.

sdm845-mainline's device tree has the cameras on CAMSS's CSI receivers and
its CCI buses: the rear IMX519 (main, cci_i2c0 camera@1a, its lens's
LC898217XC actuator@72), the rear IMX376K (cci_i2c1 camera@10, actuator@74)
and the front IMX371 (cci_i2c0 camera@10). CAMSS's ISP has no Linux
driver; libcamera's simple pipeline and software ISP (debayering on the
GPU) stand in, as on Nura. kario's mediad starts phone-camerad, the helper
that links libcamera, in its sandbox while a viewfinder is open
(kario's 24-sku-framework.md §8.4).

Checked: phone-fajita.cfg keeps the camera clock controller, CCI, CAMSS,
the three sensors and the actuators as modules, the menus they are under,
and the DMA heaps and udmabuf the software ISP allocates from (Nura's base
has them all; linux-sdm845 checks every option the fragment sets); the
machine installs the modules and phone-camerad (and libcamera's cam while
bringing the phone up); the libcamera append carries Nura's two patches
(with an Upstream-Status) and its tuning files, unchanged, one for each
sensor the fragment builds, installed where the software ISP looks them up.
With the Nura configuration the recipe pins (its checksum), the options and
what they depend on are there; with a kario checkout, its libcamera recipe
is the version the append is for, at the commit and with the pipeline and
IPA the 6T needs, and its board lists the sensors; with a libcamera tree at
that commit, the patches apply in order. Fails on 98af7b5 (no camera
options in the fragment, no libcamera append).

    camera-test.py [kario checkout] [Nura's sdm845 configuration] [libcamera tree]
"""
import glob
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
LAYER = os.path.join(TOP, "meta-kario-sdm845")
LINUX = os.path.join(LAYER, "recipes-kernel", "linux")
FRAGMENT = os.path.join(LINUX, "files", "phone-fajita.cfg")
RECIPE = os.path.join(LINUX, "linux-sdm845_7.1.bb")
MACHINE = os.path.join(LAYER, "conf", "machine", "oneplus-fajita.conf")
LIBCAMERA = os.path.join(LAYER, "recipes-multimedia", "libcamera")
CAMERA = {
    "CONFIG_SDM_CAMCC_845": "m",
    "CONFIG_I2C_QCOM_CCI": "m",
    "CONFIG_MEDIA_PLATFORM_SUPPORT": "y",
    "CONFIG_V4L_PLATFORM_DRIVERS": "y",
    "CONFIG_VIDEO_QCOM_CAMSS": "m",
    "CONFIG_VIDEO_CAMERA_SENSOR": "y",
    "CONFIG_VIDEO_IMX519": "m",
    "CONFIG_VIDEO_IMX376": "m",
    "CONFIG_VIDEO_IMX371": "m",
    "CONFIG_VIDEO_CAMERA_LENS": "y",
    "CONFIG_VIDEO_LC898217XC": "m",
    "CONFIG_DMABUF_HEAPS": "y",
    "CONFIG_DMABUF_HEAPS_SYSTEM": "y",
    "CONFIG_DMABUF_HEAPS_CMA": "y",
    "CONFIG_UDMABUF": "y",
}
# What those depend on (drivers/media/{Kconfig,i2c/Kconfig,platform/qcom/camss/Kconfig},
# drivers/clk/qcom/Kconfig, drivers/dma-buf/{Kconfig,heaps/Kconfig}); kario's
# phone-camera.cfg builds MEDIA_SUPPORT and VIDEO_DEV in.
NEEDS = {
    "CONFIG_MEDIA_SUPPORT": "m", "CONFIG_VIDEO_DEV": "m", "CONFIG_MEDIA_SUPPORT_FILTER": "y",
    "CONFIG_MEDIA_CAMERA_SUPPORT": "y", "CONFIG_MEDIA_PLATFORM_DRIVERS": "y",
    "CONFIG_ARCH_QCOM": "y", "CONFIG_IOMMU_DMA": "y", "CONFIG_I2C": "y", "CONFIG_HAVE_CLK": "y",
    "CONFIG_DMA_CMA": "y", "CONFIG_MEMFD_CREATE": "y", "CONFIG_MMU": "y",
}
PATCHES = ["0001-libcamera-software_isp-Allow-limiting-output-sizes.patch",
           "0002-libcamera-Add-quad-Bayer-CFA-layout-support.patch"]
# Nura's pmaports d49e693d, temp/libcamera: one file for the three sensors.
TUNING = ["imx519.yaml", "imx371.yaml", "imx376.yaml"]
TUNING_SHA256 = "268a927e45949c7092ab2679e9678b0732dd41c028ae968e27dfba52f248856d"
KARIO, DEFCONFIG, LCTREE = None, None, None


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


def src_uri(text):
    """The file:// names a recipe or append adds to SRC_URI."""
    text = re.sub(r"\\\n", " ", text)
    names = []
    for m in re.finditer(r'^SRC_URI\s*\+?=\s*"(.*?)"', text, re.M):
        names += [u[len("file://"):].split(";")[0] for u in m.group(1).split() if u.startswith("file://")]
    return names


def append():
    found = glob.glob(os.path.join(LIBCAMERA, "libcamera_*.bbappend"))
    if len(found) != 1:
        raise AssertionError(f"{LIBCAMERA}: one libcamera append, not {found}")
    return found[0]


class CameraTest(unittest.TestCase):
    def test_fragment(self):
        have = config(read(FRAGMENT))
        for opt, want in CAMERA.items():
            self.assertEqual(have.get(opt), want, f"phone-fajita.cfg: {opt}")
        self.assertIn("file://phone-fajita.cfg", read(RECIPE))

    def test_machine(self):
        m = re.search(r'MACHINE_ESSENTIAL_EXTRA_RDEPENDS \+= "(.*?)"', read(MACHINE), re.S)
        self.assertIsNotNone(m)
        words = m.group(1).split()
        self.assertIn("kernel-modules", words)
        self.assertIn("phone-camerad", words)
        bringup = re.search(r"\$\{@'([^']*)' if d\.getVar\('PHONE_BRINGUP'\) == '1' else ''\}", m.group(1))
        self.assertIsNotNone(bringup)
        self.assertIn("libcamera-tools", bringup.group(1).split())

    def test_libcamera_append(self):
        path = append()
        text = read(path)
        self.assertIn('FILESEXTRAPATHS:prepend := "${THISDIR}/files:"', text)
        files = os.path.join(LIBCAMERA, "files")
        names = src_uri(text)
        self.assertEqual(names, PATCHES + TUNING)
        self.assertEqual(sorted(os.listdir(files)), sorted(names), "files/ is what SRC_URI names")
        for p in PATCHES:
            head = read(files, p).split("\n---\n", 1)[0]
            self.assertRegex(head, r"(?m)^Upstream-Status: (Pending|Submitted \[.+\])", p)
        sensors = {m.group(1).lower() for m in re.finditer(r"^CONFIG_VIDEO_(IMX\d+)=", read(FRAGMENT), re.M)}
        self.assertEqual({t[:-len(".yaml")] for t in TUNING}, sensors, "a tuning file for each sensor the kernel builds")
        for t in TUNING:
            with open(os.path.join(files, t), "rb") as f:
                self.assertEqual(hashlib.sha256(f.read()).hexdigest(), TUNING_SHA256, f"{t} is not Nura's")
        self.assertIn("install -d ${D}${datadir}/libcamera/ipa/softisp", text)
        self.assertRegex(text, r"for sensor in imx519 imx371 imx376; do\n\s+install -m 0644 \$\{UNPACKDIR\}/\$sensor\.yaml \$\{D\}\$\{datadir\}/libcamera/ipa/softisp/")

    def test_nura_configuration(self):
        if DEFCONFIG is None:
            self.skipTest("no Nura configuration given (the recipe's defconfig download)")
        with open(DEFCONFIG, "rb") as f:
            raw = f.read()
        pinned = re.search(r'SRC_URI\[defconfig\.sha256sum\] = "([0-9a-f]{64})"', read(RECIPE)).group(1)
        self.assertEqual(hashlib.sha256(raw).hexdigest(), pinned, f"{DEFCONFIG} is not the configuration linux-sdm845 pins")
        have = dict(config(raw.decode()), **config(read(FRAGMENT)))
        for opt, want in dict(NEEDS, **CAMERA).items():
            self.assertIn(have.get(opt, "n"), (want, "y"), opt)

    def kario_recipe(self):
        if KARIO is None:
            self.skipTest("no kario checkout given")
        version = re.fullmatch(r"libcamera_(.+)\.bbappend", os.path.basename(append())).group(1)
        recipe = os.path.join(KARIO, "yocto", "meta-phone", "recipes-multimedia", "libcamera", f"libcamera_{version}.bb")
        if not os.path.isfile(recipe):
            self.skipTest(f"kario has no libcamera {version} recipe")
        return version, read(recipe)

    def test_kario(self):
        version, recipe = self.kario_recipe()
        self.assertRegex(recipe, r'(?m)^LIBCAMERA_PIPELINES \?\?= "[^"]*\bsimple\b')
        self.assertRegex(recipe, r'(?m)^LIBCAMERA_IPAS \?\?= "[^"]*\bsoftisp\b')
        self.assertIn("tag=v${PV}", recipe)
        self.assertIn("-Dsoftisp-gpu=enabled", recipe)
        self.assertTrue(os.path.isfile(os.path.join(KARIO, "yocto", "meta-phone", "recipes-phone", "phone-camerad", "phone-camerad_0.1.bb")))
        board = read(KARIO, "sku", "boards", "oneplus-fajita.toml")
        for name in ("IMX519", "IMX376K", "IMX371"):
            self.assertRegex(board, rf'(?m)^name = "{name} \(', f"kario's 6T board: the {name}")
        self.assertIn('compatible = "qcom,sdm845-camss"', board)

    def test_patches_apply(self):
        if LCTREE is None:
            self.skipTest("no libcamera tree given")
        if KARIO is not None:
            _, recipe = self.kario_recipe()
            want = re.search(r'(?m)^SRCREV = "([0-9a-f]{40})"', recipe).group(1)
            head = subprocess.run(["git", "-C", LCTREE, "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
            self.assertEqual(head, want, f"{LCTREE} is not at kario's libcamera SRCREV")
        tmp = tempfile.mkdtemp()
        try:
            archive = subprocess.run(["git", "-C", LCTREE, "archive", "HEAD"], capture_output=True, check=True).stdout
            subprocess.run(["tar", "-x", "-C", tmp], input=archive, check=True)
            for p in PATCHES:
                with open(os.path.join(LIBCAMERA, "files", p), "rb") as f:
                    r = subprocess.run(["patch", "-p1", "--batch", "--quiet", "-d", tmp], input=f.read(), capture_output=True)
                self.assertEqual(r.returncode, 0, f"{p}: {r.stdout.decode()}{r.stderr.decode()}")
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    paths = [a for a in sys.argv[1:] if not a.startswith("-")]
    KARIO, DEFCONFIG, LCTREE = (paths + [None, None, None])[:3]
    unittest.main(argv=[a for a in sys.argv if a not in paths])
