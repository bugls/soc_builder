// -----------------------------------------------------------------------------
//  示例空壳：仅为覆盖总线 demo 而建，不是真实 IP。用真实空壳 import 即可替换。
//  soc_builder — axi4_ahb_bridge.v: AXI4 从口（64b）-> AHB-Lite 主口
// -----------------------------------------------------------------------------
`timescale 1ps/1ps

module axi4_ahb_bridge (
  input                aclk,
  input                aresetn,
  // ---- AXI4 从口（单拍子集：无 ID / LOCK / CACHE / QOS / REGION）----
  input  [31:0]        s_awaddr,
  input  [7:0]         s_awlen,
  input  [2:0]         s_awsize,
  input  [1:0]         s_awburst,
  input  [2:0]         s_awprot,
  input                s_awvalid,
  output               s_awready,
  input  [63:0]        s_wdata,
  input  [7:0]         s_wstrb,
  input                s_wlast,
  input                s_wvalid,
  output               s_wready,
  output [1:0]         s_bresp,
  output               s_bvalid,
  input                s_bready,
  input  [31:0]        s_araddr,
  input  [7:0]         s_arlen,
  input  [2:0]         s_arsize,
  input  [1:0]         s_arburst,
  input  [2:0]         s_arprot,
  input                s_arvalid,
  output               s_arready,
  output [63:0]        s_rdata,
  output [1:0]         s_rresp,
  output               s_rlast,
  output               s_rvalid,
  input                s_rready,
  // ---- AHB-Lite 主口 ----
  output [31:0]        m_haddr,
  output [1:0]         m_htrans,
  output               m_hwrite,
  output [2:0]         m_hsize,
  output [2:0]         m_hburst,
  output [3:0]         m_hprot,
  output [31:0]        m_hwdata,
  input                m_hready,
  input  [31:0]        m_hrdata,
  input                m_hresp
);

endmodule
