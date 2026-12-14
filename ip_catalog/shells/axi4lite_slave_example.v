// -----------------------------------------------------------------------------
//  示例空壳：仅为覆盖总线 demo 而建，不是真实 IP。用真实空壳 import 即可替换。
//  soc_builder — axi4lite_slave_example.v: AXI4-Lite 从口（ADDR / DATA 可参数化）
// -----------------------------------------------------------------------------
`timescale 1ps/1ps

module axi4lite_slave_example #(
  parameter ADDR_W = 16,          // 地址位宽
  parameter DATA_W = 32           // 数据位宽
) (
  input                aclk,
  input                aresetn,
  // ---- AXI4-Lite 从口 ----
  input  [ADDR_W-1:0]  awaddr,
  input  [2:0]         awprot,
  input                awvalid,
  output               awready,
  input  [DATA_W-1:0]  wdata,
  input  [DATA_W/8-1:0] wstrb,
  input                wvalid,
  output               wready,
  output [1:0]         bresp,
  output               bvalid,
  input                bready,
  input  [ADDR_W-1:0]  araddr,
  input  [2:0]         arprot,
  input                arvalid,
  output               arready,
  output [DATA_W-1:0]  rdata,
  output [1:0]         rresp,
  output               rvalid,
  input                rready
);

endmodule
