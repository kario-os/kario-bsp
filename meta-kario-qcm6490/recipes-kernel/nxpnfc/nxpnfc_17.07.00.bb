SUMMARY = "NXP's SN220 drivers: the NFC controller's raw NCI node and its eSE's SPI node"
DESCRIPTION = "NXP's out-of-tree drivers for the SN220 on Kario's QCM6490 candybars \
(kario docs/24-sku-framework.md §9.14, docs/30-nfc.md §8.2): nfc_i2c binds \
nxp,sn-nci and gives phone-nfcd /dev/nxp-nci, one NCI packet per read or \
write; p73 binds nxp,p61 and gives /dev/p73, the eSE's SPI, which the \
controller powers. Both at NXP's 17.07 release tag, which builds for \
linux-yocto 6.18 as it is, plus Kario's patches: /dev/nxp-nci under its I2C \
device, so that phone-nfcd reaches its power/wakeup; no second unlock on \
close; an eSE probed without the interrupt and reset GPIOs the SN220's \
design does without. Not Qualcomm's variant (qcom,sn-nci, /dev/nq-nci). \
Not tried on a phone."
HOMEPAGE = "https://github.com/NXPNFCProject/NXPNFC_I2CDriver"
# NXP's sources: GPL-2.0 or later, as their headers have it; Kario's
# patches under the same.
LICENSE = "GPL-2.0-or-later"
LIC_FILES_CHKSUM = "file://LICENSE.txt;md5=2c1c00f9d3ed9e24fa69b932b7e7aff2 \
                    file://nfc/common.c;beginline=1;endline=18;md5=a9d0acf79afce8414dee851a4606b8ce \
                    file://ese/ese_spi.c;beginline=1;endline=19;md5=ee70c7832b266c1cf02aca9ceb4545f5"

# NXP's release tag, the same in both repositories; the eSE's driver is the
# ese directory of its own.
NXP_TAG = "NFC_AR_00_7E800_17.07.00_OpnSrc"
SRC_URI = "git://github.com/NXPNFCProject/NXPNFC_I2CDriver.git;protocol=https;nobranch=1;tag=${NXP_TAG};name=nfc;destsuffix=${BP} \
           git://github.com/NXPNFCProject/NXPESE_SPIDriver.git;protocol=https;nobranch=1;tag=${NXP_TAG};name=ese;subpath=ese;destsuffix=${BP}/ese \
           file://Makefile;subdir=${BP} \
           file://Kbuild;subdir=${BP} \
           file://0001-nfc-Create-dev-nxp-nci-under-the-I2C-device.patch \
           file://0002-nfc-Unlock-dev_ref_mutex-only-where-it-is-held.patch \
           file://0003-ese-Probe-without-an-interrupt-or-reset-GPIO.patch"
SRCREV_nfc = "490936ea559af8ff15d84c11dd11b7ce81e543ae"
SRCREV_ese = "189c5e4c55b6fe5238138352fb5d0883f73c588c"
SRCREV_FORMAT = "nfc_ese"
S = "${UNPACKDIR}/${BP}"

# The candybars' parts: the 6T's PN553 has mainline's nxp-nci, in its own
# kernel (meta-kario-sdm845).
COMPATIBLE_MACHINE = "kario-qcm6490"

inherit phone-module
