# The QCM6490 reference phones' kernel (machine kario-qcm6490): qemuarm64's
# linux-yocto source and metadata, as kario's kario-qcom boards, configured
# from arm64's defconfig, which carries SC7280's drivers, plus Kario's
# Qualcomm fragment, the USB console (meta-phone's) and the boards' parts
# (files/phone-qcm6490.cfg). The patch adds the carriers' own device trees
# to arch/arm64/boot/dts/qcom: qcm6490-kario-ref.dts (the candybars) and
# qcm6490-kario-flip.dts on qcm6490-kario.dtsi, the module's parts as
# Qualcomm's QCM6490 IDP has them; the carriers' wait for their schematics.
FILESEXTRAPATHS:prepend:kario-qcm6490 := "${THISDIR}/files:"
COMPATIBLE_MACHINE:kario-qcm6490 = "kario-qcm6490"
KMACHINE:kario-qcm6490 = "qemuarm64"
KBRANCH:kario-qcm6490 = "${KBRANCH:qemuarm64}"
SRCREV_machine:kario-qcm6490 = "${SRCREV_machine:qemuarm64}"
KBUILD_DEFCONFIG:kario-qcm6490 = "defconfig"
KCONFIG_MODE:kario-qcm6490 = "alldefconfig"
SRC_URI:append:kario-qcm6490 = " file://phone-qcom.cfg file://phone-usb-console.cfg file://phone-qcm6490.cfg"
SRC_URI:append:kario-qcm6490 = " file://0001-arm64-dts-qcom-Add-Kario-s-QCM6490-reference-phones.patch"

# A call: the ADSP's voice services and the VoiceMMode1 front end, as
# sc7280-mainline's kernel (v7.2.9-sc7280) has them for the Fairphone 5
# (tests/qcm6490-q6voice-test.py).
SRC_URI:append:kario-qcm6490 = " file://0002-ASoC-qcom-qdsp6-Add-q6voice-the-ADSP-s-voice-service.patch"

# The call's voice reaches the earpiece, the WCD9370's EAR on
# RX_CODEC_DMA_RX_0, which the UCM profile's VoiceCall.conf picks.
SRC_URI:append:kario-qcm6490 = " file://0003-ASoC-qcom-q6voice-dai-Add-a-voice-mixer-on-RX_CODEC_.patch"

# A call moved between the earpiece and the loudspeaker is heard where it
# moved to (the 6T's patch, meta-kario-sdm845).
SRC_URI:append:kario-qcm6490 = " file://0004-ASoC-qcom-q6voice-Follow-a-port-change-during-a-call.patch"

# The voice services in the carriers' tree, and VoiceMMode1 after
# MultiMedia3, so that it is hw:0,3.
SRC_URI:append:kario-qcm6490 = " file://0005-arm64-dts-qcom-qcm6490-kario-Add-the-ADSP-s-voice-se.patch"

# The candybars' SN220 on i2c9 and its eSE on spi10, for NXP's drivers
# (recipes-kernel/nxpnfc, tests/qcm6490-nfc-test.py).
SRC_URI:append:kario-qcm6490 = " file://0006-arm64-dts-qcom-qcm6490-kario-ref-Add-the-NFC-control.patch"

# A hardware watchdog for systemd (kario's boards' [watchdog]): Qualcomm's
# hypervisor, Gunyah, owns the SoC's APSS watchdog (sc7280.dtsi keeps its
# node reserved, and the carriers' trees leave it so) and offers one of its
# own over SMCCC. Linux 7.2's gunyah_wdt with qcom_scm's gunyah-wdt
# device, and 7.4-rc3's fix that arms it again after a suspend
# (tests/qcm6490-gunyah-wdt-test.py).
SRC_URI:append:kario-qcm6490 = " file://0007-firmware-qcom-scm-Register-gunyah-watchdog-device.patch"
SRC_URI:append:kario-qcm6490 = " file://0008-watchdog-Add-driver-for-Gunyah-Watchdog.patch"
SRC_URI:append:kario-qcm6490 = " file://0009-watchdog-gunyah_wdt-Re-enable-the-watchdog-on-resume.patch"

# The flip's outer display without fbdev emulation where the command line
# says so (sharp_memory.fbdev_emulation=0, the machine's
# PHONE_OUTER_CMDLINE): fbcon, drm_log and /dev/fb* keep to the inner
# panel whichever card registers first, and DRM commits nothing of its own
# to the outer one when the renderer exits (tests/qcm6490-outer-fbdev-test.py).
# Elsewhere the driver sets it up as upstream's does.
SRC_URI:append:kario-qcm6490 = " file://0010-drm-tiny-sharp-memory-Add-a-parameter-to-leave-out-f.patch"

# The crystal released when UFS sleeps: 6.18's ufs-qcom takes all of the
# host's clocks as its lane clocks, ref_clk (RPMh's CXO) among them, and
# enables them twice at each resume and once more at a host reset but
# disables them once, so the module never reaches AOSS sleep. Upstream's
# f07317a8d57f (v7.4-rc1) has it enable only the three lane clocks, and
# not twice; the 6T's sleep test kernel has it too
# (tests/ufs-lane-clk-test.py).
SRC_URI:append:kario-qcm6490 = " file://0011-scsi-ufs-ufs-qcom-Enable-only-lane-clocks-in-lane-clock-APIs.patch"

# Calls and SMS wake a suspended phone: 6.18's GLINK makes no channel
# able to wake the system, so phone-qcom-wake's udev rule finds no
# power/wakeup on the modem's IPCRTR channel. The 6T's kernel
# (sdm845-mainline) carries Casey Connolly's e4766e848a63: every channel
# wakeup-capable, none enabled, and each message on an enabled one a wake
# event (tests/glink-wake-test.py).
SRC_URI:append:kario-qcm6490 = " file://0012-rpmsg-glink-Make-the-channels-wakeup-capable.patch"

# A charger plugged in or pulled out wakes a suspended phone: the ADSP
# runs the charger and tells qcom_battmgr over pmic_glink, and the
# driver's power_supply_changed() is only a soft wakeup event, which does
# not end s2idle. Kario's 0013 makes the battery manager's device
# wakeup-capable and enabled, and each USB and wireless property
# notification a hard wakeup event on it; the battery's notifications
# and the replies to the driver's requests wake nothing, and the ADSP's
# GLINK channel stays off (tests/charger-wake-test.py).
SRC_URI:append:kario-qcm6490 = " file://0013-power-supply-qcom_battmgr-Wake-on-charger-plug-and-unplug.patch"

# A panic's record kept for the next boot: kario's phone-pstore.cfg builds
# pstore's RAM backend into every kernel and leaves the region to the
# board's tree, and neither sc7280.dtsi nor the carriers' tree reserves
# one. Kario's 0023 reserves 4 MiB at 0xa9000000 with the 6T's sizes; its
# first 2 MiB, which hold the panics' records and the console, are the
# region Qualcomm's downstream yupik.dtsi (the SM7325 and QCM6490 Android
# BSP's) gives ramoops (tests/qcm6490-ramoops-test.py).
SRC_URI:append:kario-qcm6490 = " file://0023-arm64-dts-qcom-qcm6490-kario-Reserve-a-ramoops-region.patch"

# The ADSP power collapses while nothing plays: 6.18's sm8250.c, the
# phones' card driver, enables the primary, secondary or tertiary MI2S
# bit clock in the ADSP when a stream starts on the port and never
# disables it, so after the first sound on the loudspeaker (the MAX98357A
# on PRIMARY_MI2S_RX) the ADSP stays awake until a reboot. The 6T's
# sdm845.c had the same bug (its 0011, upstream's cef5d087d681, v7.4-rc1);
# Kario's 0024 disables the clock when the port's stream stops
# (tests/mi2s-clk-test.py).
SRC_URI:append:kario-qcm6490 = " file://0024-ASoC-qcom-sm8250-Disable-the-MI2S-bit-clocks-on-shutdown.patch"

# The audio subsystem's core votes released while nothing plays, only
# where a build sets the machine's PHONE_QCM6490_LPASS_PM = "1": 6.18's
# LPASS LPI pin controller and VA, RX and TX macros prepare the ADSP's
# LPASS_HW_MACRO and LPASS_HW_DCODEC vote clocks at probe and keep them
# until removal, so LPASS's core stays powered with no sound playing.
# Upstream's f0c565076d56, b719ede389d8 and d798af0a0f27 (v7.2) put the
# pin controller's votes under runtime PM (pm_clk unprepares a clock that
# has no enable op at runtime suspend); Kario's 0017 has the macros take
# theirs in runtime resume and drop them in runtime suspend
# (tests/lpass-pm-test.py).
SRC_URI:append:kario-qcm6490 = "${@' file://0014-pinctrl-qcom-lpass-lpi-Enable-runtime-PM-hooks-on-LPASS-LPI-SoCs.patch' if d.getVar('PHONE_QCM6490_LPASS_PM') == '1' else ''}"
SRC_URI:append:kario-qcm6490 = "${@' file://0015-pinctrl-qcom-lpass-lpi-Switch-to-PM-clock-framework-for-runtime-PM.patch' if d.getVar('PHONE_QCM6490_LPASS_PM') == '1' else ''}"
SRC_URI:append:kario-qcm6490 = "${@' file://0016-pinctrl-qcom-lpass-lpi-drop-unused-runtime-PM-write-helper.patch' if d.getVar('PHONE_QCM6490_LPASS_PM') == '1' else ''}"
SRC_URI:append:kario-qcm6490 = "${@' file://0017-ASoC-codecs-lpass-macro-Drop-the-macro-and-dcodec-votes-in-runtime-suspend.patch' if d.getVar('PHONE_QCM6490_LPASS_PM') == '1' else ''}"

# UFS's CX level dropped when its controller suspends, only where a build
# sets the machine's PHONE_QCM6490_UFS_OPP = "1": sc7280.dtsi gives the
# UFS host an OPP table whose levels each require one of CX's (low SVS,
# SVS, nominal), and 6.18's UFS core keeps the OPP while its clocks are
# off. genpd drops a device's level at runtime suspend but not at system
# suspend, so a controller still runtime-active then holds CX at its OPP's
# level, nominal after probe. 0018 is item 18's 0005 of the 6T's fix
# collection: ufshcd_suspend() drops the OPP, ufshcd_resume() sets it
# again before the clocks (tests/ufs-opp-test.py).
SRC_URI:append:kario-qcm6490 = "${@' file://0018-scsi-ufs-drop-the-OPP-vote-in-ufshcd_suspend.patch' if d.getVar('PHONE_QCM6490_UFS_OPP') == '1' else ''}"

# RPMh keeps waiting after a TX-done timeout, only where a build sets the
# machine's PHONE_QCM6490_RPMH_WAIT = "1": 6.18's rpmh_write() and
# rpmh_write_batch() give up after 10 s and give back the request the RSC
# still holds, whose late TX done then completes freed memory. 0019 is the
# 6T's 0008 (item 18's 0003) on 6.18's file; a TX done that never comes
# then hangs its caller (tests/rpmh-timeout-test.py).
SRC_URI:append:kario-qcm6490 = "${@' file://0019-soc-qcom-rpmh-keep-waiting-after-a-TX-done-timeout.patch' if d.getVar('PHONE_QCM6490_RPMH_WAIT') == '1' else ''}"

# The UFS host's inline crypto engine, only where a build sets the
# machine's PHONE_QCM6490_ICE = "1": UFS's crypto (the fragment). 6.18's
# qcom-ice stores no engine for a TrustZone without the ICE SCM calls, and
# then answers UFS with -EPROBE_DEFER, each time: UFS never probes.
# Upstream's b9ab7217dd7d and 462a85f9f887 (v7.2) answer -EOPNOTSUPP,
# which 6.18's ufs-qcom already takes as UFS without inline encryption.
# Kario's 0022 enables the engine in the carriers' tree, as a board's own
# tree must once the SoC's dtsi leaves it off (tests/qcom-ice-test.py).
SRC_URI:append:kario-qcm6490 = "${@' file://phone-qcm6490-ice.cfg' if d.getVar('PHONE_QCM6490_ICE') == '1' else ''}"
SRC_URI:append:kario-qcm6490 = "${@' file://0020-soc-qcom-ice-Return-proper-error-codes-from-devm_of_qcom_ice_get-instead-of-NULL.patch' if d.getVar('PHONE_QCM6490_ICE') == '1' else ''}"
SRC_URI:append:kario-qcm6490 = "${@' file://0021-soc-qcom-ice-Fix-the-error-code-when-qcom-ice-property-is-not-found.patch' if d.getVar('PHONE_QCM6490_ICE') == '1' else ''}"
SRC_URI:append:kario-qcm6490 = "${@' file://0022-arm64-dts-qcom-qcm6490-kario-Enable-the-inline-crypto-engine.patch' if d.getVar('PHONE_QCM6490_ICE') == '1' else ''}"
