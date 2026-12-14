// axi4_apb_bridge.v — EMPTY SHELL (ports only, no logic)
// soc_builder: 端口名/方向/位宽与真实 RTL 一致，真实模块可原样替换。
//   source : axi4_apb_bridge.v
//   ports  : 32
`timescale 1ps/1ps

module axi4_apb_bridge #(
  parameter ADDR_LO_W = 12
) (
  input  aclk,
  input  aresetn,
  input  aw_valid,
  input  [31:0] aw_addr,
  input  [7:0] aw_len,
  output aw_ready,
  input  w_valid,
  input  [63:0] w_data,
  input  [7:0] w_strb,
  input  w_last,
  output w_ready,
  output b_valid,
  output [1:0] b_resp,
  input  b_ready,
  input  ar_valid,
  input  [31:0] ar_addr,
  input  [7:0] ar_len,
  output ar_ready,
  output r_valid,
  output [63:0] r_data,
  output [1:0] r_resp,
  output r_last,
  input  r_ready,
  output psel,
  output penable,
  output pwrite,
  output [ADDR_LO_W-1:0] paddr,
  output [31:0] pwdata,
  output [19:0] paddr_hi,
  input  [31:0] prdata,
  input  pready,
  input  pslverr
);

endmodule
