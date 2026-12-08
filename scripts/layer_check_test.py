#!/usr/bin/env python3
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import layer_check  # noqa: E402

QCOM = "meta-kario-qcom/conf/layer.conf"
VOLTD = "meta-kario-qcom/recipes-bsp/81voltd/81voltd_1.2.0.bb"
ABL = "meta-kario-qcm6490/recipes-bsp/abl/abl-kario_9.14.7.bb"
PY2 = "meta-kario-qcm6490/recipes-devtools/python2/python2-native_2.7.18.bb"
KERNEL = "meta-kario-sdm845/recipes-kernel/linux/linux-sdm845_7.1.bb"
LIBCAMERA = "meta-kario-sdm845/recipes-multimedia/libcamera/libcamera_0.8.0.bbappend"


def copy_repo(src, dst):
    # Another repository's checkout inside the tree (CI's ./kario) loses its .git in the copy, and the check would
    # then walk it as this repository's files.
    def ignore(d, names):
        return [n for n in names if n in (".git", "__pycache__", "build") or os.path.exists(os.path.join(d, n, ".git"))]

    shutil.copytree(src, dst, ignore=ignore)


class LayerCheck(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.root = os.path.join(self.tmp, "repo")
        copy_repo(layer_check.ROOT, self.root)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def edit(self, rel, old, new):
        p = os.path.join(self.root, rel)
        with open(p, encoding="utf-8") as f:
            text = f.read()
        self.assertIn(old, text)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text.replace(old, new))

    def write(self, rel, data):
        p = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)

    def errors(self):
        return "\n".join(layer_check.check(self.root))

    def test_the_repository_keeps_its_rules(self):
        self.assertEqual(layer_check.check(self.root), [])

    def test_a_binary_is_refused(self):
        self.write("meta-kario-sdm845/recipes-bsp/x/files/blob", b"\x7fELF\x02\x01\x01")
        self.assertIn("an ELF file", self.errors())

    def test_firmware_by_its_name_is_refused(self):
        self.write("meta-kario-sdm845/recipes-bsp/x/files/adsp.mbn", b"text")
        self.assertIn("a vendor file by its name", self.errors())

    def test_a_big_file_is_refused(self):
        self.write("meta-kario-qcom/recipes-bsp/x/files/big.txt", b"a" * (layer_check.MAX_SIZE + 1))
        self.assertIn("over 512 KiB", self.errors())

    def test_credentials_and_confidential_material_are_refused(self):
        self.write("meta-kario-qcom/conf/creds.conf", b'KARIO_ID = "AKID' + b"x" * 32 + b'"\n')
        self.assertIn("a Tencent Cloud SecretId", self.errors())
        self.write("meta-kario-qcom/conf/creds.conf", b"# Qualcomm Confidential and Proprietary\n")
        self.assertIn("material marked confidential", self.errors())

    def test_a_public_key_passes_a_private_one_is_refused(self):
        # scripts/testdata holds the public half of AOSP's test key (abl_check_test).
        self.assertNotIn("a private key", self.errors())
        self.write("scripts/testdata/avb.pem", b"-----BEGIN RSA " + b"PRIVATE KEY-----\n")
        self.assertIn("scripts/testdata/avb.pem: a private key", self.errors())

    def test_a_fetch_is_the_public_source_pinned(self):
        self.edit(ABL, 'SRCREV_abl = "831abc', 'SRCREV_abl = "main831abc')
        self.assertIn("edk2.git: no pinned commit in SRCREV_abl", self.errors())
        self.edit(ABL, "edk2.git;protocol=https", "edk2.git;protocol=git")
        self.assertIn("edk2.git: git over https (protocol=https)", self.errors())
        self.edit(PY2, 'SRC_URI[sha256sum] = "b62c', 'SRC_URI[sha256sum] = "')
        self.assertIn("Python-${PV}.tar.xz: SRC_URI[sha256sum] missing", self.errors())
        self.edit(PY2, "https://www.python.org/", "ftp://www.python.org/")
        self.assertIn("fetches its public source over https", self.errors())

    def test_every_src_uri_assignment_is_pinned(self):
        # The kernel's first assignment holds its downloads, later ones add patches.
        self.edit(KERNEL, "SRC_URI[defconfig.sha256sum]", "SRC_URI[sha256sum]")
        self.assertIn("SRC_URI[defconfig.sha256sum] missing", self.errors())
        self.edit(LIBCAMERA, 'SRC_URI += " \\\n',
                  'SRC_URI += " \\\n    git://gitlab.freedesktop.org/camera/x.git;protocol=https;branch=main;name=x \\\n')
        self.assertIn("x.git: no pinned commit in SRCREV_x", self.errors())

    def test_closed_parts_are_refused(self):
        self.edit(VOLTD, "SRC_URI = \"git://", "SRC_URI = \"s3://${KARIO_ARTIFACT_BUCKET}/qcom/sha256/x \\\n git://")
        self.assertIn("the artifact store", self.errors())
        self.edit(VOLTD, 'LICENSE = "', 'LICENSE_FLAGS = "vendor-qcom"\nLICENSE = "')
        self.assertIn("LICENSE_FLAGS vendor-qcom", self.errors())

    def test_gplv3_is_refused(self):
        self.edit(VOLTD, 'LICENSE = "GPL-2.0-or-later"', 'LICENSE = "GPL-3.0-only"')
        self.assertIn("GPL-3.0 is kario's INCOMPATIBLE_LICENSE", self.errors())

    def test_another_repositorys_checkout_inside_is_not_checked(self):
        # CI's layout: kario checked out at ./kario, with what kario may hold and this repository may not.
        self.write("kario/.git/HEAD", b"ref: refs/heads/dev\n")
        self.write("kario/docs/big.md", b"a" * (layer_check.MAX_SIZE + 1))
        self.write("kario/docs/en/38-contributing.md", b"Never commit material marked confidential.\n")
        self.write("kario/yocto/meta-phone/recipes-phone/phone-gui/phone-gui_0.1.bb", b'LICENSE = "GPL-3.0-only"\n')
        self.assertEqual(layer_check.check(self.root), [])
        self.write("kario2/yocto/x_1.0.bb", b'LICENSE = "GPL-3.0-only"\n')
        self.assertIn("kario2/yocto/x_1.0.bb: LICENSE GPL-3.0-only", self.errors())

    def test_the_copy_leaves_another_repositorys_checkout_out(self):
        # The tests' own copy of the repository, with CI's ./kario in the source tree.
        self.write("kario/.git/HEAD", b"ref: refs/heads/dev\n")
        self.write("kario/docs/big.md", b"a" * (layer_check.MAX_SIZE + 1))
        self.write("meta-kario-qcom/recipes-bsp/x/__pycache__/x.pyc", b"")
        copy = os.path.join(self.tmp, "copy")
        copy_repo(self.root, copy)
        self.assertFalse(os.path.exists(os.path.join(copy, "kario")))
        self.assertFalse(os.path.exists(os.path.join(copy, "meta-kario-qcom/recipes-bsp/x/__pycache__")))
        self.assertTrue(os.path.exists(os.path.join(copy, QCOM)))
        self.assertEqual(layer_check.check(copy), [])

    def test_a_layer_below_meta_phone_is_refused(self):
        self.edit(QCOM, 'BBFILE_PRIORITY_kario-qcom = "15"', 'BBFILE_PRIORITY_kario-qcom = "10"')
        self.assertIn("must be above meta-phone's", self.errors())

    def test_a_layer_conf_is_complete(self):
        self.edit(QCOM, 'LAYERSERIES_COMPAT_kario-qcom = "wrynose"\n', "")
        self.assertIn("LAYERSERIES_COMPAT_kario-qcom missing", self.errors())
        os.remove(os.path.join(self.root, QCOM))
        self.assertIn("meta-kario-qcom: no conf/layer.conf", self.errors())


if __name__ == "__main__":
    unittest.main()
