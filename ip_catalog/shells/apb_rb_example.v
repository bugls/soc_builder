// -----------------------------------------------------------------------------
//  示例空壳：仅为覆盖总线 demo 而建，不是真实 IP。用真实空壳 import 即可替换。
//  soc_builder — apb_rb_example.v: 示例寄存器块（APB3 从口 + 寄存器字段接口）
//    cfg_* 是软件可写字段的输出，sts_* 是软件可读状态的输入
// -----------------------------------------------------------------------------
`timescale 1ps/1ps

module apb_rb_example (
  input                pclk,
  input                presetn,
  // ---- APB3 从口 ----
  input  [7:0]         paddr,
  input                psel,
  input                penable,
  input                pwrite,
  input  [31:0]        pwdata,
  output [31:0]        prdata,
  output               pready,
  output               pslverr,
  // ---- 寄存器字段接口（自定义成组接口 rb_example，RB 是主端）----
  output               cfg_en,
  output [1:0]         cfg_mode,
  output [7:0]         cfg_thold,
  input                sts_busy,
  input  [7:0]         sts_count,
  // ---- 中断 ----
  output               intr
);

endmodule
