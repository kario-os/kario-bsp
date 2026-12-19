require linux-sdm845_7.1.bb

SUMMARY = "linux-sdm845 with the deep-sleep fixes (ALC, UFS clocks, PDC wake, rpmh): a test kernel, never flashed"
DESCRIPTION = "The OnePlus 6T's kernel as linux-sdm845 builds it, with four patches more: \
the ALC vote the bootloader leaves in RPMh dropped, UFS no longer holding the crystal, \
the PMIC's interrupts waking the SoC through the PDC, and RPMh waiting for a late TX done. \
Its boot image, boot-oneplus-fajita-sleeptest.img, is for fastboot boot (kario's \
45-6t-checklist.md, 14.19 item 2), never for boot_a or boot_b; no image installs anything of it."

# The ALC test kernel's patch: with ALC voted the SoC reaches neither CX
# collapse nor AOSS sleep, and the three below show only once it does.
SRC_URI += "file://0006-interconnect-qcom-bcm-voter-Clear-the-ALC-vote-left-by-the-bootloader.patch"

# Upstream's (v7.4-rc1): every runtime or system resume of UFS enabled all
# nine of its clocks, the crystal (bi_tcxo) among them, once more than it
# disabled them (tests/ufs-lane-clk-test.py).
SRC_URI += "file://0007-scsi-ufs-ufs-qcom-Enable-only-lane-clocks-in-lane-clock-APIs.patch"

# A TX done later than 10 s no longer completes freed memory; one that never
# comes now hangs its caller instead of failing it (tests/rpmh-timeout-test.py).
SRC_URI += "file://0008-soc-qcom-rpmh-keep-waiting-after-a-TX-done-timeout.patch"

# The power key, RTC alarms and the charger wake the SoC from CX collapse:
# the GIC is off there, the PDC is not (tests/spmi-pdc-test.py).
SRC_URI += "file://0009-arm64-dts-qcom-sdm845-route-the-SPMI-arbiter-interrupt-through-the-PDC.patch"

# Built in the build directory of the image it is booted with, beside
# linux-sdm845: the modules on userdata load only into a kernel carrying
# that directory's key (phone-kernel.inc), at the same release. An
# alternate kernel (kernel.bbclass): packages, work directory and deploy
# directory of its own. kario.sleeptest=1 shows in /proc/cmdline which
# kernel runs. base.bbclass skips a recipe providing virtual/kernel that
# PREFERRED_PROVIDER_virtual/kernel does not name; the machine's kernel
# stays linux-sdm845.
KERNEL_PACKAGE_NAME = "kernel-sleeptest"
PROVIDES:remove = "virtual/kernel"
PHONE_BOOTIMG_NAME = "boot-${MACHINE}-sleeptest.img"
PHONE_BOOTIMG_CMDLINE:append = " kario.sleeptest=1"
