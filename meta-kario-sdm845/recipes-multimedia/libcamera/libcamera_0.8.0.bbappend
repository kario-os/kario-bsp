# The 6T's cameras through the simple pipeline (CAMSS, whose ISP Linux does
# not drive) and the software ISP, as Nura has them (pmaports d49e693d,
# temp/libcamera; the cameras in 39-oneplus-6t.md §14): its two patches to 0.8.0, the
# second of which reads the front IMX371's quad-Bayer pixels as their 2x2
# cells (without it the front camera's colours are wrong), and its tuning
# files for the three sensors (black level, colour matrices; CC0-1.0, like
# libcamera's own), which the software ISP looks up by the sensor's name.
FILESEXTRAPATHS:prepend := "${THISDIR}/files:"

SRC_URI += " \
    file://0001-libcamera-software_isp-Allow-limiting-output-sizes.patch \
    file://0002-libcamera-Add-quad-Bayer-CFA-layout-support.patch \
    file://imx519.yaml \
    file://imx371.yaml \
    file://imx376.yaml \
"

do_install:append() {
    install -d ${D}${datadir}/libcamera/ipa/softisp
    for sensor in imx519 imx371 imx376; do
        install -m 0644 ${UNPACKDIR}/$sensor.yaml ${D}${datadir}/libcamera/ipa/softisp/
    done
}
