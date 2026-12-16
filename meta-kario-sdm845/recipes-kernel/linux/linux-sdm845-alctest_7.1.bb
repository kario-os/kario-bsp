require linux-sdm845_7.1.bb

SUMMARY = "linux-sdm845 with the ALC vote the bootloader leaves dropped: a test kernel, never flashed"
DESCRIPTION = "The OnePlus 6T's kernel as linux-sdm845 builds it, with one patch more: the \
BCM voter replaces the ALC vote the bootloader leaves in RPMh. Its boot image, \
boot-oneplus-fajita-alctest.img, is for one night's fastboot boot (kario's 39-oneplus-6t.md, \
14.19 item 2), never for boot_a or boot_b; no image installs anything of it."

# Michael Auer's v2 as posted (2026-11-20), the form a OnePlus 6 ran for a
# night: CX collapse in 139 suspends, 7.6 of 8.9 h, about 27 mA. Of its
# three writes only the active-only (12, 0) reaches the hardware:
# rpmh_flush() skips the equal (0, 0) sleep and wake values, so (12, 0)
# stays through suspend (tests/alc-vote-test.py).
SRC_URI += "file://0006-interconnect-qcom-bcm-voter-Clear-the-ALC-vote-left-by-the-bootloader.patch"

# Built in the build directory of the image it is booted with, beside
# linux-sdm845: the modules on userdata load only into a kernel carrying
# that directory's key (phone-kernel.inc), at the same release. An
# alternate kernel (kernel.bbclass): packages, work directory and deploy
# directory of its own. kario.alctest=1 shows in /proc/cmdline which of
# the two kernels runs. base.bbclass skips a recipe providing virtual/kernel
# that PREFERRED_PROVIDER_virtual/kernel does not name; the machine's
# kernel stays linux-sdm845.
KERNEL_PACKAGE_NAME = "kernel-alctest"
PROVIDES:remove = "virtual/kernel"
PHONE_BOOTIMG_NAME = "boot-${MACHINE}-alctest.img"
PHONE_BOOTIMG_CMDLINE:append = " kario.alctest=1"
