SUMMARY = "Python 2.7 for the build host, only for edk2's BaseTools (abl-kario)"
DESCRIPTION = "The edk2 tree Qualcomm's ABL is built from has BaseTools written for \
Python 2 (67 of its 251 Python files do not parse as Python 3). Built for the build \
host only, never for a phone, and installed as python2 alone, so no other recipe \
finds a python that is not Python 3."
HOMEPAGE = "https://www.python.org/"
LICENSE = "PSF-2.0"
LIC_FILES_CHKSUM = "file://LICENSE;md5=203a6dbc802ee896020a47161e759642"

SRC_URI = "https://www.python.org/ftp/python/${PV}/Python-${PV}.tar.xz"
SRC_URI[sha256sum] = "b62c0e7937551d0cc02b8fd5cb0f544f9405bafc9a54d3808ed4594812edef43"
S = "${UNPACKDIR}/Python-${PV}"

# BaseTools keeps its metadata in sqlite3.
DEPENDS = "sqlite3-native zlib-native"

inherit native

# gnu11: the 2.7 sources predate C23, today's compilers' default. setup.py
# finds sqlite3 by -I and -L only.
do_configure () {
    cd ${B}
    ${S}/configure --prefix=${prefix} --without-ensurepip \
        CC="${BUILD_CC}" CFLAGS="-std=gnu11 -O2" \
        CPPFLAGS="-I${STAGING_INCDIR_NATIVE}" LDFLAGS="${BUILD_LDFLAGS}"
}

do_compile () {
    oe_runmake -C ${B}
}

do_install () {
    oe_runmake -C ${B} install DESTDIR=${D}
    for f in python python-config 2to3 pydoc idle smtpd.py; do
        rm -f ${D}${bindir}/$f
    done
}

B = "${WORKDIR}/build"
EXCLUDE_FROM_WORLD = "1"
