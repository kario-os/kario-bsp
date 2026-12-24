#!/usr/bin/env python3
"""Test that the QCM6490 phones can have UFS encrypt fscrypt's file
contents with its inline crypto engine (ICE), off by default, without a
phone.

sc7280.dtsi's UFS host names the engine's node (qcom,ice), which it
leaves enabled; linux-yocto 6.18, the phones' kernel, builds neither UFS's
crypto nor the engine's driver (qcom-ice) from arm64's defconfig. With the
machine's PHONE_QCM6490_ICE = "1" the kernel takes phone-qcm6490-ice.cfg
(CONFIG_SCSI_UFS_CRYPTO, which selects qcom-ice), the machine's contract
holds both built in, and it takes upstream's b9ab7217dd7d and
462a85f9f887 (v7.2, 0020-0021) and Kario's 0022 (the carriers' tree
enables the engine); by default none of them, until a board (kario's
46-qcm6490-checklist.md) has shown what its TrustZone does with the
keyslots.

Checked: the recipes (the machine's switch, "0"; the fragment and the
three patches only with "1", after the others; the contract's two options
only with "1"; for kario-qcm6490 alone; no other patch of the layer
touching ice.c, no other layer naming them); the patches (upstream's two
as backports of their commits at 6.18.54's ice.c, Kario's one); and
6.18.54's code (tests/qcomice/linux-yocto-6.18/: ice.c whole, ufs-qcom.c's
engine set-up and init) with the patches and without: without them a
TrustZone without the ICE SCM calls leaves qcom-ice holding no engine and
answering UFS -EPROBE_DEFER each time, which ufs-qcom's init returns (UFS,
the root, never probes); with them the answer is -EOPNOTSUPP, which
ufs-qcom takes as UFS without inline encryption. Given a kario checkout:
its phone-crypt.cfg sets what UFS's crypto depends on and fscrypt's use of
it, its kernel tree is the excerpts' commit, its patch check counts what
inline Python names and its SKU check reads the contract as before. Given
a Linux tree at 6.18.54: the excerpts are its lines, the backports apply
to its ice.c with neither offset nor fuzz, its Kconfig is as the fragment
has it, every consumer of the engine takes -EOPNOTSUPP as no inline
encryption, and a keyslot TrustZone refuses fails that I/O, not the host.

    qcom-ice-test.py [<kario checkout>] [<linux tree>]
"""
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
EXCERPT = os.path.join(HERE, "qcomice", "linux-yocto-6.18")
QCM_LAYER = os.path.join(ROOT, "meta-kario-qcm6490")
QCM_MACHINE = os.path.join(QCM_LAYER, "conf", "machine", "kario-qcm6490.conf")
QCM_KERNEL = os.path.join(QCM_LAYER, "recipes-kernel", "linux")
QCM_APPEND = os.path.join(QCM_KERNEL, "linux-yocto_%.bbappend")
SWITCH = "PHONE_QCM6490_ICE"
FRAGMENT = "phone-qcm6490-ice.cfg"
# Upstream's, with their commits (v7.2), then Kario's.
BACKPORTS = {
    "0020-soc-qcom-ice-Return-proper-error-codes-from-devm_of_qcom_ice_get-instead-of-NULL.patch":
        ("b9ab7217dd7d567c50311afa94d6d6746cb77e04",
         "soc: qcom: ice: Return proper error codes from devm_of_qcom_ice_get() instead of NULL"),
    "0021-soc-qcom-ice-Fix-the-error-code-when-qcom-ice-property-is-not-found.patch":
        ("462a85f9f887a4fef36550bb76c7f7d7a0fa296c",
         "soc: qcom: ice: Fix the error code when 'qcom,ice' property is not found"),
}
DTS_PATCH = "0022-arm64-dts-qcom-qcm6490-kario-Enable-the-inline-crypto-engine.patch"
PATCHES = list(BACKPORTS) + [DTS_PATCH]
ICE_C = "drivers/soc/qcom/ice.c"
UFS_QCOM_C = "drivers/ufs/host/ufs-qcom.c"
SC7280 = "arch/arm64/boot/dts/qcom/sc7280.dtsi"
DTSI = "arch/arm64/boot/dts/qcom/qcm6490-kario.dtsi"
# The excerpts: these lines of these files at the commit oe-core's
# linux-yocto_6.18.bb builds qemuarm64 from, at the openembedded-core
# kario's yocto/kas/phone-qemuarm64.yml pins; ice.c is whole.
QCM_VERSION = "6.18.54"
QCM_RECIPE = "meta/recipes-kernel/linux/linux-yocto_6.18.bb"
QCM_REV = "8372c22a7d24c8fa15b62e13c1b5524a94caf9dc"
EXCERPTS = {
    "ufs-qcom.c": (UFS_QCOM_C, [(137, 342), (1320, 1416)]),
    "sc7280.dtsi": (SC7280, [(2466, 2552), (2573, 2582)]),
}
# What the machine's contract holds built in with the switch on.
KCONFIG = ["CONFIG_SCSI_UFS_CRYPTO=y", "CONFIG_QCOM_INLINE_CRYPTO_ENGINE=y"]
KARIO = None
LINUX = None


def read(path):
    with open(path) as f:
        return f.read()


def code(text):
    """A recipe's lines without comments, continuations joined."""
    return re.sub(r"\\\n", " ", "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#")))


def patch_text(patch):
    return read(os.path.join(QCM_KERNEL, "files", patch))


def changed(patch):
    return re.findall(r"(?m)^\+\+\+ b/(\S+)$", patch_text(patch))


def subject(patch):
    """The patch's subject, unfolded."""
    m = re.search(r"(?m)^Subject: \[PATCH\] (.*(?:\n .*)*)", patch_text(patch))
    return m.group(1).replace("\n ", " ")


def indexes(patch):
    """The patch's files with their blobs before and after."""
    return re.findall(r"(?m)^diff --git a/(\S+) b/\S+\nindex (\w+)\.\.(\w+) 100644$", patch_text(patch))


def removed(patch):
    return re.findall(r"(?m)^-(?!--)(.*)$", patch_text(patch).split("\n---\n", 1)[1])


def added(patch):
    return re.findall(r"(?m)^\+(?!\+\+)(.*)$", patch_text(patch).split("\n---\n", 1)[1])


def evaluate(value, **values):
    """A value's ${@...} as bitbake expands it, d.getVar giving values."""
    class Data:
        def getVar(self, name):
            return values.get(name)
    return re.sub(r"\$\{@([^}]*)\}", lambda e: str(eval(e.group(1), {}, {"d": Data()})), value)


def defaults(**values):
    """The machine's weak defaults, values (local.conf's, a kas overlay's)
    over them."""
    have = dict(re.findall(r'(?m)^(\w+) \?\?= "([^"]*)"$', read(QCM_MACHINE)))
    have.update(values)
    return have


def appended(**values):
    """The files the machine's append adds to the kernel, in order."""
    have, out = defaults(**values), []
    for v in re.findall(r'(?m)^SRC_URI:append:kario-qcm6490 = "(.*)"$', code(read(QCM_APPEND))):
        out += re.findall(r"file://(\S+)", evaluate(v, **have))
    return out


def contract(**values):
    """The machine's PHONE_KERNEL_KCONFIG as bitbake expands it."""
    machine, have = code(read(QCM_MACHINE)), defaults(**values)
    assigned = dict(re.findall(r'(?m)^(\w+) = "([^"]*)"$', machine))

    def expand(text):
        return evaluate(re.sub(r"\$\{(\w+)\}", lambda e: expand(assigned.get(e.group(1), "")), text), **have)
    return expand(assigned["PHONE_KERNEL_KCONFIG"]).split()


def named(text):
    """Every file a recipe names, inline Python's whatever its condition."""
    return re.findall(r"file://([^\s'\";]+)", text)


def blob(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def file_blob(path):
    with open(path, "rb") as f:
        return blob(f.read())


def function(text, head):
    """The function whose definition starts with head, to its closing brace."""
    start = re.search(r"(?m)^%s[^;{]*\{" % re.escape(head), text).start()
    return text[start:text.index("\n}\n", start) + 3]


def kernel_version(tree):
    v = dict(re.findall(r"(?m)^(VERSION|PATCHLEVEL|SUBLEVEL) = (\d+)$", read(os.path.join(tree, "Makefile"))))
    return "%s.%s" % (v["VERSION"], v["PATCHLEVEL"]), v["SUBLEVEL"]


def apply(tree, patches):
    """patch's output for each of patches, as it applies them to tree."""
    for p in patches:
        with open(os.path.join(QCM_KERNEL, "files", p)) as f:
            out = subprocess.run(["patch", "-p1", "--forward", "--fuzz=0", "--no-backup-if-mismatch", "-d", tree],
                                 stdin=f, capture_output=True, text=True)
        if out.returncode:
            raise AssertionError("%s does not apply: %s" % (p, out.stdout + out.stderr))
        yield out.stdout


def ice_tree(tmp, source, patches):
    """source's ice.c under tmp, patched with patches; patch's output."""
    os.makedirs(os.path.join(tmp, os.path.dirname(ICE_C)))
    shutil.copy(source, os.path.join(tmp, ICE_C))
    return "".join(apply(tmp, patches))


class Recipes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.append = read(QCM_APPEND)

    def test_off_by_default(self):
        self.assertEqual(defaults()[SWITCH], "0")
        base = appended()
        self.assertEqual(base, appended(**{SWITCH: "0"}))
        self.assertEqual(base, appended(**{SWITCH: None}))
        self.assertEqual([f for f in base if f in [FRAGMENT] + PATCHES], [])
        self.assertEqual(contract(**{SWITCH: "0"}), contract())
        self.assertEqual([o for o in contract() if o in KCONFIG], [])

    # The fragment after the machine's others and the patches after every
    # other, the LPASS switch's too.
    def test_the_switch_takes_the_fragment_and_the_three_last(self):
        base = appended()
        self.assertEqual(appended(**{SWITCH: "1"}), base + [FRAGMENT] + PATCHES)
        self.assertEqual(appended(**{SWITCH: "1", "PHONE_QCM6490_LPASS_PM": "1"})[-4:], [FRAGMENT] + PATCHES)
        self.assertEqual(contract(**{SWITCH: "1"}), contract() + KCONFIG)
        files = sorted(f for f in os.listdir(os.path.join(QCM_KERNEL, "files")) if f.endswith(".patch"))
        self.assertEqual([f for f in files if f in PATCHES], PATCHES)

    def test_each_named_once_under_the_switch(self):
        for f in [FRAGMENT] + PATCHES:
            lines = [l for l in code(self.append).splitlines() if f in l]
            self.assertEqual(lines, ["SRC_URI:append:kario-qcm6490 = \"${@' file://%s' if d.getVar('%s') == '1' "
                                     "else ''}\"" % (f, SWITCH)])

    # UFS's crypto alone: the module has no eMMC (no MMC_CRYPTO), and the
    # block layer's inline encryption is meta-phone's phone-crypt.cfg.
    def test_the_fragment(self):
        text = read(os.path.join(QCM_KERNEL, "files", FRAGMENT))
        self.assertEqual(re.findall(r"(?m)^[^#\n].*$", text), ["CONFIG_SCSI_UFS_CRYPTO=y"])

    def test_the_switch_is_the_machines(self):
        users = []
        for path in glob.glob(os.path.join(ROOT, "meta-*", "**", "*"), recursive=True):
            if os.path.isfile(path) and not path.endswith(".patch"):
                with open(path, "rb") as f:
                    if SWITCH.encode() in f.read():
                        users.append(os.path.relpath(path, ROOT))
        self.assertEqual(sorted(users), sorted(os.path.relpath(p, ROOT) for p in
                                               (QCM_MACHINE, QCM_APPEND, os.path.join(QCM_KERNEL, "files", FRAGMENT))))

    def test_no_other_layer_takes_them(self):
        users = []
        for path in glob.glob(os.path.join(ROOT, "meta-*", "**", "*"), recursive=True):
            if os.path.isfile(path) and not path.startswith(QCM_LAYER + os.sep):
                with open(path, "rb") as f:
                    data = f.read()
                users += [os.path.relpath(path, ROOT) for p in [FRAGMENT] + PATCHES if p.encode() in data]
        self.assertEqual(users, [])

    def test_no_other_patch_of_the_layer_touches_ice_c(self):
        others = [p for p in named(self.append) if p.endswith(".patch") and p not in PATCHES and ICE_C in changed(p)]
        self.assertEqual(others, [])
        self.assertEqual([changed(p) for p in PATCHES], [[ICE_C], [ICE_C], [DTSI]])


class Patch(unittest.TestCase):
    def test_upstreams_backported(self):
        for p, (commit, title) in BACKPORTS.items():
            with self.subTest(patch=p):
                head = patch_text(p).split("\n---\n")[0]
                self.assertTrue(head.startswith("From %s Mon Sep 17 00:00:00 2001\n" % commit))
                self.assertIn("\nFrom: Manivannan Sadhasivam <manivannan.sadhasivam@oss.qualcomm.com>\n", head)
                self.assertEqual(subject(p), title)
                self.assertIn("\nSigned-off-by: Bjorn Andersson <andersson@kernel.org>\n", head)
                self.assertIn("\n[ Kario: on linux-yocto 6.18.54 (v6.18/standard/base at 8372c22a7d24),", head)
                self.assertIn(SWITCH, head)
                self.assertTrue(head.endswith("\nUpstream-Status: Backport [v7.2: %s]" % commit))

    def test_karios_own(self):
        head = patch_text(DTS_PATCH).split("\n---\n")[0]
        self.assertIn("\nFrom: The Kario Authors <dev@kario.invalid>\n", head)
        self.assertEqual(subject(DTS_PATCH), "arm64: dts: qcom: qcm6490-kario: Enable the inline crypto engine")
        self.assertIn("\n[ Kario: ", head)
        self.assertIn(SWITCH, head)
        self.assertRegex(head, r"\nUpstream-Status: Pending \[[^\n]*\]$")
        for p in PATCHES:
            self.assertNotRegex(patch_text(p), r"[\u4e00-\u9fff]")

    # The commits' hunks as they are, at 6.18.54's ice.c.
    def test_upstreams_hunks(self):
        b9ab, fix = BACKPORTS
        self.assertEqual(removed(b9ab), ["\t\treturn NULL;", "\t\treturn NULL;",
                                         " * Return: ICE pointer on success, NULL if there is no ICE data provided by the",
                                         " * consumer or ERR_PTR() on error.", "\tif (!IS_ERR_OR_NULL(ice)) {"])
        self.assertEqual(added(b9ab), ["\t\treturn ERR_PTR(-EOPNOTSUPP);", "\t\treturn ERR_PTR(-ENODEV);",
                                       " * Return: ICE pointer on success, ERR_PTR() on error.", "\tif (!IS_ERR(ice)) {"])
        self.assertEqual((removed(fix), added(fix)), (["\t\treturn ERR_PTR(-ENODEV);"], ["\t\treturn ERR_PTR(-EOPNOTSUPP);"]))
        self.assertTrue(file_blob(os.path.join(EXCERPT, "ice.c")).startswith(indexes(b9ab)[0][1]))
        self.assertEqual(indexes(b9ab)[0][2], indexes(fix)[0][1])

    # The engine's node enabled, between &i2c9 and &ipa; nothing else.
    def test_karios_hunk(self):
        self.assertEqual(removed(DTS_PATCH), [])
        lines = added(DTS_PATCH)
        self.assertEqual((lines[0], lines[-3:]), ("&ice {", ['\tstatus = "okay";', "};", ""]))
        self.assertNotRegex("\n".join(lines), r"(?m)^\t(?!status)[\w,-]+ =")
        self.assertRegex(patch_text(DTS_PATCH), r"\n \tstatus = \"okay\";\n };\n \n\+&ice \{\n(?:\+.*\n)+ &ipa \{\n")


class Code(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="qcom-ice-test.")
        cls.addClassCleanup(shutil.rmtree, cls.tmp)
        source = os.path.join(EXCERPT, "ice.c")
        ice_tree(os.path.join(cls.tmp, "pristine"), source, [])
        cls.out = ice_tree(os.path.join(cls.tmp, "patched"), source, list(BACKPORTS))
        cls.pristine = read(os.path.join(cls.tmp, "pristine", ICE_C))
        cls.patched = read(os.path.join(cls.tmp, "patched", ICE_C))
        cls.ufs = read(os.path.join(EXCERPT, "ufs-qcom.c"))

    def test_the_series_leaves_ice_c_as_the_patches_name(self):
        b9ab, fix = BACKPORTS
        self.assertTrue(file_blob(os.path.join(self.tmp, "patched", ICE_C)).startswith(indexes(fix)[0][2]))
        self.assertNotRegex(self.out, r"offset|fuzz")

    # ufs-qcom's init returns any error of the engine's but -EOPNOTSUPP,
    # which is UFS without inline encryption (no crypto capability, no
    # keyslots); -EPROBE_DEFER has the driver core try UFS again later.
    def test_ufs_qcom_takes_eopnotsupp_alone_as_no_inline_encryption(self):
        init = function(self.ufs, "static int ufs_qcom_ice_init(")
        self.assertIn("\tice = devm_of_qcom_ice_get(dev);\n\tif (ice == ERR_PTR(-EOPNOTSUPP)) {\n"
                      "\t\tdev_warn(dev, \"Disabling inline encryption support\\n\");\n\t\tice = NULL;\n\t}\n\n"
                      "\tif (IS_ERR_OR_NULL(ice))\n\t\treturn PTR_ERR_OR_ZERO(ice);\n\n\thost->ice = ice;\n", init)
        self.assertLess(init.index("host->ice = ice;"), init.index("hba->caps |= UFSHCD_CAP_CRYPTO;"))
        self.assertIn("\terr = ufs_qcom_ice_init(host);\n\tif (err)\n\t\tgoto out_variant_clear;\n",
                      function(self.ufs, "static int ufs_qcom_init("))

    # A TrustZone without the ICE SCM calls: 6.18's qcom_ice_create()
    # answers NULL, which qcom_ice_probe() stores as the engine, its probe
    # succeeding; of_qcom_ice_get() then answers UFS -EPROBE_DEFER at each
    # try, the engine's device never probing again.
    def test_without_them_ufs_waits_for_ever(self):
        create = function(self.pristine, "static struct qcom_ice *qcom_ice_create(")
        self.assertIn("\tif (!qcom_scm_ice_available()) {\n\t\tdev_warn(dev, \"ICE SCM interface not found\\n\");\n"
                      "\t\treturn NULL;\n\t}\n", create)
        probe = function(self.pristine, "static int qcom_ice_probe(")
        self.assertIn("\tengine = qcom_ice_create(&pdev->dev, base);\n\tif (IS_ERR(engine)) {", probe)
        self.assertTrue(probe.endswith("\txa_store(&ice_handles, phandle, engine, GFP_KERNEL);\n\n\treturn 0;\n}\n"))
        get = function(self.pristine, "static struct qcom_ice *of_qcom_ice_get(")
        self.assertIn("\tice = xa_load(&ice_handles, pdev->dev.of_node->phandle);\n\tif (IS_ERR_OR_NULL(ice)) {\n"
                      "\t\tplatform_device_put(pdev);\n\t\tif (!ice)\n\t\t\treturn ERR_PTR(-EPROBE_DEFER);\n", get)

    # With them: -EOPNOTSUPP, stored and answered to UFS; no NULL left for
    # UFS but the ICE device's not yet probed (-EPROBE_DEFER, until it has).
    def test_with_them_ufs_comes_up_without_inline_encryption(self):
        create = function(self.patched, "static struct qcom_ice *qcom_ice_create(")
        self.assertIn("\tif (!qcom_scm_ice_available()) {\n\t\tdev_warn(dev, \"ICE SCM interface not found\\n\");\n"
                      "\t\treturn ERR_PTR(-EOPNOTSUPP);\n\t}\n", create)
        self.assertIn("\tif (!qcom_ice_check_supported(engine))\n\t\treturn ERR_PTR(-EOPNOTSUPP);\n", create)
        probe = function(self.patched, "static int qcom_ice_probe(")
        self.assertIn("\tif (IS_ERR(engine)) {\n\t\t/* Store the error pointer for devm_of_qcom_ice_get() */\n"
                      "\t\txa_store(&ice_handles, phandle, engine, GFP_KERNEL);\n\t\treturn PTR_ERR(engine);\n\t}\n", probe)
        get = function(self.patched, "static struct qcom_ice *of_qcom_ice_get(")
        self.assertIn("\t\tif (!ice)\n\t\t\treturn ERR_PTR(-EPROBE_DEFER);\n\t\telse\n\t\t\treturn ice;\n", get)
        self.assertIn("\tif (!node)\n\t\treturn ERR_PTR(-EOPNOTSUPP);\n", get)
        devm = function(self.patched, "struct qcom_ice *devm_of_qcom_ice_get(")
        self.assertIn("\tice = of_qcom_ice_get(dev);\n\tif (!IS_ERR(ice)) {\n\t\t*dr = ice;\n\t\tdevres_add(dev, dr);", devm)
        for f in (create, get, devm):
            self.assertNotIn("return NULL;", f)

    # The engine's node disabled (the series of 2026-08, should a board's
    # tree not enable it): no device for the phandle, -ENODEV, with the
    # patches or without; UFS's probe fails. 0022 enables it.
    def test_a_disabled_engine_fails_ufs(self):
        for text in (self.pristine, self.patched):
            get = function(text, "static struct qcom_ice *of_qcom_ice_get(")
            self.assertIn("\tpdev = of_find_device_by_node(node);\n\tif (!pdev) {\n"
                          "\t\tdev_err(dev, \"Cannot find device node %s\\n\", node->name);\n\t\treturn ERR_PTR(-ENODEV);", get)


class Kario(unittest.TestCase):
    def setUp(self):
        if not KARIO:
            self.skipTest("no kario checkout")

    def test_its_kernel_tree_is_the_excerpts_commit(self):
        ks = read(os.path.join(KARIO, "tools", "kernel-src.py"))
        self.assertEqual(re.search(r'(?m)^COMMIT = "([^"]*)"', ks).group(1), QCM_REV,
                         "kario's linux-yocto moved: copy its lines into tests/qcomice/linux-yocto-6.18/")
        self.assertEqual(re.search(r'(?m)^RECIPE = "([^"]*)"', ks).group(1), QCM_RECIPE)

    # Every Kario kernel's: what SCSI_UFS_CRYPTO depends on, and fscrypt's
    # inline encryption; the CPU's fallback for QEMU alone.
    def test_its_crypt_fragment(self):
        d = os.path.join(KARIO, "yocto", "meta-phone", "recipes-kernel", "linux")
        cfg = read(os.path.join(d, "files", "phone-crypt.cfg")).splitlines()
        for o in ("CONFIG_FS_ENCRYPTION=y", "CONFIG_FS_ENCRYPTION_INLINE_CRYPT=y", "CONFIG_BLK_INLINE_ENCRYPTION=y"):
            self.assertIn(o, cfg)
        inc = code(read(os.path.join(d, "phone-kernel.inc")))
        self.assertRegex(inc, r'(?m)^SRC_URI \+= "file://phone-crypt\.cfg"$')
        self.assertRegex(inc, r'(?m)^SRC_URI:append:qemuarm64 = " file://phone-crypt-sim\.cfg"$')
        self.assertNotIn("qemuarm64", code(read(QCM_MACHINE)).split("MACHINEOVERRIDES", 1)[1].split("\n", 1)[0])

    # Its patch check: a file named in inline Python is named.
    def test_its_patch_check_counts_the_switchs_files(self):
        check = read(os.path.join(KARIO, "scripts", "yocto-check.py"))
        self.assertIn('v = re.sub(r"\\$\\{@[^}]*\\}", lambda m: " ".join(re.findall(r"file://[^\\s\'\\"]+", '
                      'm.group(0))), v)', check)

    # Its SKU check reads the contract's options as before: the switch's
    # are behind a variable it skips.
    def test_its_sku_check_reads_the_contract_as_before(self):
        prog = ("import json, sys; sys.path.insert(0, sys.argv[1]); import sku; "
                "print(json.dumps(sku.required_kconfig(open(sys.argv[2]).read())))")
        out = subprocess.run([sys.executable, "-c", prog, os.path.join(KARIO, "tools"), QCM_MACHINE],
                             capture_output=True, text=True, check=True).stdout
        self.assertEqual(json.loads(out), dict(o.split("=", 1) for o in contract() if o.startswith("CONFIG_")))


class Qcm6490Tree(unittest.TestCase):
    def setUp(self):
        if not LINUX:
            self.skipTest("no Linux tree at 6.18 given")

    def source(self, path):
        return read(os.path.join(LINUX, path))

    def test_it_is_6_18_54(self):
        self.assertEqual(".".join(kernel_version(LINUX)), QCM_VERSION)

    def test_the_excerpts_are_the_trees_lines(self):
        self.assertEqual(read(os.path.join(EXCERPT, "ice.c")), self.source(ICE_C))
        for name, (path, ranges) in EXCERPTS.items():
            lines = self.source(path).splitlines(True)
            want = "\n".join("".join(lines[a - 1:b]) for a, b in ranges)
            self.assertTrue(read(os.path.join(EXCERPT, name)).endswith("\n\n" + want), name)

    def test_the_backports_apply_to_its_ice_c_exactly(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertNotRegex(ice_tree(tmp, os.path.join(LINUX, ICE_C), list(BACKPORTS)), r"offset|fuzz")

    def test_its_kconfig(self):
        core = self.source("drivers/ufs/core/Kconfig")
        self.assertIn("config SCSI_UFS_CRYPTO\n\tbool \"UFS Crypto Engine Support\"\n\tdepends on BLK_INLINE_ENCRYPTION\n", core)
        host = self.source("drivers/ufs/host/Kconfig")
        ufs_qcom = host[host.index("config SCSI_UFS_QCOM\n"):]
        self.assertIn("\tselect QCOM_INLINE_CRYPTO_ENGINE if SCSI_UFS_CRYPTO\n", ufs_qcom[:ufs_qcom.index("\thelp\n")])
        soc = self.source("drivers/soc/qcom/Kconfig")
        self.assertIn("config QCOM_INLINE_CRYPTO_ENGINE\n\ttristate\n\tselect QCOM_SCM\n", soc)
        self.assertNotIn("MMC_CRYPTO", self.source("arch/arm64/configs/defconfig"))
        self.assertNotIn("SCSI_UFS_CRYPTO", self.source("arch/arm64/configs/defconfig"))

    # The backports change what every consumer gets: each takes
    # -EOPNOTSUPP as no inline encryption.
    def test_every_consumer_takes_eopnotsupp(self):
        users = subprocess.run(["git", "-C", LINUX, "grep", "-l", "devm_of_qcom_ice_get(", "--", "drivers"],
                               capture_output=True, text=True, check=True).stdout.split()
        self.assertEqual(sorted(users), sorted([ICE_C, UFS_QCOM_C, "drivers/mmc/host/sdhci-msm.c"]))
        for path in users:
            if path != ICE_C:
                self.assertRegex(self.source(path), r"ice = devm_of_qcom_ice_get\(dev\);\n\tif \(ice == ERR_PTR\(-EOPNOTSUPP\)\) \{",
                                 path)

    # A TrustZone that lists the calls and refuses them: UFS's start-up
    # evicts every keyslot without looking at the result; a refused program
    # fails the request needing that key (fscrypt's file on a mount with
    # inlinecrypt), not the host; after a host reset each key in a slot is
    # programmed again, a refusal a warning.
    def test_a_refused_keyslot_fails_that_io_alone(self):
        init = function(self.source("drivers/ufs/core/ufshcd-crypto.c"), "void ufshcd_init_crypto(")
        self.assertIn("\tfor (slot = 0; slot < hba->crypto_profile.num_slots; slot++)\n"
                      "\t\thba->crypto_profile.ll_ops.keyslot_evict(&hba->crypto_profile,\n", init)
        profile = self.source("block/blk-crypto-profile.c")
        get = function(profile, "blk_status_t blk_crypto_get_keyslot(")
        self.assertIn("\terr = profile->ll_ops.keyslot_program(profile, key, slot_idx);\n\tif (err) {\n"
                      "\t\twake_up(&profile->idle_slots_wait_queue);\n\t\tblk_crypto_hw_exit(profile);\n"
                      "\t\treturn errno_to_blk_status(err);\n", get)
        again = function(profile, "void blk_crypto_reprogram_all_keys(")
        self.assertIn("\t\terr = profile->ll_ops.keyslot_program(profile, key, slot);\n\t\tWARN_ON(err);\n", again)
        enable = function(self.source("drivers/ufs/core/ufshcd-crypto.c"), "bool ufshcd_crypto_enable(")
        self.assertIn("\tblk_crypto_reprogram_all_keys(&hba->crypto_profile);\n", enable)

    def test_the_socs_engine_is_enabled_and_named_by_ufs(self):
        dtsi = self.source(SC7280)
        self.assertEqual(re.findall(r"qcom,ice = <&(\w+)>;", dtsi), ["ice"])
        node = dtsi[dtsi.index("\t\tice: crypto@1d88000 {\n"):]
        self.assertNotIn("status", node[:node.index("\n\t\t};\n")])


if __name__ == "__main__":
    while len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        arg = sys.argv.pop(1)
        if os.path.isfile(os.path.join(arg, "tools", "kernel-src.py")):
            KARIO = os.path.abspath(arg)
        elif os.path.isfile(os.path.join(arg, "Makefile")) and kernel_version(arg)[0] == "6.18":
            LINUX = arg
        else:
            sys.exit("%s: neither a kario checkout nor a Linux tree at 6.18" % arg)
    unittest.main()
