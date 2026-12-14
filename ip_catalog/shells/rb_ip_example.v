// -----------------------------------------------------------------------------
//  示例空壳：仅为覆盖总线 demo 而建，不是真实 IP。用真实空壳 import 即可替换。
//  soc_builder — rb_ip_example.v: 示例功能 IP（寄存器在外面的寄存器块里）
//    cfg_* / sts_* 通过自定义成组接口 rb_example 接到 apb_rb_example
// -----------------------------------------------------------------------------
`timescale 1ps/1ps

module rb_ip_example (
  input                clk,
  input                rst_n,
  // ---- 寄存器字段接口（自定义成组接口 rb_example，IP 是从端）----
  input                cfg_en,
  input  [1:0]         cfg_mode,
  input  [7:0]         cfg_thold,
  output               sts_busy,
  output [7:0]         sts_count,
  // ---- 引脚 ----
  input  [3:0]         pad_in,
  output [3:0]         pad_out,
  // ---- 中断 ----
  output               irq
);

endmodule
