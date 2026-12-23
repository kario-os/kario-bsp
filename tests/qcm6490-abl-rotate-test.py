#!/usr/bin/env python3
"""Test that Kario's ABL draws its menus upright on the QCM6490 QWERTY,
whose portrait panel is mounted sideways (kario's 24-sku-framework.md
§9.11), without a board or the ABL's tree.

ABL draws its menus (the unlock confirmation, the yellow, orange and red
warnings, fastboot's menu) on the panel's own axes. abl-kario's patch 0011
lays them out on a landscape canvas instead and turns it a quarter
clockwise onto the panel, as the renderer turns its frames, under a define
the recipe sets for the machine's PHONE_ROTATE_SKUS only.

Checked: the define, expanded as bitbake does, for those SKUs alone (and
for one a product's layer appends), in do_compile's clang flags and in its
task hash by its value, so the other SKUs of the machine share one ABL;
the patch changes DrawUI.c alone, and without the define its hunks are
ABL's own lines (blank lines aside), so the T9's and the flip's ABL are
built from the same source as before; the canvas's code, compiled from the patch with a model
of the GOP, reads every panel pixel into the canvas and shows every canvas
pixel where the renderer's turn puts a frame's, the canvas the panel's
height wide. Given a kario checkout: the renderer's turn is that one, and
kario's SKUs on the machine with rotate = 90 get the define through their
kas overlay's variables, the others not. Fails on 66ea7dd (no patch, no
define).

    qcm6490-abl-rotate-test.py [kario checkout]
"""
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOP = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(TOP, "scripts"))
import abl_check  # noqa: E402

LAYERS = ("meta-kario-qcom", "meta-kario-sdm845", "meta-kario-qcm6490")
MACHINE = os.path.join(abl_check.LAYER, "conf", "machine", "kario-qcm6490.conf")
BUILD_SH = os.path.join(abl_check.ABL, "files", "abl-build.sh")
DEFINE = "KARIO_ABL_ROTATE_CW"
QWERTY = "ref-qwerty-qcm6490-4g"
T9 = "ref-t9-qcm6490-4g"
FLIP = "ref-flip-qcm6490-4g"
KARIO = os.path.abspath(sys.argv.pop(1)) if __name__ == "__main__" and len(sys.argv) > 1 else None


def read(*p):
    with open(os.path.join(*p), encoding="utf-8") as f:
        return f.read()


class Data:
    def __init__(self, values):
        self.values = values

    def getVar(self, name):
        return self.values.get(name)


def rotate_skus():
    return abl_check.recipe_vars(MACHINE)["PHONE_ROTATE_SKUS"]


def cflags(sku, skus=None):
    """The recipe's ABL_ROTATE_CFLAGS as bitbake expands it for PHONE_SKU
    sku, the machine's PHONE_ROTATE_SKUS or skus."""
    value = abl_check.recipe_vars(abl_check.abl_recipe()["path"])["ABL_ROTATE_CFLAGS"]
    m = re.fullmatch(r"\$\{@(.*)\}", value)
    values = {"PHONE_SKU": sku, "PHONE_ROTATE_SKUS": rotate_skus() if skus is None else skus}
    return eval(m.group(1), {"d": Data(values)}) if m else value


def recipe():
    return re.sub(r"\\\n", " ", read(abl_check.abl_recipe()["path"]))


def rotation_patch():
    """The recipe's patches that name the define, and the one of them."""
    rec = abl_check.abl_recipe()
    named = [p for p in rec["patches"] if DEFINE in read(abl_check.ABL, "files", p)]
    return named, named[0] if len(named) == 1 else None


class Recipe(unittest.TestCase):
    def test_only_the_sideways_skus(self):
        self.assertEqual(rotate_skus().split(), [QWERTY])
        self.assertEqual(abl_check.abl_recipe()["rotate"], DEFINE)
        self.assertEqual(cflags(QWERTY), "-D" + DEFINE)
        for sku in (T9, FLIP, None, "", "oneplus-fajita-t9"):
            with self.subTest(sku=sku):
                self.assertEqual(cflags(sku), "")

    # A product's machine that requires this one appends its own SKU.
    def test_a_product_layers_sku(self):
        skus = rotate_skus() + " product-qwerty"
        self.assertEqual(cflags("product-qwerty", skus), "-D" + DEFINE)
        self.assertEqual(cflags(QWERTY, skus), "-D" + DEFINE)
        self.assertEqual(cflags(T9, skus), "")

    def test_the_build_and_its_hash_take_it(self):
        text = recipe()
        body = re.search(r"^do_compile \(\) \{\n(.*?)^\}", text, re.M | re.S).group(1)
        self.assertIn('ABL_CLANG_FLAGS="${ABL_ROTATE_CFLAGS}"', body)
        self.assertRegex(read(BUILD_SH), r'exec \$\{CLANG_BIN\}clang "\\\$@" .*\$\{ABL_CLANG_FLAGS:-\}')
        vardeps = " ".join(re.findall(r'^do_compile\[vardeps\] \+= "([^"]*)"', text, re.M)).split()
        self.assertIn("ABL_ROTATE_CFLAGS", vardeps)
        self.assertNotIn("PHONE_SKU", vardeps)
        # The T9, the QWERTY and the flip share the machine: the hash goes
        # by the define, not by the SKU, so the two without it share one ABL.
        self.assertRegex(text, r'(?m)^ABL_ROTATE_CFLAGS\[vardepvalue\] = "\$\{ABL_ROTATE_CFLAGS\}"$')
        self.assertEqual(abl_check.recipe_vars(abl_check.abl_recipe()["path"])["PACKAGE_ARCH"], "${MACHINE_ARCH}")


class Patch(unittest.TestCase):
    def test_it_changes_drawui_alone(self):
        named, patch = rotation_patch()
        self.assertEqual(len(named), 1, named)
        self.assertEqual({path for path, _, _, _ in abl_check.hunks(patch)}, {abl_check.DRAW_UI})
        for p in abl_check.abl_recipe()["patches"]:
            if p != patch:
                self.assertNotIn(abl_check.DRAW_UI, {path for path, _, _, _ in abl_check.hunks(p)}, p)

    # Without the define the T9's and the flip's ABL are built from ABL's
    # own DrawUI.c, blank lines aside (make abl-check compares the whole
    # file). The hunks in order, as a conditional may end in a later one.
    def test_without_the_define_the_hunks_are_abls_own(self):
        _, patch = rotation_patch()
        old, new = [], []
        for _, start, o, n in abl_check.hunks(patch):
            old += [f"@@ {start}"] + o
            new += [f"@@ {start}"] + n
        self.assertEqual(abl_check.code_lines(abl_check.preprocess(new, DEFINE, False)), abl_check.code_lines(old))
        self.assertNotEqual(abl_check.code_lines(abl_check.preprocess(new, DEFINE, True)), abl_check.code_lines(old))

    def test_with_the_define_the_menus_are_turned(self):
        src = abl_check.series_sources(abl_check.abl_recipe()["patches"])
        self.assertEqual(abl_check.check_rotation(src[abl_check.DRAW_UI], DEFINE), [])


# The canvas's code of the patch, a GOP whose Blt takes whole frames only,
# from (0, 0), and the panel's resolution as GetResolutionWidth and
# GetResolutionHeight take it from the GOP. The panel marked with its
# pixels' places is read into the canvas, the canvas marked with its own
# shown: the canvas's size, the canvas and the panel written out.
HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

typedef uint8_t UINT8;
typedef uint32_t UINT32;
typedef uintptr_t UINTN;
typedef UINTN EFI_STATUS;
typedef UINT8 BOOLEAN;
#define STATIC static
#define VOID void
#define TRUE 1
#define FALSE 0
#define EFI_SUCCESS 0
#define EFI_INVALID_PARAMETER 2
#define EFI_OUT_OF_RESOURCES 9
#define AllocatePool malloc

typedef struct {
  UINT8 Blue;
  UINT8 Green;
  UINT8 Red;
  UINT8 Reserved;
} EFI_GRAPHICS_OUTPUT_BLT_PIXEL;
typedef enum {
  EfiBltVideoFill,
  EfiBltVideoToBltBuffer,
  EfiBltBufferToVideo,
  EfiBltVideoToVideo
} EFI_GRAPHICS_OUTPUT_BLT_OPERATION;
typedef struct Gop EFI_GRAPHICS_OUTPUT_PROTOCOL;
struct Gop {
  EFI_STATUS (*Blt) (EFI_GRAPHICS_OUTPUT_PROTOCOL *, EFI_GRAPHICS_OUTPUT_BLT_PIXEL *,
                     EFI_GRAPHICS_OUTPUT_BLT_OPERATION, UINTN, UINTN, UINTN, UINTN, UINTN,
                     UINTN, UINTN);
};

static UINT32 PanelWidth, PanelHeight;
static EFI_GRAPHICS_OUTPUT_BLT_PIXEL *Video;

static EFI_STATUS
Blt (EFI_GRAPHICS_OUTPUT_PROTOCOL *This, EFI_GRAPHICS_OUTPUT_BLT_PIXEL *Buffer,
     EFI_GRAPHICS_OUTPUT_BLT_OPERATION Op, UINTN SourceX, UINTN SourceY, UINTN DestX,
     UINTN DestY, UINTN Width, UINTN Height, UINTN Delta)
{
  UINTN I;

  if (SourceX || SourceY || DestX || DestY || Width != PanelWidth || Height != PanelHeight ||
      Delta != PanelWidth * sizeof (*Buffer))
    return EFI_INVALID_PARAMETER;
  for (I = 0; I < (UINTN)PanelWidth * PanelHeight; I++) {
    if (Op == EfiBltVideoToBltBuffer)
      Buffer[I] = Video[I];
    else if (Op == EfiBltBufferToVideo)
      Video[I] = Buffer[I];
    else
      return EFI_INVALID_PARAMETER;
  }
  return EFI_SUCCESS;
}

static EFI_GRAPHICS_OUTPUT_PROTOCOL Gop = { Blt };
STATIC EFI_GRAPHICS_OUTPUT_PROTOCOL *GraphicsOutputProtocol = &Gop;

STATIC UINT32 GetResolutionWidth (VOID)
{
  return PanelWidth;
}

STATIC UINT32 GetResolutionHeight (VOID)
{
  return PanelHeight;
}

#include "canvas.c"

static EFI_GRAPHICS_OUTPUT_BLT_PIXEL
Mark (UINT32 X, UINT32 Y, UINT8 Tag)
{
  EFI_GRAPHICS_OUTPUT_BLT_PIXEL P = { X & 0xff, X >> 8, Y & 0xff, (Y >> 8) | Tag };
  return P;
}

int
main (int argc, char **argv)
{
  UINT32 X, Y, Width, Height;

  PanelWidth = atoi (argv[1]);
  PanelHeight = atoi (argv[2]);
  Video = malloc ((UINTN)PanelWidth * PanelHeight * sizeof (*Video));
  for (Y = 0; Y < PanelHeight; Y++)
    for (X = 0; X < PanelWidth; X++)
      Video[Y * PanelWidth + X] = Mark (X, Y, 0);
  Width = GetResolutionWidth ();
  Height = GetResolutionHeight ();
  if (ReadCanvas (Width, Height) != EFI_SUCCESS)
    return 2;
  fwrite (&Width, sizeof (Width), 1, stdout);
  fwrite (&Height, sizeof (Height), 1, stdout);
  fwrite (Canvas, sizeof (*Canvas), (UINTN)Width * Height, stdout);
  for (Y = 0; Y < Height; Y++)
    for (X = 0; X < Width; X++)
      Canvas[Y * Width + X] = Mark (X, Y, 0x80);
  if (ShowCanvas (Width, Height) != EFI_SUCCESS)
    return 3;
  fwrite (Video, sizeof (*Video), (UINTN)PanelWidth * PanelHeight, stdout);
  return 0;
}
"""

# Where a frame's pixel (x, y) lands on the panel, the frame height rows
# tall (kario's paint/src/kms.rs turned()).
TURNED = re.compile(r"pub fn turned\(x: usize, y: usize, height: usize\) -> \(usize, usize\) \{\s*"
                    r"\(height - 1 - y, x\)\s*\}")


def renderer(x, y, height):
    return (height - 1 - y, x)


def mark(x, y, tag):
    return bytes((x & 0xFF, x >> 8, y & 0xFF, (y >> 8) | tag))


def canvas_block(patch):
    """The patch's block under the define that holds the canvas's code."""
    for _, _, _, new in abl_check.hunks(patch):
        for i, line in enumerate(new):
            if re.match(rf"#\s*ifdef\s+{DEFINE}\b", line):
                depth = 0
                for j in range(i, len(new)):
                    depth += bool(re.match(r"\s*#\s*if", new[j])) - bool(re.match(r"\s*#\s*endif", new[j]))
                    if depth == 0:
                        block = new[i:j + 1]
                        if any(re.match(r"ReadCanvas\s*\(", l) for l in block):
                            return "\n".join(block) + "\n"
                        break
    return None


CC = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")


@unittest.skipUnless(CC, "no C compiler")
class Turn(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        _, patch = rotation_patch()
        block = canvas_block(patch) if patch else None
        if block is None:
            raise AssertionError("no block under the define with ReadCanvas in the patch")
        with open(os.path.join(cls.tmp, "canvas.c"), "w") as f:
            f.write(block)
        with open(os.path.join(cls.tmp, "harness.c"), "w") as f:
            f.write(HARNESS)
        cls.exe = os.path.join(cls.tmp, "turn")
        subprocess.run([CC, "-std=gnu11", "-O1", "-Wall", "-Werror", f"-D{DEFINE}", "-o", cls.exe,
                        os.path.join(cls.tmp, "harness.c")], check=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def turn(self, width, height):
        r = subprocess.run([self.exe, str(width), str(height)], capture_output=True)
        self.assertEqual(r.returncode, 0, "the canvas's Blt was refused")
        cw, ch = struct.unpack("=II", r.stdout[:8])
        canvas = r.stdout[8:8 + 4 * cw * ch]
        return cw, ch, canvas, r.stdout[8 + 4 * cw * ch:]

    # The QWERTY's 480x640 panel and a few odd sizes.
    def test_every_pixel_goes_where_the_renderer_puts_it(self):
        for width, height in ((480, 640), (3, 5), (1, 1), (7, 2)):
            with self.subTest(panel=(width, height)):
                cw, ch, canvas, video = self.turn(width, height)
                self.assertEqual((cw, ch), (height, width))
                self.assertEqual(len(video), 4 * width * height)
                want_canvas, want_video = bytearray(len(canvas)), bytearray(len(video))
                for y in range(ch):
                    for x in range(cw):
                        px, py = renderer(x, y, ch)
                        want_canvas[4 * (y * cw + x):4 * (y * cw + x) + 4] = mark(px, py, 0)
                        want_video[4 * (py * width + px):4 * (py * width + px) + 4] = mark(x, y, 0x80)
                self.assertEqual(canvas, bytes(want_canvas))
                self.assertEqual(video, bytes(want_video))

    # A 640x480 canvas on the QWERTY's panel: its top left corner is the
    # panel's top right, its bottom left the panel's top left (kms.rs's
    # own test of turned()).
    def test_the_corners(self):
        cw, ch, _, video = self.turn(480, 640)
        for (x, y), (px, py) in (((0, 0), (479, 0)), ((0, 479), (0, 0)), ((639, 479), (0, 639))):
            self.assertEqual(video[4 * (py * 480 + px):4 * (py * 480 + px) + 4], mark(x, y, 0x80))


@unittest.skipUnless(KARIO, "no kario checkout")
class Kario(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["KARIO_BSP_LAYERS"] = ":".join(os.path.join(TOP, l) for l in LAYERS)
        sys.path.insert(0, os.path.join(KARIO, "tools"))
        import sku
        cls.sku = sku

    def test_the_renderers_turn(self):
        self.assertRegex(read(KARIO, "paint", "src", "kms.rs"), TURNED)

    # The define by the variables of the SKU's own kas overlay (PHONE_SKU).
    def test_by_the_skus_kas_overlay(self):
        skus = {}
        for s in self.sku.names("skus"):
            r = self.sku.resolve(s)
            if r["board"].get("machine") == "kario-qcm6490":
                skus[s] = r
        self.assertLessEqual({T9, QWERTY, FLIP}, set(skus))
        for s, r in skus.items():
            with self.subTest(sku=s):
                values = dict(re.findall(r'^    ([A-Z_]+) = "([^"]*)"$', self.sku.kas(r), re.M))
                self.assertEqual(values.get("PHONE_SKU"), s)
                self.assertEqual(cflags(values.get("PHONE_SKU")), "-D" + DEFINE if r["rotate"] else "")


if __name__ == "__main__":
    unittest.main()
