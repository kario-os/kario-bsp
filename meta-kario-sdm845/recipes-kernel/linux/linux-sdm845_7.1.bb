SUMMARY = "Linux for Snapdragon 845 phones (sdm845-mainline), configured as Nura configures it"
DESCRIPTION = "The sdm845-mainline kernel at the tag Nura's linux-postmarketos-qcom-sdm845 \
builds, with Nura's configuration as the base and Kario's fragments on top; deployed \
with the Android boot image the phone's bootloader loads, phone-initramfs in it (phone-bootimg)."
SECTION = "kernel"
LICENSE = "GPL-2.0-only"
LIC_FILES_CHKSUM = "file://COPYING;md5=6bc538ed5bd9a7fc9398086aedcd7e46"

# Nura's pmaports at the commit read (2026-11-17): linux-postmarketos-qcom-sdm845
# 7.1_rc1-r4 builds this tag with this configuration.
SDM845_TAG = "sdm845-7.1-rc1-r0"
NURA_PMAPORTS = "02c676bc2ab9044fd4b50426486e68e302d627f4"
SRC_URI = "git://gitlab.com/sdm845-mainline/linux.git;protocol=https;nobranch=1;tag=${SDM845_TAG};name=machine \
           https://gitlab.nura.eco/nura/pmaports/-/raw/${NURA_PMAPORTS}/device/community/linux-postmarketos-qcom-sdm845/config-postmarketos-qcom-sdm845.aarch64;name=defconfig;downloadfilename=nura-02c676bc-sdm845-defconfig \
          "
SRCREV_machine = "85f1df2a4ec71d7a91dd95a7a49f889d1595ffa8"
SRC_URI[defconfig.sha256sum] = "3ad5a18d99f322f635de3c9f31b54836b2995527e01d813e8acb557ea7374aed"
# The tag's tree alone, not the kernel's history.
BB_GIT_SHALLOW = "1"

# meta-phone's (lockdown, signed modules, Kario's fragments): it adds its
# files/ to FILESEXTRAPATHS, where phone-qcom.cfg and phone-usb-console.cfg
# are too.
require recipes-kernel/linux/phone-kernel.inc

# The Qualcomm platform's needs, the USB console of a board without a
# serial port, and the phone's own (this layer's files/); merged after the
# generic fragments.
SRC_URI += "file://phone-qcom.cfg file://phone-usb-console.cfg file://phone-fajita.cfg"

# The kernel's test drivers, which meta-phone gives only the emulator
# (kario's 24-sku-framework.md §8.10.2): vivid, the camera mediad falls
# back to when libcamera lists none (kario's 45-6t-checklist.md §14.35),
# and QEMU's virtio sound card, both as the 6T has had them. A product's
# kernel leaves them out.
SRC_URI += "file://phone-camera-sim.cfg file://phone-sound-sim.cfg"

# The kernel's hardening baseline (kario's 24-sku-framework.md §8.10.8),
# as the emulator's and the QCM6490 phones' linux-yocto take it, merged
# last: Nura's configuration has no hardened usercopy, no memory zeroed on
# allocation, user namespaces, and KEXEC_FILE without KEXEC_SIG, so root
# could kexec_file_load an unsigned kernel past lockdown. kario's own
# fragment, from the kario checkout this build takes meta-phone from
# (PHONE_FW_SRCDIR, meta-phone's layer.conf); "hardening" makes the kernel
# contract hold each item as an error, and do_phone_kconfig checks its
# lines as it does the others'.
FILESEXTRAPATHS:prepend := "${PHONE_FW_SRCDIR}/yocto/meta-phone/recipes-kernel/linux/files-hardening:"
SRC_URI += "file://phone-hardening.cfg"
PHONE_KERNEL_KCONFIG:append = " hardening"

# A call moved between the earpiece and the speaker is heard where it
# moved to (tests/q6voice-test.py).
SRC_URI += "file://0001-ASoC-qcom-q6voice-Follow-a-port-change-during-a-call.patch"

# An SMP2P bit that stays set runs its handler once, not again on every
# later interrupt of its edge (tests/smp2p-test.py).
SRC_URI += "file://0004-soc-qcom-smp2p-Reset-the-inbound-values-only-on-a-restart.patch"

# A 160 MHz access point's 5 GHz network is joined at 80 MHz: WCN3990's
# firmware claims a 160 MHz the chip lacks (tests/ath10k-vht-test.py).
SRC_URI += "file://0002-wifi-ath10k-Advertise-no-160-MHz-without-160-MHz-rates.patch"

# A panic's restart or a watchdog's reset boots again rather than stopping
# in the firmware's crash dump mode: qcom_scm's download mode, off unless
# qcom_scm.download_mode= asks, reaches the 6T's firmware only through the
# register the device tree names (tests/dload-test.py).
SRC_URI += "file://0003-arm64-dts-qcom-sdm845-Describe-the-download-mode-register.patch"

# The PMIC's power-on, warm reset and power-off reasons in one line of the
# log at boot, for kario's phone-lastboot: the power key held, the SoC's
# own reset (PS_HOLD) and a power loss told apart (tests/pon-reason-test.py).
SRC_URI += "file://0005-power-reset-qcom-pon-Log-the-PMIC-s-power-on-and-power-off-reasons.patch"

# The CDSP keeps sdm845.dtsi's 8 MiB, in which OxygenOS 11's firmware in
# the 6T's modem partition does not start ("segment outside memory
# range", report 019), so it stays down as in image 019. The 9 MiB layout
# (the MBA's, the SLPI's and the SPSS's regions 1 MiB up) let it power up
# in image 019b, and the phone reset at that moment in 11 of 12 boots
# (report 019b: the console's ramoops ends at "powering up cdsp", then a
# PMIC hard reset); it waits until a 6T boots it reliably.

# UFS no longer holds the crystal (bi_tcxo) through suspend: each runtime
# or system resume enabled all nine of its clocks, the crystal among them,
# once more than it disabled them, so the SoC never reached AOSS sleep.
# Upstream's (v7.4-rc1) enables the three lane clocks alone, and not twice
# (tests/ufs-lane-clk-test.py).
SRC_URI += "file://0007-scsi-ufs-ufs-qcom-Enable-only-lane-clocks-in-lane-clock-APIs.patch"

# The ADSP power collapses again once nothing plays: the speaker's back end
# enabled the quaternary MI2S bit clock in the ADSP at each start and
# never disabled it, so from the first sound on the speaker, or a start
# the amplifier refused, the ADSP stayed awake until a reboot (report
# 019-power: adsp 0 % three nights). Upstream's (v7.4-rc1) disables it
# when the last stream on the port stops. In snd-soc-sdm845, a module of
# this kernel's that the test kernels load too (tests/mi2s-clk-test.py).
SRC_URI += "file://0011-ASoC-qcom-sdm845-Disable-the-quaternary-MI2S-bit-clock-on-shutdown.patch"

# The ADSP power collapses again after a call: the SLIMbus channels a
# call's streams activated in the ADSP, the bus's manager, were never
# removed, so from the first call on, earpiece or speaker, the ADSP stayed
# awake until a reboot (report 019b). Upstream's 099460e42aa8 (v7.4-rc1)
# removes them when the stream stops (tests/slim-chan-test.py).
SRC_URI += "file://0012-slimbus-qcom-ngd-ctrl-Implement-disable_stream-callback.patch"

PV = "7.1~rc1"
LINUX_VERSION = "7.1-rc1"
LINUX_VERSION_EXTENSION = "-sdm845"
# A package version writes the release candidate as ~rc1 (sorting before
# 7.1), which never equals the Makefile's -rc1.
KERNEL_VERSION_SANITY_SKIP = "1"
KCONFIG_MODE = "alldefconfig"
COMPATIBLE_MACHINE = "^oneplus-fajita$"

inherit kernel kernel-yocto phone-bootimg

DEPENDS += "xz-native bc-native openssl-native util-linux-native elfutils-native gmp-native libmpc-native"

# The kernel is in the boot partition, not in the root file system.
RDEPENDS:${KERNEL_PACKAGE_NAME}-base = ""
RRECOMMENDS:${KERNEL_PACKAGE_NAME}-base = ""

DEPENDS:append:aarch64 = " libgcc"
KERNEL_CC:append:aarch64 = " ${TOOLCHAIN_OPTIONS}"
KERNEL_LD:append:aarch64 = " ${TOOLCHAIN_OPTIONS}"

# Every option Kario's fragments set must be in the configuration that is
# built (a module may become built in): one a dependency drops would only
# fail on the phone, where nothing can be seen, so it stops here.
python do_phone_kconfig() {
    import os, re
    with open(os.path.join(d.getVar('B'), '.config')) as f:
        have = {}
        for line in f:
            m = re.match(r'^(CONFIG_\w+)=(.*)$', line.strip())
            if m:
                have[m.group(1)] = m.group(2)
            m = re.match(r'^# (CONFIG_\w+) is not set$', line.strip())
            if m:
                have[m.group(1)] = 'n'
    missing = []
    for frag in sorted(f for f in os.listdir(d.getVar('UNPACKDIR')) if f.startswith('phone-') and f.endswith('.cfg')):
        with open(os.path.join(d.getVar('UNPACKDIR'), frag)) as f:
            for line in f:
                line = line.strip()
                m = re.match(r'^(CONFIG_\w+)=(.*)$', line) or re.match(r'^# (CONFIG_\w+) is (not) set$', line)
                if not m:
                    continue
                opt, want = m.group(1), 'n' if m.group(2) == 'not' else m.group(2)
                got = have.get(opt, 'n')
                if got != want and not (want == 'm' and got == 'y'):
                    missing.append('%s=%s (%s: %s)' % (opt, want, frag, got))
    if missing:
        bb.fatal("the kernel configuration lacks what Kario's fragments set:\n  " + "\n  ".join(missing))
}
addtask phone_kconfig after do_configure before do_compile
