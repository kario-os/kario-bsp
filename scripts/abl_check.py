#!/usr/bin/env python3
"""The compile-only check of Kario's ABL (make abl-check; no board).

  abl_check.py [--work DIR] [--kario DIR] [--key avb.pub.pem]
  abl_check.py --built DIR --key avb.pub.pem

Takes from abl-kario's recipe the edk2 tag, its commit and the patches, and
from python2-native's the Python 2 tarball and its sha256; fetches the tag
(CodeLinaro), checks the commit, applies the patches in the recipe's order,
checks that the patched sources request dtbo only where the slot has one
and take a boot image's only device tree without ABL's matching
(check_source), and builds in a container (scripts/abl/Dockerfile: kas's
image plus clang and the aarch64 binutils) with the recipe's own
abl-build.sh, kario's
boot/policy from --kario and --key's AVB public key built in (default: a
throwaway key made here). Then it checks what came out: LinuxLoader.efi a
PE32+ image for AArch64 holding the key and Kario's words, abl.elf an ELF.
--built checks a LinuxLoader.efi and abl.elf built elsewhere (bitbake's) the
same way against the key that build took, with no fetch and no build.

Environment: ABL_APT_MIRROR, a Debian mirror for the image (the
Dockerfile's APT_MIRROR); http_proxy and https_proxy go to the build.
SPDX-License-Identifier: BSD-3-Clause
"""
import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LAYER = os.path.join(ROOT, "meta-kario-qcm6490")
ABL = os.path.join(LAYER, "recipes-bsp", "abl")
PY2 = os.path.join(LAYER, "recipes-devtools", "python2")
DOCKERFILE = os.path.join(ROOT, "scripts", "abl", "Dockerfile")
sys.path.insert(0, os.path.join(ABL, "files"))
# No __pycache__ in the layer's files/, which the recipe fetches from.
sys.dont_write_bytecode = True
pubkey = __import__("abl-pubkey")

# What Kario's patches put into LinuxLoader.efi, checked for in the output.
WORDS = [b"kario.factory=1", b"kario.rescue=1", b"oem kario-ship", b"kario-shipped",
         b"androidboot.verifiedbootstate="]

# The sources that decide whether ABL boots the partition table kario
# docs/43 §8.8.3 designs: no dtbo, one device tree without Qualcomm's ids.
VERIFIED_BOOT = "QcomModulePkg/Library/avb/VerifiedBoot.c"
BOOT_LINUX = "QcomModulePkg/Library/BootLib/BootLinux.c"
DTBO_REQUEST = re.compile(r"AddRequestedPartition\s*\(\s*RequestedPartitionAll\s*,\s*IMG_DTBO\s*\)")


class CheckError(Exception):
    pass


def recipe_vars(path):
    """A recipe's plain assignments, continuations joined, ${X} of its own
    variables expanded."""
    with open(path, encoding="utf-8") as f:
        text = re.sub(r"\\\n", " ", f.read())
    out = {}
    for line in text.splitlines():
        m = re.match(r'^([A-Za-z0-9_\[\]:-]+)\s*(\?\?=|\?=|=)\s*"(.*)"\s*$', line)
        if m and m.group(1) not in out:
            out[m.group(1)] = " ".join(m.group(3).split())
    for k, v in out.items():
        out[k] = re.sub(r"\$\{([A-Za-z0-9_]+)\}", lambda m: out.get(m.group(1), m.group(0)), v)
    return out


def one(pattern, directory):
    names = [n for n in sorted(os.listdir(directory)) if re.fullmatch(pattern, n)]
    if len(names) != 1:
        raise CheckError(f"{directory}: {len(names)} files match {pattern}")
    return os.path.join(directory, names[0])


def abl_recipe():
    path = one(r"abl-kario_.*\.bb", ABL)
    v = recipe_vars(path)
    uris = v["SRC_URI"].split()
    git = uris[0]
    m = re.match(r"git://([^;]+);(.*)$", git)
    if not m:
        raise CheckError(f"{path}: the first SRC_URI is not edk2's git")
    params = dict(p.split("=", 1) for p in m.group(2).split(";") if "=" in p)
    patches = [u[len("file://"):] for u in uris if u.startswith("file://") and u.endswith(".patch")]
    return {
        "path": path,
        "url": f"{params.get('protocol', 'https')}://{m.group(1)}",
        "tag": params["tag"],
        "rev": v["SRCREV_abl"],
        "patches": patches,
        "files": [u[len("file://"):] for u in uris if u.startswith("file://")],
    }


def python2_recipe():
    path = one(r"python2-native_.*\.bb", PY2)
    pv = re.search(r"_([0-9.]+)\.bb$", path).group(1)
    v = recipe_vars(path)
    url = v["SRC_URI"].split()[0].replace("${PV}", pv)
    return {"url": url, "sha256": v["SRC_URI[sha256sum]"], "pv": pv}


def run(cmd, **kw):
    r = subprocess.run(cmd, **kw)
    if r.returncode != 0:
        raise CheckError(f"{' '.join(cmd)}: exit {r.returncode}")
    return r


def fetch(rec, work):
    src = os.path.join(work, "edk2")
    if not os.path.isdir(os.path.join(src, ".git")):
        run(["git", "init", "-q", src])
        run(["git", "-C", src, "remote", "add", "origin", rec["url"]])
    head = subprocess.run(["git", "-C", src, "rev-parse", "-q", "--verify", rec["rev"] + "^{commit}"],
                          capture_output=True, text=True)
    if head.returncode != 0:
        ref = f"refs/tags/{rec['tag']}"
        run(["git", "-C", src, "fetch", "-q", "--depth", "1", "origin", f"+{ref}:{ref}"])
    tag = subprocess.run(["git", "-C", src, "rev-parse", f"refs/tags/{rec['tag']}^{{commit}}"],
                         capture_output=True, text=True).stdout.strip()
    if tag != rec["rev"]:
        raise CheckError(f"tag {rec['tag']} is {tag or 'missing'}, the recipe pins {rec['rev']}")
    run(["git", "-C", src, "checkout", "-q", "-f", "--detach", rec["rev"]])
    run(["git", "-C", src, "clean", "-q", "-fdx"])
    for p in rec["patches"]:
        run(["git", "-C", src, "apply", "--whitespace=nowarn", os.path.join(ABL, "files", p)])
    return src


def check_source(files):
    """Problems with the patched sources (an empty list when they are
    right); files maps VERIFIED_BOOT and BOOT_LINUX to their text."""
    errs = []
    vb = files.get(VERIFIED_BOOT, "").splitlines()
    guarded = 0
    for i, line in enumerate(vb):
        if not DTBO_REQUEST.search(line):
            continue
        opener = next((l for l in reversed(vb[:i]) if l.rstrip().endswith("{")), "")
        if "KarioSlotHasDtbo" in opener:
            guarded += 1
        else:
            errs.append(f"{VERIFIED_BOOT}:{i + 1}: dtbo requested where the slot may have none")
    if not guarded:
        errs.append(f"{VERIFIED_BOOT}: no dtbo request under KarioSlotHasDtbo")
    text = "\n".join(vb)
    if (not re.search(r'KarioVbmetaDescribes\s*\(\s*SlotData\s*,\s*"dtbo"\s*\)', text)
            or not re.search(r"NumLoadedImages\s*<\s*NumRequiredPartition\b", text)
            or re.search(r"NumLoadedImages\s*<\s*NumRequestedPartition\b", text)):
        errs.append(f"{VERIFIED_BOOT}: a dtbo the vbmeta does not describe still stops the boot")
    bl = files.get(BOOT_LINUX, "")
    only = re.search(r"OnlyDtb\s*=\s*KarioOnlyDtb\s*\(", bl)
    matching = [m.start() for m in re.finditer(r"\b(DeviceTreeAppended|GetSocDtb)\s*\(", bl)]
    if (not only or any(m < only.start() for m in matching)
            or not re.search(r"OnlyDtb\s*\?\s*OnlyDtb\s*:\s*GetSocDtb\s*\(", bl)):
        errs.append(f"{BOOT_LINUX}: a boot image's only device tree still goes through ABL's matching")
    return errs


def tree_sources(src):
    out = {}
    for name in (VERIFIED_BOOT, BOOT_LINUX):
        with open(os.path.join(src, name), encoding="utf-8", errors="replace") as f:
            out[name] = f.read()
    return out


def series_sources(patches):
    """Each file as far as the patches show it after them: their hunks'
    context and added lines, in order (for checks without the tree)."""
    out = {}
    for p in patches:
        path, hunk = None, False
        with open(os.path.join(ABL, "files", p), encoding="utf-8", errors="replace") as f:
            for line in f.read().splitlines():
                if line.startswith("diff --git "):
                    path, hunk = line.split(" b/", 1)[1], False
                elif line.startswith("@@") and path:
                    hunk = True
                    out.setdefault(path, []).append("")
                elif hunk and line[:1] in (" ", "+"):
                    out[path].append(line[1:])
    return {k: "\n".join(v) for k, v in out.items()}


def download(url, sha, dest):
    if os.path.isfile(dest) and sha256_file(dest) == sha:
        return
    tmp = dest + ".part"
    with urllib.request.urlopen(url, timeout=120) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f)
    if sha256_file(tmp) != sha:
        raise CheckError(f"{url}: sha256 {sha256_file(tmp)}, the recipe pins {sha}")
    os.replace(tmp, dest)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def image():
    with open(DOCKERFILE, "rb") as f:
        tag = "kario-abl-build:" + hashlib.sha256(f.read()).hexdigest()[:12]
    if subprocess.run(["docker", "image", "inspect", tag], capture_output=True).returncode == 0:
        return tag
    cmd = ["docker", "build", "--cpu-shares", "256", "-t", tag]
    for var in ("http_proxy", "https_proxy", "no_proxy"):
        if os.environ.get(var):
            cmd += ["--build-arg", var]
    if os.environ.get("ABL_APT_MIRROR"):
        cmd += ["--build-arg", "APT_MIRROR=" + os.environ["ABL_APT_MIRROR"]]
    run(cmd + [os.path.dirname(DOCKERFILE)])
    return tag


def make_key(work):
    key = os.path.join(work, "throwaway-avb.pem")
    pub = os.path.join(work, "throwaway-avb.pub.pem")
    if not os.path.isfile(pub):
        run(["openssl", "genrsa", "-out", key, "4096"], capture_output=True)
        run(["openssl", "rsa", "-in", key, "-pubout", "-out", pub], capture_output=True)
        os.remove(key)
    return pub


def build(tag, work, kario, key, py2):
    script = f"""set -eu
if [ ! -x /work/py2/bin/python2 ]; then
  rm -rf /work/py2-src && mkdir -p /work/py2-src && cd /work/py2-src
  tar xJf /work/Python-{py2['pv']}.tar.xz
  mkdir build && cd build
  ../Python-{py2['pv']}/configure --prefix=/work/py2 --without-ensurepip CFLAGS='-std=gnu11 -O2' >/work/py2-configure.log
  make -j4 >/work/py2-make.log 2>&1
  make install >/work/py2-install.log 2>&1
fi
cp /key.pem /work/avb.pub.pem
sh /abl/abl-build.sh prepare /work/edk2 /policy /work/avb.pub.pem
rm -rf /work/out
CC=gcc CXX=g++ CLANG_BIN=/usr/bin/ CLANG_PREFIX=aarch64-linux-gnu- PYTHON2=/work/py2/bin/python2 \\
  ABL_PRODUCT=kario-abl-check sh /abl/abl-build.sh build /work/edk2 /work/out
"""
    cmd = ["docker", "run", "--rm", "--name", f"kario-abl-check-{os.getpid()}",
           "--cpus", "4", "--cpu-shares", "256", "-u", f"{os.getuid()}:{os.getgid()}",
           "-v", f"{work}:/work", "-v", f"{os.path.join(ABL, 'files')}:/abl:ro",
           "-v", f"{os.path.join(kario, 'boot', 'policy')}:/policy:ro", "-v", f"{key}:/key.pem:ro",
           "--entrypoint", "/bin/sh", tag, "-c", script]
    with open(os.path.join(work, "build.log"), "w") as log:
        r = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT)
    if r.returncode != 0:
        raise CheckError(f"the build failed (exit {r.returncode}): {os.path.join(work, 'build.log')}")


def pe_machine(data):
    """The machine of a PE32+ image, or None for anything else."""
    if len(data) < 0x40 or data[:2] != b"MZ":
        return None
    off = int.from_bytes(data[0x3C:0x40], "little")
    if data[off:off + 4] != b"PE\0\0":
        return None
    machine = int.from_bytes(data[off + 4:off + 6], "little")
    magic = int.from_bytes(data[off + 24:off + 26], "little")
    return machine if magic == 0x20B else None


def check_output(efi, elf, key_blob, aosp_blob):
    """Problems with the built files (an empty list when they are right)."""
    errs = []
    if pe_machine(efi) != 0xAA64:
        errs.append("LinuxLoader.efi: not a PE32+ image for AArch64")
    if key_blob not in efi:
        errs.append("LinuxLoader.efi: the AVB public key is not built in")
    if aosp_blob != key_blob and aosp_blob[:64] in efi:
        errs.append("LinuxLoader.efi: still holds ABL's own (AOSP test) key")
    for w in WORDS:
        if w not in efi:
            errs.append(f"LinuxLoader.efi: no {w.decode()} (Kario's patches not built in)")
    if elf[:4] != b"\x7fELF":
        errs.append("abl.elf: not an ELF file")
    return errs


def aosp_test_blob():
    """ABL's OEMPublicKey at the tag (AOSP's test key), from the tree."""
    with open(os.path.join(ROOT, "scripts", "testdata", "aosp-testkey_rsa4096.pub.pem"), encoding="ascii") as f:
        return pubkey.avb_public_key(pubkey.modulus(f.read()))


def key_blob(path):
    with open(path, encoding="ascii") as f:
        return pubkey.avb_public_key(pubkey.modulus(f.read()))


def read_built(out):
    """LinuxLoader.efi and abl.elf of a build's output directory."""
    files = []
    for name in ("LinuxLoader.efi", "abl.elf"):
        with open(os.path.join(out, name), "rb") as f:
            files.append(f.read())
    return files


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--work", default="/tmp/kario-abl-check")
    ap.add_argument("--kario", default=os.path.join(os.path.dirname(ROOT), "kario"))
    ap.add_argument("--key")
    ap.add_argument("--built", metavar="DIR")
    a = ap.parse_args(argv)
    try:
        if a.built:
            if not a.key:
                raise CheckError("--built needs --key, the AVB public key that build took")
            blob = key_blob(a.key)
            efi, elf = read_built(a.built)
        else:
            work = os.path.abspath(a.work)
            os.makedirs(work, exist_ok=True)
            if not os.path.isfile(os.path.join(a.kario, "boot", "policy", "kario_bootpolicy.c")):
                raise CheckError(f"{a.kario}: no kario checkout with boot/policy (--kario)")
            rec, py2 = abl_recipe(), python2_recipe()
            print(f"abl-check: edk2 {rec['tag']} at {rec['rev'][:12]}, {len(rec['patches'])} patches")
            errs = check_source(tree_sources(fetch(rec, work)))
            if errs:
                raise CheckError("the patched tree:\n  " + "\n  ".join(errs))
            download(py2["url"], py2["sha256"], os.path.join(work, f"Python-{py2['pv']}.tar.xz"))
            key = os.path.abspath(a.key) if a.key else make_key(work)
            blob = key_blob(key)
            tag = image()
            print(f"abl-check: building in {tag} (log: {os.path.join(work, 'build.log')})")
            build(tag, work, os.path.abspath(a.kario), key, py2)
            efi, elf = read_built(os.path.join(work, "out"))
        errs = check_output(efi, elf, blob, aosp_test_blob())
    except (CheckError, OSError, KeyError, pubkey.KeyError_) as e:
        print(f"abl-check: {e}", file=sys.stderr)
        return 1
    for e in errs:
        print(f"abl-check: {e}", file=sys.stderr)
    if errs:
        return 1
    print(f"abl-check: OK: LinuxLoader.efi {len(efi)} bytes (sha256 {hashlib.sha256(efi).hexdigest()[:16]}), "
          f"abl.elf {len(elf)} bytes; built only, not run")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
