// dft_dummy.v — DFT 控制桩（空壳）
// 大多数 DFT 控制信号来自这个模块，部分（扫描时钟 / 扫描复位）来自芯片顶层。
`timescale 1ps/1ps

module dft_dummy (
  output scan_en,
  output scan_mode,
  output test_mode,
  input  scan_clk,
  input  scan_rst_n,
  output dft_done
);

endmodule
