# kario-bsp

Kario's public board support: the Yocto layers that make
[Kario](https://github.com/kario-os/kario) run on a vendor's SoC and on a
phone built with it, one layer per vendor or SoC. Kario's own layer,
`meta-phone` (images, the initramfs, system updates, `phone-kernel.inc`,
the boot image classes), stays in kario; what a layer here provides is the
BSP contract of kario's `docs/24-sku-framework.md` §8.7.3.

Paths in the comments such as `tools/sku.py`, `yocto/kas/...`, `sku/boards/...`
and `NN-*.md` are kario's (`docs/NN-*.md`).

## Layers

| Layer | Collection | What it holds | Depends on |
|-------|------------|---------------|------------|
| `meta-kario-qcom` | `kario-qcom` | What any Qualcomm board on the mainline kernel reuses: `phone-qcom` (the SIM's provisioning session, the modem's carrier configuration and IMS registration, the SIM's logical channels (to an applet, or without an AID to the MF: whether the modem opens those **not verified**) and its EF_DIR for kario's NFC reader `SIM1`, the SIM's emergency numbers (EF_ECC, over QMI: whether the modem reads them **not verified**), the modem's GNSS engine, the Bluetooth address, the A/B boot slot and RAUC's `rauc-abl`, the sound card's routing, charger mode's blacklists: SDM845's modem and Wi-Fi, SC7280's Wi-Fi alone), `81voltd` (IMS's data service), `q6voiced` (the call's audio path) | `core`, kario's `phone`, meta-qcom's `qcom` |
| `meta-kario-sdm845` | `kario-sdm845` | The OnePlus 6T (SDM845): the machine `oneplus-fajita`, its kernel `linux-sdm845` and the fragment `phone-fajita.cfg` (with kario's hardening fragment: below, "The kernel's hardening"), the test kernels `linux-sdm845-alctest` and `linux-sdm845-sleeptest` (below, "The ALC test kernel" and "The sleep test kernel"), `firmware-oneplus-sdm845`, `alsa-ucm-conf-sdm845`, libcamera's append for the 6T's cameras (Nura's patches and tuning files), the 6T's part of `base-files` (`/init`, the root's fstab line) | `core`, `phone`, `kario-qcom` |
| `meta-kario-qcm6490` | `kario-qcm6490` | What any QCM6490 board reuses: Kario's ABL `abl-kario` and `python2-native`, which only its build uses (below, "The bootloader"); the machine `kario-qcm6490` of kario's reference phones (`sku/boards/qcm6490-ref.toml`, `qcm6490-flip.toml`; built by kario's `yocto/kas/phone-qcm6490.yml`), its kernel `linux-yocto` (the append, the fragment `phone-qcm6490.cfg`, which builds in all the initramfs uses but the flip's outer display's modules, which rescue mode loads, and the patch with the carriers' own device trees `qcm6490-kario-ref.dts` and `qcm6490-kario-flip.dts`: the module's parts as Qualcomm's QCM6490 reference design has them, the carriers' waiting for their schematics), the phones' UCM profile `alsa-ucm-conf-qcm6490` (`24-sku-framework.md` §9.13); QTEE's kernel driver and open user space (below, "QTEE": the append of meta-qcom's `minkipc`, the bring-up tool `qtee-smoke`); NXP's drivers for the candybars' NFC controller, `nxpnfc`, and the controller in their tree (below, "NFC"); the hardware watchdog systemd arms, Gunyah's, by the kernel's patches 0007 to 0009 and `CONFIG_GUNYAH_WATCHDOG=y` (below, "Watchdog"); the flip's outer display without fbdev emulation, by the kernel's patch 0010 and the flip's command line (below, "The flip's outer display"); UFS letting go of the crystal when it sleeps, by the kernel's patch 0011 (below, "UFS and the crystal"); calls and SMS waking a suspended phone, by the kernel's patch 0012, which lets `phone-qcom-wake`'s rule enable the modem's GLINK channel (below, "Calls and SMS wake the phone"); a charger plugged in or pulled out waking it, by the kernel's patch 0013 (below, "A charger wakes the phone"); a region for a panic's kernel log kept for the next boot, by patch 0023 (below, "A panic's log for the next boot"); the ADSP sleeping again once a sound has played, by patch 0024 (below, "The ADSP sleeps after a sound"); the audio core's votes released while nothing plays, by patches 0014-0017, off by default (below, "The audio core's votes released"); UFS's CX vote dropped in a system suspend and RPMh waiting out a late TX done, by patches 0018 and 0019, each off by default (below, "UFS's CX vote and RPMh's wait"); UFS's inline crypto engine encrypting fscrypt's file contents, by a fragment and patches 0020-0022, off by default (below, "UFS's inline crypto engine"). Built (the profile not yet), not tried on a phone: there is no board yet | `core`, `phone`, `kario-qcom` |

All have `BBFILE_PRIORITY` 15, above `meta-phone`'s 10: their bbappends
apply after its (`base-files`: meta-phone deletes the `/dev/root` line,
then the 6T's append adds its own).

The files were kario's `yocto/meta-phone/` until 2026-11-27, at the same
paths within each layer, and the tests in `tests/` were kario's
(`yocto/*-test.py`, the `rauc-abl` part of `tools/slots_test.py`):
kario's `docs/24-sku-framework.md` §8.7.6 lists them.

A new Qualcomm board gets a layer of its own beside `meta-kario-sdm845`
and reuses `meta-kario-qcom` (and, on QCM6490, `meta-kario-qcm6490`);
another vendor's SoC gets its own pair. A
product whose vendor parts may not be published adds a layer from a
private repository of that vendor (`kario-bsp-qcom-private` for
Qualcomm) on top of these, and only its product build takes it.

## How kario takes it

- kario's `yocto/kas/phone-fajita.yml` names this repository by URL and a
  full commit (`repos.kario-bsp.commit`, the one line to change for a new
  commit); kas checks the layers out at it. kas refuses a commit that `main`
  no longer has: this repository is published as one commit replaced each
  time, so kario pins the new one when this one is published again.
- kario's `make test` and CI fetch this repository at that commit into
  `build/kario-bsp` (kario's `scripts/kario-bsp.py`) and give its layers
  to `tools/sku.py check` (`KARIO_BSP_LAYERS`): the 6T's machine file is
  checked against its board file there (touchscreen built into the kernel,
  `[audio]` equal to `PHONE_AUDIO_*`, IMS installed from `PHONE_IMS`, the
  slot program the initramfs installs). They fail when they cannot fetch it.
- This repository's CI (the workflow `bsp`, on pull requests and by hand)
  runs `make test` against the kario branch whose
  `yocto/kas/phone-fajita.yml` pins this commit, dev first, then main (a
  pull request: kario's dev): its tests read kario's files
  (`tests/tune-test.py` reads kario's `tune-kryo385.inc`), which kario may
  have only from the publication that pins this commit. Run it by hand
  after that publication; before it, it tests against kario's dev and says
  so in a warning. A run by hand may name another kario branch or commit.
- Working on both at once: a checkout of this repository beside kario's
  (`../kario-bsp`), and in kario `KARIO_BSP=../kario-bsp`, which takes it as
  it is (uncommitted changes too) instead of fetching; builds add
  `KASEXTRA=yocto/kas/local-bsp.yml`:

```bash
make test KARIO_BSP=../kario-bsp
make yocto-build WORK=$HOME/yocto/fajita-work KASFILE=yocto/kas/phone-fajita.yml SKU=oneplus-fajita-t9 \
    KARIO_BSP=../kario-bsp KASEXTRA=yocto/kas/local-bsp.yml
```

## The ALC test kernel

`linux-sdm845-alctest` is `linux-sdm845` with one patch more: Michael
Auer's v2 of 2026-11-20 (`0006-interconnect-qcom-bcm-voter-…`, as posted),
which replaces the vote the boot loader leaves on RPMh's `ALC` BCM. It is
for one night's `fastboot boot` (kario's `docs/39-oneplus-6t.md` §5 and
§14.19 item 2), never for `boot_a` or `boot_b`. The machine's kernel stays
`linux-sdm845` and no image or package names the test kernel; it is an
alternate kernel (`KERNEL_PACKAGE_NAME = "kernel-alctest"`) with packages,
work and deploy directories of its own, so `linux-sdm845`'s tasks, its
`Image` and the boot image `boot-oneplus-fajita.img` are the same with it
as without it. Its boot image is `boot-oneplus-fajita-alctest.img`, its
command line the machine's with `kario.alctest=1`.

Build it in the build directory of the image it boots with: the modules
on userdata load only into a kernel carrying that directory's module key
(kario's `phone-kernel.inc`). An overlay that adds it to the targets does
that (kario's `yocto/kas/generated/` is not in git):

```bash
printf 'header:\n  version: 18\ntarget:\n  - phone-image\n  - linux-sdm845-alctest\n' > yocto/kas/generated/alctest.yml
make yocto-build WORK=$HOME/yocto/fajita-work KASFILE=yocto/kas/phone-fajita.yml SKU=oneplus-fajita-t9 \
    KARIO_BSP=../kario-bsp KASEXTRA=yocto/kas/local-bsp.yml:yocto/kas/generated/alctest.yml
```

## The sleep test kernel

`linux-sdm845-sleeptest` is `linux-sdm845` with three patches more, for the
deep-sleep night of kario's `docs/45-6t-checklist.md` §14.19 item 2 (steps
13 and 14), by `fastboot boot` only, never flashed:

- `0006-interconnect-qcom-bcm-voter-…`, the ALC test kernel's: without it
  the SoC reaches neither CX collapse nor AOSS sleep, and the other two
  show nothing;
- `0008-soc-qcom-rpmh-keep-waiting-…` and
  `0009-arm64-dts-qcom-sdm845-route-the-SPMI-arbiter-…`, the 0003 and 0001
  of item 18 of the oneplus6t-pmos fix collection: RPMh waits for a late TX
  done instead of leaving the RSC a request it has given back (one that
  never comes now hangs its caller), and the PMIC's interrupts (the power
  key, RTC alarms, the charger) go through the PDC, which wakes the SoC
  from CX collapse, rather than straight to the GIC, which is off there.

Its fourth patch until round 019b, `0007-scsi-ufs-ufs-qcom-Enable-only-lane-clocks-…`,
is `linux-sdm845`'s now (below, "UFS and the crystal"), so both test
kernels have it, and neither names it again.

Like the ALC test kernel it is an alternate kernel
(`KERNEL_PACKAGE_NAME = "kernel-sleeptest"`) that no image or package
names, built in the build directory of the image it boots with, by the
overlay above with `linux-sdm845-sleeptest` as a target; `linux-sdm845` and
`boot-oneplus-fajita.img` are the same with it as without it. Its boot
image is `boot-oneplus-fajita-sleeptest.img`, beside
`boot-oneplus-fajita-alctest.img`, its command line the machine's with
`kario.sleeptest=1`.

## The kernel's hardening

`linux-sdm845` merges kario's `phone-hardening.cfg` (kario's
`docs/24-sku-framework.md` §8.10.8) after its own fragments and asks
kario's kernel contract for `hardening` (`PHONE_KERNEL_KCONFIG`), as
kario's `linux-yocto_%.bbappend` does for the emulator and `kario-qcm6490`.
The fragment is kario's, in `yocto/meta-phone/recipes-kernel/linux/files-hardening/`
of the kario checkout the build takes meta-phone from (`PHONE_FW_SRCDIR`,
as `abl-kario` takes kario's `boot/policy`), so its checksum is in the
kernel's signature: a change to it in kario rebuilds this kernel. Each
item (KASLR, hardened usercopy, Yama, no `/proc/kcore`, no kexec,
unprivileged BPF off by default, no user namespaces, the shadow call
stack, zeroed stack variables, memory zeroed on allocation) is then an
error of the contract on tier 1, and `do_phone_kconfig` stops the build on
any line of the fragment that does not land. On Nura's configuration it
adds hardened usercopy and memory zeroed on allocation (`init_on_alloc=0`
on the command line turns that off) and takes out user namespaces and
kexec: Nura's has `KEXEC_FILE` without `KEXEC_SIG`, so root could start
an unsigned kernel with `kexec_file_load` past lockdown. The test kernels
above take it with the recipe. Configured on the build host (the contract
holds without a warning, every line lands), not yet compiled into an
image, not tried on a phone.

## The bootloader

`meta-kario-qcm6490`'s `abl-kario` builds Kario's ABL for QCM6490 boards
(kario's `docs/43-phone-partitions.md` §8.8.2, path A; **not tried on a
phone**): `LinuxLoader.efi` and `abl.elf`, the firmware volume XBL starts
from `abl_a`/`abl_b`. The source is CodeLinaro's edk2 with Qualcomm's
`QcomModulePkg` (`clo/la/abl/tianocore/edk2`) at a QCM6490 release tag
pinned by commit, fetched at build time as that commit alone
(`BB_GIT_SHALLOW`: the repository holds every LA release's branches and
tags). It is built with edk2's CLANG35 toolchain (`clang-native`, the
cross binutils; no C library or GCC for the machine's tune, it is
freestanding) and `python2-native`: the tag's BaseTools are Python 2,
built for the build host only, from python.org by sha256; BaseTools' host
programs get the build host's compilers and `ar`. bitbake built it first
on 2026-12-10 for the business phone's machine, with oe-core's clang 22.
Kario's patches (BSD-3-Clause, `recipes-bsp/abl/files/`):

| Patch | What it changes |
|-------|-----------------|
| 0001 | `KarioBootPolicyLib`: kario's `boot/policy` module (MIT, copied in from the kario checkout the build uses, `PHONE_FW_SRCDIR`) with a `string.h` shim; BootLib's `KarioAbl.c`: Kario's record in `misc` (the shipped flag), misc's bootloader message, the data wipe |
| 0002 | fastboot: every command through the rules (locked: state, reboots, the unlock ability, unlock with frp's bit, `oem kario-ship`); the wipe in the bootloader on every change of the lock state; the flashing commands in every variant, the critical lock and unlock in none; `getvar:kario-shipped` |
| 0003 | the boot state and the rollback index raise by the rules; the keymaster hand-over (`KeyMasterSetRotAndBootState`, `SetVerifiedBootHash`) unchanged |
| 0004 | recovery reasons (PMIC, misc's `boot-recovery`, the recovery key) boot the current slot with `kario.rescue=1`; Kario's command line words in place of ABL's slot suffix (`kario.factory=1` while not shipped); no `rootwait ro init=`, no `skip_initramfs` |
| 0005 | the toolchain: BaseTools' GenFw takes the place-relative data relocations (`R_AARCH64_PREL32`) clang 13 and later emit for lookup tables |
| 0006 | the firmware volume 0x30000 bytes instead of 0x22000 (it was 2824 bytes over with clang 19) |
| 0007 | no `dtbo` in the partition table (kario docs/43 §8.8.3): `dtbo` requested only where the slot has one; one the signed vbmeta describes is required (also where the partition is missing), one it does not describe is neither loaded nor needed |
| 0008 | a boot image whose device tree area holds exactly one device tree boots with it as it is, also as the base for a `dtbo`'s overlays: no matching by `qcom,msm-id`, `qcom,board-id`, `qcom,pmic-id`; several are matched as before |
| 0009 | a boot in charger mode spends no try of a slot on trial: the try (`IsABRetryCountUpdateRequired`) and `androidboot.mode=charger` go by one answer read once (`KarioChargerBoot`; ABL asked the PMIC and devinfo for each), so the command line says charger mode only where no try was spent (kario docs/43 §8.4) |
| 0010 | every power-on by a charger is charger mode, whatever devinfo's charger screen says (false on a fresh devinfo, and the `oem` commands that set it are refused), so it spends no try either; not a rescue boot, which gets no charger word and spends its try (the initramfs takes `kario.rescue=1` for rescue mode whatever else the command line says); fastboot's `off-mode-charge` and `charger-screen-enabled` say 1 (kario docs/28 §10) |
| 0011 | with `KARIO_ABL_ROTATE_CW` (the recipe sets it for the machine's `PHONE_ROTATE_SKUS`, a panel mounted sideways): the menus (unlock, fastboot, verified boot) are laid out on a landscape canvas, the panel's height wide and its width high (80 characters, 25 rows on a 640x480 panel; every screen fits, `tests/qcm6490-abl-menus-test.py`), and turned a quarter clockwise onto the panel as Kario's renderer turns its frames; without it the code is ABL's own. `DrawUI.c` alone |

`files/abl-build.sh` is the one build procedure: the recipe's
`do_configure` and `do_compile` run it, and so does `make abl-check`.
`files/abl-pubkey.py` writes `OEMPublicKey.h` from the build's AVB public
key (`PHONE_AVB_PUBKEY`, default `${PHONE_OTA_KEYS}/avb.pub.pem`, the key
vbmeta is signed with); it refuses a private key. A product's machine sets
the override `qcm6490` (`MACHINEOVERRIDES =. "qcm6490:"`) the recipe's
`COMPATIBLE_MACHINE` names, and its kas file lists this layer; kario's 6T
build does not take it.

What is here and what is not (decided 2026-12-07, kario docs/43 §8.8.5
item 2): the recipe, its patches and the scripts that build and check it
are open source and here, so anyone can read the unlock and verification
rules; what must stay secret is the key, not the code. Signing stays in
the vendor's private repository: the recipe deploys `abl-unsigned.elf`,
and the OEM signing step signs it with keys and vendor tools that never
come here. So does any ABL source a module vendor has changed (none so
far).

A change of the lock state (`fastboot flashing lock`/`unlock`, the unlock
menu) wipes `userdata`, and `metadata` where the phone has one, in the
bootloader before the state changes; if the wipe fails, the lock state
stays. Kario's `state` partition is kept (decided 2026-12-07).

`make abl-check` is the compile-only check (docker or podman, and the
network, so not part of `make test`): it fetches the recipe's tag, checks it is the pinned
commit, applies the patches in the recipe's order, checks the patched
sources (every request of `dtbo` under `KarioSlotHasDtbo`, a `dtbo` the
vbmeta does not describe stops no boot, the only device tree taken before
ABL's matching, a slot on trial's try and `androidboot.mode=charger` by
the one `KarioChargerBoot`, which asks no devinfo and gives way to a
rescue boot, fastboot's `off-mode-charge` not devinfo's flag; on a new
ABL tag it names any new place that
requests `dtbo` or spends a try outside `IsABRetryCountUpdateRequired`;
`DrawUI.c` without patch 0011's define the tag's own, with it the layout
sized by the canvas, the boot logo's backup and restore by the panel, the
menus rendered into the canvas and turned onto the panel),
builds in a container (`scripts/abl/Dockerfile`: kas's image,
clang and the aarch64 binutils) with kario's `boot/policy` and a key
(`AVB_PUBKEY`, default a throwaway one), and checks the output:
`LinuxLoader.efi` a PE32+ image for AArch64 with the key and Kario's
words in it and not ABL's own AOSP test key, `abl.elf` an ELF. It builds
twice, as is (`out/`) and with the define (`out-rotate-cw/`), both with
`SOURCE_DATE_EPOCH` the tag's commit time, and the turned build's
`LinuxLoader.efi` must differ from the plain one's by more than GenFw's
time stamps.

```bash
make abl-check KARIO=../kario
make abl-check KARIO=../kario AVB_PUBKEY=/path/avb.pub.pem ABL_APT_MIRROR=http://mirrors.aliyun.com/debian
```

The same output check runs on what bitbake built, against the key that
build took, so an ABL the shared sstate built with another build's key is
refused (a product build runs it after `bitbake abl-kario`). A build's
deploy directory works directly: `--built` reads `LinuxLoader.efi` and
`abl.elf`, or `abl-unsigned.elf` as abl-kario deploys it (`abl.elf` when
both are there):

```bash
python3 scripts/abl_check.py --built <build>/tmp/deploy/images/<machine> --key <ota-keys>/avb.pub.pem
```

## QTEE

QTEE is Qualcomm's TrustZone OS; on the QCM6490 phones `meta-kario-qcm6490`
gives it its open kernel driver and user space. Built, **not tried on a
phone** (there is no board yet):

- The kernel (`phone-qcm6490.cfg`): qcomtee as a module
  (`CONFIG_QCOMTEE=m`), with `CONFIG_TEE` and `qcom_tzmem`'s shared memory
  bridge (`CONFIG_QCOM_TZMEM_MODE_SHMBRIDGE`), which changes how all of the
  kernel's buffers for TrustZone are shared. `qcom_scm` creates qcomtee's
  device only where QTEE answers object invocations; udev loads the module
  from the root and it registers `/dev/tee0`.
- User space: meta-qcom's recipes, not copies of them: `qcomtee`
  (quic-teec's libqcomtee, linked into MinkIPC's libraries as a static
  library) and `minkipc` 1.2.10 (MinkIPC; MinkTEEC, the
  GlobalPlatform TEE Client API; `qtee_supplicant` with its listeners for
  QTEE's files, time, TA images and RPMB), in meta-qcom's dynamic layer
  for meta-oe at the commit kario's `yocto/kas/phone-qcm6490.yml` pins.
  The machine installs `minkipc-qteesupplicant`. `recipes-security/minkipc`'s
  append:
  - starts `qtee_supplicant` with `/dev/tee0` alone: a udev rule in place
    of minkipc's, which also starts it with the storage's RPMB devices
    (its unit binds to `/dev/tee0`, so where QTEE gave none that start
    would wait for the device's timeout), and the unit not enabled for
    `multi-user.target`. Its drop-in orders it before `phone-keystored`,
    pulls in `sfsconfig.service` (QTEE's directories under `/var/lib/tee`
    and `/var/lib/qtee_supplicant`, on `userdata`), never gives it up and
    gives it kario's -200 for the OOM killer.
  - runs `qtee_supplicant` as a system user and group of its own,
    `qteesupplicant` (the `useradd` class), not as root as minkipc's unit
    has it. The RPMB nodes its RPMB listener opens
    (`99-qcomtee-rpmb.rules`, which starts nothing: the UFS RPMB unit
    `/dev/bsg/0:0:0:49476` and the UFS host's `/dev/bsg/ufs-bsg0`; not
    eMMC's `/dev/mmcblk0rpmb`, the module having no eMMC) are the group's
    alone, mode 0660; QTEE's two directories are the user's
    (`StateDirectory=` in both units' drop-ins; `sfs_config` runs as the
    user). Its one capability stays
    `CAP_SYS_RAWIO`, which the kernel wants for the RPMB listener's SCSI
    security protocol commands and UFS queries on the bsg nodes. The
    sandbox leaves what minkipc 1.2.10's listeners use (files under
    those two directories, the clock read, TA images read from
    `/lib/qtee-tas`, the device tree's `compatible`, `/dev/tee0` and the
    RPMB nodes): the rest of the file system read-only,
    `/var/lib/phone` and `/run/phone` (the phone's keys and its services'
    sockets) hidden, no network, no other device, the system call filter
    `@system-service`. It waits for udev to finish
    (`udevadm settle`, at most 5 s) before it starts, because the RPMB
    listener looks for its nodes only once. The RPMB listener's wake lock
    (`/sys/power/wake_lock`) wants `CAP_BLOCK_SUSPEND`, which neither
    minkipc's unit nor this one gives: it runs without it, as it says.
  - gives `/dev/tee0` (that rule, mode 0660) to a system group for
    QTEE's clients, `qteeclnt` (`GROUPADD_PARAM`, in the package with the
    rule; numbered by `useradd`, as `qteesupplicant` is, since a device
    node is all it owns), which `qtee_supplicant` joins
    (`SupplementaryGroups=`: it opens `/dev/tee0` too) and `sfs_config`,
    which opens no TEE, does not. A client in `qteesupplicant` would
    open the RPMB nodes too. kario's `phone-keystored` runs as a user of
    its own and is in neither group: Kario has no QTEE TA, so it opens no
    TEE on these phones (`keystore.SelectBackend`: "no Kario TA"). The
    day Kario has one, `phone-keystored.service.d/qtee.conf` with
    `SupplementaryGroups=qteeclnt` comes with it, and the `/dev/tee0` row
    of kario's `tools/svcaccess.py` names that TA in its `needs`.
  - leaves out minkipc's test-signed TAs (`/lib/qtee-tas` stays, empty)
    and meta-qcom's `mount-tee-partition`, which runs `mkfs.ext4 -F` on the
    `persist` partition when it finds no ext4 there or `e2fsck -n` finds it
    damaged (the module's `persist` holds the factory's calibration); puts
    minkipc's test programs (`minkipc-tests`: `smcinvoke_client`,
    `gp_test_client`, `xtest_qtee`) and `rpmb_client`
    (`minkipc-rpmb`: it provisions the RPMB key, which cannot be undone,
    and erases the RPMB) in packages of their own, in no image.
- `qtee-smoke` (`recipes-security/qtee-smoke`, Kario's, in no image):
  through MinkTEEC, a session with the PKCS#11 TA and the TA's ping. Its
  exit status says how far it got: 0 the TA answered; 3 no context (no
  `/dev/tee0`); 4 no session (the TA not found, or refused); 5 the TA did
  not answer as OP-TEE's pkcs11 TA does.

### The test-signed TAs

Qualcomm's test-signed TAs (for each SoC the PKCS#11 TA,
`FD02C9DA-306C-48C7-A49C-BBD827AE86EE.mbn`, and `tzecotestapp.mbn`; in
minkipc's `ta/` and in `qualcomm/qtee-tas`) are under Qualcomm's No-Login
Binary License, an agreement with Qualcomm that whoever installs them
accepts. It allows redistributing them under its terms, but QTEE loads
them only where secure boot is not fused, and no Kario image takes them.
A developer installs them on an unfused sample by hand:

1. Read the licence (`ta/NO.LOGIN.BINARY.LICENSE.QTI.pdf` in minkipc);
   installing the TAs accepts it.
2. Take `ta/qcm6490/` from minkipc at the commit meta-qcom's recipe pins
   (`d60a85d90776ecb3badeff2598974e46212d231b`, `v1.2.10`).
3. On a bring-up image (SSH over the USB cable), as root:
   `mkdir -p /var/lib/qtee-tas/qcm6490`, copy the two `.mbn` files there,
   `mount --bind /var/lib/qtee-tas /lib/qtee-tas`. The root is read-only;
   `qtee_supplicant` looks for a TA in `/lib/qtee-tas/<name>/` for each
   compatible of the device tree's root without its vendor (`qcm6490/` for
   `qcom,qcm6490`). The mount lasts until the next boot.

### Bring-up checklist (not tried on a phone)

On an unfused sample with a bring-up image and the TAs mounted:

1. `dmesg | grep -i -e qcomtee -e qcom_scm -e tzmem` shows no error,
   `/dev/tee0` is there and `lsmod` lists `qcomtee`. Without `/dev/tee0`,
   QTEE answered no object invocation (`qcom_scm` says so) or qcomtee
   failed.
2. The shared memory bridge broke nothing else: rmtfs, the modem and Wi-Fi
   come up as before (`systemctl status rmtfs`, ModemManager sees the
   modem). If they do not, `CONFIG_QCOM_TZMEM_MODE_GENERIC=y` without
   qcomtee is the way back.
3. `systemctl status qteesupplicant sfsconfig`: both active;
   `journalctl -u qteesupplicant`: its listeners registered, and the RPMB
   listener's `RPMB initialised: dev=...` (not `No RPMB device found`,
   which a node it could not open gives too). `ps -o user,group,comm
   -C qtee_supplicant` says `qteesupplicant`, and `Groups:` in
   `/proc/$(pidof qtee_supplicant)/status` has `qteeclnt`'s number
   (`getent group qteeclnt`); `ls -l /dev/tee0` shows `qteeclnt`, `ls -l
   /dev/bsg/ufs-bsg0 /dev/bsg/0:0:0:49476` `qteesupplicant`, `ls -ln
   /var/lib/tee /var/lib/qtee_supplicant` its user, `grep Cap
   /proc/$(pidof qtee_supplicant)/status` only
   `CAP_SYS_RAWIO` (`0000000000020000`).
4. At boot `phone-keystored` starts after `qteesupplicant` when both start
   together (`systemd-analyze critical-chain phone-keystored.service`).
5. `qtee-smoke` (from the package `bitbake qtee-smoke` writes under
   `tmp/deploy/`, or an image of your own with
   `IMAGE_INSTALL:append = " qtee-smoke"`) prints that the PKCS#11 TA
   answers, with its version (OP-TEE's TA says 0.1.0), and exits 0.
6. Deeper, with `minkipc-tests` the same way: `smcinvoke_client` with
   `tzecotestapp`, `gp_test_client`, `xtest_qtee` (OP-TEE's xtest with
   meta-qcom's patches for QTEE).
7. Never `rpmb_client` on a board meant to be fused later: an RPMB
   provisioned with a test key cannot be provisioned again.
8. What QTEE writes under `/var/lib/tee` and `/var/lib/qtee_supplicant`
   is there after a reboot, and `qtee-smoke` passes again.

## NFC

The QCM6490 candybars' NFC controller is NXP's SN220, an NCI 2.0
controller and a secure element (eSE) on one die (kario's
`24-sku-framework.md` §9.14). `phone-nfcd` speaks NCI to it through a raw
device node (`30-nfc.md` §6.4 and §8.2), which mainline's `nxp-nci`, keeping
NCI in the kernel, does not give. Built, **not tried on a phone** (there is
no board yet):

- `recipes-kernel/nxpnfc`: NXP's GPL drivers at their release tag
  `NFC_AR_00_7E800_17.07.00_OpnSrc`, each repository pinned by commit:
  `NXPNFC_I2CDriver` (binds `nxp,sn-nci`, makes `/dev/nxp-nci` in the class
  `nxpnfc`) and the `ese` directory of `NXPESE_SPIDriver` (binds
  `nxp,p61`, makes `/dev/p73`). Not Qualcomm's variant (`qcom,sn-nci`,
  `/dev/nq-nci`). They build for linux-yocto 6.18 as they are (6.18 still
  has `of_get_named_gpio`, under `CONFIG_GPIOLIB_LEGACY`); Kario's
  `Makefile` and `Kbuild` build both in one external build, `phone-module`
  signs them, and the machine installs them. Kario's patches:

  | Patch | Why |
  |-------|-----|
  | 0001 `nfc: Create /dev/nxp-nci under the I2C device` | `phone-nfcd` makes the controller a wake-up source while NFC is on, through `/sys/dev/char/<major>:<minor>/device/power/wakeup`; NXP's class device had no parent |
  | 0002 `nfc: Unlock dev_ref_mutex only where it is held` | every close of `/dev/nxp-nci` unlocked a mutex it did not hold |
  | 0003 `ese: Probe without an interrupt or reset GPIO` | the SN220's eSE has neither pin: the controller powers and resets it |

- The kernel's patch 0006, in `qcm6490-kario-ref.dts`: on `i2c9`,
  `nfc@28` with its interrupt on GPIO 89 (level high and a wake-up source:
  the PDC wakes the SoC by it), VEN on GPIO 92 and no download request pin;
  CLKREQ's GPIO 91 held as an input with a pull-down until the schematic
  says how the controller's clock is requested; pin states for the three;
  the alias `i2c9`, which makes the controller `9-0028`, the name the eSE's
  `nxp,nfcc` gives; on `spi10` (GPIO 40 to 43), `ese@0` in mode 0 at 8 MHz.
  The flip's tree has neither: its `spi10` is its outer display's, and it
  gets NFC only if its structure has room for it.
- `phone-qcm6490.cfg` no longer builds mainline's PN7150 driver
  (`nxp-nci`), which nothing on these boards binds; the 6T's
  `phone-fajita.cfg` keeps it for its PN553.

What `phone-nfcd` gets: the driver's probe toggles VEN and leaves it high,
so the controller is powered from boot without the `NFC_SET_PWR` ioctl,
which `phone-nfcd` never sends; `/dev/nxp-nci` is root's, mode 0600, and
kario's udev rule (`60-phone-nfcd.rules`) gives it and the I2C device's
`power/wakeup` to group `phone-nfcd`, whose user runs `phone-nfcd` (no
device policy; kario's docs/17 §5.8); a `read` returns what
one I2C read gives once the interrupt is high, so `phone-nfcd`'s reads of
a header and then its payload each get one part of one NCI packet; a
`write` takes up to 4100 bytes. No firmware is downloaded: the SN220 runs
the firmware in its flash. NXP's Android HAL downloads its firmware
library (`libsn220u_fw.so`) only when the controller's version differs
from the library's, or to recover a controller left in download mode;
none ships here until NXP's licence for it allows (a private layer's,
then).

### NFC bring-up checklist (not tried on a phone)

On a candybar with the SN220 fitted, a bring-up image and SSH over the
USB cable, as root:

1. `lsmod` lists `nfc_i2c` and `p73`; `dmesg | grep -i -e nfc -e p61 -e p73`
   shows no probe error.
2. `readlink /sys/bus/i2c/devices/9-0028/driver` names NXP's driver;
   `i2cdetect -y 9` (i2c-tools, not in the image) shows `UU` at 28.
3. `ls -l /dev/nxp-nci /dev/p73`: `/dev/nxp-nci` root's in group
   `phone-nfcd`, `crw-rw----`; `/dev/p73` root's, `crw-------`.
4. With `phone-nfcd` stopped (`systemctl stop phone-nfcd`), CORE_RESET
   over `/dev/nxp-nci`:

   ```sh
   exec 3<>/dev/nxp-nci
   printf '\040\000\001\001' >&3                      # CORE_RESET_CMD, reset the configuration
   dd bs=4 count=1 <&3 2>/dev/null | od -An -tx1      # 40 00 01 00: CORE_RESET_RSP, OK
   dd bs=3 count=1 <&3 2>/dev/null | od -An -tx1      # 60 00 <n>: CORE_RESET_NTF
   dd bs=<n> count=1 <&3 2>/dev/null | od -An -tx1    # the reason, NCI 2.0 (20), NXP's firmware version
   exec 3>&-
   ```

5. With NFC on (Settings › More connections › NFC),
   `systemctl start phone-nfcd`, then
   `cat /sys/dev/char/$(cat /sys/class/nxpnfc/nxp-nci/dev)/device/power/wakeup`
   says `enabled`; `journalctl -u phone-nfcd` shows the controller
   initialised and the NFCEEs it found: the eSE (`0xC0`) and the SIM over
   SWP (`0x80`, `0x81` with a second SIM).
6. A tag held to the phone is read; with the phone suspended, a reader's
   field wakes it (`cat /sys/power/pm_wakeup_irq` names the controller's
   interrupt).
7. With NFC switched off in Settings, step 5's `power/wakeup` says
   `disabled`, and so it does after `systemctl stop phone-nfcd`; either way
   the phone suspends and stays suspended (`/sys/power/suspend_stats/fail`
   does not grow) and a reader's field does not wake it: the I2C core arms
   the controller's wake-up interrupt from probe on, so without that
   `disabled` a controller holding it high would abort every suspend
   (kario's docs/30 §8.2).
8. The clock as the schematic has it: with a crystal, GPIO 91 stays an
   unused input; with the module's clock on CLKREQ, its pin state and the
   clock's description wait for the schematic.

## Watchdog

On Qualcomm's boot chain the hypervisor, Gunyah, owns the QCM6490's APSS
watchdog: `sc7280.dtsi` keeps its node reserved, so `qcom_wdt` never binds
it, and the carriers' trees leave it so. Gunyah offers a watchdog of its own
through SMCCC (the vendor hypervisor service's fast calls `0x86000005` to
`0x86000008`). The phones' kernel takes upstream's driver for it, so systemd
has the hardware watchdog kario's boards' `[watchdog]` asks for. Built,
**not tried on a phone** (there is no board yet):

| Patch | Upstream | What it changes |
|-------|----------|-----------------|
| 0007 `firmware: qcom: scm: Register gunyah watchdog device` | `07b9712339e3` (7.2) | `qcom_scm` creates the device `gunyah-wdt` where the hypervisor answers with Gunyah's UID and no `qcom,kpss-wdt` or `arm,sbsa-gwdt` node is enabled; the hunk's context is 6.18's |
| 0008 `watchdog: Add driver for Gunyah Watchdog` | `ca316e145c35` (7.2) | `gunyah_wdt`: 1 to 32 s (Gunyah takes milliseconds in 16 bits, those above `0x8000` reserved), no pretimeout, a restart bites after 1 ms; it keeps `<linux/mod_devicetable.h>`, which 7.2's `995832b2cebe` drops for headers 6.18 lacks |
| 0009 `watchdog: gunyah_wdt: Re-enable the watchdog on resume` | `f0dfc756bb46` (7.4-rc3) | without it the watchdog stays off after the first suspend |

`phone-qcm6490.cfg` builds it in (`CONFIG_GUNYAH_WATCHDOG=y`): systemd opens
`/dev/watchdog0` as it starts, before udev could load a module. Only these
patches define the option; the 6T's kernel has none of it. The boards'
`max_timeout = 32` is the driver's, and their run-time and reboot timeouts
(30 s) fit it. The driver offers no pretimeout: for their `pretimeout`,
systemd 259 warns that it cannot read the pretimeout governor and runs the
watchdog without one.

### Watchdog bring-up checklist (not tried on a phone)

1. `cat /sys/class/watchdog/watchdog0/identity` says `Gunyah Watchdog`.
   No `/sys/bus/platform/devices/gunyah-wdt`: the hypervisor did not answer
   with Gunyah's UID (or a watchdog node is enabled), and `qcom_scm` created
   nothing; the device there but no `watchdog0`: Gunyah has no watchdog
   service (the driver's probe gives up with `-ENODEV`).
2. `journalctl -b | grep -i watchdog`: systemd uses `/dev/watchdog0`,
   `'Gunyah Watchdog'`, with a hardware timeout of 30 s (and, for the
   boards' `pretimeout`, `failed to read pretimeout governor`), not `Failed
   to open any watchdog device`; `cat /sys/class/watchdog/watchdog0/timeout`
   says 30.
3. With `sysctl kernel.panic=0` (no restart after a panic), a panic
   (`echo c > /proc/sysrq-trigger`) resets the phone within 30 s.
4. After a suspend and a wake-up, step 3 again resets it (patch 0009).

## The flip's outer display

The flip's outer display, a Sharp LS013B7DH05 memory LCD (kario's
`24-sku-framework.md` §9.10.14), is a DRM device of its own beside the
inner panel's `msm`: `sharp-memory`, a module, like the SPI controller it
is on. phone-paint draws on it through KMS; nothing else should. Upstream's
driver gives it fbdev emulation, and with it:

- when the renderer's last file closes (it exits or crashes), DRM commits
  the emulation's framebuffer to the panel (black, or the console) until
  the next renderer draws, in every boot;
- fbcon (a boot-log image's `console=tty0`, and rescue mode's, whose
  initramfs loads `sharp-memory` too for its message on the outer display,
  kario's `24-sku-framework.md` §9.11) takes framebuffers by number, `fb0`
  unless `fbcon=map:` says otherwise, and the numbers follow the order the
  cards register in. `msm`'s card, built in with the inner panel's chain,
  normally registers before `sharp-memory` loads, but only
  by that timing: an `msm` supplier probing late, or an inner panel that
  does not come up, makes the outer display `fb0`, and no `fbcon=map:`
  names the inner one in every boot (nor does it change the restore);
- whatever opens `/dev/fbN` may draw on it.

`video=<connector>:d` keeps the emulation off the connector, but the
connector then reports disconnected to user space too and phone-paint does
not find the display; `drm_kms_helper.fbdev_emulation` and
`drm_client_lib.active` are every card's, the inner panel's too. So patch
0010 (`drm/tiny: sharp-memory: Add a parameter to leave out fbdev
emulation`, Kario's) adds `fbdev_emulation`, true by default as upstream's,
and the machine adds `sharp_memory.fbdev_emulation=0` to the A/B boot
image's command line of the SKUs in `PHONE_OUTER_SKUS` (`ref-flip-qcm6490-4g`;
the SKU's kas overlay sets `PHONE_SKU`), which modprobe hands the module
(in rescue mode BusyBox's, which reads `/proc/cmdline` too: going by its
source, not verified):
the outer card has no framebuffer device, and when the renderer exits its
CRTC goes off with the renderer's framebuffer, which clears the panel. The
candybars' command line is as before (their tree has no Sharp panel, so the
driver never binds there), and the 6T's kernel has no such patch. Built,
**not tried on a phone** (there is no board yet). On the flip:
`cat /sys/module/sharp_memory/parameters/fbdev_emulation` says `N`, one
`/sys/class/drm/card*/device/driver` is `sharp_memory`, and the only
framebuffer is `fb0`, whose `/sys/class/graphics/fb0/name` is `msmdrmfb`.

## The QWERTY's console

The QWERTY's 480x640 portrait panel is mounted sideways (kario's
`sku/skus/ref-qwerty-qcm6490-4g.toml`, `rotate = 90`): phone-paint turns its
frames a quarter clockwise onto it, but fbcon draws on the panel's own axes,
so rescue mode's text (a VT, kario's `43-phone-partitions.md` §8.4) and a
boot-log image's `console=tty0` would read sideways. The machine adds
`fbcon=rotate:1` (a quarter clockwise) to the A/B boot image's command line
of the SKUs in `PHONE_ROTATE_SKUS` (`ref-qwerty-qcm6490-4g`), and its
fragment builds `FRAMEBUFFER_CONSOLE_ROTATION` in, which arm64's defconfig
leaves out and without which fbcon turns nothing; `PHONE_KERNEL_KCONFIG`
holds the `.config` to it. The panel's `rotation = <90>` in the SKU's tree
(kario's `tools/sku.py`) gives fbcon the same turn as a hint
(`drm_fb_helper`), which the word overrides with the same value. The
console alone turns, 80x30 cells in the 8x16 font where it was 60x40:
phone-paint draws through DRM, and `/dev/fb0` stays on the panel's axes.
The T9's and the flip's command lines are byte for byte as before; the 6T's
kernel and command lines are not touched. **Not tried on a phone** (there
is no board yet). On the QWERTY: `/proc/cmdline` has the word; once
fbcon has the panel (rescue mode, a boot-log image),
`cat /sys/class/graphics/fbcon/rotate` says `1`, and rescue mode's menu
reads as the Shell's screens do, the keyboard below it.

ABL's menus (the unlock menu, fastboot's, the verified boot screens) are
drawn before the kernel, so the word does not reach them: `abl-kario`
builds its patch 0011 with `KARIO_ABL_ROTATE_CW` for the same
`PHONE_ROTATE_SKUS`. They are laid out on a landscape canvas, the panel's
height wide and its width high, in ABL's own horizontal layout (80
characters and 25 rows of the 8x19 font where the portrait panel gave 60
and 33), and each line drawn is turned a quarter clockwise onto the panel,
as phone-paint turns its frames. Before it draws a line, ABL reads the
panel back onto the canvas (turned back), so what it writes onto the panel
directly, the cleared screen and the restored boot logo, stays as it was;
the boot logo itself is not turned. The recipe is per machine and its task
hash takes the define, not the SKU: the T9 and the flip share one ABL, the
one without the patch byte for byte (bitbake, 2026-12-23: the QWERTY's
`LinuxLoader.efi` 491,520 bytes, the T9's and the flip's one build of
487,424, the same bytes as before the patch). **Not tried on a phone**: on
the QWERTY, fastboot's menu should read upright with the keyboard below it.

Every screen fits the 80x25 canvas whole (`tests/qcm6490-abl-menus-test.py`,
on the tag with the recipe's patches: the layout of `DrawUI.c`, the wrap of
`HiiStringToImage` in `MdeModulePkg`'s `Font.c`, which breaks a row at its
last space). A screen stacks its strings, each where the one above ended;
`DrawMenu` refuses a string that would start below the canvas ("Check the
CHAR_NUM_PERROW") and the screen stops there, rows past the bottom are
cut, and a row with no space to break at ends its string. The rows each
screen takes of 25, a `BIG_FACTOR` row (the `<!>`, fastboot's option and
the options menu's title, 40 columns) counting two: the unlock confirmation 22, the relock
confirmation 18, fastboot's menu 18 with every value it shows (the
product, the variant, the versions, the serial) at its buffer's 63
characters and no space in it, 15 with short ones, the yellow warning 19
(the key's fingerprint four rows), the orange 17, the red 10, the EIO
warning 15, the options menu 16; the longest row is 80 columns. No
patch is needed for it. The count takes XBL's HII font protocol to draw
the 8x19 system font, and its doubled size, as edk2's does: **not
verified** without a board.

## The QUP's GPI DMA engine

`sc7280.dtsi` names `gpi_dma1`, the second QUP's GPI DMA engine, in the
`dmas` of that QUP's serial engines, among them the keypad's `i2c9` and the
flip's outer display's `spi10`; the carriers' tree enables it, as the
Fairphone 5's does. Where the boot firmware leaves a serial engine without
its FIFO (GSI only: `FIFO_IF_DISABLE` in its `GENI_IF_DISABLE_RO`),
`i2c-qcom-geni` and `spi-geni-qcom` move its data through the engine alone
and their probe is deferred until the engine's driver, `gpi`, binds.
arm64's defconfig builds `gpi` as a module, which udev loads from the root;
in the initramfs nothing would, and rescue mode's keypad and the flip's
message on its outer display (kario's `24-sku-framework.md` §9.11) would
never come up. Which of the module's serial engines are GSI only, nobody
has read. So `phone-qcm6490.cfg` builds it in (`CONFIG_QCOM_GPI_DMA=y`) and
`PHONE_KERNEL_KCONFIG` holds the `.config` to it: the machine's one kernel,
the candybars' too. A serial engine with its FIFO takes no channel from it,
and without `fw_devlink.strict` no device waits for it either. **Not tried
on a phone** (there is no board yet). On a board, after
`mount -t debugfs none /sys/kernel/debug`:
`/sys/kernel/debug/dmaengine/summary` lists channels for `a84000.i2c`
(`i2c9`) or `a88000.spi` (`spi10`) where that serial engine is GSI only and
none where it has its FIFO, and `/sys/kernel/debug/devices_deferred` names
neither.

## UFS and the crystal

Both machines' kernels have the bug upstream's `f07317a8d57f` (v7.4-rc1,
`scsi: ufs: ufs-qcom: Enable only lane clocks in lane clock APIs`) fixes:
`ufs_qcom_init_lane_clks()` takes every clock of the UFS node as a lane
clock (`devm_clk_bulk_get_all()`), the crystal among them (`ref_clk`,
RPMh's `bi_tcxo`), and `ufs_qcom_enable_lane_clks()` enables them without
checking whether they are on already: at each host controller enable, at
each resume, and when the clocks come on with the link in hibern8. They are
disabled once. So each resume leaves every one of them one enable higher,
and each host reset one more: the crystal stays on through every suspend,
and the SoC never reaches AOSS sleep. With the commit `ufs-qcom` takes
`tx_lane0_sync_clk`, `rx_lane0_sync_clk` and, with two lanes per direction
(both SoCs'), `rx_lane1_sync_clk` by name, and enables them only when they
are off; the UFS core switches all of the node's clocks itself, as on
every host.

**The 6T.** `linux-sdm845` applies the commit as 0007, on
sdm845-mainline's tag, whose `sdm845.dtsi` gives UFS nine clocks; until
round 019b only the sleep test kernel had it (above). Without it report
018 read `bi_tcxo` at 1774 after 35.7 hours, and report 019's first two
nights, on the flashed kernel and the ALC test kernel, ended at 654 and
607, each with the standby report's `Crystal clocks enabled more often
than disabled …` line. Its third night, on the sleep test kernel with
0007, ended at 5 with no such line, 7.8 hours suspended in 54 wakes and
no hang. The flashed kernel leaves the ALC vote (0006 is the test
kernels' alone), which keeps the SoC out of CX collapse and AOSS sleep
with 0007 too, so the PMIC's interrupts still reach a GIC that is on:
the PDC routing (0009) waits for a kernel that collapses CX. On the
flashed image, after a night unplugged, kario's standby report
(`phone-dev standby-report`) has `bi_tcxo` with a single digit in
brackets under `At the last suspend` (`Crystal (XO) clocks held …`) and no
`Crystal clocks enabled more often than disabled …` line; `aosd` and
`cxsd` stay 0, and the current suspended about the earlier nights', while
the ALC vote and the ADSP stay (kario's `docs/45-6t-checklist.md`
§14.160). Built, on the flashed kernel **not tried on a phone**.

**The QCM6490 phones.** Their kernel is oe-core's `linux-yocto_6.18.bb`
at kario's pin: 6.18.54, `v6.18/standard/base` at `8372c22a7d24`,
qemuarm64's branch and commit, which the append takes for the machine.
Its `ufs-qcom` has the bug with all eight of `sc7280.dtsi`'s UFS clocks,
and without the fix the module never reaches AOSS sleep (kario's
`28-battery.md` §13.1 and §13.2). Patch 0011 is the commit with the same
changed lines as the 6T's 0007, its hunks at 6.18.54's line numbers, for
the machine alone and unconditional. The carriers' trees leave the UFS
host's clocks to `sc7280.dtsi`. Built, **not tried on a phone** (there is
no board yet). On a phone, after some hours suspended,
`cat /sys/kernel/debug/clk/bi_tcxo/clk_enable_count` is a single digit, the
same at each suspend, and kario's standby report (`phone-dev
standby-report`) has no `Crystal clocks enabled more often than disabled …`
line under `At the last suspend`. Whether the module then reaches AOSS
sleep (`aosd` in `qcom_stats`) is not known: other clocks and votes may
hold the crystal.

## The ADSP sleeps after a sound

Both machines' card drivers have the bug upstream's `cef5d087d681`
(v7.4-rc1, `ASoC: qcom: sdm845: Disable the quaternary MI2S bit clock on
shutdown`) fixes in `sdm845.c`: a back end's startup enables its MI2S
port's bit clock in the ADSP (q6afe's `AFE_PARAM_ID_CLOCK_SET`, 1.536 MHz)
and its shutdown never disables it. The ADSP keeps a clock on until a set
at 0 turns it off, and does not power collapse meanwhile; with the ADSP
awake the SoC reaches neither CX collapse nor AOSS sleep. A start the
codec refuses leaves it on as well: the core's rollback runs the link's
shutdown, which did nothing for the port.

**The 6T.** The speaker's TFA9894 is on `QUATERNARY_MI2S_RX`. Report
019-power: three nights, on the flashed kernel and on both test kernels,
each with `adsp` asleep 0 %. The ADSP's sleep count stopped about 18 s
after boot, when audiod first opened the speaker (`plughw:0,2`), and stood
still with Bluetooth off and the card and SLIMbus unbound (report 019's
bisection, step 12): unbinding disables no ADSP clock. `linux-sdm845`
applies the commit as 0011 on sdm845-mainline's tag, whose `struct
sdm845_snd_data` still has `card`, so its hunks start 4 and 6 lines
earlier. The driver is a module (`CONFIG_SND_SOC_SDM845=m`,
`phone-fajita.cfg`) built with the flashed kernel and installed on
userdata, and the test kernels load that module: the fix works only from
`linux-sdm845`, never from a test kernel alone. The flashed kernel still
has the ALC vote, so there the ADSP's sleep changes, not `aosd` or `cxsd`.
Host test only (the kernel not built), **not tried on a phone**; the
steps are kario's `docs/45-6t-checklist.md` §14.162.

**The QCM6490 phones.** 6.18.54's `sm8250.c` runs their card
(`fairphone,fp5-sndcard`); its startup enables the primary, secondary or
tertiary MI2S bit clock and its shutdown disables none. The carriers'
tree puts the loudspeaker's MAX98357A on `PRIMARY_MI2S_RX`. Mainline still
has the bug (master of 2026-12-25 sets the clocks in `hw_params`). Patch
0024 (Kario's, `Upstream-Status: Pending`) disables the clock in the
shutdown, for the machine alone and unconditional. Host test only,
**not tried on a phone** (there is no board yet). On a phone, after a
sound on the loudspeaker and a minute of silence, the `Count` in
`/sys/kernel/debug/qcom_stats/adsp` rises while nothing plays.

## Calls and SMS wake the phone

The modem's calls, SMS and other QMI messages reach Linux over QRTR on
GLINK's `IPCRTR` channel, the rpmsg device
`4080000.remoteproc:glink-edge.IPCRTR.-1.-1` on the QCM6490 phones as on
the 6T. `meta-kario-qcom`'s `phone-qcom-wake`, which the machine installs
for its modem (`PHONE_QCOM_MODEM_RPROC`), has a udev rule writing
`enabled` into that device's `power/wakeup`. The phones' kernel,
linux-yocto 6.18.54, has no such file: its GLINK, as mainline's (v7.4-rc7
too), makes no channel wakeup-capable and reports no wakeup event, so the
rule enabled nothing and a suspended phone heard of a call or an SMS only
at its next timed wake.

Patch 0012 (`rpmsg: qcom: glink: support waking up on channel rx`) is the
commit the 6T's kernel carries, Casey Connolly's `e4766e848a63` in
sdm845-mainline (at the 6T's tag `sdm845-7.1-rc1-r0`), on 6.18.54's file:
each channel the remote opens is wakeup-capable once its rpmsg device is
registered, and none is enabled; each whole message on a channel whose
wakeup is enabled is a hard wakeup event, which ends s2idle (GLINK's SMEM
edge takes its interrupt with `IRQF_NO_SUSPEND`, so its receive path runs
while the phone is suspended). Only the rule's channel wakes the phone.
The two functions it changes are the 6T's but for `kzalloc_obj()`. Built,
**not tried on a phone** (there is no board yet). On a phone,
`cat /sys/bus/rpmsg/devices/4080000.remoteproc:glink-edge.IPCRTR.-1.-1/power/wakeup`
says `enabled`, and with the phone suspended a call rings and an SMS
arrives within seconds (kario's `46-qcm6490-checklist.md` §10.2). That
check also tells whether the modem's interrupt (the IPCC's, GIC SPI 229,
which `sc7280.dtsi`'s PDC does not route) wakes the module from its
deepest sleep; the 6T's (GIC SPI 449, not routed either) wakes it, but
its SoC never reached AOSS sleep.

## A charger wakes the phone

The QCM6490 phones' ADSP runs the charger. A charger plugged in or pulled
out reaches Linux only as a message on GLINK's `PMIC_RTR_ADSP_APPS`
channel (`3700000.remoteproc:glink-edge.PMIC_RTR_ADSP_APPS.-1.-1`): a USB
or wireless property notification of the ADSP's battery manager, which
`pmic_glink` passes to `qcom_battmgr`. In linux-yocto 6.18.54 (its 7.2
too) the driver passes it on with `power_supply_changed()` alone, a soft
wakeup event, which keeps a running phone awake but does not end s2idle:
a suspended phone heard of its charger only at its next wake, and kario's
`ChargersWake` (`hal/pm`), which writes `power/wakeup` of each charger's
device, found no such file on the battery manager's,
`pmic_glink.power-supply.0`. The USB PHY's wake interrupts do not stand
in: `dwc3-qcom` arms them only as USB host.

Patch 0013 (Kario's, `Upstream-Status: Pending`) makes the battery
manager's device wakeup-capable and enabled, as a charger's plug
interrupt is where Linux takes it from the PMIC, and each USB and wireless
property notification a hard wakeup event on it, which ends s2idle. The
battery's notifications and the replies to the driver's requests stay
without one. A second line in `phone-qcom-wake`'s rule enabling the
channel (which patch 0012 makes capable) would make every message on it
a wakeup event: the replies to the battery reads kario's power log makes
between reading `/sys/power/wakeup_count` and writing it back would call
off every suspend, and each battery report of the firmware, as often as
it sends them, would wake the phone. The rule leaves the channel off.

Built, **not tried on a phone** (there is no board yet). On a phone,
`cat /sys/bus/auxiliary/devices/pmic_glink.power-supply.0/power/wakeup`
says `enabled`; with the phone suspended, plugging a charger in and
pulling it out each wake it within seconds, by the wake-up source
`pmic_glink.power-supply.0`; and over a night unplugged, the battery
supply's wake-up source (`qcom-battmgr-bat`, its `event_count`) counts
the firmware's battery reports, which wake nothing (for kario's
`46-qcm6490-checklist.md`). The ADSP's interrupt is the IPCC's, as the
modem's (above).

## A panic's log for the next boot

kario's `phone-pstore.cfg` builds pstore's RAM backend, ramoops, and its
console into every Kario kernel, and `phone-lastboot` copies what pstore
holds into `/var/lib/phone/crashes/` at each boot; the region ramoops
keeps its records in is the board's device tree's (the 6T's
`sdm845-oneplus-common.dtsi` has `ramoops@ac300000`). Neither
`sc7280.dtsi`, nor the PMICs' trees, nor the carriers' tree (patch 0001)
reserved one, so on the QCM6490 phones ramoops had nothing to probe and a
panic left nothing for the next boot.

Patch 0023 (Kario's, `Upstream-Status: Pending`) reserves 4 MiB at
0xa9000000 in `qcm6490-kario.dtsi`, `ramoops@a9000000`, with the 6T's
record (256 KiB), console (256 KiB) and pmsg (2 MiB) sizes and its 16-byte
ECC, without its ftrace zone (no Kario kernel builds `PSTORE_FTRACE`),
mapped write-combined as on the 6T. The address is Qualcomm's: the
downstream `yupik.dtsi` of the SM7325 and QCM6490 Android BSPs
(`arch/arm64/boot/dts/vendor/qcom/`) gives ramoops 2 MiB there (its node
`qcom: ramoops`, all pmsg, cached), and its QCM6490 trees, `yupik-iot.dtsi`
and `yupikp-iot.dtsi`, include it unchanged; the SHIFT phone's QCM6490
kernel (LineageOS's `android_kernel_shift_qcm6490`, lineage-21) and the
Nothing Phone (1)'s SM7325 one (AOSPA's `android_kernel_nothing_sm7325`)
carry it as it is. ramoops lays its zones out from the region's start, so
the seven oops and panic records and the console, what `phone-lastboot`
reads, fill those 2 MiB, and pmsg (which only the 6T's kernel builds)
comes after them. No other reserved-memory node of the tree lies between
the modem's region (to 0x9ae00000) and TrustZone's (from 0xc0000000), and
the region is free in `sc7280.dtsi`'s own map too. The patch applies after
0013 and before every switch's; 0022 (with `PHONE_QCM6490_ICE`) applies
after it, 14 lines further on.

What keeps the region across a panic's restart is the boot chain. The
6T's firmware stopped in its CrashDump screen until its tree named the
download mode's register (`tests/dload-test.py`); `sc7280.dtsi` names it
already (`qcom,dload-mode = <&tcsr_2 0x13000>`), so `qcom_scm` writes the
mode off at probe on these phones too, and turns the SDI off: nothing to
add there. The reset is the open part: a panic restarts through PSCI's
`SYSTEM_RESET`, a cold reset on arm64, unless the command line says
`reboot=panic_warm` (`SYSTEM_RESET2`'s warm reset, where the firmware has
it), and Qualcomm's support, as a QCM6490 integrator's write-up quotes it,
says the default reset after a crash is a hard one, which loses the DDR.
The machine's command line
does not say `reboot=panic_warm`: that waits for a board to show which
reset keeps the region.

Built into the tree, **not tried on a phone**. On a phone, `dmesg | grep
ramoops` says `ramoops: using 0x400000@0xa9000000, ecc: 16`; after `echo c
> /proc/sysrq-trigger` (as root) the phone restarts 5 s later
(`CONFIG_PANIC_TIMEOUT=5`), and once it is up
`/var/lib/phone/crashes/<the panicked boot's id>/` holds the panic's log
(`phone-lastboot`'s copy of `/sys/fs/pstore`). If it holds nothing, the
same steps on a build with `reboot=panic_warm` added to
`PHONE_ABBOOT_CMDLINE` say whether the warm reset keeps it (for kario's
`46-qcm6490-checklist.md`).

## The boot's votes released (off by default)

A provider keeps what the boot left on until every consumer of it has
probed (its `sync_state()`). Until then the phones' interconnects hold
every node at its highest bandwidth and the RPMh power domains every rail
in use at its highest level, awake and suspended, and the module reaches
neither AOSS sleep nor CX collapse (kario's `28-battery.md` §13.2,
**inferred** from 6.18.54's source). Three consumers never probe on these
phones: the GPU's GMU (no driver binds it, as on the 6T), and venus and
IPA, which fail without their firmware (a developer image has none,
`PHONE_QCM6490_FIRMWARE`). The kernel's `fw_devlink.sync_state=timeout`
calls the waiting `sync_state()`s at the deferred-probe timeout, each
with `Timed out. Forcing sync_state()` in the kernel log.

A provider whose hardware still needed the boot's vote would freeze the
phone, so the machine puts the word on the A/B boot image's command line,
right after `phone.layout=ab`, only where a build sets
`PHONE_QCM6490_SYNC_STATE_TIMEOUT = "1"` (local.conf, a kas overlay's
`local_conf_header`, a product's layer). Its default, `"0"`, leaves the
command line as it was. A board's A/B hour (kario's
`46-qcm6490-checklist.md` §10.3 (1)) decides the default; the Kconfig
option `CONFIG_FW_DEVLINK_SYNC_STATE_TIMEOUT` comes only after the command
line has been tried on every board, as its help says. **Not tried on a
phone** (there is no board yet). On a phone built with it,
`/proc/cmdline` has the word, `dmesg | grep 'Forcing sync_state'` names
the providers it released, and
`grep . /sys/bus/platform/devices/*/state_synced | grep ':0$'` lists none.

## The audio core's votes released (off by default)

The ADSP keeps the audio subsystem's (LPASS's) core powered while one of
q6afe's vote clocks, `LPASS_HW_MACRO_VOTE` or `LPASS_HW_DCODEC_VOTE`, is
prepared. In linux-yocto 6.18.54 four drivers prepare both at probe and
keep them until removal on the reference phones: the LPASS LPI pin
controller and the VA, RX and TX macros. The flip's tree enables no macro,
which leaves the pin controller. So LPASS stays powered with no sound
playing (kario's `28-battery.md` §13.2, **inferred** from the source).

Where a build sets `PHONE_QCM6490_LPASS_PM = "1"` (local.conf, a kas
overlay's `local_conf_header`, a product's layer), the machine's kernel
takes four more patches after the others:

| Patch | What it does |
|---|---|
| 0014 | upstream's `f0c565076d56` (v7.2): the SoCs' LPI drivers get runtime PM callbacks, `pm_clk_suspend()` and `pm_clk_resume()` (6.18 has no Milos, SDM670 or SM6350 driver, so those hunks are left out) |
| 0015 | upstream's `b719ede389d8` (v7.2): the pin controller's clocks go on its PM clock list, each register access takes a runtime PM reference, and it autosuspends after 100 ms. The PM clock code unprepares a clock without an enable op, as q6afe's vote clocks are, at runtime suspend, which drops the vote. `PM_CLK` is on wherever `PM` and `HAVE_CLK` are, so the fragment needs nothing |
| 0016 | upstream's `d798af0a0f27` (v7.2): the write helper 0015 leaves unused, dropped |
| 0017 | Kario's: the macros take the two votes in runtime resume and drop them in runtime suspend, after `mclk`; their register cache is handled as before. Mainline's macros (v7.4-rc7) still hold both from probe to removal, so this one goes upstream once a board has shown the votes released with sound working |

The default, `"0"`, builds the kernel as before. A board's A/B hour
(kario's `46-qcm6490-checklist.md` §10.3 (2)) compares an image with the
patches and one without, and decides the default. The macros cannot be
unbound through sysfs (`suppress_bind_attrs`), so the comparison takes the
two images. **Not tried on a phone** (there is no board yet). On a phone
built with it, `grep . /sys/kernel/debug/clk/LPASS_HW_*/clk_prepare_count`
says 0 for both with nothing playing (4 and 4 on the reference phones
without it, 1 and 1 on the flip), and
`cat /sys/bus/platform/devices/33c0000.pinctrl/power/runtime_status` and the
macros' (`/sys/bus/platform/drivers/{va,rx,tx}_macro/*/power/runtime_status`)
say `suspended`. Playback, a call and the microphone must still work.

## UFS's CX vote and RPMh's wait (off by default)

Two of the 6T's deep-sleep fixes (item 18 of
[oneplus6t-pmos-fixes](https://github.com/mojavemesa-lgtm/oneplus6t-pmos-fixes),
kario's `39-oneplus-6t.md` §16.16), each taken by the machine's kernel only
where a build sets its switch to `"1"` (local.conf, a kas overlay's
`local_conf_header`, a product's layer):

| Patch | Switch | What it does |
|---|---|---|
| 0018 | `PHONE_QCM6490_UFS_OPP` | The collection's kernel/0005. The UFS core turns the host's clocks off in `ufshcd_suspend()` but leaves its OPP set. sc7280.dtsi's UFS OPPs each require a CX level (75, 150 and 300 MHz: low SVS, SVS and nominal, 64, 128 and 256), which the UFS GDSC passes on to CX. genpd drops a device's level at its runtime suspend but not at a system suspend, so a host still runtime active when the phone suspends keeps CX at its level through the suspend. The patch drops the OPP after the clocks and sets it again (devfreq's last rate, or the highest) before them in `ufshcd_resume()`. Its `ufshcd.c` hunks are the collection's; the member it adds to `struct ufs_hba` is described in the struct's kernel-doc |
| 0019 | `PHONE_QCM6490_RPMH_WAIT` | The 6T's 0008 (the collection's kernel/0003), unchanged: `rpmh_write()` and `rpmh_write_batch()` warn after 10 s without a TX done and keep waiting, instead of returning -ETIMEDOUT and giving back a request the TCS still holds (a late TX done then completes freed memory). One that never comes leaves the caller waiting for ever |

The defaults, `"0"`, build the kernel as before. A board's night (kario's
`46-qcm6490-checklist.md` §10.3) decides each. **Not tried on a phone**
(there is no board yet). With 0018, `qcom_stats`' `cxsd` should count CX
collapses over a night suspended where it did not before (other votes can
still hold CX); with 0019, `dmesg | grep 'no TX done'` shows a TX done
that came late or never.

## UFS's inline crypto engine (off by default)

fscrypt encrypts the contents of files on the data partition (kario's
`43-phone-partitions.md` §11). On a file system mounted with `inlinecrypt`,
UFS's inline crypto engine (ICE) can do it instead of the CPU, with the
same format on disk. `sc7280.dtsi` (linux-yocto 6.18.54) names the engine's
node from the UFS node (`qcom,ice`) and leaves it enabled, but arm64's
defconfig builds neither UFS's crypto nor the engine's driver (`qcom-ice`).

Where a build sets `PHONE_QCM6490_ICE = "1"` (local.conf, a kas overlay's
`local_conf_header`, a product's layer), the machine's kernel takes
`phone-qcm6490-ice.cfg` (`CONFIG_SCSI_UFS_CRYPTO`, which selects
`CONFIG_QCOM_INLINE_CRYPTO_ENGINE`; meta-phone's `phone-crypt.cfg` has the
block layer's inline encryption and fscrypt's) and three more patches after
the others. The machine's `PHONE_KERNEL_KCONFIG` then also holds both
options built in, because UFS's probe waits for the engine.

| Patch | What it does |
|---|---|
| 0020 | upstream's `b9ab7217dd7d` (v7.2): when TrustZone has no ICE SCM calls, `qcom-ice` answers its consumers `-EOPNOTSUPP` instead of keeping a NULL engine. In 6.18 that NULL makes UFS's probe return `-EPROBE_DEFER` at every try, so the root is never found. 6.18's `ufs-qcom` already takes `-EOPNOTSUPP` as UFS without inline encryption |
| 0021 | upstream's `462a85f9f887` (v7.2): the same `-EOPNOTSUPP`, instead of 0020's `-ENODEV`, for a UFS node naming no engine |
| 0022 | Kario's: the carriers' `qcm6490-kario.dtsi` enables `&ice`, as a board's tree must once the SoC's dtsi leaves it off. A disabled engine that UFS names makes UFS's probe fail (`-ENODEV`) |

The default, `"0"`, builds the kernel as before. The keys go into the
engine's keyslots through TrustZone's SCM calls. If TrustZone lists the
calls but refuses them, UFS still comes up; only I/O to files on an
`inlinecrypt` mount fails (`EIO`), and a host reset logs a warning for each
key it cannot program again. A board's checks (kario's
`46-qcm6490-checklist.md`) decide the default. **Not tried on a phone**
(there is no board yet). On a phone built with it, the kernel log has no
`ICE SCM interface not found` and no `Disabling inline encryption support`,
`/sys/block/sda/queue/crypto/modes/AES-256-XTS` exists, and a file written
on an `inlinecrypt` mount reads back the same without `inlinecrypt`.

## What belongs here

- Recipes, machine configurations, bbappends, kernel configuration
  fragments, systemd units and their drop-ins, the small programs and
  scripts Kario writes as a BSP's glue (`phone-abslot`, `pdc-select`, ...)
  and their tests (`tests/`).
- Recipes that fetch a part from its public source over https at a fixed
  commit or checksum (`SRC_URI` with `SRCREV` or `SRC_URI[sha256sum]`):
  upstream programs, the kernel, Qualcomm's ABL source (CodeLinaro), and
  firmware the recipe fetches at build time (`firmware-oneplus-sdm845`).
  `make test` refuses any other fetch.

## What never belongs here

- **Binaries of any kind**: firmware, libraries, programs, kernel modules,
  tuning data, carrier configurations. A recipe fetches them at build time;
  `make test` refuses ELF, Mach-O and PE files, firmware by its extension
  and anything over 512 KiB.
- **Material under NDA or marked confidential**, and anything a vendor
  contract covers: those parts are in the private repository of that vendor
  (closed files in the artifact store, fetched by sha256), never here.
  `make test` refuses the artifact store's addresses, vendor licence flags
  (`LICENSE_FLAGS = "vendor-..."`) and files marked confidential.
- Credentials of any kind, presigned URLs.
- GPL-3.0 components (kario's `INCOMPATIBLE_LICENSE`, docs/24 §8.7.5).

## Licences

This repository's own files (recipes, configuration, units, scripts, the
glue's sources, tests) are under Apache-2.0 (`LICENSE`), except the
upstream files the tests build or read: `tests/q6voice/q6voice.[ch]`
and `tests/smp2p/smp2p.c` (the kernel's, GPL-2.0), `tests/alcvote/` (the
kernel's `bcm-voter.c` and `rpmh.c`, and the harness built with them,
GPL-2.0), `tests/ufslaneclk/` (parts of the kernel's `ufs-qcom.c` and
`ufs-qcom.h`, GPL-2.0-only, and of `ufshcd.c`, GPL-2.0-or-later, and the
harness built with them, GPL-2.0), `tests/glinkwake/` (parts of the
kernel's `qcom_glink_native.c`, and the harness built with them, GPL-2.0),
`tests/chargerwake/` (parts of the kernel's `qcom_battmgr.c`,
GPL-2.0-only, and the harness built with them, GPL-2.0),
`tests/lpasspm/` (the kernel's LPASS LPI pin controller and parts of its
LPASS macros, `clock_ops.c`, `clk.c` and `q6dsp-lpass-clocks.c`, GPL-2.0
and GPL-2.0-only as their SPDX lines say, and the harness built with them,
GPL-2.0),
`tests/qcomice/` (the kernel's `ice.c`, GPL-2.0, and parts of `ufs-qcom.c`,
GPL-2.0-only, and of `sc7280.dtsi`, BSD-3-Clause),
`tests/qcm6490ramoops/` (a part of the kernel's `sc7280.dtsi`,
BSD-3-Clause), `tests/rpmhtimeout/` (the harness built
with `tests/alcvote/rpmh.c` and `linux-yocto-6.18/rpmh.c`, the kernel's,
GPL-2.0), `tests/ufsopp/` (parts of the kernel's `ufshcd.c` and `ufshcd.h`
and the collection's patch of them, GPL-2.0-or-later, and the harness
built with them, GPL-2.0), `tests/spmipdc/` (a part of the
kernel's `sdm845.dtsi`, GPL-2.0), `tests/cdspmem/` (parts of the kernel's
`sdm845.dtsi` and `sdm845-oneplus-common.dtsi`, GPL-2.0) and `tests/alsa-ucm-conf/` (sdm845-mainline's profiles,
BSD-3-Clause, its `LICENSE`), the libcamera append's tuning files
(Nura's, CC0-1.0, as their SPDX line says), `abl-kario`'s `abl-build.sh`
and `abl-pubkey.py` and `scripts/abl_check.py` (BSD-3-Clause like the
ABL's patches, as their SPDX line says), and
`scripts/testdata/aosp-testkey_rsa4096.pub.pem` (the public half of
AOSP's test key from `external/avb`, the key ABL carries at the tag).
Patches to a component are
under its licence. What the recipes build carries its own licence, which each
recipe's `LICENSE` names:

| Recipe | `LICENSE` |
|--------|-----------|
| `phone-qcom` | Apache-2.0 (Kario's) |
| `81voltd` | GPL-2.0-or-later (upstream's) |
| `q6voiced` | MIT (upstream's; Kario's drop-in under Apache-2.0) |
| `linux-sdm845` | GPL-2.0-only (the kernel) |
| `linux-sdm845-alctest` | GPL-2.0-only (the kernel; a test kernel, never in an image) |
| `linux-sdm845-sleeptest` | GPL-2.0-only (the kernel; a test kernel, never in an image) |
| `firmware-oneplus-sdm845` | CLOSED: fetched at build time for the owner's own test phone, never in git; an image with it is not to be published |
| `alsa-ucm-conf-sdm845` | BSD-3-Clause (sdm845-mainline's profiles) & Apache-2.0 (Kario's speaker set-up) |
| `libcamera` (kario's recipe, this layer's append) | LGPL-2.1-or-later & GPL-2.0-or-later (libcamera's; the append's patches are under them, its tuning files CC0-1.0) |
| `abl-kario` | BSD-2-Clause & BSD-3-Clause & MIT (edk2's packages; Qualcomm's `QcomModulePkg` and Kario's patches; kario's `boot/policy`) |
| `python2-native` | PSF-2.0 (Python's; built for the build host only, never installed on a phone) |
| `minkipc` (meta-qcom's recipe, this layer's append) | BSD-3-Clause & BSD-2-Clause & GPL-2.0-only (meta-qcom's recipe: MinkIPC, some of whose files say BSD-3-Clause-Clear, and OP-TEE's client and tests; the append's udev rules and drop-ins Apache-2.0). The test-signed TAs the recipe installs, under Qualcomm's No-Login Binary License, which its `LICENSE` leaves out, the append takes out |
| `qcomtee` (meta-qcom's recipe) | BSD-3-Clause (quic-teec's) |
| `qtee-smoke` | Apache-2.0 (Kario's; in no image) |
| `nxpnfc` | GPL-2.0-or-later (NXP's NFC and eSE drivers; Kario's patches under it) |

## Test

```bash
make test             # KARIO=../kario: a kario checkout beside this one
```

`make test` runs the repository's rules (`scripts/layer_check.py` and its
tests), the ABL's host side (`scripts/abl_check_test.py`: `OEMPublicKey.h`
made from AOSP's public test key byte for byte as ABL ships it, private
keys and key sizes AVB does not take refused; the recipe's pinned source
fetched as its commit alone, its patches in order, the key in the task's
hash, no C library for the machine and the build host's tools for
BaseTools; the patched sources' rules on the patches' own hunks, each
applied over the earlier patches' lines, the rules of patch 0011's define
against models of `DrawUI.c` with each of them broken; the
output checks of `make abl-check` and of `--built`, on a deploy
directory's `abl-unsigned.elf` too, two images apart in GenFw's time
stamps alone taken as the same; `abl-build.sh`'s
refusals), the ABL's menus on the QWERTY (`tests/qcm6490-abl-rotate-test.py`:
the define for the machine's `PHONE_ROTATE_SKUS` alone and for a product
layer's SKU added to them, in the build and the task hash; patch 0011
changes `DrawUI.c` alone and without the define is ABL's own; its canvas
code compiled with the host's C compiler against a fake GOP and checked
pixel by pixel against the turn of kario's `paint/src/kms.rs`; given a kario
checkout, the turn read from `kms.rs` and the define for kario's SKUs as
their kas overlays set them; `tests/qcm6490-abl-menus-test.py`: every
screen ABL draws fits the QWERTY's 80x25 canvas with no text lost,
computed from the tag's sources with the recipe's patches, which it fetches
as `make abl-check` does into a cache of the user's under the temporary
directory, about 230 MB, or takes from `ABL_SRC`, and skips where it
cannot fetch them; the model pinned to `DrawUI.c`'s and `Font.c`'s
rules and to every `DrawMenu` call; `--table` lists every screen's
strings, rows and widths), the glue's tests against fakes (`tests/`: `phone-abslot` on GPT disk
images, `rauc-abl` with a model of ABL (a charger-mode boot spends no
try), `phone-btaddr` against a fake kernel,
`pdc-select`, `ims-status`, `sim-phonebook`, `gnss-setup` and `gnss-inject-position` against a simulated `qmicli`,
`phone-qcom-uicc` against a fake qmi-proxy, 81voltd's connection code with
its patches against a fake ModemManager, and its recipe's patches), the kernel's
`q6voice.c` with `linux-sdm845`'s patches against fake DSP services, the
register its device tree names for the firmware's download mode (the
tag's `sdm845.dtsi` with the patches; given a Linux tree at the tag, its
driver and the 6T's device tree built with its `dtc`), the 6T's reserved
memory for the CDSP against the segments of OxygenOS 11's CDSP firmware
and the package's as the kernel's mdt loader lays them out (the tag's
`sdm845.dtsi` and `sdm845-oneplus-common.dtsi` with the patch; given a
Linux tree at the tag, its loader and the 6T's device tree built with its
`dtc`), the
6T's Voice Call speaker against a model of `alsaucm` and the card, the
6T's NFC (the kernel's options and modules, kario's board, and
`phone-nfcd` as the 6T runs it: kario's shared unit with the drop-in
kario's `phone-sku` installs for the 6T, out of the private network
namespace but still without IP sockets; or, where kario has the helper
`phone-nfcnetlink@.service` instead, the shared unit as it is, in its
private network namespace with `AF_UNIX` alone and no capability, and the
helper, whose socket `phone-sku` enables only under
`PHONE_SKU_NFC_NETLINK`, in the initial one with `AF_NETLINK`, `AF_NFC`
and `CAP_NET_ADMIN` alone, without IP sockets; a kario tree with both or
neither fails),
the kernel's `smp2p.c` with the patches against a simulated remote,
the ALC test kernel (its recipe beside `linux-sdm845`'s, and the kernel's
`bcm-voter.c` with its patch over `rpmh.c`'s cache: what reaches the RSC
at the voter's probe and at each suspend, with the patch and without),
the 6T kernel's UFS fix (0007 in `linux-sdm845`'s recipe, in neither
test kernel's again; the kernel's `ufs-qcom.c` and
`ufshcd_setup_clocks()` with upstream's patch on clocks that count their
enables, through the UFS core's calls for clock gating, runtime suspend
and resume and a host reset: every count back to 0 while the clocks are
off, where without the patch each resume leaves all nine one higher),
the sleep test kernel (its recipe beside the other two;
`rpmh.c` with its patch on an RSC whose TX done comes late or
never; the arbiter's interrupt through the PDC in `sdm845.dtsi`; given a
Linux tree at the tag, the excerpts are its lines and the 6T's device tree
built with its `dtc` has the PDC as the arbiter's interrupt parent),
the kernel's `qcom-pon.c` with the patches on a model of the PMIC's
registers (the one line it logs of the power-on, warm reset and
power-off reasons, which kario's `hal/lastboot` tests read),
the places of the modem chain's services for the kernel's OOM killer
(as kario's telephonyd; every long-running unit of the layers has one),
the 6T's rmtfs letting the modem keep what it writes to its own
partitions (the drop-in merged with meta-qcom's unit, its package and the
machine; given a kario checkout, kario's `fajita-flash.sh` reading an image
with it as one that needs the backup's whole copies of those partitions),
the 6T's cameras (the kernel's options and modules, the
libcamera append's patches and tuning files, kario's libcamera recipe and
board), the 6T's GPS (every part Nura runs for it: the kernel's options,
the modem's firmware, the machine's packages, kario's board),
the 6T's lockup and hung task detectors (the kernel's options,
the panics only beside ramoops, kario's restart after a panic and its
phone-lastboot's guard; given a Linux tree at the recipe's tag, its own
Kconfig), the 6T's USB as a device built in for the USB console and the
initramfs' debug hold (the kernel's options, kario's gadget fragments and
hold; given a Linux tree at the recipe's tag, the 6T's device tree, the
drivers matching it and its own Kconfig, also from a configuration that
has them as modules), the 6T kernel's hardening (kario's fragment merged
last from the kario checkout, `hardening` asked of the contract, the test
kernels with it, no copy here; given a kario checkout, the fragment there
closing what Nura's configuration leaves open and the contract knowing
`hardening`), the 6T's tune (kario's `kryo385`, without the dot
product instructions its processor lacks, and kario's board and image check of
its features), the QCM6490 reference phones' machine (Kario's ABL and the
A/B boot image; the kernel's append and fragments, built in all the
initramfs uses with the providers its device tree ties it to, the storage
UFS alone (defconfig's built-in SD/eMMC controller a module); a login on
the debug UART only in a bring-up image; `fw_devlink.sync_state=timeout`
after `phone.layout=ab` only where a build sets
`PHONE_QCM6490_SYNC_STATE_TIMEOUT` to `"1"`; nothing closed and no private
product named; given a kario checkout, kario's boards, kas file and the
SKUs' panels and keypads), QTEE on those phones (the kernel's options, none
built in for the initramfs; the machine's packages; the minkipc append: no
TA, no RPMB provisioning, no formatting of `persist` in an image,
`qtee_supplicant` started by `/dev/tee0` alone and before
`phone-keystored`, as its own user with only `CAP_SYS_RAWIO`, its group on
the RPMB nodes its listener opens and QTEE's clients' (`qteeclnt`) on
`/dev/tee0`, which it joins, and its sandbox; `qtee-smoke` against a fake
MinkTEEC; given a kario checkout, `phone-keystored`'s unit, as a user of
its own, no unit or drop-in of either tree putting it in
`qteesupplicant` or, until Kario has a QTEE TA, in `qteeclnt`, and the
meta-qcom the append was written against), the carriers' device trees (the kernel patch as `git am` takes it
and the machine builds it; the debug UART, the storage (UFS alone), USB-C over
pmic_glink, the flip's `usb_2` and fingerprint switch, the sound card on the
ADSP's APR firmware with its front ends first, the coprocessors' file paths;
given a kario checkout, every part of its boards described or named as
waiting for the schematic, every label of their `[wiring]`, the overlay's
GPIOs left free, the LEDs and backlight as the boards name them, their
`[audio]` PCMs front ends), the candybars' NFC (NXP's drivers' recipe:
its pinned source, licence and patches, the modules signed and for the
machine alone; the controller and its eSE in the candybars' tree, on free
GPIOs, the eSE naming the controller as the kernel will; nothing of it in
the 6T's layers; given a kario checkout, the board's wiring and
`phone-nfcd`'s unit opening the node and writing its `power/wakeup`, as
it is on each of the machine's SKUs: no drop-in of `phone-sku`'s and no
`phone-nfcnetlink.socket`, the 6T's), the
QCM6490 phones' watchdog (the kernel's patches as upstream's commits, built
in, nothing of it in the 6T's layers; `qcom_scm`'s lines and the driver
against a model of Gunyah: the device only under Gunyah beside the reserved
APSS watchdog, 1 to 32 s, the reset, a suspend with the resume fix and
without; no carrier tree touching the APSS watchdog; given a kario
checkout, the boards' `[watchdog]`), the flip's outer display without
fbdev emulation (patch 0010's parameter and its one change to the probe,
the word on the flip's command line alone, the candybars' as before, none
of it in the 6T's layers; given a kario checkout, the SKUs with a Sharp
outer display and their kas overlays), the QWERTY's console turned
(`fbcon=rotate:1` on the sideways SKUs' command line alone, the T9's and the
flip's byte for byte as before, fbcon's rotation built in and held by the
contract, nothing of it in the 6T's layers; given a kario checkout, the SKUs
with `rotate = 90` and their kas overlays, their trees' panel rotation, and
the renderer's turn), the QCM6490 phones' GPI DMA engine (built in and held
by the contract; `sc7280.dtsi`'s keypad I2C and outer display SPI naming
it, the carriers' tree enabling it, their drivers at 6.18.54 waiting for it
where the serial engine has no FIFO; given a kario checkout, the boards'
buses those, rescue mode loading no module for it, kario's pin of the
kernel; given a Linux tree at 6.18.54, the excerpts are its lines), the
QCM6490 phones' UFS (patch 0011
as upstream's commit on 6.18.54's files, with the 6T's 0007's changed
lines, for the machine alone and the only patch touching `ufs-qcom`; the
kernel's `ufs-qcom.c` at 6.18.54 with it on `sc7280.dtsi`'s eight clocks
through the 6T kernel's cases, and without it each resume and each
host reset leaving all eight, the crystal too, one higher; no carrier tree
touching the UFS host's clocks; given a kario checkout, kario's pin of the
kernel; given a Linux tree at 6.18.54, the excerpts are its lines and
`sc7280.dtsi`'s UFS node has the eight clocks), the QCM6490 phones' calls
and SMS waking them (patch 0012 as the 6T kernel's commit on 6.18.54's
file, for the machine alone and the only patch touching rpmsg, the 6T's
kernel at the fork's tag with none; the machine installing the rule for its
modem; the kernel's GLINK at 6.18.54 with the patch, over the wakeup core:
a channel the modem opens wakeup-capable and off, the rule enabling
`IPCRTR` alone, each whole message on it one wakeup event that ends
s2idle, the other channels waking nothing, the ADSP's `PMIC_RTR_ADSP_APPS`
among them; without it no `power/wakeup`
and no wake; given a kario checkout, kario's pin of the kernel; given a
Linux tree at 6.18.54, the excerpt is its lines, the patch applies to its
file exactly, and the wakeup core, the rpmsg devices' names, the SMEM
edge and `sc7280.dtsi`'s modem and ADSP are as the harness has them; given one at
the 6T's tag, its GLINK has the patch's lines), the QCM6490 phones'
charger waking them (patch 0013 on 6.18.54's file, for the machine alone
and the only patch touching `qcom_battmgr`; the kernel's battery manager
at 6.18.54 with it, probed on the phones' `pmic-glink` node, over the
wakeup core and the power supply core: its device wakeup-capable and
enabled, each USB or wireless property notification one wakeup event
that ends s2idle, the battery's notifications and the replies to battery
reads none, between the wakeup count's read and its write-back too,
`power/wakeup` "disabled" waking nothing; without it no `power/wakeup`
and no wake; given a kario checkout, kario's pin of the kernel,
`ChargersWake` reading the supplies' device's `power/wakeup` and the
standby report counting its wakes as the charger's; given a Linux tree at
6.18.54, the excerpt is its lines, the patch applies to its file exactly,
and the wakeup core, s2idle, the power supply core, the device's name and
`pmic_glink` are as the harness has them), the QCM6490 phones' LPASS
votes (patches 0014-0017 only where a build sets
`PHONE_QCM6490_LPASS_PM = "1"`, the machine's default `"0"`, for the
machine alone and the only patches touching these files; upstream's three
as backports of their commits; the series on 6.18.54's LPI files, leaving
the blobs the patches name, each register access under runtime PM; the
macros and the PM clock code at 6.18.54, with q6afe's vote clocks,
probed with the phones' devicetree clocks: without the patches both votes
held with nothing playing, by four holders on the reference phones and
one on the flip, with the pin controller's alone by the three macros, with
all four by none, any use taking them again and a failed resume holding
nothing; given a kario checkout, its pin of the kernel and its patch
check counting patches named in inline Python; given a Linux tree at
6.18.54, the excerpts are its lines, the patches apply to its files
exactly, and the macros' probes and removals, the clock core's runtime PM,
`PM_CLK` and `sc7280.dtsi`'s LPI node are as the harness has them), the
QCM6490 phones' UFS CX vote and RPMh wait (patches 0018 and 0019, each
only where a build sets its switch, `PHONE_QCM6490_UFS_OPP` or
`PHONE_QCM6490_RPMH_WAIT`, to `"1"`, the machine's defaults `"0"`, for the
machine alone and the only patches touching their files; 0018's `ufshcd.c`
changes the collection's, 0019's the 6T's 0008's, both on 6.18.54's
files; the UFS core's suspend and resume at 6.18.54 with 0018 on
`sc7280.dtsi`'s UFS OPP table: without it a system suspend of a runtime
active host leaving CX at the host's level, with it at 0 and the resume
setting devfreq's last rate or the highest before the clocks, runtime
suspend as before, a failed drop or set left to the next suspend or
resume; `rpmh.c` at 6.18.54 with 0019 through the sleep test kernel's
cases; given a kario checkout, its pin of the kernel; given a Linux tree at
6.18.54, the excerpts are its lines, both patches apply to its files
exactly, and the UFS core's callers, the platform glue's OPP table, genpd's
handling of a device's level, the OPP core's disabling of a table and
`sc7280.dtsi`'s UFS, GCC and CX nodes are as the harness has them), UFS's
inline crypto engine on the QCM6490 phones (the fragment, the contract's
two options and patches 0020-0022 only where a build sets
`PHONE_QCM6490_ICE = "1"`, the machine's default `"0"`; upstream's two as
backports of their commits at 6.18.54's `ice.c`; without them a TrustZone
lacking the ICE calls leaves UFS deferring for ever, with them UFS without
inline encryption; given a kario checkout, its crypt fragment, its pin of
the kernel and its SKU check reading the contract as before; given a Linux
tree at 6.18.54, the excerpts are its lines, the backports apply exactly,
every consumer takes `-EOPNOTSUPP`, and a refused keyslot fails that I/O
alone), the QCM6490 phones' ramoops region (patch 0023 for the machine
alone, unconditional, after the carriers' tree's other patches and before
every switch's; Kario's, from the blob 0001, 0005 and 0006 leave to the
one it names; `ramoops@a9000000` with the 6T's sizes but ftrace, its
records and console inside Qualcomm's 2 MiB; the tree's reserved memory,
`sc7280.dtsi`'s at 6.18.54 less what the carriers' tree deletes and with
its nodes, overlapping nowhere with the switches off or with
`PHONE_QCM6490_ICE`; given a kario checkout, its pstore fragment and its
pin of the kernel; given a Linux tree at 6.18.54, the excerpt is its
lines, ramoops reads and lays out the region as the test has it, and both
boards' trees built with its dtc have the region overlapping no other),
the card drivers' MI2S bit clocks (`tests/mi2s-clk-test.py`: 0011 in
`linux-sdm845`'s recipe, upstream's commit on the tag's file and in
neither test kernel's again, the driver a module; 0024 for the QCM6490
machine alone, Kario's, on 6.18.54's file, the only patches touching
either driver; `sdm845.c`'s and `sm8250.c`'s back end startup and shutdown
with them, through the ASoC core's order for a start, a start the codec
refuses and a stop, on an ADSP whose clocks are as the last command left
them: every MI2S bit clock off once no stream plays on its port, after any
number of sounds and with a call's sounds overlapping, the other ports as
before, where without the patches the clock stays on from the first sound;
the carriers' tree's loudspeaker on `PRIMARY_MI2S_RX`; given a kario
checkout, its pin of the kernel; given a Linux tree at the tag or at
6.18.54, the excerpts are its lines, the patch takes its file to the blob
it names, and the ASoC core, q6afe, the harness's values and the speaker's
link are as the harness has them),
kario's `scripts/yocto-check.py --layer` on each layer, and kario's
`tools/sku.py check` with these layers. Building an image is kario's
(`make yocto-build`, above).

`phone-qcom-uicc`'s test builds it with libqmi-glib 1.36 or later (the
first with QMI UIM's logical channels); on a host whose libqmi is older or
has no headers, `make test` says it skipped it and `make uicc-check` runs it
in a container with Debian 13's (docker or podman, and the network for its
packages).

81voltd's test (`tests/81voltd-test.py`) checks the recipe's patches
everywhere, and runs 81voltd's `qvd-modem.c` and `qvd-connection.c` at the
recipe's SRCREV, patched, with AddressSanitizer against a fake ModemManager
under `dbus-run-session` (report 019's crash as ModemManager exits, the
bearer deleted, a refused Connect tried again) where libmm-glib has its
headers and the source is at hand (`VOLTD_SRC`, `VOLTD_GIT`, or bitbake's
mirror in kario's DL_DIR). Elsewhere `make test` skips those runs and
`make 81voltd-check` does them in a container with Debian 13's libmm-glib,
the source taken from `VOLTD_GIT` (bitbake's mirror by default);
`VOLTD_OLD=1` runs them on the source without the patches, where they fail.

## Publishing

Like kario: one commit, replacing the remote's (`make publish`, kario's
`scripts/publish.sh`). Then kario pins that commit in
`yocto/kas/phone-fajita.yml`.
