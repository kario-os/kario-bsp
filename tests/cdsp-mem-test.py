#!/usr/bin/env python3
"""Test the 6T's reserved memory for the CDSP, without a phone.

Report 019 (the image that reads the firmware from the 6T's own
partitions) saw the CDSP refuse to start: "qcom_q6v5_pas
remoteproc-cdsp: segment outside memory range", then "can't start rproc
cdsp: -22". The modem partition holds OxygenOS 11's CDSP firmware,
CDSP.HT.1.1-00121 (its ver_info.txt), whose loadable segments span
9 MiB from 0x95d00000; sdm845.dtsi reserves the CDSP 8 MiB there, which
the firmware-oneplus-sdm845 package's CDSP.HT.1.1-00068 fills exactly.
Upstream's patch (submitted, reviewed) gives the 6T's CDSP 9 MiB and
moves the MBA's, the SLPI's and the SPSS's regions 1 MiB up, as
OnePlus's kernel for Android 11 has them.

tests/cdspmem/ holds the lines of sdm845.dtsi and
sdm845-oneplus-common.dtsi at the recipe's tag the patch is checked
against: the SoC's reserved memory, and the board's includes, deletions
and reserved memory. Checked: patched, the board's four regions are
OnePlus's Android 11 ones and no reserved region overlaps another; both
CDSP firmwares load in the patched region as the kernel's mdt loader
lays them out (relocatable: each segment at its distance from the
lowest one), while OxygenOS 11's is refused in the region without the
patch; the SLPI's still loads in its moved region. Given a Linux tree
at the recipe's tag: the excerpts are its lines, its loader checks a
segment as modelled here, and the 6T's device tree built with the
tree's dtc (built here: flex, bison, cc) gives the CDSP, the MBA and the
SLPI those regions, with no reserved region overlapping another and no
warning more than without the patch. DTC=<path>: a dtc built from that
tree (the kernel build's scripts/dtc/dtc) instead.

  cdsp-mem-test.py [<linux tree>]
"""
import collections
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "cdspmem")
RECIPE_DIR = os.path.join(os.path.dirname(HERE), "meta-kario-sdm845", "recipes-kernel", "linux")
RECIPE = os.path.join(RECIPE_DIR, "linux-sdm845_7.1.bb")
TEST_RECIPES = [os.path.join(RECIPE_DIR, r) for r in ("linux-sdm845-alctest_7.1.bb", "linux-sdm845-sleeptest_7.1.bb")]
PATCH = "0010-arm64-dts-qcom-sdm845-oneplus-Enlarge-CDSP-memory-region-to-9-MiB.patch"
DTS = "arch/arm64/boot/dts/qcom"
SOC_FILE = DTS + "/sdm845.dtsi"
BOARD_FILE = DTS + "/sdm845-oneplus-common.dtsi"
BOARD_DTS = DTS + "/sdm845-oneplus-fajita.dts"
LOADER = "drivers/soc/qcom/mdt_loader.c"
LOADER_H = "include/linux/soc/qcom/mdt_loader.h"
PAS = "drivers/remoteproc/qcom_q6v5_pas.c"
# tests/cdspmem/ is these lines of these files at this tag.
VENDORED_TAG = "sdm845-7.1-rc1-r0"
VENDORED_REV = "85f1df2a4ec71d7a91dd95a7a49f889d1595ffa8"
VENDORED = {SOC_FILE: [(775, 900)], BOARD_FILE: [(20, 29), (126, 167)]}
# sdm845.dtsi's pil_*_mem regions in OnePlus's kernel for the 6 and 6T
# (android_kernel_oneplus_sdm845): oneplus/SDM845_R_11.0 (1f584f0), the
# kernel of OxygenOS 11, and SDM845_P_9.0 and SDM845_Q_10.0, which have
# the regions of the SoC's tree here.
ANDROID_11 = {"cdsp_mem": (0x95D00000, 0x900000), "mba_region": (0x96600000, 0x200000),
              "slpi_mem": (0x96800000, 0x1400000), "spss_mem": (0x97C00000, 0x100000)}
ANDROID_10 = {"cdsp_mem": (0x95D00000, 0x800000), "mba_region": (0x96500000, 0x200000),
              "slpi_mem": (0x96700000, 0x1400000), "spss_mem": (0x97B00000, 0x100000)}
# The CDSP firmware's program headers, (p_type, p_paddr, p_filesz,
# p_memsz, p_flags) each. OxygenOS 11.1.2.2's, CDSP.HT.1.1-00121-SDM845-
# 1.255607.4 (the version report 019's ver_info.txt names), from cdsp.mbn
# of sdm845-mainline's firmware-oneplus-sdm845 merge request 1 ("Update to
# 11.1.2.2", c1475e736e11); and CDSP.HT.1.1-00068-SDM845-1.167173.1, the
# one of the package Kario installed until 2026-12-19 (prepackaged-release
# at 3e31a0c3e5a0).
OXYGENOS_11 = [
    (0, 0x00000000, 0x1B4, 0x0, 0x07000000),
    (0, 0x96600000, 0x1AA8, 0x2000, 0x02200000),
    (1, 0x95D00000, 0x304D0, 0x79000, 0x08000005),
    (1, 0x95D79000, 0x196E0, 0x1A000, 0x08000005),
    (1, 0x95D93000, 0x3D4, 0x1000, 0x08000005),
    (1, 0x95D94000, 0x24AA84, 0x466000, 0x08000007),
    (1, 0x961FA000, 0x7B6C, 0x8000, 0x08000006),
    (1, 0x96202000, 0x0, 0xFE000, 0x08000004),
    (1, 0x96300000, 0x110A8, 0x11D000, 0x08000007),
    (1, 0x9641D000, 0x0, 0xE3000, 0x08000004),
    (1, 0x96500000, 0xE614, 0x4A000, 0x08000007),
    (1, 0x9654A000, 0x0, 0xB6000, 0x08000004),
]
PACKAGE = [
    (0, 0x00000000, 0x1B4, 0x0, 0x07000000),
    (0, 0x96500000, 0x1AA8, 0x2000, 0x02200000),
    (1, 0x95D00000, 0x259F0, 0x6E000, 0x08000005),
    (1, 0x95D6E000, 0x196E0, 0x1A000, 0x08000005),
    (1, 0x95D88000, 0x3D4, 0x1000, 0x08000005),
    (1, 0x95D89000, 0x247944, 0x462000, 0x08000007),
    (1, 0x961EB000, 0x9A14, 0xA000, 0x08000006),
    (1, 0x961F5000, 0x0, 0xB000, 0x08000004),
    (1, 0x96200000, 0xF098, 0x113000, 0x08000007),
    (1, 0x96313000, 0x0, 0xED000, 0x08000004),
    (1, 0x96400000, 0xD614, 0x49000, 0x08000007),
    (1, 0x96449000, 0x0, 0xB7000, 0x08000004),
]
# The SLPI's, SLPI.HY.1.2-00060-SDM845AZL-1 (the package's and report
# 019's): its lowest loadable segment and the one that ends highest, of 21.
SLPI = [
    (1, 0x94A00000, 0x22D8, 0x3000, 0x08000005),
    (1, 0x958E4000, 0x0, 0x29C000, 0x08000004),
]
# Report 019: the kernel read cdsp.mdt at 7260 bytes ("Booting fw image
# ..., size 7260"); the modem partition's image/ has cdsp.b00 to b06, b08
# and b10.
PHONE_MDT_SIZE = 7260
PHONE_SEGMENT_FILES = [0, 1, 2, 3, 4, 5, 6, 8, 10]
# include/linux/soc/qcom/mdt_loader.h
PT_LOAD = 1
QCOM_MDT_TYPE_MASK = 7 << 24
QCOM_MDT_TYPE_HASH = 2 << 24
QCOM_MDT_RELOCATABLE = 1 << 27
CC = os.environ.get("CC", "cc")
LINUX = None


def read(path):
    with open(path) as f:
        return f.read()


def recipe_var(text, name):
    m = re.search(r'^%s = "([^"]*)"' % name, text, re.M)
    return m.group(1) if m else None


def recipe_patches(text, prefix):
    """The recipe's patches that change a file whose path starts with prefix."""
    return [p for p in re.findall(r'file://([^\s";]+\.patch)', text)
            if re.search(r"^\+\+\+ b/%s" % re.escape(prefix), read(os.path.join(RECIPE_DIR, "files", p)), re.M)]


def apply(tree, patches):
    for p in patches:
        with open(os.path.join(RECIPE_DIR, "files", p)) as f:
            subprocess.run(["patch", "-p1", "--quiet", "--forward", "--no-backup-if-mismatch", "-F0", "-d", tree],
                           stdin=f, check=True)


def excerpt(tmp, name, patches):
    """tests/cdspmem/'s board file with patches applied."""
    tree = os.path.join(tmp, name)
    src = os.path.join(tree, BOARD_FILE)
    os.makedirs(os.path.dirname(src))
    shutil.copy(os.path.join(SRC, os.path.basename(BOARD_FILE)), src)
    apply(tree, patches)
    return read(src)


def body(text, start):
    """What is between the brace before start and the one that closes it."""
    depth = 1
    for i in range(start, len(text)):
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        if depth == 0:
            return text[start:i]
    return text[start:]


def block(text, pattern):
    """The body of the first node whose header matches pattern; None without one."""
    m = re.search(r"^\s*%s \{\n" % pattern, text, re.M)
    return body(text, m.end()) if m else None


def children(text):
    """[(label, name, body)] of the nodes directly inside a node's body."""
    out, i = [], 0
    header = re.compile(r"^\s*(?:(\w+): )?([^\s=;{}]+) \{\n", re.M)
    while True:
        m = header.search(text, i)
        if not m:
            return out
        b = body(text, m.end())
        out.append((m.group(1), m.group(2), b))
        i = m.end() + len(b) + 1


def props(text):
    """A node's body without its subnodes."""
    sub = re.search(r"(?m)^\s*(?:\w+: )?[^\s=;{}]+ \{$", text)
    return text[:sub.start()] if sub else text


def prop(text, name):
    """The cells of property name in a node's properties, as written; None without it."""
    m = re.search(r"^\s*%s = ([^;]*);" % re.escape(name), props(text), re.M)
    return m.group(1) if m else None


def reg(text):
    """(base, size) of a node's reg of two cells each; None without one."""
    cells = prop(text, "reg")
    if cells is None:
        return None
    c = [int(x, 0) for x in cells.strip("<>").split()]
    return (c[0] << 32) | c[1], (c[2] << 32) | c[3]


def reserved(soc, board):
    """The 6T's reserved regions as dtc builds them from the excerpts: the
    SoC's, less those the board deletes, and the board's; {label, or the
    name of a node without one: (name, base, size)}."""
    out = {}
    for label, name, b in children(block(soc, "reserved-memory")):
        if reg(b):
            out[label or name] = (name,) + reg(b)
    for label in re.findall(r"^/delete-node/ &(\w+);$", board, re.M):
        if label not in out:
            raise AssertionError("the board deletes &%s, which the SoC's reserved memory lacks" % label)
        del out[label]
    for label, name, b in children(block(board, "reserved-memory")):
        if reg(b):
            if (label or name) in out:
                raise AssertionError("%s twice" % (label or name))
            out[label or name] = (name,) + reg(b)
    return out


def overlapping(regions):
    """The pairs of regions, {key: (name, base, size, ...)}, that overlap."""
    items = sorted(regions.items(), key=lambda kv: kv[1][1])
    return [(a, b) for i, (a, ra) in enumerate(items) for b, rb in items[i + 1:]
            if rb[1] < ra[1] + ra[2] and ra[1] < rb[1] + rb[2]]


def loadable(seg):
    """mdt_loader.c's mdt_phdr_loadable()."""
    p_type, _, _, p_memsz, p_flags = seg
    return p_type == PT_LOAD and (p_flags & QCOM_MDT_TYPE_MASK) != QCOM_MDT_TYPE_HASH and p_memsz != 0


def refused(segments, mem_size):
    """The first segment qcom_mdt_load_no_init() refuses in a region of mem_size
    ("segment outside memory range"), None where it takes them all. The
    region's base does not matter here: every image of this test is
    relocatable, so each segment goes at its distance from the lowest."""
    segs = [s for s in segments if loadable(s)]
    assert any(s[4] & QCOM_MDT_RELOCATABLE for s in segs)
    low = min(s[1] for s in segs)
    for s in segs:
        offset = s[1] - low
        if offset < 0 or offset + s[3] > mem_size:
            return s
    return None


def span(segments):
    segs = [s for s in segments if loadable(s)]
    return min(s[1] for s in segs), max(s[1] + s[3] for s in segs)


def build_dtc(tmp):
    """$DTC, else the Linux tree's own dtc built in tmp; None without flex, bison or cc."""
    if os.environ.get("DTC"):
        return os.environ["DTC"]
    if not (shutil.which("flex") and shutil.which("bison") and shutil.which(shlex.split(CC)[0])):
        return None
    d = os.path.join(tmp, "dtc")
    shutil.copytree(os.path.join(LINUX, "scripts", "dtc"), d)
    subprocess.run(["flex", "-o", "dtc-lexer.lex.c", "dtc-lexer.l"], cwd=d, check=True)
    subprocess.run(["bison", "-d", "-o", "dtc-parser.tab.c", "dtc-parser.y"], cwd=d, check=True,
                   stderr=subprocess.DEVNULL)
    srcs = ["dtc.c", "flattree.c", "fstree.c", "data.c", "livetree.c", "treesource.c", "srcpos.c", "checks.c",
            "util.c", "dtc-lexer.lex.c", "dtc-parser.tab.c"]
    srcs += ["libfdt/" + f for f in sorted(os.listdir(os.path.join(d, "libfdt"))) if f.endswith(".c")]
    subprocess.run(shlex.split(CC) + ["-O1", "-DNO_YAML", "-I.", "-Ilibfdt", "-o", "dtc"] + srcs, cwd=d, check=True)
    return os.path.join(d, "dtc")


def board_blob(tmp, dtc, name, patches):
    """The 6T's device tree from LINUX with patches, back as source; and dtc's warnings without places."""
    tree = os.path.join(tmp, name)
    qcom = os.path.join(tree, DTS)
    shutil.copytree(os.path.join(LINUX, DTS), qcom)
    apply(tree, patches)
    pre = os.path.join(tmp, name + ".dts.pp")
    subprocess.run(["cpp", "-nostdinc", "-undef", "-D__DTS__", "-x", "assembler-with-cpp",
                    "-I", os.path.join(LINUX, "include"), "-I", os.path.join(LINUX, "scripts", "dtc", "include-prefixes"),
                    "-I", qcom, "-o", pre, os.path.join(tree, BOARD_DTS)], check=True)
    blob = os.path.join(tmp, name + ".dtb")
    out = subprocess.run([dtc, "-I", "dts", "-O", "dtb", "-o", blob, pre], capture_output=True, text=True, check=True)
    warnings = collections.Counter(re.sub(r"^.*?: Warning", "Warning", l) for l in out.stderr.splitlines()
                                   if "Warning (" in l)
    back = subprocess.run([dtc, "-q", "-I", "dtb", "-O", "dts", blob], capture_output=True, text=True, check=True)
    return back.stdout, warnings


def blob_regions(text):
    """{name: (name, base, size, phandle or None)} of a built tree's reserved memory."""
    out = {}
    for _, name, b in children(block(text, "reserved-memory")):
        if reg(b):
            out[name] = (name,) + reg(b) + (prop(b, "phandle"),)
    return out


def region_of(regions, phandle_cells):
    """The region a memory-region of one phandle names."""
    named = [r for r in regions.values() if r[3] is not None and r[3] == phandle_cells]
    if len(named) != 1:
        raise AssertionError("memory-region = %s names %d regions" % (phandle_cells, len(named)))
    return named[0]


class CdspMem(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.recipe = read(RECIPE)
        cls.soc = read(os.path.join(SRC, os.path.basename(SOC_FILE)))
        cls.tmp = tempfile.mkdtemp(prefix="cdsp-mem-test.")
        cls.board = excerpt(cls.tmp, "patched", recipe_patches(cls.recipe, BOARD_FILE))
        cls.pristine_board = excerpt(cls.tmp, "pristine", [])
        cls.patched = reserved(cls.soc, cls.board)
        cls.pristine = reserved(cls.soc, cls.pristine_board)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def test_vendored_source_is_the_recipes(self):
        self.assertEqual(recipe_var(self.recipe, "SDM845_TAG"), VENDORED_TAG,
                         "the recipe builds another tag: copy its lines into tests/cdspmem/")
        self.assertEqual(recipe_var(self.recipe, "SRCREV_machine"), VENDORED_REV)

    def test_the_patch_changes_the_boards_tree_alone(self):
        self.assertEqual(recipe_patches(self.recipe, BOARD_FILE), [PATCH])
        text = read(os.path.join(RECIPE_DIR, "files", PATCH))
        self.assertEqual(re.findall(r"^\+\+\+ b/(\S+)", text, re.M), [BOARD_FILE])
        self.assertRegex(text, r"(?m)^Upstream-Status: Submitted \[https://lore\.kernel\.org/\S+\]$")

    def test_the_test_kernels_take_it_too(self):
        for path in TEST_RECIPES:
            text = read(path)
            self.assertRegex(text, r"(?m)^require linux-sdm845_7\.1\.bb$", path)
            self.assertNotIn(PATCH, text, path)
            self.assertNotRegex(text, r"(?m)^SRC_URI:remove", path)

    def test_the_four_regions_are_oneplus_android_11_ones(self):
        self.assertEqual({k: self.patched[k][1:] for k in ANDROID_11}, ANDROID_11)
        self.assertEqual({k: self.pristine[k][1:] for k in ANDROID_10}, ANDROID_10)

    def test_no_reserved_region_overlaps_another(self):
        self.assertEqual(overlapping(self.patched), [])
        self.assertEqual(overlapping(self.pristine), [])
        self.assertEqual(set(self.patched), set(self.pristine))

    def test_oxygenos_11s_cdsp_loads(self):
        self.assertEqual(span(OXYGENOS_11), (0x95D00000, 0x96600000))
        base, size = self.patched["cdsp_mem"][1:]
        self.assertEqual(base, span(OXYGENOS_11)[0])
        self.assertIsNone(refused(OXYGENOS_11, size), "OxygenOS 11's CDSP firmware does not fit 0x%x bytes" % size)

    def test_without_the_patch_oxygenos_11s_cdsp_is_refused(self):
        self.assertEqual(refused(OXYGENOS_11, self.pristine["cdsp_mem"][2]), OXYGENOS_11[10])

    def test_the_packages_cdsp_still_loads(self):
        self.assertEqual(span(PACKAGE), (0x95D00000, 0x96500000))
        self.assertIsNone(refused(PACKAGE, self.patched["cdsp_mem"][2]))
        self.assertIsNone(refused(PACKAGE, self.pristine["cdsp_mem"][2]))

    def test_the_slpis_firmware_loads_in_its_moved_region(self):
        self.assertIsNone(refused(SLPI, self.patched["slpi_mem"][2]))

    def test_the_layout_is_the_phones(self):
        # A split image's .mdt is its ELF header and its hash segment.
        self.assertEqual(OXYGENOS_11[0][2] + OXYGENOS_11[1][2], PHONE_MDT_SIZE)
        self.assertEqual([i for i, s in enumerate(OXYGENOS_11) if s[2]], PHONE_SEGMENT_FILES)
        self.assertEqual((OXYGENOS_11[1][4] & QCOM_MDT_TYPE_MASK), QCOM_MDT_TYPE_HASH)

    def test_the_excerpts_are_the_tags_lines(self):
        if not LINUX:
            self.skipTest("no Linux tree given")
        for path, ranges in VENDORED.items():
            with open(os.path.join(LINUX, path)) as f:
                lines = f.readlines()
            want = "\n".join("".join(lines[a - 1:b]) for a, b in ranges)
            self.assertTrue(read(os.path.join(SRC, os.path.basename(path))).endswith("\n\n" + want), path)

    def test_the_loader_refuses_as_modelled(self):
        if not LINUX:
            self.skipTest("no Linux tree given")
        h = read(os.path.join(LINUX, LOADER_H))
        self.assertRegex(h, r"(?m)^#define QCOM_MDT_TYPE_MASK\s+\(7 << 24\)$")
        self.assertRegex(h, r"(?m)^#define QCOM_MDT_TYPE_HASH\s+\(2 << 24\)$")
        self.assertRegex(h, r"(?m)^#define QCOM_MDT_RELOCATABLE\s+BIT\(27\)$")
        c = read(os.path.join(LINUX, LOADER))
        f = c[c.index("static bool mdt_phdr_loadable("):]
        f = f[:f.index("\n}\n")]
        for check in ("phdr->p_type != PT_LOAD", "(phdr->p_flags & QCOM_MDT_TYPE_MASK) == QCOM_MDT_TYPE_HASH",
                      "!phdr->p_memsz"):
            self.assertIn(check, f)
        load = c[c.index("\nint qcom_mdt_load_no_init("):]
        load = load[:load.index("\n}\n")]
        self.assertRegex(load, r"if \(phdr->p_flags & QCOM_MDT_RELOCATABLE\)\s+relocate = true;")
        self.assertRegex(load, r"(?s)if \(relocate\) \{\s*(?:/\*.*?\*/\s*)?mem_reloc = min_addr;")
        self.assertRegex(load, r'offset = phdr->p_paddr - mem_reloc;\s+if \(offset < 0 \|\| offset \+ phdr->p_memsz > '
                               r'mem_size\) \{\s+dev_err\(dev, "segment outside memory range\\n"\);')
        pas = read(os.path.join(LINUX, PAS))
        self.assertRegex(pas, r"pas->mem_phys = pas->mem_reloc = res\.start;\s+pas->mem_size = resource_size\(&res\);")

    def test_the_6ts_device_tree_gives_the_remoteprocs_the_regions(self):
        if not LINUX:
            self.skipTest("no Linux tree given")
        dtc = build_dtc(self.tmp)
        if dtc is None:
            self.skipTest("no flex, bison or cc to build the tree's dtc")
        flashed = recipe_patches(self.recipe, DTS + "/")
        self.assertIn(PATCH, flashed)
        patched, warned = board_blob(self.tmp, dtc, "board-patched", flashed)
        pristine, warned_before = board_blob(self.tmp, dtc, "board-pristine", [p for p in flashed if p != PATCH])
        for text, want, cdsp in ((patched, ANDROID_11, "memory@95d00000"), (pristine, ANDROID_10, "cdsp@95d00000")):
            regions = blob_regions(text)
            self.assertEqual(overlapping(regions), [])
            users = {"cdsp_mem": prop(block(text, "remoteproc-cdsp"), "memory-region"),
                     "mba_region": prop(block(block(text, "remoteproc@4080000"), "mba"), "memory-region"),
                     "slpi_mem": prop(block(text, "remoteproc@5c00000"), "memory-region")}
            for label, cells in users.items():
                self.assertEqual(region_of(regions, cells)[1:3], want[label], label)
            self.assertEqual(region_of(regions, users["cdsp_mem"])[0], cdsp)
            self.assertIn(want["spss_mem"], [r[1:3] for r in regions.values()])
        self.assertEqual(warned - warned_before, collections.Counter(), "dtc warns of more with the patch")


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        LINUX = sys.argv.pop(1)
    unittest.main()
