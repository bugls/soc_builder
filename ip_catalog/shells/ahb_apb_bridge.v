// -----------------------------------------------------------------------------
//  示例空壳：仅为覆盖总线 demo 而建，不是真实 IP。用真实空壳 import 即可替换。
//  soc_builder — ahb_apb_bridge.v: AHB-Lite 从口 -> APB4 主口
// -----------------------------------------------------------------------------
`timescale 1ps/1ps

module ahb_apb_bridge (
  input                hclk,
  input                hresetn,
  // ---- AHB-Lite 从口 ----
  input  [31:0]        haddr,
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
  // ---- APB4 主口 ----
  output [11:0]        paddr,      // 地址低 12 位
  output [19:0]        paddr_hi,   // 地址高 20 位（[31:12]），下游从设备用它译码
  output               psel,
  output               penable,
  output               pwrite,
  output [31:0]        pwdata,
  output [2:0]         pprot,
  output [3:0]         pstrb,
  input  [31:0]        prdata,
  input                pready,
  input                pslverr
);

endmodule
