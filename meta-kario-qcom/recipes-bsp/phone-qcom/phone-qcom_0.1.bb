SUMMARY = "Kario's glue for Qualcomm phones: the SIM's provisioning session and phone book, the modem's carrier configuration and IMS registration, the modem's GNSS engine, the Bluetooth address, the A/B boot slot, the sound card's routing"
DESCRIPTION = "What Android's vendor stack does on a Qualcomm phone and the mainline system \
has to do itself: open the SIM's provisioning session for ModemManager and keep it \
open as SIM cards are inserted, removed or swapped (phone-qcom-uim), \
activate the configuration the modem holds for the SIM's carrier (phone-qcom-pdc), give \
WCN3990's Bluetooth an address (phone-qcom-btaddr), mark the boot slot successful so the \
bootloader keeps booting it (phone-qcom-abslot), let RAUC keep the system slots in the \
bootloader's A/B slots (phone-qcom-rauc), have phone-audiod set the sound card up \
through its UCM profile for media and for calls (phone-qcom-audio), let the modem's calls \
and messages wake a suspended phone (phone-qcom-wake), keep the modem and \
Wi-Fi off in charger mode (phone-qcom-charger; on SC7280 Wi-Fi alone, \
phone-qcom-charger-sc7280), tell phone-telephonyd the modem's \
IMS (VoLTE) registration (phone-qcom-ims) and read it the SIM's phone book, which \
ModemManager has no interface for (phone-qcom-phonebook), let the modem's GNSS engine run for the \
phone and give it the network's position while it searches (phone-qcom-gnss), \
open, carry and close the SIM's logical channels for phone-telephonyd, the SIM as a \
secure element, which ModemManager has no interface for either (phone-qcom-uicc). \
phone-qcom-uim also has rmtfs, \
tqftpserv and ModemManager restarted however often they fail; with phone-qcom-rmtfs-writable \
the modem keeps what it writes to its own partitions, as on Android. Written for Kario; Nura's \
equivalents (msm-modem-uim-selection, bootmac, qbootctl, callaudiod) are GPL-3.0; \
gnss-setup makes the two qmicli calls of their modem-gnss.service, not copied from it."
LICENSE = "Apache-2.0"
LIC_FILES_CHKSUM = "file://${COMMON_LICENSE_DIR}/Apache-2.0;md5=89aea4e17d99a7cacdbeed46a0096b10"

SRC_URI = "file://abslot.c file://btaddr.c file://uim-select file://pdc-select file://pdc-carriers file://rauc-abl file://ims-status file://sim-phonebook \
           file://gnss-setup file://gnss-inject-position file://phone-qcom-gnss.service \
           file://uicc.c file://phone-qcom-uicc.socket file://phone-qcom-uicc.service \
           file://phone-qcom-abslot.service file://phone-qcom-uim.service file://phone-qcom-uim-watch.service \
           file://phone-qcom-pdc.service \
           file://phone-qcom-btaddr.service file://phone-audiod-ucm.conf.in file://60-phone-qcom-wake.rules.in \
           file://charger-modprobe.conf file://charger-modprobe-sc7280.conf \
           file://modem-restart.conf file://modemmanager-restart.conf \
           file://rmtfs-writable.conf"
S = "${UNPACKDIR}"

# phone-qcom-uicc: libqmi 1.36 or later (Open Logical Channel, Send APDU).
DEPENDS = "libqmi glib-2.0"

inherit systemd pkgconfig

# The machine's sound card as phone-audiod sets it up (phone-qcom-audio):
# the UCM card; for media the verb, the device and the PCM they route;
# during a call the verb, the earpiece and the speaker with the PCMs they
# route, and the microphone, left out while the call is muted. Without a
# call verb calls do not change the set-up; without a call speaker the
# call stays on the earpiece.
PHONE_AUDIO_UCM_CARD ??= "hw:0"
PHONE_AUDIO_UCM_VERB ??= "HiFi"
PHONE_AUDIO_UCM_DEVICE ??= "Speaker"
PHONE_AUDIO_PCM ??= "plughw:0,0"
PHONE_AUDIO_UCM_CALL_VERB ??= ""
PHONE_AUDIO_UCM_EARPIECE ??= ""
PHONE_AUDIO_EARPIECE_PCM ??= ""
PHONE_AUDIO_UCM_CALL_SPEAKER ??= ""
PHONE_AUDIO_CALL_SPEAKER_PCM ??= ""
PHONE_AUDIO_UCM_CALL_MIC ??= ""
# The modem's remoteproc, whose QRTR channel wakes the phone
# (phone-qcom-wake): the platform device's name, sdm845's MSS.
PHONE_QCOM_MODEM_RPROC ??= "4080000.remoteproc"
PACKAGE_ARCH = "${MACHINE_ARCH}"

do_compile() {
    ${CC} ${CFLAGS} ${LDFLAGS} -std=c11 -Wall -Wextra -o ${B}/phone-abslot ${S}/abslot.c
    ${CC} ${CFLAGS} ${LDFLAGS} -std=c11 -Wall -Wextra -o ${B}/phone-btaddr ${S}/btaddr.c
    ${CC} ${CFLAGS} ${LDFLAGS} -std=c11 -Wall -Wextra -o ${B}/phone-qcom-uicc ${S}/uicc.c $(pkg-config --cflags --libs qmi-glib gio-2.0)
}

do_install() {
    install -d ${D}${bindir} ${D}${libexecdir}/phone-qcom ${D}${systemd_system_unitdir}
    install -m 0755 ${B}/phone-abslot ${B}/phone-btaddr ${D}${bindir}/
    install -m 0755 ${S}/uim-select ${S}/pdc-select ${S}/gnss-setup ${D}${libexecdir}/phone-qcom/
    install -m 0755 ${B}/phone-qcom-uicc ${D}${libexecdir}/phone-qcom/
    install -d ${D}${datadir}/phone-qcom
    install -m 0644 ${S}/pdc-carriers ${D}${datadir}/phone-qcom/
    # Where phone-telephonyd looks for the program (telephonyd/src/main.cpp).
    install -d ${D}${libexecdir}/phone-telephonyd
    install -m 0755 ${S}/ims-status ${S}/sim-phonebook ${D}${libexecdir}/phone-telephonyd/
    install -d ${D}${nonarch_libdir}/phone
    install -m 0755 ${S}/rauc-abl ${D}${nonarch_libdir}/phone/
    # Where kario's Shell looks for it (shell/location_net.go).
    install -m 0755 ${S}/gnss-inject-position ${D}${nonarch_libdir}/phone/
    install -d ${D}${nonarch_libdir}/phone/charger-modprobe.d
    install -m 0644 ${S}/charger-modprobe.conf ${D}${nonarch_libdir}/phone/charger-modprobe.d/qcom.conf
    install -m 0644 ${S}/charger-modprobe-sc7280.conf ${D}${nonarch_libdir}/phone/charger-modprobe.d/qcom-sc7280.conf
    install -m 0644 ${S}/phone-qcom-abslot.service ${S}/phone-qcom-uim.service ${S}/phone-qcom-uim-watch.service \
        ${S}/phone-qcom-pdc.service \
        ${S}/phone-qcom-btaddr.service ${S}/phone-qcom-gnss.service \
        ${S}/phone-qcom-uicc.socket ${S}/phone-qcom-uicc.service ${D}${systemd_system_unitdir}/
    for unit in rmtfs tqftpserv; do
        install -d ${D}${systemd_system_unitdir}/$unit.service.d
        install -m 0644 ${S}/modem-restart.conf ${D}${systemd_system_unitdir}/$unit.service.d/10-phone-qcom.conf
    done
    install -m 0644 ${S}/rmtfs-writable.conf ${D}${systemd_system_unitdir}/rmtfs.service.d/20-phone-qcom-writable.conf
    install -d ${D}${systemd_system_unitdir}/ModemManager.service.d
    install -m 0644 ${S}/modemmanager-restart.conf ${D}${systemd_system_unitdir}/ModemManager.service.d/10-phone-qcom.conf
    install -d ${D}${systemd_system_unitdir}/phone-audiod.service.d
    sed -e 's|@CARD@|${PHONE_AUDIO_UCM_CARD}|' -e 's|@VERB@|${PHONE_AUDIO_UCM_VERB}|' \
        -e 's|@DEVICE@|${PHONE_AUDIO_UCM_DEVICE}|' -e 's|@PCM@|${PHONE_AUDIO_PCM}|' \
        -e 's|@CALL_VERB@|${PHONE_AUDIO_UCM_CALL_VERB}|' -e 's|@EARPIECE@|${PHONE_AUDIO_UCM_EARPIECE}|' \
        -e 's|@EARPIECE_PCM@|${PHONE_AUDIO_EARPIECE_PCM}|' -e 's|@CALL_SPEAKER@|${PHONE_AUDIO_UCM_CALL_SPEAKER}|' \
        -e 's|@CALL_SPEAKER_PCM@|${PHONE_AUDIO_CALL_SPEAKER_PCM}|' -e 's|@CALL_MIC@|${PHONE_AUDIO_UCM_CALL_MIC}|' \
        ${S}/phone-audiod-ucm.conf.in > ${D}${systemd_system_unitdir}/phone-audiod.service.d/10-phone-qcom.conf
    install -d ${D}${nonarch_base_libdir}/udev/rules.d
    sed 's|@MODEM@|${PHONE_QCOM_MODEM_RPROC}|' ${S}/60-phone-qcom-wake.rules.in > ${D}${nonarch_base_libdir}/udev/rules.d/60-phone-qcom-wake.rules
}

# ${PN}-rmtfs-writable before ${PN}-uim, whose FILES take the rest of
# rmtfs.service.d; ${PN}-charger-sc7280 before ${PN}-charger, whose FILES
# take the rest of charger-modprobe.d.
PACKAGES =+ "${PN}-abslot ${PN}-rauc ${PN}-rmtfs-writable ${PN}-uim ${PN}-pdc ${PN}-btaddr ${PN}-audio ${PN}-wake ${PN}-charger-sc7280 ${PN}-charger ${PN}-ims ${PN}-phonebook ${PN}-gnss ${PN}-uicc"
SYSTEMD_PACKAGES = "${PN}-abslot ${PN}-uim ${PN}-pdc ${PN}-btaddr ${PN}-gnss ${PN}-uicc"
SYSTEMD_SERVICE:${PN}-abslot = "phone-qcom-abslot.service"
SYSTEMD_SERVICE:${PN}-uim = "phone-qcom-uim.service phone-qcom-uim-watch.service"
SYSTEMD_SERVICE:${PN}-pdc = "phone-qcom-pdc.service"
SYSTEMD_SERVICE:${PN}-btaddr = "phone-qcom-btaddr.service"
SYSTEMD_SERVICE:${PN}-gnss = "phone-qcom-gnss.service"
# Enabled is the socket; it starts the service.
SYSTEMD_SERVICE:${PN}-uicc = "phone-qcom-uicc.socket"
FILES:${PN}-abslot = "${bindir}/phone-abslot ${systemd_system_unitdir}/phone-qcom-abslot.service"
# What meta-phone's phone-initramfs installs where ABL keeps the slot:
# a name of the BSP contract, no vendor's (kario's 24-sku-framework.md §8.7.3).
RPROVIDES:${PN}-abslot = "phone-abslot"
FILES:${PN}-rauc = "${nonarch_libdir}/phone/rauc-abl"
# rauc-abl reads and writes the boot state with meta-phone's slot-choose.
RDEPENDS:${PN}-rauc = "${PN}-abslot phone-ota-choose"
FILES:${PN}-uim = "${libexecdir}/phone-qcom/uim-select ${systemd_system_unitdir}/phone-qcom-uim.service \
                   ${systemd_system_unitdir}/phone-qcom-uim-watch.service \
                   ${systemd_system_unitdir}/rmtfs.service.d ${systemd_system_unitdir}/tqftpserv.service.d \
                   ${systemd_system_unitdir}/ModemManager.service.d"
FILES:${PN}-pdc = "${libexecdir}/phone-qcom/pdc-select ${datadir}/phone-qcom ${systemd_system_unitdir}/phone-qcom-pdc.service"
RDEPENDS:${PN}-pdc = "${PN}-uim libqmi"
FILES:${PN}-btaddr = "${bindir}/phone-btaddr ${systemd_system_unitdir}/phone-qcom-btaddr.service"
FILES:${PN}-audio = "${systemd_system_unitdir}/phone-audiod.service.d"
FILES:${PN}-charger = "${nonarch_libdir}/phone/charger-modprobe.d"
# Charger mode's blacklist on SC7280, whose modem, ADSP, CDSP and WPSS all
# run under qcom_q6v5_pas: Wi-Fi's driver alone.
FILES:${PN}-charger-sc7280 = "${nonarch_libdir}/phone/charger-modprobe.d/qcom-sc7280.conf"
RDEPENDS:${PN}-uim = "libqmi rmtfs tqftpserv modemmanager"
# rmtfs without -r: the modem writes its own partitions (rmtfs-writable.conf).
# A machine takes it only for a phone whose tester backs them up first.
FILES:${PN}-rmtfs-writable = "${systemd_system_unitdir}/rmtfs.service.d/20-phone-qcom-writable.conf"
RDEPENDS:${PN}-rmtfs-writable = "rmtfs"
RDEPENDS:${PN}-audio = "alsa-utils-alsaucm"
FILES:${PN}-wake = "${nonarch_base_libdir}/udev/rules.d/60-phone-qcom-wake.rules"
FILES:${PN}-ims = "${libexecdir}/phone-telephonyd/ims-status"
RDEPENDS:${PN}-ims = "libqmi"
FILES:${PN}-phonebook = "${libexecdir}/phone-telephonyd/sim-phonebook"
RDEPENDS:${PN}-phonebook = "libqmi"
FILES:${PN}-gnss = "${libexecdir}/phone-qcom/gnss-setup ${nonarch_libdir}/phone/gnss-inject-position \
                    ${systemd_system_unitdir}/phone-qcom-gnss.service"
RDEPENDS:${PN}-gnss = "libqmi modemmanager"
FILES:${PN}-uicc = "${libexecdir}/phone-qcom/phone-qcom-uicc ${systemd_system_unitdir}/phone-qcom-uicc.socket \
                    ${systemd_system_unitdir}/phone-qcom-uicc.service"
# libqmi's qmi-proxy, which ModemManager's requests share.
RDEPENDS:${PN}-uicc = "libqmi"
ALLOW_EMPTY:${PN} = "1"
