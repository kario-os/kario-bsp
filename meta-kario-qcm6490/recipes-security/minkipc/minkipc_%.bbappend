# meta-qcom's minkipc (MinkIPC, MinkTEEC, qtee_supplicant) as the QCM6490
# phones take it (README, "QTEE"):
# - qtee_supplicant starts with /dev/tee0 and with nothing else (Kario's
#   99-qcomtee-udev.rules in place of minkipc's; not enabled for
#   multi-user.target). Its unit binds to /dev/tee0: started where QTEE
#   gave none, it would wait for the device's timeout, and
#   phone-keystored, which the drop-in orders after it, with it.
# - qtee_supplicant runs as a user of its own in a sandbox, with
#   CAP_SYS_RAWIO alone (its drop-in), not as root as minkipc's unit has
#   it; the RPMB nodes it serves are its group's, QTEE's directories its
#   user's (sfsconfig.service's drop-in).
# - /dev/tee0 is qteeclnt's, a group for QTEE's clients, which
#   qtee_supplicant joins (its drop-in): a client in its group would open
#   the RPMB nodes too. phone-keystored joins it the day Kario has a QTEE
#   TA (README, "QTEE").
# - No TA: minkipc's test-signed ones are under Qualcomm's No-Login Binary
#   License, which binds whoever installs them, and its text would not be
#   in the image. /lib/qtee-tas stays, empty: the place a developer mounts
#   them on an unfused sample.
# - Not mount-tee-partition: it formats the persist partition when it
#   finds no ext4 there or e2fsck finds it damaged, and the module's
#   partition of that name holds the factory's calibration.
# - minkipc's test programs (BUILD_UNITTEST) and rpmb_client, which
#   provisions and erases the RPMB key for good, in packages of their own
#   that no image has.
FILESEXTRAPATHS:prepend := "${THISDIR}/files:"
SRC_URI += "file://qteesupplicant.service.d/10-kario.conf file://sfsconfig.service.d/10-kario.conf \
            file://99-qcomtee-udev.rules file://99-qcomtee-rpmb.rules"

inherit useradd

do_install:append() {
    rm -rf ${D}${nonarch_base_libdir}/qtee-tas/*
    install -m 0644 ${UNPACKDIR}/99-qcomtee-udev.rules ${D}${nonarch_libdir}/udev/rules.d/
    install -m 0644 ${UNPACKDIR}/99-qcomtee-rpmb.rules ${D}${nonarch_libdir}/udev/rules.d/
    install -d ${D}${systemd_system_unitdir}/qteesupplicant.service.d ${D}${systemd_system_unitdir}/sfsconfig.service.d
    install -m 0644 ${UNPACKDIR}/qteesupplicant.service.d/10-kario.conf ${D}${systemd_system_unitdir}/qteesupplicant.service.d/
    install -m 0644 ${UNPACKDIR}/sfsconfig.service.d/10-kario.conf ${D}${systemd_system_unitdir}/sfsconfig.service.d/
}

USERADD_PACKAGES = "${PN}-qteesupplicant"
USERADD_PARAM:${PN}-qteesupplicant = "--system --no-create-home --home-dir / --shell /bin/false --user-group qteesupplicant"
GROUPADD_PARAM:${PN}-qteesupplicant = "--system qteeclnt"

SYSTEMD_AUTO_ENABLE:${PN}-qteesupplicant = "disable"
RDEPENDS:${PN}:remove = "${PN}-ta"
RRECOMMENDS:${PN}-qteesupplicant:remove = "mount-tee-partition"
FILES:${PN}-qteesupplicant += "${systemd_system_unitdir}/qteesupplicant.service.d ${systemd_system_unitdir}/sfsconfig.service.d \
                               ${nonarch_libdir}/udev/rules.d/99-qcomtee-rpmb.rules ${nonarch_base_libdir}/qtee-tas"

# After ${PN}-qteesupplicant, which takes qtee_supplicant; ${PN}-tests
# takes the rest of ${bindir}.
PACKAGE_BEFORE_PN += "${PN}-rpmb ${PN}-tests"
FILES:${PN}-rpmb = "${bindir}/rpmb_client"
RDEPENDS:${PN}-rpmb = "${PN}-qteesupplicant"
FILES:${PN}-tests = "${bindir}"
RDEPENDS:${PN}-tests = "${PN}-qteesupplicant"
