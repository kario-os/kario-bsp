#!/usr/bin/env python3
"""Test the OnePlus 6T's Voice Call speaker (alsa-ucm-conf-sdm845's
fajita-voicecall-speaker.conf) through calls as phone-audiod routes them,
without a phone.

On the 6T a call moved to the speaker was silent (report 009 §2.3). The
test plays alsaucm on the installed profile: sdm845-mainline's HiFi.conf
and VoiceCall.conf at the recipe's commit (tests/alsa-ucm-conf/), with
the recipe's speaker appended. Each alsaucm run is a sequence of commands
from kario's audio/ucm Moves (a run sets up the set-up the card is in
again, enables the new devices, then disables the old ones), against a
card whose voice mixer controls are q6voice-dai.c's (one port each way: 1
moves it there, 0 clears it only from there; the route follows the
control) and whose voice follows the ports once a run has ended, as
linux-sdm845's q6voice patch makes it (tests/q6voice-test.py).

Checked: on the speaker the call sets what HiFi sets for the speaker's
amplifier (its verb's QUAT_MI2S_RX controls and its Speaker's sequences)
and the voice is on QUAT_MI2S_RX; muting and unmuting keep it there; back
on the earpiece the voice is on SLIMBUS_0_RX and the earpiece's mux on
RX0; after the call the ports are the earpiece's again for the next call,
and media has HiFi's speaker route. Without the kernel's patch the call
on the speaker is silent whatever the profile sets.

The amplifier's profile: on the speaker the call has its container's
VOICE_48000, selected before the voice reaches QUAT_MI2S_RX; on the
earpiece, back from the speaker and for media after a call on it,
MUSIC_48000, the profile it boots in. In MUSIC_48000 the far end sounded
loud and reverberant on the 6T (report 019b). Without the container the
amplifier has no such control: the speaker fails before it moves the
voice, and the call stays on the earpiece.

    ucm-speaker-test.py
"""
import os
import re
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOP = os.path.dirname(HERE)
UPSTREAM = os.path.join(HERE, "alsa-ucm-conf", "ucm2", "OnePlus", "fajita")
RECIPE_DIR = os.path.join(TOP, "meta-kario-sdm845", "recipes-bsp", "alsa-ucm-conf-sdm845")
RECIPE = os.path.join(RECIPE_DIR, "alsa-ucm-conf-sdm845_3.bb")
SPEAKER_CONF = os.path.join(RECIPE_DIR, "files", "fajita-voicecall-speaker.conf")
KERNEL_RECIPE = os.path.join(TOP, "meta-kario-sdm845", "recipes-kernel", "linux", "linux-sdm845_7.1.bb")
KERNEL_PATCH = "0001-ASoC-qcom-q6voice-Follow-a-port-change-during-a-call.patch"
MACHINE = os.path.join(TOP, "meta-kario-sdm845", "conf", "machine", "oneplus-fajita.conf")
# tests/alsa-ucm-conf/ is sdm845-mainline's alsa-ucm-conf at this commit.
VENDORED_REV = "1b8d290e5aa2ca16b7f2fa8d74910ad19ef88b3a"

EARPIECE_RX, SPEAKER_RX, MIC_TX = "SLIMBUS_0_RX", "QUAT_MI2S_RX", "SLIMBUS_0_TX"
# The TFA9894's profile, tfa98xx-downstream's enumeration of the profiles
# in tfa98xx.cnt (on the 6T: MUSIC_48000, VOICE_48000, MMITest_48000,
# dsp_bypass_P; report 019b's amixer), the first at boot.
AMP_PROFILE, MUSIC, VOICE = "mono Profile", "MUSIC_48000", "VOICE_48000"
RX_MIXER = re.compile(r"^(\S+) Voice Mixer VoiceMMode1$")
TX_MIXER = re.compile(r"^VoiceMMode1 Capture Mixer (\S+)$")


def tokens(text):
    for m in re.finditer(r'#[^\n]*|"((?:[^"\\]|\\.)*)"|([{}\[\]=,;])|([^\s{}\[\]"#=,;]+)', text):
        if m.group(1) is not None:
            yield "str", m.group(1)
        elif m.group(2):
            if m.group(2) in "{}[]":
                yield m.group(2), m.group(2)
        elif m.group(3):
            yield "word", m.group(3)


def parse(text):
    """The UCM configuration in text: compound nodes as dicts (an id like
    SectionDevice."Mic" as "SectionDevice.Mic"), arrays as lists of
    (command, argument)."""
    toks = list(tokens(text))
    pos = 0

    def node(end):
        nonlocal pos
        out = {}
        while pos < len(toks) and toks[pos][0] != end:
            key = toks[pos][1]
            pos += 1
            while key.endswith(".") and toks[pos][0] in ("word", "str"):
                key += toks[pos][1]
                pos += 1
            kind, val = toks[pos]
            pos += 1
            if kind == "{":
                val = node("}")
            elif kind == "[":
                val = array()
            if key in out:
                raise ValueError("%s twice" % key)
            out[key] = val
        pos += 1
        return out

    def array():
        nonlocal pos
        out = []
        while toks[pos][0] != "]":
            out.append((toks[pos][1], toks[pos + 1][1]))
            pos += 2
        pos += 1
        return out

    return node(None)


class Card:
    """The sound card's controls. q6voice-dai.c's voice mixer controls
    share one port each way and read 1 only for it; the DAPM route of
    each follows what was last written to it. The voice takes the ports
    when the voice PCM opens and, with follows (the q6voice patch), again
    after each alsaucm run that leaves them changed and both set. The
    amplifier's profile control is there only with its container (amp);
    amp_on_voice is the profile it had when the voice last reached
    QUAT_MI2S_RX."""

    def __init__(self, follows=True, amp=True):
        self.ctl, self.route = {}, {}
        self.rx = self.tx = None
        self.voice = None
        self.follows = follows
        self.amp = amp
        self.amp_on_voice = None
        if amp:
            self.ctl[AMP_PROFILE] = MUSIC

    def cset(self, arg):
        m = re.match(r"^name='([^']+)' (\S+)$", arg)
        if not m:
            raise ValueError("cset %r" % arg)
        name, value = m.groups()
        for mixer, attr in ((RX_MIXER, "rx"), (TX_MIXER, "tx")):
            port = mixer.match(name)
            if port:
                on = value not in ("0", "off")
                if on:
                    setattr(self, attr, port.group(1))
                    if port.group(1) == SPEAKER_RX:
                        self.amp_on_voice = self.ctl.get(AMP_PROFILE)
                elif getattr(self, attr) == port.group(1):
                    setattr(self, attr, None)
                self.route[name] = on
                return
        if name == AMP_PROFILE and not self.amp:
            raise RuntimeError("alsaucm: no control %s" % name)
        self.ctl[name] = value

    def get(self, name):
        for mixer, attr in ((RX_MIXER, "rx"), (TX_MIXER, "tx")):
            port = mixer.match(name)
            if port:
                return "1" if getattr(self, attr) == port.group(1) else "0"
        return self.ctl.get(name)

    def open_voice(self):
        self.voice = (self.rx, self.tx)

    def close_voice(self):
        self.voice = None

    def settle(self):
        if self.follows and self.voice and self.rx and self.tx:
            self.voice = (self.rx, self.tx)

    def heard_on(self):
        """Where the call is heard: the speaker, the earpiece or None."""
        if not self.voice:
            return None
        rx = self.voice[0]
        if not self.route.get("%s Voice Mixer VoiceMMode1" % rx):
            return None
        if rx == SPEAKER_RX:
            return "speaker"
        if (rx == EARPIECE_RX and self.ctl.get("SLIM RX0 MUX") == "AIF1_PB"
                and self.ctl.get("RX INT0_1 MIX1 INP0") == "RX0"):
            return "earpiece"
        return None

    def mic_live(self):
        return bool(self.voice and self.voice[1] == MIC_TX
                    and self.route.get("VoiceMMode1 Capture Mixer %s" % MIC_TX)
                    and self.ctl.get("ADC MUX7") == "AMIC" and self.ctl.get("AMIC MUX7") == "ADC4")


class Alsaucm:
    """alsaucm -c hw:0 set ... (alsa-lib's UCM): nothing is kept between
    runs; _verb dismantles the verb set before it (its devices disabled
    in the order they were enabled, then the verb) and enables the new
    one; _enadev of an enabled device does nothing; _disdev needs one."""

    def __init__(self, verbs, card):
        self.verbs, self.card = verbs, card

    def seq(self, steps):
        for cmd, arg in steps:
            if cmd != "cset":
                raise ValueError("%s in a sequence" % cmd)
            self.card.cset(arg)

    def run(self, cmds):
        """A command that fails ends the run, leaving what it set."""
        try:
            self.commands(cmds)
        finally:
            self.card.settle()

    def commands(self, cmds):
        verb, devices = None, []
        args = list(cmds)
        while args:
            op, ident, value = args[:3]
            del args[:3]
            if op != "set":
                raise ValueError(op)
            if ident == "_verb":
                if verb == value:
                    continue
                if verb:
                    for d in devices:
                        self.seq(self.verbs[verb]["SectionDevice." + d].get("DisableSequence", []))
                    devices = []
                    self.seq(self.verbs[verb]["SectionVerb"].get("DisableSequence", []))
                self.seq(self.verbs[value]["SectionVerb"].get("EnableSequence", []))
                verb = value
            elif ident == "_enadev":
                if value in devices:
                    continue
                self.seq(self.verbs[verb]["SectionDevice." + value].get("EnableSequence", []))
                devices.append(value)
            elif ident == "_disdev":
                if value not in devices:
                    raise RuntimeError("alsaucm: %s is not enabled" % value)
                self.seq(self.verbs[verb]["SectionDevice." + value].get("DisableSequence", []))
                devices.remove(value)
            else:
                raise ValueError(ident)


def moves(cur, to):
    """kario's audio/ucm Moves: (verb, devices) to (verb, devices)."""
    c = []
    if cur[0]:
        c += ["set", "_verb", cur[0]]
        for d in cur[1]:
            c += ["set", "_enadev", d]
    if cur[0] != to[0]:
        c += ["set", "_verb", to[0]]
        for d in to[1]:
            c += ["set", "_enadev", d]
        return c
    c += [x for d in to[1] if d not in cur[1] for x in ("set", "_enadev", d)]
    c += [x for d in cur[1] if d not in to[1] for x in ("set", "_disdev", d)]
    return c


def machine_var(text, name):
    m = re.search(r'^%s = "([^"]*)"' % name, text, re.M)
    return m.group(1) if m else None


class Phone:
    """phone-audiod's router on the 6T, from the machine's settings."""

    def __init__(self, verbs, card):
        with open(MACHINE) as f:
            m = f.read()
        self.media = (machine_var(m, "PHONE_AUDIO_UCM_VERB"), [machine_var(m, "PHONE_AUDIO_UCM_DEVICE")])
        call, mic = machine_var(m, "PHONE_AUDIO_UCM_CALL_VERB"), machine_var(m, "PHONE_AUDIO_UCM_CALL_MIC")
        self.earpiece = (call, [machine_var(m, "PHONE_AUDIO_UCM_EARPIECE"), mic])
        self.speaker = (call, [machine_var(m, "PHONE_AUDIO_UCM_CALL_SPEAKER"), mic])
        self.mic = mic
        self.card = card
        self.ucm = Alsaucm(verbs, card)
        # Its start: the call verb, then media.
        self.cur = (call, [])
        self.move(self.media)

    def move(self, to):
        if to != self.cur:
            self.ucm.run(moves(self.cur, to))
            self.cur = to

    def muted(self, setup):
        return (setup[0], [d for d in setup[1] if d != self.mic])


def installed_voice_call():
    with open(os.path.join(UPSTREAM, "VoiceCall.conf")) as f:
        text = f.read()
    with open(SPEAKER_CONF) as f:
        return text + f.read()


class SpeakerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(UPSTREAM, "HiFi.conf")) as f:
            hifi = parse(f.read())
        cls.verbs = {"HiFi": hifi, "Voice Call": parse(installed_voice_call())}

    def setUp(self):
        self.card = Card()
        self.phone = Phone(self.verbs, self.card)

    def hifi_amp(self):
        """What HiFi sets for the speaker's amplifier: its verb's
        QUAT_MI2S_RX controls and its Speaker device's sequence."""
        hifi = self.verbs["HiFi"]
        csets = [a for c, a in hifi["SectionVerb"]["EnableSequence"] if c == "cset" and "'QUAT_MI2S_RX" in a]
        csets += [a for c, a in hifi["SectionDevice.Speaker"].get("EnableSequence", []) if c == "cset"]
        out = [re.match(r"^name='([^']+)' (\S+)$", a).groups() for a in csets]
        self.assertIn(("QUAT_MI2S_RX Audio Mixer MultiMedia3", "1"), out)
        return out

    def call(self):
        self.phone.move(self.phone.earpiece)
        self.card.open_voice()

    def assert_on(self, where, mic=True):
        self.assertEqual(self.card.heard_on(), where, "ports rx %s tx %s, voice %s"
                         % (self.card.rx, self.card.tx, self.card.voice))
        self.assertEqual(self.card.mic_live(), mic)

    def assert_amp_as_hifi(self):
        for name, value in self.hifi_amp():
            self.assertEqual(self.card.get(name), value, name)

    def test_pins(self):
        with open(RECIPE) as f:
            recipe = f.read()
        self.assertEqual(re.search(r'^SRCREV = "([^"]+)"', recipe, re.M).group(1), VENDORED_REV,
                         "the recipe takes another commit: copy its fajita profiles into tests/alsa-ucm-conf/")
        self.assertIn("cat ${UNPACKDIR}/fajita-voicecall-speaker.conf >> $ucm/OnePlus/fajita/VoiceCall.conf", recipe)
        with open(KERNEL_RECIPE) as f:
            patches = re.findall(r'file://([^\s";]+\.patch)', f.read())
        self.assertIn(KERNEL_PATCH, patches, "the voice follows the ports only with it")

    def test_media_after_boot(self):
        self.assertEqual((self.card.rx, self.card.tx), (EARPIECE_RX, MIC_TX))
        self.assert_amp_as_hifi()

    def test_call_on_the_earpiece(self):
        self.call()
        self.assert_on("earpiece")
        self.assertEqual(self.card.get(AMP_PROFILE), MUSIC)

    def test_speaker_has_the_amplifiers_voice_profile(self):
        self.call()
        self.phone.move(self.phone.speaker)
        self.assert_on("speaker")
        self.assertEqual(self.card.get(AMP_PROFILE), VOICE)
        self.assertEqual(self.card.amp_on_voice, VOICE, "the amplifier starts in the voice's profile")
        self.phone.move(self.phone.muted(self.phone.speaker))
        self.assertEqual(self.card.get(AMP_PROFILE), VOICE)
        self.phone.move(self.phone.speaker)
        self.assertEqual(self.card.get(AMP_PROFILE), VOICE)
        self.phone.move(self.phone.earpiece)
        self.assert_on("earpiece")
        self.assertEqual(self.card.get(AMP_PROFILE), MUSIC)
        self.phone.move(self.phone.speaker)
        self.card.close_voice()
        self.phone.move(self.phone.media)
        self.assertEqual(self.card.get(AMP_PROFILE), MUSIC, "media after a call on the speaker")
        self.assert_amp_as_hifi()

    def test_without_the_amplifiers_container_the_call_stays_on_the_earpiece(self):
        self.card = Card(amp=False)
        self.phone = Phone(self.verbs, self.card)
        self.call()
        with self.assertRaisesRegex(RuntimeError, AMP_PROFILE):
            self.phone.move(self.phone.speaker)
        self.assertEqual(self.phone.cur, self.phone.earpiece)
        self.assert_on("earpiece")
        self.assertIsNone(self.card.amp_on_voice)
        self.card.close_voice()
        self.phone.move(self.phone.media)
        self.assert_amp_as_hifi()

    def test_speaker_sets_what_hifi_sets_for_the_amp(self):
        self.call()
        self.phone.move(self.phone.speaker)
        self.assert_on("speaker")
        self.assert_amp_as_hifi()
        self.assertEqual(self.card.get("RX INT0_1 MIX1 INP0"), "ZERO")

    def test_without_the_kernel_patch_the_speaker_is_silent(self):
        self.card = Card(follows=False)
        self.phone = Phone(self.verbs, self.card)
        self.call()
        self.phone.move(self.phone.speaker)
        self.assertEqual(self.card.rx, SPEAKER_RX)
        self.assert_on(None, mic=True)

    def test_mute_on_the_speaker(self):
        self.call()
        self.phone.move(self.phone.speaker)
        self.phone.move(self.phone.muted(self.phone.speaker))
        self.assert_on("speaker", mic=False)
        self.assert_amp_as_hifi()
        self.phone.move(self.phone.speaker)
        self.assert_on("speaker")

    def test_back_to_the_earpiece(self):
        self.call()
        self.phone.move(self.phone.speaker)
        self.phone.move(self.phone.earpiece)
        self.assert_on("earpiece")
        self.assertEqual(self.card.get("SLIMBUS_0_RX Voice Mixer VoiceMMode1"), "1")
        self.phone.move(self.phone.speaker)
        self.assert_on("speaker")

    def test_muted_call_moved_both_ways(self):
        self.call()
        self.phone.move(self.phone.muted(self.phone.earpiece))
        self.phone.move(self.phone.muted(self.phone.speaker))
        self.assert_on("speaker", mic=False)
        self.phone.move(self.phone.muted(self.phone.earpiece))
        self.assert_on("earpiece", mic=False)

    def test_hang_up_on_the_speaker(self):
        self.call()
        self.phone.move(self.phone.speaker)
        self.card.close_voice()
        self.phone.move(self.phone.media)
        self.assertEqual((self.card.rx, self.card.tx), (EARPIECE_RX, MIC_TX))
        self.assert_amp_as_hifi()
        self.call()
        self.assert_on("earpiece")


if __name__ == "__main__":
    unittest.main()
