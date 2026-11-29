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


class LayerCheck(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.root = os.path.join(self.tmp, "repo")
        shutil.copytree(layer_check.ROOT, self.root, ignore=shutil.ignore_patterns(".git", "__pycache__", "build"))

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

    def test_closed_parts_are_refused(self):
        self.edit(VOLTD, "SRC_URI = \"git://", "SRC_URI = \"s3://${KARIO_ARTIFACT_BUCKET}/qcom/sha256/x \\\n git://")
        self.assertIn("the artifact store", self.errors())
        self.edit(VOLTD, 'LICENSE = "', 'LICENSE_FLAGS = "vendor-qcom"\nLICENSE = "')
        self.assertIn("LICENSE_FLAGS vendor-qcom", self.errors())

    def test_gplv3_is_refused(self):
        self.edit(VOLTD, 'LICENSE = "GPL-2.0-or-later"', 'LICENSE = "GPL-3.0-only"')
        self.assertIn("GPL-3.0 is kario's INCOMPATIBLE_LICENSE", self.errors())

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
