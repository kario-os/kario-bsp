#!/usr/bin/env python3
"""Test that the QCM6490 reference phones' machine (kario-qcm6490) is what
kario's boards and kas file build, without building it.

kario's boards qcm6490-ref and qcm6490-flip (its docs/24-sku-framework.md
§9) name the machine; its yocto/kas/phone-qcm6490.yml builds them with
this layer, the SKU's overlay naming the machine. The machine: Kario's ABL
(abl-kario, COMPATIBLE_MACHINE qcm6490) and the A/B boot image, the
mainline kernel (oe-core's linux-yocto, as kario's kario-qcom machine)
configured by arm64's defconfig and fragments whose built-in options the
machine's PHONE_KERNEL_KCONFIG holds the kernel's .config to: all that
phone-initramfs, which loads no module but the flip's outer display's,
uses on these boards, with the providers the device tree ties it to
(qcm6490-gpi-dma-test.py has the QUP's DMA engine's reasons); the
storage UFS alone, defconfig's built-in SD/eMMC controller a module; a
login on the debug UART only in a
bring-up image; fw_devlink.sync_state=timeout on the boot image's command
line only where a build turns it on, as the kernel patches a board's
night decides (PHONE_QCM6490_LPASS_PM, _UFS_OPP and _RPMH_WAIT, "0");
UFS's inline crypto engine (its fragment, and the contract holding UFS's
crypto and qcom-ice built in) only where a build turns it on; and
nothing closed: the
coprocessors' signed files come from the product's private layer
(PHONE_QCM6490_FIRMWARE). The sound card
is set up as the 6T's: its UCM profile (alsa-ucm-conf-qcm6490),
phone-audiod's set-up and q6voiced. In charger mode Wi-Fi stays off:
SC7280's blacklist (phone-qcom-charger-sc7280, Wi-Fi's ath11k_ahb alone),
not the 6T's. Fails on 57fc099 (no machine); the storage on b86290f (eMMC
built in too); the inline crypto engine on 2ba2671 (no switch); charger
mode on edbd7f4 (no blacklist).

    qcm6490-machine-test.py [kario checkout]
"""
import os
import re
import sys
import tomllib
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
LAYER = os.path.join(os.path.dirname(HERE), "meta-kario-qcm6490")
MACHINE = os.path.join(LAYER, "conf", "machine", "kario-qcm6490.conf")
KERNEL = os.path.join(LAYER, "recipes-kernel", "linux")
QCOM = os.path.join(os.path.dirname(HERE), "meta-kario-qcom", "recipes-bsp", "phone-qcom")
# Where kario's phone-charger-radios.service reads the board's blacklists.
CHARGER_MODPROBE_D = "/usr/lib/phone/charger-modprobe.d"
KARIO = os.path.abspath(sys.argv.pop(1)) if __name__ == "__main__" and len(sys.argv) > 1 else None


def read(*p):
    with open(os.path.join(*p), encoding="utf-8") as f:
        return f.read()


def code(text):
    """The text without comments, continuation lines joined."""
    return re.sub(r"\\\n", " ", "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#")))


def var(text, name):
    m = re.search(rf'^{name}\s*(?:\?\?=|\?=|\+=|=)\s*"([^"]*)"', code(text), re.M)
    return m and m.group(1)


def evaluate(value, **values):
    """A value's ${@...} as bitbake expands it, d.getVar giving values."""
    class Data:
        def getVar(self, name):
            return values.get(name)
    return re.sub(r"\$\{@(.*)\}", lambda e: str(eval(e.group(1), {}, {"d": Data()})), value)


def expanded(machine, name, **values):
    """A variable as bitbake expands it, values (local.conf's, a SKU
    overlay's) over the machine's."""
    have = {n: var(machine, n) for n in re.findall(r"^(\w+)\s*\??\??=", code(machine), re.M)}
    have.update(values)

    def expand(text):
        return evaluate(re.sub(r"\$\{(\w+)\}", lambda e: expand(have.get(e.group(1)) or ""), text), **have)
    return expand(have[name])


def abboot(machine, **values):
    """The A/B boot image's command line words as bitbake expands them."""
    return expanded(machine, "PHONE_ABBOOT_CMDLINE", **values).split()


def appended(machine, **values):
    """The files the kernel's append adds, in order, as bitbake expands
    them."""
    have = {n: var(machine, n) for n in re.findall(r"^(\w+)\s*\??\??=", code(machine), re.M)}
    have.update(values)
    append = code(read(KERNEL, "linux-yocto_%.bbappend"))
    return [f for v in re.findall(r'(?m)^SRC_URI:append:kario-qcm6490 = "(.*)"$', append)
            for f in re.findall(r"file://(\S+)", evaluate(v, **have))]


def fragment(path):
    out = {}
    for line in read(path).splitlines():
        if m := re.match(r"(CONFIG_\w+)=(\S+)$", line):
            out[m.group(1)] = m.group(2)
        elif m := re.match(r"# (CONFIG_\w+) is not set$", line):
            out[m.group(1)] = "n"
    return out


def required(machine, **values):
    return dict(i.split("=", 1) for i in expanded(machine, "PHONE_KERNEL_KCONFIG", **values).split())


RECIPE_NAMES = {"PN": "phone-qcom", "nonarch_libdir": "/usr/lib"}


def recipe_path(path):
    """A path of phone-qcom's recipe with the package's and the directory's
    names it uses here as bitbake expands them."""
    return re.sub(r"\$\{(%s)\}" % "|".join(RECIPE_NAMES), lambda e: RECIPE_NAMES[e.group(1)], path)


def installed(recipe):
    """What do_install puts where, for the lines installing one file:
    {source: path}."""
    lines = re.findall(r"^\s*install -m 0644 \$\{S\}/(\S+) \$\{D\}(\S+)$", recipe, re.M)
    return {s: recipe_path(p) for s, p in lines}


def package_of(recipe, path):
    """The package bitbake puts an installed path in: the first of the
    recipe's PACKAGES whose FILES name the path or a directory above it."""
    text = code(recipe)
    files = {recipe_path(p): recipe_path(f).split() for p, f in re.findall(r'^FILES:(\S+) = "([^"]*)"', text, re.M)}
    for p in recipe_path(re.search(r'^PACKAGES =\+ "([^"]*)"', text, re.M).group(1)).split():
        if any(path == f or path.startswith(f + "/") for f in files.get(p, [])):
            return p
    return None


def fragments(**values):
    """What the append's fragments set, in its order (meta-phone's two only
    with a kario checkout), values over the machine's."""
    have = {}
    for f in (f for f in appended(read(MACHINE), **values) if f.endswith(".cfg")):
        if os.path.isfile(os.path.join(KERNEL, "files", f)):
            have.update(fragment(os.path.join(KERNEL, "files", f)))
        elif KARIO:
            have.update(fragment(os.path.join(KARIO, "yocto", "meta-phone", "recipes-kernel", "linux", "files", f)))
    return have


# What phone-initramfs uses on these boards and the options it needs built
# in, with the providers the device tree ties each driver to: the clock
# controllers of the display and of the GPU (msm's one DRM device binds
# both), the backlight's PWM (the LPG), the controller's usb3-phy (QMP
# combo), PMK8350's PON node (qcom-pon creates the power key and volume
# down), the keypad's I2C's GPI DMA engine (its dmas). Kconfig ties none
# of them, so a provider left a module would only show on the phone.
INITRAMFS = {
    "the root slot": ("CONFIG_SCSI_UFS_QCOM", "CONFIG_PHY_QCOM_QMP_UFS", "CONFIG_BLK_DEV_DM", "CONFIG_DM_VERITY"),
    "the USB console": ("CONFIG_USB_DWC3", "CONFIG_USB_DWC3_QCOM", "CONFIG_USB_DWC3_DUAL_ROLE",
                        "CONFIG_PHY_QCOM_USB_SNPS_FEMTO_V2", "CONFIG_PHY_QCOM_QMP_COMBO"),
    "rescue mode's screen": ("CONFIG_DRM_MSM", "CONFIG_SC_DISPCC_7280", "CONFIG_SC_GPUCC_7280",
                             "CONFIG_DRM_PANEL_SITRONIX_ST7701", "CONFIG_BACKLIGHT_PWM", "CONFIG_LEDS_QCOM_LPG"),
    "rescue mode's keys": ("CONFIG_POWER_RESET_QCOM_PON", "CONFIG_INPUT_PM8941_PWRKEY", "CONFIG_KEYBOARD_GPIO",
                           "CONFIG_I2C_QCOM_GENI", "CONFIG_QCOM_GPI_DMA", "CONFIG_KEYBOARD_TCA8418"),
}
# kario's tools/sku.py CHIPS: a keypad chip's option.
CHIPS = {"tca8418": "CONFIG_KEYBOARD_TCA8418"}


class Machine(unittest.TestCase):
    def test_abl_and_the_ab_boot_image(self):
        m = read(MACHINE)
        self.assertRegex(code(m), r'(?m)^MACHINEOVERRIDES =\. "qcm6490:"$')
        self.assertIn("qcm6490", var(read(LAYER, "recipes-bsp", "abl", "abl-kario_9.14.7.bb"), "COMPATIBLE_MACHINE"))
        self.assertIn("abl-kario", var(m, "EXTRA_IMAGEDEPENDS"))
        self.assertEqual(var(m, "IMAGE_FSTYPES").split(), ["ext4", "ext4.verity", "abboot"])
        self.assertEqual(var(m, "PHONE_BOOTIMG_PAGESIZE"), "4096")
        self.assertIn("phone.layout=ab", var(m, "PHONE_ABBOOT_CMDLINE"))
        # ARMv8.2 with the dot product Kryo 670 has (unlike the 6T's Kryo 385).
        self.assertIn('DEFAULTTUNE ?= "cortexa76-cortexa55"', code(m))

    def test_the_kernel(self):
        m = read(MACHINE)
        self.assertEqual(var(m, "PREFERRED_PROVIDER_virtual/kernel"), "linux-yocto")
        # The Fairphone 5's first: phone-abboot's default where a SKU's
        # overlay sets no PHONE_SKU_DTB; then the carriers' own (the patch).
        self.assertEqual(var(m, "KERNEL_DEVICETREE").split(),
                         ["qcom/qcm6490-fairphone-fp5.dtb", "qcom/qcm6490-kario-ref.dtb", "qcom/qcm6490-kario-flip.dtb"])
        append = code(read(KERNEL, "linux-yocto_%.bbappend"))
        self.assertRegex(append, r'(?m)^COMPATIBLE_MACHINE:kario-qcm6490 = "kario-qcm6490"$')
        self.assertRegex(append, r'(?m)^KMACHINE:kario-qcm6490 = "qemuarm64"$')
        self.assertRegex(append, r'(?m)^KBUILD_DEFCONFIG:kario-qcm6490 = "defconfig"$')
        # Every line of the append is the machine's alone.
        for line in filter(str.strip, append.splitlines()):
            self.assertRegex(line.split("=")[0], r":kario-qcm6490\s*:?$", line)
        cfgs = ["phone-qcom.cfg", "phone-usb-console.cfg", "phone-qcm6490.cfg"]
        self.assertEqual([f for f in appended(m) if f.endswith(".cfg")], cfgs)
        self.assertEqual([f for f in appended(m, PHONE_QCM6490_ICE="1") if f.endswith(".cfg")],
                         cfgs + ["phone-qcm6490-ice.cfg"])
        for ice in ("0", "1"):
            with self.subTest(ice=ice):
                need = required(m, PHONE_QCM6490_ICE=ice)
                self.assertTrue(need)
                for opt, value in need.items():
                    self.assertEqual(value, "y", opt)
                # Each built-in option required is set so by the fragments,
                # or selected by one (UFS's crypto selects qcom-ice).
                have = fragments(PHONE_QCM6490_ICE=ice)
                missing = sorted(o for o, v in need.items()
                                 if have.get(o) != v and o != "CONFIG_QCOM_INLINE_CRYPTO_ENGINE")
                self.assertEqual(missing, [] if KARIO else ["CONFIG_KEYBOARD_TCA8418"])

    def test_what_the_initramfs_needs_is_built_in(self):
        need = required(read(MACHINE))
        for what, opts in INITRAMFS.items():
            with self.subTest(what):
                self.assertEqual([o for o in opts if need.get(o) != "y"], [],
                                 f"{what}: not held built in by PHONE_KERNEL_KCONFIG")

    # SG560D's storage is UFS in every memory option (kario's
    # 24-sku-framework.md §9.2.2). arm64's defconfig builds Qualcomm's
    # SD/eMMC controller in, so leaving it out of the fragment is not
    # enough: the fragment makes it a module and sets no other MMC option
    # (the MMC core and its block driver stay built in for rescue mode's SD
    # cards, meta-phone's phone-rescue.cfg).
    def test_the_storage_is_ufs_alone(self):
        own = fragment(os.path.join(KERNEL, "files", "phone-qcm6490.cfg"))
        for o in ("CONFIG_SCSI_UFSHCD", "CONFIG_SCSI_UFSHCD_PLATFORM", "CONFIG_SCSI_UFS_QCOM", "CONFIG_PHY_QCOM_QMP",
                  "CONFIG_PHY_QCOM_QMP_UFS", "CONFIG_BLK_DEV_SD"):
            self.assertEqual(own.get(o), "y", o)
        self.assertEqual({o: v for o, v in own.items() if o.startswith("CONFIG_MMC")}, {"CONFIG_MMC_SDHCI_MSM": "m"})
        self.assertEqual(fragments()["CONFIG_MMC_SDHCI_MSM"], "m")
        self.assertEqual([o for o in required(read(MACHINE)) if o.startswith("CONFIG_MMC")], [])

    def test_the_debug_uart(self):
        m = read(MACHINE)
        self.assertIn("console=ttyMSM0,115200", var(m, "PHONE_ABBOOT_CMDLINE").split())
        consoles = var(m, "SERIAL_CONSOLES")
        self.assertEqual(evaluate(consoles, PHONE_BRINGUP="1"), "115200;ttyMSM0")
        self.assertEqual(evaluate(consoles, PHONE_BRINGUP="0"), "")

    # The waiting sync_state()s forced at the deferred-probe timeout only
    # where a build sets PHONE_QCM6490_SYNC_STATE_TIMEOUT = "1": a board's
    # A/B hour (kario's 46-qcm6490-checklist.md §10.3 (1)) decides the
    # default. Any assignment overrides the machine's weak one.
    def test_the_sync_state_timeout_is_off_by_default(self):
        m = read(MACHINE)
        word = "fw_devlink.sync_state=timeout"
        self.assertRegex(code(m), r'(?m)^PHONE_QCM6490_SYNC_STATE_TIMEOUT \?\?= "0"$')
        self.assertNotIn(word, abboot(m))
        for sku in (None, "ref-t9-qcm6490-4g", "ref-flip-qcm6490-4g"):
            for boot_log in ("0", "1"):
                with self.subTest(sku=sku, boot_log=boot_log):
                    off = abboot(m, PHONE_SKU=sku, PHONE_BOOT_LOG=boot_log)
                    self.assertNotIn(word, off)
                    self.assertEqual(abboot(m, PHONE_SKU=sku, PHONE_BOOT_LOG=boot_log,
                                            PHONE_QCM6490_SYNC_STATE_TIMEOUT="0"), off)
                    at = off.index("phone.layout=ab") + 1
                    self.assertEqual(abboot(m, PHONE_SKU=sku, PHONE_BOOT_LOG=boot_log,
                                            PHONE_QCM6490_SYNC_STATE_TIMEOUT="1"), off[:at] + [word] + off[at:])

    # The kernel patches a board's night (kario's 46-qcm6490-checklist.md
    # §10.3) decides: each switch the append reads has the machine's weak
    # "0" (tests/lpass-pm-test.py, tests/ufs-opp-test.py and tests/qcom-ice-test.py
    # have the rest).
    def test_the_kernels_patch_switches_are_off_by_default(self):
        m = code(read(MACHINE))
        append = code(read(KERNEL, "linux-yocto_%.bbappend"))
        switches = sorted(set(re.findall(r"d\.getVar\('(\w+)'\)", append)))
        self.assertEqual(switches, ["PHONE_QCM6490_ICE", "PHONE_QCM6490_LPASS_PM", "PHONE_QCM6490_RPMH_WAIT",
                                    "PHONE_QCM6490_UFS_OPP"])
        for s in switches:
            self.assertRegex(m, r'(?m)^%s \?\?= "0"$' % s)

    # UFS's inline crypto engine only where a build sets PHONE_QCM6490_ICE
    # = "1" (tests/qcom-ice-test.py): then the fragment's UFS crypto, which
    # selects qcom-ice, and the contract holding both built in, as the root
    # slot's other drivers are (UFS's probe waits for the engine); its
    # dependency and fscrypt's use of it are meta-phone's phone-crypt.cfg.
    # No MMC_CRYPTO either way. A board's checks (kario's
    # 46-qcm6490-checklist.md) decide the default.
    def test_the_inline_crypto_engine_is_off_by_default(self):
        m = read(MACHINE)
        ice = ["CONFIG_SCSI_UFS_CRYPTO", "CONFIG_QCOM_INLINE_CRYPTO_ENGINE"]
        self.assertRegex(code(m), r'(?m)^PHONE_QCM6490_ICE \?\?= "0"$')
        off = required(m)
        self.assertEqual(required(m, PHONE_QCM6490_ICE="0"), off)
        self.assertEqual(appended(m, PHONE_QCM6490_ICE="0"), appended(m))
        self.assertEqual(fragments(PHONE_QCM6490_ICE="0"), fragments())
        for o in ice + ["CONFIG_MMC_CRYPTO"]:
            self.assertNotIn(o, off)
            self.assertNotIn(o, fragments())
        self.assertEqual(required(m, PHONE_QCM6490_ICE="1"), dict(off, **{o: "y" for o in ice}))
        on = fragments(PHONE_QCM6490_ICE="1")
        self.assertEqual({o: v for o, v in on.items() if o not in fragments() or fragments()[o] != v},
                         {"CONFIG_SCSI_UFS_CRYPTO": "y"})
        self.assertNotIn("CONFIG_MMC_CRYPTO", on)
        if KARIO:
            crypt = fragment(os.path.join(KARIO, "yocto", "meta-phone", "recipes-kernel", "linux", "files",
                                          "phone-crypt.cfg"))
            for o in ("CONFIG_BLK_INLINE_ENCRYPTION", "CONFIG_FS_ENCRYPTION_INLINE_CRYPT"):
                self.assertEqual(crypt.get(o), "y", o)

    # Only the redistributable files of linux-firmware; nothing of the
    # 6T's that does not apply (its charging mode, its UCM profile).
    def test_nothing_closed_nothing_of_the_6t(self):
        m = code(read(MACHINE))
        rdepends = var(m, "MACHINE_ESSENTIAL_EXTRA_RDEPENDS").split()
        self.assertEqual(var(m, "PHONE_QCM6490_FIRMWARE"), "")
        self.assertIn("${PHONE_QCM6490_FIRMWARE}", rdepends)
        for p in rdepends:
            if p.startswith("linux-firmware-"):
                self.assertIn(p, ("linux-firmware-qcom-adreno-a660", "linux-firmware-ath11k-wcn6750",
                                  "linux-firmware-qca-wcn6750"), p)
        for p in ("phone-qcom-charger", "alsa-ucm-conf-sdm845"):
            self.assertNotIn(p, rdepends)
        self.assertNotRegex(m, r"PHONE_FW_|artifact|\.mbn")
        # A public layer: no private product's machine or layer named, not
        # even in a comment.
        for f in [MACHINE, os.path.join(LAYER, "conf", "layer.conf")] + \
                [os.path.join(d, n) for d, _, ns in os.walk(KERNEL) for n in ns]:
            self.assertNotRegex(read(f), r"(?i)-biz\b|qcom-private", f)

    # Charger mode (kario's 28-battery.md §10, "QCM6490 phones"): kario's
    # phone-charger-radios.service puts the board's charger-modprobe.d in
    # /run/modprobe.d before udev's coldplug. SC7280's modem, ADSP, CDSP and
    # WPSS all run under qcom_q6v5_pas, and the ADSP reports the battery, so
    # the blacklist is Wi-Fi's ath11k_ahb alone (WPSS has no auto_boot, but
    # ath11k_ahb boots it as it probes): a package of its own, the 6T's
    # keeping its file. Bluetooth is kario's: bluetooth.target masked.
    def test_charger_mode_keeps_wifi_off(self):
        m = code(read(MACHINE))
        self.assertIn("phone-qcom-charger-sc7280", var(m, "MACHINE_ESSENTIAL_EXTRA_RDEPENDS").split())
        recipe = read(QCOM, "phone-qcom_0.1.bb")
        self.assertIn("file://charger-modprobe-sc7280.conf", var(recipe, "SRC_URI").split())
        paths = installed(recipe)
        sc7280, sdm845 = paths["charger-modprobe-sc7280.conf"], paths["charger-modprobe.conf"]
        for p in (sc7280, sdm845):
            self.assertEqual(os.path.dirname(p), CHARGER_MODPROBE_D)
            self.assertTrue(p.endswith(".conf"), p)
        self.assertEqual(package_of(recipe, sc7280), "phone-qcom-charger-sc7280")
        self.assertEqual(package_of(recipe, sdm845), "phone-qcom-charger")
        conf = read(QCOM, "files", "charger-modprobe-sc7280.conf")
        self.assertEqual([l for l in conf.splitlines() if l.strip() and not l.lstrip().startswith("#")],
                         ["blacklist ath11k_ahb"])
        for module in ("qcom_q6v5_pas", "qcom_q6v5_mss", "ath10k_snoc"):
            self.assertNotRegex(conf, rf"(?m)^blacklist {module}$")
        # A blacklist keeps a module from loading, not a driver built in:
        # defconfig makes ath11k and ath11k_ahb modules, and no fragment
        # of the machine's kernel (meta-phone's only with a kario checkout)
        # nor its contract builds them in.
        own = os.path.join(KERNEL, "files")
        cfgs = [os.path.join(own, f) for f in os.listdir(own) if f.endswith(".cfg")]
        if KARIO:
            linux = os.path.join(KARIO, "yocto", "meta-phone", "recipes-kernel", "linux")
            cfgs += [os.path.join(linux, d, f) for d in os.listdir(linux)
                     if d.startswith("files") and os.path.isdir(os.path.join(linux, d))
                     for f in os.listdir(os.path.join(linux, d)) if f.endswith(".cfg")]
        for o in ("CONFIG_ATH11K", "CONFIG_ATH11K_AHB"):
            self.assertEqual([c for c in cfgs if fragment(c).get(o) == "y"], [], o)
            self.assertNotIn(o, required(read(MACHINE)))
        if KARIO:
            fw = os.path.join(KARIO, "yocto", "meta-phone", "recipes-phone", "phone-fw", "files")
            self.assertIn(CHARGER_MODPROBE_D + "/*.conf", read(fw, "phone-charger-radios.service"))
            self.assertIn('ln -sf /dev/null "$early/bluetooth.target"', read(fw, "phone-charger-generator"))

    # The sound card as the 6T's is set up (kario's 24-sku-framework.md
    # §9.13): the card's profile, phone-audiod's set-up from PHONE_AUDIO_*
    # (kario's tools/sku.py check holds them and the profile to the boards'
    # [audio]) and q6voiced on the card's q6voice PCM, the front end after
    # the three of media.
    def test_the_sound_card(self):
        m = code(read(MACHINE))
        rdepends = var(m, "MACHINE_ESSENTIAL_EXTRA_RDEPENDS").split()
        for p in ("alsa-ucm-conf-qcm6490", "alsa-utils-alsaucm", "alsa-utils-amixer", "q6voiced", "phone-qcom-audio"):
            self.assertIn(p, rdepends)
        self.assertEqual(var(m, "Q6VOICED_PCM"), "hw:0,3")
        audio = dict(re.findall(r'^(PHONE_AUDIO_\w+) = "([^"]*)"$', m, re.M))
        self.assertEqual(audio["PHONE_AUDIO_UCM_CARD"], "hw:0")
        pcms = {audio[v] for v in ("PHONE_AUDIO_PCM", "PHONE_AUDIO_EARPIECE_PCM", "PHONE_AUDIO_CALL_SPEAKER_PCM")}
        self.assertEqual(pcms, {"plughw:0,0", "plughw:0,2"})
        recipe = os.path.join(LAYER, "recipes-bsp", "alsa-ucm-conf-qcm6490", "alsa-ucm-conf-qcm6490_1.bb")
        self.assertIn('"$ucm/conf.d/qcm6490/Kario QCM6490.conf"', read(recipe))

    @unittest.skipUnless(KARIO, "no kario checkout")
    def test_kario_builds_it(self):
        for b in ("qcm6490-ref", "qcm6490-flip"):
            board = tomllib.loads(read(KARIO, "sku", "boards", f"{b}.toml"))
            self.assertEqual((board["machine"], board.get("kas")), ("kario-qcm6490", "phone-qcm6490.yml"), b)
            self.assertEqual(board["boot"]["avb"], "bootloader", b)
        kas = read(KARIO, "yocto", "kas", "phone-qcm6490.yml")
        self.assertNotRegex(kas, r"(?m)^machine:")
        block = re.search(r"^  kario-bsp:\n((?:    .*\n)+)", kas, re.M).group(1)
        self.assertEqual(re.findall(r"^      ([\w-]+):", block, re.M), ["meta-kario-qcom", "meta-kario-qcm6490"])
        abboot = read(KARIO, "yocto", "meta-phone", "classes-recipe", "phone-abboot.bbclass")
        self.assertIn("phone-sku:do_deploy", abboot)

    # Rescue mode's screen and keys built in; the flip's outer display, at
    # least a module, kario's tools/sku.py check (make test's last step)
    # holds in the append's fragments.
    @unittest.skipUnless(KARIO, "no kario checkout")
    def test_the_skus_panels_and_keypads(self):
        need, skus = required(read(MACHINE)), []
        for n in sorted(f for f in os.listdir(os.path.join(KARIO, "sku", "skus")) if f.endswith(".toml")):
            s = tomllib.loads(read(KARIO, "sku", "skus", n))
            if tomllib.loads(read(KARIO, "sku", "boards", f"{s['board']}.toml")).get("machine") != "kario-qcm6490":
                continue
            skus.append(n.removesuffix(".toml"))
            display = tomllib.loads(read(KARIO, "sku", "displays", f"{s['display']}.toml"))
            keypad = tomllib.loads(read(KARIO, "sku", "keypads", f"{s['keypad']}.toml"))
            for o in (display["kconfig"], CHIPS[keypad["chip"]]):
                self.assertEqual(need.get(o), "y", f"{n}: {o}")
        self.assertLessEqual({"ref-t9-qcm6490-4g", "ref-qwerty-qcm6490-4g", "ref-flip-qcm6490-4g"}, set(skus))


if __name__ == "__main__":
    unittest.main()
