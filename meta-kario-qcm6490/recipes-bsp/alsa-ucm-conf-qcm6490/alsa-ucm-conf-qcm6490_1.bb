SUMMARY = "ALSA UCM profile of Kario's QCM6490 reference phones"
DESCRIPTION = "The sound card of kario's boards qcm6490-ref and qcm6490-flip (its \
24-sku-framework.md §9.13): media on the MAX98357A amplifier and the WCD9370's \
microphone (HiFi); a call on the WCD9370's earpiece or the amplifier with the \
microphone (Voice Call). Written for Kario, beside alsa-ucm-conf. Not tried on a \
phone: there is no board yet."
LICENSE = "Apache-2.0"
LIC_FILES_CHKSUM = "file://${COMMON_LICENSE_DIR}/Apache-2.0;md5=89aea4e17d99a7cacdbeed46a0096b10"

SRC_URI = "file://ucm2/Kario/qcm6490/qcm6490.conf \
           file://ucm2/Kario/qcm6490/HiFi.conf \
           file://ucm2/Kario/qcm6490/VoiceCall.conf"
S = "${UNPACKDIR}"

inherit allarch

do_install() {
    ucm=${D}${datadir}/alsa/ucm2
    install -d $ucm/Kario/qcm6490 $ucm/conf.d/qcm6490
    install -m 0644 ${S}/ucm2/Kario/qcm6490/*.conf $ucm/Kario/qcm6490/
    # The sound card's driver name (sm8250.c's qcm6490) and the model the
    # carrier's device tree gives it lead to the profile.
    ln -s ../../Kario/qcm6490/qcm6490.conf "$ucm/conf.d/qcm6490/Kario QCM6490.conf"
}

FILES:${PN} = "${datadir}/alsa/ucm2"
RDEPENDS:${PN} = "alsa-ucm-conf"
