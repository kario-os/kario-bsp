#!/usr/bin/env python3
"""Test that the QCM6490 phones' kernel builds in the GPI DMA engine
rescue mode's keypad and the flip's outer display may need, without a
kernel tree or a phone.

sc7280.dtsi (tests/qcm6490gpi/linux-yocto-6.18/, 6.18.54's lines) names
gpi_dma1, the second QUP's GPI DMA engine, in the dmas of that QUP's
serial engines, the keypad's i2c9 and the flip's outer display's spi10
among them; the carriers' tree enables it. Where the boot firmware leaves
a serial engine without its FIFO (FIFO_IF_DISABLE in its
GENI_IF_DISABLE_RO: GSI only; which of the module's are, nobody has read),
i2c-qcom-geni and spi-geni-qcom take the engine's channels, and while no
driver has registered the engine of_dma_request_slave_channel() answers
-EPROBE_DEFER, which their probes return. arm64's defconfig builds the
engine's driver, gpi, as a module, which udev loads from the root; in
phone-initramfs nothing does (rescue mode loads only the flip's outer
display's spi-geni-qcom and sharp-memory, kario's tools/sku.py
outer_modules), so its keypad and the outer display would never come up
there. phone-qcm6490.cfg builds it in and the machine's
PHONE_KERNEL_KCONFIG holds the .config to it, with the inline crypto
engine and without.

Checked: the fragment builds it in and no later fragment of the machine's
sets it otherwise; the contract holds it; the excerpts' buses name the
engine, the SoC's tree leaving it to the boards, and their drivers return
the deferral; the carriers' tree enables the engine. Given a kario
checkout: the machine's boards have their keypad's bus and their outer
display's SPI among the excerpt's serial engines, whose engine their tree
enables; kario reads the option built in, and rescue mode loads no module
for it: the flip's outer display's modules are spi-geni-qcom and
sharp-memory, the candybars' none; its kernel tree is the excerpts'
commit. Given a Linux tree at 6.18.54: the excerpts are its lines, the
option is the gpi module's tristate, a module in arm64's defconfig, and
fw_devlink waits for a DMA engine only when strict (a serial engine with
its FIFO never waits for it). Fails on edbd7f4 (the option left to
defconfig's module).

    qcm6490-gpi-dma-test.py [<kario checkout>] [<linux tree>]
"""
import importlib.util
import os
import re
import sys
import tomllib
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOP = os.path.dirname(HERE)
LAYERS = ("meta-kario-qcom", "meta-kario-sdm845", "meta-kario-qcm6490")
FRAGMENT = os.path.join(TOP, "meta-kario-qcm6490", "recipes-kernel", "linux", "files", "phone-qcm6490.cfg")
EXCERPT = os.path.join(HERE, "qcm6490gpi", "linux-yocto-6.18")
OPTION = "CONFIG_QCOM_GPI_DMA"
ENGINE = "gpi_dma1"
# The serial engines rescue mode uses: the keypad's I2C, the flip's outer
# display's SPI.
BUSES = ("i2c9", "spi10")
FLIP = "ref-flip-qcm6490-4g"
CANDYBARS = ("ref-t9-qcm6490-4g", "ref-qwerty-qcm6490-4g")
FLIP_MODULES = ["spi-geni-qcom", "sharp-memory"]
# The excerpts: these lines at the commit oe-core's linux-yocto_6.18.bb
# builds qemuarm64 from, at the openembedded-core kario's
# yocto/kas/phone-qemuarm64.yml pins.
QCM_VERSION = "6.18.54"
QCM_REV = "8372c22a7d24c8fa15b62e13c1b5524a94caf9dc"
SC7280 = "arch/arm64/boot/dts/qcom/sc7280.dtsi"
SPI_C = "drivers/spi/spi-geni-qcom.c"
I2C_C = "drivers/i2c/busses/i2c-qcom-geni.c"
OF_DMA_C = "drivers/dma/of-dma.c"
EXCERPTS = {
    "sc7280.dtsi": (SC7280, [(1589, 1609), (1683, 1704), (1766, 1785)]),
    "spi-geni-qcom.c": (SPI_C, [(706, 736)]),
    "i2c-qcom-geni.c": (I2C_C, [(752, 762), (884, 898), (949, 954)]),
    "of-dma.c": (OF_DMA_C, [(288, 306)]),
}
KARIO = None
LINUX = None


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_")[:-3], os.path.join(HERE, name))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


machine = load("qcm6490-machine-test.py")
carrier = load("qcm6490-carrier-dt-test.py")


def read(*p):
    with open(os.path.join(*p), encoding="utf-8") as f:
        return f.read()


def excerpt(name):
    """An excerpt's lines without its header: its ranges, a blank line
    between two."""
    ranges = EXCERPTS[name][1]
    n = sum(b - a + 1 for a, b in ranges) + len(ranges) - 1
    return "".join(read(EXCERPT, name).splitlines(True)[-n:])


def nodes(dts):
    """{label: body} of a tree's labelled nodes, comments dropped,
    whitespace runs as one space."""
    return {h.split(":")[0]: b for h, b in carrier.named_blocks(dts.strip(), r"\w+: [\w@,.-]+")}


def dma_engines(body):
    """The engines a node's dmas name, by label."""
    m = re.search(r"dmas = ([^;]*);", body)
    return re.findall(r"<&(\w+) ", m.group(1)) if m else []


def kernel_version(tree):
    with open(os.path.join(tree, "Makefile")) as f:
        head = f.read(4096)
    return tuple(re.search(rf"^{k} = (\d+)", head, re.M).group(1) for k in ("VERSION", "PATCHLEVEL", "SUBLEVEL"))


class Kernel(unittest.TestCase):
    def test_the_fragment_builds_it_in(self):
        self.assertEqual(machine.fragment(FRAGMENT).get(OPTION), "y")
        for ice in ("0", "1"):
            with self.subTest(ice=ice):
                self.assertEqual(machine.fragments(PHONE_QCM6490_ICE=ice).get(OPTION), "y")

    # Nothing in the initramfs loads it: the kernel contract task holds
    # the .config to it, so that a fragment leaving it a module fails the
    # build instead of a board's rescue mode.
    def test_the_contract_holds_it(self):
        for ice in ("0", "1"):
            with self.subTest(ice=ice):
                self.assertEqual(machine.required(machine.read(machine.MACHINE), PHONE_QCM6490_ICE=ice).get(OPTION),
                                 "y")


class Tree(unittest.TestCase):
    def test_the_buses_name_the_engine(self):
        soc = nodes(excerpt("sc7280.dtsi"))
        self.assertEqual(set(soc), {ENGINE, *BUSES})
        for bus in BUSES:
            with self.subTest(bus=bus):
                self.assertEqual(dma_engines(soc[bus]), [ENGINE, ENGINE])
                self.assertIn('dma-names = "tx", "rx";', soc[bus])
        self.assertIn('compatible = "qcom,sc7280-gpi-dma", "qcom,sm6350-gpi-dma";', soc[ENGINE])
        # The SoC's tree leaves the engine to the boards.
        self.assertIn('status = "disabled";', soc[ENGINE])

    def test_the_carriers_tree_enables_it(self):
        for b in carrier.BOARDS:
            with self.subTest(board=b):
                tree = carrier.tree(b)
                self.assertTrue(carrier.enabled(tree, ENGINE))
                self.assertEqual([s for s in carrier.blocks(tree, "&" + ENGINE) if "disabled" in s], [])

    # Without the FIFO (GSI only) each driver takes the engine's channels;
    # with no engine registered of_dma answers -EPROBE_DEFER, which the
    # probe returns (spi-geni-qcom falls back to its FIFO only on another
    # error; i2c-qcom-geni not at all).
    def test_their_drivers_wait_for_it(self):
        spi = excerpt("spi-geni-qcom.c")
        self.assertIn("\tfifo_disable = readl(se->base + GENI_IF_DISABLE_RO) & FIFO_IF_DISABLE;\n"
                      "\tswitch (fifo_disable) {\n\tcase 1:\n\t\tret = spi_geni_grab_gpi_chan(mas);\n", spi)
        self.assertIn("\t\t} else if (ret == -EPROBE_DEFER) {\n\t\t\treturn ret;\n\t\t}\n", spi)
        i2c = excerpt("i2c-qcom-geni.c")
        self.assertIn("\t\tfifo_disable = readl_relaxed(gi2c->se.base + GENI_IF_DISABLE_RO) & FIFO_IF_DISABLE;\n", i2c)
        self.assertIn("\tif (fifo_disable) {\n\t\t/* FIFO is disabled, so we can only use GPI DMA */\n"
                      "\t\tgi2c->gpi_mode = true;\n\t\tret = setup_gpi_dma(gi2c);\n\t\tif (ret)\n"
                      "\t\t\tgoto err_resources;\n", i2c)
        self.assertIn('\tgi2c->tx_c = dma_request_chan(gi2c->se.dev, "tx");\n\tif (IS_ERR(gi2c->tx_c)) {\n'
                      "\t\tret = dev_err_probe(gi2c->se.dev, PTR_ERR(gi2c->tx_c),\n", i2c)
        self.assertRegex(i2c, r"\nerr_resources:\n(\t[^\n]*\n|[a-z_]+:\n|\n)*\treturn ret;\n")
        of_dma = excerpt("of-dma.c")
        self.assertIn("\t\tif (ofdma) {\n\t\t\tchan = ofdma->of_dma_xlate(&dma_spec, ofdma);\n\t\t} else {\n"
                      "\t\t\tret_no_channel = -EPROBE_DEFER;\n", of_dma)
        self.assertTrue(of_dma.endswith("\treturn ERR_PTR(ret_no_channel);\n"))


class Kario(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not KARIO:
            raise unittest.SkipTest("no kario checkout")
        os.environ["KARIO_BSP_LAYERS"] = ":".join(os.path.join(TOP, l) for l in LAYERS)
        sys.path.insert(0, os.path.join(KARIO, "tools"))
        import sku
        cls.sku = sku

    def boards(self):
        """{board: its file} of kario's boards on the machine."""
        d = os.path.join(KARIO, "sku", "boards")
        out = {}
        for n in sorted(f for f in os.listdir(d) if f.endswith(".toml")):
            b = tomllib.loads(read(d, n))
            if b.get("machine") == "kario-qcm6490":
                out[n.removesuffix(".toml")] = b
        return out

    def test_its_kernel_tree_is_the_excerpts_commit(self):
        ks = read(KARIO, "tools", "kernel-src.py")
        self.assertEqual(re.search(r'(?m)^COMMIT = "([^"]*)"', ks).group(1), QCM_REV,
                         "kario's linux-yocto moved: copy its lines into tests/qcm6490gpi/linux-yocto-6.18/")

    # A board moving rescue mode's keypad or outer display to a bus of the
    # first QUP would take gpi_dma0, which no tree of the machine enables.
    def test_the_boards_buses_are_the_excerpts(self):
        boards = self.boards()
        self.assertEqual(set(boards), set(carrier.BOARDS))
        soc = nodes(excerpt("sc7280.dtsi"))
        for b, board in boards.items():
            w = board["wiring"]
            self.assertEqual(board["dtb"], carrier.BOARDS[b] + ".dtb")
            self.assertIn("keypad_bus", w, b)
            for key in ("keypad_bus", "outer_spi"):
                if key not in w:
                    continue
                with self.subTest(board=b, bus=key):
                    label = w[key].split()[0]
                    self.assertIn(label, soc)
                    for engine in dma_engines(soc[label]):
                        self.assertTrue(carrier.enabled(carrier.tree(b), engine), engine)
        self.assertEqual(boards["qcm6490-flip"]["wiring"]["outer_spi"].split()[0], "spi10")

    # tools/sku.py reads the machine's fragments (not defconfig): built in
    # there, rescue mode loads no module for it, and the flip's modules are
    # those of its outer display alone.
    def test_rescue_mode_loads_no_module_for_it(self):
        for b, board in self.boards().items():
            with self.subTest(board=b):
                self.assertEqual(self.sku.machine_settings(board)[0][OPTION][0], "y")
        self.assertEqual(self.sku.outer_modules(self.sku.resolve(FLIP)), FLIP_MODULES)
        for s in CANDYBARS:
            with self.subTest(sku=s):
                self.assertEqual(self.sku.outer_modules(self.sku.resolve(s)), [])
        self.assertNotIn(OPTION, self.sku.OUTER_MODULES)


class Linux(unittest.TestCase):
    def setUp(self):
        if not LINUX:
            self.skipTest("no Linux tree at 6.18 given")

    def source(self, path):
        return read(LINUX, path)

    def test_it_is_6_18_54(self):
        self.assertEqual(".".join(kernel_version(LINUX)), QCM_VERSION)

    def test_the_excerpts_are_the_trees_lines(self):
        self.assertEqual(sorted(os.listdir(EXCERPT)), sorted(EXCERPTS))
        for name, (path, ranges) in EXCERPTS.items():
            with self.subTest(excerpt=name):
                lines = self.source(path).splitlines(True)
                want = "\n".join("".join(lines[a - 1:b]) for a, b in ranges)
                self.assertTrue(read(EXCERPT, name).endswith("\n\n" + want))

    def test_the_option_is_the_gpi_module(self):
        self.assertRegex(self.source("drivers/dma/qcom/Kconfig"), rf"(?m)^config {OPTION[7:]}\n\s+tristate ")
        self.assertRegex(self.source("drivers/dma/qcom/Makefile"), rf"(?m)^obj-\$\({OPTION}\) \+= gpi\.o$")
        self.assertRegex(self.source("arch/arm64/configs/defconfig"), rf"(?m)^{OPTION}=m$")

    # Every serial engine of the second QUP names the engine; fw_devlink
    # makes none of them wait for it unless fw_devlink.strict is given.
    def test_every_serial_engine_of_the_qup_names_it(self):
        soc = nodes(self.source(SC7280))
        qup = [l for l in soc if (m := re.fullmatch(r"(?:i2c|spi)(\d+)", l)) and 8 <= int(m.group(1)) <= 15]
        self.assertEqual(len(qup), 16)
        for label in qup:
            self.assertEqual(dma_engines(soc[label]), [ENGINE, ENGINE], label)
        prop = self.source("drivers/of/property.c")
        self.assertIn("\t{ .parse_prop = parse_dmas, .optional = true, },\n", prop)
        self.assertIn("\t\tif (s->optional && !fw_devlink_is_strict()) {\n", prop)


if __name__ == "__main__":
    while len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        arg = sys.argv.pop(1)
        if os.path.isfile(os.path.join(arg, "tools", "kernel-src.py")):
            KARIO = os.path.abspath(arg)
        elif os.path.isfile(os.path.join(arg, "Makefile")) and kernel_version(arg)[:2] == ("6", "18"):
            LINUX = arg
        else:
            sys.exit("%s: neither a kario checkout nor a Linux tree at 6.18" % arg)
    machine.KARIO = KARIO
    unittest.main()
