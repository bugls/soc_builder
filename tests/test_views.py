"""test_views.py — 多视图：RB_CTL / DFT / 维测 / IO 是同一份 soc_top 连线的不同视角。

覆盖：soc.yaml 新段的解析与校验、同名自动连线、信号扇出、top: 绑定、伪 IO 模块、
顶层生成与视图 payload；验收时发现的逻辑漏洞每条一个用例（ReviewFixes）。
"""
import csv
import io
import shutil
import tempfile
import unittest
from pathlib import Path

import yaml

from helpers import PROJECTS, diags, has, plan_file, plan_of, spec

from socgen import catalog as cat, emit, pipeline, view
from socgen.design import Design
from socgen.plan import Plan
from socgen.pipeline import build

DEMO = PROJECTS / "demo_views" / "soc.yaml"
PBRIDGE = dict(ip="axi4_apb_bridge", name="u_pb", unused=["axi"])      # 只用它的 APB3 主口


def _glue(name="u_glue", **kw):
    d = {"ip": "glue_demo", "name": name}
    d.update(kw)
    return d


def _rb(name="u_rb", **kw):
    d = {"ip": "rb_demo", "name": name, "unused": ["apb"]}
    d.update(kw)
    return d


def _uart(name):
    return {"ip": "apb_uart_lite", "name": name, "unused": ["apb"]}


class DemoViewsProject(unittest.TestCase):
    """演示工程 demo_views 应该一路干净：0 错误，2 条已知的 CONN_NARROW 警告（真实设计里也是截位）。"""

    @classmethod
    def setUpClass(cls):
        cls.d, cls.p = plan_file(DEMO)

    def test_no_diag(self):
        self.assertEqual(self.d.diags.nerr, 0, self.d.diags.lines())
        self.assertEqual(self.p.diags.nerr, 0, self.p.diags.lines())
        warns = [x for x in self.p.diags.items if x.level == "warning"]
        self.assertEqual(len(warns), 2, self.p.diags.lines())
        self.assertEqual({x.code for x in warns}, {"CONN_NARROW"})     # awlen / arlen 8 位 -> 4 位

    def test_sections_parsed(self):
        d = self.d
        self.assertEqual([g["name"] for g in d.rb_groups], ["uart", "spi", "i2c", "gpio", "debug", "status"])
        self.assertEqual(d.rb_groups[0]["signals"], ["cfg_uart_en", "cfg_uart_baud"])
        self.assertEqual([(x.a, x.b) for x in d.rb_conns],
                         [("u_rb.cfg_dbg_en", "top:cfg_dbg_en"), ("top:cfg_boot_mode", "u_rb.cfg_boot_mode")])
        self.assertEqual(len(d.dft_conns), 11)
        self.assertEqual(len(d.dbg), 7)
        self.assertEqual(len(d.io), 8)
        self.assertEqual((d.io_module, d.io_instance), ("soc_io", "u_io"))

    def test_instances_are_real(self):
        """演示工程用的是真实 IP：BOOM 子系统 + 真实外设 + 三个寄存器 / 粘合 / DFT 空壳。"""
        ips = {i.name: i.ip.name for i in self.d.insts}
        self.assertEqual(ips["u_chiptop"], "ChipTop")
        self.assertEqual(ips["u_ddrc_top"], "ddrc_top")
        self.assertEqual(ips["u_dw_ssi"], "DW_apb_ssi")
        self.assertEqual(ips["u_dw_i2c"], "DW_apb_i2c")
        self.assertEqual(ips["u_rb"], "rb_ctl")
        self.assertEqual(ips["u_glue"], "glue_sys")
        self.assertEqual(ips["u_dft"], "dft_ctrl")
        self.assertEqual(self.d.top, "soc_top_views")

    def test_irq_num_and_cpu(self):
        w = {x.src: x for x in self.d.irqs}
        self.assertEqual([(w[k].num, w[k].cpu) for k in
                          ("u_dw_ssi.irq", "u_dw_i2c.irq", "u_uart.irq", "u_gpio.irq", "u_rb.irq")],
                         [(3, "u_chiptop"), (4, "u_chiptop"), (5, "u_chiptop"), (6, "u_chiptop"), (7, "u_chiptop")])

    def test_same_name_auto_link(self):
        """RB 里同名信号自动连：rb.cfg_uart_en -> glue.cfg_uart_en，glue.sts_glue_idle -> rb.sts_glue_idle。"""
        auto = {(x["from"], x["to"]) for x in self.p.siglinks if x["auto"]}
        self.assertIn(("u_rb.cfg_uart_en", "u_glue.cfg_uart_en"), auto)
        self.assertIn(("u_rb.sts_glue_idle", "u_glue.sts_glue_idle"), auto)   # 状态位（输入）也能自动连
        # RB_CTL 的扫描端口归 DFT 视图管，RB 里不能被同名规则抢走
        self.assertEqual({x["from"] for x in self.p.siglinks if x["auto"] and "dft" in x["from"]}, set())
        self.assertEqual({x["section"] for x in self.p.siglinks}, {"rb", "dft"})

    def test_explicit_wins_over_auto(self):
        """显式写在 dft_conns 里的 dft_scan_clk 来自顶层，不再被同名规则抢走。"""
        links = {(x["from"], x["to"]): x for x in self.p.siglinks}
        self.assertIn(("top:dft_scan_clk", "u_dft.dft_scan_clk"), links)
        self.assertFalse(links[("top:dft_scan_clk", "u_dft.dft_scan_clk")]["auto"])

    def test_top_bound_clk_rst(self):
        """顶层直接进来的时钟：u_glue.clk / rst_n 和 u_ddrc_top.osc_clk 都不经过 CRG。"""
        p = self.p
        for pin in ("clk_glue", "rst_glue_n", "osc_clk"):
            self.assertEqual(p.pins[pin].dir, "input")
        self.assertEqual(p.conn[("u_glue", "clk")], "clk_glue")
        self.assertEqual(p.conn[("u_glue", "rst_n")], "rst_glue_n")
        self.assertEqual(p.conn[("u_ddrc_top", "osc_clk")], "osc_clk")

    def test_crg_clock_out_to_top(self):
        """CRG 直接输出到顶层的时钟：u_crg.clk_core 扇出到 clk_core_out，clk_locked 也引出来。"""
        p = self.p
        self.assertEqual(p.pins["clk_core_out"].dir, "output")
        self.assertEqual(p.pins["clk_locked"].dir, "output")
        self.assertIn("clk_core_out", p.pins)
        # 原来的 clk_core 网络还在，扇出只是多一根 assign
        self.assertIn(("u_crg", "clk_core"), p.conn)
        self.assertTrue(p.conn[("u_crg", "clk_core")].startswith("clk_core"))
        self.assertEqual(p.conn[("u_crg", "clk_locked")], "clk_locked")

    def test_dbg_reuses_exported_pin(self):
        """维测：已经导出到同名的顶层引脚就复用，不再新增引脚。"""
        p = self.p
        self.assertEqual(p.conn[("u_chiptop", "jtag_TDO")], "jtag_TDO")
        self.assertEqual(p.pins["jtag_TDO"].dir, "output")
        self.assertEqual(p.conn[("u_chiptop", "axi4_mem_0_clock")], "axi4_mem_0_clock")
        self.assertEqual(len(p.dbgrows), 7)

    def test_pseudo_io_module(self):
        p = self.p
        self.assertEqual(len(p.pseudo), 1)
        m = p.pseudo[0]
        self.assertEqual((m["module"], m["instance"]), ("soc_io", "u_io"))
        ports = {x["name"]: x["dir"] for x in m["ports"]}
        self.assertEqual(ports["pad_uart_txd"], "inout")
        self.assertEqual(ports["pad_spi_sclk"], "inout")
        self.assertEqual(ports["pad_i2c_sda"], "inout")
        # 核心侧端口名是"实例名_端口名"：小 IP 的输出 -> IO 模块的输入，位宽相同
        self.assertEqual(ports["u_uart_uart_txd"], "input")
        self.assertEqual(ports["u_uart_uart_rxd"], "output")
        self.assertEqual(ports["u_dw_ssi_sclk_out"], "input")
        byname = {x["name"]: x for x in m["ports"]}
        self.assertEqual(byname["u_uart_uart_txd"]["pad"], "pad_uart_txd")
        self.assertEqual(byname["pad_uart_txd"]["core"], "u_uart_uart_txd")
        self.assertEqual(byname["pad_uart_txd"]["width"], byname["u_uart_uart_txd"]["width"])
        # PAD 引脚送到顶层，而且小 IP 原来的 uart_txd / uart_rxd 不再直接导出顶层
        self.assertEqual(p.pins["pad_uart_txd"].dir, "inout")
        self.assertNotIn("uart_txd", p.pins)
        self.assertNotIn("uart_rxd", p.pins)
        self.assertNotIn("spi_sclk", p.pins)               # SPI 的引脚也归 PAD 了

    def test_views_payload(self):
        v = view.design_view(self.d, self.p)["views"]
        self.assertEqual(set(v), {"crg", "rb", "dft", "irq", "dbg", "io"})
        # CRG：中心是 CRG，左边是进 CRG 的顶层引脚（clk_ref / por_n / ext_rst_n），右边是 CRG 直接输出到顶层的时钟
        crg = v["crg"]
        hub = [n for n in crg["nodes"] if n["kind"] == "hub"]
        self.assertEqual([n["id"] for n in hub], ["u_crg"])
        hrows = {r["label"]: r for r in hub[0]["rows"]}
        self.assertEqual(hrows["clk_ref / por_n"]["dir"], "in")     # 进 CRG 的参考时钟 / 上电复位成组一行
        self.assertEqual(hrows["clk_ref / por_n"]["ports"], ["clk_ref", "por_n"])
        self.assertEqual(hrows["ext_rst_n"]["kind"], "rst")          # 只有复位、没有配对的时钟
        self.assertEqual(hrows["core"]["kind"], "domain")
        self.assertEqual(hrows["osc"]["state"], "free")            # osc 域没人绑定（osc_clk 直接来自顶层）
        self.assertEqual(hrows["clk_core"]["dir"], "out")
        self.assertIn("clk_core_out", hrows["clk_core"]["note"])
        pins = [n for n in crg["nodes"] if n["kind"] == "pin"]
        self.assertIn("top:clk_ref", [n["id"] for n in pins])
        self.assertIn("top:clk_core_out", [n["id"] for n in pins])
        self.assertTrue(all(len(n["rows"]) == 1 for n in pins))
        self.assertTrue(any(e["from"] == "top:clk_ref" and e["to"] == "u_crg.clk_ref" for e in crg["edges"]))
        self.assertTrue(any(e["from"] == "u_crg.clk_core" and e["to"] == "top:clk_core_out" for e in crg["edges"]))
        # 顶层直连时钟：u_ddrc_top.osc_clk / u_glue.clk 来自顶层引脚
        ddrc = [n for n in crg["nodes"] if n["id"] == "u_ddrc_top"][0]
        osc = [r for r in ddrc["rows"] if r["label"] == "osc_clk"][0]   # 只有时钟、没有复位
        self.assertEqual(osc["note"], "顶层引脚 osc_clk；无复位")
        glue = [n for n in crg["nodes"] if n["id"] == "u_glue"][0]
        self.assertEqual({r["label"] for r in glue["rows"]}, {"clk / rst_n"})   # 时钟复位成组一行
        self.assertEqual(glue["rows"][0]["ports"], ["clk", "rst_n"])
        self.assertTrue(any(e["from"] == "top:clk_glue" for e in crg["edges"]))
        # RB：hub 只有 u_rb，行按分组打标签；扫描端口不在 RB 视图里出现
        rb = v["rb"]
        self.assertEqual([n["id"] for n in rb["nodes"] if n["kind"] == "hub"], ["u_rb"])
        self.assertEqual({g["name"] for g in rb["groups"]}, {"uart", "spi", "i2c", "gpio", "debug", "status"})
        rows = {r["label"]: r for n in rb["nodes"] for r in n["rows"]}
        self.assertEqual(rows["cfg_uart_en"]["group"], "uart")
        self.assertEqual(rows["sts_glue_idle"]["group"], "status")
        self.assertNotIn("dft_scan_en", rows)
        # DFT：全是 dft_ 开头的信号，扫描链 u_dft -> u_rb -> u_glue -> u_dft
        dft = v["dft"]
        self.assertEqual([n["id"] for n in dft["nodes"] if n["kind"] == "hub"], ["u_dft"])
        labels = {r["label"] for n in dft["nodes"] for r in n["rows"] if n["kind"] == "hub"}
        self.assertTrue(labels and all(x.startswith("dft_") for x in labels), labels)
        self.assertTrue(any(e["from"] == "u_dft.dft_scan_out" and e["to"] == "u_rb.dft_scan_in" for e in dft["edges"]))
        self.assertTrue(any(e["from"] == "u_rb.dft_scan_out" and e["to"] == "u_glue.dft_scan_in" for e in dft["edges"]))
        self.assertTrue(any(e["from"] == "u_glue.dft_scan_out" and e["to"] == "u_dft.dft_scan_in" for e in dft["edges"]))
        # 中断视图：5 个中断号标在 CPU 那一侧
        irq = v["irq"]
        cpu = [n for n in irq["nodes"] if n["id"] == "u_chiptop"][0]
        self.assertEqual({r["label"] for r in cpu["rows"]}, {"#3", "#4", "#5", "#6", "#7"})
        # 维测：BOOM 的真实端口，顶层引脚是箭头节点
        dbg = v["dbg"]
        self.assertTrue(all(n["kind"] == "pin" for n in dbg["nodes"] if n["id"].startswith("top:")))
        self.assertIn("u_chiptop.jtag_TDO", [r["id"] for n in dbg["nodes"] for r in n["rows"]])
        # IO 视图：IO 模块 + 顶层 PAD
        io = v["io"]
        self.assertIn("u_io", [n["id"] for n in io["nodes"]])
        self.assertTrue(any(e["to"].startswith("top:pad_uart") for e in io["edges"]))
        self.assertEqual(len([n for n in io["nodes"] if n["kind"] == "pin"]), 8)
        # 每个视图的边两端都能在节点行里找到（前端按行画线）
        for name, vv in v.items():
            ids = {r["id"] for n in vv["nodes"] for r in n["rows"]}
            for e in vv["edges"]:
                self.assertIn(e["from"], ids, f"{name}: {e['from']}")
                self.assertIn(e["to"], ids, f"{name}: {e['to']}")


class ViewsEmit(unittest.TestCase):
    """生成的 RTL / flist / 文档里能看到多视图的产物。"""

    @classmethod
    def setUpClass(cls):
        cls.td = tempfile.TemporaryDirectory()
        cls.out = Path(cls.td.name)
        cls.d, cls.p = plan_file(DEMO)
        cls.files = emit.write_outputs(cls.d, cls.p, cls.out)
        cls.top = (cls.out / "rtl" / "soc_top_views.v").read_text(encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        cls.td.cleanup()

    def test_pseudo_module_file(self):
        f = self.out / "rtl" / "modules" / "soc_io.v"
        self.assertTrue(f.is_file())
        txt = f.read_text(encoding="utf-8")
        self.assertIn("module soc_io", txt)
        self.assertIn("inout", txt)
        self.assertIn("pad_uart_txd", txt)

    def test_top_instantiates_io_module(self):
        self.assertIn("soc_io", self.top)
        self.assertIn("u_io", self.top)
        self.assertIn("inout", self.top)
        self.assertIn("pad_uart_txd", self.top)

    def test_flist_has_pseudo_module(self):
        f = self.out / "flist_shells.f"
        self.assertTrue(f.is_file())
        self.assertIn("soc_io.v", f.read_text(encoding="utf-8"))

    def test_wiring_doc_lists_views(self):
        doc = (self.out / "docs" / "wiring.md").read_text(encoding="utf-8")
        for key in ("信号级连接", "维测", "IO 视图", "中断"):
            self.assertIn(key, doc)
        self.assertIn("pad_uart_txd", doc)
        self.assertIn("u_rb.cfg_uart_en", doc)
        self.assertIn("dft_scan_out", doc)


class ViewsSpecErrors(unittest.TestCase):
    """soc.yaml 新段写错时的诊断。"""

    def test_rb_conn_unknown_inst(self):
        d, p = plan_of(spec(insts=[_rb()], rb_conns=[{"from": "u_nope.cfg_en", "to": "top:cfg_en"}]))
        self.assertTrue(diags(d, p, "SPEC_RB"))

    def test_rb_conn_same_port(self):
        d, p = plan_of(spec(insts=[_rb()], rb_conns=[{"from": "u_rb.cfg_en", "to": "u_rb.cfg_en"}]))
        self.assertTrue(diags(d, p, "SPEC_RB"))

    def test_dft_conn_bad_port(self):
        d, p = plan_of(spec(insts=[_rb()], dft_conns=[{"from": "u_rb.nope", "to": "top:scan_en"}]))
        self.assertTrue(diags(d, p, "SPEC_DFT"))

    def test_dbg_unknown_port(self):
        d, p = plan_of(spec(insts=[_glue()], dbg=[{"src": "u_glue.nope", "pin": "dbg_x"}]))
        self.assertTrue(diags(d, p, "SPEC_DBG"))

    def test_dbg_duplicate_pin(self):
        d, p = plan_of(spec(insts=[_glue()], dbg=[{"src": "u_glue.pc_obs", "pin": "dbg_x"},
                                                  {"src": "u_glue.lr_obs", "pin": "dbg_x"}]))
        self.assertTrue(diags(d, p, "DBG_CONFLICT") or diags(d, p, "SPEC_DBG"))

    def test_io_duplicate_pad(self):
        d, p = plan_of(spec(insts=[_rb()], io=[{"pad": "pad_a", "src": "u_rb.cfg_en"},
                                               {"pad": "pad_a", "src": "u_rb.cfg_irq_en"}]))
        self.assertTrue(diags(d, p, "SPEC_IO"))

    def test_io_instance_name_clash(self):
        d, p = plan_of(spec(insts=[_glue()], io=[{"pad": "pad_a", "src": "u_glue.sts_busy"}],
                            io_instance="u_glue"))
        self.assertTrue(diags(d, p, "SPEC_IO"))

    def test_irq_num_duplicate(self):
        d, p = plan_of(spec(insts=[_rb()], irqs=[{"src": "u_rb.irq", "pin": "irq_a", "num": 5},
                                                 {"src": "u_rb.irq", "pin": "irq_b", "num": 5}]))
        self.assertTrue(diags(d, p, "IRQ_NUM_DUP"))

    def test_irq_cpu_unknown(self):
        d, p = plan_of(spec(insts=[_rb()], irqs=[{"src": "u_rb.irq", "pin": "irq_a", "num": 1,
                                                  "cpu": "u_nope"}]))
        self.assertTrue(diags(d, p, "SPEC_IRQ"))

    def test_top_clk_pin_bad_name(self):
        d, p = plan_of(spec(insts=[_glue(clocks={"clk": "top:1bad"}, resets={"rst_n": "top:rst_x"})]))
        self.assertTrue(diags(d, p, "SPEC_CLK"))


class ViewsPlan(unittest.TestCase):
    """连线规则：位宽、冲突、扇出、顶层方向。"""

    def test_width_mismatch(self):
        d, p = plan_of(spec(insts=[_rb(), _glue()],
                            rb_conns=[{"from": "u_rb.cfg_en", "to": "u_glue.cfg_mode"}]))
        self.assertTrue(diags(d, p, "SIG_WIDTH"))

    def test_input_to_input_rejected(self):
        d, p = plan_of(spec(insts=[_rb(), _glue()],
                            rb_conns=[{"from": "u_rb.sts_busy", "to": "u_glue.cfg_en"}]))
        self.assertTrue(diags(d, p, "SIG_DIR"))

    def test_fanout_shares_net(self):
        """一个 RB 配置位可以扇出到多个 IP：共用同一根网络。"""
        d, p = plan_of(spec(insts=[_rb(), _glue("u_glue"), _glue("u_glue2")],
                            rb_conns=[{"from": "u_rb.cfg_thold", "to": "u_glue.cfg_thold"},
                                      {"from": "u_rb.cfg_thold", "to": "u_glue2.cfg_thold"}]))
        self.assertEqual(diags(d, p, "SIG_CONFLICT"), [])
        self.assertEqual(p.conn[("u_glue", "cfg_thold")], p.conn[("u_glue2", "cfg_thold")])
        self.assertEqual(p.conn[("u_rb", "cfg_thold")], p.conn[("u_glue", "cfg_thold")])

    def test_input_double_drive(self):
        d, p = plan_of(spec(insts=[_rb("u_rb"), _rb("u_rb2"), _glue()],
                            rb_conns=[{"from": "u_rb.cfg_en", "to": "u_glue.cfg_en"},
                                      {"from": "u_rb2.cfg_en", "to": "u_glue.cfg_en"}]))
        self.assertTrue(diags(d, p, "SIG_CONFLICT"))

    def test_dbg_and_io_to_top(self):
        d, p = plan_of(spec(insts=[_rb()],
                            dbg=[{"src": "u_rb.cfg_en", "pin": "dbg_cfg_en", "group": "cfg"}],
                            io=[{"pad": "pad_irq", "src": "u_rb.cfg_irq_en", "group": "irq"}]))
        self.assertEqual(diags(d, p, "DBG_CONFLICT"), [])
        self.assertEqual(p.pins["dbg_cfg_en"].dir, "output")
        self.assertEqual(p.pins["pad_irq"].dir, "inout")
        self.assertEqual(p.conn[("u_rb", "cfg_en")], "dbg_cfg_en")

    def test_dbg_conflict_with_pin(self):
        d, p = plan_of(spec(insts=[_glue()],
                            dbg=[{"src": "u_glue.pc_obs", "pin": "clk_glue"},
                                 {"src": "u_glue.lr_obs", "pin": "clk_glue"}],
                            ))
        self.assertTrue(diags(d, p, "DBG_CONFLICT"))


class ViewsBuild(unittest.TestCase):
    """build 出来的工程能过 pyslang（伪 IO 模块也进 flist）。"""

    def test_build_demo_views_ok(self):
        r = build(spec=str(DEMO))
        self.assertTrue(r.get("ok"), r.get("diags") and [x["msg"] for x in r["diags"] if x["level"] == "error"][:3])
        self.assertEqual(r["errors"], 0)


# ============================================================================
# 验收 Coze 交付时发现的逻辑漏洞：每条一个用例
# ============================================================================
class ReviewFixes(unittest.TestCase):

    def test_row_dir_is_in_out(self):
        """视图行里的方向统一成 in / out / inout（空 = 没有方向的行）：前端按 in / out 判断拖线时谁是驱动。
        交付版在 RB / DFT / 维测 / IO 行里写的是 input / output，画布上拖线永远接不上。"""
        d, p = plan_file(DEMO)
        v = view.design_view(d, p)["views"]
        for name, vv in v.items():
            for n in vv["nodes"]:
                for r in n["rows"]:
                    self.assertIn(r["dir"], ("", "in", "out", "inout"), f"{name}: {r['id']}")

    def test_top_pin_dir_follows_plan(self):
        """连线两端写反（from 是输入端口、to 是顶层引脚）：引脚箭头按引脚的实际方向画，不按书写顺序。"""
        d, p = plan_of(spec(insts=[_rb()], rb_conns=[{"from": "u_rb.sts_busy", "to": "top:sts_top"}]))
        self.assertEqual(p.pins["sts_top"].dir, "input")
        pin = [n for n in view.sig_view(d, p, "rb")["nodes"] if n["id"] == "top:sts_top"][0]
        self.assertEqual(pin["rows"][0]["dir"], "in")

    def test_link_order_follows_port_direction(self):
        """连线两端写反了（或同名自动连是从输入那一头起算的）：视图、文档、conn.csv 里都按 驱动 -> 接收 排。
        交付版按书写顺序画，glue 的状态位回给寄存器块的那两根线找不到锚点，画不出来。"""
        # 写反了：from 是寄存器块的输入，to 是 glue 的输出
        d, p = plan_of(spec(insts=[_rb(), _glue()],
                            rb_conns=[{"from": "u_rb.sts_busy", "to": "u_glue.sts_busy"},
                                      {"from": "top:pc_obs", "to": "u_glue.pc_obs"}]))
        self.assertEqual((d.diags.nerr, p.diags.nerr), (0, 0), d.diags.lines() + p.diags.lines())
        ends = {(e["from"], e["to"]) for e in view.sig_view(d, p, "rb")["edges"]}
        self.assertIn(("u_glue.sts_busy", "u_rb.sts_busy"), ends)
        self.assertIn(("top:pc_obs", "u_glue.pc_obs"), ends)
        def check_ends(ends):             # IP 上的行：线的起点是输出行、终点是输入行（锚点才都在）；顶层引脚两头都有锚点
            rows = {r["id"]: r["dir"] for n in view.sig_view(d, p, "rb")["nodes"] for r in n["rows"]}
            for a, b in ends:
                self.assertIn(rows[a], ("out", "in"), a)
                self.assertIn(rows[b], ("out", "in"), b)
                if not a.startswith("top:"):
                    self.assertEqual(rows[a], "out", a)
                if not b.startswith("top:"):
                    self.assertEqual(rows[b], "in", b)
        check_ends(ends)
        self.assertIn("u_glue.sts_busy,u_rb.sts_busy", emit.conn_csv(p))
        self.assertIn("| `u_glue.sts_busy` | `u_rb.sts_busy` |", emit.wiring_doc(d, p))
        self.assertIn("u_glue.sts_busy  ->  u_rb.sts_busy", "\n".join(emit.header_comment(d, p)))
        # 同名自动连（glue 的输出 -> 寄存器块的状态输入）：记录的 from 是输入那一头，画的时候也要正过来
        d, p = plan_file(DEMO)
        ends = {(e["from"], e["to"]) for e in view.sig_view(d, p, "rb")["edges"]}
        self.assertIn(("u_glue.sts_glue_idle", "u_rb.sts_glue_idle"), ends)
        check_ends(ends)

    def test_fanout_from_exported_pin(self):
        """IP 描述里已经导出的输出（引脚名 = 端口名）还能在信号视图里再接给别的 IP。
        交付版把它当成"已连到别处"报 SIG_CONFLICT。"""
        d, p = plan_of(spec(insts=[_uart("u_uart"), _glue()],
                            rb_conns=[{"from": "u_uart.uart_txd", "to": "u_glue.cfg_en"}]))
        self.assertEqual(diags(d, p, "SIG_CONFLICT"), [])
        self.assertEqual(p.conn[("u_glue", "cfg_en")], "uart_txd")
        self.assertEqual(p.pins["uart_txd"].dir, "output")

    def test_fanout_after_top_link(self):
        """输出先接到顶层引脚，再扇出给另一个 IP：三者共用一根网络，引脚由 assign 驱动。"""
        d, p = plan_of(spec(insts=[_rb(), _glue()],
                            rb_conns=[{"from": "u_rb.cfg_en", "to": "top:cfg_en"},
                                      {"from": "u_rb.cfg_en", "to": "u_glue.cfg_en"}]))
        self.assertEqual(diags(d, p, "SIG_CONFLICT"), [])
        net = p.conn[("u_rb", "cfg_en")]
        self.assertEqual(p.conn[("u_glue", "cfg_en")], net)
        self.assertEqual(p.ext_drv["cfg_en"][0][0], net)

    def test_receiver_cannot_take_two_drivers(self):
        """扇出只对驱动端成立：一个接收端接两根线仍然报 SIG_CONFLICT，消息里写明已经接到了哪里。"""
        d, p = plan_of(spec(insts=[_rb(), _rb("u_rb2"), _glue()],
                            rb_conns=[{"from": "u_rb.cfg_en", "to": "u_glue.cfg_en"},
                                      {"from": "u_rb2.cfg_en", "to": "u_glue.cfg_en"}]))
        self.assertTrue(has(d, p, "SIG_CONFLICT", "u_glue.cfg_en", "u_rb_cfg_en"))

    def test_top_clock_on_bus_instance(self):
        """总线上的实例用顶层引脚当时钟（不经过 CRG）：不能再报"时钟域不存在"。"""
        d, p = plan_of(spec(insts=[PBRIDGE, {"ip": "rb_demo", "name": "u_rb", "clocks": {"pclk": "top:clk_x"},
                                             "resets": {"presetn": "top:rst_x_n"}}],
                            conns=[{"m": "u_pb.apb", "s": "u_rb.apb"}]))
        self.assertEqual(diags(d, p, "DOM_UNKNOWN"), [])
        self.assertEqual((d.diags.nerr, p.diags.nerr), (0, 0), d.diags.lines() + p.diags.lines())
        self.assertEqual(p.conn[("u_rb", "pclk")], "clk_x")
        self.assertEqual(p.pins["clk_x"].dir, "input")

    def test_hub_inout_port_not_auto_matched(self):
        """hub 上的双向端口不参与同名自动连（双向对双向分不出驱动，连上就报 SIG_DIR）。"""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cdir = Path(tmp.name) / "ip_catalog"
        shutil.copytree(PROJECTS.parent / "ip_catalog", cdir)
        for name in ("rb_demo", "glue_demo"):
            sh = cdir / "shells" / f"{name}.v"
            txt = sh.read_text(encoding="utf-8")
            i = txt.rindex("\n);")
            sh.write_text(txt[:i] + ",\n  inout  pad_x" + txt[i:], encoding="utf-8", newline="\n")
            y = cdir / "ip" / f"{name}.yaml"
            y.write_text(y.read_text(encoding="utf-8").replace("signals:\n", "signals:\n- pad_x\n"),
                         encoding="utf-8", newline="\n")
        sp = Path(tmp.name) / "soc.yaml"
        sp.write_text(yaml.safe_dump(spec(insts=[_rb(), _glue()])), encoding="utf-8")
        d = Design(sp, cat.Catalog(cdir))
        p = Plan(d)
        self.assertEqual(diags(d, p, "SIG_DIR"), [])
        self.assertEqual([x for x in p.siglinks if "pad_x" in x["from"] + x["to"]], [])
        self.assertTrue(any(x["auto"] and x["to"] == "u_glue.cfg_en" for x in p.siglinks))    # 单向的照常自动连

    def test_two_hubs_not_auto_linked(self):
        """两个同类 hub（两个寄存器块）之间不被同名规则互连。"""
        d, p = plan_of(spec(insts=[_rb(), _rb("u_rb2")]))
        pairs = {(x["from"].split(".")[0], x["to"].split(".")[0]) for x in p.siglinks if x["auto"]}
        self.assertEqual(pairs, set())

    def test_rb_groups_validation(self):
        """rb_groups：signals 写成字符串、信号名为空、分组重名、指向不存在的端口，都要报出来。"""
        d, p = plan_of(spec(insts=[_rb()], rb_groups=[{"name": "g", "signals": "cfg_en"}]))
        self.assertTrue(has(d, p, "SPEC_RB", "signals 要写成端口名的列表"))
        d, p = plan_of(spec(insts=[_rb()], rb_groups=[{"name": "g", "signals": ["cfg_en", ""]},
                                                       {"name": "g", "signals": []}]))
        self.assertTrue(has(d, p, "SPEC_RB", "signals 要写成端口名的列表"))
        self.assertTrue(has(d, p, "SPEC_RB", "分组名 'g' 重复"))
        d, p = plan_of(spec(insts=[_rb()], rb_groups=[{"name": "g", "signals": ["nope"]}, {"name": "空", "signals": []}]))
        self.assertEqual(d.diags.nerr, 0, d.diags.lines())
        self.assertTrue(has(d, p, "RB_GROUP", "nope", "寄存器块上没有这个端口"))

    def test_io_same_port_two_instances(self):
        """两个实例有同名端口（两路 UART 的 txd），都走 IO：IO 模块核心侧的端口名不撞，PAD 各是各的。"""
        d, p = plan_of(spec(insts=[_uart("u_uart0"), _uart("u_uart1")],
                            io=[{"pad": "pad_txd0", "src": "u_uart0.uart_txd"},
                                {"pad": "pad_txd1", "src": "u_uart1.uart_txd"}]))
        self.assertEqual(diags(d, p, "IO_CONFLICT"), [])
        names = [x["name"] for x in p.pseudo[0]["ports"]]
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual({p.conn[("u_uart0", "uart_txd")], p.conn[("u_uart1", "uart_txd")]},
                         {"u_uart0_uart_txd_io", "u_uart1_uart_txd_io"})
        self.assertEqual(p.pseudo[0]["ports"][0]["pad"], "pad_txd0")
        self.assertEqual(p.pseudo[0]["ports"][1]["core"], "u_uart0_uart_txd")
        vv = view.io_view(d, p)
        ids = [r["id"] for n in vv["nodes"] for r in n["rows"]]
        self.assertEqual(len(ids), len(set(ids)))                    # 行 id 唯一（前端靠它连线）
        core = {r["label"] for n in vv["nodes"] if n["id"] == "u_io" for r in n["rows"]}
        self.assertEqual(core, {"u_uart0_uart_txd", "u_uart1_uart_txd", "pad_txd0", "pad_txd1"})

    def test_io_core_name_avoids_pad(self):
        """核心侧端口名如果和 PAD 名撞上，自动加序号（PAD 先占了这个名字，核心侧让开）。"""
        d, p = plan_of(spec(insts=[_uart("u_io2")], io=[{"pad": "u_io2_uart_txd", "src": "u_io2.uart_txd"}]))
        self.assertEqual((d.diags.nerr, p.diags.nerr), (0, 0), d.diags.lines() + p.diags.lines())
        names = [x["name"] for x in p.pseudo[0]["ports"]]
        self.assertEqual(names, ["u_io2_uart_txd_2", "u_io2_uart_txd"])      # 核心侧的让开，PAD 名不动
        self.assertEqual(p.pseudo[0]["ports"][0]["pad"], "u_io2_uart_txd")
        self.assertEqual(p.pseudo[0]["ports"][1]["core"], "u_io2_uart_txd_2")

    def test_io_module_clash(self):
        """io_module 和已有模块重名会覆盖别人的文件：当成错误拦下来。"""
        d, p = plan_of(spec(insts=[_glue()], io=[{"pad": "pad_a", "src": "u_glue.sts_busy"}], io_module="glue_demo"))
        self.assertTrue(has(d, p, "SPEC_IO", "glue_demo", "IP 模块"))
        d, p = plan_of(spec(insts=[_glue()], io=[{"pad": "pad_a", "src": "u_glue.sts_busy"}], io_module="soc_top"))
        self.assertTrue(has(d, p, "SPEC_IO", "soc_top", "顶层模块"))
        self.assertTrue(has(d, p, "SPEC_IO", "换一个模块名"))

    def test_io_duplicate_src(self):
        """一个端口写了两条 IO（接到两个 PAD）时报错，不是留到展开阶段才报冲突。"""
        d, p = plan_of(spec(insts=[_uart("u_uart")], io=[{"pad": "pad_a", "src": "u_uart.uart_txd"},
                                                        {"pad": "pad_b", "src": "u_uart.uart_txd"}]))
        self.assertTrue(has(d, p, "SPEC_IO", "u_uart.uart_txd", "多条 IO"))

    def test_dbg_on_input_port(self):
        """维测挂在输入端口上：引出来的是顶层输入引脚（观测不到东西），要提醒；视图里箭头方向跟着引脚走。"""
        d, p = plan_of(spec(insts=[_glue()], dbg=[{"src": "u_glue.pc_obs", "pin": "dbg_pc"}]))
        self.assertTrue(has(d, p, "DBG_DIR", "u_glue.pc_obs"))
        self.assertEqual(p.pins["dbg_pc"].dir, "input")
        vv = view.dbg_view(d, p)
        self.assertEqual([n["rows"][0]["dir"] for n in vv["nodes"] if n["id"] == "top:dbg_pc"], ["in"])
        self.assertEqual([r["dir"] for n in vv["nodes"] if n["id"] == "u_glue" for r in n["rows"]], ["in"])

    def test_dbg_modes(self):
        """维测的三种接法：直接接新引脚 / 复用已导出的引脚 / 从内部网络扇出；视图里写明是哪一种。"""
        d, p = plan_of(spec(insts=[_rb(), _glue(), _uart("u_uart")],
                            dbg=[{"src": "u_glue.sts_busy", "pin": "dbg_busy"},      # 自动连成了网络 -> 扇出
                                 {"src": "u_uart.uart_txd"},                           # 导出在 uart_txd 上 -> 复用
                                 {"src": "u_rb.cfg_irq_en", "pin": "dbg_irq_en"}]))    # 没连 -> 直接连到新引脚
        self.assertEqual((d.diags.nerr, p.diags.nerr), (0, 0), d.diags.lines() + p.diags.lines())
        mode = {w["src"]: w["mode"] for w in p.dbgrows}
        self.assertEqual(mode, {"u_glue.sts_busy": "fanout", "u_uart.uart_txd": "reuse", "u_rb.cfg_irq_en": "direct"})
        self.assertEqual(p.ext_drv["dbg_busy"][0][0], p.conn[("u_glue", "sts_busy")])
        self.assertNotIn("uart_txd", p.ext_drv)                      # 复用：本来就接在那个引脚上
        self.assertEqual(p.conn[("u_rb", "cfg_irq_en")], "dbg_irq_en")
        notes = {r["id"]: r["note"] for n in view.dbg_view(d, p)["nodes"] for r in n["rows"]}
        self.assertIn("扇出", notes["u_glue.sts_busy"])
        self.assertIn("复用", notes["u_uart.uart_txd"])
        self.assertEqual(notes["u_rb.cfg_irq_en"], "")

    def test_dbg_same_src_twice(self):
        """同一根信号写两条维测：视图里会出现两行同 id 的行，连线对不上，直接报错。"""
        d, p = plan_of(spec(insts=[_glue()], dbg=[{"src": "u_glue.sts_busy", "pin": "dbg_a"},
                                                  {"src": "u_glue.sts_busy", "pin": "dbg_b"}]))
        self.assertTrue(has(d, p, "SPEC_DBG", "u_glue.sts_busy", "写过"))

    def test_soc_io_pass_through(self):
        """伪 IO 模块不是空壳：单向的用 assign 接通，双向的用 tran 接通。"""
        d, p = plan_file(DEMO)
        txt = emit.pseudo_module_text(p, p.pseudo[0])
        self.assertIn("assign pad_uart_txd = u_uart_uart_txd;", txt)
        self.assertIn("assign u_uart_uart_rxd = pad_uart_rxd;", txt)
        self.assertNotIn("tran (", txt)                                 # demo_views 的 IO 都是单向的
        fake = {"module": "soc_io", "instance": "u_io", "title": "IO 模块", "ports": [
            {"name": "pad_a", "dir": "inout", "width": 4, "conn": "pad_a", "core": "u_x_padio"},
            {"name": "u_x_padio", "dir": "inout", "width": 4, "conn": "u_x_padio_io", "pad": "pad_a",
             "src": "u_x.padio"}]}
        self.assertIn("tran (pad_a, u_x_padio);", emit.pseudo_module_text(p, fake))

    def test_io_inout_passes_elab(self):
        """双向端口经 IO 模块到 PAD（tran 接通）：生成的工程能过 pyslang 详细化。"""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cdir = Path(tmp.name) / "ip_catalog"
        shutil.copytree(PROJECTS.parent / "ip_catalog", cdir)
        sh = cdir / "shells" / "apb_uart_lite.v"
        txt = sh.read_text(encoding="utf-8")
        i = txt.rindex("\n);")
        sh.write_text(txt[:i] + ",\n  inout  [3:0] padio" + txt[i:], encoding="utf-8", newline="\n")
        sp = Path(tmp.name) / "soc.yaml"
        sp.write_text(yaml.safe_dump(spec(insts=[PBRIDGE, dict(ip="apb_uart_lite", name="u_uart")],
                                         conns=[{"m": "u_pb.apb", "s": "u_uart.apb"}],
                                         io=[{"pad": "pad_gpio", "src": "u_uart.padio"}])), encoding="utf-8")
        d = Design(sp, cat.Catalog(cdir))
        p = Plan(d)
        self.assertEqual((d.diags.nerr, p.diags.nerr), (0, 0), d.diags.lines() + p.diags.lines())
        self.assertIn("tran (pad_gpio, u_uart_padio);", emit.pseudo_module_text(p, p.pseudo[0]))
        self.assertEqual(p.pins["pad_gpio"].dir, "inout")
        r = pipeline.check(d, p, out=Path(tmp.name) / "out")
        self.assertTrue(r["ok"], r["elab"] and r["elab"]["lines"][:10])

    def test_conn_csv_has_signal_views(self):
        """conn.csv 是连线的机器可读汇总：信号级连接、维测、IO 也要各占一行。"""
        d, p = plan_file(DEMO)
        rows = list(csv.reader(io.StringIO(emit.conn_csv(p))))
        kinds = {r[0] for r in rows[1:]}
        self.assertTrue({"RB", "DFT", "DBG", "IO"} <= kinds, kinds)
        io_row = [r for r in rows if r[0] == "IO" and r[2] == "u_uart.uart_txd"][0]
        self.assertEqual((io_row[3], io_row[6]), ("u_io.u_uart_uart_txd", "pad pad_uart_txd"))
        dbg = [r for r in rows if r[0] == "DBG" and r[1] == "clk_core_out"][0]
        self.assertEqual(dbg[6], "fanout")
        self.assertIn("same_name", {r[6] for r in rows if r[0] == "RB"})
        self.assertIn("direct", {r[6] for r in rows if r[0] == "DFT"})

    def test_signal_link_cdc(self):
        """信号级连接跨同步组也要报跨时钟域（交付版只有总线连接查）。"""
        d, p = plan_of(spec(insts=[_rb(clocks={"pclk": "core"}, resets={"presetn": "core"}), _glue()],
                            groups=(("core", "bus"), ("apb",)),
                            rb_conns=[{"from": "u_rb.cfg_irq_en", "to": "u_glue.scan_en"}]))
        self.assertEqual(diags(d, p, "SIG_WIDTH") + diags(d, p, "SIG_DIR"), [])
        self.assertTrue(has(d, p, "SIG_CDC", "u_rb.cfg_irq_en", "u_glue.scan_en"))
        self.assertEqual(diags(d, p, "SIG_CDC", "error"), [])

    def test_irq_num_negative(self):
        d, p = plan_of(spec(insts=[_rb()], irqs=[{"src": "u_rb.irq", "pin": "irq_a", "num": -1}]))
        self.assertTrue(has(d, p, "SPEC_IRQ", "负数"))

    def test_candidates(self):
        """GUI"添加"表单的候选端口：没连的输出 / 输入、能引去观测的输出、能接 IO 的端口。"""
        d, p = plan_of(spec(insts=[_rb(), _glue()]))                  # 同名自动连之后还剩的
        v = view.design_view(d, p)["views"]
        self.assertIn("u_rb.cfg_irq_en", {c["ref"] for c in v["rb"]["cand"]["out"]})
        self.assertIn("u_rb.cfg_en", {c["ref"] for c in v["rb"]["cand"]["out"]})       # 已连成网络：还能再扇出
        ins = {c["ref"] for c in v["rb"]["cand"]["in"]}
        self.assertIn("u_glue.test_mode", ins)
        self.assertNotIn("u_glue.cfg_en", ins)                        # 已经自动连上了
        dbg = {c["ref"] for c in v["dbg"]["cand"]}
        self.assertIn("u_glue.sts_busy", dbg)                         # 连成网络的也能引去观测
        self.assertNotIn("u_glue.pc_obs", dbg)                        # 输入端口不列
        io_c = {c["ref"] for c in v["io"]["cand"]}
        self.assertIn("u_glue.pc_obs", io_c)
        self.assertNotIn("u_glue.cfg_en", io_c)                       # 已经连到别处的不列
        self.assertNotIn("u_crg.clk_core", io_c)                      # 时钟不走 IO
        self.assertNotIn("u_crg.clk_ref", io_c)                       # 时钟发生器自己的端口都不走 IO
        dd, pp = plan_of(spec(insts=[_rb()], dbg=[{"src": "u_crg.clk_core", "pin": "clk_obs"}]))
        self.assertEqual((dd.diags.nerr, pp.diags.nerr), (0, 0), dd.diags.lines() + pp.diags.lines())
        self.assertEqual(pp.pins["clk_obs"].dir, "output")          # ……但可以引出去做时钟观测
        cand = {c["ref"]: c for c in v["io"]["cand"]}["u_glue.pc_obs"]
        self.assertEqual((cand["inst"], cand["port"], cand["dir"], cand["width"]), ("u_glue", "pc_obs", "in", 32))


class InputTemplate(unittest.TestCase):
    """输入件模板：所有 IP 都在、时钟复位成组、顶层引脚按类归堆。"""

    @classmethod
    def setUpClass(cls):
        from socgen import template
        cls.txt = template.render(None, str(DEMO))
        cls.L = cls.txt.splitlines()

    def test_all_ips_listed(self):
        from helpers import catalog
        for name in catalog().ips:
            self.assertIn("#### ", self.txt)
            self.assertTrue(any(l.startswith(f"#### {name} · ") for l in self.L), name)

    def test_clk_rst_pairing(self):
        i = self.L.index(next(l for l in self.L if l.startswith("#### DW_apb_ssi")))
        blk = "\n".join(self.L[i:i + 12])
        self.assertIn("`pclk / presetn`", blk)
        self.assertIn("`ssi_clk / ssi_rst_n`", blk)
        j = self.L.index(next(l for l in self.L if l.startswith("#### ddrc_top")))
        blk = "\n".join(self.L[j:j + 20])
        self.assertIn("`osc_clk` | in | 1 / - | 时钟复位（成组，默认域 `osc`，无复位）", blk)

    def test_top_pin_classes(self):
        self.assertIn("## 1 芯片顶层", self.L)
        s = "\n".join(self.L)
        for k in ("| 时钟 |", "| 复位 |", "| DFT |", "| 维测 |", "| IO PAD |", "| 外部接口 |"):
            self.assertIn(k, s)
        self.assertIn("`clk_glue`", s)
        self.assertIn("`rst_glue_n`", s)

    def test_doc_command_matches_cli(self):
        """模板里写的命令和 cli.py 一致（交付版写成了 python3 -m socgen.cli template）。"""
        s = "\n".join(self.L)
        self.assertIn("python -m socgen template", s)
        self.assertNotIn("socgen.cli", s)

    def test_no_local_path_in_doc(self):
        """这份文档是要发出去的：不能带本机的绝对路径（交付版把 IP 库的绝对路径写进去了）。"""
        s = "\n".join(self.L)
        self.assertRegex(s, r"IP 库共 \d+ 个 IP（目录 `ip_catalog`）")
        self.assertNotRegex(s, r"[A-Za-z]:[\\/]|/home/")


if __name__ == "__main__":
    unittest.main()
