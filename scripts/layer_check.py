#!/usr/bin/env python3
"""The rules of kario-bsp, a public repository (README.md), checked.

  layer_check.py [<repo>]    print every rule a file breaks; exit 1 if any

- No vendor file in git: no ELF, Mach-O or PE file, no firmware by its
  extension, nothing over 512 KiB; nothing marked confidential.
- No credentials and no presigned URLs.
- No closed part: nothing fetched from the artifact store, no
  LICENSE_FLAGS of a vendor contract (those are a private vendor
  repository's), no GPL-3.0, no AUTOREV.
- What a recipe or append fetches from outside the layer is its public
  source, pinned: git over https at a commit (SRCREV, or SRCREV_<name>
  for name=), or https with its sha256 (SRC_URI[sha256sum], or
  SRC_URI[<name>.sha256sum]).
- Each meta-* layer has a conf/layer.conf naming its collection, its
  dependencies and the Yocto series, at a priority above meta-phone's
  (10): its appends run after meta-phone's.
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAX_SIZE = 512 * 1024
META_PHONE_PRIORITY = 10
MAGICS = {
    b"\x7fELF": "an ELF file",
    b"\xcf\xfa\xed\xfe": "a Mach-O file",
    b"\xce\xfa\xed\xfe": "a Mach-O file",
    b"\xca\xfe\xba\xbe": "a Mach-O file",
    b"MZ": "a PE file",
}
# README.md says what this is, so it names the markers.
CONFIDENTIAL = "material marked confidential"
VENDOR_EXT = (".mbn", ".mdt", ".elf", ".b00", ".b01", ".b02", ".jsn", ".pbn", ".dll", ".so", ".ko", ".bin", ".fw")
SECRETS = [
    (re.compile(r"AKID[0-9A-Za-z]{32}"), "a Tencent Cloud SecretId"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "an AWS access key id"),
    (re.compile(r"(?i)\b(aws_secret_access_key|secret_?key|secretkey)\s*[=:]\s*\S{16,}"), "a secret key"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "a private key"),
    (re.compile(r"(?i)(x-amz-signature|x-amz-credential|q-sign-algorithm|q-signature)="), "a presigned URL"),
    (re.compile(r"(?i)[?&;](user|pswd|password)=[^;&\s\"]+"), "a password in a URL"),
    (re.compile(r"(?i)\b(confidential|under nda|do not distribute)\b"), CONFIDENTIAL),
]
COMMIT = re.compile(r"^[0-9a-f]{40}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
SRC_URI = re.compile(r'^SRC_URI(?::[\w-]+)*\s*(?:\?\?=|\?=|:=|\+=|\.=|=)\s*"([^"]*)"', re.M)


def files(root):
    for d, dirs, names in os.walk(root):
        # A directory with its own .git is another repository's checkout (CI checks kario out at ./kario).
        dirs[:] = sorted(x for x in dirs if x not in (".git", "__pycache__") and not os.path.exists(os.path.join(d, x, ".git")))
        for n in sorted(names):
            p = os.path.join(d, n)
            yield os.path.relpath(p, root), p


def check_files(root):
    errs = []
    for rel, p in files(root):
        if os.path.islink(p):
            continue
        size = os.path.getsize(p)
        if size > MAX_SIZE:
            errs.append(f"{rel}: {size} bytes; nothing over {MAX_SIZE // 1024} KiB belongs here")
        with open(p, "rb") as f:
            data = f.read()
        for magic, what in MAGICS.items():
            if data.startswith(magic):
                errs.append(f"{rel}: {what}; no binaries here (recipes fetch them)")
        if rel.lower().endswith(VENDOR_EXT):
            errs.append(f"{rel}: a vendor file by its name; no binaries here (recipes fetch them)")
        if rel.startswith("scripts/layer_check"):
            continue
        text = data.decode("utf-8", "replace")
        for pat, what in SECRETS:
            if what == CONFIDENTIAL and rel == "README.md":
                continue
            if pat.search(text):
                errs.append(f"{rel}: {what}; it never goes into a public repository")
    return errs


def bb_vars(text):
    """The plain assignments of a recipe: name -> value (continuations joined)."""
    text = re.sub(r"\\\n", " ", text)
    out = {}
    for line in text.splitlines():
        m = re.match(r'^([A-Za-z0-9_\-${}:\[\]/.+]+)\s*(\?\?=|\?=|:=|\+=|=)\s*"(.*)"\s*$', line)
        if m:
            out[m.group(1)] = " ".join(m.group(3).split())
    return out


def check_recipes(root):
    errs = []
    for rel, p in files(root):
        if not rel.endswith((".bb", ".bbappend", ".inc", ".conf")):
            continue
        with open(p, encoding="utf-8") as f:
            text = f.read()
        v = bb_vars(text)
        if "AUTOREV" in text:
            errs.append(f"{rel}: AUTOREV; a build fetches by commit")
        if re.search(r"s3://|KARIO_ARTIFACT_BUCKET", text):
            errs.append(f"{rel}: the artifact store; closed parts are a private vendor repository's")
        if v.get("LICENSE_FLAGS", "").startswith("vendor-"):
            errs.append(f"{rel}: LICENSE_FLAGS {v['LICENSE_FLAGS']}: a vendor contract's parts are a private repository's")
        if "GPL-3.0" in v.get("LICENSE", ""):
            errs.append(f"{rel}: LICENSE {v['LICENSE']}: GPL-3.0 is kario's INCOMPATIBLE_LICENSE")
        if rel.endswith((".bb", ".bbappend")):
            errs += check_fetches(rel, v, text)
    return errs


def check_fetches(rel, v, text):
    """The entries of every SRC_URI assignment not in the layer: the public
    source, pinned (inline Python's entries are left out)."""
    errs = []
    for value in SRC_URI.findall(re.sub(r"\\\n", " ", text)):
        for u in re.sub(r"\$\{@[^}]*\}", " ", value).split():
            if u.startswith("file://"):
                continue
            scheme, where = u.split("://", 1)[0], u.split(";")[0]
            params = dict(p.split("=", 1) for p in u.split(";")[1:] if "=" in p)
            name = params.get("name")
            if scheme == "git":
                var = f"SRCREV_{name}" if name else "SRCREV"
                if params.get("protocol") != "https":
                    errs.append(f"{rel}: {where}: git over https (protocol=https)")
                if not COMMIT.match(v.get(var, "")):
                    errs.append(f"{rel}: {where}: no pinned commit in {var}")
            elif scheme == "https":
                flag = f"SRC_URI[{name}.sha256sum]" if name else "SRC_URI[sha256sum]"
                if not SHA256.match(v.get(flag, "")):
                    errs.append(f"{rel}: {where}: {flag} missing; bitbake would take any file")
            else:
                errs.append(f"{rel}: {where}: a recipe here fetches its public source over https (git or https)")
    return errs


def check_layers(root):
    errs = []
    layers = [d for d in sorted(os.listdir(root)) if d.startswith("meta-") and os.path.isdir(os.path.join(root, d))]
    if not layers:
        errs.append("no meta-* layer")
    for d in layers:
        conf = os.path.join(root, d, "conf", "layer.conf")
        if not os.path.isfile(conf):
            errs.append(f"{d}: no conf/layer.conf")
            continue
        with open(conf, encoding="utf-8") as f:
            text = f.read()
        m = re.search(r'^BBFILE_COLLECTIONS \+= "([\w-]+)"', text, re.M)
        if not m:
            errs.append(f"{d}/conf/layer.conf: no BBFILE_COLLECTIONS += \"<name>\"")
            continue
        name = m.group(1)
        for need in ("BBFILE_PATTERN", "LAYERDEPENDS", "LAYERSERIES_COMPAT"):
            if not re.search(rf"^{need}_{re.escape(name)} = ", text, re.M):
                errs.append(f"{d}/conf/layer.conf: {need}_{name} missing")
        p = re.search(rf'^BBFILE_PRIORITY_{re.escape(name)} = "(\d+)"', text, re.M)
        if not p or int(p.group(1)) <= META_PHONE_PRIORITY:
            errs.append(f"{d}/conf/layer.conf: BBFILE_PRIORITY_{name} must be above meta-phone's ({META_PHONE_PRIORITY})")
    return errs


def check(root):
    return check_files(root) + check_layers(root) + check_recipes(root)


def main(argv):
    root = argv[0] if argv else ROOT
    errs = check(root)
    for e in errs:
        print(e, file=sys.stderr)
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
