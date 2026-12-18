// glue_sys.v — 系统粘合逻辑（空壳）
// 把寄存器块的配置字段（cfg_*）汇总成片内使能 / 分频，状态（sts_*）回给寄存器块；
// 扫描端口（dft_scan_*）由 DFT 控制器串成扫描链。
`timescale 1ps/1ps

module glue_sys (
  input  clk,
  input  rst_n,
  input  cfg_uart_en,
  input  [3:0] cfg_uart_baud,
  input  cfg_spi_en,
  input  [1:0] cfg_spi_mode,
  input  cfg_i2c_en,
  input  [7:0] cfg_i2c_div,
  input  cfg_gpio_en,
  output sts_glue_idle,
  output sts_pinmux_err,
  input  dft_scan_en,
  input  dft_scan_mode,
  input  dft_test_mode,
  input  dft_scan_in,
  output dft_scan_out
);

endmodule
