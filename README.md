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
| `meta-kario-qcom` | `kario-qcom` | What any Qualcomm board on the mainline kernel reuses: `phone-qcom` (the SIM's provisioning session, the modem's carrier configuration and IMS registration, the modem's GNSS engine, the Bluetooth address, the A/B boot slot and RAUC's `rauc-abl`, the sound card's routing, charger mode's blacklist), `81voltd` (IMS's data service), `q6voiced` (the call's audio path) | `core`, kario's `phone`, meta-qcom's `qcom` |
| `meta-kario-sdm845` | `kario-sdm845` | The OnePlus 6T (SDM845): the machine `oneplus-fajita`, its kernel `linux-sdm845` and the fragment `phone-fajita.cfg`, `firmware-oneplus-sdm845`, `alsa-ucm-conf-sdm845`, libcamera's append for the 6T's cameras (Nura's patches and tuning files), the 6T's part of `base-files` (`/init`, the root's fstab line) | `core`, `phone`, `kario-qcom` |

Both have `BBFILE_PRIORITY` 15, above `meta-phone`'s 10: their bbappends
apply after its (`base-files`: meta-phone deletes the `/dev/root` line,
then the 6T's append adds its own).

The files were kario's `yocto/meta-phone/` until 2026-11-27, at the same
paths within each layer, and the tests in `tests/` were kario's
(`yocto/*-test.py`, the `rauc-abl` part of `tools/slots_test.py`):
kario's `docs/24-sku-framework.md` §8.7.6 lists them.

A new Qualcomm board gets a layer of its own beside `meta-kario-sdm845`
and reuses `meta-kario-qcom`; another vendor's SoC gets its own pair. A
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

## What belongs here

- Recipes, machine configurations, bbappends, kernel configuration
  fragments, systemd units and their drop-ins, the small programs and
  scripts Kario writes as a BSP's glue (`phone-abslot`, `pdc-select`, ...)
  and their tests (`tests/`).
- Recipes that fetch a part from its public source at a fixed commit or
  checksum (`SRC_URI` with `SRCREV` or `SRC_URI[sha256sum]`): upstream
  programs, the kernel, and firmware the recipe fetches at build time
  (`firmware-oneplus-sdm845`).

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
BSD-3-Clause, its `LICENSE`), and the libcamera append's tuning files
(Nura's, CC0-1.0, as their SPDX line says). Patches to a component are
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

## Test

```bash
make test             # KARIO=../kario: a kario checkout beside this one
```

`make test` runs the repository's rules (`scripts/layer_check.py` and its
tests), the glue's tests against fakes (`tests/`: `phone-abslot` on GPT disk
images, `rauc-abl` with a model of ABL, `phone-btaddr` against a fake kernel,
`pdc-select`, `ims-status`, `sim-phonebook`, `gnss-setup` and `gnss-inject-position` against a simulated `qmicli`), the kernel's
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
has them as modules), kario's `scripts/yocto-check.py --layer` on each layer, and kario's
`tools/sku.py check` with these layers. Building an image is kario's
(`make yocto-build`, above).

## Publishing

Like kario: one commit, replacing the remote's (`make publish`, kario's
`scripts/publish.sh`). Then kario pins that commit in
`yocto/kas/phone-fajita.yml`.
