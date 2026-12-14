// soc_crg.v — EMPTY SHELL (ports only, no logic)
// 时钟复位产生器：pad 参考时钟 + pad 复位 -> 各模块的时钟与复位。
// 端口即契约；所有 *_n 复位低有效，deassert 需与各自时钟同步。
// 带逻辑的参考实现见 ref/soc_crg_rtl.v（同名模块，端口一致，可直接替换）。
`timescale 1ps/1ps

module soc_crg (
  // ---------------- 来自 pad ----------------
  input  wire clk_ref,            // 参考时钟
  input  wire por_n,              // 上电复位，异步，低有效
  input  wire ext_rst_n,          // 外部复位，异步，低有效

  // ---------------- 时钟输出 ----------------
  output wire clk_core,           // BOOM 子系统 (ChipTop)
  output wire clk_bus,            // AXI4 总线：axi4_xbar / axi4_w64_to_w128
  output wire clk_ddrc,           // uMCTL2 核时钟 + AXI port_1 时钟 (aclk_1)
  output wire clk_ddrc_reg,       // uMCTL2 寄存器 APB 时钟
  output wire clk_ddrc_ahb,       // uMCTL2 AHB 从口时钟
  output wire clk_phy,            // DWC DDRPHY 核时钟
  output wire clk_phy_reg,        // DWC DDRPHY 寄存器 APB 时钟
  output wire clk_apb,            // 外设 APB 时钟：axi4_apb_bridge / ssi / uart / gpio
  output wire clk_i2c,            // DW_apb_i2c 串行时钟域 (ic_clk)
  output wire clk_osc,            // DDRC 振荡器时钟 (osc_clk)，不受门控

  // ---------------- 复位输出（低有效）----------------
  output wire rst_core_n,         // -> ChipTop.reset（顶层取反）
  output wire rst_bus_n,          // -> xbar / 位宽转换 / DDRC AXI 口与核复位
  output wire rst_ddrc_n,
  output wire rst_ddrc_reg_n,
  output wire rst_ddrc_ahb_n,
  output wire rst_phy_n,
  output wire rst_phy_reg_n,
  output wire rst_apb_n,
  output wire rst_i2c_n,

  // ---------------- 状态 ----------------
  output wire clk_locked          // 1 = 时钟稳定，复位已可释放
);

endmodule
