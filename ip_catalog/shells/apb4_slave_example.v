// -----------------------------------------------------------------------------
//  示例空壳：仅为覆盖总线 demo 而建，不是真实 IP。用真实空壳 import 即可替换。
//  soc_builder — apb4_slave_example.v: APB4 从口（带 PPROT / PSTRB / PREADY / PSLVERR）
// -----------------------------------------------------------------------------
`timescale 1ps/1ps

module apb4_slave_example (
  input                pclk,
  input                presetn,
  // ---- APB4 从口 ----
  input  [7:0]         paddr,
  input                psel,
  input                penable,
  input                pwrite,
  input  [31:0]        pwdata,
  input  [2:0]         pprot,
  input  [3:0]         pstrb,
  output [31:0]        prdata,
  output               pready,
  output               pslverr
);

endmodule
