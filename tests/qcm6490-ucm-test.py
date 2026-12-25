#!/usr/bin/env python3
"""Test the QCM6490 reference phones' UCM profile (alsa-ucm-conf-qcm6490)
without a sound card.

kario's boards qcm6490-ref and qcm6490-flip (its docs/24-sku-framework.md
§9.13) name the use cases, devices and PCMs phone-audiod uses; the
profile has to have them, alsa-lib has to read it, and a call has to work
in the order phone-audiod runs alsaucm (its audio/ucm Moves: each run
first sets up the old set-up again, new devices are enabled before old
ones are disabled), on a card that keeps q6voice's port as sc7280-mainline's
q6voice-dai.c does. q6voiced opens the call's voice PCM before audiod
switches (kario's 45-6t-checklist.md §14.20), so what the back ends read
when they start has to be set before each call. Fails on 57fc099, which
has no such profile.

    qcm6490-ucm-test.py [kario checkout]
"""
import ctypes
import ctypes.util
import os
import re
import subprocess
import sys
import tempfile
import tomllib
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
RECIPE = os.path.join(os.path.dirname(HERE), "meta-kario-qcm6490", "recipes-bsp", "alsa-ucm-conf-qcm6490")
UCM2 = os.path.join(RECIPE, "files", "ucm2")
PROFILE = os.path.join(UCM2, "Kario", "qcm6490")
KARIO = os.path.abspath(sys.argv.pop(1)) if __name__ == "__main__" and len(sys.argv) > 1 else None

TOKEN = re.compile(r'\s+|#[^\n]*|"((?:[^"\\]|\\.)*)"|([{}\[\]])|([^\s{}\[\]"#]+)')
CSET = re.compile(r"name='([^']+)' (.+)")
VOICE_RX = re.compile(r"(\w+) Voice Mixer VoiceMMode1$")
VOICE_TX = re.compile(r"VoiceMMode1 Capture Mixer (\w+)$")

# alsa-lib's own UCM parser, through ctypes in a process of its own (it
# reads ALSA_CONFIG_UCM2 and prints to stderr), as kario's
# tools/ucm_from_mixer_test.py runs it.
ALSA_READ = r"""
import ctypes, sys
lib = ctypes.CDLL(sys.argv[1])
mgr = ctypes.c_void_p()
rc = lib.snd_use_case_mgr_open(ctypes.byref(mgr), sys.argv[2].encode())
if rc:
    sys.exit(f"snd_use_case_mgr_open: {rc}")
lst = ctypes.POINTER(ctypes.c_char_p)()
val = ctypes.c_char_p()
for ident in sys.argv[3:]:
    if ident.startswith("_"):
        n = lib.snd_use_case_get_list(mgr, ident.encode(), ctypes.byref(lst))
        print(ident, [lst[i].decode() for i in range(max(n, 0))])
    else:
        n = lib.snd_use_case_get(mgr, ident.encode(), ctypes.byref(val))
        print(ident, n, val.value.decode() if n == 0 else None)
lib.snd_use_case_mgr_close(mgr)
"""


def read(*p):
    with open(os.path.join(*p), encoding="utf-8") as f:
        return f.read()


def parse(text):
    """A UCM file as nested dicts: a block's keys (SectionDevice."Mic" is
    SectionDevice.Mic) to strings, blocks or sequences of (command, arg)."""
    toks = [("s", m.group(1)) if m.group(1) is not None else ("p", m.group(2)) if m.group(2) else ("s", m.group(3))
            for m in TOKEN.finditer(text) if m.group(1) is not None or m.group(2) or m.group(3)]

    def block(i, close):
        out = {}
        while i < len(toks) and toks[i] != ("p", close):
            key, i = toks[i][1], i + 1
            while key.endswith(".") and toks[i][0] == "s":
                key, i = key + toks[i][1], i + 1
            if toks[i] == ("p", "{"):
                out[key], i = block(i + 1, "}")
            elif toks[i] == ("p", "["):
                seq, i = [], i + 1
                while toks[i] != ("p", "]"):
                    seq.append((toks[i][1], toks[i + 1][1]))
                    i += 2
                out[key], i = seq, i + 1
            else:
                out[key], i = toks[i][1], i + 1
        return out, i + 1

    return block(0, None)[0]


def profile():
    top = parse(read(PROFILE, "qcm6490.conf"))
    verbs = {k.split(".", 1)[1]: parse(read(UCM2 + v["File"])) for k, v in top.items()
             if k.startswith("SectionUseCase.")}
    return top, verbs


def moves(frm, to):
    """phone-audiod's audio/ucm Moves: one alsaucm run from set-up frm to to."""
    c = []
    if frm[0]:
        c += [("_verb", frm[0])] + [("_enadev", d) for d in frm[1]]
    if frm[0] != to[0]:
        return c + [("_verb", to[0])] + [("_enadev", d) for d in to[1]]
    return c + [("_enadev", d) for d in to[1] if d not in frm[1]] + [("_disdev", d) for d in frm[1] if d not in to[1]]


class Card:
    """The card's controls as last written. q6voice's voice mixers keep one
    port for each direction and read on only for it, while each mixer's
    route stays connected until it is written 0 (q6voice-dai.c)."""

    def __init__(self):
        self.ctl, self.port, self.routes = {}, {"rx": None, "tx": None}, set()

    def cset(self, arg):
        name, value = CSET.match(arg).groups()
        m, way = VOICE_RX.match(name), "rx"
        if not m:
            m, way = VOICE_TX.match(name), "tx"
        if not m:
            self.ctl[name] = value
        elif value == "1":
            self.port[way] = m.group(1)
            self.routes.add(name)
        else:
            if self.port[way] == m.group(1):
                self.port[way] = None
            self.routes.discard(name)

    def run(self, top, verbs, cmds):
        """One alsaucm process: alsa-lib keeps nothing between runs."""
        def play(seq):
            for cmd, arg in seq:
                if cmd == "cset":
                    self.cset(arg)

        verb, on = None, []
        for cmd, arg in cmds:
            if cmd == "_boot":
                play(top.get("BootSequence", []))
            elif cmd == "_verb" and arg != verb:
                if verb:
                    for d in on:
                        play(verbs[verb][f"SectionDevice.{d}"].get("DisableSequence", []))
                    play(verbs[verb]["SectionVerb"].get("DisableSequence", []))
                verb, on = arg, []
                play(verbs[verb]["SectionVerb"].get("EnableSequence", []))
            elif cmd == "_enadev" and arg not in on:
                play(verbs[verb][f"SectionDevice.{arg}"].get("EnableSequence", []))
                on.append(arg)
            elif cmd == "_disdev":
                play(verbs[verb][f"SectionDevice.{arg}"].get("DisableSequence", []))
                on.remove(arg)


class Profile(unittest.TestCase):
    MEDIA = ("HiFi", ["Speaker"])
    EAR = ("Voice Call", ["Earpiece", "Mic"])
    SPEAKER = ("Voice Call", ["Speaker1", "Mic"])

    def test_the_recipe_installs_it_for_the_card(self):
        r = read(RECIPE, "alsa-ucm-conf-qcm6490_1.bb")
        files = sorted(os.listdir(PROFILE))
        self.assertEqual(files, ["HiFi.conf", "VoiceCall.conf", "qcm6490.conf"])
        for f in files:
            self.assertIn(f"file://ucm2/Kario/qcm6490/{f}", r)
        self.assertIn('ln -s ../../Kario/qcm6490/qcm6490.conf "$ucm/conf.d/qcm6490/Kario QCM6490.conf"', r)
        top, verbs = profile()
        self.assertEqual(sorted(verbs), ["HiFi", "Voice Call"])
        self.assertEqual(top["Syntax"], "4")

    def test_a_call_as_phone_audiod_runs_it(self):
        top, verbs = profile()
        card = Card()
        # phone-audiod's first start since boot: the boot sequence, then
        # through the call verb into media.
        card.run(top, verbs, [("_boot", "")])
        card.run(top, verbs, moves(("Voice Call", []), self.MEDIA))
        for n, hangup in enumerate((self.SPEAKER, self.EAR, None)):
            with self.subTest(call=n):
                # q6voiced opens the voice PCM while the card is in media:
                # each direction connected to the earpiece's and the
                # microphone's port, the channels the back ends start with.
                self.assertEqual(card.port, {"rx": "RX_CODEC_DMA_RX_0", "tx": "TX_CODEC_DMA_TX_3"})
                self.assertEqual(card.routes, {"RX_CODEC_DMA_RX_0 Voice Mixer VoiceMMode1",
                                               "VoiceMMode1 Capture Mixer TX_CODEC_DMA_TX_3"})
                for name, value in (("RX_MACRO RX0 MUX", "AIF1_PB"), ("HPHL Switch", "1"),
                                    ("TX_AIF1_CAP Mixer DEC0", "1"), ("ADC1 Switch", "1")):
                    self.assertEqual(card.ctl.get(name), value, name)
                self.assertEqual(card.ctl.get("RX INT0_1 MIX1 INP0", "ZERO"), "ZERO")
                if not hangup:
                    break
                # The call: the earpiece and the microphone.
                card.run(top, verbs, moves(self.MEDIA, self.EAR))
                self.assertEqual(card.port["rx"], "RX_CODEC_DMA_RX_0")
                for name, value in (("RX INT0_1 MIX1 INP0", "RX0"), ("EAR_RDAC Switch", "1"),
                                    ("RX_EAR Mode Switch", "1"), ("RDAC3_MUX", "RX1"), ("TX SMIC MUX0", "ADC0"),
                                    ("ADC1_MIXER Switch", "1"), ("RX_CODEC_DMA_RX_0 Audio Mixer MultiMedia3", "1")):
                    self.assertEqual(card.ctl.get(name), value, name)
                # Speakerphone: the voice on the amplifier's port, the
                # earpiece's path off.
                card.run(top, verbs, moves(self.EAR, self.SPEAKER))
                self.assertEqual(card.port["rx"], "PRI_MI2S_RX")
                self.assertIn("PRI_MI2S_RX Voice Mixer VoiceMMode1", card.routes)
                self.assertEqual(card.ctl["RX INT0_1 MIX1 INP0"], "ZERO")
                self.assertEqual(card.ctl["PRI_MI2S_RX Audio Mixer MultiMedia1"], "1")
                # Muted on the speaker, then the earpiece again, unmuted.
                card.run(top, verbs, moves(self.SPEAKER, ("Voice Call", ["Speaker1"])))
                self.assertEqual(card.port["rx"], "PRI_MI2S_RX")
                self.assertEqual(card.ctl["ADC1_MIXER Switch"], "0")
                card.run(top, verbs, moves(("Voice Call", ["Speaker1"]), self.EAR))
                self.assertEqual(card.port["rx"], "RX_CODEC_DMA_RX_0")
                self.assertNotIn("PRI_MI2S_RX Voice Mixer VoiceMMode1", card.routes)
                self.assertEqual(card.ctl["RX INT0_1 MIX1 INP0"], "RX0")
                self.assertEqual(card.ctl["ADC1_MIXER Switch"], "1")
                # Hung up on the speaker, the next time on the earpiece:
                # back to media, ready for the next call.
                if hangup != self.EAR:
                    card.run(top, verbs, moves(self.EAR, hangup))
                card.run(top, verbs, moves(hangup, self.MEDIA))
                self.assertEqual(card.ctl["RX INT0_1 MIX1 INP0"], "ZERO")
                self.assertEqual(card.ctl["EAR_RDAC Switch"], "0")
                self.assertEqual(card.ctl["RX_CODEC_DMA_RX_0 Audio Mixer MultiMedia3"], "0")
                self.assertEqual(card.ctl["PRI_MI2S_RX Audio Mixer MultiMedia1"], "1")

    def test_alsa_lib_reads_it(self):
        lib = ctypes.util.find_library("asound")
        if not lib:
            self.skipTest("no alsa-lib on this machine")
        version = ctypes.CDLL(lib).snd_asoundlib_version
        version.restype = ctypes.c_char_p
        if tuple(int(x) for x in re.findall(r"\d+", version().decode())[:3]) < (1, 2, 10):
            self.skipTest(f"alsa-lib {version().decode()}: older than the 1.2.10 this test was written on")
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "Kario", "qcm6490"))
            for f in os.listdir(PROFILE):
                with open(os.path.join(d, "Kario", "qcm6490", f), "w", encoding="utf-8") as out:
                    out.write(read(PROFILE, f).replace("${CardId}", "0"))  # only a real card has its number
            with open(os.path.join(d, "ucm.conf"), "w", encoding="utf-8") as f:
                f.write('Syntax 4\nUseCasePath.test {\n\tDirectory "Kario/qcm6490"\n\tFile "${OpenName}.conf"\n}\n')
            r = subprocess.run([sys.executable, "-c", ALSA_READ, lib, "qcm6490", "_verbs", "_devices/HiFi",
                                "_devices/Voice Call", "PlaybackPCM/Speaker/HiFi", "CapturePCM/Mic1/HiFi",
                                "PlaybackPCM/Earpiece/Voice Call", "PlaybackPCM/Speaker1/Voice Call",
                                "CapturePCM/Mic/Voice Call", "PlaybackVolume/Earpiece/Voice Call", "TQ//Voice Call"],
                               env=dict(os.environ, ALSA_CONFIG_UCM2=d), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), [
            "_verbs ['HiFi', 'Media', 'Voice Call', 'Phone call']",
            "_devices/HiFi ['Speaker', 'Loudspeaker', 'Mic1', 'Bottom microphone']",
            "_devices/Voice Call ['Earpiece', 'Earpiece', 'Speaker1', 'Loudspeaker', 'Mic', 'Bottom microphone']",
            "PlaybackPCM/Speaker/HiFi 0 hw:0,0", "CapturePCM/Mic1/HiFi 0 hw:0,1",
            "PlaybackPCM/Earpiece/Voice Call 0 hw:0,2", "PlaybackPCM/Speaker1/Voice Call 0 hw:0,0",
            "CapturePCM/Mic/Voice Call 0 hw:0,1", "PlaybackVolume/Earpiece/Voice Call 0 RX_RX0 Digital Volume",
            "TQ//Voice Call 0 Voice"])

    @unittest.skipUnless(KARIO, "no kario checkout given")
    def test_the_boards_audio(self):
        _, verbs = profile()
        for b in ("qcm6490-ref", "qcm6490-flip"):
            with self.subTest(board=b):
                board = tomllib.loads(read(KARIO, "sku", "boards", f"{b}.toml"))
                self.assertIn("audio", board, "a kario older than its boards' [audio] (2026-12-13)")
                audio = board["audio"]
                self.assertEqual(audio["ucm"], "Kario/qcm6490/qcm6490.conf")
                self.assertEqual(audio["card"], "hw:0")
                for verb, dev, pcm in ((audio["verb"], audio["device"], audio["pcm"]),
                                       (audio["call_verb"], audio["earpiece"], audio["earpiece_pcm"]),
                                       (audio["call_verb"], audio["call_speaker"], audio["call_speaker_pcm"])):
                    value = verbs[verb][f"SectionDevice.{dev}"]["Value"]
                    self.assertEqual("plug" + value["PlaybackPCM"].replace("${CardId}", "0"), pcm, dev)
                self.assertIn(f"SectionDevice.{audio['call_mic']}", verbs[audio["call_verb"]])


if __name__ == "__main__":
    unittest.main()
