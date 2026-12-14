"""test_expand.py — 成组连接展开：每对总线版本的结果、语义默认值、共享总线译码、时钟复位中断、负例。"""
import unittest

import helpers as H

CHIP = dict(ip="ChipTop", name="u_chiptop")
XBAR = dict(ip="axi4_xbar_2x2", name="u_xbar", unused=["m1", "s1"])
PBRIDGE = dict(ip="axi4_apb_bridge", name="u_pb", unused=["axi"])      # 只用它的 APB3 主口
DDR_WIN = {"base": 0x80000000, "size": 0x10000000}

# 外部引脚组：顶层上的一组引脚，合起来充当一个总线口
DBG3 = {"name": "dbg3", "proto": "axi", "profile": "axi3", "role": "master", "clock": "bus",
        "params": {"ADDR_W": 32, "DATA_W": 64, "ID_W": 4}, "naming": {"prefix": "dbg3_"}}
LIT0 = {"name": "lit0", "proto": "axi", "profile": "axi4lite", "role": "master", "clock": "bus",
        "params": {"ADDR_W": 16, "DATA_W": 32}, "naming": {"prefix": "lit0_"}}
LIT64 = {"name": "lit1", "proto": "axi", "profile": "axi4lite", "role": "master", "clock": "bus",
         "params": {"ADDR_W": 32, "DATA_W": 64}, "naming": {"prefix": "lit1_"}}
XPSLAVE = {"name": "xps", "proto": "apb", "profile": "apb3", "role": "slave", "clock": "apb",
           "naming": {"prefix": "xp_"}}


def no_err(test, d, plan):
    test.assertIsNotNone(plan, msg="\n".join(d.diags.lines()))
    test.assertEqual(plan.diags.nerr, 0, msg="\n".join(plan.diags.lines()))


# ============================================================================
# AXI：AXI3 / AXI4 / AXI4-Lite 的版本组合
# ============================================================================
class TestAxiVersions(unittest.TestCase):
    def axe(self, ip, iface, params=None):
        """ChipTop -> xbar.M0 -> 从设备挂在 xbar.S0 的 DDR 窗口上。"""
        d, p = H.plan_of(H.spec(
            insts=[CHIP, XBAR, dict(ip=ip, name="u_dev", params=params or {})],
            conns=[{"m": "u_chiptop.axi4_mem_0", "s": "u_xbar.m0", "name": "up"},
                   {"m": "u_xbar.s0", "s": f"u_dev.{iface}", "name": "dn", "window": DDR_WIN}]))
        no_err(self, d, p)
        return d, p

    def test_axi4_to_axi4(self):
        d, p = self.axe("axi3_slave_example", "s", {"DATA_W": 64})
        up = H.rows(p, "up")
        self.assertEqual(up["awaddr"].action, "direct")
        self.assertEqual(up["awlock"].action, "zero_ext")         # ChipTop 的 LOCK 是 1 位，xbar 是 2 位
        self.assertEqual(p.conn[("u_xbar", "m0_awaddr")], "chiptop_axi4_mem_0_awaddr")   # firrtl 写法也对上了
        self.assertFalse(H.has(d, p, "CONN_VERSION", "up"))

    def test_axi4_master_to_axi3_slave(self):
        d, p = self.axe("axi3_slave_example", "s", {"DATA_W": 64})
        dn = H.rows(p, "dn")
        self.assertEqual((dn["awlen"].action, p.conn[("u_dev", "s_awlen")]), ("lsb_slice", "xbar_s0_awlen[3:0]"))
        self.assertEqual((dn["awlock"].action, dn["awaddr"].action), ("direct", "direct"))
        self.assertEqual(p.conn[("u_dev", "s_wid")], "4'h0")      # AXI4 主口没有 WID：从口接 0
        self.assertTrue(H.has(d, p, "CONN_NARROW", "awlen", "16 拍", "dn", level="warning"))
        self.assertTrue(H.has(d, p, "CONN_VERSION", "取低位 awlen, arlen", "wid=4'h0", "dn"))

    def test_axi4_master_to_axi4lite_slave(self):
        d, p = self.axe("axi4lite_slave_example", "axi", {"ADDR_W": 32, "DATA_W": 64})
        dn = H.rows(p, "dn")
        for lg in ("awid", "awlen", "awsize", "awburst", "awlock", "awcache", "awqos", "wlast", "rlast"):
            self.assertIn(lg, dn)
        self.assertEqual(p.conn[("u_xbar", "s0_awid")], "")        # 从设备没有的信号：主口输出悬空
        self.assertEqual(p.conn[("u_xbar", "s0_wlast")], "")
        self.assertEqual(p.conn[("u_xbar", "s0_rlast")], "1'b1")   # 只有接收端：RLAST 语义默认值是 1
        self.assertEqual(dn["awaddr"].action, "direct")
        self.assertTrue(H.has(d, p, "CONN_LITE", "单拍", "dn", level="warning"))
        self.assertEqual(p.diags.nwarn, 1)

    def test_axi3_master_to_axi4(self):
        d, p = H.plan_of(H.spec(
            insts=[CHIP, dict(ip="axi4_xbar_2x2", name="u_xbar", unused=["s0", "s1"])],
            conns=[{"m": "u_chiptop.axi4_mem_0", "s": "u_xbar.m0", "name": "up"},
                   {"m": "dbg3", "s": "u_xbar.m1", "name": "dn"}],
            exts=[DBG3]))
        no_err(self, d, p)
        dn = H.rows(p, "dn")
        self.assertEqual((dn["awlen"].action, p.conn[("u_xbar", "m1_awlen")]), ("zero_ext", "{4'b0, dbg3_awlen}"))
        self.assertEqual((dn["awlock"].action, p.conn[("u_xbar", "m1_awlock")]), ("direct", "dbg3_awlock"))  # 2 位对 2 位
        self.assertEqual(dn["wid"].action, "open")                # AXI3 主口有 WID，AXI4 从口没有
        self.assertEqual(p.conn[("u_xbar", "m1_awid")], "4'h0")   # 可选信号没接：接 0
        self.assertEqual(p.conn[("u_xbar", "m1_awready")], "dbg3_awready")   # 响应直接接到顶层引脚

    def test_axi4lite_to_axi4lite(self):
        d, p = H.plan_of(H.spec(insts=[dict(ip="axi4lite_slave_example", name="u_lite")],
                                conns=[{"m": "lit0", "s": "u_lite.axi", "name": "c"}], exts=[LIT0]))
        no_err(self, d, p)
        r = H.rows(p, "c")
        self.assertEqual(len(r), 19)                              # Lite：5 组握手 + ADDR/PROT/DATA/STRB/RESP
        self.assertEqual({x.action for x in r.values()}, {"direct"})
        self.assertEqual(p.diags.nwarn, 0)

    def test_axi4lite_master_to_axi4_slave(self):
        d, p = H.plan_of(H.spec(insts=[dict(ip="axi4_ahb_bridge", name="u_b", unused=["m"])],
                                conns=[{"m": "lit1", "s": "u_b.s", "name": "c"}], exts=[LIT64]))
        no_err(self, d, p)
        for lg, lit in (("awlen", "8'h0"), ("arlen", "8'h0"), ("awsize", "3'h3"), ("awburst", "2'b01"),
                        ("wlast", "1'b1")):
            self.assertEqual(p.conn[("u_b", f"s_{lg}")], lit, msg=lg)   # LEN=0、SIZE=数据位宽、BURST=INCR、LAST=1
        self.assertTrue(H.has(d, p, "CONN_VERSION", "awlen=8'h0", "wlast=1'b1", "c"))
        self.assertFalse(H.has(d, p, "CONN_LITE"))

    def test_bridges_without_id_get_bid_rid_zero(self):
        d, p = H.plan_of(H.spec(
            insts=[CHIP, dict(ip="axi4_xbar_2x2", name="u_xbar", unused=["m1", "s1"]),
                   dict(ip="axi4_apb_bridge", name="u_pb", unused=["apb"])],
            conns=[{"m": "u_chiptop.axi4_mem_0", "s": "u_xbar.m0", "name": "up"},
                   {"m": "u_xbar.s0", "s": "u_pb.axi", "name": "dn", "window": DDR_WIN}]))
        no_err(self, d, p)
        self.assertEqual((p.conn[("u_xbar", "s0_bid")], p.conn[("u_xbar", "s0_rid")]), ("4'h0", "4'h0"))
        self.assertEqual(p.conn[("u_pb", "aw_len")], "xbar_s0_awlen")


# ============================================================================
# APB：APB2 / APB3 / APB4 + 译码 + 窄位宽
# ============================================================================
class TestApb(unittest.TestCase):
    def apb(self, conns, insts=(), exts=()):
        d, p = H.plan_of(H.spec(insts=[PBRIDGE] + list(insts), conns=conns, exts=list(exts)))
        no_err(self, d, p)
        return d, p

    def test_apb3_master_to_apb2_slave(self):
        d, p = self.apb([{"m": "u_pb.apb", "s": "u_uart.apb", "name": "c"}], [dict(ip="apb_uart_lite", name="u_uart")])
        self.assertEqual((p.conn[("u_pb", "pready")], p.conn[("u_pb", "pslverr")]), ("1'b1", "1'b0"))   # PREADY=1、PSLVERR=0
        self.assertEqual(p.conn[("u_uart", "psel")], "u_uart_sel")
        self.assertIn("assign u_uart_sel = pb_apb_psel;", H.glue_text(p))     # 只有一个从设备：不用比地址
        self.assertEqual((p.addr[0]["base"], p.addr[0]["size"]), (0, 1 << 32))
        self.assertTrue(H.has(d, p, "ADDR_AUTO", "整个地址空间"))
        self.assertTrue(H.has(d, p, "CONN_VERSION", "pready=1'b1", "pslverr=1'b0"))

    def test_apb3_master_to_apb4_slave(self):
        d, p = self.apb([{"m": "u_pb.apb", "s": "u_apb4.apb", "name": "c"}],
                        [dict(ip="apb4_slave_example", name="u_apb4")])
        self.assertEqual((p.conn[("u_apb4", "pprot")], p.conn[("u_apb4", "pstrb")]), ("3'h0", "4'hf"))  # PPROT=0、PSTRB=全 1
        self.assertTrue(H.has(d, p, "CONN_VERSION", "pprot=3'h0", "pstrb=4'hf"))

    def test_decode_and_response_mux(self):
        conns = [{"m": "u_pb.apb", "s": "u_uart.apb", "base": 0x10000000},
                 {"m": "u_pb.apb", "s": "u_apb4.apb", "base": 0x10001000}]
        d, p = self.apb(conns, [dict(ip="apb_uart_lite", name="u_uart"), dict(ip="apb4_slave_example", name="u_apb4")])
        g = H.glue_text(p)
        self.assertIn("assign u_uart_sel = pb_apb_psel & (u_pb_paddr_hi == 20'h10000);", g)
        self.assertIn("assign u_apb4_sel = pb_apb_psel & (u_pb_paddr_hi == 20'h10001);", g)
        self.assertIn("assign pb_apb_prdata = u_uart_sel ? u_uart_prdata : u_apb4_sel ? u_apb4_prdata : 32'b0;", g)
        self.assertIn("assign pb_apb_pready = u_apb4_sel ? u_apb4_pready : 1'b1;", g)      # APB2 的 uart 没有 PREADY
        self.assertIn("assign pb_apb_pslverr = u_apb4_sel ? u_apb4_pslverr : 1'b0;", g)
        self.assertEqual({r.action for r in p.rows if r.signal == "psel"}, {"decode"})

    def test_narrow_slave(self):
        d, p = self.apb([{"m": "u_pb.apb", "s": "u_i2c.apb", "name": "c"}], [dict(ip="DW_apb_i2c", name="u_i2c")])
        r = H.rows(p, "c")
        self.assertEqual((r["paddr"].action, r["pwdata"].action, r["prdata"].action), ("lsb_slice", "lsb_slice", "mux"))
        self.assertIn("{24'b0, u_i2c_prdata}", H.glue_text(p))

    def test_auto_base_avoids_placed_slaves(self):
        conns = [{"m": "u_pb.apb", "s": "u_apb4.apb", "base": 0x10000000},
                 {"m": "u_pb.apb", "s": "u_i2c.apb", "base": 0x10050000},
                 {"m": "u_pb.apb", "s": "u_uart.apb"}]                       # 没给 base
        d, p = self.apb(conns, [dict(ip="apb4_slave_example", name="u_apb4"), dict(ip="DW_apb_i2c", name="u_i2c"),
                                dict(ip="apb_uart_lite", name="u_uart")])
        auto = [a for a in p.addr if a["auto"]]
        self.assertEqual([(a["inst"], a["base"], a["size"]) for a in auto], [("u_uart.apb", 0x10001000, 0x1000)])
        self.assertTrue(H.has(d, p, "ADDR_AUTO", "0x1000_1000"))

    def test_external_slave_face(self):
        d, p = self.apb([{"m": "u_pb.apb", "s": "xps", "name": "c"}], exts=[XPSLAVE])
        self.assertEqual(p.pins["xp_paddr"].dir, "output")      # 顶层把请求信号送出去
        self.assertEqual(p.pins["xp_prdata"].dir, "input")      # 响应从外部进来
        g = H.glue_text(p)
        self.assertIn("assign xp_psel = pb_apb_psel;", g)
        self.assertIn("assign xp_paddr = pb_apb_paddr;", g)
        self.assertIn("assign pb_apb_prdata = xp_psel ? xp_prdata : 32'b0;", g)
        self.assertFalse(H.has(d, p, "PIN_UNDRIVEN"))

    def test_data_width_mismatch_is_an_error(self):
        d, p = H.plan_of(H.spec(
            insts=[PBRIDGE, dict(ip="apb4_slave_example", name="u_dev")],
            conns=[{"m": "u_pb.apb", "s": "u_dev.apb"}]))
        self.assertEqual(p.diags.nerr, 0)                      # 同位宽：没问题
        d, p = H.plan_of(H.spec(
            insts=[CHIP, XBAR, dict(ip="axi4lite_slave_example", name="u_dev")],    # 32 位数据对 64 位主口
            conns=[{"m": "u_chiptop.axi4_mem_0", "s": "u_xbar.m0", "name": "up"},
                   {"m": "u_xbar.s0", "s": "u_dev.axi", "name": "dn", "window": DDR_WIN}]))
        self.assertTrue(H.has(d, p, "CONN_WIDTH", "wdata", "位宽 / ID 转换器", "dn"))
        self.assertTrue(H.has(d, p, "CONN_WIDTH", "rdata", "dn"))


# ============================================================================
# 寄存器块（RB）：自定义成组接口
# ============================================================================
class TestRegisterBlock(unittest.TestCase):
    def spec(self, m="u_rb.rb_example", s="u_ip.rb_example"):
        return H.spec(insts=[dict(ip="apb_rb_example", name="u_rb", unused=["apb"]), dict(ip="rb_ip_example", name="u_ip")],
                      conns=[{"m": m, "s": s, "name": "rb"}])

    def test_bundle_expands_all_fields(self):
        d, p = H.plan_of(self.spec())
        no_err(self, d, p)
        r = H.rows(p, "rb")
        self.assertEqual(sorted(r), ["cfg_en", "cfg_mode", "cfg_thold", "sts_busy", "sts_count"])
        self.assertEqual({x.action for x in r.values()}, {"direct"})
        for lg, port in (("cfg_en", "cfg_en"), ("sts_count", "sts_count")):
            self.assertEqual(p.conn[("u_rb", port)], p.conn[("u_ip", port)])
        self.assertEqual(p.irq_pin[("u_rb", "irq")], "rb_irq")       # 没写去向的中断自动引到顶层

    def test_rb_cannot_plug_into_apb(self):
        d, p = H.plan_of(H.spec(insts=[dict(ip="apb_rb_example", name="u_rb", unused=["apb"])],
                                conns=[{"m": "u_rb.rb_example", "s": "u_rb.apb", "name": "x"}]))
        self.assertTrue(H.has(d, p, "CONN_FAMILY", "需要", "桥"))


# ============================================================================
# 时钟 / 复位 / 中断 / 窗口参数 / unused（用回归工程的手工数据）
# ============================================================================
class TestClockResetIrq(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d, cls.p = H.plan_file(H.PROJECTS / "soc_v2_repro" / "soc.yaml")

    def test_clock_binding(self):
        p = self.p
        self.assertEqual(p.conn[("u_chiptop", "clock_clock")], "clk_core")
        self.assertEqual(p.conn[("u_xbar", "aclk")], "clk_bus")
        self.assertEqual((p.wires["clk_core"].width, "rst_bus_n" in p.wires), (1, True))

    def test_reset_polarity_inverted(self):
        p = self.p
        self.assertEqual(p.conn[("u_chiptop", "reset")], "(~rst_core_n)")   # ChipTop 的复位高有效，域里是低有效
        self.assertEqual(p.conn[("u_xbar", "aresetn")], "rst_bus_n")
        self.assertTrue(H.has(self.d, p, "RST_POL", "u_chiptop.reset", level="info"))

    def test_interrupt_reduction(self):
        p = self.p
        self.assertEqual(p.irq_pin[("u_dw_i2c", "irq")], "irq_i2c")
        g = H.glue_text(p)
        spi = next(ln for ln in g.splitlines() if ln.startswith("assign irq_spi ="))
        i2c = next(ln for ln in g.splitlines() if ln.startswith("assign irq_i2c ="))
        self.assertEqual(spi.count("~"), 6)                             # DW SSI 的 6 个中断都是低有效
        self.assertEqual(i2c.count("~"), 0)                             # DW I2C 的 12 个都是高有效
        self.assertEqual(i2c.count(" | "), 11)
        self.assertEqual(p.conn[("u_uart", "irq")], "irq_uart")         # 单根中断直接接到引脚
        for n in ("irq_spi", "irq_i2c", "irq_uart", "irq_gpio"):
            self.assertEqual(p.pins[n].dir, "output")

    def test_pin_alias_and_glue(self):
        p = self.p
        self.assertEqual([(n, v.dir) for n, v in p.pins.items() if n.startswith("uart_1")],
                         [("uart_1_rxd", "input"), ("uart_1_txd", "output")])
        self.assertEqual((p.conn[("u_uart", "uart_txd")], p.conn[("u_uart", "uart_rxd")]), ("uart_1_txd", "uart_1_rxd"))
        self.assertIn("i2c_scl", H.glue_text(p))                        # I2C 开漏 pad 的粘合逻辑

    def test_unused_interface(self):
        d, p = H.plan_of(H.spec(insts=[CHIP, dict(ip="axi4_xbar_2x2", name="u_xbar", unused=["m1", "s1"]),
                                       dict(ip="axi4_apb_bridge", name="u_pb", unused=["apb"])],
                                conns=[{"m": "u_chiptop.axi4_mem_0", "s": "u_xbar.m0", "name": "up"},
                                       {"m": "u_xbar.s0", "s": "u_pb.axi", "name": "dn", "window": DDR_WIN}]))
        no_err(self, d, p)
        self.assertEqual(p.conn[("u_xbar", "m1_awvalid")], "1'b0")       # 不用的主口请求：输入接无效值
        self.assertEqual(p.conn[("u_xbar", "m1_awaddr")], "32'b0")
        self.assertEqual(p.conn[("u_xbar", "m1_awready")], "")           # M1 对主设备：它的输出悬空
        self.assertEqual(p.conn[("u_xbar", "s1_awvalid")], "")           # S1 对从设备：输出悬空、ready 接 1
        self.assertEqual(p.conn[("u_xbar", "s1_awready")], "1'b1")
        self.assertEqual(p.conn[("u_xbar", "s1_bresp")], "2'b0")           #   响应输入接 0

    def test_window_becomes_interconnect_params(self):
        d, p = H.plan_of(H.spec(
            insts=[CHIP, dict(ip="axi4_xbar_2x2", name="u_xbar", unused=["m1"]),
                   dict(ip="axi3_slave_example", name="u_mem", params={"DATA_W": 64}),
                   dict(ip="axi4_apb_bridge", name="u_pb", unused=["apb"])],
            conns=[{"m": "u_chiptop.axi4_mem_0", "s": "u_xbar.m0", "name": "up"},
                   {"m": "u_xbar.s0", "s": "u_mem.s", "name": "a", "window": {"base": 0x40000000, "size": 0x20000000}},
                   {"m": "u_xbar.s1", "s": "u_pb.axi", "name": "b", "window": {"base": 0x10000000, "size": 0x1000000}}]))
        no_err(self, d, p)
        self.assertEqual(p.params["u_xbar"], {"DDR_BASE": 0x40000000, "APB_BASE": 0x10000000, "APB_LIMIT": 0x10FFFFFF})
        self.assertEqual([(a["inst"], a["base"], a["size"]) for a in p.addr],
                         [("u_mem.s", 0x40000000, 0x20000000), ("u_pb.axi", 0x10000000, 0x1000000)])


# ============================================================================
# 负例：必须报错的情况
# ============================================================================
class TestNegative(unittest.TestCase):
    def check(self, spec, code, *needles):
        d, p = H.plan_of(spec)
        self.assertTrue(H.has(d, p, code, *needles), msg="\n".join((p.diags if p else d.diags).lines()))
        return d, p

    def base(self, extra_insts=(), **conns):
        insts = [CHIP, dict(ip="axi4_xbar_2x2", name="u_xbar"), dict(ip="apb4_slave_example", name="u_apb4")]
        return H.spec(insts=insts + list(extra_insts), conns=[
            {"m": "u_chiptop.axi4_mem_0", "s": "u_xbar.m0", "name": "up"}] + list(conns.values()))

    def test_cross_family_needs_bridge(self):
        self.check(self.base(x={"m": "u_xbar.s0", "s": "u_apb4.apb", "name": "x"}), "CONN_FAMILY", "AXI", "APB", "需要", "桥")

    def test_axi_cannot_fan_out(self):
        s = self.base(x={"m": "u_xbar.s0", "s": "u_lite0.axi", "name": "x"},
                      y={"m": "u_xbar.s0", "s": "u_lite1.axi", "name": "y"},
                      extra_insts=[dict(ip="axi4lite_slave_example", name="u_lite0"),
                                   dict(ip="axi4lite_slave_example", name="u_lite1")])
        self.check(s, "CONN_BUSY", "u_xbar.s0", "扇出需要互连 IP")

    def test_cdc_warning_and_async(self):
        lite = dict(ip="axi4lite_slave_example", name="u_lite", clocks={"aclk": "i2c"},      # 从设备放在 i2c 域
                    params={"DATA_W": 64, "ADDR_W": 32})
        def go(groups, **conn):
            return H.spec(insts=[CHIP, dict(ip="axi4_xbar_2x2", name="u_xbar", unused=["m1", "s1"]), lite],
                          conns=[{"m": "u_chiptop.axi4_mem_0", "s": "u_xbar.m0", "name": "up"},
                                 dict({"m": "u_xbar.s0", "s": "u_lite.axi", "name": "dn"}, **conn)],
                          groups=groups)
        d, p = H.plan_of(go([["core", "bus"]]))                        # i2c 不在同步组里
        self.assertTrue(H.has(d, p, "CONN_CDC", "跨时钟域", "dn", level="warning"))
        self.assertEqual(p.diags.nerr, 0)
        d, p = H.plan_of(go([["core", "bus"]], **{"async": True}))
        self.assertFalse(H.has(d, p, "CONN_CDC"))
        self.assertEqual(p.diags.nerr, 0)
        d, p = H.plan_of(go([["core", "bus", "i2c"]]))                 # 同一个同步组：不报
        self.assertFalse(H.has(d, p, "CONN_CDC"))
        self.assertEqual(p.diags.nerr, 0)

    def test_address_overlap(self):
        s = H.spec(insts=[PBRIDGE, dict(ip="apb_uart_lite", name="u_uart"), dict(ip="apb4_slave_example", name="u_apb4")],
                   conns=[{"m": "u_pb.apb", "s": "u_uart.apb", "base": 0x10000000},
                          {"m": "u_pb.apb", "s": "u_apb4.apb", "base": 0x10000000}])
        self.check(s, "ADDR_OVERLAP", "u_uart.apb", "u_apb4.apb")

    def test_address_misaligned(self):
        s = H.spec(insts=[PBRIDGE, dict(ip="apb_uart_lite", name="u_uart")],
                   conns=[{"m": "u_pb.apb", "s": "u_uart.apb", "base": 0x10000100}])
        self.check(s, "ADDR_ALIGN", "0x1000_0100")

    def test_address_outside_upstream_window(self):
        s = H.spec(insts=[CHIP, dict(ip="axi4_xbar_2x2", name="u_xbar", unused=["m1", "s1"]),
                          dict(ip="axi4_apb_bridge", name="u_pb"), dict(ip="apb_uart_lite", name="u_uart")],
                  conns=[{"m": "u_chiptop.axi4_mem_0", "s": "u_xbar.m0", "name": "up"},
                         {"m": "u_xbar.s0", "s": "u_pb.axi", "name": "br", "window": {"base": 0x10000000, "size": 0x10000000}},
                         {"m": "u_pb.apb", "s": "u_uart.apb", "base": 0x20000000}])
        self.check(s, "ADDR_RANGE", "0x2000_0000", "上游窗口")

    def test_master_to_master(self):
        s = H.spec(insts=[CHIP, dict(ip="axi4_xbar_2x2", name="u_xbar", unused=["m1", "s1"]),
                          dict(ip="axi4_xbar_2x2", name="u_xbar2", unused=["m0", "m1", "s1"])],
                  conns=[{"m": "u_chiptop.axi4_mem_0", "s": "u_xbar.m0", "name": "up"},
                         {"m": "u_xbar.s0", "s": "u_xbar2.s0", "name": "x"}])
        self.check(s, "CONN_ROLE", "u_xbar2.s0")

    def test_interface_left_unconnected(self):
        s = H.spec(insts=[CHIP, dict(ip="axi4_xbar_2x2", name="u_xbar", unused=["m1"])],
                   conns=[{"m": "u_chiptop.axi4_mem_0", "s": "u_xbar.m0", "name": "up"}])
        d, p = H.plan_of(s)
        self.assertTrue(H.has(d, p, "IFACE_UNCONNECTED", "u_xbar.s0", "unused"))
        self.assertTrue(H.has(d, p, "IFACE_UNCONNECTED", "u_xbar.s1", "unused"))

    def test_external_face_unconnected(self):
        s = H.spec(insts=[CHIP, dict(ip="axi4_xbar_2x2", name="u_xbar", unused=["m1", "s0", "s1"])],
                   conns=[{"m": "u_chiptop.axi4_mem_0", "s": "u_xbar.m0", "name": "up"}], exts=[LIT0])
        self.check(s, "IFACE_UNCONNECTED", "外部引脚组 lit0")

    def test_missing_default_needs_tie(self):
        lite = dict(LIT0, only=["awvalid", "awaddr", "awready", "wvalid", "wdata", "wstrb", "wready",
                                "bvalid", "bresp", "bready"])       # 读通道的引脚都没引出来
        s = H.spec(insts=[dict(ip="axi4lite_slave_example", name="u_lite")],
                   conns=[{"m": "lit0", "s": "u_lite.axi", "name": "c"}], exts=[lite])
        self.check(s, "CONN_TIE", "u_lite.axi 的 arvalid", "ties: {arvalid: 常量}")
        s["connections"][0]["ties"] = {"arvalid": "1'b0", "araddr": "16'h0", "arprot": "3'h0", "rready": "1'b1"}
        d, p = H.plan_of(s)
        no_err(self, d, p)
        self.assertEqual(p.conn[("u_lite", "arvalid")], "1'b0")
        self.assertEqual(p.conn[("u_lite", "araddr")], "16'h0")
        self.assertEqual(p.conn[("u_lite", "rresp")], "")             # 没引出去的响应：从口输出悬空

    def test_unknown_ip_and_bad_key(self):
        d, p = H.plan_of(H.spec(insts=[dict(ip="no_such_ip", name="u_x")]))
        self.assertIsNone(p)
        self.assertGreater(d.diags.nerr, 0)
        d, p = H.plan_of(H.spec(insts=[CHIP], conns=[{"m": "u_chiptop.axi4_mem_0", "s": "u_xbar.m0", "bogus": 1}]))
        self.assertTrue(H.has(d, p, "SPEC_KEY", "bogus"))

    def test_window_conflicts_with_instance_param(self):
        s = H.spec(insts=[CHIP, dict(ip="axi4_xbar_2x2", name="u_xbar", params={"DDR_BASE": "32'h0000_0000"},
                                     unused=["m1", "s1"]),
                          dict(ip="axi3_slave_example", name="u_mem", params={"DATA_W": 64})],
              conns=[{"m": "u_chiptop.axi4_mem_0", "s": "u_xbar.m0", "name": "up"},
                     {"m": "u_xbar.s0", "s": "u_mem.s", "name": "dn", "window": DDR_WIN}])
        self.check(s, "WIN_PARAM", "DDR_BASE")


if __name__ == "__main__":
    unittest.main()
