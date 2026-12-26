#!/bin/sh
# Kario's ABL (LinuxLoader.efi, and abl.elf, the firmware volume XBL loads
# from abl_a/b) from CodeLinaro's edk2 tree with Kario's patches applied.
# The recipe's do_configure and do_compile run it, and so does the
# compile-only check (make abl-check), so both build the same way.
#
#   abl-build.sh prepare <edk2> <policy> <avb.pub.pem>
#       copies kario's rules module (<policy>: kario's boot/policy) into
#       KarioBootPolicyLib and writes OEMPublicKey.h from the build's
#       AVB public key
#   abl-build.sh build <edk2> <out>
#       builds; <out> gets LinuxLoader.efi and abl.elf
#
# build takes from the environment: CLANG_BIN (the directory of clang,
# with a trailing /), CLANG_PREFIX (the aarch64 binutils' prefix, e.g.
# aarch64-linux-gnu-), PYTHON2 (a Python 2.7 for BaseTools, which is
# older than Python 3), ABL_PRODUCT (fastboot's product, the bootloader's
# version prefix), and CC/CXX/AR for BaseTools' host tools.
#
# SPDX-License-Identifier: BSD-3-Clause
set -eu

here=$(cd "$(dirname "$0")" && pwd)

NEWER_CLANG_WARNINGS="-Wno-error=deprecated-non-prototype"

die() {
	echo "abl-build.sh: $*" >&2
	exit 1
}

prepare() {
	edk2=$1 policy=$2 key=$3
	lib=$edk2/QcomModulePkg/Library/KarioBootPolicyLib
	[ -f "$lib/KarioBootPolicyLib.inf" ] || die "$edk2: Kario's patches are not applied (no KarioBootPolicyLib)"
	for f in kario_bootpolicy.c kario_bootpolicy.h LICENSE; do
		[ -f "$policy/$f" ] || die "$policy: no $f (kario's boot/policy)"
	done
	cp "$policy/kario_bootpolicy.c" "$policy/kario_bootpolicy.h" "$lib/"
	cp "$policy/LICENSE" "$lib/LICENSE.kario-bootpolicy"
	[ -f "$key" ] || die "$key: no AVB public key (PHONE_OTA_KEYS' avb.pub.pem)"
	python3 "$here/abl-pubkey.py" "$key" "$edk2/QcomModulePkg/Library/avb/OEMPublicKey.h"
}

build() {
	edk2=$(cd "$1" && pwd)
	mkdir -p "$2"
	out=$(cd "$2" && pwd)
	: "${CLANG_BIN:?the directory of clang, with a trailing /}"
	: "${CLANG_PREFIX:?the aarch64 binutils prefix}"
	: "${PYTHON2:?a Python 2.7 for edk2 BaseTools}"
	[ -x "${CLANG_BIN}clang" ] || die "${CLANG_BIN}clang: not found"
	"$PYTHON2" -c 'import sys, sqlite3; sys.exit(sys.version_info[0] != 2)' ||
		die "$PYTHON2: not a Python 2 with sqlite3 (BaseTools needs both)"

	# BaseTools and the makefile call "python": Python 2 under that name.
	bin=$out/host-bin
	mkdir -p "$bin"
	ln -sf "$(command -v "$PYTHON2")" "$bin/python"
	ln -sf "$(command -v "$PYTHON2")" "$bin/python2"

	# BaseTools' host programs are C and C++ of their time: today's
	# compilers keep their own -Werror and GCC 14's new errors as
	# warnings, and take the C++ in the language it was written in.
	cat >"$bin/host-cc" <<-EOF
		#!/bin/sh
		exec ${CC:-gcc} "\$@" -Wno-error -fpermissive
	EOF
	cat >"$bin/host-cxx" <<-EOF
		#!/bin/sh
		exec ${CXX:-g++} "\$@" -Wno-error -fpermissive -std=gnu++98
	EOF
	chmod +x "$bin/host-cc" "$bin/host-cxx"

	# The tree is written for the clang of its Android release; what newer
	# clangs added to -Wall stays a warning in it (ABL_CLANG_FLAGS adds
	# more, e.g. -Wno-error to list what yet another clang warns about).
	cat >"$bin/clang" <<-EOF
		#!/bin/sh
		exec ${CLANG_BIN}clang "\$@" $NEWER_CLANG_WARNINGS ${ABL_CLANG_FLAGS:-}
	EOF
	chmod +x "$bin/clang"

	# The makefile puts abl.elf two levels above BOOTLOADER_OUT.
	obj=$out/obj/abl/out
	mkdir -p "$obj"
	(
		cd "$edk2"
		PATH=$bin:$PATH
		CC=$bin/host-cc
		CXX=$bin/host-cxx
		export PATH CC CXX
		unset WORKSPACE EDK_TOOLS_PATH CONF_PATH
		make -f makefile all \
			BOOTLOADER_OUT="$obj" \
			CLANG_BIN="$bin/" \
			CLANG_PREFIX="$CLANG_PREFIX" \
			PREBUILT_PYTHON_PATH="$bin/python" \
			TARGET_ARCHITECTURE=AARCH64 \
			BOARD_BOOTLOADER_PRODUCT_NAME="${ABL_PRODUCT:-Kario}" \
			VERIFIED_BOOT=0 \
			VERIFIED_BOOT_2=1 \
			VERIFIED_BOOT_LE=0 \
			USER_BUILD_VARIANT=1 \
			BUILD_SYSTEM_ROOT_IMAGE=0 \
			DYNAMIC_PARTITION_SUPPORT=1 \
			VIRTUAL_AB_OTA=0 \
			BUILD_USES_RECOVERY_AS_BOOT=0 \
			AB_RETRYCOUNT_DISABLE=0 \
			TARGET_BOARD_TYPE_AUTO=0 \
			DISABLE_PARALLEL_DOWNLOAD_FLASH=0 \
			ABL_SAFESTACK=true \
			SAFESTACK_SUPPORTED_CLANG_VERSION=6.0
	)
	efi=$(find "$obj/Build" -path '*/AARCH64/LinuxLoader.efi' | head -n 1)
	[ -n "$efi" ] || die "no LinuxLoader.efi under $obj/Build"
	cp "$efi" "$out/LinuxLoader.efi"
	[ -f "$out/obj/abl.elf" ] || die "no abl.elf"
	cp "$out/obj/abl.elf" "$out/abl.elf"
}

case "${1:-}" in
prepare)
	[ $# -eq 4 ] || die "usage: abl-build.sh prepare <edk2> <policy> <avb.pub.pem>"
	prepare "$2" "$3" "$4"
	;;
build)
	[ $# -eq 3 ] || die "usage: abl-build.sh build <edk2> <out>"
	build "$2" "$3"
	;;
*)
	die "usage: abl-build.sh prepare|build ..."
	;;
esac
