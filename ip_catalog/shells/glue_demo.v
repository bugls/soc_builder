// glue_demo.v — 粘合逻辑模块（空壳）
// 寄存器块（RB_CTL）的配置字段、DFT 控制、维测观测信号都落在这里。
`timescale 1ps/1ps

module glue_demo (
  input  clk,
  input  rst_n,
  input  cfg_en,
  input  [1:0] cfg_mode,
  input  [7:0] cfg_thold,
  output sts_busy,
  output [7:0] sts_count,
  input  scan_en,
  input  scan_mode,
  input  test_mode,
  input  [31:0] pc_obs,
  input  [31:0] lr_obs
);

endmodule
