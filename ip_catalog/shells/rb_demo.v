// rb_demo.v — 寄存器块（空壳）
// 寄存器读写值（cfg_*）输出给功能 IP / 粘合逻辑；状态（sts_*）读回来。
`timescale 1ps/1ps

module rb_demo (
  input  pclk,
  input  presetn,
  input  psel,
  input  penable,
  input  pwrite,
  input  [11:0] paddr,
  input  [31:0] pwdata,
  output [31:0] prdata,
  output pready,
  output pslverr,
  output cfg_en,
  output [1:0] cfg_mode,
  output [7:0] cfg_thold,
  output cfg_irq_en,
  input  sts_busy,
  input  [7:0] sts_count,
  output intr
);

endmodule
