// dft_ctrl.v — DFT 控制器（空壳）
// 扫描时钟 / 扫描复位从芯片顶层进来；扫描使能、扫描模式、测试模式分给片内的扫描链，
// 扫描链把各模块串起来（dft_scan_out -> ... -> dft_scan_in），跑完拉高 dft_done。
`timescale 1ps/1ps

module dft_ctrl (
  input  dft_scan_clk,
  input  dft_scan_rst_n,
  output dft_scan_en,
  output dft_scan_mode,
  output dft_test_mode,
  output dft_scan_out,
  input  dft_scan_in,
  output dft_done
);

endmodule
