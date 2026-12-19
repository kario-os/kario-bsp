#!/usr/bin/env python3
"""Test that the QCM6490 phones' device tree reserves a region for
ramoops, pstore's RAM backend, without a phone.

kario's phone-pstore.cfg builds PSTORE_RAM and PSTORE_CONSOLE into every
Kario kernel and leaves the region to the board's device tree (the 6T's
is sdm845-oneplus-common.dtsi's ramoops@ac300000). Neither sc7280.dtsi
nor the carriers' tree (0001) reserved one, so ramoops had nothing to
probe on the QCM6490 phones and a panic left nothing for the next boot's
phone-lastboot to read. Kario's 0023 reserves 4 MiB at 0xa9000000 with
the 6T's record, console and pmsg sizes and its ECC, without its ftrace
zone: the first 2 MiB are the region Qualcomm's downstream yupik.dtsi
(its SM7325 and QCM6490 Android BSP's) gives ramoops, and ramoops lays
the panics' records and the console out there, pmsg after them.

tests/qcm6490ramoops/linux-yocto-6.18/sc7280.dtsi is 6.18.54's
sc7280.dtsi's reserved memory. Checked: the recipe (0023 for
kario-qcm6490 alone, unconditional, after the other patches of the
carriers' .dtsi and before every switch's file, once whatever the
switches; no fragment of the layer's building ftrace's pstore); the
patch (Kario's, naming the address's source, the carriers' .dtsi alone,
from the blob 0001, 0005 and 0006 leave to the one it names with neither
offset nor fuzz, 0022 still applying after it); the node (ramoops@a9000000
between the modem's region and TrustZone's, the sizes, the default
mapping); ramoops' layout of it (seven records and the console inside
Qualcomm's 2 MiB, pmsg filling the rest); and the tree's reserved memory
(sc7280.dtsi's less what the .dtsi deletes, the .dtsi's own over it) in
every series the switches give: no two nodes overlap, nothing else lies
between the modem's region and TrustZone's, the region overlaps none of
sc7280.dtsi's own nodes either, and no other patch reserves memory;
without 0023 no node is ramoops'. Given a kario checkout: phone-pstore.cfg
as said, a Kario kernel's and meta-phone's only fragment setting pstore,
and its kernel tree is the excerpt's commit.
Given a Linux tree at 6.18.54: the excerpt is its lines, the 6T's node,
ramoops' properties, mapping and layout as said, neither arm64's
defconfig nor Kconfig's defaults building pmsg or ftrace, and both
boards' trees built with its dtc (built here: flex, bison, cc) in every
series have the region with those properties in reserved memory,
overlapping no other, the rest as without 0023, with no dtc warning they
lacked without it.

    qcm6490-ramoops-test.py [<kario checkout>] [<linux tree>]
"""
import collections
import glob
import hashlib
import itertools
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
EXCERPT = os.path.join(HERE, "qcm6490ramoops", "linux-yocto-6.18", "sc7280.dtsi")
QCM_LAYER = os.path.join(ROOT, "meta-kario-qcm6490")
QCM_MACHINE = os.path.join(QCM_LAYER, "conf", "machine", "kario-qcm6490.conf")
QCM_KERNEL = os.path.join(QCM_LAYER, "recipes-kernel", "linux")
QCM_APPEND = os.path.join(QCM_KERNEL, "linux-yocto_%.bbappend")
PATCH = "0023-arm64-dts-qcom-qcm6490-kario-Reserve-a-ramoops-region.patch"
ICE_PATCH = "0022-arm64-dts-qcom-qcm6490-kario-Enable-the-inline-crypto-engine.patch"
QCOM = "arch/arm64/boot/dts/qcom"
SC7280 = QCOM + "/sc7280.dtsi"
DTSI = QCOM + "/qcm6490-kario.dtsi"
PMICS = [QCOM + "/" + p for p in ("pm7250b.dtsi", "pm7325.dtsi", "pm8350c.dtsi", "pmk8350.dtsi")]
BOARDS = ["qcm6490-kario-ref", "qcm6490-kario-flip"]
DT_FILES = ("arch/arm64/boot/dts/", "include/dt-bindings/")
SIXT_DTSI = QCOM + "/sdm845-oneplus-common.dtsi"
RAM_C = "fs/pstore/ram.c"
RAM_CORE_C = "fs/pstore/ram_core.c"
# The excerpt: these lines of sc7280.dtsi at the commit oe-core's
# linux-yocto_6.18.bb builds qemuarm64 from, at the openembedded-core
# kario's yocto/kas/phone-qemuarm64.yml pins.
QCM_VERSION = "6.18.54"
QCM_RECIPE = "meta/recipes-kernel/linux/linux-yocto_6.18.bb"
QCM_REV = "8372c22a7d24c8fa15b62e13c1b5524a94caf9dc"
EXCERPT_LINES = (94, 193)
NODE = "ramoops@a9000000"
LABEL = "ramoops_mem"
REGION = (0xA9000000, 0x400000)
MODEM = "mpss@8b800000"
TRUSTZONE = "tz-stat@c0000000"
# Qualcomm's: the "qcom: ramoops" node of yupik.dtsi (reg = <0x0
# 0xa9000000 0x0 0x200000>, pmsg-size = <0x200000>, mem-type = <2>) in its
# downstream kernels for SM7325 and QCM6490 (arch/arm64/boot/dts/vendor/qcom/
# in LineageOS's android_kernel_shift_qcm6490, lineage-21, whose QCM6490
# trees, yupik-iot.dtsi and yupikp-iot.dtsi, include it unchanged).
QUALCOMM = (0xA9000000, 0x200000)
# The 6T's ramoops@ac300000; no Kario kernel builds PSTORE_FTRACE, so the
# region has no ftrace zone.
SIXT = {"reg": (0xAC300000, 0x400000), "record-size": 0x40000, "console-size": 0x40000,
        "ftrace-size": 0x40000, "pmsg-size": 0x200000, "ecc-size": 16}
SIZES = {k: v for k, v in SIXT.items() if k not in ("reg", "ftrace-size")}
CC = os.environ.get("CC", "cc")
KARIO = None
LINUX = None


def read(path):
    with open(path) as f:
        return f.read()


def code(text):
    """A recipe's lines without comments, continuations joined."""
    return re.sub(r"\\\n", " ", "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#")))


def patch_text(patch):
    return read(os.path.join(QCM_KERNEL, "files", patch))


def changed(patch):
    return re.findall(r"(?m)^\+\+\+ b/(\S+)$", patch_text(patch))


def subject(patch):
    """The patch's subject, unfolded."""
    m = re.search(r"(?m)^Subject: \[PATCH\] (.*(?:\n .*)*)", patch_text(patch))
    return m.group(1).replace("\n ", " ")


def indexes(patch):
    """The patch's files with their blobs before and after."""
    return re.findall(r"(?m)^diff --git a/(\S+) b/\S+\nindex (\w+)\.\.(\w+) 100644$", patch_text(patch))


def removed(patch):
    return re.findall(r"(?m)^-(?!--)(.*)$", patch_text(patch).split("\n---\n", 1)[1])


def added(patch):
    return re.findall(r"(?m)^\+(?!\+\+)(.*)$", patch_text(patch).split("\n---\n", 1)[1])


def file_diff(patch, path):
    """The patch's diff of path alone."""
    m = re.search(r"(?ms)^diff --git a/%s b/%s\n.*?(?=^diff --git |^-- \n|\Z)" % ((re.escape(path),) * 2),
                  patch_text(patch))
    return m.group(0)


def evaluate(value, **values):
    """A value's ${@...} as bitbake expands it, d.getVar giving values."""
    class Data:
        def getVar(self, name):
            return values.get(name)
    return re.sub(r"\$\{@([^}]*)\}", lambda e: str(eval(e.group(1), {}, {"d": Data()})), value)


def defaults(**values):
    """The machine's weak defaults, values (local.conf's, a kas overlay's)
    over them."""
    have = dict(re.findall(r'(?m)^(\w+) \?\?= "([^"]*)"$', read(QCM_MACHINE)))
    have.update(values)
    return have


def appended(**values):
    """The files the machine's append adds to the kernel, in order."""
    have, out = defaults(**values), []
    for v in re.findall(r'(?m)^SRC_URI:append:kario-qcm6490 = "(.*)"$', code(read(QCM_APPEND))):
        out += re.findall(r"file://(\S+)", evaluate(v, **have))
    return out


def settings():
    """Every setting of the switches the append reads, "0" or "1" each."""
    names = sorted(set(re.findall(r"d\.getVar\('(\w+)'\)", read(QCM_APPEND))))
    for v in itertools.product("01", repeat=len(names)):
        yield dict(zip(names, v))


def series(prefixes):
    """Each distinct series of the machine's patches changing a file under
    one of prefixes that the switches give, in order."""
    out = []
    for values in settings():
        s = [p for p in appended(**values) if p.endswith(".patch") and any(f.startswith(prefixes) for f in changed(p))]
        if s not in out:
            out.append(s)
    return out


def blob(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def file_blob(path):
    with open(path, "rb") as f:
        return blob(f.read())


def function(text, head):
    """The function whose definition starts with head, to its closing brace."""
    start = re.search(r"(?m)^%s[^;{]*\{" % re.escape(head), text).start()
    return text[start:text.index("\n}\n", start) + 3]


def flat(text):
    return re.sub(r"\s+", " ", text)


def kernel_version(tree):
    v = dict(re.findall(r"(?m)^(VERSION|PATCHLEVEL|SUBLEVEL) = (\d+)$", read(os.path.join(tree, "Makefile"))))
    return "%s.%s" % (v["VERSION"], v["PATCHLEVEL"]), v["SUBLEVEL"]


def apply(tree, patch, paths):
    """The patch's diffs of paths applied to tree; patch's output."""
    out = subprocess.run(["patch", "-p1", "--forward", "--fuzz=0", "--no-backup-if-mismatch", "-d", tree],
                         input="".join(file_diff(patch, p) for p in paths), capture_output=True, text=True)
    if out.returncode:
        raise AssertionError("%s does not apply: %s" % (patch, out.stdout + out.stderr))
    return out.stdout


def carriers_dtsi(tmp, patches):
    """The carriers' .dtsi the patches leave, under tmp; patch's output for each."""
    os.makedirs(tmp)
    return os.path.join(tmp, DTSI), {p: apply(tmp, p, [DTSI]) for p in patches}


def body(text, start):
    """What is between the brace before start and the one that closes it."""
    depth = 1
    for i in range(start, len(text)):
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        if depth == 0:
            return text[start:i]
    return text[start:]


def node(text, pattern):
    """The body of the first node whose header matches pattern; None without one."""
    m = re.search(r"(?m)^\s*%s \{\n" % pattern, text)
    return body(text, m.end()) if m else None


def properties(block):
    """A node's own properties: {name: value as written, None for a flag}."""
    depth, own = 0, []
    for line in block.splitlines():
        if depth == 0:
            own.append(line)
        depth += line.count("{") - line.count("}")
    return {m.group(1): m.group(2) for m in (re.match(r"^\s*([#\w,-]+)(?: = (.*))?;$", l) for l in own) if m}


def number(value):
    """A property of one cell as an integer."""
    c = value.strip("<>").split()
    if len(c) != 1:
        raise AssertionError("%s is not one cell" % value)
    return int(c[0], 0)


def reg(value):
    """A reg of two address and two size cells: (base, size)."""
    c = [int(x, 0) for x in value.strip("<>").split()]
    if len(c) != 4:
        raise AssertionError("%s is not one region of two cells each" % value)
    return (c[0] << 32 | c[1], c[2] << 32 | c[3])


def reservations(text):
    """{node name: (label, base, size)} of the reserved-memory node's
    children; base and size None for a child without a reg."""
    m = re.search(r"(?m)^\treserved-memory \{\n", text)
    block = body(text, m.end())
    out = {}
    for c in re.finditer(r"(?m)^\t\t(?:(\w+): )?([\w,.@-]+) \{\n", block):
        props = properties(body(block, c.end()))
        out[c.group(2)] = (c.group(1),) + (reg(props["reg"]) if "reg" in props else (None, None))
    return out


def merged(dtsi):
    """The tree's reserved memory as dtc merges it: sc7280.dtsi's less the
    nodes the carriers' .dtsi deletes, the .dtsi's own over them."""
    deleted = set(re.findall(r"(?m)^/delete-node/ &(\w+);$", dtsi))
    out = {n: v for n, v in reservations(read(EXCERPT)).items() if v[0] not in deleted}
    out.update(reservations(dtsi))
    return out


def overlaps(nodes):
    """Every pair of nodes whose regions overlap."""
    return [(a, b) for (a, (_, x, xs)), (b, (_, y, ys)) in itertools.combinations(sorted(nodes.items()), 2)
            if x < y + ys and y < x + xs]


def layout(size, sizes):
    """ramoops' zones in a region of size, [(zone, offset, size)], as its
    probe (fs/pstore/ram.c) lays them out: the dmesg records in what the
    other zones leave, from the region's start, then the console, pmsg and
    ftrace zones."""
    console, pmsg, ftrace = (sizes.get(k, 0) for k in ("console-size", "pmsg-size", "ftrace-size"))
    dump = size - console - ftrace - pmsg
    count = dump // sizes["record-size"]
    zone = dump // count & ~1
    zones, at = [("dmesg", i * zone, zone) for i in range(count)], count * zone
    for name, sz in (("console", console), ("pmsg", pmsg), ("ftrace", ftrace)):
        if sz:
            zones.append((name, at, sz))
            at += sz
    if at > size:
        raise AssertionError("no room for the zones")
    return zones


def build_dtc(tmp):
    """The Linux tree's own dtc, built in tmp; None without flex, bison or cc."""
    if not (shutil.which("flex") and shutil.which("bison") and shutil.which(shlex.split(CC)[0])):
        return None
    d = os.path.join(tmp, "dtc")
    # include-prefixes' links name every architecture's trees, which a sparse checkout may lack.
    shutil.copytree(os.path.join(LINUX, "scripts", "dtc"), d, ignore=shutil.ignore_patterns("include-prefixes"))
    subprocess.run(["flex", "-o", "dtc-lexer.lex.c", "dtc-lexer.l"], cwd=d, check=True)
    subprocess.run(["bison", "-d", "-o", "dtc-parser.tab.c", "dtc-parser.y"], cwd=d, check=True,
                   stderr=subprocess.DEVNULL)
    srcs = ["dtc.c", "flattree.c", "fstree.c", "data.c", "livetree.c", "treesource.c", "srcpos.c", "checks.c",
            "util.c", "dtc-lexer.lex.c", "dtc-parser.tab.c"]
    srcs += ["libfdt/" + f for f in sorted(os.listdir(os.path.join(d, "libfdt"))) if f.endswith(".c")]
    subprocess.run(shlex.split(CC) + ["-O1", "-DNO_YAML", "-I.", "-Ilibfdt", "-o", "dtc"] + srcs, cwd=d, check=True)
    return os.path.join(d, "dtc")


def patched_tree(tmp, name, patches):
    """LINUX's Qualcomm device trees and binding headers under tmp, with
    the patches' hunks of them."""
    tree = os.path.join(tmp, name)
    for d in (QCOM, "include/dt-bindings"):
        shutil.copytree(os.path.join(LINUX, d), os.path.join(tree, d))
    for p in patches:
        apply(tree, p, [f for f in changed(p) if f.startswith(DT_FILES)])
    return tree


def board_tree(dtc, tree, board):
    """A board's device tree built from tree, back as source; and dtc's
    warnings without places."""
    qcom = os.path.join(tree, QCOM)
    pre = os.path.join(tree, board + ".dts.pp")
    subprocess.run(["cpp", "-nostdinc", "-undef", "-D__DTS__", "-x", "assembler-with-cpp",
                    "-I", os.path.join(tree, "include"), "-I", os.path.join(LINUX, "include"),
                    "-I", os.path.join(LINUX, "scripts", "dtc", "include-prefixes"),
                    "-I", qcom, "-o", pre, os.path.join(qcom, board + ".dts")], check=True)
    dtb = os.path.join(tree, board + ".dtb")
    out = subprocess.run([dtc, "-I", "dts", "-O", "dtb", "-o", dtb, pre], capture_output=True, text=True, check=True)
    warnings = collections.Counter(re.sub(r"^.*?: Warning", "Warning", l) for l in out.stderr.splitlines()
                                   if "Warning (" in l)
    back = subprocess.run([dtc, "-q", "-I", "dtb", "-O", "dts", dtb], capture_output=True, text=True, check=True)
    return back.stdout, warnings


class Recipe(unittest.TestCase):
    def test_named_once_unconditionally(self):
        lines = [l for l in code(read(QCM_APPEND)).splitlines() if PATCH in l]
        self.assertEqual(lines, ['SRC_URI:append:kario-qcm6490 = " file://%s"' % PATCH])

    # Whatever the switches: what comes before it the same, every file a
    # switch adds after it (their patches' blobs are from the base series).
    def test_after_the_unconditional_and_before_every_switchs_file(self):
        base = appended()
        self.assertIn(PATCH, base)
        for values in settings():
            with self.subTest(**values):
                files = appended(**values)
                self.assertEqual(files.count(PATCH), 1)
                self.assertEqual(files[:files.index(PATCH)], base[:base.index(PATCH)])
        dtsi = [p for p in base if p.endswith(".patch") and DTSI in changed(p)]
        self.assertEqual(dtsi[-1], PATCH)

    def test_for_the_qcm6490_alone(self):
        users = []
        for path in glob.glob(os.path.join(ROOT, "meta-*", "**", "*"), recursive=True):
            if os.path.isfile(path) and not path.endswith(".patch"):
                with open(path, "rb") as f:
                    if PATCH.encode() in f.read():
                        users.append(os.path.relpath(path, ROOT))
        self.assertEqual(users, [os.path.relpath(QCM_APPEND, ROOT)])

    # The region has no ftrace zone. meta-phone's fragments: Kario below.
    def test_no_fragment_of_the_layers_builds_ftraces_pstore(self):
        own = set(f for values in settings() for f in appended(**values)
                  if f.endswith(".cfg") and os.path.isfile(os.path.join(QCM_KERNEL, "files", f)))
        self.assertIn("phone-qcm6490.cfg", own)
        for f in own:
            self.assertNotRegex(read(os.path.join(QCM_KERNEL, "files", f)), r"(?m)^CONFIG_PSTORE_FTRACE=", f)


class Patch(unittest.TestCase):
    def test_karios_own(self):
        head = patch_text(PATCH).split("\n---\n")[0]
        self.assertTrue(head.startswith("From 0000000000000000000000000000000000000000 Mon Sep 17 00:00:00 2001\n"
                                        "From: The Kario Authors <dev@kario.invalid>\nDate: "))
        self.assertEqual(subject(PATCH), "arm64: dts: qcom: qcm6490-kario: Reserve a ramoops region")
        self.assertIn("\n[ Kario: ", head)
        self.assertRegex(head, r"\nUpstream-Status: Pending \[[^\n]*\]$")
        self.assertNotRegex(patch_text(PATCH), r"[\u4e00-\u9fff]")

    def test_it_says_where_the_address_comes_from(self):
        head = flat(patch_text(PATCH).split("\n---\n")[0])
        for s in ("Reserve 4 MiB at 0xa9000000.", "Qualcomm's downstream yupik.dtsi", "yupik-iot.dtsi",
                  "the OnePlus 6T's (sdm845-oneplus-common.dtsi)"):
            self.assertIn(s, head)

    def test_the_carriers_dtsi_alone(self):
        self.assertEqual(changed(PATCH), [DTSI])
        self.assertEqual(removed(PATCH), [])
        n = len(added(PATCH))
        self.assertIn("\n %s | %d %s\n 1 file changed, %d insertions(+)\n" % (DTSI, n, "+" * n, n), patch_text(PATCH))
        self.assertEqual(len(re.findall(r"(?m)^@@ ", patch_text(PATCH))), 1)

    # One node and its comment, after the modem's region, before TrustZone's.
    def test_its_hunk(self):
        lines = added(PATCH)
        self.assertEqual((lines[0], lines[-3:]), ("\t\t/*", ["\t\t\tecc-size = <16>;", "\t\t};", ""]))
        self.assertIn("\t\t%s: %s {" % (LABEL, NODE), lines)
        self.assertRegex(patch_text(PATCH), r"\n \t\t\tno-map;\n \t\t};\n \n(?:\+.*\n)+ \t\ttz_stat_mem: %s \{\n"
                         % re.escape(TRUSTZONE))


class Tree(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="qcm6490-ramoops-test.")
        cls.addClassCleanup(shutil.rmtree, cls.tmp)
        base = [p for p in appended() if p.endswith(".patch") and DTSI in changed(p)]
        before = base[:base.index(PATCH)] if PATCH in base else base
        path, _ = carriers_dtsi(os.path.join(cls.tmp, "before"), before)
        cls.before, cls.before_blob = read(path), file_blob(path)
        path, cls.out = carriers_dtsi(os.path.join(cls.tmp, "after"), before + [PATCH])
        cls.after, cls.after_blob = read(path), file_blob(path)
        cls.series = []
        for i, s in enumerate(series((DTSI,))):
            path, out = carriers_dtsi(os.path.join(cls.tmp, "series%d" % i), s)
            cls.series.append((s, read(path), out))

    def test_from_the_blob_the_others_leave_to_the_one_it_names(self):
        self.assertEqual(indexes(PATCH), [(DTSI, self.before_blob[:7], self.after_blob[:7])])
        self.assertNotRegex(self.out[PATCH], r"offset|fuzz")

    # With PHONE_QCM6490_ICE: 0022's hunk, past this one, applies 14 lines
    # further on.
    def test_0022_applies_after_it(self):
        ice = [(s, text, out) for s, text, out in self.series if ICE_PATCH in s]
        self.assertEqual(len(ice), 1)
        s, text, out = ice[0]
        self.assertLess(s.index(PATCH), s.index(ICE_PATCH))
        self.assertNotIn("fuzz", out[ICE_PATCH])
        self.assertIn("\n&ice {\n", text)
        self.assertEqual(reservations(text), reservations(self.after))

    def test_one_ramoops_node_in_reserved_memory(self):
        self.assertEqual(len(re.findall(r'(?m)^\t+compatible = "ramoops";$', self.after)), 1)
        nodes = reservations(self.after)
        self.assertEqual(nodes[NODE], (LABEL,) + REGION)
        names = list(nodes)
        self.assertEqual(names[names.index(NODE) - 1:names.index(NODE) + 2], [MODEM, NODE, TRUSTZONE])

    # No mem-type: write-combined, as the 6T's; no no-map: ramoops maps it.
    def test_the_6ts_sizes_without_ftrace(self):
        props = properties(node(self.after, re.escape("%s: %s" % (LABEL, NODE))))
        self.assertEqual(props.pop("compatible"), '"ramoops"')
        self.assertEqual(reg(props.pop("reg")), REGION)
        self.assertEqual({k: number(v) for k, v in props.items()}, SIZES)

    def test_without_it_nothing_reserves_ramoops(self):
        self.assertNotIn("ramoops", self.before)
        self.assertNotIn("ramoops", read(EXCERPT))
        self.assertNotIn(NODE, merged(self.before))

    # ramoops rounds each zone's size down to a power of two.
    def test_ramoops_lays_the_records_and_the_console_in_qualcomms_region(self):
        props = properties(node(self.after, re.escape("%s: %s" % (LABEL, NODE))))
        base, size = reg(props["reg"])
        sizes = {k: number(v) for k, v in props.items() if k.endswith("-size") and k != "ecc-size"}
        for k, v in sizes.items():
            self.assertEqual(v & (v - 1), 0, k)
        zones = layout(size, sizes)
        self.assertEqual(zones, [("dmesg", i * 0x40000, 0x40000) for i in range(7)]
                         + [("console", 0x1C0000, 0x40000), ("pmsg", 0x200000, 0x200000)])
        for zone, at, sz in zones:
            if zone != "pmsg":
                self.assertTrue(QUALCOMM[0] <= base + at and base + at + sz <= sum(QUALCOMM), zone)
        self.assertEqual(zones[-1][1] + zones[-1][2], size)

    def test_no_two_reservations_overlap(self):
        for s, text, _ in self.series:
            with self.subTest(series=" ".join(p[:4] for p in s)):
                nodes = merged(text)
                self.assertEqual(nodes[NODE], (LABEL,) + REGION)
                self.assertEqual([n for n, v in nodes.items() if v[1] is None], [])
                self.assertEqual(overlaps(nodes), [])

    def test_alone_between_the_modems_region_and_trustzones(self):
        nodes = merged(self.after)
        _, modem, modem_size = nodes[MODEM]
        _, trustzone, _ = nodes[TRUSTZONE]
        self.assertEqual(modem + modem_size, 0x9AE00000)
        self.assertEqual([n for n, (_, b, s) in nodes.items() if b < trustzone and b + s > modem + modem_size], [NODE])

    def test_in_none_of_sc7280s_own_either(self):
        for name, v in reservations(read(EXCERPT)).items():
            self.assertEqual(overlaps({name: v, NODE: (LABEL,) + REGION}), [], name)

    # The boards' trees and the other patches neither add reserved memory
    # nor change a reservation's node from outside it.
    def test_no_other_patch_reserves_memory(self):
        labels = {v[0] for v in merged(self.after).values()} | {v[0] for v in reservations(read(EXCERPT)).values()}
        labels.discard(None)
        for s in series(DT_FILES):
            for p in s:
                for f in (f for f in changed(p) if f.startswith(DT_FILES)):
                    hunk = re.findall(r"(?m)^\+(?!\+\+)(.*)$", file_diff(p, f))
                    with self.subTest(patch=p, file=f):
                        if f != DTSI:
                            self.assertEqual([l for l in hunk if "reserved-memory" in l or "/delete-node/" in l], [])
                        self.assertEqual([l for l in hunk if re.match(r"&(\w+) \{$", l)
                                          and l[1:-2] in labels], [])


class Kario(unittest.TestCase):
    def setUp(self):
        if not KARIO:
            self.skipTest("no kario checkout")

    def test_its_kernel_tree_is_the_excerpts_commit(self):
        ks = read(os.path.join(KARIO, "tools", "kernel-src.py"))
        self.assertEqual(re.search(r'(?m)^COMMIT = "([^"]*)"', ks).group(1), QCM_REV,
                         "kario's linux-yocto moved: copy its lines into tests/qcm6490ramoops/linux-yocto-6.18/")
        self.assertEqual(re.search(r'(?m)^RECIPE = "([^"]*)"', ks).group(1), QCM_RECIPE)

    # Every Kario kernel's, the QCM6490 phones' linux-yocto too: ramoops
    # built in with its console, neither ftrace's pstore nor pmsg.
    def test_its_pstore_fragment(self):
        d = os.path.join(KARIO, "yocto", "meta-phone", "recipes-kernel", "linux")
        cfg = re.findall(r"(?m)^CONFIG_\w+=.*$", read(os.path.join(d, "files", "phone-pstore.cfg")))
        for o in ("CONFIG_PSTORE=y", "CONFIG_PSTORE_RAM=y", "CONFIG_PSTORE_CONSOLE=y"):
            self.assertIn(o, cfg)
        self.assertEqual([o for o in cfg if "FTRACE" in o or "PMSG" in o], [])
        self.assertRegex(code(read(os.path.join(d, "phone-kernel.inc"))), r'(?m)^SRC_URI \+= "file://phone-pstore\.cfg"$')
        self.assertRegex(code(read(os.path.join(d, "linux-yocto_%.bbappend"))), r"(?m)^require phone-kernel\.inc$")
        others = [os.path.basename(f) for f in glob.glob(os.path.join(d, "files", "*.cfg"))
                  if re.search(r"(?m)^CONFIG_PSTORE", read(f))]
        self.assertEqual(others, ["phone-pstore.cfg"])


class Qcm6490Tree(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not LINUX:
            raise unittest.SkipTest("no Linux tree at 6.18 given")
        cls.tmp = tempfile.mkdtemp(prefix="qcm6490-ramoops-test.")
        cls.addClassCleanup(shutil.rmtree, cls.tmp)

    def source(self, path):
        return read(os.path.join(LINUX, path))

    def test_it_is_6_18_54(self):
        self.assertEqual(".".join(kernel_version(LINUX)), QCM_VERSION)

    def test_the_excerpt_is_the_trees_lines(self):
        a, b = EXCERPT_LINES
        lines = self.source(SC7280).splitlines(True)[a - 1:b]
        self.assertEqual((lines[0], lines[-1]), ("\treserved-memory {\n", "\t};\n"))
        self.assertTrue(read(EXCERPT).endswith("\n\n" + "".join(lines)))
        self.assertEqual(self.source(SC7280).count("reserved-memory {"), 1)

    def test_no_ramoops_in_the_socs_or_the_pmics_trees(self):
        for path in [SC7280] + PMICS:
            self.assertNotIn("ramoops", self.source(path), path)

    def test_the_6ts_region(self):
        props = properties(node(self.source(SIXT_DTSI), r"ramoops: ramoops@ac300000"))
        self.assertEqual(props.pop("compatible"), '"ramoops"')
        self.assertEqual(reg(props.pop("reg")), SIXT["reg"])
        self.assertEqual({k: number(v) for k, v in props.items()}, {k: v for k, v in SIXT.items() if k != "reg"})

    # Write-combined unless mem-type or unbuffered says otherwise.
    def test_ramoops_reads_the_nodes_properties(self):
        parse = function(self.source(RAM_C), "static int ramoops_parse_dt(")
        for p in SIZES:
            self.assertRegex(parse, r'\n\tparse_u32\("%s", pdata->[\w.]+, 0\);\n' % p)
        self.assertIn('\tpdata->mem_type = of_property_read_bool(of_node, "unbuffered");\n', parse)
        self.assertIn('\tparse_u32("mem-type", pdata->mem_type, pdata->mem_type);\n', parse)
        core = self.source(RAM_CORE_C)
        self.assertRegex(core, r"(?m)^#define MEM_TYPE_WCOMBINE\s+0$")
        self.assertRegex(core, r"\n\tcase MEM_TYPE_WCOMBINE:\n\t\tprot = pgprot_writecombine\(PAGE_KERNEL\);\n")

    # layout()'s model: the records first, in what the other zones leave,
    # then the console, pmsg and ftrace.
    def test_ramoops_lays_out_the_zones_as_layout_has_it(self):
        ram = self.source(RAM_C)
        probe = flat(function(ram, "static int ramoops_probe("))
        self.assertIn("cxt->phys_addr = pdata->mem_address;", probe)
        self.assertIn("paddr = cxt->phys_addr;", probe)
        self.assertIn("dump_mem_sz = cxt->size - cxt->console_size - cxt->ftrace_size - cxt->pmsg_size;", probe)
        calls = ['ramoops_init_przs("dmesg", dev, cxt, &cxt->dprzs, &paddr, dump_mem_sz, cxt->record_size,',
                 'ramoops_init_prz("console", dev, cxt, &cxt->cprz, &paddr, cxt->console_size,',
                 'ramoops_init_prz("pmsg", dev, cxt, &cxt->mprz, &paddr, cxt->pmsg_size,',
                 'ramoops_init_przs("ftrace", dev, cxt, &cxt->fprzs, &paddr, cxt->ftrace_size, -1,']
        at = [probe.find(c) for c in calls]
        self.assertNotIn(-1, at)
        self.assertEqual(at, sorted(at))
        przs = flat(function(ram, "static int ramoops_init_przs("))
        for s in ("*cnt = mem_sz / record_size;", "zone_sz = mem_sz / *cnt;", "zone_sz = ALIGN_DOWN(zone_sz, 2);",
                  "*paddr += zone_sz;"):
            self.assertIn(s, przs)
        self.assertIn("*paddr += sz;", flat(function(ram, "static int ramoops_init_prz(")))
        for z in ("record", "console", "ftrace", "pmsg"):
            self.assertIn("if (pdata->%s_size && !is_power_of_2(pdata->%s_size))" % (z, z), probe)

    # The phones' kernel is defconfig's, with Kario's fragments.
    def test_neither_defconfig_nor_kconfig_builds_pmsg_or_ftrace(self):
        defconfig = self.source("arch/arm64/configs/defconfig")
        self.assertEqual(re.findall(r"(?m)^CONFIG_PSTORE_(?:PMSG|FTRACE)=.*$", defconfig), [])
        kconfig = self.source("fs/pstore/Kconfig")
        for name in ("PSTORE_PMSG", "PSTORE_FTRACE"):
            entry = kconfig[kconfig.index("config %s\n" % name):]
            end = entry.find("\nconfig ")
            self.assertNotRegex(entry if end < 0 else entry[:end], r"\n\tdefault [ym]\b", name)

    def test_both_boards_trees_have_it(self):
        dtc = build_dtc(self.tmp)
        if dtc is None:
            self.skipTest("no flex, bison or cc to build the tree's dtc")
        for i, s in enumerate(series(DT_FILES)):
            self.assertIn(PATCH, s)
            with_it = patched_tree(self.tmp, "with%d" % i, s)
            without = patched_tree(self.tmp, "without%d" % i, [p for p in s if p != PATCH])
            for b in BOARDS:
                with self.subTest(board=b, series=" ".join(p[:4] for p in s)):
                    tree, warned = board_tree(dtc, with_it, b)
                    before, warned_before = board_tree(dtc, without, b)
                    nodes = reservations(tree)
                    self.assertEqual(nodes.get(NODE), (None,) + REGION)
                    self.assertEqual([n for n, v in nodes.items() if v[1] is None], [])
                    self.assertEqual(overlaps(nodes), [])
                    self.assertEqual({n: v for n, v in nodes.items() if n != NODE}, reservations(before))
                    props = properties(node(tree, re.escape(NODE)))
                    self.assertEqual(props.pop("compatible"), '"ramoops"')
                    self.assertEqual(reg(props.pop("reg")), REGION)
                    self.assertEqual({k: number(v) for k, v in props.items()}, SIZES)
                    self.assertEqual(warned - warned_before, collections.Counter(), "dtc warns of more with 0023")


if __name__ == "__main__":
    while len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        arg = sys.argv.pop(1)
        if os.path.isfile(os.path.join(arg, "tools", "kernel-src.py")):
            KARIO = os.path.abspath(arg)
        elif os.path.isfile(os.path.join(arg, "Makefile")) and kernel_version(arg)[0] == "6.18":
            LINUX = arg
        else:
            sys.exit("%s: neither a kario checkout nor a Linux tree at 6.18" % arg)
    unittest.main()
