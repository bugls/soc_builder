// bus_fabric.v — 总线子系统：AXI4 2x2 互连 + 64b→128b 位宽转换 + AXI4→APB3 桥
//
// 对外只有 4 个总线接口（集成时在画布上是一个节点）：
//   cpu  AXI4 从（64b，CPU 侧）        M0 ─┐
//   dbg  AXI4 从（64b，调试 / DMA）    M1 ─┴> 互连 ─┬─ S0 -> 位宽转换 -> ddr（AXI3 主，128b）
//                                                  └─ S1 -> APB 桥    -> apb（APB3 主）
//
// ddr 侧：40b 地址、12b ID、128b 数据、LEN 4 位（AXI3，直接接 DDR 控制器 port_1）。
//         DDR 控制器的 WID 由对方接 0（本模块没有 W 通道 ID）。
// apb 侧：12b 窗口内偏移 + 32b 数据；paddr_hi = 地址 [31:12]，给外设做片选译码。
// 内部三个子模块是 soc_v2/rtl 里已在 tb_mcu_v2 / tb_mcu_v2_ddr 验证过的实现。
`timescale 1ps/1ps

module bus_fabric #(
  parameter ID_W      = 4,              // CPU / 调试口的 AXI ID 宽度
  parameter ADDR_W    = 32,             // CPU / 调试口的地址宽度
  parameter DDR_BASE  = 32'h8000_0000,  // 互连的 S0 译码窗口
  parameter APB_BASE  = 32'h1000_0000,  // 互连的 S1 译码窗口
  parameter APB_LIMIT = 32'h5FFF_FFFF,
  parameter OUT_ID_W  = 12,             // DDR 侧 ID 宽度
  parameter OUT_ADDR_W = 40,            // DDR 侧地址宽度
  parameter ADDR_LO_W = 12              // APB 窗口内偏移宽度
) (
  input  wire                 aclk,
  input  wire                 aresetn,

  // =====================================================================
  // cpu：AXI4 从口（64b）
  // =====================================================================
  input  wire                 cpu_awvalid,
  input  wire [ADDR_W-1:0]    cpu_awaddr,
  input  wire [7:0]           cpu_awlen,
  input  wire [2:0]           cpu_awsize,
  input  wire [1:0]           cpu_awburst,
  input  wire                 cpu_awlock,
  input  wire [3:0]           cpu_awcache,
  input  wire [2:0]           cpu_awprot,
  input  wire [3:0]           cpu_awqos,
  input  wire [ID_W-1:0]      cpu_awid,
  output wire                 cpu_awready,
  input  wire                 cpu_wvalid,
  input  wire [63:0]          cpu_wdata,
  input  wire [7:0]           cpu_wstrb,
  input  wire                 cpu_wlast,
  output wire                 cpu_wready,
  output wire                 cpu_bvalid,
  output wire [1:0]           cpu_bresp,
  output wire [ID_W-1:0]      cpu_bid,
  input  wire                 cpu_bready,
  input  wire                 cpu_arvalid,
  input  wire [ADDR_W-1:0]    cpu_araddr,
  input  wire [7:0]           cpu_arlen,
  input  wire [2:0]           cpu_arsize,
  input  wire [1:0]           cpu_arburst,
  input  wire                 cpu_arlock,
  input  wire [3:0]           cpu_arcache,
  input  wire [2:0]           cpu_arprot,
  input  wire [3:0]           cpu_arqos,
  input  wire [ID_W-1:0]      cpu_arid,
  output wire                 cpu_arready,
  output wire                 cpu_rvalid,
  output wire [63:0]          cpu_rdata,
  output wire [1:0]           cpu_rresp,
  output wire [ID_W-1:0]      cpu_rid,
  output wire                 cpu_rlast,
  input  wire                 cpu_rready,

  // =====================================================================
  // dbg：AXI4 从口（64b，调试 / DMA）
  // =====================================================================
  input  wire                 dbg_awvalid,
  input  wire [ADDR_W-1:0]    dbg_awaddr,
  input  wire [7:0]           dbg_awlen,
  input  wire [2:0]           dbg_awsize,
  input  wire [1:0]           dbg_awburst,
  input  wire                 dbg_awlock,
  input  wire [3:0]           dbg_awcache,
  input  wire [2:0]           dbg_awprot,
  input  wire [3:0]           dbg_awqos,
  input  wire [ID_W-1:0]      dbg_awid,
  output wire                 dbg_awready,
  input  wire                 dbg_wvalid,
  input  wire [63:0]          dbg_wdata,
  input  wire [7:0]           dbg_wstrb,
  input  wire                 dbg_wlast,
  output wire                 dbg_wready,
  output wire                 dbg_bvalid,
  output wire [1:0]           dbg_bresp,
  output wire [ID_W-1:0]      dbg_bid,
  input  wire                 dbg_bready,
  input  wire                 dbg_arvalid,
  input  wire [ADDR_W-1:0]    dbg_araddr,
  input  wire [7:0]           dbg_arlen,
  input  wire [2:0]           dbg_arsize,
  input  wire [1:0]           dbg_arburst,
  input  wire                 dbg_arlock,
  input  wire [3:0]           dbg_arcache,
  input  wire [2:0]           dbg_arprot,
  input  wire [3:0]           dbg_arqos,
  input  wire [ID_W-1:0]      dbg_arid,
  output wire                 dbg_arready,
  output wire                 dbg_rvalid,
  output wire [63:0]          dbg_rdata,
  output wire [1:0]           dbg_rresp,
  output wire [ID_W-1:0]      dbg_rid,
  output wire                 dbg_rlast,
  input  wire                 dbg_rready,

  // =====================================================================
  // ddr：AXI3 主口（128b）-> DDR 控制器 port_1
  // =====================================================================
  output wire [OUT_ID_W-1:0]   ddr_awid,
  output wire [OUT_ADDR_W-1:0] ddr_awaddr,
  output wire [3:0]            ddr_awlen,
  output wire [2:0]            ddr_awsize,
  output wire [1:0]            ddr_awburst,
  output wire [1:0]            ddr_awlock,
  output wire [3:0]            ddr_awcache,
  output wire [2:0]            ddr_awprot,
  output wire [3:0]            ddr_awqos,
  output wire                  ddr_awvalid,
  input  wire                  ddr_awready,
  output wire [127:0]          ddr_wdata,
  output wire [15:0]           ddr_wstrb,
  output wire                  ddr_wlast,
  output wire                  ddr_wvalid,
  input  wire                  ddr_wready,
  input  wire [OUT_ID_W-1:0]   ddr_bid,
  input  wire [1:0]            ddr_bresp,
  input  wire                  ddr_bvalid,
  output wire                  ddr_bready,
  output wire [OUT_ID_W-1:0]   ddr_arid,
  output wire [OUT_ADDR_W-1:0] ddr_araddr,
  output wire [3:0]            ddr_arlen,
  output wire [2:0]            ddr_arsize,
  output wire [1:0]            ddr_arburst,
  output wire [1:0]            ddr_arlock,
  output wire [3:0]            ddr_arcache,
  output wire [2:0]            ddr_arprot,
  output wire [3:0]            ddr_arqos,
  output wire                  ddr_arvalid,
  input  wire                  ddr_arready,
  input  wire [OUT_ID_W-1:0]   ddr_rid,
  input  wire [127:0]          ddr_rdata,
  input  wire [1:0]            ddr_rresp,
  input  wire                  ddr_rlast,
  input  wire                  ddr_rvalid,
  output wire                  ddr_rready,

  // =====================================================================
  // apb：APB3 主口（32b 数据）
  // =====================================================================
  output wire                  apb_psel,
  output wire                  apb_penable,
  output wire                  apb_pwrite,
  output wire [ADDR_LO_W-1:0]  apb_paddr,
  output wire [31:0]           apb_pwdata,
  output wire [19:0]           apb_paddr_hi,   // 地址 [31:12]，外设片选比较用
  input  wire [31:0]           apb_prdata,
  input  wire                  apb_pready,
  input  wire                  apb_pslverr
);

  // =====================================================================
  // S0：互连 <-> 位宽转换（64b）
  // =====================================================================
  wire                 x0_awvalid, x0_awready;
  wire [ADDR_W-1:0]    x0_awaddr;
  wire [7:0]           x0_awlen;
  wire [2:0]           x0_awsize;
  wire [1:0]           x0_awburst;
  wire [1:0]           x0_awlock;
  wire [3:0]           x0_awcache;
  wire [2:0]           x0_awprot;
  wire [3:0]           x0_awqos;
  wire [ID_W-1:0]      x0_awid;
  wire                 x0_wvalid, x0_wready, x0_wlast;
  wire [63:0]          x0_wdata;
  wire [7:0]           x0_wstrb;
  wire                 x0_bvalid, x0_bready;
  wire [1:0]           x0_bresp;
  wire [ID_W-1:0]      x0_bid;
  wire                 x0_arvalid, x0_arready;
  wire [ADDR_W-1:0]    x0_araddr;
  wire [7:0]           x0_arlen;
  wire [2:0]           x0_arsize;
  wire [1:0]           x0_arburst;
  wire [1:0]           x0_arlock;
  wire [3:0]           x0_arcache;
  wire [2:0]           x0_arprot;
  wire [3:0]           x0_arqos;
  wire [ID_W-1:0]      x0_arid;
  wire                 x0_rvalid, x0_rready, x0_rlast;
  wire [63:0]          x0_rdata;
  wire [1:0]           x0_rresp;
  wire [ID_W-1:0]      x0_rid;

  // =====================================================================
  // S1：互连 <-> APB 桥（64b）
  // =====================================================================
  wire                 x1_awvalid, x1_awready;
  wire [ADDR_W-1:0]    x1_awaddr;
  wire [7:0]           x1_awlen;
  wire [2:0]           x1_awsize;
  wire [1:0]           x1_awburst;
  wire [1:0]           x1_awlock;
  wire [3:0]           x1_awcache;
  wire [2:0]           x1_awprot;
  wire [3:0]           x1_awqos;
  wire [ID_W-1:0]      x1_awid;
  wire                 x1_wvalid, x1_wready, x1_wlast;
  wire [63:0]          x1_wdata;
  wire [7:0]           x1_wstrb;
  wire                 x1_bvalid, x1_bready;
  wire [1:0]           x1_bresp;
  wire                 x1_arvalid, x1_arready;
  wire [ADDR_W-1:0]    x1_araddr;
  wire [7:0]           x1_arlen;
  wire [2:0]           x1_arsize;
  wire [1:0]           x1_arburst;
  wire [1:0]           x1_arlock;
  wire [3:0]           x1_arcache;
  wire [2:0]           x1_arprot;
  wire [3:0]           x1_arqos;
  wire [ID_W-1:0]      x1_arid;
  wire                 x1_rvalid, x1_rready, x1_rlast;
  wire [63:0]          x1_rdata;
  wire [1:0]           x1_rresp;

  // ---- 互连的 S1 边带（桥只用了 LEN，其余保留成线，接上避免悬空）----
  wire [7:0]           ups_awlen, ups_arlen;   // 宽侧 LEN：低 4 位给 DDR

  // =====================================================================
  // 互连：M0 = cpu，M1 = dbg；S0 = DDR 窗口，S1 = 外设窗口
  // =====================================================================
  axi4_xbar_2x2 #(
    .ID_W      (ID_W),
    .ADDR_W    (ADDR_W),
    .DDR_BASE  (DDR_BASE),
    .APB_BASE  (APB_BASE),
    .APB_LIMIT (APB_LIMIT)
  ) u_xbar (
    .aclk       (aclk),
    .aresetn    (aresetn),
    // M0: cpu
    .m0_awvalid (cpu_awvalid),
    .m0_awaddr  (cpu_awaddr),
    .m0_awlen   (cpu_awlen),
    .m0_awsize  (cpu_awsize),
    .m0_awburst (cpu_awburst),
    .m0_awlock  ({1'b0, cpu_awlock}),
    .m0_awcache (cpu_awcache),
    .m0_awprot  (cpu_awprot),
    .m0_awqos   (cpu_awqos),
    .m0_awid    (cpu_awid),
    .m0_awready (cpu_awready),
    .m0_wvalid  (cpu_wvalid),
    .m0_wdata   (cpu_wdata),
    .m0_wstrb   (cpu_wstrb),
    .m0_wlast   (cpu_wlast),
    .m0_wready  (cpu_wready),
    .m0_bvalid  (cpu_bvalid),
    .m0_bresp   (cpu_bresp),
    .m0_bid     (cpu_bid),
    .m0_bready  (cpu_bready),
    .m0_arvalid (cpu_arvalid),
    .m0_araddr  (cpu_araddr),
    .m0_arlen   (cpu_arlen),
    .m0_arsize  (cpu_arsize),
    .m0_arburst (cpu_arburst),
    .m0_arlock  ({1'b0, cpu_arlock}),
    .m0_arcache (cpu_arcache),
    .m0_arprot  (cpu_arprot),
    .m0_arqos   (cpu_arqos),
    .m0_arid    (cpu_arid),
    .m0_arready (cpu_arready),
    .m0_rvalid  (cpu_rvalid),
    .m0_rdata   (cpu_rdata),
    .m0_rresp   (cpu_rresp),
    .m0_rid     (cpu_rid),
    .m0_rlast   (cpu_rlast),
    .m0_rready  (cpu_rready),
    // M1: dbg
    .m1_awvalid (dbg_awvalid),
    .m1_awaddr  (dbg_awaddr),
    .m1_awlen   (dbg_awlen),
    .m1_awsize  (dbg_awsize),
    .m1_awburst (dbg_awburst),
    .m1_awlock  ({1'b0, dbg_awlock}),
    .m1_awcache (dbg_awcache),
    .m1_awprot  (dbg_awprot),
    .m1_awqos   (dbg_awqos),
    .m1_awid    (dbg_awid),
    .m1_awready (dbg_awready),
    .m1_wvalid  (dbg_wvalid),
    .m1_wdata   (dbg_wdata),
    .m1_wstrb   (dbg_wstrb),
    .m1_wlast   (dbg_wlast),
    .m1_wready  (dbg_wready),
    .m1_bvalid  (dbg_bvalid),
    .m1_bresp   (dbg_bresp),
    .m1_bid     (dbg_bid),
    .m1_bready  (dbg_bready),
    .m1_arvalid (dbg_arvalid),
    .m1_araddr  (dbg_araddr),
    .m1_arlen   (dbg_arlen),
    .m1_arsize  (dbg_arsize),
    .m1_arburst (dbg_arburst),
    .m1_arlock  ({1'b0, dbg_arlock}),
    .m1_arcache (dbg_arcache),
    .m1_arprot  (dbg_arprot),
    .m1_arqos   (dbg_arqos),
    .m1_arid    (dbg_arid),
    .m1_arready (dbg_arready),
    .m1_rvalid  (dbg_rvalid),
    .m1_rdata   (dbg_rdata),
    .m1_rresp   (dbg_rresp),
    .m1_rid     (dbg_rid),
    .m1_rlast   (dbg_rlast),
    .m1_rready  (dbg_rready),
    // S0: DDR 窗口
    .s0_awvalid (x0_awvalid),
    .s0_awaddr  (x0_awaddr),
    .s0_awlen   (x0_awlen),
    .s0_awsize  (x0_awsize),
    .s0_awburst (x0_awburst),
    .s0_awlock  (x0_awlock),
    .s0_awcache (x0_awcache),
    .s0_awprot  (x0_awprot),
    .s0_awqos   (x0_awqos),
    .s0_awid    (x0_awid),
    .s0_awready (x0_awready),
    .s0_wvalid  (x0_wvalid),
    .s0_wdata   (x0_wdata),
    .s0_wstrb   (x0_wstrb),
    .s0_wlast   (x0_wlast),
    .s0_wready  (x0_wready),
    .s0_bvalid  (x0_bvalid),
    .s0_bresp   (x0_bresp),
    .s0_bid     (x0_bid),
    .s0_bready  (x0_bready),
    .s0_arvalid (x0_arvalid),
    .s0_araddr  (x0_araddr),
    .s0_arlen   (x0_arlen),
    .s0_arsize  (x0_arsize),
    .s0_arburst (x0_arburst),
    .s0_arlock  (x0_arlock),
    .s0_arcache (x0_arcache),
    .s0_arprot  (x0_arprot),
    .s0_arqos   (x0_arqos),
    .s0_arid    (x0_arid),
    .s0_arready (x0_arready),
    .s0_rvalid  (x0_rvalid),
    .s0_rdata   (x0_rdata),
    .s0_rresp   (x0_rresp),
    .s0_rid     (x0_rid),
    .s0_rlast   (x0_rlast),
    .s0_rready  (x0_rready),
    // S1: 外设窗口
    .s1_awvalid (x1_awvalid),
    .s1_awaddr  (x1_awaddr),
    .s1_awlen   (x1_awlen),
    .s1_awsize  (x1_awsize),
    .s1_awburst (x1_awburst),
    .s1_awlock  (x1_awlock),
    .s1_awcache (x1_awcache),
    .s1_awprot  (x1_awprot),
    .s1_awqos   (x1_awqos),
    .s1_awid    (x1_awid),
    .s1_awready (x1_awready),
    .s1_wvalid  (x1_wvalid),
    .s1_wdata   (x1_wdata),
    .s1_wstrb   (x1_wstrb),
    .s1_wlast   (x1_wlast),
    .s1_wready  (x1_wready),
    .s1_bvalid  (x1_bvalid),
    .s1_bresp   (x1_bresp),
    .s1_bready  (x1_bready),
    .s1_arvalid (x1_arvalid),
    .s1_araddr  (x1_araddr),
    .s1_arlen   (x1_arlen),
    .s1_arsize  (x1_arsize),
    .s1_arburst (x1_arburst),
    .s1_arlock  (x1_arlock),
    .s1_arcache (x1_arcache),
    .s1_arprot  (x1_arprot),
    .s1_arqos   (x1_arqos),
    .s1_arid    (x1_arid),
    .s1_arready (x1_arready),
    .s1_rvalid  (x1_rvalid),
    .s1_rdata   (x1_rdata),
    .s1_rresp   (x1_rresp),
    .s1_rlast   (x1_rlast),
    .s1_rready  (x1_rready)
  );

  // =====================================================================
  // 位宽转换：S0（64b）-> ddr（128b，AXI3）
  // =====================================================================
  axi4_w64_to_w128 #(
    .IN_ID_W    (ID_W),
    .OUT_ID_W   (OUT_ID_W),
    .IN_ADDR_W  (ADDR_W),
    .OUT_ADDR_W (OUT_ADDR_W)
  ) u_upsize (
    .aclk       (aclk),
    .aresetn    (aresetn),
    // 窄侧 <- 互连 S0
    .m_awvalid  (x0_awvalid),
    .m_awaddr   (x0_awaddr),
    .m_awlen    (x0_awlen),
    .m_awsize   (x0_awsize),
    .m_awburst  (x0_awburst),
    .m_awcache  (x0_awcache),
    .m_awprot   (x0_awprot),
    .m_awqos    (x0_awqos),
    .m_awlock   (x0_awlock),
    .m_awid     (x0_awid),
    .m_awready  (x0_awready),
    .m_wvalid   (x0_wvalid),
    .m_wdata    (x0_wdata),
    .m_wstrb    (x0_wstrb),
    .m_wlast    (x0_wlast),
    .m_wready   (x0_wready),
    .m_bvalid   (x0_bvalid),
    .m_bresp    (x0_bresp),
    .m_bid      (x0_bid),
    .m_bready   (x0_bready),
    .m_arvalid  (x0_arvalid),
    .m_araddr   (x0_araddr),
    .m_arlen    (x0_arlen),
    .m_arsize   (x0_arsize),
    .m_arburst  (x0_arburst),
    .m_arcache  (x0_arcache),
    .m_arprot   (x0_arprot),
    .m_arqos    (x0_arqos),
    .m_arlock   (x0_arlock),
    .m_arid     (x0_arid),
    .m_arready  (x0_arready),
    .m_rvalid   (x0_rvalid),
    .m_rdata    (x0_rdata),
    .m_rresp    (x0_rresp),
    .m_rid      (x0_rid),
    .m_rlast    (x0_rlast),
    .m_rready   (x0_rready),
    // 宽侧 -> ddr
    .s_awvalid  (ddr_awvalid),
    .s_awaddr   (ddr_awaddr),
    .s_awlen    (ups_awlen),
    .s_awsize   (ddr_awsize),
    .s_awburst  (ddr_awburst),
    .s_awcache  (ddr_awcache),
    .s_awprot   (ddr_awprot),
    .s_awqos    (ddr_awqos),
    .s_awlock   (ddr_awlock),
    .s_awid     (ddr_awid),
    .s_awready  (ddr_awready),
    .s_wvalid   (ddr_wvalid),
    .s_wdata    (ddr_wdata),
    .s_wstrb    (ddr_wstrb),
    .s_wlast    (ddr_wlast),
    .s_wready   (ddr_wready),
    .s_bvalid   (ddr_bvalid),
    .s_bresp    (ddr_bresp),
    .s_bid      (ddr_bid),
    .s_bready   (ddr_bready),
    .s_arvalid  (ddr_arvalid),
    .s_araddr   (ddr_araddr),
    .s_arlen    (ups_arlen),
    .s_arsize   (ddr_arsize),
    .s_arburst  (ddr_arburst),
    .s_arcache  (ddr_arcache),
    .s_arprot   (ddr_arprot),
    .s_arqos    (ddr_arqos),
    .s_arlock   (ddr_arlock),
    .s_arid     (ddr_arid),
    .s_arready  (ddr_arready),
    .s_rvalid   (ddr_rvalid),
    .s_rdata    (ddr_rdata),
    .s_rresp    (ddr_rresp),
    .s_rid      (ddr_rid),
    .s_rlast    (ddr_rlast),
    .s_rready   (ddr_rready)
  );

  // DDR 控制器 port_1 的 LEN 只有 4 位（AXI3）：取低 4 位
  assign ddr_awlen = ups_awlen[3:0];
  assign ddr_arlen = ups_arlen[3:0];

  // =====================================================================
  // APB 桥：S1（64b）-> apb（32b，APB3）
  // =====================================================================
  axi4_apb_bridge #(
    .ADDR_LO_W (ADDR_LO_W)
  ) u_bridge (
    .aclk     (aclk),
    .aresetn  (aresetn),
    .aw_valid (x1_awvalid),
    .aw_addr  (x1_awaddr),
    .aw_len   (x1_awlen),
    .aw_ready (x1_awready),
    .w_valid  (x1_wvalid),
    .w_data   (x1_wdata),
    .w_strb   (x1_wstrb),
    .w_last   (x1_wlast),
    .w_ready  (x1_wready),
    .b_valid  (x1_bvalid),
    .b_resp   (x1_bresp),
    .b_ready  (x1_bready),
    .ar_valid (x1_arvalid),
    .ar_addr  (x1_araddr),
    .ar_len   (x1_arlen),
    .ar_ready (x1_arready),
    .r_valid  (x1_rvalid),
    .r_data   (x1_rdata),
    .r_resp   (x1_rresp),
    .r_last   (x1_rlast),
    .r_ready  (x1_rready),
    .psel     (apb_psel),
    .penable  (apb_penable),
    .pwrite   (apb_pwrite),
    .paddr    (apb_paddr),
    .pwdata   (apb_pwdata),
    .paddr_hi (apb_paddr_hi),
    .prdata   (apb_prdata),
    .pready   (apb_pready),
    .pslverr  (apb_pslverr)
  );

endmodule


// =============================================================================
// 以下 axi4_xbar_2x2 原样嵌入（来源 soc_v2/rtl/axi4_xbar_2x2.v，
// 已由 tb_mcu_v2 / tb_mcu_v2_ddr 验证）。本文件因此自成一体：
// 编译时只加 bus_fabric.v，不要再把这三个模块的源文件另加一遍。
// =============================================================================

// axi4_xbar_2x2.v — AXI4 crossbar, 2 masters x 2 slaves (64b data, 32b addr)
//   M0 = CPU (ChipTop axi4_mem_0), M1 = debug/DMA master
//   S0 = DDR window (64b out; 64->128 upsize happens downstream)
//   S1 = MMIO window (64b out; AXI->APB bridge downstream)
//
// Address decode:  addr[31:28]==DDR nibble  -> S0
//                  APB_BASE..APB_LIMIT      -> S1
//                  anything else            -> on-board DECERR responder
//
// Protocol discipline (documented constraints, all satisfied by the masters
// in this SoC):
//   * at most ONE outstanding AR and ONE outstanding AW per master
//     (the downstream width converter serializes reads anyway);
//   * masters assert W only after (or with) the matching AW (chipyard
//     TLToAXI4 order; the proven V-series shim relied on the same order).
//
// Routing logic:
//   * per-master route units latch the target (DDR/MMIO/ERR) at AW/AR accept
//     and track the outstanding transaction until B/R completes;
//   * per-slave arbiters merge the two masters (fixed priority M0 > M1),
//     grant held until the response completes (B fire / R last-beat fire);
//   * responses are steered home by the grant owners; B/R return the master's
//     OWN latched id (V102 lesson: never trust the MC-renumbered bid/rid);
//   * W channel is steered by the AW target, using the combinational target
//     during the AW-accept cycle and the latched target afterwards;
//   * undecoded addresses get DECERR from the built-in responder (reads:
//     arlen+1 beats; writes: all W beats consumed, DECERR B after WLAST).

module axi4_xbar_2x2 #(
  parameter ID_W        = 4,
  parameter ADDR_W      = 32,
  parameter DDR_BASE    = 32'h8000_0000,
  parameter APB_BASE    = 32'h1000_0000,
  parameter APB_LIMIT   = 32'h5FFF_FFFF,
  parameter RESP_DECERR = 2'b11
)(
  input                     aclk,
  input                     aresetn,

  // ---------------- master 0 : CPU ----------------
  input                     m0_awvalid,
  input  [ADDR_W-1:0]       m0_awaddr,
  input  [7:0]              m0_awlen,
  input  [2:0]              m0_awsize,
  input  [1:0]              m0_awburst,
  input  [1:0]              m0_awlock,
  input  [3:0]              m0_awcache,
  input  [2:0]              m0_awprot,
  input  [3:0]              m0_awqos,
  input  [ID_W-1:0]         m0_awid,
  output                    m0_awready,
  input                     m0_wvalid,
  input  [63:0]             m0_wdata,
  input  [7:0]              m0_wstrb,
  input                     m0_wlast,
  output                    m0_wready,
  output                    m0_bvalid,
  output [1:0]              m0_bresp,
  output [ID_W-1:0]         m0_bid,
  input                     m0_bready,
  input                     m0_arvalid,
  input  [ADDR_W-1:0]       m0_araddr,
  input  [7:0]              m0_arlen,
  input  [2:0]              m0_arsize,
  input  [1:0]              m0_arburst,
  input  [1:0]              m0_arlock,
  input  [3:0]              m0_arcache,
  input  [2:0]              m0_arprot,
  input  [3:0]              m0_arqos,
  input  [ID_W-1:0]         m0_arid,
  output                    m0_arready,
  output                    m0_rvalid,
  output [63:0]             m0_rdata,
  output [1:0]              m0_rresp,
  output [ID_W-1:0]         m0_rid,
  output                    m0_rlast,
  input                     m0_rready,

  // ---------------- master 1 : debug/DMA ----------------
  input                     m1_awvalid,
  input  [ADDR_W-1:0]       m1_awaddr,
  input  [7:0]              m1_awlen,
  input  [2:0]              m1_awsize,
  input  [1:0]              m1_awburst,
  input  [1:0]              m1_awlock,
  input  [3:0]              m1_awcache,
  input  [2:0]              m1_awprot,
  input  [3:0]              m1_awqos,
  input  [ID_W-1:0]         m1_awid,
  output                    m1_awready,
  input                     m1_wvalid,
  input  [63:0]             m1_wdata,
  input  [7:0]              m1_wstrb,
  input                     m1_wlast,
  output                    m1_wready,
  output                    m1_bvalid,
  output [1:0]              m1_bresp,
  output [ID_W-1:0]         m1_bid,
  input                     m1_bready,
  input                     m1_arvalid,
  input  [ADDR_W-1:0]       m1_araddr,
  input  [7:0]              m1_arlen,
  input  [2:0]              m1_arsize,
  input  [1:0]              m1_arburst,
  input  [1:0]              m1_arlock,
  input  [3:0]              m1_arcache,
  input  [2:0]              m1_arprot,
  input  [3:0]              m1_arqos,
  input  [ID_W-1:0]         m1_arid,
  output                    m1_arready,
  output                    m1_rvalid,
  output [63:0]             m1_rdata,
  output [1:0]              m1_rresp,
  output [ID_W-1:0]         m1_rid,
  output                    m1_rlast,
  input                     m1_rready,

  // ---------------- slave 0 : DDR ----------------
  output                    s0_awvalid,
  output [ADDR_W-1:0]       s0_awaddr,
  output [7:0]              s0_awlen,
  output [2:0]              s0_awsize,
  output [1:0]              s0_awburst,
  output [1:0]              s0_awlock,
  output [3:0]              s0_awcache,
  output [2:0]              s0_awprot,
  output [3:0]              s0_awqos,
  output [ID_W-1:0]         s0_awid,
  input                     s0_awready,
  output                    s0_wvalid,
  output [63:0]             s0_wdata,
  output [7:0]              s0_wstrb,
  output                    s0_wlast,
  input                     s0_wready,
  input                     s0_bvalid,
  input [1:0]               s0_bresp,
  input [ID_W-1:0]          s0_bid,
  output                    s0_bready,
  output                    s0_arvalid,
  output [ADDR_W-1:0]       s0_araddr,
  output [7:0]              s0_arlen,
  output [2:0]              s0_arsize,
  output [1:0]              s0_arburst,
  output [1:0]              s0_arlock,
  output [3:0]              s0_arcache,
  output [2:0]              s0_arprot,
  output [3:0]              s0_arqos,
  output [ID_W-1:0]         s0_arid,
  input                     s0_arready,
  input                     s0_rvalid,
  input [63:0]              s0_rdata,
  input [1:0]               s0_rresp,
  input [ID_W-1:0]          s0_rid,
  input                     s0_rlast,
  output                    s0_rready,

  // ---------------- slave 1 : MMIO (to APB bridge) ----------------
  output                    s1_awvalid,
  output [ADDR_W-1:0]       s1_awaddr,
  output [7:0]              s1_awlen,
  output [2:0]              s1_awsize,
  output [1:0]              s1_awburst,
  output [1:0]              s1_awlock,
  output [3:0]              s1_awcache,
  output [2:0]              s1_awprot,
  output [3:0]              s1_awqos,
  output [ID_W-1:0]         s1_awid,
  input                     s1_awready,
  output                    s1_wvalid,
  output [63:0]             s1_wdata,
  output [7:0]              s1_wstrb,
  output                    s1_wlast,
  input                     s1_wready,
  input                     s1_bvalid,
  input [1:0]               s1_bresp,
  output                    s1_bready,
  output                    s1_arvalid,
  output [ADDR_W-1:0]       s1_araddr,
  output [7:0]              s1_arlen,
  output [2:0]              s1_arsize,
  output [1:0]              s1_arburst,
  output [1:0]              s1_arlock,
  output [3:0]              s1_arcache,
  output [2:0]              s1_arprot,
  output [3:0]              s1_arqos,
  output [ID_W-1:0]         s1_arid,
  input                     s1_arready,
  input                     s1_rvalid,
  input [63:0]              s1_rdata,
  input [1:0]               s1_rresp,
  input                     s1_rlast,
  output                    s1_rready
);

  localparam TGT_DDR = 2'd0, TGT_MMIO = 2'd1, TGT_ERR = 2'd2;

  // ======================================================================
  // 1. Combinational target decode (pre-accept view)
  // ======================================================================
  function is_ddr;
    input [ADDR_W-1:0] a;
    is_ddr = (a[31:28] == DDR_BASE[31:28]);
  endfunction
  function is_mmio;
    input [ADDR_W-1:0] a;
    is_mmio = (a >= APB_BASE) && (a <= APB_LIMIT);
  endfunction

  wire m0_ar_ddr_now  = m0_arvalid &  is_ddr(m0_araddr);
  wire m0_ar_mmio_now = m0_arvalid & ~is_ddr(m0_araddr) & is_mmio(m0_araddr);
  wire m1_ar_ddr_now  = m1_arvalid &  is_ddr(m1_araddr);
  wire m1_ar_mmio_now = m1_arvalid & ~is_ddr(m1_araddr) & is_mmio(m1_araddr);
  wire m0_aw_ddr_now  = m0_awvalid &  is_ddr(m0_awaddr);
  wire m0_aw_mmio_now = m0_awvalid & ~is_ddr(m0_awaddr) & is_mmio(m0_awaddr);
  wire m1_aw_ddr_now  = m1_awvalid &  is_ddr(m1_awaddr);
  wire m1_aw_mmio_now = m1_awvalid & ~is_ddr(m1_awaddr) & is_mmio(m1_awaddr);

  wire [1:0] m0_ar_tgt_now = is_ddr(m0_araddr)  ? TGT_DDR  :
                             is_mmio(m0_araddr) ? TGT_MMIO : TGT_ERR;
  wire [1:0] m1_ar_tgt_now = is_ddr(m1_araddr)  ? TGT_DDR  :
                             is_mmio(m1_araddr) ? TGT_MMIO : TGT_ERR;
  wire [1:0] m0_aw_tgt_now = is_ddr(m0_awaddr)  ? TGT_DDR  :
                             is_mmio(m0_awaddr) ? TGT_MMIO : TGT_ERR;
  wire [1:0] m1_aw_tgt_now = is_ddr(m1_awaddr)  ? TGT_DDR  :
                             is_mmio(m1_awaddr) ? TGT_MMIO : TGT_ERR;

  // ======================================================================
  // 2. Slave arbiter state (grant: 1 = M0 owns the slave port)
  // ======================================================================
  reg s0_ar_g, s0_ar_busy;
  reg s1_ar_g, s1_ar_busy;
  reg s0_aw_g, s0_aw_busy;
  reg s1_aw_g, s1_aw_busy;

  // ======================================================================
  // 3. Master route state (outstanding + latched target + latched id)
  // ======================================================================
  reg       m0_ar_out;  reg [1:0] m0_ar_tgt;  reg [ID_W-1:0] m0_arid_q;
  reg       m1_ar_out;  reg [1:0] m1_ar_tgt;  reg [ID_W-1:0] m1_arid_q;
  reg       m0_aw_out;  reg [1:0] m0_aw_tgt;  reg [ID_W-1:0] m0_awid_q;
  reg       m1_aw_out;  reg [1:0] m1_aw_tgt;  reg [ID_W-1:0] m1_awid_q;

  // ======================================================================
  // 4. Error responder state
  // ======================================================================
  reg       er0_r_busy;  reg [8:0] er0_r_left;
  reg       er1_r_busy;  reg [8:0] er1_r_left;
  reg       er0_b_busy;  reg er0_wlast_v;
  reg       er1_b_busy;  reg er1_wlast_v;

  // ======================================================================
  // 5. Grant-aware per-master readys on each slave
  // ======================================================================
  wire r0_ar_ddr  = s0_arready & (s0_ar_busy ?  s0_ar_g : 1'b1);
  wire r1_ar_ddr  = s0_arready & (s0_ar_busy ? ~s0_ar_g : ~m0_ar_ddr_now);
  wire r0_ar_mmio = s1_arready & (s1_ar_busy ?  s1_ar_g : 1'b1);
  wire r1_ar_mmio = s1_arready & (s1_ar_busy ? ~s1_ar_g : ~m0_ar_mmio_now);

  wire r0_aw_ddr  = s0_awready & (s0_aw_busy ?  s0_aw_g : 1'b1);
  wire r1_aw_ddr  = s0_awready & (s0_aw_busy ? ~s0_aw_g : ~m0_aw_ddr_now);
  wire r0_aw_mmio = s1_awready & (s1_aw_busy ?  s1_aw_g : 1'b1);
  wire r1_aw_mmio = s1_awready & (s1_aw_busy ? ~s1_aw_g : ~m0_aw_mmio_now);

  // ======================================================================
  // 6. Master-side ready (target-dependent; error target accepts freely)
  // ======================================================================
  assign m0_arready = ~m0_ar_out &
                      (  is_ddr(m0_araddr)                     ? r0_ar_ddr  :
                        ~is_ddr(m0_araddr) & is_mmio(m0_araddr) ? r0_ar_mmio :
                                                                  1'b1 );
  assign m1_arready = ~m1_ar_out &
                      (  is_ddr(m1_araddr)                     ? r1_ar_ddr  :
                        ~is_ddr(m1_araddr) & is_mmio(m1_araddr) ? r1_ar_mmio :
                                                                  1'b1 );
  assign m0_awready = ~m0_aw_out &
                      (  is_ddr(m0_awaddr)                     ? r0_aw_ddr  :
                        ~is_ddr(m0_awaddr) & is_mmio(m0_awaddr) ? r0_aw_mmio :
                                                                  1'b1 );
  assign m1_awready = ~m1_aw_out &
                      (  is_ddr(m1_awaddr)                     ? r1_aw_ddr  :
                        ~is_ddr(m1_awaddr) & is_mmio(m1_awaddr) ? r1_aw_mmio :
                                                                  1'b1 );

  // ======================================================================
  // 7. Request fire wires
  // ======================================================================
  wire m0_ar_ddr_fire  = m0_ar_ddr_now  & m0_arready;
  wire m0_ar_mmio_fire = m0_ar_mmio_now & m0_arready;
  wire m0_ar_err_fire  = m0_arvalid & ~is_ddr(m0_araddr) & ~is_mmio(m0_araddr) & m0_arready;
  wire m1_ar_ddr_fire  = m1_ar_ddr_now  & m1_arready;
  wire m1_ar_mmio_fire = m1_ar_mmio_now & m1_arready;
  wire m1_ar_err_fire  = m1_arvalid & ~is_ddr(m1_araddr) & ~is_mmio(m1_araddr) & m1_arready;
  wire m0_aw_ddr_fire  = m0_aw_ddr_now  & m0_awready;
  wire m0_aw_mmio_fire = m0_aw_mmio_now & m0_awready;
  wire m0_aw_err_fire  = m0_awvalid & ~is_ddr(m0_awaddr) & ~is_mmio(m0_awaddr) & m0_awready;
  wire m1_aw_ddr_fire  = m1_aw_ddr_now  & m1_awready;
  wire m1_aw_mmio_fire = m1_aw_mmio_now & m1_awready;
  wire m1_aw_err_fire  = m1_awvalid & ~is_ddr(m1_awaddr) & ~is_mmio(m1_awaddr) & m1_awready;

  // ======================================================================
  // 8. Slave-side request muxes (select = grant owner while busy; while idle
  //    the SAME source the arvalid/awvalid muxes present, i.e. M0 priority.
  //    The old "1'b1" default presented M1's request with M0's ADDRESS when
  //    the arbiter was idle — the bridge latched the wrong address and every
  //    MMIO access hit an empty window.)
  // ======================================================================
  wire sel0_ar = s0_ar_busy ? s0_ar_g : m0_ar_ddr_now;
  wire sel1_ar = s1_ar_busy ? s1_ar_g : m0_ar_mmio_now;
  wire sel0_aw = s0_aw_busy ? s0_aw_g : m0_aw_ddr_now;
  wire sel1_aw = s1_aw_busy ? s1_aw_g : m0_aw_mmio_now;

  assign s0_arvalid = s0_ar_busy ? (s0_ar_g ? m0_arvalid : m1_arvalid)
                                 : (m0_ar_ddr_now ? m0_arvalid : m1_ar_ddr_now);
  assign s0_araddr  = sel0_ar ? m0_araddr : m1_araddr;
  assign s0_arlen   = sel0_ar ? m0_arlen  : m1_arlen;
  assign s0_arsize  = sel0_ar ? m0_arsize : m1_arsize;
  assign s0_arburst = sel0_ar ? m0_arburst : m1_arburst;
  assign s0_arlock  = sel0_ar ? m0_arlock : m1_arlock;
  assign s0_arcache = sel0_ar ? m0_arcache : m1_arcache;
  assign s0_arprot  = sel0_ar ? m0_arprot : m1_arprot;
  assign s0_arqos   = sel0_ar ? m0_arqos  : m1_arqos;
  assign s0_arid    = sel0_ar ? m0_arid   : m1_arid;

  assign s1_arvalid = s1_ar_busy ? (s1_ar_g ? m0_arvalid : m1_arvalid)
                                 : (m0_ar_mmio_now ? m0_arvalid : m1_ar_mmio_now);
  assign s1_araddr  = sel1_ar ? m0_araddr : m1_araddr;
  assign s1_arlen   = sel1_ar ? m0_arlen  : m1_arlen;
  assign s1_arsize  = sel1_ar ? m0_arsize : m1_arsize;
  assign s1_arburst = sel1_ar ? m0_arburst : m1_arburst;
  assign s1_arlock  = sel1_ar ? m0_arlock : m1_arlock;
  assign s1_arcache = sel1_ar ? m0_arcache : m1_arcache;
  assign s1_arprot  = sel1_ar ? m0_arprot : m1_arprot;
  assign s1_arqos   = sel1_ar ? m0_arqos  : m1_arqos;
  assign s1_arid    = sel1_ar ? m0_arid   : m1_arid;

  assign s0_awvalid = s0_aw_busy ? (s0_aw_g ? m0_awvalid : m1_awvalid)
                                 : (m0_aw_ddr_now ? m0_awvalid : m1_aw_ddr_now);
  assign s0_awaddr  = sel0_aw ? m0_awaddr : m1_awaddr;
  assign s0_awlen   = sel0_aw ? m0_awlen  : m1_awlen;
  assign s0_awsize  = sel0_aw ? m0_awsize : m1_awsize;
  assign s0_awburst = sel0_aw ? m0_awburst : m1_awburst;
  assign s0_awlock  = sel0_aw ? m0_awlock : m1_awlock;
  assign s0_awcache = sel0_aw ? m0_awcache : m1_awcache;
  assign s0_awprot  = sel0_aw ? m0_awprot : m1_awprot;
  assign s0_awqos   = sel0_aw ? m0_awqos  : m1_awqos;
  assign s0_awid    = sel0_aw ? m0_awid   : m1_awid;

  assign s1_awvalid = s1_aw_busy ? (s1_aw_g ? m0_awvalid : m1_awvalid)
                                 : (m0_aw_mmio_now ? m0_awvalid : m1_aw_mmio_now);
  assign s1_awaddr  = sel1_aw ? m0_awaddr : m1_awaddr;
  assign s1_awlen   = sel1_aw ? m0_awlen  : m1_awlen;
  assign s1_awsize  = sel1_aw ? m0_awsize : m1_awsize;
  assign s1_awburst = sel1_aw ? m0_awburst : m1_awburst;
  assign s1_awlock  = sel1_aw ? m0_awlock : m1_awlock;
  assign s1_awcache = sel1_aw ? m0_awcache : m1_awcache;
  assign s1_awprot  = sel1_aw ? m0_awprot : m1_awprot;
  assign s1_awqos   = sel1_aw ? m0_awqos  : m1_awqos;
  assign s1_awid    = sel1_aw ? m0_awid   : m1_awid;

  // ======================================================================
  // 9. W channel steering
  //    A master's W stream belongs to its most recent AW, and that AW must have
  //    COMPLETED its handshake before any W beat is forwarded. Steering on the
  //    last accepted AW's target while the current AW is still pending is wrong:
  //    right after reset that target is TGT_ERR, so a master that presents AW
  //    and W together (every BOOM store, every TB write) had its first W beat
  //    swallowed by the error responder while the AW was still stalled upstream.
  //    The slave then held an AW with no data and never returned B — a silent
  //    deadlock that no timeout inside the DUT could break (V2 round-2 finding).
  //    aw_act = "AW accepted, B not yet returned" tracks the ownership window.
  // ======================================================================
  reg m0_aw_act, m1_aw_act;

  wire [1:0] m0_aw_tgt_eff = m0_aw_act ? m0_aw_tgt : TGT_ERR;
  wire [1:0] m1_aw_tgt_eff = m1_aw_act ? m1_aw_tgt : TGT_ERR;

  wire m0_w_to_s0 = m0_wvalid & m0_aw_act & (m0_aw_tgt_eff == TGT_DDR);
  wire m0_w_to_s1 = m0_wvalid & m0_aw_act & (m0_aw_tgt_eff == TGT_MMIO);
  wire m0_w_to_er = m0_wvalid & m0_aw_act & (m0_aw_tgt_eff == TGT_ERR);
  wire m1_w_to_s0 = m1_wvalid & m1_aw_act & (m1_aw_tgt_eff == TGT_DDR);
  wire m1_w_to_s1 = m1_wvalid & m1_aw_act & (m1_aw_tgt_eff == TGT_MMIO);
  wire m1_w_to_er = m1_wvalid & m1_aw_act & (m1_aw_tgt_eff == TGT_ERR);

  assign s0_wvalid = m0_w_to_s0 | m1_w_to_s0;
  assign s0_wdata  = m0_w_to_s0 ? m0_wdata : m1_wdata;
  assign s0_wstrb  = m0_w_to_s0 ? m0_wstrb : m1_wstrb;
  assign s0_wlast  = m0_w_to_s0 ? m0_wlast : m1_wlast;
  assign s1_wvalid = m0_w_to_s1 | m1_w_to_s1;
  assign s1_wdata  = m0_w_to_s1 ? m0_wdata : m1_wdata;
  assign s1_wstrb  = m0_w_to_s1 ? m0_wstrb : m1_wstrb;
  assign s1_wlast  = m0_w_to_s1 ? m0_wlast : m1_wlast;

  // No outstanding AW => the master owns no W stream: hold wready low so a
  // looked-ahead W beat is not "accepted" (and never forwarded to the DECERR
  // responder, which would eat it).
  assign m0_wready = m0_aw_act &
                     ((m0_aw_tgt_eff == TGT_DDR)  ? s0_wready :
                      (m0_aw_tgt_eff == TGT_MMIO) ? s1_wready : 1'b1);
  assign m1_wready = m1_aw_act &
                     ((m1_aw_tgt_eff == TGT_DDR)  ? s0_wready :
                      (m1_aw_tgt_eff == TGT_MMIO) ? s1_wready : 1'b1);

  // ======================================================================
  // 10. Error responders
  // ======================================================================
  wire er0_r_fire = er0_r_busy & m0_rready;
  wire er0_r_last = er0_r_busy & (er0_r_left == 9'd1);
  wire er1_r_fire = er1_r_busy & m1_rready;
  wire er1_r_last = er1_r_busy & (er1_r_left == 9'd1);
  wire er0_b_valid = er0_b_busy & er0_wlast_v;
  wire er1_b_valid = er1_b_busy & er1_wlast_v;

  always @(posedge aclk) begin
    if (!aresetn) begin
      er0_r_busy <= 1'b0; er0_r_left <= 9'd0;
      er1_r_busy <= 1'b0; er1_r_left <= 9'd0;
      er0_b_busy <= 1'b0; er0_wlast_v <= 1'b0;
      er1_b_busy <= 1'b0; er1_wlast_v <= 1'b0;
    end else begin
      // read DECERR streams
      if (m0_ar_err_fire) begin
        er0_r_busy <= 1'b1;
        er0_r_left <= {1'b0, m0_arlen} + 9'd1;
      end else if (er0_r_fire) begin
        er0_r_busy <= ~er0_r_last;
        er0_r_left <= er0_r_left - 9'd1;
      end
      if (m1_ar_err_fire) begin
        er1_r_busy <= 1'b1;
        er1_r_left <= {1'b0, m1_arlen} + 9'd1;
      end else if (er1_r_fire) begin
        er1_r_busy <= ~er1_r_last;
        er1_r_left <= er1_r_left - 9'd1;
      end
      // write DECERR (B after WLAST seen; W beats all consumed)
      if (m0_aw_err_fire) begin
        er0_b_busy  <= 1'b1;
        er0_wlast_v <= 1'b0;
      end else if (er0_b_valid & m0_bready) begin
        er0_b_busy <= 1'b0;
      end
      // WLAST acceptance is counted in the AW-accept cycle too: AXI allows the
      // last W beat to arrive together with the AW (BOOM does exactly this).
      // The old "~aw_err_fire" guard dropped that beat's WLAST and the error B
      // never came back — a CPU store to an unmapped address would hang.
      // Stale WLAST is impossible now that W is gated by aw_act (section 9).
      if (m0_w_to_er & m0_wvalid & m0_wready & m0_wlast)
        er0_wlast_v <= 1'b1;

      if (m1_aw_err_fire) begin
        er1_b_busy  <= 1'b1;
        er1_wlast_v <= 1'b0;
      end else if (er1_b_valid & m1_bready) begin
        er1_b_busy <= 1'b0;
      end
      if (m1_w_to_er & m1_wvalid & m1_wready & m1_wlast)
        er1_wlast_v <= 1'b1;
    end
  end

  // ======================================================================
  // 11. Slave-side response handshakes (steered to grant owner)
  // ======================================================================
  wire s0_r_fire      = s0_rvalid & s0_rready;
  wire s0_r_fire_last = s0_r_fire & s0_rlast;
  wire s1_r_fire      = s1_rvalid & s1_rready;
  wire s1_r_fire_last = s1_r_fire & s1_rlast;
  wire s0_b_fire      = s0_bvalid & s0_bready;
  wire s1_b_fire      = s1_bvalid & s1_bready;

  assign s0_rready = s0_ar_busy ? (s0_ar_g ? m0_rready : m1_rready) : 1'b0;
  assign s1_rready = s1_ar_busy ? (s1_ar_g ? m0_rready : m1_rready) : 1'b0;
  assign s0_bready = s0_aw_busy ? (s0_aw_g ? m0_bready : m1_bready) : 1'b0;
  assign s1_bready = s1_aw_busy ? (s1_aw_g ? m0_bready : m1_bready) : 1'b0;

  // ======================================================================
  // 12. Per-master response muxes (exactly one source active at a time)
  // ======================================================================
  wire m0_r_src0 = s0_rvalid & s0_ar_busy &  s0_ar_g;
  wire m0_r_src1 = s1_rvalid & s1_ar_busy &  s1_ar_g;
  wire m1_r_src0 = s0_rvalid & s0_ar_busy & ~s0_ar_g;
  wire m1_r_src1 = s1_rvalid & s1_ar_busy & ~s1_ar_g;

  assign m0_rvalid = m0_r_src0 | m0_r_src1 | er0_r_busy;
  assign m0_rdata  = m0_r_src0 ? s0_rdata : m0_r_src1 ? s1_rdata : 64'b0;
  assign m0_rresp  = m0_r_src0 ? s0_rresp : m0_r_src1 ? s1_rresp : RESP_DECERR;
  assign m0_rid    = m0_arid_q;                       // master's OWN id (V102)
  assign m0_rlast  = m0_r_src0 ? s0_rlast : m0_r_src1 ? s1_rlast : er0_r_last;

  assign m1_rvalid = m1_r_src0 | m1_r_src1 | er1_r_busy;
  assign m1_rdata  = m1_r_src0 ? s0_rdata : m1_r_src1 ? s1_rdata : 64'b0;
  assign m1_rresp  = m1_r_src0 ? s0_rresp : m1_r_src1 ? s1_rresp : RESP_DECERR;
  assign m1_rid    = m1_arid_q;
  assign m1_rlast  = m1_r_src0 ? s0_rlast : m1_r_src1 ? s1_rlast : er1_r_last;

  wire m0_b_src0 = s0_bvalid & s0_aw_busy &  s0_aw_g;
  wire m0_b_src1 = s1_bvalid & s1_aw_busy &  s1_aw_g;
  wire m1_b_src0 = s0_bvalid & s0_aw_busy & ~s0_aw_g;
  wire m1_b_src1 = s1_bvalid & s1_aw_busy & ~s1_aw_g;

  assign m0_bvalid = m0_b_src0 | m0_b_src1 | er0_b_valid;
  assign m0_bresp  = m0_b_src0 ? s0_bresp : m0_b_src1 ? s1_bresp : RESP_DECERR;
  assign m0_bid    = m0_awid_q;                       // master's OWN id (V102)

  assign m1_bvalid = m1_b_src0 | m1_b_src1 | er1_b_valid;
  assign m1_bresp  = m1_b_src0 ? s0_bresp : m1_b_src1 ? s1_bresp : RESP_DECERR;
  assign m1_bid    = m1_awid_q;

  // master-side completion fires
  wire m0_r_done = m0_rvalid & m0_rready & m0_rlast;
  wire m1_r_done = m1_rvalid & m1_rready & m1_rlast;
  wire m0_b_done = m0_bvalid & m0_bready;
  wire m1_b_done = m1_bvalid & m1_bready;

  // ======================================================================
  // 13. Sequential updates: arbiters, route units, error B clear
  // ======================================================================
  always @(posedge aclk) begin
    if (!aresetn) begin
      s0_ar_g <= 1'b1; s0_ar_busy <= 1'b0;
      s1_ar_g <= 1'b1; s1_ar_busy <= 1'b0;
      s0_aw_g <= 1'b1; s0_aw_busy <= 1'b0;
      s1_aw_g <= 1'b1; s1_aw_busy <= 1'b0;
    end else begin
      if (!s0_ar_busy) begin
        if (m0_ar_ddr_fire)      begin s0_ar_g <= 1'b1; s0_ar_busy <= 1'b1; end
        else if (m1_ar_ddr_fire) begin s0_ar_g <= 1'b0; s0_ar_busy <= 1'b1; end
      end else if (s0_r_fire_last)
        s0_ar_busy <= 1'b0;

      if (!s1_ar_busy) begin
        if (m0_ar_mmio_fire)      begin s1_ar_g <= 1'b1; s1_ar_busy <= 1'b1; end
        else if (m1_ar_mmio_fire) begin s1_ar_g <= 1'b0; s1_ar_busy <= 1'b1; end
      end else if (s1_r_fire_last)
        s1_ar_busy <= 1'b0;

      if (!s0_aw_busy) begin
        if (m0_aw_ddr_fire)      begin s0_aw_g <= 1'b1; s0_aw_busy <= 1'b1; end
        else if (m1_aw_ddr_fire) begin s0_aw_g <= 1'b0; s0_aw_busy <= 1'b1; end
      end else if (s0_b_fire)
        s0_aw_busy <= 1'b0;

      if (!s1_aw_busy) begin
        if (m0_aw_mmio_fire)      begin s1_aw_g <= 1'b1; s1_aw_busy <= 1'b1; end
        else if (m1_aw_mmio_fire) begin s1_aw_g <= 1'b0; s1_aw_busy <= 1'b1; end
      end else if (s1_b_fire)
        s1_aw_busy <= 1'b0;
    end
  end

  always @(posedge aclk) begin
    if (!aresetn) begin
      m0_ar_out <= 1'b0; m0_ar_tgt <= TGT_ERR; m0_arid_q <= {ID_W{1'b0}};
      m1_ar_out <= 1'b0; m1_ar_tgt <= TGT_ERR; m1_arid_q <= {ID_W{1'b0}};
      m0_aw_out <= 1'b0; m0_aw_tgt <= TGT_ERR; m0_awid_q <= {ID_W{1'b0}};
      m1_aw_out <= 1'b0; m1_aw_tgt <= TGT_ERR; m1_awid_q <= {ID_W{1'b0}};
    end else begin
      if (m0_ar_ddr_fire | m0_ar_mmio_fire | m0_ar_err_fire) begin
        m0_ar_out <= 1'b1;
        m0_ar_tgt <= m0_ar_tgt_now;
        m0_arid_q <= m0_arid;
      end else if (m0_r_done)
        m0_ar_out <= 1'b0;

      if (m1_ar_ddr_fire | m1_ar_mmio_fire | m1_ar_err_fire) begin
        m1_ar_out <= 1'b1;
        m1_ar_tgt <= m1_ar_tgt_now;
        m1_arid_q <= m1_arid;
      end else if (m1_r_done)
        m1_ar_out <= 1'b0;

      if (m0_aw_ddr_fire | m0_aw_mmio_fire | m0_aw_err_fire) begin
        m0_aw_out <= 1'b1;
        m0_aw_tgt <= m0_aw_tgt_now;
        m0_awid_q <= m0_awid;
      end else if (m0_b_done)
        m0_aw_out <= 1'b0;

      if (m1_aw_ddr_fire | m1_aw_mmio_fire | m1_aw_err_fire) begin
        m1_aw_out <= 1'b1;
        m1_aw_tgt <= m1_aw_tgt_now;
        m1_awid_q <= m1_awid;
      end else if (m1_b_done)
        m1_aw_out <= 1'b0;

      // W-stream ownership window (see section 9): opens on AW accept,
      // closes on the B handshake, so W is never steered from a stale target.
      // Note the first cycle after AW-accept still belongs to the old window in
      // this register view; the combinational "aw fire implies ownership now"
      // term below covers exactly that beat.
      if (m0_aw_ddr_fire | m0_aw_mmio_fire | m0_aw_err_fire)
        m0_aw_act <= 1'b1;
      else if (m0_b_done)
        m0_aw_act <= 1'b0;

      if (m1_aw_ddr_fire | m1_aw_mmio_fire | m1_aw_err_fire)
        m1_aw_act <= 1'b1;
      else if (m1_b_done)
        m1_aw_act <= 1'b0;
    end
  end

endmodule


// =============================================================================
// 以下 axi4_w64_to_w128 原样嵌入（来源 soc_v2/rtl/axi4_w64_to_w128.v，
// 已由 tb_mcu_v2 / tb_mcu_v2_ddr 验证）。本文件因此自成一体：
// 编译时只加 bus_fabric.v，不要再把这三个模块的源文件另加一遍。
// =============================================================================

// axi4_w64_to_w128.v — AXI4 narrow (64b) master -> wide (128b) slave width converter
// Refactor of the proven V100/V102 logic in mcu_soc rtl/soc_top.v into a proper module.
//   READ  path: each multi-beat burst is served by 16B single-beat sub-reads on the
//               wide bus; every 128b beat is split into two 64b beats (lo then hi).
//               rid echoes the ORIGINAL master id (V102: MC renumbers ids).
//   WRITE path: narrow-beat pass-through (proven shim scheme): awsize kept as issued
//               (<=8B on the 16B bus), wstrb placed on the lane selected by
//               addr[3] ^ beat-parity (V-series shim behavior).

module axi4_w64_to_w128 #(
  parameter IN_ID_W    = 4,
  parameter OUT_ID_W   = 12,
  parameter IN_ADDR_W  = 32,
  parameter OUT_ADDR_W = 40   // s_*addr = {12'b0, m_*addr[27:0]}: assumes 40b wide port
)(
  input                     aclk,
  input                     aresetn,

  // ---- narrow master side (AXI4, 64b data) ----
  input                     m_awvalid,
  input  [IN_ADDR_W-1:0]    m_awaddr,
  input  [7:0]              m_awlen,
  input  [2:0]              m_awsize,
  input  [1:0]              m_awburst,
  input  [3:0]              m_awcache,
  input  [2:0]              m_awprot,
  input  [3:0]              m_awqos,
  input  [1:0]              m_awlock,
  input  [IN_ID_W-1:0]      m_awid,
  output                    m_awready,
  input                     m_wvalid,
  input  [63:0]             m_wdata,
  input  [7:0]              m_wstrb,
  input                     m_wlast,
  output                    m_wready,
  output                    m_bvalid,
  output [1:0]              m_bresp,
  output [IN_ID_W-1:0]      m_bid,
  input                     m_bready,
  input                     m_arvalid,
  input  [IN_ADDR_W-1:0]    m_araddr,
  input  [7:0]              m_arlen,
  input  [2:0]              m_arsize,
  input  [1:0]              m_arburst,
  input  [3:0]              m_arcache,
  input  [2:0]              m_arprot,
  input  [3:0]              m_arqos,
  input  [1:0]              m_arlock,
  input  [IN_ID_W-1:0]      m_arid,
  output                    m_arready,
  output                    m_rvalid,
  output [63:0]             m_rdata,
  output [1:0]              m_rresp,
  output [IN_ID_W-1:0]      m_rid,
  output                    m_rlast,
  input                     m_rready,

  // ---- wide slave side (AXI4, 128b data; reads are issued as single beats) ----
  output                    s_awvalid,
  output [OUT_ADDR_W-1:0]   s_awaddr,
  output [7:0]              s_awlen,
  output [2:0]              s_awsize,
  output [1:0]              s_awburst,
  output [3:0]              s_awcache,
  output [2:0]              s_awprot,
  output [3:0]              s_awqos,
  output [1:0]              s_awlock,
  output [OUT_ID_W-1:0]     s_awid,
  input                     s_awready,
  output                    s_wvalid,
  output [127:0]            s_wdata,
  output [15:0]             s_wstrb,
  output                    s_wlast,
  input                     s_wready,
  input                     s_bvalid,
  input [1:0]               s_bresp,
  input [OUT_ID_W-1:0]      s_bid,
  output                    s_bready,
  output                    s_arvalid,
  output [OUT_ADDR_W-1:0]   s_araddr,
  output [7:0]              s_arlen,       // always 0 (single-beat sub-reads)
  output [2:0]              s_arsize,      // always 4 (full 16B beat)
  output [1:0]              s_arburst,
  output [3:0]              s_arcache,
  output [2:0]              s_arprot,
  output [3:0]              s_arqos,
  output [1:0]              s_arlock,
  output [OUT_ID_W-1:0]     s_arid,
  input                     s_arready,
  input                     s_rvalid,
  input [127:0]             s_rdata,
  input [1:0]               s_rresp,
  input [OUT_ID_W-1:0]      s_rid,
  input                     s_rlast,
  output                    s_rready
);

  // ================= WRITE path (narrow beats, proven shim scheme) =================
  reg aw_par;
  wire w_fire = m_wvalid & m_wready;
  always @(posedge aclk) begin
    if (!aresetn)                   aw_par <= 1'b0;
    else if (m_awvalid & m_awready) aw_par <= 1'b0;
    else if (w_fire)                aw_par <= ~aw_par;
  end
  wire w_upper = m_awaddr[3] ^ aw_par;   // lane select per beat (request addr bit, proven)

  assign s_awvalid = m_awvalid;
  assign s_awaddr  = {12'b0, m_awaddr[27:0]};  // CPU window 0x8xxxxxxx -> 0x0-based MC
  assign s_awlen   = m_awlen;                  // same beat count, narrow beats
  assign s_awsize  = (m_awsize > 3'd3) ? 3'd3 : m_awsize;  // <= 8B on 16B bus
  assign s_awburst = m_awburst;
  assign s_awcache = m_awcache;
  assign s_awprot  = m_awprot;
  assign s_awqos   = m_awqos;
  assign s_awlock  = m_awlock;
  assign s_awid    = {{(OUT_ID_W-IN_ID_W){1'b0}}, m_awid};
  assign m_awready = s_awready;

  assign s_wvalid = m_wvalid;
  assign s_wdata  = w_upper ? {m_wdata, 64'b0} : {64'b0, m_wdata};
  assign s_wstrb  = w_upper ? {m_wstrb, 8'b0}  : {8'b0, m_wstrb};
  assign s_wlast  = m_wlast;
  assign m_wready = s_wready;

  assign s_bready = m_bready;
  assign m_bvalid = s_bvalid;
  assign m_bresp  = s_bresp;
  assign m_bid    = s_bid[IN_ID_W-1:0];

  // ================= READ path (V100 splitter FSM, generalized) =================
  reg         rs_active;    // splitting a multi-beat narrow read
  reg  [8:0]  rs_left;      // CT beats remaining in the whole burst
  reg  [27:0] rs_addr;      // next 16B sub-read offset
  reg         rs_hi;        // 0: low half pending, 1: high half pending
  reg  [1:0]  rs_pb;        // beats this sub-read yields (2 for full 16B, 1 for 8B tail)
  reg  [127:0] rs_data;     // captured wide beat
  reg         rs_data_v;    // wide beat captured, pending output
  reg         rs_ar_v;      // sub-read AR driven, awaiting MC accept
  reg  [IN_ID_W-1:0] rs_arid;

  wire ct_ar_fire = m_arvalid & m_arready;
  wire ct_r_fire  = m_rvalid & m_rready;
  wire mc_ar_fire = s_arvalid & s_arready;
  wire mc_r_fire  = s_rvalid & s_rready & !rs_data_v;

  always @(posedge aclk) begin
    if (!aresetn) begin
      rs_active <= 1'b0; rs_data_v <= 1'b0; rs_ar_v <= 1'b0;
      rs_left <= 9'd0; rs_hi <= 1'b0; rs_pb <= 2'd0; rs_addr <= 28'd0;
    end else begin
      if (ct_ar_fire && !rs_active) begin
        rs_active <= 1'b1;
        rs_left   <= {1'b0, m_arlen} + 9'd1;
        rs_addr   <= m_araddr[27:0];
        rs_hi     <= 1'b0;
        rs_pb     <= (m_arlen >= 8'd1) ? 2'd2 : 2'd1;  // first sub-read beats
        rs_ar_v   <= 1'b1;
        rs_arid   <= m_arid;
        rs_data_v <= 1'b0;
      end
      if (rs_ar_v && mc_ar_fire)
        rs_ar_v <= 1'b0;
      if (mc_r_fire) begin
        rs_data   <= s_rdata;
        rs_data_v <= 1'b1;
      end
      if (ct_r_fire) begin
        rs_left <= rs_left - 9'd1;
        if (!rs_hi && (rs_pb == 2'd2)) begin
          rs_hi <= 1'b1;                       // this sub-read still has high half
        end else begin
          rs_hi     <= 1'b0;
          rs_data_v <= 1'b0;
          if ((rs_left - 9'd1) > 9'd0) begin   // more beats remain in the burst
            rs_addr <= rs_addr + 28'd16;
            rs_pb   <= ((rs_left - 9'd1) >= 9'd2) ? 2'd2 : 2'd1;
            rs_ar_v <= 1'b1;
          end else begin
            rs_active <= 1'b0;
          end
        end
      end
    end
  end

  assign s_arvalid = rs_ar_v;
  assign s_araddr  = {12'b0, rs_addr};
  assign s_arlen   = 8'd0;
  assign s_arsize  = 3'd4;                 // full 16B wide beat
  assign s_arburst = 2'b01;                // INCR
  assign s_arcache = m_arcache;
  assign s_arprot  = m_arprot;
  assign s_arqos   = m_arqos;
  assign s_arlock  = 2'b00;
  assign s_arid    = {{(OUT_ID_W-IN_ID_W){1'b0}}, rs_arid};

  assign s_rready  = rs_active & !rs_data_v;   // elastic buffer ready
  assign m_arready = !rs_active;
  assign m_rvalid  = rs_data_v;
  assign m_rdata   = rs_hi ? rs_data[127:64] : rs_data[63:0];
  assign m_rresp   = s_rresp;
  assign m_rid     = rs_arid;                  // V102: echo master's own id
  assign m_rlast   = rs_data_v & (rs_left == 9'd1) & ((rs_pb == 2'd1) | rs_hi);

endmodule


// =============================================================================
// 以下 axi4_apb_bridge 原样嵌入（来源 soc_v2/rtl/axi4_apb_bridge.v，
// 已由 tb_mcu_v2 / tb_mcu_v2_ddr 验证）。本文件因此自成一体：
// 编译时只加 bus_fabric.v，不要再把这三个模块的源文件另加一遍。
// =============================================================================

// axi4_apb_bridge.v — AXI4 (64b data) slave -> APB3 master (32b data)
// Converts single-beat MMIO traffic. Bursts are not translated: a burst is
// consumed and answered with SLVERR per beat (xbar routes real MMIO here;
// masters in this SoC only issue single-beat MMIO).
//
// APB ownership: wr_apb_own / rd_apb_own are high exactly while the shared
// APB stage carries that path's transfer (set together with psel, cleared when
// the ACCESS phase completes). A path may claim the stage only when the other
// path does not own it; the write has priority when both wait (r_claim also
// holds off while the write is in W_SETUP, so the two can never claim on the
// same edge). penable rises purely on ownership — no cross-path gating, so the
// pulse can never be swallowed (V2 lesson: gating penable on the *other*
// FSM's state could drop a write silently or deadlock both paths).
// W_ACCESS / R_ACCESS complete on (penable && pready) — the end of the real
// ACCESS phase, not just pready (pready is tied 1 here; the FSMs would finish
// before the peripheral ever saw penable).

module axi4_apb_bridge #(
  parameter ADDR_LO_W = 12   // paddr width (4KB per-peripheral window)
)(
  input                 aclk,
  input                 aresetn,

  // ---- AXI4 slave in (from xbar S1) ----
  input                 aw_valid,
  input  [31:0]         aw_addr,
  input  [7:0]          aw_len,
  output                aw_ready,
  input                 w_valid,
  input  [63:0]         w_data,
  input  [7:0]          w_strb,
  input                 w_last,
  output                w_ready,
  output                b_valid,
  output [1:0]          b_resp,
  input                 b_ready,
  input                 ar_valid,
  input  [31:0]         ar_addr,
  input  [7:0]          ar_len,
  output                ar_ready,
  output                r_valid,
  output [63:0]         r_data,
  output [1:0]          r_resp,
  output                r_last,
  input                 r_ready,

  // ---- APB3 master out ----
  output reg            psel,
  output reg            penable,
  output reg            pwrite,
  output reg [ADDR_LO_W-1:0] paddr,
  output reg [31:0]     pwdata,
  output [19:0]         paddr_hi,    // axi addr[31:12]: peripheral-select window
  input [31:0]          prdata,      // peripheral read data (zero-extend narrow IPs)
  input                 pready,     // tie 1'b1 for zero-wait DW_apb_*
  input                 pslverr     // tie 1'b0 when absent
);

  localparam RESP_OKAY   = 2'b00;
  localparam RESP_SLVERR = 2'b10;

  // ---------------- write path FSM ----------------
  localparam W_IDLE = 3'd0, W_WAIT = 3'd1, W_ERRC = 3'd2,
             W_SETUP = 3'd3, W_ACCESS = 3'd4, W_B = 3'd5;
  reg [2:0]  w_st;
  reg [ADDR_LO_W-1:0] waddr_q;
  reg [19:0] whi_q;
  reg [31:0] wdat_q;
  reg [1:0]  wresp_q;
  reg        wr_apb_own;      // APB stage owned by the write path

  // ---------------- read path FSM ----------------
  localparam R_IDLE = 3'd0, R_ERR = 3'd1, R_SETUP = 3'd2, R_ACCESS = 3'd3, R_DATA = 3'd4;
  reg [2:0]  r_st;
  reg [ADDR_LO_W-1:0] raddr_q;
  reg [19:0] rhi_q;
  reg [31:0] rdat_q;
  reg [8:0]  rerr_left;
  reg        rd_apb_own;      // APB stage owned by the read path

  // APB stage claims (used identically by the FSMs and the output stage)
  wire w_claim = (w_st == W_SETUP) && !rd_apb_own;
  wire r_claim = (r_st == R_SETUP) && !wr_apb_own && (w_st != W_SETUP);

  // ---------------- write path ----------------
  assign aw_ready = (w_st == W_IDLE);
  assign b_valid  = (w_st == W_B);
  assign b_resp   = wresp_q;

  always @(posedge aclk) begin
    if (!aresetn) begin
      w_st      <= W_IDLE;
      waddr_q   <= {ADDR_LO_W{1'b0}};
      wdat_q    <= 32'b0;
      wresp_q   <= RESP_OKAY;
      wr_apb_own <= 1'b0;
    end else begin
      case (w_st)
        W_IDLE: if (aw_valid && aw_ready) begin
          waddr_q <= aw_addr[ADDR_LO_W-1:0];
          whi_q   <= aw_addr[31:12];
          w_st    <= (aw_len != 8'd0) ? W_ERRC : W_WAIT;
        end
        W_WAIT: if (w_valid && w_ready) begin
          wdat_q <= w_data[31:0];
          w_st   <= w_last ? W_SETUP : W_ERRC;
        end
        W_ERRC: if (w_valid && w_ready && w_last) begin
          wresp_q <= RESP_SLVERR;
          w_st    <= W_B;
        end
        W_SETUP: if (w_claim) begin
          wr_apb_own <= 1'b1;
          w_st       <= W_ACCESS;
        end
        W_ACCESS: if (penable && pready) begin
          wr_apb_own <= 1'b0;
          wresp_q    <= pslverr ? RESP_SLVERR : RESP_OKAY;
          w_st       <= W_B;
        end
        W_B: if (b_ready)
          w_st <= W_IDLE;
        default: w_st <= W_IDLE;
      endcase
    end
  end

  assign w_ready = (w_st == W_WAIT) | (w_st == W_ERRC);

  // peripheral-select window: valid while psel is asserted
  assign paddr_hi = pwrite ? whi_q : rhi_q;

  // ---------------- read path ----------------
  assign ar_ready = (r_st == R_IDLE);
  assign r_valid  = (r_st == R_DATA) | (r_st == R_ERR);
  assign r_last   = (r_st == R_ERR) ? (rerr_left == 9'd1) : 1'b1;  // single-beat R; R_ERR drives len+1 beats
  assign r_data   = (r_st == R_DATA) ? {32'b0, rdat_q} : 64'b0;
  assign r_resp   = (r_st == R_ERR)  ? RESP_SLVERR : RESP_OKAY;

  always @(posedge aclk) begin
    if (!aresetn) begin
      r_st       <= R_IDLE;
      raddr_q    <= {ADDR_LO_W{1'b0}};
      rdat_q     <= 32'b0;
      rerr_left  <= 9'd0;
      rd_apb_own <= 1'b0;
    end else begin
      case (r_st)
        R_IDLE: if (ar_valid && ar_ready) begin
          raddr_q <= ar_addr[ADDR_LO_W-1:0];
          rhi_q   <= ar_addr[31:12];
          if (ar_len != 8'd0) begin
            rerr_left <= {1'b0, ar_len} + 9'd1;
            r_st      <= R_ERR;
          end else begin
            r_st <= R_SETUP;
          end
        end
        R_ERR: if (r_ready) begin
          rerr_left <= rerr_left - 9'd1;
          if (rerr_left == 9'd1)
            r_st <= R_IDLE;
        end
        R_SETUP: if (r_claim) begin
          rd_apb_own <= 1'b1;
          r_st       <= R_ACCESS;
        end
        R_ACCESS: if (penable && pready) begin
          rd_apb_own <= 1'b0;
          rdat_q     <= prdata;          // end of the ACCESS phase: valid APB read data
          r_st       <= R_DATA;
        end
        R_DATA: if (r_ready)
          r_st <= R_IDLE;
        default: r_st <= R_IDLE;
      endcase
    end
  end

  // ---------------- APB output stage ----------------
  // psel/penable are HELD (no per-cycle defaults): a claim starts the SETUP
  // phase (psel=1, penable=0), penable rises one cycle later, both drop when
  // the ACCESS phase completes. With per-cycle "psel <= 0" defaults psel fell
  // back to 0 before penable rose, so peripherals never saw an access phase
  // and every MMIO read returned 0 (V2 smoke round 3).
  always @(posedge aclk) begin
    if (!aresetn) begin
      psel    <= 1'b0;
      penable <= 1'b0;
      pwrite  <= 1'b0;
      paddr   <= {ADDR_LO_W{1'b0}};
      pwdata  <= 32'b0;
    end else if (w_claim) begin
      psel    <= 1'b1;                  // new transfer: SETUP phase
      penable <= 1'b0;
      pwrite  <= 1'b1;
      paddr   <= waddr_q;
      pwdata  <= wdat_q;
    end else if (r_claim) begin
      psel    <= 1'b1;                  // new transfer: SETUP phase
      penable <= 1'b0;
      pwrite  <= 1'b0;
      paddr   <= raddr_q;
    end else if (psel && !penable && ((wr_apb_own && (w_st == W_ACCESS)) ||
                                      (rd_apb_own && (r_st == R_ACCESS)))) begin
      penable <= 1'b1;                 // SETUP -> ACCESS
    end else if (penable && pready) begin
      penable <= 1'b0;                 // ACCESS done
      psel    <= 1'b0;
    end
  end

endmodule
