// -----------------------------------------------------------------------------
//  示例空壳：仅为覆盖总线 demo 而建，不是真实 IP。用真实空壳 import 即可替换。
//  soc_builder — axi3_slave_example.v: AXI3 从口（AWLEN 4 位、AWLOCK 2 位、有 WID）
// -----------------------------------------------------------------------------
`timescale 1ps/1ps

module axi3_slave_example #(
  parameter ADDR_W = 32,          // 地址位宽
  parameter DATA_W = 32,          // 数据位宽
  parameter ID_W   = 4            // ID 位宽
) (
  input                aclk,
  input                aresetn,
  // ---- AXI3 从口 ----
  input  [ID_W-1:0]    s_awid,
  input  [ADDR_W-1:0]  s_awaddr,
  input  [3:0]         s_awlen,
  input  [2:0]         s_awsize,
  input  [1:0]         s_awburst,
  input  [1:0]         s_awlock,
  input  [3:0]         s_awcache,
  input  [2:0]         s_awprot,
  input  [3:0]         s_awqos,
  input                s_awvalid,
  output               s_awready,
  input  [DATA_W-1:0]  s_wdata,
  input  [DATA_W/8-1:0] s_wstrb,
  input  [ID_W-1:0]    s_wid,
  input                s_wlast,
  input                s_wvalid,
  output               s_wready,
  output [ID_W-1:0]    s_bid,
  output [1:0]         s_bresp,
  output               s_bvalid,
  input                s_bready,
  input  [ID_W-1:0]    s_arid,
  input  [ADDR_W-1:0]  s_araddr,
  input  [3:0]         s_arlen,
  input  [2:0]         s_arsize,
  input  [1:0]         s_arburst,
  input  [1:0]         s_arlock,
  input  [3:0]         s_arcache,
  input  [2:0]         s_arprot,
  input  [3:0]         s_arqos,
  input                s_arvalid,
  output               s_arready,
  output [ID_W-1:0]    s_rid,
  output [DATA_W-1:0]  s_rdata,
  output [1:0]         s_rresp,
  output               s_rlast,
  output               s_rvalid,
  input                s_rready
);

endmodule
