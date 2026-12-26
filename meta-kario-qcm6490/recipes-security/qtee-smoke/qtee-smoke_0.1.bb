SUMMARY = "QTEE's first check on a QCM6490 board: the PKCS#11 TA's ping through MinkTEEC"
DESCRIPTION = "qtee-smoke opens a session with the PKCS#11 TA through MinkTEEC, the \
GlobalPlatform TEE Client API of meta-qcom's minkipc, and asks the TA its version; its \
exit status says how far QTEE, qcomtee and qtee_supplicant got. A bring-up tool for an \
unfused sample with the test-signed TAs (README, QTEE): in no image. Written for Kario."
LICENSE = "Apache-2.0"
LIC_FILES_CHKSUM = "file://${COMMON_LICENSE_DIR}/Apache-2.0;md5=89aea4e17d99a7cacdbeed46a0096b10"

SRC_URI = "file://qtee-smoke.c"
S = "${UNPACKDIR}"

DEPENDS = "minkipc"

do_compile() {
    ${CC} ${CFLAGS} ${LDFLAGS} -std=c11 -Wall -Wextra -o ${B}/qtee-smoke ${S}/qtee-smoke.c -lminkteec
}

do_install() {
    install -d ${D}${bindir}
    install -m 0755 ${B}/qtee-smoke ${D}${bindir}/
}

RDEPENDS:${PN} = "minkipc-qteesupplicant"
