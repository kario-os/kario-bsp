#!/usr/bin/env python3
"""The compile-only check of Kario's ABL (make abl-check; no board).

  abl_check.py [--work DIR] [--kario DIR] [--key avb.pub.pem]
  abl_check.py --built DIR --key avb.pub.pem

Takes from abl-kario's recipe the edk2 tag, its commit and the patches, and
from python2-native's the Python 2 tarball and its sha256; fetches the tag
(CodeLinaro), checks the commit, applies the patches in the recipe's order,
checks that the patched sources request dtbo only where the slot has one,
take a boot image's only device tree without ABL's matching, start charger
mode at every power-on by a charger and count no try of a slot on trial
for it (check_source), and that DrawUI.c without the recipe's define for
sideways panels is ABL's own and with it turns the menus (check_rotation),
and builds in a container (scripts/abl/Dockerfile: kas's
image plus clang and the aarch64 binutils) with the recipe's own
abl-build.sh, kario's
boot/policy from --kario and --key's AVB public key built in (default: a
throwaway key made here), once as is and once with that define (out/ and
out-rotate-cw/). Then it checks what came out: LinuxLoader.efi a
PE32+ image for AArch64 holding the key and Kario's words, abl.elf an ELF,
the turned build's LinuxLoader.efi another than the plain one's.
--built DIR checks a LinuxLoader.efi and abl.elf built elsewhere (bitbake's)
the same way against the key that build took, with no fetch and no build.
DIR holds LinuxLoader.efi and abl.elf, or abl-unsigned.elf as abl-kario
deploys it (abl.elf when both are there), so a build's deploy directory
(tmp/deploy/images/<machine>) is taken as it is.

Environment: ABL_APT_MIRROR, a Debian mirror for the image (the
Dockerfile's APT_MIRROR); http_proxy and https_proxy go to the build;
CONTAINER_ENGINE, docker or podman (default podman where there is one, as
the Makefile chooses; rootless, the build runs as the user's own id).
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

# The sources that decide whether a boot spends a try of a slot on trial
# and whether it is charger mode (kario docs/43 §8.4).
LINUX_LOADER = "QcomModulePkg/Application/LinuxLoader/LinuxLoader.c"
UPDATE_CMDLINE = "QcomModulePkg/Library/BootLib/UpdateCmdLine.c"
PARTITION_TABLE = "QcomModulePkg/Library/BootLib/PartitionTableUpdate.c"
CHARGER_BOOT = re.compile(r"\bKarioChargerBoot\s*\(\s*\)")
IF = re.compile(r"\bif\s*\(")
# Where KarioChargerBoot answers and fastboot says whether a power-on by a
# charger is charger mode (kario docs/28 §10), and devinfo's flag for it.
KARIO_ABL = "QcomModulePkg/Library/BootLib/KarioAbl.c"
FASTBOOT_CMDS = "QcomModulePkg/Library/FastbootLib/FastbootCmds.c"
DEVINFO_CHARGER = re.compile(r"\bIsChargingScreenEnable\b|\bis_charger_screen_enabled\b")
HUNK = re.compile(r"@@ -(\d+)(?:,(\d+))? \+\d+(?:,(\d+))? @@")
# Where ABL draws its menus; on a sideways panel (the recipe's
# ABL_ROTATE_CFLAGS) it lays them out on a landscape canvas it turns onto
# the panel. The boot logo's backup and restore keep the panel's sizes.
DRAW_UI = "QcomModulePkg/Library/BootLib/DrawUI.c"
DIRECTIVE = re.compile(r"\s*#\s*(ifdef|ifndef|if|elif|else|endif)\b\s*(\S*)")
PANEL_SIZED = ("BackUpBootLogoBltBuffer", "RestoreBootLogoBitBuffer")
CANVAS_SIZED = ("GetDisplayMode", "GetMaxRow", "GetMaxFontCount", "SetBltBuffer", "DrawMenu")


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
    rotate = re.findall(r"-D(\w+)", v.get("ABL_ROTATE_CFLAGS", ""))
    return {
        "path": path,
        "url": f"{params.get('protocol', 'https')}://{m.group(1)}",
        "tag": params["tag"],
        "rev": v["SRCREV_abl"],
        "patches": patches,
        "files": [u[len("file://"):] for u in uris if u.startswith("file://")],
        "rotate": rotate[0] if len(rotate) == 1 else None,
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
    right); files maps the sources named above to their text."""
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
    return errs + check_charger(files) + check_charger_power_on(files)


def condition(lines, i):
    """The lines from the closest if at or above line i up to it."""
    start = next((j for j in range(i, -1, -1) if IF.search(lines[j])), i)
    return "\n".join(lines[start:i + 1])


def check_charger(files):
    """The try a slot on trial spends (IsABRetryCountUpdateRequired: none
    in charger mode) and androidboot.mode=charger (PauseAtBootUp) go by
    one answer, KarioChargerBoot, not by asking the PMIC and devinfo each.
    Where PARTITION_TABLE is given (the tree; the patches' hunks do not
    show it), tries are spent only where IsABRetryCountUpdateRequired
    allows."""
    errs = []
    m = re.search(r"IsABRetryCountUpdateRequired\s*\(\s*VOID\s*\)\s*\{(.*?\{)", files.get(LINUX_LOADER, ""), re.S)
    if not m or not CHARGER_BOOT.search(m.group(1)) or re.search(r"TargetPauseForBatteryCharge|IsChargingScreenEnable",
                                                               m.group(1)):
        errs.append(f"{LINUX_LOADER}: IsABRetryCountUpdateRequired does not go by KarioChargerBoot: "
                    "a charger-mode boot may spend a try")
    uc = files.get(UPDATE_CMDLINE, "").splitlines()
    pause = [i for i, line in enumerate(uc) if re.search(r"\bPauseAtBootUp\s*=\s*1\b", line)]
    if not pause:
        errs.append(f"{UPDATE_CMDLINE}: nothing puts androidboot.mode=charger on the command line (PauseAtBootUp)")
    for i in pause:
        cond = condition(uc, i)
        if not CHARGER_BOOT.search(cond) or re.search(r"\bBatteryStatus\b|IsChargingScreenEnable", cond):
            errs.append(f"{UPDATE_CMDLINE}:{i + 1}: androidboot.mode=charger does not go by KarioChargerBoot")
    if PARTITION_TABLE in files:
        pt = files[PARTITION_TABLE].splitlines()
        for i, line in enumerate(pt):
            if re.search(r"\bRetryCount\s*(--|-=)", line) and "IsABRetryCountUpdateRequired" not in condition(pt, i):
                errs.append(f"{PARTITION_TABLE}:{i + 1}: a try spent where IsABRetryCountUpdateRequired does not decide")
    return errs


def check_charger_power_on(files):
    """Every power-on by a charger is charger mode, whatever devinfo's
    charger screen says (FALSE on a fresh devinfo, and Kario's fastboot
    refuses the oem commands that set it), but a rescue boot, which the
    initramfs starts in rescue mode whatever else the command line says;
    fastboot's off-mode-charge and charger-screen-enabled say so."""
    errs = []
    m = re.search(r"^KarioChargerBoot\s*\(\s*VOID\s*\)\s*\{(.*?)^\}", files.get(KARIO_ABL, ""), re.M | re.S)
    if not m:
        errs.append(f"{KARIO_ABL}: no KarioChargerBoot")
    else:
        if DEVINFO_CHARGER.search(m.group(1)):
            errs.append(f"{KARIO_ABL}: KarioChargerBoot asks devinfo's charger screen: a fresh phone never starts "
                        "charger mode")
        if not re.search(r"\bRescue\b|\bKarioIsRescue\s*\(", m.group(1)):
            errs.append(f"{KARIO_ABL}: KarioChargerBoot does not give way to a rescue boot: kario.rescue=1 and "
                        "androidboot.mode=charger both")
    fb = files.get(FASTBOOT_CMDS, "").splitlines()
    for i, line in enumerate(fb):
        if re.search(r"\bAsciiSPrint\s*\(\s*(ChargeScreenEnable|OffModeCharge)\b", line):
            end = next((j for j in range(i, len(fb)) if ";" in fb[j]), len(fb) - 1)
            if DEVINFO_CHARGER.search("\n".join(fb[i:end + 1])):
                errs.append(f"{FASTBOOT_CMDS}:{i + 1}: fastboot's off-mode-charge or charger-screen-enabled "
                            "says devinfo's flag, not what ABL does")
    return errs


def preprocess(lines, define, on):
    """lines with the conditionals on define (#ifdef, #ifndef, their #else
    and #endif) decided, define set (on) or not; other conditionals are
    kept as they are."""
    out, stack = [], []
    for line in lines:
        m = DIRECTIVE.match(line)
        d, name = m.groups() if m else (None, None)
        if d in ("ifdef", "ifndef", "if"):
            ours = d != "if" and name == define
            stack.append([ours, on == (d == "ifdef") if ours else True])
            if ours:
                continue
        elif d in ("elif", "else") and stack and stack[-1][0]:
            stack[-1][1] = not stack[-1][1]
            continue
        elif d == "endif" and stack and stack.pop()[0]:
            continue
        if all(keep for _, keep in stack):
            out.append(line)
    return out


def code_lines(lines):
    """lines without the blank ones (which compile to nothing)."""
    return [line for line in lines if line.strip()]


def definition(lines, name):
    """The index of the line that defines the function name, or None."""
    pattern = re.compile(rf"^(?:[A-Z][A-Z0-9_]*\s+)*{name}\s*\([^;]*$")
    return next((i for i, line in enumerate(lines) if pattern.match(line)), None)


def check_rotation(text, define, original=None):
    """Problems with DrawUI.c's text (an empty list when it is right).
    Without define it is ABL's own (line for line but blank lines where
    original, the tag's, is given), so the T9's and the flip's ABL stay as
    they were; with
    it the layout takes the canvas's size after the boot logo's backup and
    restore, which keep the panel's, and DrawMenu reads the screen into the
    canvas, renders into it (bitmap mode) and puts it back on the panel. A
    function the text does not show (the patches' hunks) is not checked."""
    errs = []
    lines = text.splitlines()
    off, on = preprocess(lines, define, False), preprocess(lines, define, True)
    if any(re.search(rf"\b{define}\b", line) for line in off):
        errs.append(f"{DRAW_UI}: {define} used outside its #ifdef")
    if original is not None and code_lines(off) != code_lines(original.splitlines()):
        errs.append(f"{DRAW_UI}: without {define} it is not ABL's own")
    renamed = [next((i for i, line in enumerate(on) if re.match(rf"#\s*define\s+{n}\s+\w+\s*$", line)), None)
               for n in ("GetResolutionWidth", "GetResolutionHeight")]
    if None in renamed:
        errs.append(f"{DRAW_UI}: with {define} the layout does not take the canvas's size")
        return errs
    for name in PANEL_SIZED + CANVAS_SIZED:
        at = definition(on, name)
        canvas = name in CANVAS_SIZED
        if at is None:
            if original is not None:
                errs.append(f"{DRAW_UI}: no {name}")
        elif (canvas and at < max(renamed)) or (not canvas and at > min(renamed)):
            size = "the canvas's" if canvas else "the panel's"
            errs.append(f"{DRAW_UI}:{at + 1}: with {define} {name} does not take {size} size")
    call = re.search(r"StringToImage\s*\((.*?)\);", "\n".join(on), re.S)
    if not call or "EFI_HII_DIRECT_TO_SCREEN" in call.group(1):
        errs.append(f"{DRAW_UI}: with {define} DrawMenu does not render into the canvas (bitmap mode)")
    for op in ("EfiBltVideoToBltBuffer", "EfiBltBufferToVideo"):
        if sum(op in line for line in on) <= sum(op in line for line in off):
            errs.append(f"{DRAW_UI}: with {define} no {op} of the panel's buffer")
    return errs


def tree_sources(src):
    out = {}
    for name in (VERIFIED_BOOT, BOOT_LINUX, LINUX_LOADER, UPDATE_CMDLINE, PARTITION_TABLE, KARIO_ABL,
                 FASTBOOT_CMDS, DRAW_UI):
        with open(os.path.join(src, name), encoding="utf-8", errors="replace") as f:
            out[name] = f.read()
    return out


def hunks(patch):
    """A patch's hunks in order: (the file, the line its old lines start
    at, its old lines, its new lines)."""
    with open(os.path.join(ABL, "files", patch), encoding="utf-8", errors="replace") as f:
        lines = f.read().splitlines()
    out, path, i = [], None, 0
    while i < len(lines):
        m = HUNK.match(lines[i]) if path else None
        if lines[i].startswith("diff --git "):
            path = lines[i].split(" b/", 1)[1]
        i += 1
        if not m:
            continue
        old_len, new_len = int(m.group(2) or 1), int(m.group(3) or 1)
        old, new = [], []
        while len(old) < old_len or len(new) < new_len:
            if i == len(lines):
                raise CheckError(f"{patch}: a hunk of {path} ends early")
            tag, text = lines[i][:1], lines[i][1:]
            i += 1
            if tag == "\\":
                continue
            if tag in (" ", "", "-"):
                old.append(text)
            if tag in (" ", "", "+"):
                new.append(text)
        out.append((path, int(m.group(1)), old, new))
    return out


def series_sources(patches):
    """Each file as far as the patches show it after them (for checks
    without the tree): the lines their hunks show, each hunk applied over
    the earlier patches' lines, so a line a later patch changes is there
    only as it changed it; an empty line where they show nothing between.
    A file the series creates comes out whole."""
    known = {}
    for p in patches:
        offsets = {}
        for path, start, old, new in hunks(p):
            # A hunk's old lines count in the file before its patch, which
            # the patch's earlier hunks of the file have already changed.
            have = known.setdefault(path, {})
            offset = offsets.get(path, 0)
            first = (start if old else start + 1) + offset
            if any(have.get(first + j, text) != text for j, text in enumerate(old)):
                raise CheckError(f"{p}: the hunk at {path}:{start} does not fit the patches before it")
            shift = len(new) - len(old)
            out = {n: t for n, t in have.items() if n < first}
            out.update((first + j, t) for j, t in enumerate(new))
            out.update((n + shift, t) for n, t in have.items() if n >= first + len(old))
            known[path], offsets[path] = out, offset + shift
    result = {}
    for path, have in known.items():
        text, prev = [], 0
        for n in sorted(have):
            if n != prev + 1:
                text.append("")
            text.append(have[n])
            prev = n
        result[path] = "\n".join(text)
    return result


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


def engine():
    return os.environ.get("CONTAINER_ENGINE") or ("podman" if shutil.which("podman") else "docker")


def image():
    with open(DOCKERFILE, "rb") as f:
        tag = "kario-abl-build:" + hashlib.sha256(f.read()).hexdigest()[:12]
    if subprocess.run([engine(), "image", "inspect", tag], capture_output=True).returncode == 0:
        return tag
    cmd = [engine(), "build", "--cpu-shares", "256", "-t", tag]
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


def build(tag, work, kario, key, py2, out="out", cflags="", epoch=0):
    """Builds into work/out, clang given cflags (ABL_CLANG_FLAGS, as the
    recipe gives it) and __DATE__ and __TIME__ at epoch (SOURCE_DATE_EPOCH,
    as bitbake gives it), so that two builds compare: each in work/build,
    the path GenFw writes into LinuxLoader.efi, moved to work/out after."""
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
rm -rf /work/{out} /work/build
CC=gcc CXX=g++ CLANG_BIN=/usr/bin/ CLANG_PREFIX=aarch64-linux-gnu- PYTHON2=/work/py2/bin/python2 \\
  ABL_PRODUCT=kario-abl-check ABL_CLANG_FLAGS='{cflags}' SOURCE_DATE_EPOCH={int(epoch)} \\
  sh /abl/abl-build.sh build /work/edk2 /work/build
mv /work/build /work/{out}
"""
    # Rootless podman maps the user's id to the container's root: keep-id
    # maps it to itself, so /work stays the user's.
    keep_id = ["--userns=keep-id"] if os.path.basename(engine()) == "podman" else []
    cmd = [engine(), "run", "--rm", "--name", f"kario-abl-check-{os.getpid()}", *keep_id,
           "--cpus", "4", "--cpu-shares", "256", "-u", f"{os.getuid()}:{os.getgid()}",
           "-v", f"{work}:/work", "-v", f"{os.path.join(ABL, 'files')}:/abl:ro",
           "-v", f"{os.path.join(kario, 'boot', 'policy')}:/policy:ro", "-v", f"{key}:/key.pem:ro",
           "--entrypoint", "/bin/sh", tag, "-c", script]
    path = os.path.join(work, "build.log" if out == "out" else f"build-{out}.log")
    with open(path, "w") as log:
        r = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT)
    if r.returncode != 0:
        raise CheckError(f"the build failed (exit {r.returncode}): {path}")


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


def without_stamps(data):
    """A PE32+ image without the time GenFw stamps into it when it makes it
    (the COFF header's and the debug directory's TimeDateStamp) and its
    checksum: two builds of the same code compare equal."""
    if pe_machine(data) is None:
        return data
    b = bytearray(data)

    def u(at, n=4):
        return int.from_bytes(b[at:at + n], "little")

    off = u(0x3C)
    opt, opt_size, sections = off + 24, u(off + 20, 2), u(off + 6, 2)
    b[off + 8:off + 12] = bytes(4)
    if opt_size >= 68:
        b[opt + 64:opt + 68] = bytes(4)
    # The debug directory is the seventh of the optional header's.
    if opt_size >= 112 + 7 * 8 and u(opt + 108) > 6:
        rva, size = u(opt + 160), u(opt + 164)
        for s in range(opt + opt_size, opt + opt_size + 40 * sections, 40):
            va, end = u(s + 12), u(s + 12) + max(u(s + 8), u(s + 16))
            if va <= rva < end:
                at = u(s + 20) + rva - va
                for e in range(at, at + size - 27, 28):
                    b[e + 4:e + 8] = bytes(4)
    return bytes(b)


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
    """LinuxLoader.efi and abl.elf of a build's output directory; without an
    abl.elf, abl-unsigned.elf, the name abl-kario deploys it under."""
    files = []
    for names in (("LinuxLoader.efi",), ("abl.elf", "abl-unsigned.elf")):
        path = next((p for p in (os.path.join(out, n) for n in names) if os.path.exists(p)),
                    os.path.join(out, names[0]))
        with open(path, "rb") as f:
            files.append(f.read())
    return files


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--work", default="/tmp/kario-abl-check")
    ap.add_argument("--kario", default=os.path.join(os.path.dirname(ROOT), "kario"))
    ap.add_argument("--key")
    ap.add_argument("--built", metavar="DIR",
                    help="LinuxLoader.efi and abl.elf, or abl-unsigned.elf as abl-kario deploys it")
    a = ap.parse_args(argv)
    built = []
    try:
        if a.built:
            if not a.key:
                raise CheckError("--built needs --key, the AVB public key that build took")
            blob = key_blob(a.key)
            built.append(("", read_built(a.built)))
        else:
            work = os.path.abspath(a.work)
            os.makedirs(work, exist_ok=True)
            if not os.path.isfile(os.path.join(a.kario, "boot", "policy", "kario_bootpolicy.c")):
                raise CheckError(f"{a.kario}: no kario checkout with boot/policy (--kario)")
            rec, py2 = abl_recipe(), python2_recipe()
            print(f"abl-check: edk2 {rec['tag']} at {rec['rev'][:12]}, {len(rec['patches'])} patches")
            src = fetch(rec, work)
            files = tree_sources(src)
            errs = check_source(files)
            if rec["rotate"]:
                original = run(["git", "-C", src, "show", f"{rec['rev']}:{DRAW_UI}"], capture_output=True, text=True)
                errs += check_rotation(files[DRAW_UI], rec["rotate"], original.stdout)
            if errs:
                raise CheckError("the patched tree:\n  " + "\n  ".join(errs))
            epoch = run(["git", "-C", src, "log", "-1", "--format=%ct", rec["rev"]], capture_output=True, text=True)
            download(py2["url"], py2["sha256"], os.path.join(work, f"Python-{py2['pv']}.tar.xz"))
            key = os.path.abspath(a.key) if a.key else make_key(work)
            blob = key_blob(key)
            tag = image()
            variants = [("out", "")] + ([("out-rotate-cw", f"-D{rec['rotate']}")] if rec["rotate"] else [])
            for out, cflags in variants:
                log = os.path.join(work, "build.log" if out == "out" else f"build-{out}.log")
                print(f"abl-check: building{' with ' + cflags if cflags else ''} in {tag} (log: {log})")
                build(tag, work, os.path.abspath(a.kario), key, py2, out, cflags, int(epoch.stdout))
                built.append((cflags, read_built(os.path.join(work, out))))
        errs = []
        for cflags, (efi, elf) in built:
            errs += [f"{cflags}: {e}" if cflags else e for e in check_output(efi, elf, blob, aosp_test_blob())]
        if len(built) == 2 and without_stamps(built[0][1][0]) == without_stamps(built[1][1][0]):
            errs.append(f"LinuxLoader.efi: the same with {built[1][0]}: the menus are not turned")
    except (CheckError, OSError, KeyError, ValueError, pubkey.KeyError_) as e:
        print(f"abl-check: {e}", file=sys.stderr)
        return 1
    for e in errs:
        print(f"abl-check: {e}", file=sys.stderr)
    if errs:
        return 1
    for cflags, (efi, elf) in built:
        print(f"abl-check: OK{' with ' + cflags if cflags else ''}: LinuxLoader.efi {len(efi)} bytes "
              f"(sha256 {hashlib.sha256(efi).hexdigest()[:16]}), abl.elf {len(elf)} bytes; built only, not run")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
