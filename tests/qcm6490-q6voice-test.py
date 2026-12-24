#!/usr/bin/env python3
"""Test the QCM6490 reference phones' call path in their kernel, without a
kernel tree: meta-kario-qcm6490's linux-yocto 6.18 takes sc7280-mainline's
q6voice set (patch 0002: the tag's files, but for q6voice-dai.c's SENARY
MI2S lines, a port 6.18's q6afe lacks, and the APR callback's argument,
not const in 6.18), a voice mixer on
RX_CODEC_DMA_RX_0, the earpiece's port (0003), the 6T's port follow (0004)
and, in the carriers' tree, the ADSP's voice services and the VoiceMMode1
front end (0005); phone-qcm6490.cfg builds q6voice as modules.

Checked: the append applies the patches after the carriers' trees, for
the machine only, as mails git am takes, each naming where it comes from;
0002's files are the tag's (their blobs, the callback's const put back
where 6.18 needs it gone) and 0004's change is the 6T's;
q6voice is a module that PHONE_KERNEL_KCONFIG does not hold; every voice
control the UCM profile writes is a control of q6voice-dai.c as patched,
routed from the voice to its port; q6voice-dai.c routes only to its own
widgets and to q6afe-dai widgets 6.18 has; sc7280-mainline's q6voice.c
with 0004, driven by the 6T's harness (tests/q6voice, whose port numbers
q6voice.c only passes on), restarts a call on a port change as the 6T's
does, and without 0004 the call stays on the earpiece; in both carriers'
trees VoiceMMode1 is the fourth link, the machine's Q6VOICED_PCM, after
the unchanged three of media, and the voice services are on the ADSP's
APR; given a kario checkout, the 6T's and QEMU's kas files do not take the
layer. The kernel build, the image's modules and the dtbs are checked on
a build host. Fails on 5ac1a65 (no q6voice).

    qcm6490-q6voice-test.py [kario checkout]
"""
import hashlib
import importlib.util
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
LAYER = os.path.join(os.path.dirname(HERE), "meta-kario-qcm6490")
MACHINE = os.path.join(LAYER, "conf", "machine", "kario-qcm6490.conf")
KERNEL = os.path.join(LAYER, "recipes-kernel", "linux")
UCM = os.path.join(LAYER, "recipes-bsp", "alsa-ucm-conf-qcm6490", "files", "ucm2", "Kario", "qcm6490")
SDM845_PATCH = os.path.join(os.path.dirname(HERE), "meta-kario-sdm845", "recipes-kernel", "linux", "files",
                            "0001-ASoC-qcom-q6voice-Follow-a-port-change-during-a-call.patch")
TREES = "0001-arm64-dts-qcom-Add-Kario-s-QCM6490-reference-phones.patch"
SET, MIXER, FOLLOW, VOICE_DT = PATCHES = [
    "0002-ASoC-qcom-qdsp6-Add-q6voice-the-ADSP-s-voice-service.patch",
    "0003-ASoC-qcom-q6voice-dai-Add-a-voice-mixer-on-RX_CODEC_.patch",
    "0004-ASoC-qcom-q6voice-Follow-a-port-change-during-a-call.patch",
    "0005-arm64-dts-qcom-qcm6490-kario-Add-the-ADSP-s-voice-se.patch",
]
QDSP6 = "sound/soc/qcom/qdsp6/"
DAI, VOICE = QDSP6 + "q6voice-dai.c", QDSP6 + "q6voice.c"
DTS = "arch/arm64/boot/dts/qcom/"
DTSI = DTS + "qcm6490-kario.dtsi"
BOARDS = {"qcm6490-ref": DTS + "qcm6490-kario-ref.dts", "qcm6490-flip": DTS + "qcm6490-kario-flip.dts"}
KARIO = (os.path.abspath(sys.argv.pop(1))
         if __name__ == "__main__" and len(sys.argv) > 1 and not sys.argv[1].startswith("-") else None)
CC = os.environ.get("CC", "cc")

# sc7280-mainline's tag 0002 takes the set from, and each file's blob there.
# Kconfig and qdsp6/Makefile end as the tag has them: 6.18's differ from
# them only by q6voice's lines.
SOURCE_TAG, SOURCE_REV = "v7.2.9-sc7280", "0ccea71930dbc8e32344a41be96944db4215c3c3"
SOURCE_BLOBS = {
    "include/dt-bindings/sound/qcom,q6voice.h": "825bf7d47fe316fb5c2092081a5b86dbde595203",
    "sound/soc/qcom/Kconfig": "63a7ef1887d93e77739b2e449e74eb5c31f1dfd7",
    QDSP6 + "Makefile": "940b9ec19694ef06348ff77bc79fb947040b26bb",
    QDSP6 + "q6cvp.c": "d87849b6dc992fd16897edffc93c3bc26a780aa4",
    QDSP6 + "q6cvp.h": "aad99eb9e95def03035bd9fca01d31624418d1d9",
    QDSP6 + "q6cvs.c": "440715870a04cf84a86cf3dc4b123759d5c4d521",
    QDSP6 + "q6cvs.h": "5c204682c764962b2e16634a2210389753923d05",
    QDSP6 + "q6mvm.c": "ace0d9ca302572e7976de2a5fa05eb59c3364940",
    QDSP6 + "q6mvm.h": "51279eddb89b66d1ab5b5719cf88d17287597250",
    QDSP6 + "q6voice.c": "bb27cb7c0d0b82f9cc4f19a4d82b359b46509430",
    QDSP6 + "q6voice.h": "3d002a9a5a2773fae916a01fe395bc964140bd64",
}
# The files 0002 changes for 6.18, whose APR callbacks take a struct
# apr_resp_pkt that is not const: the tag's blob once that is undone.
ADAPTED = {
    QDSP6 + "q6voice-common.c": "e0a5e4eea84e3680f2e0bb88c0da0e311fc6a003",
    QDSP6 + "q6voice-common.h": "48735a935c3fbb7af9fe5283771711b234229df7",
}
CALLBACK = ("q6voice_common_callback(struct apr_device *adev, struct apr_resp_pkt *data)",
            "q6voice_common_callback(struct apr_device *adev, const struct apr_resp_pkt *data)")
# The q6afe-dai widgets of linux-yocto 6.18 (v6.18/standard/base at
# qemuarm64's SRCREV, 8372c22a7d24) that q6voice-dai.c routes to; it has no
# SEN_MI2S_RX or SEN_MI2S_TX. A route to a widget the card does not have
# fails the card's probe.
Q6AFE_WIDGETS = {"PRI_MI2S_RX", "SEC_MI2S_RX", "TERT_MI2S_RX", "QUAT_MI2S_RX", "QUIN_MI2S_RX",
                 "PRI_MI2S_TX", "SEC_MI2S_TX", "TERT_MI2S_TX", "QUAT_MI2S_TX", "QUIN_MI2S_TX",
                 "TX_CODEC_DMA_TX_1", "TX_CODEC_DMA_TX_2", "TX_CODEC_DMA_TX_3", "TX_CODEC_DMA_TX_4",
                 "RX_CODEC_DMA_RX_0"}
# The modules the image gets (kernel-module-<name>, phone-modsig-check).
MODULES = {"q6voice", "q6voice-dai", "q6voice-common", "q6mvm", "q6cvs", "q6cvp"}
# The APR services 0005 adds (6.18's qcom,apr.yaml: service@<id>).
SERVICES = {"q6mvm": ("9", "qcom,q6mvm", "APR_SVC_ADSP_MVM"), "q6cvs": ("a", "qcom,q6cvs", "APR_SVC_ADSP_CVS"),
            "q6cvp": ("b", "qcom,q6cvp", "APR_SVC_ADSP_CVP")}
# The UCM profile's q6voice controls: the voice mixers of q6voice-dai.c.
VOICE_CONTROL = re.compile(r"Voice Mixer|^VoiceMMode1 |^CS-Voice ")


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_")[:-3], os.path.join(HERE, name))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


carrier = load("qcm6490-carrier-dt-test.py")
sdm845 = load("q6voice-test.py")


def read(*p):
    with open(os.path.join(*p), encoding="utf-8") as f:
        return f.read()


def patch(name):
    return read(KERNEL, "files", name)


def diffs(text):
    """A patch's files, path: its diff."""
    return {d.split("\n", 1)[0].split(" b/", 1)[1]: d for d in re.split(r"(?m)^diff --git ", text)[1:]}


def created(name):
    """The files a patch creates, path: their text."""
    out = {}
    for path, d in diffs(patch(name)).items():
        head, _, body = d.partition("\n@@")
        if "\nnew file mode " in head:
            out[path] = "".join(l[1:] + "\n" for l in body.split("\n", 1)[1].splitlines() if l.startswith("+"))
    return out


def blob(text):
    """A file's git blob id."""
    data = text.encode()
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def changes(text):
    """A diff's removed and added lines, in order."""
    return [l for l in text.splitlines() if l.startswith(("+", "-")) and not l.startswith(("+++", "---"))]


def apply(tmp, files, patches):
    """Writes files (path: text) under tmp, applies patches; returns the files as patched."""
    for path, text in files.items():
        os.makedirs(os.path.dirname(os.path.join(tmp, path)), exist_ok=True)
        with open(os.path.join(tmp, path), "w", encoding="utf-8") as f:
            f.write(text)
    for p in patches:
        with open(os.path.join(KERNEL, "files", p)) as f:
            subprocess.run(["patch", "-p1", "--quiet", "--forward", "--no-backup-if-mismatch", "-d", tmp],
                           stdin=f, check=True)
    return {path: read(tmp, path) for path in files}


def controls(dai):
    """q6voice-dai.c's controls as ALSA names them (a mixer's are "<widget>
    <control>"): (the port or path, the path)."""
    arrays = {name: re.findall(r'SOC_SINGLE_EXT\("([^"]+)", (\w+), (\w+),', body)
              for name, body in re.findall(r"static const struct snd_kcontrol_new (\w+)\[\] = \{(.*?)\n\};", dai, re.S)}
    out = {ctl: (reg, shift) for ctl, reg, shift in arrays.pop("q6voice_kcontrols")}
    for widget, array in re.findall(r'SND_SOC_DAPM_MIXER\("([^"]+)", SND_SOC_NOPM, 0, 0,\s*(\w+),', dai):
        for ctl, reg, shift in arrays[array]:
            out[f"{widget} {ctl}"] = (reg, shift)
    return out


def widgets(dai):
    return set(re.findall(r'SND_SOC_DAPM_(?:AIF_IN|AIF_OUT|MIXER)\("([^"]+)"', dai))


def routes(dai):
    """q6voice-dai.c's routes: (sink, control or None, source)."""
    body = re.search(r"q6voice_dapm_routes\[\] = \{(.*?)\n\};", dai, re.S).group(1)
    return {(sink, None if ctl == "NULL" else ctl.strip('"'), src)
            for sink, ctl, src in re.findall(r'\{ "([^"]+)",\s*(NULL|"[^"]+"),\s*"([^"]+)" \}', body)}


def ucm_controls():
    """The q6voice controls the UCM profile writes."""
    names = set()
    for f in os.listdir(UCM):
        names |= set(re.findall(r"""cset "name='([^']+)' """, read(UCM, f)))
    return {n for n in names if VOICE_CONTROL.search(n)}


def dai_links(dtsi, dts):
    """A board's sound card's dai-links in the order dtc merges them (the
    .dtsi's first): (link-name, the cpu's sound-dai, the codec's or None)."""
    out = []
    for src in (dtsi, dts):
        for body in carrier.blocks(src, "&sound"):
            for _, link in carrier.named_blocks(body, r"[\w-]+-dai-link"):
                dai = [(m := re.search(rf"(?:^|[;{{}}] ?){n} \{{ sound-dai = ([^;]+);", link)) and m.group(1)
                       for n in ("cpu", "codec")]
                out.append((re.search(r'link-name = "([^"]+)";', link).group(1), *dai))
    return out


def build(tmp, name, q6voice_c, q6voice_h):
    """Builds the 6T's harness with this q6voice.c; returns the program."""
    tree = os.path.join(tmp, name)
    src = os.path.join(tree, VOICE)
    fakes = os.path.join(tree, "fakes")
    os.makedirs(os.path.dirname(src))
    os.makedirs(fakes)
    with open(src, "w") as f:
        f.write(q6voice_c)
    for f in ("fake-kernel.h", "harness.c"):
        shutil.copy(os.path.join(sdm845.SRC, f), fakes)
    with open(os.path.join(fakes, "q6voice.h"), "w") as f:
        f.write(q6voice_h)
    include = os.path.join(tree, "include")
    for h in re.findall(r'^#include [<"]([^>"]+)[>"]', q6voice_c, re.M):
        os.makedirs(os.path.dirname(os.path.join(include, h)), exist_ok=True)
        with open(os.path.join(include, h), "w") as f:
            f.write('#include "fake-kernel.h"\n')
    prog = os.path.join(tmp, name + "-harness")
    subprocess.run(shlex.split(CC) + ["-std=gnu11", "-O2", "-Wall", "-Wextra", "-Wno-unused-parameter", "-Werror",
                    "-Dkzalloc(size,gfp)=calloc(1,(size))", "-I", include, "-I", fakes, "-o", prog, src,
                    os.path.join(fakes, "harness.c")], check=True)
    return prog


class Append(unittest.TestCase):
    def test_the_machine_applies_the_patches_after_the_trees(self):
        append = carrier.bb(read(KERNEL, "linux-yocto_%.bbappend"))
        uris = re.findall(r'(?m)^SRC_URI(\S*) = "([^"]*)"$', append)
        self.assertEqual({o for o, _ in uris}, {":append:kario-qcm6490"})
        patches = [u[len("file://"):] for _, v in uris for u in v.split() if u.endswith(".patch")]
        self.assertEqual(patches[:len(PATCHES) + 1], [TREES] + PATCHES)
        for p in PATCHES:
            self.assertTrue(os.path.isfile(os.path.join(KERNEL, "files", p)), p)

    # kernel-yocto applies a layer's patches with git am (kgit-s2q).
    def test_mails_git_am_takes_naming_their_source(self):
        for p in PATCHES:
            with self.subTest(patch=p):
                text = patch(p)
                self.assertRegex(text, r"\AFrom [0-9a-f]{40} Mon Sep 17 00:00:00 2001\n"
                                       r"From: The Kario Authors <dev@kario\.invalid>\nDate: .+\nSubject: \[PATCH\] ")
                self.assertRegex(text, r"(?m)^Upstream-Status: (Pending|Inappropriate \[.+\])$")
                self.assertNotRegex(text, r"[\u4e00-\u9fff]")
        body = " ".join(patch(SET).split("\n---\n", 1)[0].split())
        for word in ("sc7280-mainline", SOURCE_TAG, SOURCE_REV, "Stephan Gerhold", "SENARY"):
            self.assertIn(word, body)
        self.assertIn("RX_CODEC_DMA_RX_0 Voice Mixer VoiceMMode1", " ".join(patch(MIXER).split()))
        self.assertIn("meta-kario-sdm845", patch(FOLLOW))

    def test_each_patch_changes_its_files(self):
        self.assertEqual(set(diffs(patch(SET))), set(SOURCE_BLOBS) | set(ADAPTED) | {DAI})
        self.assertEqual(set(diffs(patch(MIXER))), {DAI})
        self.assertEqual(set(diffs(patch(FOLLOW))), {VOICE})
        self.assertEqual(set(diffs(patch(VOICE_DT))), {DTSI})

    def test_the_set_is_the_tags(self):
        d = diffs(patch(SET))
        for path, tag in SOURCE_BLOBS.items():
            with self.subTest(path=path):
                self.assertRegex(d[path], rf"(?m)^index [0-9a-f]{{7}}\.\.{tag[:7]}\b")
        files = created(SET)
        for path, tag in ADAPTED.items():
            with self.subTest(path=path):
                self.assertEqual(files[path].count(CALLBACK[0]), 1)
                self.assertEqual(blob(files[path].replace(*CALLBACK)), tag)
        self.assertNotRegex(files[DAI], r"SEN_|SENARY")

    def test_the_follow_is_the_6ts(self):
        self.assertEqual(changes(patch(FOLLOW).split("\n---\n", 1)[1]),
                         changes(read(SDM845_PATCH).split("\n---\n", 1)[1]))


class Config(unittest.TestCase):
    def test_q6voice_is_a_module_of_the_fragment(self):
        cfg = read(KERNEL, "files", "phone-qcm6490.cfg")
        self.assertIn("\nCONFIG_SND_SOC_QDSP6_Q6VOICE=m\n", cfg)
        self.assertNotIn("Q6VOICE", carrier.var(read(MACHINE), "PHONE_KERNEL_KCONFIG"))

    def test_kconfig_and_makefile(self):
        d = diffs(patch(SET))
        kconfig = "".join(l[1:] + "\n" for l in changes(d["sound/soc/qcom/Kconfig"]) if l.startswith("+"))
        self.assertIn("config SND_SOC_QDSP6_Q6VOICE_DAI\n\ttristate\n", kconfig)
        self.assertIn('config SND_SOC_QDSP6_Q6VOICE\n\ttristate "QDSP6 Q6Voice audio driver"\n'
                      "\tdepends on SND_SOC_QDSP6\n\tselect SND_SOC_QDSP6_Q6VOICE_DAI\n", kconfig)
        made = set()
        for line in changes(d[QDSP6 + "Makefile"]):
            m = re.fullmatch(r"\+obj-\$\(CONFIG_SND_SOC_QDSP6_Q6VOICE(?:_DAI)?\) \+= (.+)", line)
            made |= {o[:-2] for o in m.group(1).split()}
        self.assertEqual(made, MODULES)


class Card(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="qcm6490-q6voice-test.")
        cls.dai = apply(os.path.join(cls.tmp, "card"), {DAI: created(SET)[DAI]}, [MIXER])[DAI]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def test_the_profiles_controls_are_the_cards(self):
        used, ctls = ucm_controls(), controls(self.dai)
        self.assertIn("RX_CODEC_DMA_RX_0 Voice Mixer VoiceMMode1", used)
        self.assertLessEqual(used, set(ctls))

    # Each control the profile writes sets its port for VoiceMMode1's path
    # (q6voice_set_port) and connects the voice to that port's back end.
    def test_the_profiles_controls_route_the_call(self):
        ctls, rs = controls(self.dai), routes(self.dai)
        for name in ucm_controls():
            with self.subTest(control=name):
                port, path = ctls[name]
                self.assertEqual(path, "VOICEMMODE1")
                if m := re.fullmatch(r"(\w+) Voice Mixer (VoiceMMode1)", name):
                    self.assertIn((f"{m.group(1)} Voice Mixer", m.group(2), "VOICEMMODE1_DL1"), rs)
                    self.assertIn((m.group(1), None, f"{m.group(1)} Voice Mixer"), rs)
                else:
                    tx = re.fullmatch(r"VoiceMMode1 Capture Mixer (\w+)", name).group(1)
                    self.assertIn(("VoiceMMode1 Capture Mixer", tx, tx), rs)
                    self.assertIn(("VOICEMMODE1_UL1", None, "VoiceMMode1 Capture Mixer"), rs)
        self.assertEqual(ctls["RX_CODEC_DMA_RX_0 Voice Mixer VoiceMMode1"], ("RX_CODEC_DMA_RX_0", "VOICEMMODE1"))
        self.assertEqual(ctls["RX_CODEC_DMA_RX_0 Voice Mixer CS-Voice"], ("RX_CODEC_DMA_RX_0", "CS_VOICE"))

    def test_routes_reach_only_widgets_the_kernel_has(self):
        own, rs = widgets(self.dai), routes(self.dai)
        ctls = controls(self.dai)
        self.assertEqual({w for s, _, src in rs for w in (s, src)} - own, Q6AFE_WIDGETS)
        for sink, ctl, src in rs:
            if ctl:
                self.assertIn(f"{sink} {ctl}", ctls)

    def test_without_the_mixer_the_earpiece_has_no_voice(self):
        self.assertNotIn("RX_CODEC_DMA_RX_0 Voice Mixer VoiceMMode1", controls(created(SET)[DAI]))


class Call(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="qcm6490-q6voice-test.")
        files = created(SET)
        patched = apply(os.path.join(cls.tmp, "src"), {VOICE: files[VOICE]}, [FOLLOW])[VOICE]
        header = files[QDSP6 + "q6voice.h"]
        cls.patched = sdm845.steps(build(cls.tmp, "patched", patched, header))
        cls.pristine = sdm845.steps(build(cls.tmp, "pristine", files[VOICE], header))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def test_steps(self):
        self.assertEqual([n for n, _ in self.patched], [n for n, _ in sdm845.EXPECTED])
        for (name, got), (_, want) in zip(self.patched, sdm845.EXPECTED):
            with self.subTest(step=name):
                self.assertEqual(got, want)

    def test_without_the_follow_the_call_stays_on_the_earpiece(self):
        pristine = dict(self.pristine)
        self.assertEqual(pristine["call on the earpiece"], sdm845.start(sdm845.EAR))
        self.assertEqual(pristine["speaker"], [])
        self.assertEqual(pristine["earpiece again"], [])


class Tree(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="qcm6490-q6voice-test.")
        trees = created(TREES)
        cls.dtsi = apply(os.path.join(cls.tmp, "dts"), {DTSI: trees[DTSI]}, [VOICE_DT])[DTSI]
        cls.boards = {b: trees[p] for b, p in BOARDS.items()}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    # ASoC numbers the PCMs in the order of the links, back ends too.
    def test_voicemmode1_is_q6voiceds_pcm(self):
        pcm = carrier.var(read(MACHINE), "Q6VOICED_PCM")
        for b, dts in self.boards.items():
            links = dai_links(self.dtsi, dts)
            with self.subTest(board=b):
                self.assertEqual(links[:3], [(f"MultiMedia{n}", f"<&q6asmdai MSM_FRONTEND_DAI_MULTIMEDIA{n}>", None)
                                             for n in (1, 2, 3)])
                self.assertEqual(links[3], ("VoiceMMode1", "<&q6voicedai VOICEMMODE1>", None))
                self.assertEqual([n for n, _, _ in links].count("VoiceMMode1"), 1)
                self.assertEqual(pcm, "hw:0,3")
                self.assertTrue(all(cpu.startswith("<&q6afedai ") and codec for _, cpu, codec in links[4:]), links)

    def test_the_voice_services_are_on_the_adsps_apr(self):
        self.assertIn("#include <dt-bindings/sound/qcom,q6voice.h>\n", self.dtsi)
        self.assertRegex(created(SET)["include/dt-bindings/sound/qcom,q6voice.h"], r"#define\s+VOICEMMODE1\s+1\n")
        # Found in the whole tree: a block opening its parent's body has no
        # separator before it.
        glink, apr = carrier.blocks(self.dtsi, "&remoteproc_adsp_glink"), carrier.blocks(self.dtsi, "apr")
        self.assertEqual((len(glink), len(apr)), (1, 1))
        self.assertTrue(glink[0].strip().startswith("apr {" + apr[0]))
        services = dict(carrier.named_blocks(self.dtsi, r"\w+: service@\w+"))
        self.assertEqual({h.split(":")[0] for h in services}, set(SERVICES))
        for head, body in services.items():
            label, node = head.split(": ")
            unit, compatible, reg = SERVICES[label]
            with self.subTest(service=label):
                self.assertIn(head + " {" + body, apr[0])
                self.assertEqual(node, f"service@{unit}")
                self.assertRegex(node, r"^service@[1-9a-d]$")
                self.assertTrue(body.strip().startswith(f'compatible = "{compatible}"; reg = <{reg}>; '
                                                        'qcom,protection-domain = "avs/audio", "msm/adsp/audio_pd";'),
                                body)
                self.assertNotIn("status", body)
        dais = carrier.blocks(services["q6mvm: service@9"], "q6voicedai: dais")
        self.assertEqual(len(dais), 1)
        self.assertIn('compatible = "qcom,q6voice-dais";', dais[0])
        self.assertIn("#sound-dai-cells = <1>;", dais[0])
        self.assertIn("dai@1 { reg = <VOICEMMODE1>; }", dais[0])

    def test_the_media_links_are_as_before(self):
        before = created(TREES)[DTSI]
        for b, dts in self.boards.items():
            with self.subTest(board=b):
                self.assertEqual([l for l in dai_links(self.dtsi, dts) if l[0] != "VoiceMMode1"],
                                 dai_links(before, dts))


@unittest.skipUnless(KARIO, "no kario checkout")
class Kario(unittest.TestCase):
    def kas_layers(self, name):
        """The meta-* keys (repos and layers) of a kas file and the files it includes."""
        text = read(KARIO, "yocto", "kas", name)
        keys = set(re.findall(r"^\s+(meta-[\w-]+):\s*$", text, re.M))
        for inc in re.findall(r"^\s*-\s*yocto/kas/(\S+\.yml)\s*$", text, re.M):
            keys |= self.kas_layers(inc)
        return keys

    def test_only_the_qcm6490_build_takes_the_layer(self):
        for kas in ("phone-fajita.yml", "phone-qemuarm64.yml"):
            with self.subTest(kas=kas):
                self.assertNotIn("meta-kario-qcm6490", self.kas_layers(kas))
        self.assertIn("meta-kario-sdm845", self.kas_layers("phone-fajita.yml"))
        self.assertIn("meta-kario-qcm6490", self.kas_layers("phone-qcm6490.yml"))


if __name__ == "__main__":
    unittest.main()
