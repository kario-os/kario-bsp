# The build environment of the compile-only check (make abl-check): kas's
# image, which kas-container builds run in, plus what edk2's CLANG35
# toolchain takes from the host. Python 2 for edk2's BaseTools is built
# from source by abl-check.sh the way python2-native's recipe builds it:
# no distribution of this image's age still packages it.
# APT_MIRROR (e.g. http://mirrors.aliyun.com/debian) replaces
# deb.debian.org where that is slow.
FROM ghcr.io/siemens/kas/kas:5.5
ARG APT_MIRROR=
USER root
RUN if [ -n "$APT_MIRROR" ]; then \
      sed -i "s#http://deb.debian.org/debian#$APT_MIRROR#g" /etc/apt/sources.list.d/debian.sources; \
    fi \
 && apt-get update \
 && apt-get install -y --no-install-recommends \
      clang lld llvm binutils-aarch64-linux-gnu uuid-dev libsqlite3-dev zlib1g-dev \
 && rm -rf /var/lib/apt/lists/*
USER builder
