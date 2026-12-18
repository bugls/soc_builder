"""test_regress.py — 回归：生成的顶层与现有手工顶层结构等价；4 个工程都能详细化；比对器和生成器的自测。"""
import contextlib
import io
import tempfile
import unittest
from pathlib import Path

import compare_top
import helpers as H
from socgen import emit, pipeline, vparse

REPRO = H.PROJECTS / "soc_v2_repro" / "soc.yaml"
DELIVER_TOP = H.DELIVER / "soc_top_v2.v"
DEMOS = ["demo_axi", "demo_ahb", "demo_apb_rb", "demo_fabric", "demo_views"]

# 生成的顶层与交付版逐端口一致（1643 个实例端口、149 个顶层引脚）。
# 交付包修订 2（2026-12-11）之前有 8 处差异：xbar S1 的 AWLEN / ARLEN 没接到 APB 桥、
# S0 的 BID / RID 两端悬空；修订后为空。
EXPECTED: list[str] = []


@unittest.skipUnless(DELIVER_TOP.is_file(), "没有 soc_v2/deliver（回归基准）")
class TestRegression(unittest.TestCase):
    """soc_v2_repro：用 9 条成组连接重新生成交付版那份手工逐线连的顶层。"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.r = pipeline.check(spec=REPRO, out=Path(cls.tmp.name) / "out")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_elaborates_clean(self):
        self.assertTrue(self.r["ok"], msg="\n".join(self.r["elab"]["lines"] if self.r["elab"] else []))
        self.assertEqual((self.r["elab"]["errors"], self.r["elab"]["warnings"]), (0, 0))

    def test_structure_matches_hand_written_top(self):
        out = Path(self.r["out"])
        A = compare_top.Netlist(DELIVER_TOP, compare_top.module_dirs([H.DELIVER / "modules"]),
                                [H.DELIVER / "include"])
        B = compare_top.Netlist(out / "rtl" / "soc_top_v2.v", compare_top.module_dirs([out / "rtl" / "modules"]),
                                [out / "rtl" / "include"])
        diffs = compare_top.compare(A, B)
        self.assertEqual(sorted(f"{k[0]}.{k[1]}" for k, _, _ in diffs), sorted(EXPECTED),
                         msg="与交付版不一致的实例端口:\n" + "\n".join(f"  {'.'.join(k)}: {x} / {y}" for k, x, y in diffs))
        self.assertGreater(len(set(A.conns) | set(B.conns)), 1600)
        self.assertEqual(compare_top.pin_compare(A, B), [])          # 149 个顶层引脚：名字、方向、位宽都一样
        self.assertEqual(len(B.pins), 149)
        self.assertEqual(len(A.pins), 149)

    def test_generated_files(self):
        files = set(self.r["files"])
        for f in ("rtl/soc_top_v2.v", "flist_shells.f", "flist_rtl.f", "sw/addr_map.h", "docs/addr_map.md",
                  "docs/wiring.md", "reports/conn.csv", "rtl/include/u_ddrc_top_inst.vh"):
            self.assertIn(f, files)
        out = Path(self.r["out"])
        top = (out / "rtl" / "soc_top_v2.v").read_text(encoding="utf-8")
        self.assertNotIn("\r", top)                                   # LF
        self.assertIn('`include "u_ddrc_top_inst.vh"', top)           # 超大实例放在 include 文件里
        self.assertIn("input  wire        dbg_awvalid", top)          # 外部主口的请求信号从引脚进来
        self.assertIn("output wire        dbg_awready", top)
        mods = vparse.parse_instances(vparse.uncomment(top))
        self.assertNotIn("u_ddrc_top", [m["inst"] for m in mods])    # 超大实例在 include 文件里
        inc = (out / "rtl" / "include" / "u_ddrc_top_inst.vh").read_text(encoding="utf-8")
        self.assertEqual([m["inst"] for m in vparse.parse_instances(vparse.uncomment(inc))], ["u_ddrc_top"])


class TestProjectsElaborate(unittest.TestCase):
    """4 个工程（1 个回归 + 3 个总线 demo）生成后都能过 pyslang：0 错误、0 警告。"""

    def test_all_projects(self):
        with tempfile.TemporaryDirectory() as td:
            for i, name in enumerate(["soc_v2_repro"] + DEMOS):
                spec = H.PROJECTS / name / "soc.yaml"
                r = pipeline.check(spec=spec, out=Path(td) / name)
                self.assertTrue(r["ok"], msg=f"{name}\n" + "\n".join(
                    x["level"] + " " + x["code"] + ": " + x["msg"] for x in r["diags"] if x["level"] == "error")
                    + "\n" + "\n".join(r["elab"]["lines"] if r["elab"] else []))
                self.assertEqual((r["elab"]["errors"], r["elab"]["warnings"]), (0, 0), msg=name)

    def test_demo_matrix(self):
        """总线覆盖矩阵：每个 demo 里该有的版本组合都在。"""
        want = {
            "demo_axi": [("axi4", "axi4"), ("axi3", "axi4"), ("axi4", "axi3"), ("axi4", "axi4lite"),
                         ("axi4lite", "axi4lite")],
            "demo_ahb": [("axi4lite", "axi4"), ("ahb_lite", "ahb"), ("ahb", "ahb_lite"), ("ahb_lite", "ahb_lite"),
                         ("apb4", "apb2"), ("apb4", "apb4")],
            "demo_apb_rb": [("axi4", "axi4"), ("apb3", "apb4"), ("apb3", "apb2"), ("custom", "custom")],
            "soc_v2_repro": [("axi4", "axi4"), ("axi4", "axi3"), ("apb3", "apb2")],
            "demo_fabric": [("axi4", "axi4"), ("axi3", "axi3"), ("apb3", "apb2")],
            "demo_views": [("axi4", "axi4"), ("apb3", "apb3"), ("apb3", "apb2")],
        }
        for name, pairs in want.items():
            d, p = H.plan_file(H.PROJECTS / name / "soc.yaml")
            self.assertEqual(p.diags.nerr, 0, msg=name)
            got = [(b["profile_m"], b["profile_s"]) for b in p.buses]
            for pair in pairs:
                self.assertIn(pair, got, msg=f"{name} 里缺少版本组合 {pair}")
            for b in p.buses:                                        # 每条连接在连线文档里都有逐信号表
                self.assertTrue(H.rows(p, b["tag"]), msg=f"{name} {b['tag']}")
            doc = emit.wiring_doc(d, p)
            self.assertEqual(doc.count("\n### "), len(p.buses), msg=name)


SUB = "module sub(input a, input b, output y);\nendmodule\n"
TOP_A = SUB + "module t(input a, input b, output y);\n  sub u(.a(a), .b(b), .y(y));\nendmodule\n"
TOP_ALIAS = SUB + "module t(input a, input b, output y);\n  wire n;\n  sub u(.a(a), .b(b), .y(n));\n  assign y = n;\nendmodule\n"
TOP_FLIP = SUB + "module t(input a, input b, input y);\n  sub u(.a(a), .b(b), .y(y));\nendmodule\n"
TOP_OPEN = SUB + "module t(input a, input b, output y);\n  sub u(.a(a), .b(b), .y());\nendmodule\n"
TOP_CONST = SUB + "module t(input a, output y);\n  wire c = 1'b0;\n  sub u(.a(a), .b(c), .y(y));\nendmodule\n"
TOP_TIE = SUB + "module t(input a, output y);\n  supply0 tie_lo;\n  sub u(.a(a), .b(tie_lo), .y(y));\nendmodule\n"
TOP_LIT = SUB + "module t(input a, output y);\n  sub u(.a(a), .b(1'b0), .y(y));\nendmodule\n"


class TestComparator(unittest.TestCase):
    """compare_top.py 自己的测试：名字不同但连法相同 -> 等价；方向、悬空、常量不同 -> 能查出来。"""

    def net(self, text, name):
        """顶层文件里只有顶层模块（和实际生成的一样），被例化的模块放在同目录的另一个文件里。"""
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "sub.v").write_text(SUB, encoding="utf-8")
            p = Path(td) / f"{name}.v"
            p.write_text(text.replace(SUB, ""), encoding="utf-8")
            return compare_top.Netlist(p, compare_top.module_dirs([Path(td)]))

    def test_alias_and_renaming_are_equivalent(self):
        self.assertEqual(compare_top.compare(self.net(TOP_A, "a"), self.net(TOP_ALIAS, "b")), [])

    def test_pin_direction_is_compared(self):
        pd = compare_top.pin_compare(self.net(TOP_A, "a"), self.net(TOP_FLIP, "b"))
        self.assertEqual([n for n, _, _ in pd], ["y"])

    def test_open_output_is_not_equivalent_to_pin(self):
        diffs = compare_top.compare(self.net(TOP_A, "a"), self.net(TOP_OPEN, "b"))
        self.assertEqual([(k, x, y) for k, x, y in diffs], [(("u", "y"), "K(pin:y)", "OPEN")])

    def test_constants(self):
        A, B, C = self.net(TOP_CONST, "a"), self.net(TOP_TIE, "b"), self.net(TOP_LIT, "c")
        self.assertEqual(compare_top.compare(A, B), [])                # 常量网络 / supply0 / 字面量是一回事
        self.assertEqual(compare_top.compare(A, C), [])
        self.assertIn("C:0", A.canon(("u", "b")))

    def test_cli_expect_list(self):
        with tempfile.TemporaryDirectory() as td:
            for name, text in (("a", TOP_A), ("b", TOP_OPEN)):
                (Path(td) / f"{name}.v").write_text(text, encoding="utf-8")
            args = [str(Path(td) / "a.v"), "--mods-a", td, str(Path(td) / "b.v"), "--mods-b", td]
            with contextlib.redirect_stdout(io.StringIO()) as buf:
                self.assertEqual(compare_top.main(args), 1)            # 没说是预期差异：退出码 1
                self.assertEqual(compare_top.main(args + ["--expect", "u.y"]), 0)
            self.assertIn("预料之外的不同: u.y", buf.getvalue())


class TestPipelineAndEmit(unittest.TestCase):
    def test_missing_spec_is_a_diag_not_a_crash(self):
        r = pipeline.run("check", H.PROJECTS / "nope.yaml")
        self.assertFalse(r["ok"])
        self.assertEqual((r["diags"][0]["code"], r["elab"]), ("SPEC", None))

    def test_no_files_written_when_invalid(self):
        d, p = H.plan_of(H.spec(insts=[dict(ip="apb_uart_lite", name="u_uart")],
                                conns=[{"m": "u_x", "s": "u_uart.apb"}]))     # u_x 不存在
        self.assertTrue(H.has(d, p, "CONN_REF", "u_x"))
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "out"
            r = pipeline.build(d, p, out=out)
            self.assertFalse(r["ok"])
            self.assertFalse(out.exists())

    def test_top_text_roundtrip(self):
        d, p = H.plan_file(H.PROJECTS / "demo_apb_rb" / "soc.yaml")
        text = emit.top_text(d, p)
        pins = vparse.parse_top_pins(text)
        self.assertEqual(set(pins), set(p.pins))
        for n, pin in p.pins.items():
            self.assertEqual(pins[n][0], pin.dir, msg=n)
        insts = vparse.parse_instances(vparse.uncomment(text))
        self.assertEqual(sorted(i["inst"] for i in insts), sorted(i.name for i in d.insts))
        self.assertTrue(text.startswith("//"))                         # 文件头注释
        self.assertIn("module soc_top (", text)
        self.assertIn("// ---- 片选译码", text)                          # 分段注释
        self.assertNotIn("\r", text)

    def test_addr_map_and_flist(self):
        d, p = H.plan_file(H.PROJECTS / "demo_ahb" / "soc.yaml")
        doc = emit.addr_map_text(d, p)
        for s in ("u_timer0.ahb", "0x2010_0000", "64KB", "u_ddrc_top.ahb", "1MB", "u_apb4.apb", "4KB"):
            self.assertIn(s, doc)
        hdr = emit.addr_map_header(d, p)
        self.assertIn("#define", hdr)
        self.assertIn("rtl/modules/ahb_lite_slave_example.v", emit.flist_text(d, False))
        real = [x for x in emit.flist_text(d, True).splitlines() if not x.startswith("//")]   # 只有登记了真实 RTL 的 IP
        self.assertTrue(any(x.startswith("+incdir+") for x in real))
        self.assertTrue(any("apb_uart_lite.v" in x and "modules" not in x for x in real))
        self.assertFalse(any("modules/apb_uart_lite.v" in x for x in real))
        self.assertIn("rtl/modules/ddrc_top.v", real)                  # ddrc_top 没有登记真实 RTL：仍用空壳


if __name__ == "__main__":
    unittest.main()
