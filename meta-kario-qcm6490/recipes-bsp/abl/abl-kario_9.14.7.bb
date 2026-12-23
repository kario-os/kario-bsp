SUMMARY = "Kario's ABL for QCM6490: Qualcomm's LinuxLoader with Kario's rules and AVB key"
DESCRIPTION = "The bootloader XBL starts from abl_a/b (kario docs/43 §8.8.2, path A): \
CodeLinaro's edk2 QcomModulePkg at the module's QCM6490 tag, built with edk2's \
CLANG35 toolchain, plus Kario's patches: fastboot, unlocking (frp's bit, a data \
wipe on every change of the lock state), the boot state, rollback indexes and the \
command line (kario.factory=1, kario.rescue=1 for a recovery boot) decided by \
kario's boot/policy module, the same the emulator's U-Boot calls; the build's AVB \
public key built in as OEMPublicKey. It boots Kario's partition table: a dtbo \
only where the slot's vbmeta describes one, a boot image's only device tree \
without Qualcomm's ids. Every power-on by a charger but a rescue boot is \
charger mode, whatever devinfo says, and spends no try of a slot on trial. \
On a SKU whose panel is mounted sideways its menus are turned upright. \
The boot state and root of trust still go to \
QTEE's keymaster. Deploys LinuxLoader.efi and abl.elf unsigned: the OEM signing \
step (kario-oemsign) signs abl.elf. Not tried on a phone."
HOMEPAGE = "https://git.codelinaro.org/clo/la/abl/tianocore/edk2"
# edk2's packages (BSD-2-Clause), Qualcomm's QcomModulePkg and Kario's
# patches (BSD-3-Clause), kario's rules module (MIT).
LICENSE = "BSD-2-Clause & BSD-3-Clause & MIT"
LIC_FILES_CHKSUM = "file://MdePkg/License.txt;md5=ffd52cf9a8e0e036b9a61a0de2dc87ed \
                    file://QcomModulePkg/Application/LinuxLoader/LinuxLoader.c;beginline=1;endline=28;md5=3579b8352888d32afa162cdce68bd7b9 \
                    file://${UNPACKDIR}/policy/LICENSE;md5=18cfa3c5848becb1c0a82dc587e78255"

# The module vendor's QCM6490 release tag; replace it with the tag of the
# module's own release once its ABL is known (kario docs/43 §8.8.2).
ABL_TAG = "LA.UM.9.14.7.r1-04400-QCM6490.QISI15.0"
SRC_URI = "git://git.codelinaro.org/clo/la/abl/tianocore/edk2.git;protocol=https;nobranch=1;tag=${ABL_TAG};name=abl \
           file://0001-QcomModulePkg-Kario-s-bootloader-rules-in-a-library-.patch \
           file://0002-QcomModulePkg-fastboot-by-Kario-s-rules.patch \
           file://0003-QcomModulePkg-boot-state-and-rollback-by-Kario-s-rul.patch \
           file://0004-QcomModulePkg-rescue-boots-and-the-command-line-by-K.patch \
           file://0005-BaseTools-GenFw-AArch64-place-relative-data-relocati.patch \
           file://0006-QcomModulePkg-room-in-the-firmware-volume-for-Kario-.patch \
           file://0007-QcomModulePkg-dtbo-only-where-the-slot-has-one.patch \
           file://0008-QcomModulePkg-a-boot-image-s-only-device-tree-as-it-.patch \
           file://0009-QcomModulePkg-a-charger-mode-boot-counts-no-try-of-i.patch \
           file://0010-QcomModulePkg-charger-mode-whatever-devinfo-says.patch \
           file://0011-QcomModulePkg-menus-upright-on-a-sideways-panel.patch \
           file://abl-build.sh \
           file://abl-pubkey.py \
           file://policy"
SRCREV_abl = "831abc579803d9c24030bc6a533d5013b2fc909d"
# The tag's tree alone: the repository holds every LA release's branches
# and tags (some 13,000 refs), which a mirror of it would fetch.
BB_GIT_SHALLOW = "1"

# kario's boot/policy, from the kario checkout this build takes meta-phone
# from (PHONE_FW_SRCDIR, meta-phone's layer.conf): a release's kas file
# pins that checkout's commit.
FILESEXTRAPATHS:prepend := "${PHONE_FW_SRCDIR}/boot:"

# The public half of the key vbmeta is signed with (phone-avb.bbclass).
PHONE_OTA_KEYS ??= "${TOPDIR}/../ota-keys"
PHONE_AVB_PUBKEY ??= "${PHONE_OTA_KEYS}/avb.pub.pem"
# fastboot's product and the bootloader version's prefix.
ABL_PRODUCT ??= "${MACHINE}"

COMPATIBLE_MACHINE = "qcm6490"
PACKAGE_ARCH = "${MACHINE_ARCH}"

# Freestanding firmware: clang and the cross binutils, no C library or GCC
# for the machine's tune.
INHIBIT_DEFAULT_DEPS = "1"
DEPENDS = "clang-native python2-native virtual/cross-binutils"

inherit deploy nopackages python3native

do_configure () {
    sh ${UNPACKDIR}/abl-build.sh prepare ${S} ${UNPACKDIR}/policy ${PHONE_AVB_PUBKEY}
}
# True: bitbake hashes only those, and the shared sstate must not hand one
# build directory an ABL with another's key built in.
do_configure[file-checksums] += "${PHONE_AVB_PUBKEY}:True"
do_configure[vardeps] += "PHONE_AVB_PUBKEY"

# The SKUs whose panel is mounted sideways (the machine's PHONE_ROTATE_SKUS;
# a product's layer adds its own): the menus turned a quarter clockwise, as
# the renderer turns its frames and fbcon the console (patch 0011). The
# task hash takes the define, not PHONE_SKU: the SKUs of one machine
# without it share one ABL in the shared sstate.
ABL_ROTATE_CFLAGS = "${@'-DKARIO_ABL_ROTATE_CW' if d.getVar('PHONE_SKU') in (d.getVar('PHONE_ROTATE_SKUS') or '').split() else ''}"
ABL_ROTATE_CFLAGS[vardepvalue] = "${ABL_ROTATE_CFLAGS}"

# BaseTools' host programs with the build host's compiler and ar (its
# makefiles take AR from the environment, where bitbake puts the target's);
# the bootloader itself with clang for aarch64 and the cross binutils.
do_compile () {
    CC="${BUILD_CC}" CXX="${BUILD_CXX}" AR="${BUILD_AR}" \
    CLANG_BIN=${STAGING_BINDIR_NATIVE}/ CLANG_PREFIX=${TARGET_PREFIX} \
    PYTHON2=${STAGING_BINDIR_NATIVE}/python2 ABL_PRODUCT="${ABL_PRODUCT}" \
    ABL_CLANG_FLAGS="${ABL_ROTATE_CFLAGS}" \
    sh ${UNPACKDIR}/abl-build.sh build ${S} ${B}
}
do_compile[vardeps] += "ABL_PRODUCT ABL_ROTATE_CFLAGS"

do_deploy () {
    install -m 0644 ${B}/LinuxLoader.efi ${DEPLOYDIR}/LinuxLoader.efi
    install -m 0644 ${B}/abl.elf ${DEPLOYDIR}/abl-unsigned.elf
}
addtask deploy after do_compile before do_build

EXCLUDE_FROM_WORLD = "1"
