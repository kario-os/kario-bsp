#!/usr/bin/env python3
"""Tests of abl-kario's host side: the OEMPublicKey generator, the recipe's
patches, the compile-only check's output checks and abl-build.sh's
refusals. The build itself is make abl-check (docker, network)."""
import base64
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import abl_check  # noqa: E402

pubkey = abl_check.pubkey
FILES = os.path.join(abl_check.ABL, "files")
AOSP = os.path.join(abl_check.ROOT, "scripts", "testdata", "aosp-testkey_rsa4096.pub.pem")
# sha256 of the OEMPublicKey array ABL carries at the recipe's tag (AOSP's
# test key, the one this repository's testdata holds the public half of).
ABL_TAG_KEY_SHA256 = "7728e30f50bfa5cea165f473175a08803f6a8346642b5aa10913e9d9e6defef6"


def aosp_pem():
    with open(AOSP, encoding="ascii") as f:
        return f.read()


def pem(kind, der):
    body = base64.encodebytes(der).decode()
    return f"-----BEGIN {kind}-----\n{body}-----END {kind}-----\n"


def pem_der(text):
    return base64.b64decode("".join(l for l in text.splitlines() if not l.startswith("-----")))


class PublicKey(unittest.TestCase):
    def test_the_key_abl_ships_comes_out_byte_for_byte(self):
        blob = pubkey.avb_public_key(pubkey.modulus(aosp_pem()))
        self.assertEqual(len(blob), 8 + 2 * 512)
        self.assertEqual(hashlib.sha256(blob).hexdigest(), ABL_TAG_KEY_SHA256)

    def test_pkcs1_gives_the_same_key(self):
        spki = pem_der(aosp_pem())
        _, body, _ = pubkey.der(spki)
        bits = pubkey.children(body)[1][1]
        rsa = pem("RSA PUBLIC KEY", bits[1:])
        self.assertEqual(pubkey.modulus(rsa), pubkey.modulus(aosp_pem()))

    def test_a_private_key_is_refused(self):
        kind = "RSA " + "PRIVATE KEY"
        with self.assertRaisesRegex(pubkey.KeyError_, "never a private one"):
            pubkey.modulus(pem(kind, b"\x30\x00"))

    def test_sizes_avb_does_not_take_are_refused(self):
        with self.assertRaisesRegex(pubkey.KeyError_, "a 1024-bit key"):
            pubkey.avb_public_key((1 << 1023) + 1)

    def test_a_damaged_key_is_refused(self):
        der = bytearray(pem_der(aosp_pem()))
        der[5] ^= 0xFF
        with self.assertRaises(pubkey.KeyError_):
            pubkey.modulus(pem("PUBLIC KEY", bytes(der[:40])))

    def test_the_header_holds_the_key(self):
        blob = pubkey.avb_public_key(pubkey.modulus(aosp_pem()))
        text = pubkey.header(blob, "avb.pub.pem")
        self.assertIn("static const char OEMPublicKey[] = {", text)
        got = bytes(int(x, 16) for x in re.findall(r"0x([0-9a-f]{2}),", text))
        self.assertEqual(got, blob)

    def test_the_command_line(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "OEMPublicKey.h")
            r = subprocess.run([sys.executable, os.path.join(FILES, "abl-pubkey.py"), AOSP, out])
            self.assertEqual(r.returncode, 0)
            bad = os.path.join(d, "bad.pem")
            with open(bad, "w") as f:
                f.write("not a key\n")
            r = subprocess.run([sys.executable, os.path.join(FILES, "abl-pubkey.py"), bad],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 1)
            self.assertIn("no PEM block", r.stderr)


class Recipe(unittest.TestCase):
    def setUp(self):
        self.rec = abl_check.abl_recipe()

    def test_the_source_is_pinned(self):
        self.assertEqual(self.rec["url"], "https://git.codelinaro.org/clo/la/abl/tianocore/edk2.git")
        self.assertRegex(self.rec["tag"], r"^LA\.UM\.9\.14\.[0-9.r-]+QCM6490")
        self.assertRegex(self.rec["rev"], r"^[0-9a-f]{40}$")

    def test_every_patch_is_applied_in_order(self):
        on_disk = sorted(n for n in os.listdir(FILES) if n.endswith(".patch"))
        self.assertEqual(self.rec["patches"], on_disk)
        self.assertEqual([p[:4] for p in on_disk], [f"{i:04d}" for i in range(1, len(on_disk) + 1)])
        for f in self.rec["files"]:
            self.assertTrue(f == "policy" or os.path.exists(os.path.join(FILES, f)), f)

    def test_the_patches_are_bsd_and_name_no_product(self):
        for p in self.rec["patches"]:
            with open(os.path.join(FILES, p), encoding="utf-8") as f:
                text = f.read()
            self.assertIn("SPDX-License-Identifier: BSD-3-Clause", text.split("\n---\n")[0], p)
            for line in text.splitlines():
                if line.startswith("diff --git "):
                    self.assertRegex(line, r"^diff --git a/(QcomModulePkg/|BaseTools/Source/C/GenFw/)", p)
            # Every QCM6490 product's build takes them as they are.
            self.assertNotRegex(text.lower(), r"\bbiz\b|business", p)

    def test_the_key_is_in_the_task_hash(self):
        # bitbake hashes only the file-checksums marked True: with False the
        # shared sstate hands one build directory an ABL built with another's
        # key (kario's yocto-check, unhashed_keys).
        with open(self.rec["path"], encoding="utf-8") as f:
            sums = " ".join(re.findall(r'^do_configure\[file-checksums\] \+= "([^"]*)"', f.read(), re.M)).split()
        self.assertIn("${PHONE_AVB_PUBKEY}:True", sums)
        self.assertEqual([s for s in sums if s.endswith(":False")], [])

    def test_the_fetch_takes_the_tag_alone(self):
        # The repository holds every LA release's branches and tags (some
        # 13,000 refs), all of which bitbake's mirror of it would fetch.
        self.assertEqual(abl_check.recipe_vars(self.rec["path"]).get("BB_GIT_SHALLOW"), "1")

    def test_no_c_library_or_gcc_for_the_machines_tune(self):
        # Freestanding firmware: with the default dependencies a machine
        # with a tune of its own built glibc and GCC's runtime for nothing.
        v = abl_check.recipe_vars(self.rec["path"])
        self.assertEqual(v.get("INHIBIT_DEFAULT_DEPS"), "1")
        self.assertIn("virtual/cross-binutils", v["DEPENDS"].split())

    def test_basetools_get_the_build_hosts_tools(self):
        # BaseTools' makefiles take AR (CC, CXX) from the environment, where
        # bitbake exports the target's.
        with open(self.rec["path"], encoding="utf-8") as f:
            body = re.search(r"^do_compile \(\) \{\n(.*?)^\}", f.read(), re.M | re.S).group(1)
        for var in ("CC", "CXX", "AR"):
            self.assertIn(f'{var}="${{BUILD_{var}}}"', body)

    def test_python2_is_pinned(self):
        py2 = abl_check.python2_recipe()
        self.assertEqual(py2["url"], f"https://www.python.org/ftp/python/{py2['pv']}/Python-{py2['pv']}.tar.xz")
        self.assertRegex(py2["sha256"], r"^[0-9a-f]{64}$")

    def test_the_series_boots_the_designed_partition_table(self):
        # kario docs/43 §8.8.3: no dtbo, one device tree without Qualcomm's
        # ids. make abl-check runs the same rules on the patched tree.
        src = abl_check.series_sources(self.rec["patches"])
        self.assertEqual(abl_check.check_source(src), [])
        self.assertNotIn("loaded partitions %d, requested %d", src[abl_check.VERIFIED_BOOT])

    def test_the_series_counts_no_try_for_a_charger_boot(self):
        # kario docs/43 §8.4: the try count and androidboot.mode=charger go
        # by one answer. make abl-check runs the same rule on the patched
        # tree, where it also sees FindBootableSlot spend tries only where
        # IsABRetryCountUpdateRequired allows.
        src = abl_check.series_sources(self.rec["patches"])
        self.assertEqual(abl_check.check_charger(src), [])

    def test_every_charger_power_on_is_charger_mode(self):
        # kario docs/28 §10: whatever devinfo says, but not a rescue boot;
        # fastboot's off-mode-charge says so. make abl-check runs the same
        # rule on the patched tree.
        src = abl_check.series_sources(self.rec["patches"])
        self.assertIn("KarioChargerBoot (VOID)", src[abl_check.KARIO_ABL])
        self.assertEqual(abl_check.check_charger_power_on(src), [])


# ABL's own code at the recipe's tag, where it decides on dtbo and the
# device tree (shortened).
STOCK_VERIFIED_BOOT = """\
    if (HeaderVersion == BOOT_HEADER_VERSION_ZERO ||
        HeaderVersion >= BOOT_HEADER_VERSION_THREE) {
       AddRequestedPartition (RequestedPartitionAll, IMG_DTBO);
       NumRequestedPartition += 1;
    }
    if (!Info->NumLoadedImages) {
      AddRequestedPartition (RequestedPartitionAll, IMG_BOOT);
      NumRequestedPartition += 1;
    }

    AddRequestedPartition (RequestedPartitionAll, IMG_DTBO);
    NumRequestedPartition += 1;
  if (Info->NumLoadedImages < NumRequestedPartition) {
"""
STOCK_BOOT_LINUX = """\
  DtboImgInvalid = LoadAndValidateDtboImg (Info, BootParamlistPtr);
  if (!DtboImgInvalid) {
    Dtb = DeviceTreeAppended (ImageBuffer,
  } else {
    SocDtb = GetSocDtb (ImageBuffer,
"""
PATCHED_VERIFIED_BOOT = """\
    if ((HeaderVersion == BOOT_HEADER_VERSION_ZERO ||
         HeaderVersion >= BOOT_HEADER_VERSION_THREE) &&
        KarioSlotHasDtbo (Info->MultiSlotBoot)) {
       AddRequestedPartition (RequestedPartitionAll, IMG_DTBO);
    }
    if (KarioSlotHasDtbo (Info->MultiSlotBoot)) {
      AddRequestedPartition (RequestedPartitionAll, IMG_DTBO);
    }
  if (KarioVbmetaDescribes (SlotData, "dtbo")) {
  if (Info->NumLoadedImages < NumRequiredPartition) {
"""
PATCHED_BOOT_LINUX = """\
  OnlyDtb = KarioOnlyDtb (ImageBuffer,
  } else if (!DtboImgInvalid) {
    Dtb = DeviceTreeAppended (ImageBuffer,
  } else {
    SocDtb = OnlyDtb ? OnlyDtb : GetSocDtb (ImageBuffer,
"""

# ABL's own code at the recipe's tag where a slot on trial spends a try
# and where the command line gets androidboot.mode=charger (shortened):
# each asks the PMIC and devinfo for itself.
STOCK_LINUX_LOADER = """\
BOOLEAN IsABRetryCountUpdateRequired (VOID)
{
  BOOLEAN BatteryStatus;

  /* Check power off charging */
  TargetPauseForBatteryCharge (&BatteryStatus);

  if ((BatteryStatus &&
       IsChargingScreenEnable ()) ||
       BootIntoFastboot ||
       BootIntoRecovery) {
    return FALSE;
"""
STOCK_UPDATE_CMDLINE = """\
  TargetPauseForBatteryCharge (&BatteryStatus);

  if (FfbmStr && FfbmStr[0] != '\\0') {
    CmdLineLen += AsciiStrLen (FfbmStr);
  } else if (BatteryStatus &&
             IsChargingScreenEnable () &&
             !Recovery) {
    PauseAtBootUp = 1;
"""
STOCK_PARTITION_TABLE = """\
  } else if (Unbootable == 0 && BootSuccess == 0 && RetryCount > 0) {
    if ((!IsABRetryCountDisabled () &&
        !IsBootDevImage ()) &&
      IsABRetryCountUpdateRequired ()) {
      RetryCount--;
"""
PATCHED_LINUX_LOADER = """\
BOOLEAN IsABRetryCountUpdateRequired (VOID)
{
  if (KarioChargerBoot () ||
       BootIntoFastboot ||
       BootIntoRecovery) {
    return FALSE;
"""
PATCHED_UPDATE_CMDLINE = """\
  if (FfbmStr && FfbmStr[0] != '\\0') {
    CmdLineLen += AsciiStrLen (FfbmStr);
  } else if (KarioChargerBoot () &&
             !Recovery) {
    PauseAtBootUp = 1;
"""
# KarioChargerBoot as abl-kario's 0009 left it (shortened): devinfo's
# charger screen, FALSE on a fresh devinfo, still decided.
KARIO_ABL_0009 = """\
BOOLEAN
KarioChargerBoot (VOID)
{
  BOOLEAN BatteryStatus = FALSE;

  if (ChargerRead)
    return Charger;
  ChargerRead = TRUE;
  TargetPauseForBatteryCharge (&BatteryStatus);
  Charger = BatteryStatus && IsChargingScreenEnable ();
  return Charger;
}
"""
PATCHED_KARIO_ABL = """\
BOOLEAN
KarioChargerBoot (VOID)
{
  if (!ChargerRead) {
    ChargerRead = TRUE;
    TargetPauseForBatteryCharge (&Charger);
  }
  return Charger && !Rescue;
}
"""
# Where ABL's fastboot says whether it starts charger mode (shortened).
STOCK_FASTBOOT_CMDS = """\
STATIC VOID UpdateGetVarVariable (VOID)
{
  AsciiSPrint (ChargeScreenEnable, sizeof (ChargeScreenEnable), "%d",
               IsChargingScreenEnable ());
  AsciiSPrint (OffModeCharge, sizeof (OffModeCharge), "%d",
               IsChargingScreenEnable ());
}
"""
PATCHED_FASTBOOT_CMDS = STOCK_FASTBOOT_CMDS.replace("IsChargingScreenEnable ()", "TRUE")


class Source(unittest.TestCase):
    def check(self, vb, bl, ll=PATCHED_LINUX_LOADER, uc=PATCHED_UPDATE_CMDLINE, pt=None, ka=PATCHED_KARIO_ABL,
              fb=PATCHED_FASTBOOT_CMDS):
        files = {abl_check.VERIFIED_BOOT: vb, abl_check.BOOT_LINUX: bl, abl_check.LINUX_LOADER: ll,
                 abl_check.UPDATE_CMDLINE: uc, abl_check.KARIO_ABL: ka, abl_check.FASTBOOT_CMDS: fb}
        if pt is not None:
            files[abl_check.PARTITION_TABLE] = pt
        return abl_check.check_source(files)

    def test_the_patched_code_passes(self):
        self.assertEqual(self.check(PATCHED_VERIFIED_BOOT, PATCHED_BOOT_LINUX), [])

    def test_abls_own_code_is_named(self):
        errs = "\n".join(self.check(STOCK_VERIFIED_BOOT, STOCK_BOOT_LINUX))
        self.assertIn("VerifiedBoot.c:3: dtbo requested where the slot may have none", errs)
        self.assertIn("VerifiedBoot.c:11: dtbo requested where the slot may have none", errs)
        self.assertIn("a dtbo the vbmeta does not describe still stops the boot", errs)
        self.assertIn("only device tree still goes through ABL's matching", errs)

    def test_a_new_place_requesting_dtbo_is_named(self):
        # What a newer ABL tag could add, not under Kario's condition.
        vb = PATCHED_VERIFIED_BOOT + "  if (Info->BootIntoFastboot) {\n" \
            "    AddRequestedPartition (RequestedPartitionAll, IMG_DTBO);\n  }\n"
        errs = self.check(vb, PATCHED_BOOT_LINUX)
        self.assertEqual(errs, [f"{abl_check.VERIFIED_BOOT}:12: dtbo requested where the slot may have none"])

    def test_the_old_count_still_stopping_the_boot_is_caught(self):
        vb = PATCHED_VERIFIED_BOOT + "  if (Info->NumLoadedImages < NumRequestedPartition) {\n"
        self.assertIn("still stops the boot", "\n".join(self.check(vb, PATCHED_BOOT_LINUX)))

    def test_matching_before_the_only_device_tree_is_caught(self):
        bl = "    Dtb = DeviceTreeAppended (ImageBuffer,\n" + PATCHED_BOOT_LINUX
        self.assertIn("still goes through ABL's matching", "\n".join(self.check(PATCHED_VERIFIED_BOOT, bl)))
        bl = PATCHED_BOOT_LINUX.replace("OnlyDtb ? OnlyDtb : ", "")
        self.assertIn("still goes through ABL's matching", "\n".join(self.check(PATCHED_VERIFIED_BOOT, bl)))

    def test_charger_mode_asked_twice_is_named(self):
        errs = self.check(PATCHED_VERIFIED_BOOT, PATCHED_BOOT_LINUX, STOCK_LINUX_LOADER, STOCK_UPDATE_CMDLINE)
        self.assertEqual(errs, [f"{abl_check.LINUX_LOADER}: IsABRetryCountUpdateRequired does not go by KarioChargerBoot: "
                                "a charger-mode boot may spend a try",
                                f"{abl_check.UPDATE_CMDLINE}:8: androidboot.mode=charger does not go by KarioChargerBoot"])
        # Only one of the two: the count and the command line could part.
        errs = self.check(PATCHED_VERIFIED_BOOT, PATCHED_BOOT_LINUX, uc=STOCK_UPDATE_CMDLINE)
        self.assertEqual(errs, [f"{abl_check.UPDATE_CMDLINE}:8: androidboot.mode=charger does not go by KarioChargerBoot"])
        errs = self.check(PATCHED_VERIFIED_BOOT, PATCHED_BOOT_LINUX, uc="")
        self.assertIn("nothing puts androidboot.mode=charger on the command line", "\n".join(errs))

    def test_a_try_spent_outside_the_rule_is_named(self):
        # What a newer ABL tag could add: a try spent where
        # IsABRetryCountUpdateRequired does not decide.
        self.assertEqual(self.check(PATCHED_VERIFIED_BOOT, PATCHED_BOOT_LINUX, pt=STOCK_PARTITION_TABLE), [])
        pt = STOCK_PARTITION_TABLE.replace("IsABRetryCountUpdateRequired ()", "TRUE")
        self.assertEqual(self.check(PATCHED_VERIFIED_BOOT, PATCHED_BOOT_LINUX, pt=pt),
                         [f"{abl_check.PARTITION_TABLE}:5: a try spent where IsABRetryCountUpdateRequired does not decide"])

    def test_a_charger_boot_asking_devinfo_is_named(self):
        devinfo = (f"{abl_check.KARIO_ABL}: KarioChargerBoot asks devinfo's charger screen: a fresh phone never "
                   "starts charger mode")
        rescue = (f"{abl_check.KARIO_ABL}: KarioChargerBoot does not give way to a rescue boot: kario.rescue=1 and "
                  "androidboot.mode=charger both")
        self.assertEqual(self.check(PATCHED_VERIFIED_BOOT, PATCHED_BOOT_LINUX, ka=KARIO_ABL_0009), [devinfo, rescue])
        ka = PATCHED_KARIO_ABL.replace(" && !Rescue", "")
        self.assertEqual(self.check(PATCHED_VERIFIED_BOOT, PATCHED_BOOT_LINUX, ka=ka), [rescue])
        ka = PATCHED_KARIO_ABL.replace("!Rescue", "!KarioIsRescue () && IsChargingScreenEnable ()")
        self.assertEqual(self.check(PATCHED_VERIFIED_BOOT, PATCHED_BOOT_LINUX, ka=ka), [devinfo])
        self.assertEqual(self.check(PATCHED_VERIFIED_BOOT, PATCHED_BOOT_LINUX, ka=""),
                         [f"{abl_check.KARIO_ABL}: no KarioChargerBoot"])

    def test_fastboot_saying_devinfos_flag_is_named(self):
        errs = self.check(PATCHED_VERIFIED_BOOT, PATCHED_BOOT_LINUX, fb=STOCK_FASTBOOT_CMDS)
        said = "fastboot's off-mode-charge or charger-screen-enabled says devinfo's flag, not what ABL does"
        self.assertEqual(errs, [f"{abl_check.FASTBOOT_CMDS}:3: {said}", f"{abl_check.FASTBOOT_CMDS}:5: {said}"])
        fb = '  AsciiSPrint (OffModeCharge, sizeof (OffModeCharge), "%d", IsChargingScreenEnable ());\n'
        self.assertEqual(self.check(PATCHED_VERIFIED_BOOT, PATCHED_BOOT_LINUX, fb=fb),
                         [f"{abl_check.FASTBOOT_CMDS}:1: {said}"])


class Series(unittest.TestCase):
    # The files as the patches show them, for the rules without the tree.
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def series(self, *patches):
        names = []
        for n, body in enumerate(patches, 1):
            names.append(os.path.join(self.tmp, f"{n:04d}.patch"))
            with open(names[-1], "w", encoding="utf-8") as f:
                f.write(f"Subject: [PATCH] {n}\n---\n{body}-- \n2.43.0\n\n")
        return abl_check.series_sources(names)

    CREATED = ("diff --git a/K.c b/K.c\nnew file mode 100644\n--- /dev/null\n+++ b/K.c\n"
               "@@ -0,0 +1,4 @@\n+a\n+b\n+c\n+d\n")
    STOCK = ("diff --git a/S.c b/S.c\n--- a/S.c\n+++ b/S.c\n@@ -10,3 +10,3 @@\n x\n-y\n+Y\n z\n"
             "@@ -20,3 +20,3 @@\n p\n-q\n+Q\n r\n")

    def test_a_later_patch_changes_what_an_earlier_one_shows(self):
        # S.c's second and third hunks count their lines before the first
        # one added a line.
        later = ("diff --git a/K.c b/K.c\n--- a/K.c\n+++ b/K.c\n@@ -2,2 +2,3 @@\n-b\n+B\n+b2\n c\n"
                 "diff --git a/S.c b/S.c\n--- a/S.c\n+++ b/S.c\n@@ -11,2 +11,3 @@\n-Y\n+YY\n+Y2\n z\n"
                 "@@ -21 +22 @@\n-Q\n+QQ\n@@ -30,0 +32 @@\n+w\n")
        src = self.series(self.CREATED + self.STOCK, later)
        self.assertEqual(src["K.c"], "a\nB\nb2\nc\nd")
        self.assertEqual(src["S.c"], "\nx\nYY\nY2\nz\n\np\nQQ\nr\n\nw")

    def test_a_hunk_that_does_not_fit_is_refused(self):
        later = "diff --git a/K.c b/K.c\n--- a/K.c\n+++ b/K.c\n@@ -2,1 +2,1 @@\n-x\n+X\n"
        with self.assertRaisesRegex(abl_check.CheckError, r"0002\.patch: the hunk at K\.c:2 does not fit"):
            self.series(self.CREATED, later)

    def test_a_hunk_that_ends_early_is_refused(self):
        short = "diff --git a/S.c b/S.c\n--- a/S.c\n+++ b/S.c\n@@ -10,3 +10,3 @@\n x\n-y\n"
        with self.assertRaisesRegex(abl_check.CheckError, r"0001\.patch: a hunk of S\.c ends early"):
            self.series(short)


# ABL's DrawUI.c at the recipe's tag where it sizes and draws (shortened):
# the boot logo's backup and restore, the layout, the menus drawn straight
# onto the screen.
STOCK_DRAW_UI = """\
EFI_STATUS BackUpBootLogoBltBuffer (VOID)
{
  Width = GetResolutionWidth ();
  GraphicsOutputProtocol->Blt (GraphicsOutputProtocol, LogoBlt, EfiBltVideoToBltBuffer,
}
VOID RestoreBootLogoBitBuffer (VOID)
{
  Width = GetResolutionWidth ();
  GraphicsOutputProtocol->Blt (GraphicsOutputProtocol, LogoBlt, EfiBltBufferToVideo,
}

STATIC UINT32 GetDisplayMode  (VOID)
STATIC UINT32 GetMaxRow (VOID)
STATIC UINT32 GetMaxFontCount (VOID)
STATIC VOID
SetBltBuffer (EFI_IMAGE_OUTPUT *BltBuffer)
  BltBuffer->Image.Screen = GraphicsOutputProtocol;
EFI_STATUS
DrawMenu (MENU_MSG_INFO *TargetMenu, UINT32 *pHeight)
  Status = gHiiFont->StringToImage (
      EFI_HII_DIRECT_TO_SCREEN | EFI_HII_OUT_FLAG_WRAP, FontMessage,
      &RowInfoArray, &RowInfoArraySize, NULL);
"""
CANVAS_DRAW_UI = """\
#ifdef KARIO_ABL_ROTATE_CW
#define GetResolutionWidth GetCanvasWidth
#define GetResolutionHeight GetCanvasHeight
STATIC EFI_STATUS
ReadCanvas (UINT32 Width, UINT32 Height)
      GraphicsOutputProtocol, PanelBlt, EfiBltVideoToBltBuffer, 0, 0, 0, 0,
STATIC EFI_STATUS
ShowCanvas (UINT32 Width, UINT32 Height)
      GraphicsOutputProtocol, PanelBlt, EfiBltBufferToVideo, 0, 0, 0, 0,
#endif
"""
PATCHED_DRAW_UI = STOCK_DRAW_UI.replace(
    "\nSTATIC UINT32 GetDisplayMode", "\n" + CANVAS_DRAW_UI + "STATIC UINT32 GetDisplayMode").replace(
    "      EFI_HII_DIRECT_TO_SCREEN | EFI_HII_OUT_FLAG_WRAP, FontMessage,\n",
    "#ifdef KARIO_ABL_ROTATE_CW\n      EFI_HII_OUT_FLAG_WRAP, FontMessage,\n#else\n"
    "      EFI_HII_DIRECT_TO_SCREEN | EFI_HII_OUT_FLAG_WRAP, FontMessage,\n#endif\n")
ROTATE = "KARIO_ABL_ROTATE_CW"


class Rotation(unittest.TestCase):
    def check(self, text, original=None):
        return abl_check.check_rotation(text, ROTATE, original)

    def test_the_recipe_names_the_define(self):
        self.assertEqual(abl_check.abl_recipe()["rotate"], ROTATE)

    def test_the_series_turns_the_menus(self):
        # make abl-check runs the same rules on the patched tree, and there
        # compares DrawUI.c without the define with the tag's.
        rec = abl_check.abl_recipe()
        self.assertEqual(self.check(abl_check.series_sources(rec["patches"])[abl_check.DRAW_UI]), [])

    def test_the_patched_code_passes(self):
        self.assertEqual(self.check(PATCHED_DRAW_UI, STOCK_DRAW_UI), [])
        # A blank line beside the block compiles to nothing.
        spaced = PATCHED_DRAW_UI.replace("#endif\nSTATIC UINT32 GetDisplayMode", "#endif\n\nSTATIC UINT32 GetDisplayMode")
        self.assertNotEqual(spaced, PATCHED_DRAW_UI)
        self.assertEqual(self.check(spaced, STOCK_DRAW_UI), [])

    def test_abls_own_code_is_named(self):
        self.assertEqual(self.check(STOCK_DRAW_UI, STOCK_DRAW_UI),
                         [f"{abl_check.DRAW_UI}: with {ROTATE} the layout does not take the canvas's size"])

    def test_a_change_outside_the_define_is_named(self):
        text = PATCHED_DRAW_UI.replace("STATIC UINT32 GetMaxRow (VOID)", "STATIC UINT32 GetMaxRow (VOID) ")
        self.assertEqual(self.check(text, STOCK_DRAW_UI),
                         [f"{abl_check.DRAW_UI}: without {ROTATE} it is not ABL's own"])
        text = PATCHED_DRAW_UI + f"#if defined ({ROTATE})\n#endif\n"
        self.assertEqual(self.check(text), [f"{abl_check.DRAW_UI}: {ROTATE} used outside its #ifdef"])

    def test_the_logo_keeps_the_panels_size_and_the_layout_takes_the_canvases(self):
        logo = "VOID RestoreBootLogoBitBuffer (VOID)\n"
        text = PATCHED_DRAW_UI.replace(logo, "VOID Logo (VOID)\n") + logo
        errs = self.check(text)
        self.assertEqual(len(errs), 1, errs)
        self.assertRegex(errs[0], r"DrawUI\.c:\d+: with KARIO_ABL_ROTATE_CW RestoreBootLogoBitBuffer does not take "
                                  r"the panel's size$")
        layout = "STATIC UINT32 GetMaxRow (VOID)\n"
        errs = self.check(layout + PATCHED_DRAW_UI.replace(layout, ""))
        self.assertEqual(errs, [f"{abl_check.DRAW_UI}:1: with {ROTATE} GetMaxRow does not take the canvas's size"])
        # The tree shows every function.
        self.assertEqual(self.check(PATCHED_DRAW_UI.replace(layout, ""), STOCK_DRAW_UI.replace(layout, "")),
                         [f"{abl_check.DRAW_UI}: no GetMaxRow"])

    def test_drawing_on_the_screen_is_named(self):
        text = PATCHED_DRAW_UI.replace("      EFI_HII_OUT_FLAG_WRAP, FontMessage,\n",
                                       "      EFI_HII_DIRECT_TO_SCREEN | EFI_HII_OUT_FLAG_WRAP, FontMessage,\n")
        self.assertEqual(self.check(text), [f"{abl_check.DRAW_UI}: with {ROTATE} DrawMenu does not render into "
                                            "the canvas (bitmap mode)"])
        text = PATCHED_DRAW_UI.replace("PanelBlt, EfiBltBufferToVideo", "PanelBlt, EfiBltVideoToVideo")
        self.assertEqual(self.check(text), [f"{abl_check.DRAW_UI}: with {ROTATE} no EfiBltBufferToVideo of the "
                                            "panel's buffer"])
        text = PATCHED_DRAW_UI.replace("PanelBlt, EfiBltVideoToBltBuffer", "PanelBlt, EfiBltVideoFill")
        self.assertEqual(self.check(text), [f"{abl_check.DRAW_UI}: with {ROTATE} no EfiBltVideoToBltBuffer of the "
                                            "panel's buffer"])

    def test_only_the_defines_conditionals_are_decided(self):
        lines = ["a", "#ifdef K", "b", "#if X", "c", "#else", "d", "#endif", "#else", "e", "#endif",
                 "#ifndef K", "f", "#endif", "#ifdef L", "g", "#endif"]
        self.assertEqual(abl_check.preprocess(lines, "K", True),
                         ["a", "b", "#if X", "c", "#else", "d", "#endif", "#ifdef L", "g", "#endif"])
        self.assertEqual(abl_check.preprocess(lines, "K", False), ["a", "e", "f", "#ifdef L", "g", "#endif"])


def stamped_pe(stamp, code):
    """A PE32+ image as GenFw makes it, stamped with stamp: one section at
    0x200 holding the debug directory's one entry and code."""
    off, opt_size = 0x40, 112 + 16 * 8
    opt, sec = off + 24, off + 24 + opt_size
    head = bytearray(0x200)
    body = bytearray(28) + code

    def put(at, value, n=4):
        head[at:at + n] = value.to_bytes(n, "little")

    head[:2], head[off:off + 4] = b"MZ", b"PE\0\0"
    put(0x3C, off)
    put(off + 4, 0xAA64, 2)
    put(off + 6, 1, 2)
    put(off + 8, stamp)
    put(off + 20, opt_size, 2)
    put(opt, 0x20B, 2)
    put(opt + 64, stamp ^ 0x5A5A5A5A)
    put(opt + 108, 16)
    put(opt + 160, 0x200)
    put(opt + 164, 28)
    for at, value in ((8, len(body)), (12, 0x200), (16, len(body)), (20, 0x200)):
        put(sec + at, value)
    body[4:8] = stamp.to_bytes(4, "little")
    return bytes(head + body)


class Stamps(unittest.TestCase):
    # Two builds of the same code differ in GenFw's time stamps alone.
    def test_two_builds_of_the_same_code_compare_equal(self):
        a, b = stamped_pe(1766491200, b"code"), stamped_pe(1766491260, b"code")
        self.assertNotEqual(a, b)
        self.assertEqual(abl_check.without_stamps(a), abl_check.without_stamps(b))
        self.assertNotEqual(abl_check.without_stamps(a), abl_check.without_stamps(stamped_pe(1766491200, b"cod3")))
        self.assertEqual(len(abl_check.without_stamps(a)), len(a))

    def test_anything_else_is_taken_as_it_is(self):
        self.assertEqual(abl_check.without_stamps(b"\x7fELF"), b"\x7fELF")
        pe = fake_pe(0xAA64, b"payload")
        self.assertEqual(abl_check.without_stamps(pe), pe)


def fake_pe(machine, payload):
    head = bytearray(0x40)
    head[:2] = b"MZ"
    head[0x3C:0x40] = (0x40).to_bytes(4, "little")
    pe = b"PE\0\0" + machine.to_bytes(2, "little") + bytes(18) + (0x20B).to_bytes(2, "little")
    return bytes(head) + pe + bytes(64) + payload


class Output(unittest.TestCase):
    def setUp(self):
        self.key = b"\x00\x00\x10\x00" + bytes(range(256)) * 4
        self.aosp = b"\x00\x00\x10\x00" + bytes(255 - (i % 256) for i in range(1024))
        self.words = b"".join(w + b"\0" for w in abl_check.WORDS)
        self.elf = b"\x7fELF\x02\x01\x01"

    def test_a_good_build(self):
        efi = fake_pe(0xAA64, self.key + self.words)
        self.assertEqual(abl_check.check_output(efi, self.elf, self.key, self.aosp), [])

    def test_what_a_bad_build_lacks(self):
        errs = "\n".join(abl_check.check_output(fake_pe(0x8664, self.words + self.aosp), b"MZ", self.key, self.aosp))
        self.assertIn("not a PE32+ image for AArch64", errs)
        self.assertIn("the AVB public key is not built in", errs)
        self.assertIn("still holds ABL's own (AOSP test) key", errs)
        self.assertIn("abl.elf: not an ELF file", errs)
        errs = "\n".join(abl_check.check_output(fake_pe(0xAA64, self.key), self.elf, self.key, self.aosp))
        self.assertIn("no kario.rescue=1", errs)

    def test_the_aosp_key_may_be_the_one_built_in(self):
        efi = fake_pe(0xAA64, self.aosp + self.words)
        self.assertEqual(abl_check.check_output(efi, self.elf, self.aosp, self.aosp), [])


class Built(unittest.TestCase):
    # make biz-abl checks bitbake's output against the key its build took:
    # an ABL from the shared sstate built with another build's key is caught.
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.aosp = pubkey.avb_public_key(pubkey.modulus(aosp_pem()))
        self.words = b"".join(w + b"\0" for w in abl_check.WORDS)
        self.elf = b"\x7fELF\x02\x01\x01"

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def put(self, name, data):
        with open(os.path.join(self.tmp, name), "wb") as f:
            f.write(data)

    def check(self, *args):
        return subprocess.run([sys.executable, os.path.join(abl_check.ROOT, "scripts", "abl_check.py"),
                               "--built", self.tmp, *args], capture_output=True, text=True)

    def built(self, efi, *args, elf="abl.elf"):
        self.put("LinuxLoader.efi", efi)
        self.put(elf, self.elf)
        return self.check(*args)

    def test_the_build_with_its_key_passes(self):
        r = self.built(fake_pe(0xAA64, self.aosp + self.words), "--key", AOSP)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("abl-check: OK: LinuxLoader.efi", r.stdout)

    def test_another_builds_key_is_caught(self):
        other = b"\x00\x00\x10\x00" + bytes(range(256)) * 4
        r = self.built(fake_pe(0xAA64, other + self.words), "--key", AOSP)
        self.assertEqual(r.returncode, 1)
        self.assertIn("the AVB public key is not built in", r.stderr)

    def test_the_key_and_both_files_are_needed(self):
        r = self.built(fake_pe(0xAA64, self.aosp + self.words))
        self.assertEqual(r.returncode, 1)
        self.assertIn("--built needs --key", r.stderr)
        os.remove(os.path.join(self.tmp, "abl.elf"))
        r = self.check("--key", AOSP)
        self.assertEqual(r.returncode, 1)
        self.assertIn(f"No such file or directory: '{os.path.join(self.tmp, 'abl.elf')}'", r.stderr)

    def test_a_deploy_directory_is_taken_as_it_is(self):
        # abl-kario deploys the ELF unsigned, as abl-unsigned.elf.
        efi = fake_pe(0xAA64, self.aosp + self.words)
        r = self.built(efi, "--key", AOSP, elf="abl-unsigned.elf")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("abl-check: OK: LinuxLoader.efi", r.stdout)
        self.assertEqual(abl_check.read_built(self.tmp), [efi, self.elf])

    def test_abl_elf_wins_over_abl_unsigned_elf(self):
        efi = fake_pe(0xAA64, self.aosp + self.words)
        self.put("abl-unsigned.elf", b"MZ")
        r = self.built(efi, "--key", AOSP)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(abl_check.read_built(self.tmp), [efi, self.elf])
        self.put("abl.elf", b"MZ")
        self.put("abl-unsigned.elf", self.elf)
        r = self.check("--key", AOSP)
        self.assertEqual(r.returncode, 1)
        self.assertIn("abl.elf: not an ELF file", r.stderr)


class Prepare(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def prepare(self, edk2, policy, key):
        return subprocess.run(["sh", os.path.join(FILES, "abl-build.sh"), "prepare", edk2, policy, key],
                              capture_output=True, text=True)

    def test_an_unpatched_tree_is_refused(self):
        r = self.prepare(self.tmp, self.tmp, AOSP)
        self.assertEqual(r.returncode, 1)
        self.assertIn("Kario's patches are not applied", r.stderr)

    def test_the_module_and_the_key_go_in(self):
        edk2 = os.path.join(self.tmp, "edk2")
        lib = os.path.join(edk2, "QcomModulePkg", "Library", "KarioBootPolicyLib")
        os.makedirs(lib)
        os.makedirs(os.path.join(edk2, "QcomModulePkg", "Library", "avb"))
        open(os.path.join(lib, "KarioBootPolicyLib.inf"), "w").close()
        policy = os.path.join(self.tmp, "policy")
        os.makedirs(policy)
        r = self.prepare(edk2, policy, AOSP)
        self.assertEqual(r.returncode, 1)
        self.assertIn("no kario_bootpolicy.c", r.stderr)
        for f in ("kario_bootpolicy.c", "kario_bootpolicy.h", "LICENSE"):
            with open(os.path.join(policy, f), "w") as out:
                out.write(f)
        r = self.prepare(edk2, policy, os.path.join(self.tmp, "missing.pem"))
        self.assertIn("no AVB public key", r.stderr)
        r = self.prepare(edk2, policy, AOSP)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.isfile(os.path.join(lib, "kario_bootpolicy.c")))
        self.assertTrue(os.path.isfile(os.path.join(lib, "LICENSE.kario-bootpolicy")))
        with open(os.path.join(edk2, "QcomModulePkg", "Library", "avb", "OEMPublicKey.h")) as f:
            self.assertIn("OEMPublicKey[]", f.read())


if __name__ == "__main__":
    unittest.main()
