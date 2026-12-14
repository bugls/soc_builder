"""test_ahb.py — AHB 共享总线：片选 / 数据拍选择 / HREADY 相与的生成结果和时序。

主机上没有 Verilog 仿真器（上仿真机需要用到 VM）。这里用 tests/ahbsim.py 的极小仿真器直接跑
生成的 assign / always 语句，主设备、从设备用行为模型，确认背靠背读传输、插等待拍时读回的数据
和完成的拍数都对。
"""
import random
import re
import unittest

import ahbsim
import helpers as H

DEMO = H.PROJECTS / "demo_ahb" / "soc.yaml"
BASE = {"u_timer0": 0x20100000, "u_timer1": 0x20110000, "u_ddrc_top": 0x20200000, "u_ahb2apb": 0x20300000}
WAITS = {"u_timer0": 0, "u_timer1": 2, "u_ddrc_top": 1, "u_ahb2apb": 3, "u_timer2": 2}
UNMAPPED = 0x30000000                       # 没有从设备的地址
ON_BUS1 = ("u_timer0", "u_timer1", "u_ddrc_top", "u_ahb2apb")    # 按 soc.yaml 里的顺序


def ahb_glue(d, p, mutate=None) -> list:
    """取出 AHB 总线用到的粘合逻辑（APB 是另一套，行为模型里不驱动它）。"""
    ahb_slaves = {c.s for c in d.connections if d.bface(c.m).proto.name == "ahb"}
    keep = []
    for title, lines in p.glue:
        head = title.split("：")[0]
        m = re.match(r"片选译码：(\S+?)[ @（]", title)
        if (head in ("AHB 数据拍选择", "AHB HREADY") or (m and m.group(1) in ahb_slaves)
                or (head == "响应选择" and " 的 H" in title) or title.startswith("顶层引脚 ahbm_h")):
            keep.append((title, lines if mutate is None else mutate(title, lines)))
    return keep


def resets_of(glue) -> dict:
    out = {}
    for _, lines in glue:
        m = re.match(r"always @\(posedge (\w+) or (?:negedge|posedge) (\w+)\)", lines[0])
        if m:
            out[m.group(2)] = 1                     # 低有效复位：撤销后的值是 1
    return out


def make_sim(d, p, glue=None, waits=WAITS):
    sim = ahbsim.Sim(glue or ahb_glue(d, p), resets_of(ahb_glue(d, p)),
                     widths={n: w.width for n, w in p.wires.items()})
    slaves = {}
    for i, (name, w) in enumerate(sorted(waits.items())):
        bf = d.bface(f"{name}.ahb")
        slaves[name] = sim.slave(f"{name}.ahb", p.conn[(name, bf.port("hsel"))], p.conn[(name, bf.port("hready"))],
                                 p.conn[(name, bf.port("haddr"))], p.conn[(name, bf.port("hreadyout"))],
                                 p.conn[(name, bf.port("hrdata"))], w, salt=0x11 * (i + 1))
    return sim, slaves


def windows_of(p) -> list:
    """第一条 AHB 总线上每个从设备的 (基地址, 窗口大小, 等待拍)，取自连线计划里的地址表。"""
    return [(a["base"], a["size"], WAITS[a["inst"].split(".")[0]]) for a in p.addr if a["bus"] == "u_axi2ahb.m"]


def waits_of(addr, windows) -> int:
    for base, size, w in windows:
        if base <= addr < base + size:
            return w
    return 0


class TestAhb(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d, cls.p = H.plan_file(DEMO)
        cls.glue = ahb_glue(cls.d, cls.p)
        cls.text = "\n".join(ln for _, ls in cls.glue for ln in ls)

    def test_plan_is_clean(self):
        self.assertEqual(self.p.diags.nerr, 0, msg="\n".join(self.p.diags.lines()))
        self.assertEqual(sorted(x.code for x in self.p.diags.items if x.level == "warning"),
                         ["CONN_NARROW", "CONN_RETRY"])       # 都来自 AHB-Lite 主 -> 完整 AHB 从的那条连接

    def test_select_is_ready_gated_address_decode(self):
        t = self.text
        self.assertIn("assign u_timer0_sel = axi2ahb_m_hready & (axi2ahb_m_haddr[31:16] == 16'h2010);", t)
        self.assertIn("assign u_timer1_sel = axi2ahb_m_hready & (axi2ahb_m_haddr[31:16] == 16'h2011);", t)
        self.assertIn("assign u_ddrc_top_sel = axi2ahb_m_hready & (axi2ahb_m_haddr[31:20] == 12'h202);", t)
        self.assertIn("assign u_ahb2apb_sel = axi2ahb_m_hready & (axi2ahb_m_haddr[31:20] == 12'h203);", t)

    def test_data_phase_select_is_registered(self):
        t = self.text
        regs = "{u_timer0_selr, u_timer1_selr, u_ddrc_top_selr, u_ahb2apb_selr}"
        srcs = "{u_timer0_sel, u_timer1_sel, u_ddrc_top_sel, u_ahb2apb_sel}"
        self.assertIn("always @(posedge clk_bus or negedge rst_bus_n) begin", t)
        self.assertIn(f"if (!rst_bus_n) {regs} <= 4'b0;", t)
        self.assertIn(f"else if (axi2ahb_m_hready) {regs} <= {srcs};", t)

    def test_ready_and_read_data_follow_registered_select(self):
        t = self.text
        ready = " & ".join(f"({n}_selr ? {n}_hreadyout : 1'b1)" for n in ON_BUS1)
        self.assertIn(f"assign axi2ahb_m_hready = {ready};", t)              # HREADY = 被选从设备的 HREADYOUT 相与
        mux = ("axi2ahb_m_hrdata = u_timer0_selr ? u_timer0_hrdata : u_timer1_selr ? u_timer1_hrdata : "
               "u_ddrc_top_selr ? u_ddrc_top_hrdata : u_ahb2apb_selr ? u_ahb2apb_hrdata : 32'b0;")
        self.assertIn(f"assign {mux}", t)                                    # 读数据按数据拍（寄存后的片选）选择
        for n in ON_BUS1:
            self.assertNotIn(f"{n}_sel ?", t)                                # 不能用组合的片选去选读数据
        self.assertIn("axi2ahb_m_hresp = u_timer0_selr ? u_timer0_hresp : u_timer1_selr ? u_timer1_hresp : "
                      "u_ddrc_top_selr ? u_ddrc_top_hresp[0:0] :", t)        # 完整 AHB 的 2 位 HRESP 取低位

    def test_single_slave_takes_whole_space(self):
        t = self.text
        self.assertIn("assign u_timer2_sel = ahbm_hready;", t)
        self.assertIn("assign ahbm_hrdata = u_timer2_selr ? u_timer2_hrdata : 32'b0;", t)
        self.assertIn("assign ahbm_hready = (u_timer2_selr ? u_timer2_hreadyout : 1'b1);", t)   # 外部主口：顶层驱动引脚
        self.assertIn("assign ahbm_hsplit = 16'b0;", t)                      # 从设备没有 HSPLIT：顶层接 0

    def test_version_differences(self):
        d, p = self.d, self.p
        by = {(r.conn, r.signal): r for r in p.rows}
        for lg, lit in (("hmastlock", "1'b0"), ("hmaster", "4'h0")):        # AHB-Lite 主 -> 完整 AHB 从
            self.assertEqual((by[("c4", lg)].action, p.conn[("u_ddrc_top", lg)]), ("tie", lit))
        self.assertEqual((by[("c4", "hsplit")].action, p.conn[("u_ddrc_top", "hsplit_s1")]), ("open", ""))
        self.assertEqual((by[("c4", "hresp")].action, by[("c4", "hresp")].s_w), ("mux", 2))
        self.assertTrue(H.has(d, p, "CONN_RETRY", "RETRY / SPLIT", "c4", level="warning"))
        self.assertEqual(by[("c6", "hresp")].action, "mux")                 # 完整 AHB 主 -> AHB-Lite 从
        self.assertIn("{1'b0, u_timer2_hresp}", self.text)                  # 1 位 HRESP 补零成 2 位
        self.assertEqual(by[("c6", "hsplit")].action, "tie")
        self.assertTrue(H.has(d, p, "CONN_VERSION", "hsplit=16'b0", "c6"))

    def test_timing_model(self):
        """背靠背读 4 个从设备（0 / 2 / 1 / 3 个等待拍）+ 没有从设备的地址；另一条总线同时读。"""
        sim, slaves = make_sim(self.d, self.p)
        rng = random.Random(20261211)
        seq, exp = [], []
        for _ in range(80):
            k = rng.choice(list(BASE) + [None])
            off = rng.choice([0, 4, 0x10, 0x40, 0x3FC])
            if k is None:
                seq.append(UNMAPPED + off)
                exp.append(0)                        # 没有从设备：立即完成，读回 0
            else:
                seq.append(BASE[k] + off)
                exp.append(slaves[k].data(BASE[k] + off))
        m1 = sim.master("axi2ahb_m", seq)
        seq2 = [0x1000, 0x12345000, 0x7FFF, 0]
        m2 = sim.master("ahbm", seq2)
        cycles = sim.run([m1, m2])
        self.assertEqual([m1.results[i] for i in range(len(seq))], exp)
        self.assertEqual([m2.results[i] for i in range(len(seq2))], [slaves["u_timer2"].data(a) for a in seq2])
        # 拍数：2 拍复位 + 第一笔的地址拍 + 每笔 1 拍 + 等待拍（后面的地址拍和数据拍是流水着的）
        win = windows_of(self.p)
        self.assertEqual([(b, s) for b, s, _ in win],
                         [(0x20100000, 0x10000), (0x20110000, 0x10000), (0x20200000, 0x100000), (0x20300000, 0x100000)])
        self.assertEqual(cycles, 2 + 1 + sum(1 + waits_of(a, win) for a in seq))

    def test_model_catches_combinational_select(self):
        """自检：把读数据选择改成用组合片选，背靠背读不同从设备时就会读错 —— 说明上面的时序测试是有效的。"""
        def mutate(title, lines):
            if title.startswith("响应选择") and " 的 HRDATA" in title:
                return [ln.replace("_selr", "_sel") for ln in lines]
            return lines
        sim, slaves = make_sim(self.d, self.p, ahb_glue(self.d, self.p, mutate), waits={n: 0 for n in WAITS})
        seq = [BASE["u_timer0"], BASE["u_timer1"]] * 4
        m = sim.master("axi2ahb_m", seq)
        m2 = sim.master("ahbm", [])                    # 第二条总线上挂着一个从设备模型，得有人驱动地址
        sim.run([m, m2])
        exp = [slaves["u_timer0" if i % 2 == 0 else "u_timer1"].data(a) for i, a in enumerate(seq)]
        self.assertNotEqual([m.results[i] for i in range(len(seq))], exp)


if __name__ == "__main__":
    unittest.main()
