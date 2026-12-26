#!/usr/bin/env python3
"""Test that every screen Kario's ABL draws fits, whole, the canvas it is
laid out on: on the QCM6490 QWERTY (abl-kario's patch 0011, the define
KARIO_ABL_ROTATE_CW) the 480x640 panel turned, a 640x480 canvas, 80
columns and 25 rows of the 8x19 glyph (Qualcomm's HORIZONTAL_MODE at scale
1; BIG_FACTOR strings twice that: 40 columns of 38-pixel rows). No board.

A screen (QcomModulePkg's FastbootMenu.c, UnlockMenu.c, VerifiedBootMenu.c)
draws its strings one under the other, each where the one above ended
(DrawUI.c's DrawMenu), and HiiStringToImage (MdeModulePkg's Font.c) wraps
each at its spaces: a row holds up to 80 glyphs, 79 and the space it breaks
at where more of the string follows. A string that would start below the
canvas is refused ("Check the CHAR_NUM_PERROW") and the screen stops there,
before it reads keys; rows past the bottom are cut; a row with no space to
wrap at ends its string, the rest not drawn. On the unlock confirmation or
the orange warning that hides part of a security message.

Checked, on the recipe's tag with its patches (fetched as abl_check.py
fetches it, into a cache of this user's, or ABL_SRC, a patched tree): every
screen (fastboot's menu with each option chosen, the unlock and relock
confirmations, the yellow, orange, red and EIO warnings, the yellow's and
orange's "press power key to continue", the options menu), laid out as
DrawUI.c lays it out and wrapped as Font.c wraps, ends on the canvas and
drops no text; the values fastboot's menu appends at their buffers' length.
The model is pinned to the tree: DrawUI.c's and Font.c's rules it follows,
and every DrawMenu call in QcomModulePkg is one it models, so a screen added
or changed fails here until the model has it. Model screens a row too long
and a word wider than a row fail. Given a kario checkout: every kario SKU on
the machine with a rotate, its display turned, is the QWERTY's canvas and
fits (--table shows the others', the T9's and the flip's, ABL as it was).

    qcm6490-abl-menus-test.py [kario checkout] [--table]

--table prints every screen's strings, rows and longest row instead.
"""
import collections
import fcntl
import os
import re
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOP = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(TOP, "scripts"))
import abl_check  # noqa: E402

LAYERS = ("meta-kario-qcom", "meta-kario-sdm845", "meta-kario-qcm6490")
TABLE = "--table" in sys.argv
if TABLE:
    sys.argv.remove("--table")
KARIO = os.path.abspath(sys.argv.pop(1)) if __name__ == "__main__" and len(sys.argv) > 1 else None

QWERTY = "ref-qwerty-qcm6490-4g"
# The QWERTY's panel (kario's sku/displays/dmt028.toml, portrait) and the
# canvas patch 0011 lays the menus out on, the panel turned.
PANEL = (480, 640)
CANVAS = (PANEL[1], PANEL[0])

LIB = "QcomModulePkg/Library/BootLib/"
DRAW_UI_H = "QcomModulePkg/Include/Library/DrawUI.h"
DEVICE_INFO_H = "QcomModulePkg/Include/Library/DeviceInfo.h"
GLYPHS_H = "MdePkg/Include/Uefi/UefiInternalFormRepresentation.h"
FONT_C = "MdeModulePkg/Universal/HiiDatabaseDxe/Font.c"
FASTBOOT = LIB + "FastbootMenu.c"
UNLOCK = LIB + "UnlockMenu.c"
VERIFIED = LIB + "VerifiedBootMenu.c"
FILES = (abl_check.DRAW_UI, DRAW_UI_H, DEVICE_INFO_H, GLYPHS_H, FONT_C, FASTBOOT, UNLOCK, VERIFIED)

# The functions that call DrawMenu and what they draw, in order; screens()
# models them. UpdateMsgBackground redraws an option in place.
DRAWS = {
    "UpdateFastbootOptionItem": ["FastbootLineInfo", "&mFastbootOptionTitle[OptionItem]", "FastbootLineInfo"],
    "FastbootMenuShowScreen": ["&mFastbootCommonMsgInfo[i]"],
    "UnlockMenuShowScreen": ["&OptionMenuInfo->Info.MsgInfo[i]"],
    "VerifiedBootOptionMenuShowScreen": ["&OptionMenuInfo->Info.MsgInfo[i]"],
    "VerifiedBootMenuUpdateShowScreen": ["MsgStrInfo"],
    "VerifiedBootMenuShowScreen": ["&mMenuMsgInfo[Type].WarningTitle", "&mMenuMsgInfo[Type].WarningMsg",
                                   "&mMenuMsgInfo[Type].UrlMsg", "OptionMenuInfo->Info.MsgInfo",
                                   "&mMenuMsgInfo[Type].Fingerprint"],
    "UpdateMsgBackground": ["target_msg_info"],
}
DRAW_CALL = re.compile(r"(?m)^[ \t]+(?:Status\s*=\s*)?DrawMenu\s*\(")

# What the model takes from DrawUI.c and Font.c.
RULES = [
    (abl_check.DRAW_UI, r"if \(TargetMenu->Location >= Height\) \{[^}]*EFI_ABORTED"),
    (abl_check.DRAW_UI, r"\*pHeight = RowInfoArraySize \* RowInfoArray\[0\]\.LineHeight;"),
    (abl_check.DRAW_UI, r"FontDisplayInfo, &BltBuffer, 0, /\* BltX \*/"),
    (abl_check.DRAW_UI, r"max_count = GetResolutionWidth \(\) / FontBaseWidth;"),
    (abl_check.DRAW_UI, r"MaxRow = GetResolutionHeight ?\(\) / FontBaseHeight;"),
    (abl_check.DRAW_UI, r"if \(GetResolutionWidth \(\) < GetResolutionHeight \(\)\) \{\s*return PORTRAIT_MODE;"),
    (abl_check.DRAW_UI, r"ScaleFactor1 = GetMaxFontCount \(\) / NumPerRow;\s*ScaleFactor2 = GetMaxRow \(\) / MaxRow;"),
    (abl_check.DRAW_UI, r"ScaleFactor = ScaleFactor1 > ScaleFactor2 \? ScaleFactor2 : ScaleFactor1;\s*"
                        r"if \(ScaleFactor < 2\) \{\s*ScaleFactor = 1;"),
    (abl_check.DRAW_UI, r"ScaleFactor = \(ARRAY_SIZE \(mFactorName\) - 1\) / MAX_FACTORTYPE;"),
    (abl_check.DRAW_UI, r"return ScaleFactor \* ScaleFactorType;"),
    (abl_check.DRAW_UI, r"case LINEATION:\s*StrAlignLeft \(TargetMenu->Msg, sizeof \(TargetMenu->Msg\), \"_\","),
    (abl_check.DRAW_UI, r"case ALIGN_LEFT:\s*case OPTION_ITEM:\s*StrAlignLeft \(TargetMenu->Msg, "
                        r"sizeof \(TargetMenu->Msg\), \" \","),
    (abl_check.DRAW_UI, r"if \(Max_x / factor > AsciiStrLen \(Msg\)\) \{\s*diff = Max_x / factor - AsciiStrLen \(Msg\);"),
    (FONT_C, r"MaxRowNum = \(UINT16\) \(\(Image->Height - BltY\) / Height\);"),
    (FONT_C, r"while \(LineWidth \+ BltX < Image->Width && StringPtr\[Index\] != 0\) \{"),
    (FONT_C, r"\(RowInfo\[RowIndex\]\.LineWidth \+ BltX > Image->Width \|\| StringPtr\[NextIndex\] != 0\)"),
    (FONT_C, r"if \(IsLineBreak \(StringPtr\[Index1\]\) > 0\) \{\s*LineBreak = TRUE;\s*"
             r"if \(Index1 > RowInfo\[RowIndex\]\.StartIndex\) \{\s*RowInfo\[RowIndex\]\.EndIndex = Index1 - 1;"),
    (FONT_C, r"if \(!LineBreak\) \{(?:\s*//[^\n]*)*\s*break;"),
    (FONT_C, r"case 0x000A:(?:\s*case 0x[0-9A-Fa-f]+:)*\s*return 0;"),
    (FONT_C, r"case 0x0020:(?:\s*case 0x[0-9A-Fa-f]+:|\s*//[^\n]*)*\s*return 1;"),
]

# Font.c's IsLineBreak: 0, a row ends; above 0, a row may end after it
# (the menus are ASCII: the space).
BREAKS = "\n\f\r"
SPACES = " "

# AVB 2's fingerprint of the user's key (GetCertFingerPrint): a SHA-256.
FINGERPRINT_BYTES = 32

Msg = collections.namedtuple("Msg", "text factor attribute")


def read(*p):
    with open(os.path.join(*p), encoding="utf-8", errors="replace") as f:
        return f.read()


def read_tree(tree):
    """FILES of a patched ABL tree, and every QcomModulePkg source that
    names DrawMenu."""
    src = {name: read(tree, name) for name in FILES}
    for d, _, names in os.walk(os.path.join(tree, "QcomModulePkg")):
        for n in names:
            path = os.path.join(d, n)
            if n.endswith(".c") and "DrawMenu" in read(path):
                src[os.path.relpath(path, tree)] = read(path)
    return src


def abl_sources():
    """The patched ABL's sources: ABL_SRC's tree, or the recipe's tag with
    its patches, fetched as abl_check.py fetches it into ABL_MENUS_WORK (a
    cache of this user's by default), under a lock: make test runs side by
    side. Skips where the tag cannot be fetched."""
    if os.environ.get("ABL_SRC"):
        return read_tree(os.environ["ABL_SRC"])
    work = os.environ.get("ABL_MENUS_WORK") or os.path.join(tempfile.gettempdir(), f"kario-abl-menus-{os.getuid()}")
    os.makedirs(work, exist_ok=True)
    rec = abl_check.abl_recipe()
    with open(os.path.join(work, "lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            return read_tree(abl_check.fetch(rec, work))
        except abl_check.CheckError as e:
            have = subprocess.run(["git", "-C", os.path.join(work, "edk2"), "rev-parse", "-q", "--verify",
                                   rec["rev"] + "^{commit}"], capture_output=True)
            if have.returncode == 0:
                raise
            raise unittest.SkipTest(f"no ABL tree: {e} (ABL_SRC names a patched one)")


def block(text, at):
    """text from the first brace at or after at to its match."""
    i = text.index("{", at)
    depth, j = 0, i
    while j < len(text):
        if text[j] == '"':
            j = re.compile(r'"(?:[^"\\]|\\.)*"').match(text, j).end()
            continue
        if text.startswith("/*", j):
            j = text.index("*/", j) + 2
            continue
        if text.startswith("//", j):
            j = text.index("\n", j)
            continue
        depth += {"{": 1, "}": -1}.get(text[j], 0)
        if depth == 0:
            return text[i:j + 1]
        j += 1
    raise ValueError(f"no brace to match the one at {i}")


def function(text, name):
    """The body of the function name defined in text."""
    lines = text.splitlines(keepends=True)
    at = abl_check.definition([line.rstrip("\n") for line in lines], name)
    if at is None:
        raise AssertionError(f"no {name}")
    return block(text, sum(len(line) for line in lines[:at]))


TOKEN = re.compile(r'\s+|/\*.*?\*/|//[^\n]*|"((?:[^"\\]|\\.)*)"|(\w+)|([{}\[\]=,])', re.S)
ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"', "'": "'"}


def tokens(text):
    out, i = [], 0
    while i < len(text):
        m = TOKEN.match(text, i)
        if not m:
            raise ValueError(f"not an initializer: {text[i:i + 30]!r}")
        i = m.end()
        if m.group(1) is not None:
            out.append(("s", re.sub(r"\\(.)", lambda e: ESCAPES[e.group(1)], m.group(1))))
        elif m.group(2):
            out.append(("w", m.group(2)))
        elif m.group(3):
            out.append(("p", m.group(3)))
    return out


def parse(toks, i=0):
    """A C initializer at toks[i]: a brace as a list of (its designator or
    None, value), adjacent strings joined, else the word; and the index
    after it."""
    if toks[i] == ("p", "{"):
        items, i = [], i + 1
        while toks[i] != ("p", "}"):
            key = None
            if toks[i] == ("p", "["):
                key, i = toks[i + 1][1], i + 4
            item, i = parse(toks, i)
            items.append((key, item))
            if toks[i] == ("p", ","):
                i += 1
        return items, i + 1
    if toks[i][0] == "s":
        text = ""
        while toks[i][0] == "s":
            text, i = text + toks[i][1], i + 1
        return text, i
    return toks[i][1], i + 1


def initializer(text, name):
    m = re.search(rf"\b{name}\s*\[\s*\]\s*=\s*\{{", text)
    if not m:
        raise AssertionError(f"no {name}[]")
    return parse(tokens(block(text, m.start())))[0]


def msg(items, c):
    """A MENU_MSG_INFO's initializer (Msg, ScaleFactorType, FgColor,
    BgColor, Attribute, ...) as a Msg; what it leaves out is zero."""
    values = [v for _, v in items]
    text = values[0][0][1] if values and values[0] else ""
    return Msg(text, c[values[1]] if len(values) > 1 else 0, values[4] if len(values) > 4 else "COMMON")


def set_menu_msg(body, c):
    """The Msg of the SetMenuMsgInfo call in body."""
    m = re.search(r'SetMenuMsgInfo\s*\(\s*\w+\s*,\s*"((?:[^"\\]|\\.)*)"\s*,\s*(\w+)\s*,[^,]+,[^,]+,\s*(\w+)', body)
    return Msg(m.group(1), c[m.group(2)], m.group(3))


def c_constants(text, enums=False):
    """text's #defines of a number and, with enums, its enums' values."""
    out = {m.group(1): int(m.group(2)) for m in re.finditer(r"(?m)^#define\s+(\w+)\s+(\d+)\s*$", text)}
    for body in re.findall(r"typedef\s+enum\s*\{(.*?)\}", text, re.S) if enums else ():
        n = 0
        for item in re.sub(r"/\*.*?\*/|//[^\n]*", "", body, flags=re.S).split(","):
            m = re.fullmatch(r"\s*(\w+)\s*(?:=\s*(\w+)\s*)?", item)
            if m:
                n = (int(m.group(2), 0) if m.group(2)[0].isdigit() else out[m.group(2)]) if m.group(2) else n
                out[m.group(1)] = n
                n += 1
    return out


def constants(src):
    c = c_constants(src[DRAW_UI_H], enums=True)
    for name in (DEVICE_INFO_H, GLYPHS_H, VERIFIED):
        c.update(c_constants(src[name]))
    names = block(src[abl_check.DRAW_UI], src[abl_check.DRAW_UI].index("mFactorName"))
    c["FACTOR_NAMES"] = max(int(n) for n in re.findall(r"\[(\d+)\]\s*=", names)) + 1
    return c


class Canvas:
    """DrawUI.c's layout on a canvas width x height: GetDisplayMode,
    GetMaxFontCount, GetMaxRow, GetFontScaleFactor."""

    def __init__(self, width, height, c):
        self.width, self.height = width, height
        self.glyph = (c["EFI_GLYPH_WIDTH"], c["EFI_GLYPH_HEIGHT"])
        self.landscape = width >= height
        per_row = c["CHAR_NUM_PERROW_HOR" if self.landscape else "CHAR_NUM_PERROW_POR"]
        max_row = c["MAX_ROW_FOR_HOR" if self.landscape else "MAX_ROW_FOR_POR"]
        self.columns, self.rows = width // self.glyph[0], height // self.glyph[1]
        scale = min(self.columns // per_row, self.rows // max_row)
        self.scale = 1 if scale < 2 else min(scale, (c["FACTOR_NAMES"] - 1) // c["MAX_FACTORTYPE"])

    def __str__(self):
        return (f"{self.width}x{self.height} canvas ({'landscape' if self.landscape else 'portrait'}): "
                f"{self.columns} columns and {self.rows} rows of the {self.glyph[0]}x{self.glyph[1]} glyph, "
                f"scale {self.scale}")


def hii_rows(text, cells):
    """The rows HiiStringToImage (Font.c) makes of text with
    EFI_HII_OUT_FLAG_WRAP on an image cells glyphs wide, and the text it
    does not draw: a row that ends with no space to wrap at ends it."""
    rows, i, n = [], 0, len(text)
    while i < n:
        start, width, brk = i, 0, False
        while width < cells and i < n:
            if text[i] in BREAKS:
                i, brk = i + 1, True
                break
            width, i = width + 1, i + 1
        nxt, end = i, i - 1
        if brk and end > 0:
            end -= 1
        if not brk and nxt < n:
            for j in range(end, start - 1, -1):
                if text[j] in SPACES:
                    brk, nxt = True, j + 1
                    if j > start:
                        end = j - 1
                    break
        rows.append(text[start:end + 1].rstrip(BREAKS))
        i = nxt
        if not brk:
            return rows, text[i:]
    return rows, ""


def padded(m, width):
    """ManipulateMenuMsg's text of m, rows width glyphs wide: a LINEATION
    filled with "_", ALIGN_LEFT and OPTION_ITEM with spaces, ALIGN_RIGHT
    pushed right."""
    fill = width - len(m.text)
    if fill <= 0:
        return m.text
    return {"LINEATION": m.text + "_" * fill, "ALIGN_LEFT": m.text + " " * fill,
            "OPTION_ITEM": m.text + " " * fill, "ALIGN_RIGHT": " " * fill + m.text}.get(m.attribute, m.text)


def layout(canvas, draws):
    """A screen's draws on canvas, each (Msg, None to be drawn where the one
    above ended or the index of an earlier draw it is drawn over): (Msg,
    top, its rows shown, its scale) of each drawn; and the problems."""
    shown, problems, tops, y, height = [], [], [], 0, 0
    for n, (m, at) in enumerate(draws):
        top = y if at is None else tops[at]
        tops.append(top)
        label = f"string {n + 1} ({m.text.strip()[:30]!r})"
        if top >= canvas.height:
            problems.append(f"{label} would start at y {top}, below the canvas ({canvas.height}): DrawMenu refuses "
                            "it and the screen stops there")
            break
        factor = canvas.scale * m.factor
        cell, line = canvas.glyph[0] * factor, canvas.glyph[1] * factor
        rows, lost = hii_rows(padded(m, canvas.columns // factor), -(-canvas.width // cell))
        if lost.strip():
            problems.append(f"{label}: a row with no space to wrap at ends it, {lost.strip()[:30]!r} not drawn")
        fit = -(-(canvas.height - top) // line)
        if len(rows) > fit:
            problems.append(f"{label}: {len(rows) - fit} of its rows past the bottom of the canvas")
            rows = rows[:fit]
        if top + len(rows) * line > canvas.height:
            problems.append(f"{label}: its last row cut at the bottom of the canvas")
        shown.append((m, top, rows, factor))
        # DrawMenu leaves the caller's Height as it was when it draws no row.
        if rows:
            height = len(rows) * line
        if at is None:
            y = top + height
    return shown, problems


def fingerprint(size, line_len, digest=FINGERPRINT_BYTES):
    """VerifiedBootMenu.c's GetDisplayOutPut of a digest's hex into a
    message of size bytes."""
    source = 2 * digest
    lines = -(-source // line_len)
    final = 5 * lines + source
    while final > size - 1:
        lines, final, source = lines - 1, final - (line_len + 5), source - line_len
    out = ""
    for n in range(lines):
        out += ("ID: " if n == 0 else "    ") + "f" * min(line_len, source - n * line_len) + "\n"
    return out


def fastboot_values(c):
    """What FastbootMenuShowScreen appends to its lines, by case: the names
    each case calls and the longest value they give (their buffers' length
    less the NUL, no space: it wraps worst)."""
    rsp, ver = c["MAX_RSP_SIZE"] - 1, c["MAX_VERSION_LEN"] - 1
    return {
        2: (("PRODUCT_NAME",), "p" * rsp),
        3: (("BoardHwPlatformName", "GetRootDeviceType"), "h" * rsp + " " + "d" * rsp),
        4: (("GetBootloaderVersion",), "b" * ver),
        5: (("GetRadioVersion",), "r" * ver),
        6: (("BoardSerialNum",), "s" * rsp),
        7: (("IsSecureBootEnabled",), "yes"),
        8: (("IsUnlocked",), "unlocked"),
    }


def screens(src):
    """Every screen ABL draws, by name: its draws (Msg, where) in order, as
    layout takes them."""
    c = constants(src)
    fb, vb = src[FASTBOOT], src[VERIFIED]
    out = {}
    line = set_menu_msg(function(fb, "UpdateFastbootOptionItem"), c)
    values = fastboot_values(c)
    common = [msg(v, c) for _, v in initializer(fb, "mFastbootCommonMsgInfo")]
    common = [m._replace(text=m.text + values[i][1]) if i in values else m for i, m in enumerate(common)]
    for _, v in initializer(fb, "mFastbootOptionTitle"):
        title = msg(v, c)
        out[f"fastboot, {title.text} chosen"] = [(m, None) for m in [line, title, line] + common]
    out["unlock confirmation"] = [(msg(v, c), None) for _, v in initializer(src[UNLOCK], "mUnlockMenuMsgInfo")]
    out["relock confirmation"] = [(msg(v, c), None) for _, v in initializer(src[UNLOCK], "mLockMenuMsgInfo")]
    fields = re.findall(r"MENU_MSG_INFO\s+(\w+);",
                        re.search(r"typedef struct \{(.*?)\}\s*WARNING_MENU_MSG_INFO;", vb, re.S).group(1))
    press = set_menu_msg(function(vb, "VerifiedBootMenuUpdateShowScreen"), c)
    for key, entry in initializer(vb, "mMenuMsgInfo"):
        w = dict(zip(fields, [msg(v, c) for _, v in entry] + [Msg("", 0, "COMMON")] * len(fields)))
        name = key.replace("DISPLAY_MENU_", "").lower() + " warning"
        draws = [(w[f], None) for f in ("WarningTitle", "WarningMsg", "UrlMsg", "NoticeMsg")]
        # VerifiedBootMenuShowScreen: the fingerprint on the yellow alone;
        # MenuKeysDetection's PowerKeyFunc: the yellow's and the orange's
        # notice redrawn when power is pressed.
        if key == "DISPLAY_MENU_YELLOW":
            draws.append((w["Fingerprint"]._replace(
                text=fingerprint(c["MAX_MSG_SIZE"], c["FINGERPRINT_LINE_LEN"])), None))
        out[name] = draws
        if key in ("DISPLAY_MENU_YELLOW", "DISPLAY_MENU_ORANGE"):
            out[name + ", power pressed"] = draws + [(press, 3)]
    out["options menu"] = [(msg(v, c), None) for _, v in initializer(vb, "mOptionMenuMsgInfo")]
    return out


def sku_canvases(c):
    """The canvas of every kario SKU on kario-qcm6490, and whether it is
    turned: its display, turned where it has a rotate (the define,
    KARIO_ABL_ROTATE_CW)."""
    os.environ["KARIO_BSP_LAYERS"] = ":".join(os.path.join(TOP, l) for l in LAYERS)
    sys.path.insert(0, os.path.join(KARIO, "tools"))
    import sku
    out = {}
    for s in sku.names("skus"):
        r = sku.resolve(s)
        if r["board"].get("machine") == "kario-qcm6490":
            w, h = r["display"]["width"], r["display"]["height"]
            out[s] = (Canvas(h, w, c), True) if r["rotate"] else (Canvas(w, h, c), False)
    return out


def table(canvas, all_screens):
    """Every screen on canvas: its rows used and longest row, then each
    string: where, scale, attribute, rows, its first row."""
    out = [str(canvas)]
    for name, draws in all_screens.items():
        shown, problems = layout(canvas, draws)
        bottom = max(top + len(rows) * canvas.glyph[1] * f for _, top, rows, f in shown)
        longest = max(len(r) * f for _, _, rows, f in shown for r in rows)
        source = max(len(piece) * f for m, _, _, f in shown for piece in m.text.split("\n"))
        out.append(f"{name}: {-(-bottom // canvas.glyph[1])} of {canvas.rows} rows, longest row {longest} of "
                   f"{canvas.columns} columns (longest line of its sources {source})"
                   + "".join(f"\n  PROBLEM: {p}" for p in problems))
        for m, top, rows, f in shown:
            out.append(f"  y {top:3}  x{f}  {m.attribute:<11} {len(rows)} rows, longest "
                       f"{max((len(r) for r in rows), default=0):2}: {(rows[0] if rows else '')[:60]!r}")
    return "\n".join(out)


# The tag's DrawUI.h and glyph, for the model's own tests.
TAG = {"CHAR_NUM_PERROW_POR": 45, "CHAR_NUM_PERROW_HOR": 80, "MAX_ROW_FOR_POR": 33, "MAX_ROW_FOR_HOR": 25,
       "EFI_GLYPH_WIDTH": 8, "EFI_GLYPH_HEIGHT": 19, "FACTOR_NAMES": 9, "MAX_FACTORTYPE": 2}
COMMON, BIG = 1, 2


class Hii(unittest.TestCase):
    def test_mandatory_breaks(self):
        self.assertEqual(hii_rows("\n\na\n\nb\n", 80), (["", "", "a", "", "b"], ""))
        self.assertEqual(hii_rows("g.co/ABH\n\n\n", 80), (["g.co/ABH", "", ""], ""))

    # A row takes 80 glyphs; where more follows it breaks at its last space.
    def test_wrap_at_the_last_space(self):
        self.assertEqual(hii_rows("abcd " * 20 + "end", 80), (["abcd " * 15 + "abcd", "abcd " * 4 + "end"], ""))
        self.assertEqual(hii_rows("a" * 70 + " " + "b" * 9 + "\nc", 80), (["a" * 70, "b" * 9, "c"], ""))
        self.assertEqual(hii_rows("x" * 80, 80), (["x" * 80], ""))

    def test_a_word_wider_than_a_row_ends_the_string(self):
        self.assertEqual(hii_rows("x" * 90 + "\nmore", 80), (["x" * 80], "x" * 10 + "\nmore"))


class Model(unittest.TestCase):
    def test_the_canvases(self):
        qwerty, t9 = Canvas(*CANVAS, TAG), Canvas(*PANEL, TAG)
        self.assertEqual((qwerty.landscape, qwerty.columns, qwerty.rows, qwerty.scale), (True, 80, 25, 1))
        self.assertEqual((t9.landscape, t9.columns, t9.rows, t9.scale), (False, 60, 33, 1))
        self.assertEqual(Canvas(1440, 2560, TAG).scale, 4)

    def test_padding(self):
        canvas = Canvas(*CANVAS, TAG)
        shown, problems = layout(canvas, [(Msg("__", COMMON, "LINEATION"), None), (Msg("START", BIG, "OPTION_ITEM"), None),
                                          (Msg("PRESS\n\n", COMMON, "ALIGN_LEFT"), None)])
        self.assertEqual(problems, [])
        self.assertEqual([(top, rows) for _, top, rows, _ in shown],
                         [(0, ["_" * 80]), (19, ["START" + " " * 35]), (57, ["PRESS", "", " " * 73])])

    # A warning in the unlock confirmation's shape, 25 rows: it fits; one
    # row more is cut, two more are refused; a fingerprint without spaces
    # wider than a row loses its end.
    def test_a_model_screen_too_long_fails(self):
        canvas = Canvas(*CANVAS, TAG)
        para = " ".join(["unlocking"] * 24)
        draws = [(Msg("<!>", BIG, "COMMON"), None), (Msg("\n\n" + para + "\n", COMMON, "COMMON"), None)]
        draws += [(Msg(f"line {n}", COMMON, "OPTION_ITEM"), None) for n in range(18)]
        shown, problems = layout(canvas, draws)
        self.assertEqual(problems, [])
        self.assertEqual(shown[-1][1] + 19, 475)
        _, problems = layout(canvas, draws + [(Msg("one more", COMMON, "COMMON"), None)])
        self.assertEqual(len(problems), 1)
        self.assertIn("last row cut", problems[0])
        _, problems = layout(canvas, draws + [(Msg("one", COMMON, "COMMON"), None), (Msg("two", COMMON, "COMMON"), None)])
        self.assertIn("DrawMenu refuses it", problems[-1])
        _, problems = layout(canvas, draws[:-2] + [(Msg("ID: " + "f" * 90, COMMON, "COMMON"), None)])
        self.assertEqual(len(problems), 1)
        self.assertIn("no space to wrap", problems[0])

    def test_the_fingerprint(self):
        self.assertEqual(fingerprint(256, 16), "".join(p + "f" * 16 + "\n" for p in ("ID: ", "    ", "    ", "    ")))
        self.assertEqual(fingerprint(256, 16, 256).count("\n"), 12)


class Menus(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.src = abl_sources()
        cls.c = constants(cls.src)
        cls.screens = screens(cls.src)

    def test_the_model_is_the_trees(self):
        for name, rule in RULES:
            with self.subTest(rule=rule):
                self.assertRegex(self.src[name], rule)
        self.assertEqual({k: self.c[k] for k in TAG}, TAG)

    def test_every_draw_is_modelled(self):
        for name, draws in DRAWS.items():
            src = next(t for p, t in self.src.items() if p.endswith(".c") and abl_check.definition(t.splitlines(), name)
                       is not None)
            with self.subTest(function=name):
                self.assertEqual(re.findall(r"\bDrawMenu\s*\(\s*([^,]+?)\s*,", function(src, name)), draws)
        calls = {p: len(DRAW_CALL.findall(t)) for p, t in self.src.items() if p.startswith("QcomModulePkg/")}
        self.assertEqual(sum(calls.values()), sum(len(d) for d in DRAWS.values()), calls)

    def test_fastboots_values(self):
        body = function(self.src[FASTBOOT], "FastbootMenuShowScreen")
        cases = re.split(r"\bcase\s+(\d+)\s*:", body)
        appended = {int(n): text for n, text in zip(cases[1::2], cases[2::2]) if "AsciiStrnCatS" in text}
        values = fastboot_values(self.c)
        self.assertEqual(set(appended), set(values))
        for n, (names, _) in values.items():
            for name in names:
                self.assertIn(name, appended[n], n)

    def test_the_screens(self):
        self.assertEqual(len([s for s in self.screens if s.startswith("fastboot")]), 6)
        self.assertLessEqual({"unlock confirmation", "relock confirmation", "yellow warning", "orange warning",
                              "red warning", "eio warning", "yellow warning, power pressed",
                              "orange warning, power pressed", "options menu"}, set(self.screens))

    def test_every_screen_fits_the_qwerty(self):
        canvas = Canvas(*CANVAS, self.c)
        self.assertEqual((canvas.columns, canvas.rows, canvas.scale), (80, 25, 1))
        for name, draws in self.screens.items():
            with self.subTest(screen=name):
                self.assertEqual(layout(canvas, draws)[1], [])

    # The SKUs the define turns; the others keep ABL as it was (--table
    # shows theirs).
    @unittest.skipUnless(KARIO, "no kario checkout")
    def test_every_turned_skus_screens_fit(self):
        canvases = sku_canvases(self.c)
        self.assertEqual((canvases[QWERTY][0].width, canvases[QWERTY][0].height, canvases[QWERTY][1]), (*CANVAS, True))
        for s, (canvas, turned) in canvases.items():
            if not turned:
                continue
            for name, draws in self.screens.items():
                with self.subTest(sku=s, screen=name):
                    self.assertEqual(layout(canvas, draws)[1], [])


if __name__ == "__main__":
    if TABLE:
        src = abl_sources()
        c = constants(src)
        for s, (canvas, _) in (sku_canvases(c) if KARIO else {QWERTY: (Canvas(*CANVAS, c), True)}).items():
            print(f"== {s}: {table(canvas, screens(src))}\n")
        sys.exit(0)
    unittest.main()
