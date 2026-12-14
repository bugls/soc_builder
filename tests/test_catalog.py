"""test_catalog.py — IP 库 / 协议库：接口与版本自动识别、引脚去向、导入流程。"""
import shutil
import tempfile
import unittest
from pathlib import Path

import helpers as H
from socgen import catalog as C
from socgen.design import default_catalog_dir

# 空壳 -> 自动识别出的接口 [(名字, 协议, 版本档, 角色, 信号数)]
DETECT = {
    "axi4lite_slave_example": [("axi", "axi", "axi4lite", "slave", 19)],
    "axi3_slave_example": [("s", "axi", "axi3", "slave", 38)],
    "axi4_ahb_bridge": [("s", "axi", "axi4", "slave", 27), ("m", "ahb", "ahb_lite", "master", 10)],
    "ChipTop": [("axi4_mem_0", "axi", "axi4", "master", 37)],
    "axi4_xbar_2x2": [("m0", "axi", "axi4", "slave", 37), ("m1", "axi", "axi4", "slave", 37),
                      ("s0", "axi", "axi4", "master", 37), ("s1", "axi", "axi4", "master", 35)],
    "axi4_w64_to_w128": [("m", "axi", "axi4", "slave", 37), ("s", "axi", "axi4", "master", 37)],
    "apb4_slave_example": [("apb", "apb", "apb4", "slave", 10)],
    "apb_uart_lite": [("apb", "apb", "apb2", "slave", 6)],
    "ahb_lite_slave_example": [("ahb", "ahb", "ahb_lite", "slave", 12)],
    "ahb_apb_bridge": [("apb", "apb", "apb4", "master", 10), ("ahb", "ahb", "ahb_lite", "slave", 12)],
}

SHELL = """module tiny_slave #(
  parameter ADDR_W = 12,
  parameter DATA_W = 32
) (
  input                   pclk,
  input                   presetn,
  input  [ADDR_W-1:0]     paddr,
  input                   psel,
  input                   penable,
  input                   pwrite,
  input  [DATA_W-1:0]     pwdata,
  output [DATA_W-1:0]     prdata,
  input  [3:0]            pad_in,
  output                  intr
);
endmodule
"""


class TestCatalog(unittest.TestCase):
    def test_every_ip_is_fully_described(self):
        ips = H.catalog().ips
        self.assertGreaterEqual(len(ips), 18)
        for name, ip in ips.items():
            self.assertEqual(ip.load_diags.nerr, 0, msg="\n".join(ip.load_diags.lines()))
            missing = [p.name for p in ip.mod.ports if p.name not in ip.dispositions()]
            self.assertEqual(missing, [], msg=f"{name} 的这些端口没有安排去向: {missing}")

    def test_detect_interfaces_and_profiles(self):
        c = H.catalog()
        for name, want in DETECT.items():
            got = [(i.name, i.proto, i.profile, i.role, len(i.sig)) for i in C.detect_interfaces(c.ip(name).mod, c)]
            self.assertEqual(got, want, msg=name)

    def test_ddrc_ports_are_axi3_and_full_ahb(self):
        ip = H.catalog().ip("ddrc_top")
        p1, ahb = ip.iface("port_1"), ip.iface("ahb")
        self.assertEqual(p1.profile, "axi3")
        self.assertIn("wid", p1.sig)                             # WID 只有 AXI3 才有
        self.assertEqual(ip.width(p1.sig["awlen"]), 4)
        self.assertEqual(ip.width(p1.sig["wdata"]), 128)
        self.assertEqual(ahb.profile, "ahb")
        for lg in ("hmaster", "hmastlock", "hsplit"):
            self.assertIn(lg, ahb.sig)
        self.assertEqual(ip.width(ahb.sig["hresp"]), 2)

    def test_four_naming_styles(self):
        c = H.catalog()
        ct = c.ip("ChipTop").iface("axi4_mem_0").sig                       # firrtl 风格
        self.assertEqual((ct["awvalid"], ct["awaddr"]), ("axi4_mem_0_bits_aw_valid", "axi4_mem_0_bits_aw_bits_addr"))
        self.assertEqual(c.ip("axi4_xbar_2x2").iface("s1").sig["awvalid"], "s1_awvalid")
        self.assertEqual(c.ip("axi4_apb_bridge").iface("axi").sig["awvalid"], "aw_valid")
        self.assertEqual(c.ip("ddrc_top").iface("port_1").sig["awvalid"], "awvalid_1")

    def test_protocol_profiles(self):
        c = H.catalog()
        axi, apb, ahb = c.protocol("axi"), c.protocol("apb"), c.protocol("ahb")
        self.assertEqual(list(axi.profiles)[:3], ["axi3", "axi4", "axi4lite"])
        self.assertEqual(axi.fields("axi3"), {"LEN": 4, "LOCK": 2, "WID": 1, "REGION": 0, "LITE": 0, "ATOP": 0})
        self.assertEqual(axi.fields("axi4")["LEN"], 8)
        self.assertTrue(axi.required(axi.by_name["awlen"], "axi4"))
        self.assertFalse(axi.required(axi.by_name["awlen"], "axi4lite"))
        self.assertTrue(axi.required(axi.by_name["wid"], "axi3"))          # WID：只有 AXI3 有
        self.assertFalse(axi.required(axi.by_name["wid"], "axi4"))
        self.assertFalse(axi.required(axi.by_name["awid"], "axi4"))         # 可选信号不算"应当存在"
        self.assertIsNone(axi.required(axi.by_name["awid"], "custom"))
        self.assertEqual(axi.kind, "bus")
        for name in ("apb", "ahb"):
            self.assertEqual(c.protocol(name).kind, "shared")
        self.assertFalse(apb.required(apb.by_name["pready"], "apb2"))
        self.assertTrue(apb.required(apb.by_name["pready"], "apb3"))
        self.assertTrue(apb.required(apb.by_name["pstrb"], "apb4"))
        self.assertFalse(ahb.required(ahb.by_name["hsplit"], "ahb_lite"))
        self.assertTrue(ahb.required(ahb.by_name["hsplit"], "ahb"))
        # 语义默认值：不是一律接 0
        self.assertEqual(axi.by_name["wlast"].tie, "1")
        self.assertEqual(apb.by_name["pstrb"].tie, "ones")
        self.assertEqual(apb.by_name["pready"].tie, "1")
        self.assertIn("$clog2", axi.by_name["awsize"].tie)
        self.assertEqual(c.protocol("user:rb_example").kind, "user")

    def test_width_follows_params(self):
        ip = H.catalog().ip("axi3_slave_example")
        self.assertEqual(ip.width("s_wdata"), 32)
        self.assertEqual(ip.width("s_wdata", ip.env({"DATA_W": 64})), 64)
        self.assertEqual(ip.width("s_wstrb", ip.env({"DATA_W": 64})), 8)
        with self.assertRaises(C.CatalogError):
            ip.env({"NOPE": 1})

    def test_clock_reset_guess(self):
        clocks, resets = C.guess_clocks_resets(H.catalog().ip("ahb_lite_slave_example").mod)
        self.assertEqual([c["port"] for c in clocks], ["hclk"])
        self.assertEqual([(r["port"], r["pol"]) for r in resets], [("hresetn", "low")])

    def test_import_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            cdir = Path(td) / "cat"
            cdir.mkdir()
            shutil.copy(default_catalog_dir() / "protocols.yaml", cdir / "protocols.yaml")
            src = Path(td) / "tiny_slave.v"
            src.write_text(SHELL, encoding="utf-8")
            cat = C.Catalog(cdir)

            data = C.import_file(src, cat, make_shell=True, title="测试 APB 从", example=True)
            self.assertEqual(data["title"], "测试 APB 从")
            self.assertEqual(data["params"], {"ADDR_W": "12", "DATA_W": "32"})
            self.assertTrue((cdir / "shells" / "tiny_slave.v").is_file())
            shell = (cdir / "shells" / "tiny_slave.v").read_text(encoding="utf-8")
            self.assertIn("示例空壳", shell)
            self.assertNotIn("\r", shell)
            itf = data["interfaces"][0]
            self.assertEqual((itf["proto"], itf["profile"], itf["role"]), ("apb", "apb2", "slave"))
            self.assertEqual(itf["sig"]["paddr"], "paddr")
            self.assertEqual([c["port"] for c in data["clocks"]], ["pclk"])

            # 人工改过描述后再导入：标题保留，端口指纹跟着空壳更新并给出提示
            ypath = cdir / "ip" / "tiny_slave.yaml"
            text = ypath.read_text(encoding="utf-8").replace("title: 测试 APB 从", "title: 改过的标题")
            ypath.write_text(text, encoding="utf-8")
            src.write_text(SHELL.replace("output                  intr", "output                  intr,\n  output                  irq2"),
                           encoding="utf-8")
            diags = C.Diags()
            fp_old = data["ports_fp"]
            data = C.import_file(src, cat, diags=diags)
            self.assertEqual(data["title"], "改过的标题")
            self.assertNotEqual(data["ports_fp"], fp_old)
            self.assertTrue(any(d.code == "PORTS_CHANGED" for d in diags.items))

    def test_shell_text_roundtrip(self):
        ip = H.catalog().ip("apb_uart_lite")
        text = C.shell_text(ip.mod, ["// 头"])
        m = C.vparse.parse_module_text(text)
        self.assertEqual([(p.name, p.dir, p.msb, p.lsb) for p in m.ports],
                         [(p.name, p.dir, p.msb, p.lsb) for p in ip.mod.ports])


if __name__ == "__main__":
    unittest.main()
