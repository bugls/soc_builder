"""test_vparse.py — Verilog 端口 / 参数解析器。"""
import unittest

import helpers  # noqa: F401  (把 soc_builder 放进 sys.path)
from socgen import vparse

SRC = """
`timescale 1ps/1ps
module demo #(
  parameter W = 8,               // 数据位宽
  parameter N = $clog2(W)        // 地址位宽
) (
  input               clk,
  input               rst_n,
  output reg [W-1:0]  data,      // gen_shells.py 以前把这里的范围丢了
  output reg          valid,
  input  [N-1:0]      addr,
  inout  wire [7:0]   pad,
  output wire [W/2-1:0] half
);
endmodule
"""

NON_ANSI = """
module old(a, b, y);
  input a;
  input b;
  output [3:0] y;
  wire a, b;
  reg [3:0] y;
endmodule
"""

INSTS = """
  soc_top u_crg (
    .clk   ( clk_ref ),
    .rst_n ( por_n ),
    .data  ( {a, b} )
  );
  xbar #(.ID_W(4), .ADDR_W(32)) u_xbar (
    .m0_awvalid(x1),
    .s0_awaddr
        (
          y1[31:0]
        )
  );
"""


class TestParser(unittest.TestCase):
    def test_output_reg_keeps_range(self):
        m = vparse.parse_module_text(SRC)
        self.assertEqual(m.name, "demo")
        data, valid = m.port("data"), m.port("valid")
        self.assertEqual((data.dir, m.width("data")), ("output", 8))
        self.assertEqual((valid.dir, m.width("valid")), ("output", 1))
        self.assertEqual(m.width("addr"), 3)                   # $clog2(8)
        self.assertEqual(m.width("half"), 4)                  # W/2-1:0
        self.assertEqual(m.port("pad").dir, "inout")

    def test_param_override(self):
        m = vparse.parse_module_text(SRC)
        self.assertEqual([p.name for p in m.params], ["W", "N"])
        self.assertEqual(m.width("addr", m.param_env({"W": 32})), 5)
        self.assertEqual(m.width("half", m.param_env({"W": 64})), 32)

    def test_non_ansi_header(self):
        m = vparse.parse_module_text(NON_ANSI)
        self.assertEqual([(p.name, p.dir) for p in m.ports], [("a", "input"), ("b", "input"), ("y", "output")])
        self.assertEqual(m.width("y"), 4)

    def test_comments(self):
        src = "module t(/* c */ input a // x /*\n , input b\n /* y */ ); // */\nendmodule\n"
        m = vparse.parse_module_text(src)
        self.assertEqual([p.name for p in m.ports], ["a", "b"])
        # 行注释里的 /* 不能和后面注释里的 */ 配对，否则模块体会被整段抹掉
        body = vparse.uncomment('wire a; // note /*\nwire b; /* mid */ wire c;\nendmodule')
        self.assertNotIn("wire a; //", body)
        for w in ("wire a;", "wire b;", "wire c;", "endmodule"):
            self.assertIn(w, body)
        self.assertEqual(body.count("\n"), 2)                 # 块注释保留换行

    def test_string_with_comment_marks(self):
        body = vparse.uncomment('x = "http://a/*b"; // tail\ny = 1;')
        self.assertIn('"http://a/*b"', body)
        self.assertIn("y = 1;", body)
        self.assertNotIn("tail", body)

    def test_eval_int(self):
        ev = vparse.eval_int
        self.assertEqual(ev("32'h8000_0000"), 0x80000000)
        self.assertEqual(ev("4'b10_10"), 10)
        self.assertEqual(ev("'1"), 1)
        self.assertEqual(ev("7 / 2"), 3)                      # Verilog 的整除
        self.assertEqual(ev("$clog2(DATA_W/8)", {"DATA_W": 64}), 3)
        self.assertEqual(ev("W > 4 ? 8 : 4", {"W": 16}), 8)
        self.assertEqual(ev("A + 1", {"A": "B * 2", "B": 3}), 7)   # 参数引用参数
        self.assertIsNone(ev("1 + "))                          # 求不出来返回 None，不抛异常
        self.assertIsNone(ev("foo", {}))

    def test_parse_instances(self):
        insts = vparse.parse_instances(vparse.uncomment(INSTS))
        self.assertEqual([(i["module"], i["inst"]) for i in insts], [("soc_top", "u_crg"), ("xbar", "u_xbar")])
        self.assertEqual(insts[0]["conns"]["data"], "{a, b}")
        self.assertEqual(insts[1]["conns"]["s0_awaddr"].replace(" ", ""), "y1[31:0]".replace(" ", ""))

    def test_parse_top_pins(self):
        pins = vparse.parse_top_pins(SRC)
        self.assertEqual(pins["data"], ("output", "W-1", "0"))
        self.assertEqual(pins["clk"], ("input", None, None))

    def test_read_module_missing(self):
        with self.assertRaises(vparse.ParseError):
            vparse.parse_module_text("module a(); endmodule", name="b")


if __name__ == "__main__":
    unittest.main()
