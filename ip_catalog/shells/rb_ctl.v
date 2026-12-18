// rb_ctl.v — 系统控制寄存器块（空壳）
// APB3 寄存器块：配置字段（cfg_*）送给系统粘合逻辑，状态位（sts_*）读回来；
// 扫描端口（dft_scan_*）由 DFT 控制器串成扫描链。
`timescale 1ps/1ps

module rb_ctl (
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
  output intr,
  output cfg_uart_en,
  output [3:0] cfg_uart_baud,
  output cfg_spi_en,
  output [1:0] cfg_spi_mode,
  output cfg_i2c_en,
  output [7:0] cfg_i2c_div,
  output cfg_gpio_en,
  output cfg_dbg_en,
  input  [1:0] cfg_boot_mode,
  input  sts_glue_idle,
  input  sts_pinmux_err,
  input  dft_scan_en,
  input  dft_scan_mode,
  input  dft_scan_in,
  output dft_scan_out
);

endmodule
