#!/usr/bin/env python3
"""Test the QCM6490 reference phones' own device trees, without a kernel
tree: meta-kario-qcm6490's kernel patch adds qcm6490-kario-ref.dts (the
candybars) and qcm6490-kario-flip.dts on qcm6490-kario.dtsi to the
kernel's arch/arm64/boot/dts/qcom, on sc7280.dtsi and the PMICs' trees as
qcm6490-idp.dts is. The machine applies it (kernel-yocto's git am) and
builds both trees with their symbols; each describes the module's parts as
Qualcomm's QCM6490 reference design has them, the debug UART the
machine's console is, the storage (UFS alone; the inline crypto engine
sc7280.dtsi's UFS node names left as the SoC's, enabled by patch 0022
where the machine's PHONE_QCM6490_ICE is "1"), USB-C over pmic_glink,
the flip's usb_2 and the fingerprint sensor's switch, the sound card on
the ADSP's APR firmware with its front ends first, the flash LED the
torch lights; given a kario checkout, every [[part]] of its board is
described or named in a comment as waiting for the carrier's schematic,
every label its [wiring] makes the SKU's overlay use is there, the
overlay's GPIOs are left free, the LPG's LEDs, the backlight and the
torch are named as the board names them, the coprocessors' files are
where its [firmware] puts them, and its [audio] PCMs are front ends. The
kernel's dtc and dt-validate
(dtbs_check) and kario's tools/sku.py check against the patched kernel run
on a build host. Fails on 49845d7 (no patch); the storage on b86290f
(sdhc_1, the eMMC, enabled); the flash LED and the torch on dcfbf4b
(pm8350c_flash disabled); the inline crypto engine on 2ba2671 (no 0022).

    qcm6490-carrier-dt-test.py [kario checkout]
"""
import os
import re
import sys
import tomllib
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
LAYER = os.path.join(os.path.dirname(HERE), "meta-kario-qcm6490")
MACHINE = os.path.join(LAYER, "conf", "machine", "kario-qcm6490.conf")
KERNEL = os.path.join(LAYER, "recipes-kernel", "linux")
PATCH = "0001-arm64-dts-qcom-Add-Kario-s-QCM6490-reference-phones.patch"
ICE_PATCH = "0022-arm64-dts-qcom-qcm6490-kario-Enable-the-inline-crypto-engine.patch"
DTS = "arch/arm64/boot/dts/qcom/"
# 6.18.54's sc7280.dtsi: the UFS host and its inline crypto engine.
SOC_UFS = os.path.join(HERE, "qcomice", "linux-yocto-6.18", "sc7280.dtsi")
KARIO = os.path.abspath(sys.argv.pop(1)) if __name__ == "__main__" and len(sys.argv) > 1 else None

# kario's boards and their trees.
BOARDS = {"qcm6490-ref": "qcm6490-kario-ref", "qcm6490-flip": "qcm6490-kario-flip"}
# Where the coprocessors load their signed files from (kario's [firmware]).
FIRMWARE_DIR = "qcom/qcm6490/kario-ref"
FIRMWARE = {"remoteproc_mpss": "modem.mbn", "remoteproc_adsp": "adsp.mbn", "remoteproc_cdsp": "cdsp.mbn",
            "remoteproc_wpss": "wpss.mbn", "gpu_zap_shader": "a660_zap.mbn", "ipa": "ipa_fws.mbn",
            "venus": "venus.mbn"}
# The labels kario's [wiring] uses that sc7280.dtsi and pm8350c.dtsi define;
# every other one (the regulators) the patch does.
SOC_LABELS = {"i2c9", "spi10", "tlmm", "mdss", "mdss_dsi", "mdss_dsi0_out", "mdss_dsi_phy", "pm8350c_pwm"}
# sc7280.dtsi's pin states a tree may take, by label: their TLMM GPIOs.
SOC_PINS = {"mi2s0_sclk": 97, "mi2s0_data0": 98, "mi2s0_ws": 100}
# How a tree describes a [[part]], by its compatible: the label of the
# SoC's or PMIC's node it enables, or None for a node of its own.
DESCRIBED = {
    "qcom,sc7280-mpss-pas": "remoteproc_mpss", "qcom,sc7280-ipa": "ipa", "qcom,adreno": "gpu",
    "qcom,sc7280-dpu": "mdss", "qcom,sc7280-venus": "venus", "qcom,wcn6750-wifi": "wifi",
    "qcom,wcn6750-bt": None, "fairphone,fp5-sndcard": None, "qcom,wcd9370-codec": None,
    "maxim,max98357a": None, "qcom,qcm6490-pmic-glink": None, "qcom,pmk8350-rtc": "pmk8350_rtc",
    "qcom,pm8350c-pwm": "pm8350c_pwm", "pwm-backlight": None, "qcom,pmk8350-pwrkey": "pon_pwrkey",
    "gpio-keys": None, "qcom,snps-dwc3": "usb_2", "regulator-output": None,
    "qcom,spmi-flash-led": "pm8350c_flash",
}
# The parts whose bus, pins and supplies only the carriers' schematics give:
# the word a comment of the tree names each by.
WAITING = {
    "sony,imx258": "IMX258", "dongwoon,dw9714": "DW9714", "ovti,ov8858": "OV8858",
    "qcom,sc7280-camss": "camss", "vishay,vcnl4040": "VCNL4040",
    "bosch,bma400": "BMA400", "ti,drv2605l": "DRV2605L", "nxp,nxp-nci-i2c": "PN7150",
}
# On the flip the IDP's codec reset (GPIO 83) is the fingerprint sensor's
# switch: its codec waits too; the outer display on spi10 comes with each
# SKU's overlay.
FLIP_WAITING = {"qcom,wcd9370-codec": "WCD9370", "sharp,ls013b7dh05": "outer display"}


def read(*p):
    with open(os.path.join(*p), encoding="utf-8") as f:
        return f.read()


def bb(text):
    """A bitbake file without comments, continuation lines joined."""
    return re.sub(r"\\\n", " ", "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#")))


def var(text, name):
    m = re.search(rf'^{name}\s*(?:\?\?=|\?=|\+=|=)\s*"([^"]*)"', bb(text), re.M)
    return m and m.group(1)


def patch():
    return read(KERNEL, "files", PATCH)


def diffs():
    """The patch's files, path: its diff."""
    return {d.split("\n", 1)[0].split(" b/", 1)[1]: d for d in re.split(r"(?m)^diff --git ", patch())[1:]}


def added(path):
    """The lines the patch adds to a file."""
    return "".join(l[1:] + "\n" for l in diffs()[path].splitlines()[1:] if l.startswith("+") and not l.startswith("+++"))


def tree(b):
    """A board's tree: its .dts and the .dtsi it includes, comments and all."""
    return added(DTS + BOARDS[b] + ".dts") + added(DTS + "qcm6490-kario.dtsi")


def patch_added(name):
    """The lines another patch of the layer adds."""
    body = read(KERNEL, "files", name).split("\n---\n", 1)[1]
    return "".join(l[1:] + "\n" for l in body.splitlines() if l.startswith("+") and not l.startswith("+++"))


def code(dts):
    """A tree without its comments, whitespace runs as one space."""
    return re.sub(r"\s+", " ", re.sub(r"//[^\n]*", "", re.sub(r"/\*.*?\*/", "", dts, flags=re.S)))


def comments(dts):
    return re.sub(r"\s*\n\s*\*?\s*", " ", " ".join(re.findall(r"/\*(.*?)\*/", dts, re.S)))


def named_blocks(dts, head):
    """The blocks that open with head (a regex): (the head, the body)."""
    text, out = code(dts), []
    for m in re.finditer(rf"(?:^|[;{{}}] ?)({head}) \{{", text):
        depth, i = 1, m.end()
        while depth:
            depth += {"{": 1, "}": -1}.get(text[i], 0)
            i += 1
        out.append((m.group(1), text[m.end():i - 1]))
    return out


def blocks(dts, head):
    """The bodies of the blocks that open with head (a regex)."""
    return [body for _, body in named_blocks(dts, head)]


def enabled(dts, label):
    return any('status = "okay"' in b for b in blocks(dts, "&" + label))


def labels(dts):
    """The labels a tree defines, as kario's tools/sku.py dt_labels reads them."""
    return set(re.findall(r"^\s*([A-Za-z_][\w]*)\s*:\s*[\w@,.-]+\s*\{", dts, re.M))


def led_name(node):
    """The name the LED class gives a node without a label: colour:function."""
    colour = re.search(r"LED_COLOR_ID_(\w+)", node).group(1)
    function = re.search(r"function = LED_FUNCTION_(\w+)", node).group(1)
    return f"{colour}:{function}".lower()


def leds(dts):
    """The LPG's LEDs, channel: the name leds-qcom-lpg gives."""
    return {int(m.group(1)): led_name(m.group(2))
            for body in blocks(dts, "&pm8350c_pwm") for m in re.finditer(r"led@(\d+) \{([^}]*)\}", body)}


def flash_leds(dts):
    """PM8350C's flash LEDs, node: (the name leds-qcom-flash gives, its body)."""
    return {m.group(1): (led_name(m.group(2)), m.group(2).strip())
            for body in blocks(dts, "&pm8350c_flash") for m in re.finditer(r"(led-\d) \{([^}]*)\}", body)}


def protected(dts):
    return re.findall(r"<(GCC_\w+)>", "".join(blocks(dts, "&gcc")))


def tlmm_gpios(dts):
    """The TLMM GPIOs a tree uses (references and pin states)."""
    refs = re.findall(r"<&tlmm (\d+) ", code(dts))
    pins = re.findall(r'pins = "gpio(\d+)"', "".join(blocks(dts, "&tlmm")))
    soc = [SOC_PINS[l] for l in re.findall(r"<&(\w+)>", code(dts)) if l in SOC_PINS]
    return {int(n) for n in refs + pins} | set(soc)


def dai_links(b):
    """A board's sound card's dai-links in the order dtc merges them (the
    .dtsi's first): (link-name, the cpu's sound-dai, the codec's or None)."""
    out = []
    for src in (added(DTS + "qcm6490-kario.dtsi"), added(DTS + BOARDS[b] + ".dts")):
        for body in blocks(src, "&sound"):
            for _, link in named_blocks(body, r"[\w-]+-dai-link"):
                dai = [(m := re.search(rf"(?:^|[;{{}}] ?){n} \{{ sound-dai = ([^;]+);", link)) and m.group(1)
                       for n in ("cpu", "codec")]
                out.append((re.search(r'link-name = "([^"]+)";', link).group(1), *dai))
    return out


def board(b):
    return tomllib.loads(read(KARIO, "sku", "boards", f"{b}.toml"))


def wiring_labels(w):
    """kario's tools/sku.py wiring_labels: the labels a board's overlay uses."""
    out = {w["keypad_bus"], w["panel_dsi"], w.get("panel_dsi_out", w["panel_dsi"] + "_out"),
           w["panel_dsi"] + "_phy", "mdss", w["panel_vcc"], w["panel_iovcc"], w["dsi_vdda"]}
    for k in ("keypad_irq", "panel_reset", "outer_spi", "outer_enable", "outer_vcom", "lid_gpio"):
        if k in w:
            out.add(w[k].split()[0])
    return out


class Patch(unittest.TestCase):
    def test_the_machine_applies_it_and_builds_both_trees(self):
        append = bb(read(KERNEL, "linux-yocto_%.bbappend"))
        self.assertRegex(append, rf'(?m)^SRC_URI:append:kario-qcm6490 = " file://{re.escape(PATCH)}"$')
        m = read(MACHINE)
        dtbs = var(m, "KERNEL_DEVICETREE").split()
        self.assertEqual(dtbs[0], "qcom/qcm6490-fairphone-fp5.dtb")
        self.assertLessEqual({f"qcom/{t}.dtb" for t in BOARDS.values()}, set(dtbs))
        # The SKUs' overlays go onto them (phone-sku): their symbols.
        self.assertEqual(var(m, "KERNEL_DTC_FLAGS"), "-@")
        made = added(DTS + "Makefile")
        for t in BOARDS.values():
            self.assertIn(f"dtb-$(CONFIG_ARCH_QCOM)\t+= {t}.dtb\n", made)

    # kernel-yocto applies a layer's patches with git am (kgit-s2q).
    def test_a_mail_git_am_takes(self):
        p = patch()
        self.assertRegex(p, r"\AFrom [0-9a-f]{40} Mon Sep 17 00:00:00 2001\n"
                            r"From: The Kario Authors <dev@kario\.invalid>\nDate: .+\nSubject: \[PATCH\] ")
        self.assertRegex(p, r"(?m)^Upstream-Status: Pending$")
        self.assertEqual(set(diffs()), {
            "Documentation/devicetree/bindings/arm/qcom.yaml",
            "Documentation/devicetree/bindings/vendor-prefixes.yaml",
            DTS + "Makefile", DTS + "qcm6490-kario.dtsi", DTS + "qcm6490-kario-ref.dts", DTS + "qcm6490-kario-flip.dts"})
        for path, d in diffs().items():
            hunks = re.split(r"(?m)^(@@ -\d+(?:,\d+)? \+\d+(?:,\d+)? @@.*)$", d)[1:]
            self.assertTrue(hunks, path)
            for head, body in zip(hunks[::2], hunks[1::2]):
                old, new = (int(n or 1) for n in re.match(r"@@ -\d+,?(\d*) \+\d+,?(\d*)", head).groups())
                lines = body.strip("\n").split("\n")
                self.assertEqual(sum(l.startswith((" ", "-")) for l in lines), old, f"{path} {head}")
                self.assertEqual(sum(l.startswith((" ", "+")) for l in lines), new, f"{path} {head}")

    def test_the_boards_compatibles_are_documented(self):
        yaml = added("Documentation/devicetree/bindings/arm/qcom.yaml")
        self.assertIn('  "^kario,.*":\n    description: Kario\n',
                      added("Documentation/devicetree/bindings/vendor-prefixes.yaml"))
        for b, t in BOARDS.items():
            m = re.search(r'compatible = "(kario,[\w-]+)", "qcom,qcm6490";', code(added(DTS + t + ".dts")))
            self.assertTrue(m, t)
            self.assertIn(f"              - {m.group(1)}\n", yaml)


class Trees(unittest.TestCase):
    def test_on_the_module_as_the_idp(self):
        dtsi = added(DTS + "qcm6490-kario.dtsi")
        for inc in ("sc7280.dtsi", "pm7250b.dtsi", "pm7325.dtsi", "pm8350c.dtsi", "pmk8350.dtsi"):
            self.assertRegex(dtsi, rf'(?m)^#include "{re.escape(inc)}"$')
        for t in BOARDS.values():
            self.assertRegex(added(DTS + t + ".dts"), r'(?m)^/dts-v1/;\n\n#include "qcm6490-kario.dtsi"$')
        # The firmware's: TZ's GPIOs and memory map, as on the IDP.
        self.assertIn("gpio-reserved-ranges = <32 2>, <48 4>;", code(dtsi))
        self.assertIn('compatible = "qcom,rmtfs-mem"; reg = <0x0 0xf8500000 0x0 0x600000>;', code(dtsi))

    def test_the_debug_uart_is_the_consoles(self):
        dtsi = added(DTS + "qcm6490-kario.dtsi")
        self.assertIn("serial0 = &uart5;", code(dtsi))
        self.assertIn('stdout-path = "serial0:115200n8";', code(dtsi))
        self.assertTrue(enabled(dtsi, "uart5"))
        self.assertIn("console=ttyMSM0,115200", var(read(MACHINE), "PHONE_ABBOOT_CMDLINE"))

    # UFS alone: SG560D has no eMMC (kario's 24-sku-framework.md §9.2.2),
    # so not the IDP's sdhc_1, and no SD card holder on sdhc_2 while no
    # board has one (the machine's kernel builds their driver as a module).
    def test_the_storage(self):
        dtsi = added(DTS + "qcm6490-kario.dtsi")
        for label in ("ufs_mem_hc", "ufs_mem_phy"):
            self.assertTrue(enabled(dtsi, label), label)
        for b in BOARDS:
            for label in ("sdhc_1", "sdhc_2"):
                self.assertFalse(enabled(tree(b), label), f"{b}: {label}")

    # UFS's inline crypto engine (the machine's PHONE_QCM6490_ICE,
    # tests/qcom-ice-test.py): sc7280.dtsi's UFS host names the engine's
    # node, which the dtsi leaves enabled. Without the switch the carriers'
    # trees leave both as the SoC's; with it 0022 enables the engine in the
    # shared dtsi, for both carriers, as a board's tree must should the
    # SoC's leave it off. No tree takes qcom,ice from UFS or disables the
    # engine: with UFS's crypto built, UFS would not probe.
    def test_the_ufs_names_its_inline_crypto_engine(self):
        soc = read(SOC_UFS)
        ufs = soc[soc.index("\t\tufs_mem_hc: ufshc@1d84000 {\n"):]
        self.assertIn("\n\t\t\tqcom,ice = <&ice>;\n", ufs[:ufs.index("\n\t\t};\n")])
        ice = soc[soc.index("\t\tice: crypto@1d88000 {\n"):]
        ice = ice[:ice.index("\n\t\t};")]
        self.assertIn('compatible = "qcom,sc7280-inline-crypto-engine",', ice)
        self.assertNotIn("status", ice)
        on = patch_added(ICE_PATCH)
        self.assertEqual(blocks(on, "&ice"), [' status = "okay"; '])
        for b in BOARDS:
            with self.subTest(board=b):
                self.assertNotRegex(code(tree(b)), r"&ice\b|qcom,ice")
                self.assertTrue(enabled(tree(b) + on, "ice"))
                self.assertTrue(enabled(tree(b) + on, "ufs_mem_hc"))
        for p in sorted(os.listdir(os.path.join(KERNEL, "files"))):
            if p.endswith(".patch") and "-dts-" in p and p not in (PATCH, ICE_PATCH):
                self.assertNotRegex(code(patch_added(p)), r"&ice\b|qcom,ice|crypto@1d88000", p)

    def test_usb_c_over_pmic_glink(self):
        dtsi = added(DTS + "qcm6490-kario.dtsi")
        text = code(dtsi)
        self.assertIn('compatible = "qcom,qcm6490-pmic-glink", "qcom,pmic-glink";', text)
        self.assertIn("orientation-gpios = <&tlmm 140 GPIO_ACTIVE_HIGH>;", text)
        usb = "".join(blocks(dtsi, "&usb_1"))
        self.assertIn('dr_mode = "otg"; usb-role-switch;', usb)
        self.assertTrue(enabled(dtsi, "usb_1") and enabled(dtsi, "usb_1_hsphy") and enabled(dtsi, "usb_1_qmpphy"))
        for a, b in (("usb_1_dwc3_hs", "pmic_glink_hs_in"), ("usb_dp_qmpphy_out", "pmic_glink_ss_in")):
            self.assertIn(f"remote-endpoint = <&{b}>;", "".join(blocks(dtsi, "&" + a)))
            self.assertIn(f"remote-endpoint = <&{a}>;", "".join(blocks(dtsi, b + ": endpoint")))

    # usb_2 is the flip's fingerprint sensor's: the IDP's protected clocks
    # but its controller's.
    def test_the_flips_usb_2(self):
        flip, ref = tree("qcm6490-flip"), tree("qcm6490-ref")
        self.assertIn('dr_mode = "host";', "".join(blocks(flip, "&usb_2")))
        self.assertTrue(enabled(flip, "usb_2") and enabled(flip, "usb_2_hsphy"))
        self.assertFalse(blocks(ref, "&usb_2") or blocks(ref, "&usb_2_hsphy"))
        self.assertIn("GCC_USB30_SEC_MASTER_CLK", protected(ref))
        self.assertEqual(protected(flip), [c for c in protected(ref) if not c.startswith("GCC_USB30_SEC_")])

    def test_the_fingerprint_sensors_switch(self):
        flip = tree("qcm6490-flip")
        outputs = blocks(flip, r"[\w-]+")
        out = [b for b in outputs if 'compatible = "regulator-output";' in b]
        self.assertEqual(len(out), 1)
        supply = re.search(r"vout-supply = <&(\w+)>;", out[0]).group(1)
        fixed = "".join(blocks(flip, rf"{supply}: [\w@-]+"))
        self.assertIn('compatible = "regulator-fixed";', fixed)
        self.assertIn("gpio = <&tlmm 83 GPIO_ACTIVE_HIGH>; enable-active-high;", fixed)
        self.assertNotIn("regulator-output", code(tree("qcm6490-ref")))

    # The ADSP's APR firmware's sound card, as the Fairphone 5's: a call's
    # voice (q6voice) runs on it; AudioReach has none.
    def test_the_sound_card(self):
        dtsi = added(DTS + "qcm6490-kario.dtsi")
        amp = "".join(blocks(dtsi, r"max98357a: audio-codec-1"))
        self.assertIn('compatible = "maxim,max98357a"; #sound-dai-cells = <0>;', amp)
        self.assertIn("dai@16 { reg = <PRIMARY_MI2S_RX>; qcom,sd-lines = <0>; }", "".join(blocks(dtsi, "&q6afedai")))
        for label in ("lpass_rx_macro", "lpass_tx_macro", "lpass_va_macro", "lpass_tlmm"):
            body = "".join(blocks(dtsi, "&" + label))
            self.assertIn("<&q6afecc LPASS_HW_MACRO_VOTE LPASS_CLK_ATTRIBUTE_COUPLE_NO>", body, label)
        backs = {
            "qcm6490-ref": {"<&q6afedai PRIMARY_MI2S_RX>": "<&max98357a>",
                            "<&q6afedai TX_CODEC_DMA_TX_3>": "<&wcd9370 1>, <&swr1 0>, <&lpass_tx_macro 0>",
                            "<&q6afedai RX_CODEC_DMA_RX_0>": "<&wcd9370 0>, <&swr0 0>, <&lpass_rx_macro 0>"},
            "qcm6490-flip": {"<&q6afedai PRIMARY_MI2S_RX>": "<&max98357a>"},
        }
        for b in BOARDS:
            t, links = tree(b), dai_links(b)
            with self.subTest(board=b):
                self.assertNotRegex(t, r"audioreach|q6apm|q6prm")
                sound = "".join(blocks(t, "&sound"))
                self.assertIn('compatible = "fairphone,fp5-sndcard"; model = "Kario QCM6490";', sound)
                self.assertIn("pinctrl-0 = <&mi2s0_data0>, <&mi2s0_sclk>, <&mi2s0_ws>;", sound)
                self.assertEqual(links[:3], [(f"MultiMedia{n}", f"<&q6asmdai MSM_FRONTEND_DAI_MULTIMEDIA{n}>", None)
                                             for n in (1, 2, 3)])
                self.assertEqual({cpu: codec for _, cpu, codec in links[3:]}, backs[b])
                for label in ("swr0", "swr1", "lpass_rx_macro", "lpass_tx_macro", "lpass_va_macro"):
                    self.assertEqual(enabled(t, label), b == "qcm6490-ref", label)
        ref = tree("qcm6490-ref")
        codec = "".join(blocks(ref, r"wcd9370: audio-codec-0"))
        self.assertIn('compatible = "qcom,wcd9370-codec";', codec)
        self.assertIn("qcom,rx-device = <&wcd937x_rx>; qcom,tx-device = <&wcd937x_tx>;", codec)
        # The bottom microphone on AMIC1 (ADC1, the TX macro's SWR_ADC0).
        routes = re.search(r'audio-routing = ([^;]+);', "".join(blocks(ref, "&sound"))).group(1)
        pairs = set(zip(*[iter(re.findall(r'"([^"]+)"', routes))] * 2))
        self.assertLessEqual({("AMIC1", "MIC BIAS1"), ("TX SWR_ADC0", "ADC1_OUTPUT"), ("IN1_HPHL", "HPHL_OUT")}, pairs)
        self.assertNotIn("wcd9370", code(tree("qcm6490-flip")))

    def test_the_lpg(self):
        self.assertEqual(leds(tree("qcm6490-ref")), {1: "white:status", 2: "white:kbd_backlight"})
        # The first channel is the outer display's VCOM (the overlay's PWM 0).
        self.assertEqual(leds(tree("qcm6490-flip")), {2: "white:kbd_backlight", 3: "white:backlight"})
        bl = "".join(blocks(added(DTS + "qcm6490-kario.dtsi"), r"pm8350c_pwm_backlight: backlight"))
        self.assertIn('compatible = "pwm-backlight"; pwms = <&pm8350c_pwm 3 65535>;', bl)

    # kario's torch: one white flash LED, lit in torch mode at most at
    # led-max-microamp (PM8350C: 5 mA steps, 500 mA a channel). Its channel
    # and current are the design's until the schematics and the LED's
    # datasheet; without flash-max-microamp nothing can strobe it.
    def test_the_flash_led(self):
        for b in BOARDS:
            t = tree(b)
            with self.subTest(board=b):
                self.assertTrue(enabled(t, "pm8350c_flash"))
                self.assertEqual(flash_leds(t), {"led-0": ("white:flash", "color = <LED_COLOR_ID_WHITE>; "
                                                           "function = LED_FUNCTION_FLASH; led-sources = <1>; "
                                                           "led-max-microamp = <100000>;")})

    def test_the_firmware_paths(self):
        for b in BOARDS:
            t = tree(b)
            names = {}
            for label in re.findall(r"&(\w+) \{", code(t)):
                for body in blocks(t, "&" + label):
                    if m := re.search(r'firmware-name = "([^"]+)";', body):
                        names[label] = m.group(1)
            self.assertEqual(names, {k: f"{FIRMWARE_DIR}/{v}" for k, v in FIRMWARE.items()}, b)
            self.assertEqual(code(t).count("firmware-name"), len(FIRMWARE), b)


@unittest.skipUnless(KARIO, "no kario checkout")
class Kario(unittest.TestCase):
    def test_every_part_is_described_or_waits(self):
        for b in BOARDS:
            t = tree(b)
            waiting = dict(WAITING, **(FLIP_WAITING if b == "qcm6490-flip" else {}))
            for p in board(b)["part"]:
                c = p.get("compatible")
                if not c:
                    continue
                with self.subTest(board=b, part=p["name"]):
                    if c in waiting:
                        self.assertIn(waiting[c], comments(t))
                        self.assertNotIn(f'"{c}"', code(t))
                    else:
                        self.assertIn(c, DESCRIBED, "neither described nor waiting")
                        if DESCRIBED[c]:
                            self.assertTrue(enabled(t, DESCRIBED[c]), DESCRIBED[c])
                        else:
                            self.assertRegex(code(t), rf'compatible = "{re.escape(c)}"[,;]')

    def test_every_wiring_label_is_there_and_its_gpios_free(self):
        for b in BOARDS:
            t, w = tree(b), board(b)["wiring"]
            with self.subTest(board=b):
                self.assertEqual(wiring_labels(w) - labels(t) - SOC_LABELS, set())
                self.assertLessEqual({w[k] for k in ("panel_vcc", "panel_iovcc", "dsi_vdda")}, labels(t))
                gpios = {int(v.split()[1]) for v in w.values() if v.startswith("tlmm ")}
                self.assertEqual(gpios & tlmm_gpios(t), set())

    def test_the_lpg_names_the_boards(self):
        for b in BOARDS:
            t, bd = tree(b), board(b)
            with self.subTest(board=b):
                self.assertIn(bd["keyboard_backlight"], leds(t).values())
                if "notify" in bd.get("leds", {}):
                    self.assertIn(bd["leds"]["notify"], leds(t).values())
                self.assertEqual(bd["backlight"], "backlight")
                self.assertTrue(blocks(t, r"\w+: backlight"))
                if "outer_vcom" in bd["wiring"]:
                    label, pwm = bd["wiring"]["outer_vcom"].split()[:2]
                    self.assertEqual(label, "pm8350c_pwm")
                    self.assertNotIn(int(pwm) + 1, leds(t))

    # The Shell lights the LED class device [leds] torch names, and offers
    # no torch where the kernel has none of that name.
    def test_the_torch_is_the_boards(self):
        for b in BOARDS:
            t, torch = tree(b), board(b).get("leds", {}).get("torch")
            if torch is None:
                continue
            with self.subTest(board=b):
                self.assertTrue(enabled(t, "pm8350c_flash"))
                self.assertIn(torch, [name for name, _ in flash_leds(t).values()])

    def test_the_firmware_is_where_kario_puts_it(self):
        for b in BOARDS:
            fw = board(b).get("firmware")
            if fw is None:
                continue
            with self.subTest(board=b):
                self.assertEqual(fw["dir"], FIRMWARE_DIR)
                self.assertEqual(fw["files"], FIRMWARE)

    # ASoC numbers the PCMs in dai-link order: each PCM the board's [audio]
    # opens is a front end (q6asm's) at its place.
    def test_the_audio_pcms_are_front_ends(self):
        for b in BOARDS:
            audio, links = board(b).get("audio", {}), dai_links(b)
            for k in ("pcm", "earpiece_pcm", "call_speaker_pcm"):
                if k not in audio:
                    continue
                with self.subTest(board=b, pcm=k):
                    card, dev = re.fullmatch(r"(?:plug)?hw:(\d+),(\d+)", audio[k]).groups()
                    self.assertEqual(card, "0")
                    name, cpu, codec = links[int(dev)]
                    self.assertIsNone(codec, f"{audio[k]} is {name}, a back end")
                    self.assertIn("&q6asmdai ", cpu)


if __name__ == "__main__":
    unittest.main()
