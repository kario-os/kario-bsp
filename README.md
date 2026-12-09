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
| `meta-kario-qcom` | `kario-qcom` | What any Qualcomm board on the mainline kernel reuses: `phone-qcom` (the SIM's provisioning session, the modem's carrier configuration and IMS registration, the SIM's logical channels for kario's NFC reader `SIM1`, the modem's GNSS engine, the Bluetooth address, the A/B boot slot and RAUC's `rauc-abl`, the sound card's routing, charger mode's blacklist), `81voltd` (IMS's data service), `q6voiced` (the call's audio path) | `core`, kario's `phone`, meta-qcom's `qcom` |
| `meta-kario-sdm845` | `kario-sdm845` | The OnePlus 6T (SDM845): the machine `oneplus-fajita`, its kernel `linux-sdm845` and the fragment `phone-fajita.cfg`, `firmware-oneplus-sdm845`, `alsa-ucm-conf-sdm845`, libcamera's append for the 6T's cameras (Nura's patches and tuning files), the 6T's part of `base-files` (`/init`, the root's fstab line) | `core`, `phone`, `kario-qcom` |
| `meta-kario-qcm6490` | `kario-qcm6490` | What any QCM6490 board reuses: Kario's ABL `abl-kario` and `python2-native`, which only its build uses (below, "The bootloader") | `core`, `phone` |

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
- Working on both at once: a checkout of this repository beside kario's
  (`../kario-bsp`), and in kario `KARIO_BSP=../kario-bsp`, which takes it as
  it is (uncommitted changes too) instead of fetching; builds add
  `KASEXTRA=yocto/kas/local-bsp.yml`:

```bash
make test KARIO_BSP=../kario-bsp
make yocto-build WORK=$HOME/yocto/fajita-work KASFILE=yocto/kas/phone-fajita.yml SKU=oneplus-fajita-t9 \
    KARIO_BSP=../kario-bsp KASEXTRA=yocto/kas/local-bsp.yml
```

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

`make abl-check` is the compile-only check (docker and the network, so not
part of `make test`): it fetches the recipe's tag, checks it is the pinned
commit, applies the patches in the recipe's order, checks the patched
sources (every request of `dtbo` under `KarioSlotHasDtbo`, a `dtbo` the
vbmeta does not describe stops no boot, the only device tree taken before
ABL's matching; on a new ABL tag it names any new place that requests
`dtbo`), builds in a container (`scripts/abl/Dockerfile`: kas's image,
clang and the aarch64 binutils) with kario's `boot/policy` and a key
(`AVB_PUBKEY`, default a throwaway one), and checks the output:
`LinuxLoader.efi` a PE32+ image for AArch64 with the key and Kario's
words in it and not ABL's own AOSP test key, `abl.elf` an ELF.

```bash
make abl-check KARIO=../kario
make abl-check KARIO=../kario AVB_PUBKEY=/path/avb.pub.pem ABL_APT_MIRROR=http://mirrors.aliyun.com/debian
```

The same output check runs on what bitbake built, against the key that
build took, so an ABL the shared sstate built with another build's key is
refused (a product build runs it after `bitbake abl-kario`):

```bash
python3 scripts/abl_check.py --built <dir with LinuxLoader.efi and abl.elf> --key <ota-keys>/avb.pub.pem
```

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
upstream files the tests build or read: `tests/q6voice/q6voice.[ch]` and
`tests/smp2p/smp2p.c` (the kernel's, GPL-2.0) and `tests/alsa-ucm-conf/` (sdm845-mainline's profiles,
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
| `firmware-oneplus-sdm845` | CLOSED: fetched at build time for the owner's own test phone, never in git; an image with it is not to be published |
| `alsa-ucm-conf-sdm845` | BSD-3-Clause (sdm845-mainline's profiles) & Apache-2.0 (Kario's speaker set-up) |
| `libcamera` (kario's recipe, this layer's append) | LGPL-2.1-or-later & GPL-2.0-or-later (libcamera's; the append's patches are under them, its tuning files CC0-1.0) |
| `abl-kario` | BSD-2-Clause & BSD-3-Clause & MIT (edk2's packages; Qualcomm's `QcomModulePkg` and Kario's patches; kario's `boot/policy`) |
| `python2-native` | PSF-2.0 (Python's; built for the build host only, never installed on a phone) |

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
BaseTools; the patched sources' rules on the patches' own hunks; the
output checks of `make abl-check` and of `--built`; `abl-build.sh`'s
refusals), the glue's tests against fakes (`tests/`: `phone-abslot` on GPT disk
images, `rauc-abl` with a model of ABL, `phone-btaddr` against a fake kernel,
`pdc-select`, `ims-status`, `sim-phonebook`, `gnss-setup` and `gnss-inject-position` against a simulated `qmicli`,
`phone-qcom-uicc` against a fake qmi-proxy), the kernel's
`q6voice.c` with `linux-sdm845`'s patches against fake DSP services, the
register its device tree names for the firmware's download mode (the
tag's `sdm845.dtsi` with the patches; given a Linux tree at the tag, its
driver and the 6T's device tree built with its `dtc`), the
6T's Voice Call speaker against a model of `alsaucm` and the card, the
6T's NFC (the kernel's options and modules, kario's board, and
`phone-nfcd` as the 6T runs it: kario's shared unit with the drop-in
kario's `phone-sku` installs for the 6T, out of the private network
namespace but still without IP sockets),
the kernel's `smp2p.c` with the patches against a simulated remote,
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
has them as modules), the 6T's tune (kario's `kryo385`, without the dot
product instructions its processor lacks, and kario's board and image check of
its features), kario's `scripts/yocto-check.py --layer` on each layer, and kario's
`tools/sku.py check` with these layers. Building an image is kario's
(`make yocto-build`, above).

`phone-qcom-uicc`'s test builds it with libqmi-glib 1.36 or later (the
first with QMI UIM's logical channels); on a host whose libqmi is older or
has no headers, `make test` says it skipped it and `make uicc-check` runs it
in a container with Debian 13's (docker or podman, and the network for its
packages).

## Publishing

Like kario: one commit, replacing the remote's (`make publish`, kario's
`scripts/publish.sh`). Then kario pins that commit in
`yocto/kas/phone-fajita.yml`.
