#!/usr/bin/env python3
"""Test that the QCM6490 phones can drop UFS's CX vote in a system
suspend and keep waiting after an RPMh TX-done timeout, both off by
default, without a phone.

Item 18 of the 6T's fix collection (kernel/0005, kario's 39-oneplus-6t.md
§16.16): the UFS core turns its host's clocks off in ufshcd_suspend() but
leaves its OPP set, so a host still runtime active when the system
suspends keeps its OPP's required level on CX through the suspend (genpd
drops a device's level at its runtime suspend, not at a system suspend)
and the SoC never collapses CX. linux-yocto 6.18, the phones' kernel, has
the same core, and sc7280.dtsi gives the UFS host an OPP table whose OPPs
each require a CX level, through its power domain, the UFS GDSC, which
sc7280's GCC puts under CX. With the machine's PHONE_QCM6490_UFS_OPP = "1"
the kernel takes 0018, the collection's patch on 6.18.54; with
PHONE_QCM6490_RPMH_WAIT = "1" it takes 0019, the 6T's 0008 (RPMh keeps
waiting after a TX-done timeout; tests/rpmh-timeout-test.py); by default
neither, until a board's night (kario's 46-qcm6490-checklist.md §10.3) has
compared them.

Checked: the recipes (the machine's two switches, "0"; each patch in the
append only with its own switch, after the others; for kario-qcm6490
alone; the only patches of the layer touching their files, named by no
other layer); 0018 (the collection's, tests/ufsopp/item18-0005-*.patch,
its ufshcd.c changes those of the collection's, its new member described
in the struct's kernel-doc, on 6.18.54's files) applied to 6.18.54's
lines (tests/ufsopp/linux-yocto-6.18/) and built into tests/ufsopp/harness.c
with sc7280's UFS OPP table: without it a system suspend of a runtime
active host leaves CX at the host's level (nom, 256, from probe) with
its clocks off; with it at 0, the resume setting the OPP devfreq last
chose (or the highest) before the clocks; runtime suspend as before; a
failed drop or set leaving the next suspend or resume to do it. Given a
kario checkout: its kernel tree pin is the excerpts' commit. Given a
Linux tree at 6.18.54: the excerpts are its lines, 0018 applies to its
files exactly, and the core's callers, the platform glue's OPP table,
genpd's handling of a device's level, the OPP core's disabling of a
table and sc7280's UFS, GCC and CX nodes are as the harness has them.

    ufs-opp-test.py [<kario checkout>] [<linux tree>]
"""
import glob
import hashlib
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
SRC = os.path.join(HERE, "ufsopp")
EXCERPT = os.path.join(SRC, "linux-yocto-6.18")
QCM_LAYER = os.path.join(ROOT, "meta-kario-qcm6490")
QCM_MACHINE = os.path.join(QCM_LAYER, "conf", "machine", "kario-qcm6490.conf")
QCM_KERNEL = os.path.join(QCM_LAYER, "recipes-kernel", "linux")
QCM_APPEND = os.path.join(QCM_KERNEL, "linux-yocto_%.bbappend")
UFS_PATCH = "0018-scsi-ufs-drop-the-OPP-vote-in-ufshcd_suspend.patch"
RPMH_PATCH = "0019-soc-qcom-rpmh-keep-waiting-after-a-TX-done-timeout.patch"
SWITCHES = {UFS_PATCH: "PHONE_QCM6490_UFS_OPP", RPMH_PATCH: "PHONE_QCM6490_RPMH_WAIT"}
COLLECTION = os.path.join(SRC, "item18-0005-scsi-ufs-drop-the-OPP-vote-in-ufshcd_suspend.patch")
COLLECTION_BLOB = "d093daf9c5e4f0b4fcf948e2141f77c7d47db1b9"
COLLECTION_URL = "https://github.com/mojavemesa-lgtm/oneplus6t-pmos-fixes"
COLLECTION_REV = "b6e1e339e06a"
UFSHCD_C = "drivers/ufs/core/ufshcd.c"
UFSHCD_H = "include/ufs/ufshcd.h"
RPMH_C = "drivers/soc/qcom/rpmh.c"
# The excerpts: these lines of these files at the commit oe-core's
# linux-yocto_6.18.bb builds qemuarm64 from, at the openembedded-core
# kario's yocto/kas/phone-qemuarm64.yml pins.
QCM_VERSION = "6.18.54"
QCM_RECIPE = "meta/recipes-kernel/linux/linux-yocto_6.18.bb"
QCM_REV = "8372c22a7d24c8fa15b62e13c1b5524a94caf9dc"
EXCERPTS = {
    "ufshcd.c": (UFSHCD_C, [(1187, 1201), (10210, 10240), (10252, 10280)]),
    "ufshcd.h": (UFSHCD_H, [(948, 955), (1124, 1129)]),
}
# 0018's index lines: the files at QCM_REV and as it leaves them.
INDEX = [(UFSHCD_C, "87578e8824d2", "2e299537ec00"), (UFSHCD_H, "17fe07dac6a7", "23f15dc06350")]
# sc7280.dtsi's ufs_opp_table: core_clk's rate in MHz, the CX level required.
OPPS = {75: 64, 150: 128, 300: 256}
CYCLES = 100
CC = os.environ.get("CC", "cc")
KARIO = None
LINUX = None


def read(path):
    with open(path) as f:
        return f.read()


def recipe_var(text, name):
    m = re.search(r'^%s = "([^"]*)"' % re.escape(name), text, re.M)
    return m.group(1) if m else None


def code(text):
    """A recipe's lines without comments, continuations joined."""
    return re.sub(r"\\\n", " ", "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#")))


def patch_text(patch):
    return read(os.path.join(QCM_KERNEL, "files", patch))


def changed(text):
    return re.findall(r"(?m)^\+\+\+ b/(\S+)$", text)


def subject(text):
    """A patch's subject, unfolded."""
    m = re.search(r"(?m)^Subject: \[PATCH\] (.*(?:\n .*)*)", text)
    return m.group(1).replace("\n ", " ")


def indexes(text):
    """A patch's files with their blobs before and after."""
    return re.findall(r"(?m)^diff --git a/(\S+) b/\S+\nindex (\w+)\.\.(\w+) 100644$", text)


def file_changes(text, path):
    """A patch's removed and added lines of path, in order."""
    part = text[text.index("+++ b/%s\n" % path):]
    end = re.search(r"(?m)^(?:diff --git |--- a/)", part)
    return [l for l in (part[:end.start()] if end else part).splitlines()[1:]
            if l.startswith(("+", "-")) and not l.startswith("-- ")]


def evaluate(value, **values):
    """A value's ${@...} as bitbake expands it, d.getVar giving values."""
    class Data:
        def getVar(self, name):
            return values.get(name)
    return re.sub(r"\$\{@([^}]*)\}", lambda e: str(eval(e.group(1), {}, {"d": Data()})), value)


def machine_defaults():
    """The machine's switches (PHONE_QCM6490_* ??=) and their values."""
    return dict(re.findall(r'(?m)^(PHONE_QCM6490_\w+) \?\?= "([^"]*)"$', read(QCM_MACHINE)))


def applied(**values):
    """The kernel patches the machine's append applies, in order, values
    (local.conf's, a kas overlay's) over the machine's."""
    have = machine_defaults()
    have.update(values)
    out = []
    for v in re.findall(r'(?m)^SRC_URI:append:kario-qcm6490 = "(.*)"$', code(read(QCM_APPEND))):
        out += re.findall(r"file://(\S+\.patch)", evaluate(v, **have))
    return out


def named(text):
    """Every patch a recipe names, inline Python's whatever its condition."""
    return re.findall(r"file://([^\s'\";]+\.patch)", text)


def blob(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def file_blob(path):
    with open(path, "rb") as f:
        return blob(f.read())


def function(text, head):
    """The function whose definition starts with head, to its closing brace."""
    start = re.search(r"(?m)^%s[^;{]*\{" % re.escape(head), text).start()
    return text[start:text.index("\n}\n", start) + 3]


def callers(text, call):
    """The names of the functions in text that contain call."""
    out = set()
    for m in re.finditer(re.escape(call), text):
        prev = text.rfind("\n}\n", 0, m.start())
        out.add(re.search(r"(?m)^\w[\w\s*]*?\b(\w+)\(", text[prev + 1:m.start()]).group(1))
    return out


def kernel_version(tree):
    v = dict(re.findall(r"(?m)^(VERSION|PATCHLEVEL|SUBLEVEL) = (\d+)$", read(os.path.join(tree, "Makefile"))))
    return "%s.%s" % (v["VERSION"], v["PATCHLEVEL"]), v["SUBLEVEL"]


def apply(tree, patch):
    """patch's output as it applies the layer's patch to tree."""
    with open(os.path.join(QCM_KERNEL, "files", patch)) as f:
        out = subprocess.run(["patch", "-p1", "--forward", "--fuzz=0", "--no-backup-if-mismatch", "-d", tree],
                             stdin=f, capture_output=True, text=True)
    if out.returncode:
        raise AssertionError("%s does not apply: %s" % (patch, out.stdout + out.stderr))
    return out.stdout


def excerpt_tree(tmp, patched):
    """The excerpts at their paths under tmp, with 0018 or without; patch's
    output."""
    for name, (path, _) in EXCERPTS.items():
        os.makedirs(os.path.join(tmp, os.path.dirname(path)), exist_ok=True)
        shutil.copy(os.path.join(EXCERPT, name), os.path.join(tmp, path))
    return apply(tmp, UFS_PATCH) if patched else ""


def build(tmp, name, patched):
    """Builds harness.c with the ufshcd.c excerpt, with 0018 or without;
    returns the program."""
    tree = os.path.join(tmp, name)
    excerpt_tree(tree, patched)
    prog = os.path.join(tmp, name + "-harness")
    subprocess.run(shlex.split(CC) + ["-std=gnu11", "-O2", "-Wall", "-Wextra", "-Wno-unused-parameter",
                                      "-Wno-sign-compare", "-Werror",
                                      '-DUFSHCD_C="%s"' % os.path.join(tree, UFSHCD_C),
                                      "-o", prog, os.path.join(SRC, "harness.c")], check=True)
    return prog


def run(prog, *steps):
    """[(step, CX level, OPP rate in MHz or None, clocks on, [what was logged])]"""
    out = subprocess.run([prog, *steps], capture_output=True, text=True, timeout=30)
    if out.returncode != 0:
        raise AssertionError("harness exited %d: %s" % (out.returncode, out.stderr.strip()))
    lines = []
    for line in out.stdout.splitlines():
        m = re.fullmatch(r"([\w-]+): cx (\d+), opp (\d+|off), clocks (on|off)((?:; [^;]+)*)", line)
        opp = None if m.group(3) == "off" else int(m.group(3)) // 1000000
        lines.append((m.group(1), int(m.group(2)), opp, m.group(4) == "on", re.findall(r"; ([^;]+)", m.group(5))))
    return lines


class Recipes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.append = read(QCM_APPEND)

    def test_off_by_default(self):
        defaults = machine_defaults()
        for switch in SWITCHES.values():
            self.assertEqual(defaults.get(switch), "0", switch)
        base = applied()
        self.assertEqual(base, applied(**{s: "0" for s in SWITCHES.values()}))
        self.assertEqual(base, applied(**{s: None for s in SWITCHES.values()}))
        self.assertEqual([p for p in base if p in SWITCHES], [])

    def test_each_switch_takes_its_patch_alone_after_the_others(self):
        base = applied()
        for p, switch in SWITCHES.items():
            with self.subTest(switch=switch):
                self.assertEqual(applied(**{switch: "1"}), base + [p])
        self.assertEqual(applied(**{s: "1" for s in SWITCHES.values()}), base + list(SWITCHES))

    # Every switch of the machine on: every patch of the layer, each once,
    # those without a switch first (0023, a ramoops region, after 0013), each
    # group in the order of their numbers, these two in a row.
    def test_all_switches_take_every_patch(self):
        every = applied(**{s: "1" for s, v in machine_defaults().items() if v == "0"})
        base = applied()
        self.assertEqual(every[:len(base)], base)
        self.assertEqual(base, sorted(base))
        self.assertEqual(every[len(base):], sorted(every[len(base):]))
        i = every.index(UFS_PATCH)
        self.assertEqual(every[i:i + 2], list(SWITCHES))
        self.assertEqual(sorted(every), sorted(f for f in os.listdir(os.path.join(QCM_KERNEL, "files"))
                                               if f.endswith(".patch")))

    def test_each_named_once_under_its_switch(self):
        for p, switch in SWITCHES.items():
            lines = [l for l in code(self.append).splitlines() if p in l]
            self.assertEqual(lines, ["SRC_URI:append:kario-qcm6490 = \"${@' file://%s' if d.getVar('%s') == '1' "
                                     "else ''}\"" % (p, switch)])

    # QEMU's image builds the same linux-yocto without this append's lines.
    def test_for_the_machine_alone(self):
        self.assertEqual(set(re.findall(r"(?m)^SRC_URI(\S*) =", code(self.append))), {":append:kario-qcm6490"})

    def test_the_switches_are_the_machines(self):
        for switch in SWITCHES.values():
            users = []
            for path in glob.glob(os.path.join(ROOT, "meta-*", "**", "*"), recursive=True):
                if os.path.isfile(path) and not path.endswith(".patch"):
                    with open(path, "rb") as f:
                        if switch.encode() in f.read():
                            users.append(os.path.relpath(path, ROOT))
            self.assertEqual(sorted(users), sorted(os.path.relpath(p, ROOT) for p in (QCM_MACHINE, QCM_APPEND)))

    def test_no_other_layer_takes_them(self):
        users = []
        for path in glob.glob(os.path.join(ROOT, "meta-*", "**", "*"), recursive=True):
            if os.path.isfile(path) and not path.startswith(QCM_LAYER + os.sep):
                with open(path, "rb") as f:
                    data = f.read()
                users += [os.path.relpath(path, ROOT) for p in SWITCHES if p.encode() in data]
        self.assertEqual(users, [])

    def test_no_other_patch_of_the_layer_touches_their_files(self):
        files = {UFSHCD_C, UFSHCD_H, RPMH_C}
        others = [p for p in named(self.append) if p not in SWITCHES and files & set(changed(patch_text(p)))]
        self.assertEqual(others, [])
        self.assertEqual(changed(patch_text(UFS_PATCH)), [UFSHCD_C, UFSHCD_H])
        self.assertEqual(changed(patch_text(RPMH_PATCH)), [RPMH_C])


class Patch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = patch_text(UFS_PATCH)
        cls.head = cls.text.split("\n---\n")[0]
        cls.collection = read(COLLECTION)

    def test_the_collections_is_item_18s_0005(self):
        self.assertEqual(file_blob(COLLECTION), COLLECTION_BLOB)

    def test_it_is_the_collections(self):
        self.assertTrue(self.text.startswith("From 0000000000000000000000000000000000000000 Mon Sep 17 00:00:00 2001\n"))
        for field in ("From", "Date"):
            want = re.search(r"(?m)^%s: .*$" % field, self.collection).group(0)
            self.assertIn("\n%s\n" % want, self.head)
        self.assertEqual(subject(self.text), subject(self.collection))
        body = self.collection.split("\n\n", 1)[1].split("\n---\n")[0]
        self.assertIn("\n\n%s\n\n[ Kario: " % body, self.head)

    def test_its_kario_note(self):
        note = self.head[self.head.index("[ Kario: "):]
        self.assertIn("kernel/0005 of item 18", note)
        self.assertIn("%s at %s" % (COLLECTION_URL, COLLECTION_REV), note.replace("\n  ", " "))
        self.assertIn(SWITCHES[UFS_PATCH], note)
        self.assertTrue(self.head.endswith("]\nUpstream-Status: Pending"))
        self.assertNotRegex(self.head, r"(?m)^Signed-off-by:")
        self.assertNotRegex(self.text, r"[\u4e00-\u9fff]")

    def test_its_ufshcd_c_changes_are_the_collections(self):
        self.assertEqual(file_changes(self.text, UFSHCD_C), file_changes(self.collection, UFSHCD_C))
        self.assertEqual(re.findall(r"(?m)^@@ [^@]+ @@ (.*)$", self.text),
                         ["static int ufshcd_suspend(struct ufs_hba *hba)", "static int ufshcd_resume(struct ufs_hba *hba)",
                          "enum ufshcd_mcq_opr {", "struct ufs_hba {"])

    # The member the collection's adds, last in struct ufs_hba, described
    # in the struct's kernel-doc instead of beside it.
    def test_its_header_change(self):
        member = "+\tunsigned long opp_suspend_freq;"
        self.assertIn(member, file_changes(self.collection, UFSHCD_H))
        self.assertEqual(file_changes(self.text, UFSHCD_H),
                         ["+ * @opp_suspend_freq: OPP rate dropped in ufshcd_suspend(), restored in",
                          "+ * ufshcd_resume()", member])

    def test_on_6_18_54s_files(self):
        self.assertEqual(indexes(self.text), INDEX)


class Excerpt(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="ufs-opp-test.")
        cls.addClassCleanup(shutil.rmtree, cls.tmp)
        cls.out = excerpt_tree(os.path.join(cls.tmp, "patched"), True)
        cls.c = read(os.path.join(cls.tmp, "patched", UFSHCD_C))
        cls.h = read(os.path.join(cls.tmp, "patched", UFSHCD_H))

    def test_it_applies_without_fuzz(self):
        self.assertNotRegex(self.out, r"fuzz|FAILED|reject")

    # The drop after the clocks are off, the restore before they are on.
    def test_the_drop_follows_the_clocks_and_the_restore_precedes_them(self):
        suspend = function(self.c, "static int ufshcd_suspend(")
        self.assertLess(suspend.index("ret = ufshcd_setup_clocks(hba, false);"),
                        suspend.index("if (dev_pm_opp_set_rate(hba->dev, 0))"))
        self.assertLess(suspend.index("if (dev_pm_opp_set_rate(hba->dev, 0))"), suspend.index("ufshcd_vreg_set_lpm(hba);"))
        resume = function(self.c, "static int ufshcd_resume(")
        self.assertLess(resume.index("ret = ufshcd_vreg_set_hpm(hba);"),
                        resume.index("ret = ufshcd_opp_set_rate(hba, hba->opp_suspend_freq);"))
        self.assertLess(resume.index("ret = ufshcd_opp_set_rate(hba, hba->opp_suspend_freq);"),
                        resume.index("ret = ufshcd_setup_clocks(hba, true);"))

    def test_the_member_is_the_structs_last_and_documented(self):
        self.assertTrue(self.h.endswith("\tu64 dev_lvl_exception_id;\n\tunsigned long opp_suspend_freq;\n};\n\n/**\n"))
        self.assertIn(" * device level exception event.\n * @opp_suspend_freq: ", self.h)


class Opp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="ufs-opp-test.")
        cls.addClassCleanup(shutil.rmtree, cls.tmp)
        cls.pristine = build(cls.tmp, "pristine", False)
        cls.patched = build(cls.tmp, "patched", True)

    def assertClean(self, lines):
        self.assertEqual([(l[0], l[4]) for l in lines if l[4]], [], "logged")

    def test_probe_sets_the_highest_opp(self):
        for prog in (self.pristine, self.patched):
            self.assertEqual(run(prog, "probe"), [("probe", OPPS[300], 300, True, [])])

    # kernel/0005's case: the host runtime active when the system suspends.
    def test_without_it_a_system_suspend_keeps_cx_at_the_hosts_level(self):
        lines = run(self.pristine, "probe", "system-suspend")
        self.assertEqual(lines[-1], ("system-suspend", OPPS[300], 300, False, []))
        lines = run(self.pristine, "probe", "scale-75", "system-suspend")
        self.assertEqual(lines[-1], ("system-suspend", OPPS[75], 75, False, []))

    def test_with_it_a_system_suspend_drops_cx(self):
        for scale in ([], ["scale-75"], ["scale-150"], ["scale-300"]):
            with self.subTest(scale=scale):
                lines = run(self.patched, "probe", *scale, "system-suspend")
                self.assertEqual(lines[-1], ("system-suspend", 0, None, False, []))
                self.assertClean(lines)

    # The resume sets the OPP devfreq last chose, the highest before its
    # first choice, before the clocks.
    def test_a_system_resume_sets_the_opp_again(self):
        for scale, mhz in (([], 300), (["scale-75"], 75), (["scale-150"], 150), (["scale-75", "scale-300"], 300)):
            with self.subTest(scale=scale):
                lines = run(self.patched, "probe", *scale, "system-suspend", "system-resume")
                self.assertEqual(lines[-1], ("system-resume", OPPS[mhz], mhz, True, []))

    def test_without_devfreq_the_resume_sets_the_highest(self):
        lines = run(self.patched, "--no-devfreq", "probe", "system-suspend", "system-resume")
        self.assertEqual([l[1:] for l in lines], [(OPPS[300], 300, True, []), (0, None, False, []),
                                                  (OPPS[300], 300, True, [])])

    # genpd drops the level at a runtime suspend with the patch or without.
    def test_a_runtime_suspend_drops_cx_either_way(self):
        for prog in (self.pristine, self.patched):
            with self.subTest(patched=prog == self.patched):
                lines = run(prog, "probe", "scale-150", "runtime-suspend", "runtime-resume")
                self.assertEqual([(l[1], l[3]) for l in lines[-2:]], [(0, False), (OPPS[150], True)])
                self.assertEqual(lines[-1][2], 150)
                self.assertClean(lines)

    # A system suspend of a runtime suspended host leaves it as it is.
    def test_a_runtime_suspended_host_through_a_system_suspend(self):
        for prog in (self.pristine, self.patched):
            with self.subTest(patched=prog == self.patched):
                lines = run(prog, "probe", "scale-75", "runtime-suspend", "system-suspend", "system-resume",
                            "runtime-resume")
                self.assertEqual([(l[1], l[3]) for l in lines[2:]], [(0, False)] * 3 + [(OPPS[75], True)])
                self.assertClean(lines)

    def test_a_runtime_cycle_before_a_system_suspend(self):
        want = {self.pristine: OPPS[300], self.patched: 0}
        for prog, cx in want.items():
            with self.subTest(patched=prog == self.patched):
                lines = run(prog, "probe", "runtime-suspend", "runtime-resume", "system-suspend", "system-resume")
                self.assertEqual([(l[1], l[3]) for l in lines[-2:]], [(cx, False), (OPPS[300], True)])

    # The OPP core failing to drop: the suspend goes on with CX held, the
    # resume has nothing to set, the next suspend drops it.
    def test_a_failed_drop_is_left_to_the_next_suspend(self):
        lines = run(self.patched, "probe", "drop-fail", "system-suspend", "system-resume", "system-suspend")
        self.assertEqual([l[1:] for l in lines[2:]], [(OPPS[300], 300, False, []), (OPPS[300], 300, True, []),
                                                      (0, None, False, [])])

    # The OPP core failing to set: the resume fails with the clocks off,
    # its rate kept for the next.
    def test_a_failed_set_fails_the_resume_and_is_retried(self):
        lines = run(self.patched, "probe", "scale-75", "runtime-suspend", "set-fail", "runtime-resume",
                    "runtime-resume")
        self.assertEqual(lines[-2][1:], (0, None, False, ["UFS_EVT_RESUME_ERR -5", "ufshcd_resume returned -5"]))
        self.assertEqual(lines[-1][1:], (OPPS[75], 75, True, []))

    def test_cycles(self):
        cycle = ["scale-75", "system-suspend", "system-resume", "scale-300", "runtime-suspend", "system-suspend",
                 "system-resume", "runtime-resume", "scale-150", "runtime-suspend", "runtime-resume",
                 "system-suspend", "system-resume"]
        lines = run(self.patched, "probe", *cycle * CYCLES)
        self.assertClean(lines)
        self.assertEqual({(l[1], l[2]) for l in lines if l[0].endswith("suspend")}, {(0, None)})
        resumes = [(l[0], l[1], l[2]) for l in lines if l[0].endswith("resume")]
        self.assertEqual(resumes, [("system-resume", OPPS[75], 75), ("system-resume", 0, None),
                                   ("runtime-resume", OPPS[300], 300), ("runtime-resume", OPPS[150], 150),
                                   ("system-resume", OPPS[150], 150)] * CYCLES)
        held = run(self.pristine, "probe", *cycle * CYCLES)
        self.assertEqual([l[1] for l in held if l[0] == "system-suspend"],
                         [OPPS[75], 0, OPPS[150]] * CYCLES)


class Kario(unittest.TestCase):
    def setUp(self):
        if not KARIO:
            self.skipTest("no kario checkout")

    def test_its_kernel_tree_is_the_excerpts_commit(self):
        ks = read(os.path.join(KARIO, "tools", "kernel-src.py"))
        self.assertEqual(recipe_var(ks, "COMMIT"), QCM_REV,
                         "kario's linux-yocto moved: copy its lines into tests/ufsopp/linux-yocto-6.18/")
        self.assertEqual(recipe_var(ks, "RECIPE"), QCM_RECIPE)


class Qcm6490Tree(unittest.TestCase):
    def setUp(self):
        if not LINUX:
            self.skipTest("no Linux tree at 6.18 given")

    def source(self, path):
        return read(os.path.join(LINUX, path))

    def test_it_is_6_18_54(self):
        self.assertEqual(".".join(kernel_version(LINUX)), QCM_VERSION)

    def test_the_excerpts_are_the_trees_lines(self):
        for name, (path, ranges) in EXCERPTS.items():
            lines = self.source(path).splitlines(True)
            want = "\n".join("".join(lines[a - 1:b]) for a, b in ranges)
            self.assertTrue(read(os.path.join(EXCERPT, name)).endswith("\n\n" + want), name)

    def test_0018_applies_to_its_files_exactly(self):
        with tempfile.TemporaryDirectory() as tmp:
            for path in (UFSHCD_C, UFSHCD_H):
                os.makedirs(os.path.join(tmp, os.path.dirname(path)), exist_ok=True)
                shutil.copy(os.path.join(LINUX, path), os.path.join(tmp, path))
            self.assertNotRegex(apply(tmp, UFS_PATCH), r"offset|fuzz")
            for f, _, b in INDEX:
                self.assertTrue(file_blob(os.path.join(tmp, f)).startswith(b), f)

    # The harness's steps: the core's system and runtime PM, probe's OPP,
    # devfreq's.
    def test_the_core_calls_as_the_harness_does(self):
        text = self.source(UFSHCD_C)
        for pm in ("system_suspend", "system_resume"):
            body = function(text, "int ufshcd_%s(" % pm)
            skip = body.index("if (pm_runtime_suspended(hba->dev))\n\t\tgoto out;")
            self.assertLess(skip, body.index("ret = ufshcd_%s(hba);" % pm.split("_")[1]))
        # ufshcd_wl_shutdown()'s is at power-off.
        self.assertEqual(callers(text, "ufshcd_suspend(hba)"),
                         {"ufshcd_runtime_suspend", "ufshcd_system_suspend", "ufshcd_wl_shutdown"})
        self.assertEqual(callers(text, "ufshcd_resume(hba)"), {"ufshcd_runtime_resume", "ufshcd_system_resume"})
        self.assertEqual(callers(text, "ufshcd_opp_set_rate(hba, ULONG_MAX)"), {"ufshcd_init_clocks"})
        self.assertIn("ufshcd_opp_set_rate(hba, freq)", function(text, "static int ufshcd_scale_clks("))
        self.assertEqual(callers(text, "dev_pm_opp_set_rate("), set())
        self.assertNotRegex(self.source("drivers/ufs/host/ufs-qcom.c"), r"dev_pm_opp_set_rate|use_pm_opp = |initial_freq")
        self.assertNotIn("initial_freq", text)
        add = function(self.source("drivers/devfreq/devfreq.c"), "struct devfreq *devfreq_add_device(")
        self.assertIn("devfreq->previous_freq = profile->initial_freq;", add)

    def test_the_platform_glue_takes_the_opp_table(self):
        parse = function(self.source("drivers/ufs/host/ufshcd-pltfrm.c"), "static int ufshcd_parse_operating_points(")
        self.assertLess(parse.index("devm_pm_opp_of_add_table(dev)"), parse.index("hba->use_pm_opp = true;"))

    # genpd keeps a device's level across its runtime suspend and leaves it
    # through a system suspend.
    def test_genpd_drops_the_level_at_runtime_suspend_alone(self):
        pd = self.source("drivers/pmdomain/core.c")
        suspend = function(pd, "static int genpd_runtime_suspend(")
        self.assertLess(suspend.index("__genpd_runtime_suspend(dev)"),
                        suspend.index("gpd_data->rpm_pstate = genpd_drop_performance_state(dev);"))
        resume = function(pd, "static int genpd_runtime_resume(")
        self.assertLess(resume.index("genpd_restore_performance_state(dev, gpd_data->rpm_pstate);"),
                        resume.index("__genpd_runtime_resume(dev)"))
        self.assertIn("gpd_data->rpm_pstate = genpd_drop_performance_state(dev);",
                      resume[resume.index("__genpd_runtime_resume(dev)"):])
        for f in ("static int genpd_finish_suspend(", "static int genpd_finish_resume(",
                  "static void genpd_dev_pm_sync("):
            self.assertNotIn("performance_state", function(pd, f), f)
        # A device with one power domain is its OPP table's required
        # device: the required OPPs' levels are its own on that domain.
        self.assertIn("if (num_domains == 1) {\n\t\tret = genpd_set_required_opp_dev(dev, base_dev);",
                      function(pd, "static int __genpd_dev_pm_attach("))
        self.assertIn(".required_dev = dev,", function(pd, "static int genpd_set_required_opp_dev("))
        # The GDSC has no OPP table: its level is CX's.
        xlate = function(self.source("drivers/opp/core.c"), "int dev_pm_opp_xlate_performance_state(")
        self.assertIn("if (!src_table || !src_table->required_opp_count)\n\t\treturn pstate;", xlate)
        self.assertNotRegex(self.source("drivers/clk/qcom/gdsc.c"), r"set_performance_state|opp_table")
        self.assertIn("ret = pm_genpd_add_subdomain(pd_to_genpd(dev->pm_domain), &scs[i]->pd);",
                      self.source("drivers/clk/qcom/gdsc.c"))

    # dev_pm_opp_set_rate(dev, 0) drops the levels and disables the table;
    # setting an OPP again sets them even if it is the same.
    def test_the_opp_core_disables_and_sets_as_the_harness_does(self):
        core = self.source("drivers/opp/core.c")
        disable = function(core, "static int _disable_opp_table(")
        for s in ("if (!opp_table->enabled)\n\t\treturn 0;", "ret = _set_opp_level(dev, NULL);",
                  "ret = _set_required_opps(dev, opp_table, NULL, false);", "opp_table->enabled = false;"):
            self.assertIn(s, disable)
        set_opp = function(core, "static int _set_opp(")
        self.assertIn("if (unlikely(!opp))\n\t\treturn _disable_opp_table(dev, opp_table);", set_opp)
        self.assertIn("if (!forced && old_opp == opp && opp_table->enabled) {", set_opp)
        rate = function(core, "int dev_pm_opp_set_rate(")
        for s in ("struct dev_pm_opp *opp __free(put_opp) = NULL;", "if (target_freq) {",
                  "return _set_opp(dev, opp_table, opp, &freq, forced);"):
            self.assertIn(s, rate)

    def test_sc7280s_ufs_opps_require_cx_levels(self):
        dtsi = self.source("arch/arm64/boot/dts/qcom/sc7280.dtsi")
        node = dtsi[dtsi.index("ufs_mem_hc: ufshc@1d84000 {"):]
        node = node[:node.index("\n\t\t};\n")]
        self.assertIn("power-domains = <&gcc GCC_UFS_PHY_GDSC>;", node)
        self.assertNotIn("#power-domain-cells", node)
        # The node's own level, from its attach until probe sets the
        # highest OPP, which requires the same.
        self.assertIn("required-opps = <&rpmhpd_opp_nom>;", node[:node.index("ufs_opp_table")])
        self.assertIn("operating-points-v2 = <&ufs_opp_table>;", node)
        table = node[node.index("ufs_opp_table: opp-table {"):]
        opps = re.findall(r"opp-(\d+) \{\n\t+opp-hz = /bits/ 64 <(\d+)>,(?:[^}]*?)required-opps = <&rpmhpd_opp_(\w+)>;",
                          table)
        levels = {"low_svs": "LOW_SVS", "svs": "SVS", "nom": "NOM"}
        self.assertEqual([(int(hz) // 1000000, levels[l]) for _, hz, l in opps],
                         [(75, "LOW_SVS"), (150, "SVS"), (300, "NOM")])
        self.assertIn("#include <dt-bindings/power/qcom-rpmpd.h>\n", dtsi)
        self.assertIn("#include <dt-bindings/power/qcom,rpmhpd.h>\n", self.source("include/dt-bindings/power/qcom-rpmpd.h"))
        rpmpd = self.source("include/dt-bindings/power/qcom,rpmhpd.h")
        for mhz, name in ((75, "LOW_SVS"), (150, "SVS"), (300, "NOM")):
            self.assertRegex(rpmpd, r"(?m)^#define RPMH_REGULATOR_LEVEL_%s\s+%d$" % (name, OPPS[mhz]))
            self.assertRegex(dtsi, r"rpmhpd_opp_%s: opp\d+ \{\n\t+opp-level = <RPMH_REGULATOR_LEVEL_%s>;"
                             % (name.lower(), name))
        gcc = dtsi[dtsi.index("gcc: clock-controller@100000 {"):]
        self.assertIn("power-domains = <&rpmhpd SC7280_CX>;", gcc[:gcc.index("\n\t\t};\n")])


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
