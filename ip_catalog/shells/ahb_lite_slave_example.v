// -----------------------------------------------------------------------------
//  示例空壳：仅为覆盖总线 demo 而建，不是真实 IP。用真实空壳 import 即可替换。
//  soc_builder — ahb_lite_slave_example.v: AHB-Lite 从口（定时器），带一根中断
// -----------------------------------------------------------------------------
`timescale 1ps/1ps

module ahb_lite_slave_example #(
  parameter ADDR_W = 32           // 地址位宽
) (
  input                hclk,
  input                hresetn,
  // ---- AHB-Lite 从口 ----
  input  [ADDR_W-1:0]  haddr,
  input  [1:0]         htrans,
  input                hwrite,
  input  [2:0]         hsize,
  input  [2:0]         hburst,
  input  [3:0]         hprot,
  input                hsel,
  input                hready,
  input  [31:0]        hwdata,
  output [31:0]        hrdata,
  output               hreadyout,
  output               hresp,
  // ---- 中断 ----
  output               intr
);

endmodule
