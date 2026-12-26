# kario-bsp's checks (README.md). KARIO is a kario checkout: its
# scripts/yocto-check.py checks each layer as it builds on meta-phone, and
# its tools/sku.py checks the boards' machines in these layers.
KARIO ?= ../kario
KARIODIR = $(abspath $(KARIO))
LAYERS = meta-kario-qcom meta-kario-sdm845 meta-kario-qcm6490
empty :=
space := $(empty) $(empty)

CONTAINER_ENGINE ?= $(if $(shell command -v podman 2>/dev/null),podman,docker)

.PHONY: test abl-check uicc-check 81voltd-check publish

test:
	@test -f $(KARIODIR)/tools/sku.py || { echo "make test: no kario checkout at $(KARIODIR) (KARIO=<checkout>)" >&2; exit 1; }
	python3 scripts/layer_check.py
	python3 scripts/layer_check_test.py
	python3 scripts/abl_check_test.py
	python3 tests/abslot-test.py
	python3 tests/rauc-abl-test.py $(KARIODIR)
	python3 tests/btaddr-test.py
	python3 tests/pdc-select-test.py
	python3 tests/uim-select-test.py
	python3 tests/ims-status-test.py
	python3 tests/sim-phonebook-test.py
	python3 tests/uicc-test.py
	python3 tests/81voltd-test.py
	python3 tests/q6voice-test.py
	python3 tests/ath10k-vht-test.py
	python3 tests/dload-test.py
	python3 tests/ucm-speaker-test.py
	python3 tests/nfc-test.py $(KARIODIR)
	python3 tests/camera-test.py $(KARIODIR)
	python3 tests/lockup-test.py $(KARIODIR)
	python3 tests/usb-console-test.py $(KARIODIR)
	python3 tests/hardening-test.py $(KARIODIR)
	python3 tests/gnss-test.py
	python3 tests/gnss-stack-test.py $(KARIODIR)
	python3 tests/wifi-diag-test.py
	python3 tests/smp2p-test.py
	python3 tests/alc-vote-test.py
	python3 tests/ufs-lane-clk-test.py $(KARIODIR)
	python3 tests/mi2s-clk-test.py $(KARIODIR)
	python3 tests/slim-chan-test.py
	python3 tests/rpmh-timeout-test.py $(KARIODIR)
	python3 tests/spmi-pdc-test.py
	python3 tests/pon-reason-test.py $(KARIODIR)
	python3 tests/oom-test.py
	python3 tests/rmtfs-test.py $(KARIODIR)
	python3 tests/tune-test.py $(KARIODIR)
	python3 tests/qcm6490-machine-test.py $(KARIODIR)
	python3 tests/qcm6490-ucm-test.py $(KARIODIR)
	python3 tests/qtee-test.py $(KARIODIR)
	python3 tests/qcm6490-carrier-dt-test.py $(KARIODIR)
	python3 tests/qcm6490-q6voice-test.py $(KARIODIR)
	python3 tests/qcm6490-nfc-test.py $(KARIODIR)
	python3 tests/qcm6490-gunyah-wdt-test.py $(KARIODIR)
	python3 tests/qcm6490-outer-fbdev-test.py $(KARIODIR)
	python3 tests/qcm6490-console-rotate-test.py $(KARIODIR)
	python3 tests/qcm6490-abl-rotate-test.py $(KARIODIR)
	python3 tests/qcm6490-abl-menus-test.py $(KARIODIR)
	python3 tests/qcm6490-gpi-dma-test.py $(KARIODIR)
	python3 tests/glink-wake-test.py $(KARIODIR)
	python3 tests/charger-wake-test.py $(KARIODIR)
	python3 tests/lpass-pm-test.py $(KARIODIR)
	python3 tests/ufs-opp-test.py $(KARIODIR)
	python3 tests/qcom-ice-test.py $(KARIODIR)
	python3 tests/qcm6490-ramoops-test.py $(KARIODIR)
	for l in $(LAYERS); do python3 $(KARIODIR)/scripts/yocto-check.py --layer $$l $(KARIODIR) || exit 1; done
	KARIO_BSP_LAYERS=$(subst $(space),:,$(addprefix $(CURDIR)/,$(LAYERS))) python3 $(KARIODIR)/tools/sku.py check

# abl-kario built in a container, not run (docker or podman and the network: CodeLinaro,
# python.org, Debian), as is and with its menus turned for a sideways panel
# (patch 0011's define): kario's boot/policy from KARIO, AVB_PUBKEY the key to
# build in (default a throwaway one), WORK the work directory, ABL_APT_MIRROR
# a Debian mirror for the image.
abl-check:
	CONTAINER_ENGINE=$(CONTAINER_ENGINE) python3 scripts/abl_check.py --kario $(KARIODIR) $(if $(AVB_PUBKEY),--key $(AVB_PUBKEY)) $(if $(WORK),--work $(WORK))

# tests/uicc-test.py where the host's libqmi-glib is older than 1.36 or has
# no headers (make test then skips it): in a container with Debian 13's
# (docker or podman, and the network for its packages).
uicc-check:
	$(CONTAINER_ENGINE) build -q --build-arg http_proxy --build-arg https_proxy -t localhost/kario-bsp-uicc -f tests/uicc/Containerfile tests/uicc >/dev/null
	$(CONTAINER_ENGINE) run --rm -v $(CURDIR):/src:ro,Z localhost/kario-bsp-uicc python3 /src/tests/uicc-test.py

# tests/81voltd-test.py's runs of 81voltd's connections against a fake
# ModemManager where the host has no libmm-glib headers (make test then
# skips them): in a container with Debian 13's, on the recipe's SRCREV
# from VOLTD_GIT (a clone, or bitbake's mirror of it: kario's DL_DIR by
# default). VOLTD_OLD=1 runs them on the source without the patches.
VOLTD_RECIPE = $(firstword $(wildcard meta-kario-qcom/recipes-bsp/81voltd/81voltd_*.bb))
VOLTD_GIT ?= $(HOME)/yocto/cache/downloads/git2/gitlab.nura.eco.modem.81voltd.git
81voltd-check:
	$(CONTAINER_ENGINE) build -q --build-arg http_proxy --build-arg https_proxy -t localhost/kario-bsp-81voltd -f tests/81voltd/Containerfile tests/81voltd >/dev/null
	d=$$(mktemp -d) && trap 'rm -rf "$$d"' EXIT && \
	git -C $(VOLTD_GIT) archive $$(sed -n 's/^SRCREV = "\(.*\)"/\1/p' $(VOLTD_RECIPE)) | tar -x -C "$$d" && \
	$(CONTAINER_ENGINE) run --rm -e VOLTD_OLD -e VOLTD_SRC=/voltd -v $(CURDIR):/src:ro,Z -v "$$d":/voltd:ro,Z localhost/kario-bsp-81voltd python3 /src/tests/81voltd-test.py

# This repository as its one commit, pushed over the remote's (kario's
# scripts/publish.sh); kario then pins it in yocto/kas/phone-fajita.yml.
publish:
	sh $(KARIODIR)/scripts/publish.sh "kario-bsp: Kario's public BSP layers (Qualcomm glue, OnePlus 6T, QCM6490's ABL)"
