# soc_builder — SoC 顶层集成工具

按需求把 IP 库里的模块集成到顶层：IP 是空壳，总线是一个锚点，**连一次自动展开全部信号**。
同一份设计描述（`soc.yaml`）既能用命令行直接出顶层，也能用浏览器里的拖拽画布来编辑。

- **引擎**：Python 3.12（标准库 + PyYAML + pyslang），`validate → build → check`
- **GUI**：本地网页（React + React Flow），`python -m socgen gui` 一条命令打开，只监听 127.0.0.1
- **总线**：AXI3 / AXI4 / AXI4-Lite、AHB / AHB-Lite、APB2 / APB3 / APB4，外加自定义成组接口（寄存器块）

---

## 1. 快速上手

```bash
cd soc_builder

# 命令行：校验、生成、生成后用 pyslang 详细化（要求 0 错误）
python -m socgen validate projects/demo_axi/soc.yaml
python -m socgen build    projects/demo_axi/soc.yaml      # -> out/demo_axi/
python -m socgen check    projects/demo_axi/soc.yaml      # RESULT: ELAB_OK (errors 0, warnings 0)

# GUI：拖拽画布
python -m socgen gui projects/demo_axi/soc.yaml           # 浏览器打开 http://127.0.0.1:8765
python -m socgen gui --port 8800 --no-browser             # 指定端口 / 不自动开浏览器

# 测试
python -m unittest discover -s tests                      # 93 个测试，约 30 秒
```

生成物在 `out/<工程名>/`：

| 文件 | 内容 |
|---|---|
| `rtl/soc_top.v` | 顶层（ANSI 端口、命名连接、中文分段注释、LF 换行） |
| `rtl/modules/*.v`、`rtl/include/*.vh` | 用到的空壳；超大的实例（ddrc_top）单独放 include |
| `flist_shells.f`、`flist_rtl.f` | 文件列表 |
| `sw/addr_map.h` | 给软件用的地址表 |
| `docs/addr_map.md`、`docs/wiring.md` | 地址表；每条连接的逐信号表（含版本差异说明） |
| `reports/conn.csv` | 连线关系的机器可读版本 |

---

## 2. 目录

```
soc_builder/
├─ ip_catalog/                IP 库
│  ├─ protocols.yaml          三族总线 + 版本档 + 自定义成组接口
│  ├─ shells/*.v              空壳：10 个真实 IP + 8 个标明"示例"的空壳
│  └─ ip/*.yaml               每个 IP 一份描述（端口表、接口、引脚去向）
├─ socgen/                    引擎
│  ├─ cli.py                  import | catalog | validate | build | check | gui
│  ├─ vparse.py               Verilog 端口 / 参数解析
│  ├─ catalog.py              协议库、IP 库，接口与版本识别
│  ├─ design.py               设计描述的数据模型和规则检查
│  ├─ plan.py                 成组连接的展开（核心）
│  ├─ emit.py                 生成顶层 / flist / 文档
│  ├─ elab.py                 pyslang 详细化
│  └─ specdoc.py view.py server.py   GUI 后端：带注释读写 YAML、画布数据、本地 HTTP
├─ projects/                  4 个示例工程（各有一份 soc.yaml）
├─ gui/                       前端源码（Vite + React + React Flow）；gui/dist/ 是编译产物
├─ tests/                     单元测试、回归比对、AHB 译码的时序模型
└─ out/                       生成结果
```

运行时只需要 Python。`gui/dist/` 已经编译好；只有改前端源码时才需要 Node（`cd gui && npm install && npm run build`）。

---

## 3. 概念

### 3.1 IP 库：空壳 + 描述

每个 IP 由两部分组成：

- `shells/<name>.v`：空模块，只有端口和参数（真实 RTL 的接口）
- `ip/<name>.yaml`：描述。核心是**显式端口映射**：

```yaml
name: ahb_lite_slave_example
title: AHB-Lite 从设备/定时器（示例）
category: periph
shell: shells/ahb_lite_slave_example.v
ports_fp: 15:9d1f94984da5        # 端口指纹：空壳改了会提示重新导入
params: {ADDR_W: '32'}
interfaces:
- name: ahb                     # 接口名 = 设计描述里写 实例.接口名 的那个名字
  proto: ahb                    # 协议
  profile: ahb_lite             # 版本档
  role: slave                   # master / slave
  clock: hclk                   # 这组信号在哪个时钟域
  sig:                          # 逻辑信号 -> 实际端口名（真实 IP 的写法可以很不标准）
    haddr: haddr
    hreadyout: hreadyout        # 没写的信号（hsplit / hmaster ...）= 这个 IP 没有
    ...
clocks:   [{port: hclk, domain: ddrc_ahb}]
resets:   [{port: hresetn, pol: low, domain: ddrc_ahb}]
interrupts:
- name: irq                     # 多根中断线归并成一个逻辑中断
  sources: [{port: intr, level: high}]
# pins：非总线端口的去向（export 引到顶层 / tie 接常量 / net 经粘合逻辑 / unused）
```

把新的空壳导入 IP 库：

```bash
python -m socgen import path/to/shell.v                       # 自动识别接口和版本
python -m socgen import shell.v --title "..." --category periph
python -m socgen import rtl/top.v --make-shell --rtl ../real/rtl   # 从真实 RTL 的模块头生成空壳
python -m socgen catalog                                      # 列出 IP 库
```

识别不了的位宽先补默认值，再手改 `ip/*.yaml`；空壳变了之后重新 import 会更新端口表。

### 3.2 协议库与版本档

`protocols.yaml` 里一族一条目，带"版本档"（profile）：版本档决定这一版有哪些信号、位宽是多少、缺了接什么。

| 族 | 版本档 | 关键差异 |
|---|---|---|
| AXI | `axi3` / `axi4` / `axi4lite` / `axi5` | AWLEN 4→8 位；AWLOCK 2→1 位；WID 仅 AXI3；REGION 仅 AXI4；Lite 只留 ADDR/VALID/READY/DATA/STRB/RESP |
| AHB | `ahb` / `ahb_lite` / `ahb5` | AHB-Lite 去掉 HMASTER/HMASTLOCK/HSPLIT，HRESP 2→1 位；AHB5 加 HWSTRB 等 |
| APB | `apb2` / `apb3` / `apb4` / `apb5` | APB3 加 PREADY/PSLVERR；APB4 加 PPROT/PSTRB；APB5 加 PWAKEUP |

IP 的接口保存的是**显式映射**，版本档只用来给默认值和差异诊断——所以混合写法的真实 IP（AWLOCK 是 2 位而 AWLEN 是 8 位、端口有 WID 但 AWLEN 只有 4 位）照样能连，只会提示"非标准写法，按实际端口连接"。

> `axi5` / `ahb5` / `apb5` 目前只建了档，库里没有对应 IP，也没进示例；AHB5 的 HRESP 编码没能核对，用之前要先对照手册。

### 3.3 一条成组连接怎么展开

四条规则，对所有族和版本通用：

1. **两端都有** → 连一根线。位宽不同只允许取低位（`lsb_slice`）或补零（`zero_ext`），取低位会丢信息时给警告。
2. **只有驱动端** → 该输出悬空（`open`）。
3. **只有接收端** → 接该信号的**语义默认值**（`tie`），不是一律接 0。
4. **不同族直连** → 报错，必须经过桥 IP。

| 情况 | 处理 | 级别 | 在哪能看到 |
|---|---|---|---|
| AXI4 ↔ AXI4、同版本 | 直连 | — | 所有工程 |
| AXI4 主 → AXI3 从 | AWLEN/ARLEN 8→4 取低位；WID 接 0 | 警告：burst 不得超过 16 拍 | `demo_axi` c3 |
| AXI3 主 → AXI4 从 | AWLEN/ARLEN 4→8 补零；WID 悬空（AXI4 没有） | 提示 | `demo_axi` c2 |
| AXI4 主 → AXI4-Lite 从 | ID/LEN/SIZE/BURST/LOCK/CACHE/QOS/WLAST 悬空；RLAST 接 1 | 警告：只能发单拍、全位宽 | `demo_axi` c4 |
| AXI4-Lite 主 → AXI4 从 | LEN=0、SIZE=位宽、BURST=INCR、WLAST=1；RLAST 悬空 | 提示 | `demo_ahb` c1 |
| AWLOCK 1 位对 2 位（混合写法的 IP） | 1 → 2 补零 | — | `u_chiptop → u_xbar.m0` |
| 64 → 128 位 | 用位宽转换 IP（`axi4_w64_to_w128`） | — | `soc_v2_repro` |
| APB3 主 → APB2 从 | PREADY=1、PSLVERR=0 | 提示 | `demo_apb_rb` c6 |
| APB3 主 → APB4 从 | PPROT=0、PSTRB=全 1 | 提示 | `demo_apb_rb` c3 |
| APB4 主 → APB2 从 | PREADY=1、PSLVERR=0；PPROT/PSTRB 悬空 | 提示 | `demo_ahb` c7 |
| APB 窄位宽从口（8 位地址 / 数据） | PADDR/PWDATA 取低位，PRDATA 补零 | 提示 | `demo_apb_rb` c5 |
| AHB-Lite 主 → AHB 从 | HMASTER/HMASTLOCK 接 0；HSPLIT 悬空；HRESP 2→1 取低位 | 警告：从设备不能回 RETRY/SPLIT | `demo_ahb` c4 |
| AHB 主 → AHB-Lite 从 | HSPLIT 接 0；HRESP 1→2 补零 | 提示 | `demo_ahb` c6 |
| AXI → APB、AXI → AHB、AHB → APB | 经桥 IP | — | `axi4_apb_bridge` / `axi4_ahb_bridge` / `ahb_apb_bridge` |
| 寄存器块 ↔ IP（自定义成组接口） | 和总线一样：一个锚点、连一次 | — | `demo_apb_rb` c7 |
| 跨族直连 | **错误**："AXI 不能直接连 APB，中间需要一个桥 IP" | 错误 | `tests/test_expand.py` |
| AXI 一主多从 | **错误**：扇出需要互连 IP | 错误 | 同上 |

具体某条连接每一根信号是怎么处理的，见生成结果里的 `docs/wiring.md`，或 GUI 里点这条连线的逐信号表。

### 3.4 点对点与共享总线

- **AXI**：点对点，一主一从；扇出必须经过互连 IP。互连主口上的 `window` 写进互连的参数（上游译码）。
- **APB / AHB**：一主多从，引擎生成译码逻辑。
  - APB：每个从设备一根片选 `psel = psel_bus & (paddr_hi == 基地址)`，PRDATA / PREADY / PSLVERR 选择后回主端。
  - AHB：`HSELx = HREADY & 地址命中`；选择信号**寄存一拍**（地址拍和数据拍错开）；`HREADY = 各被选从设备的 HREADYOUT 相与`；HRDATA / HRESP 按数据拍选择。
  - 每条从连接一个 `base`（和 `size`）；不写就自动分配，主口上只有一个从设备时整个地址空间都给它。

### 3.5 时钟、复位、中断、寄存器块

- **时钟 / 复位**：时钟域由提供时钟的 IP 给出（示例里是 `soc_crg`）；每个时钟端口绑定一个域，复位自动配对，极性不符自动取反。`sync_groups` 里列出的域同频同相，它们之间的连接不算跨时钟域；跨组的连接给 `CONN_CDC` 警告，确认有意的写 `async: true`。
- **中断**：IP 的多根中断线归并成一个逻辑中断；在设计描述的 `irqs:` 里写到哪个顶层引脚，不写就自动引到顶层并自动命名。
- **寄存器块（RB）**：做成"自定义成组接口"——`protocols.yaml` 的 `user:` 段声明一张信号表，寄存器块和 IP 各自映射端口，连接方式和总线相同。库里带一对示例（`apb_rb_example` ↔ `rb_ip_example`，标明示例）。按命名习惯自动识别 RB 接口已记为待办（第 7 节）。
- **外部引脚组（external）**：顶层上的一组引脚合起来充当一个主口或从口，不需要额外的 IP。引脚名 = 前缀 + 信号名。

---

## 4. 设计描述 soc.yaml

```yaml
project: demo_ahb                  # 工程名 = 输出目录名
top: soc_top                       # 顶层模块名
title: AHB-Lite / 完整 AHB / AHB→APB demo

sync_groups:                       # 同步组：组内的时钟域同频同相
  - [core, bus, ddrc, ddrc_ahb, apb]

instances:
  - {ip: soc_crg, name: u_crg}
  - {ip: axi4_ahb_bridge, name: u_axi2ahb, params: {ADDR_W: 32}}   # params 不写 = 空壳的默认值
  - {ip: ddrc_top, name: u_ddrc_top, unused: [port_1]}              # 不用的接口：输入接无效值，输出悬空
  - {ip: apb_uart_lite, name: u_uart, pins: {uart_txd: uart_1_txd}} # 引到顶层的引脚别名
  # clocks: {端口: 时钟域}   指定时钟域；不写按 IP 描述里的默认域
  # expose: [接口名]         把这个接口原样引到顶层引脚

external:                          # 外部引脚组
  - name: ahbm                     # 用这个名字在连接里引用
    proto: axi                     # axi / ahb / apb / user:xxx
    profile: ahb                   # 版本档
    role: master                   # master：信号从引脚进顶层；slave：顶层送出去
    clock: ddrc_ahb
    params: {ADDR_W: 32, DATA_W: 32}
    naming: {prefix: ahbm_}        # 引脚名 = 前缀 + 信号名
    only: [haddr, htrans, hwrite]  # 只引出这些信号；不写 = 这个版本档的全部信号
    # pins: {信号: 引脚名}   个别信号改引脚名
    # ties: {信号: 常量}     对端没有这个信号时接的值

connections:                       # 一条 = 一组成组连接
  - {m: lit1, s: u_axi2ahb.s}                                   # 主口 -> 从口
  - {m: u_axi2ahb.m, s: u_timer0.ahb, base: 0x20100000, size: 0x10000}   # 共享总线上的地址窗口
  - {m: u_xbar.s0, s: u_mem.s, window: {base: 0x80000000, size: 0x10000000}}  # 互连主口上的上游译码
  - {m: u_a.p, s: u_b.p, async: true}                           # 跨时钟域是有意的
  - {m: u_a.p, s: u_b.p, ties: {hsplit: 16'b0}}                 # 覆盖默认值
  # name: 标签（不写是 c1、c2 …）；note: 备注

irqs:
  - {src: u_rb.irq, pin: rb_irq}   # 不写 pin = 自动命名
```

**注释会保留**：用 GUI 改完再保存，文件开头的说明和每一项的注释都还在（注释跟着"内容"走，一项挪了位置注释照样跟着）。手写文件第一次经 GUI 保存时，对齐用的空格会被规范掉，`0x10000` 会写成 `0x00010000`。

---

## 5. GUI

```bash
python -m socgen gui [soc.yaml] [--port 8765] [--no-browser] [--catalog DIR]
```

界面布局参考 Vivado IDE：

- **菜单栏**（文件 / 工程 / 视图 / 帮助）和**图标工具条**（打开、保存、新建、撤销 ｜ 校验、生成、检查 ｜ 自动布局、编辑 YAML；右边是 `soc.yaml` 路径框、示例工程下拉、当前状态、浅色 / 深色主题切换）。工具条按钮只有图标，说明在悬停提示里。
- **左上：流程导航**。工程管理（打开 / 保存 / 新建 / 编辑 YAML）、集成（校验、自动布局、适应窗口）、生成（生成、打开生成结果、检查）。能运行的项前面是绿色 ▶，运行完在下面显示结果（"通过 · 2 个警告" / "完成 · 8 个文件" / "ELAB_OK · 0 错误 0 警告"）；设计改了之后，生成 / 检查的结果会标成"已改动"。
- **左下：IP 库**（树，按类别分组；搜索框输入即展开匹配项）。拖进画布或双击添加；底部"添加外部引脚组…"（选协议 / 版本档 / 主从）。
- **中：画布**（页签栏显示工程名和顶层名，有未保存的修改时带黄色圆点；右侧是校验 / 自动布局 / 适应窗口 / 缩放）。节点左进右出，每个接口是一个引脚，按族着色（AXI 蓝、AHB 橙、APB 绿、自定义紫），带版本标签（`AXI4-S` / `AHB-Lite-M` / `APB2-S`）；模块头部是实例名 + IP 标题，左侧色条是类别；没连的接口是虚线框，标成"不用 / 引到顶层"的划掉变灰。
  - **外部引脚组**（和顶层打交道的信号）不画成方块，是一支箭头形的端口标签：尖头指着信号的流向，颜色跟协议族走，上面写名字、版本（`AXI4-M`）和引脚数。
  - **连线**：从主口引脚拖到从口引脚 = 整组连接。拖动时只有同族、角色互补、没被占用的引脚会高亮吸附；APB / AHB 主口可以连多个从设备，地址自动分配。
  - **多选连接**：先点选若干个从口（APB / AHB），再点一下主口，一次全连上；Esc 取消点选。
  - **跨族**：拖不过去，提示"…中间需要一个桥 IP"。
  - **标签**：连线上写协议、版本差异（`AXI4 → AXI3 ⚠`）、地址或窗口；有警告是黄色，有错误是红色虚线并画成 ✕。
- **右：大纲 / 属性 / 地址表**（三个页签）。
  - **大纲**：端口、实例（展开看接口和连接状态）、连接三组树；点一行就定位到画布上对应的节点或连线（右侧停在大纲页，方便连着点）。
  - **属性**：在画布上选中对象时自动切过来。没选中是工程设置（同步组、中断）；选中实例是名字、参数、时钟域、每个接口待连接 / 不用 / 引到顶层、引脚别名；选中连线是这条连接（基地址、地址窗口、跨时钟域、默认值）和**逐信号差异表**。
  - **地址表**：共享总线（APB / AHB）上每个从设备一行（从设备、总线、基地址、大小）；点一行选中那条连接。
- **下：控制台**（页签：诊断 / 生成结果 / 顶层引脚 / 命令行）。
  - **诊断**：点一条定位到画布上的节点或连线；右边可以按级别筛选和搜关键字。
  - **生成结果**：输出的文件列表（点开看内容）和详细化输出。
  - **顶层引脚**：顶层引脚表（名称、方向、位宽），可搜索。
  - **命令行**（像 Vivado 的 Tcl Console）：上面是回显，下面输入命令，↑↓ 翻历史。可用：`validate` / `build` / `check`（或中文 校验 / 生成 / 检查）、`layout` 自动布局、`fit` 适应窗口、`open <路径>`、`save`、`new`、`undo`、`theme dark|light`、`clear`、`diag` / `out` / `pins`、`help`。从菜单或按钮做的操作也会记一条等价的命令行。
- **底部状态栏**：当前文件路径（未保存时标出）、错误 / 警告数、控制台收起时的"展开控制台"。
- **快捷键**：Ctrl+O 聚焦路径框、Ctrl+S 保存、Ctrl+Z 撤销、Delete 删除选中的节点或连线、Ctrl+滚动缩放画布。
- **主题**：浅色是 Vivado 那种灰白工具风，深色整套跟着变；切换按钮在工具条最右边，选择记在浏览器里，下次打开还是这个主题。

设计描述是唯一的"真相"：画布上的每个动作都是改 `soc.yaml` 的数据，再交给后端校验；GUI 生成和命令行生成是同一套引擎，结果逐字节一致。后端只监听 127.0.0.1，写操作要求带自定义请求头。

---

## 6. 示例工程与验证

| 工程 | 内容 |
|---|---|
| `soc_v2_repro` | 复现现有的交付版顶层（`soc_v2/deliver/soc_top_v2.v`），作回归基准 |
| `demo_axi` | AXI3 / AXI4 / AXI4-Lite 的版本组合：外部 AXI3 主口、AXI4 → AXI3、AXI4 → AXI4-Lite |
| `demo_ahb` | AHB-Lite 多从译码、AHB-Lite ↔ AHB、AHB → APB 桥、完整 AHB 主口 |
| `demo_apb_rb` | APB2 / APB3 / APB4 组合、窄位宽从口、寄存器块成组接口 |
| `demo_fabric` | **总线/桥合并成一个大模块**（`bus_fabric`）：顶层里是一个实例、4 个接口锚点 |

五个工程 `check` 都是 **0 错误 0 警告**。

- **单元测试**（`tests/`，93 个）：解析器；接口与版本识别；上表每对版本的展开结果；跨族直连、AXI 扇出、跨时钟域、地址重叠等负例；AHB 译码的时序模型；GUI 后端；回归。
- **回归**：`soc_v2_repro` 生成的顶层与交付版做结构比对（`tests/compare_top.py`）：1643 个实例端口、149 个顶层引脚（名字、方向、位宽）**完全一致，0 差异**。交付包修订 2（2026-12-11）之前有 8 处差异——交付版把互连 S1 的 `awlen`/`arlen` 空着、APB 桥的 `aw_len`/`ar_len` 接在没有驱动的线上，位宽转换器的 `m_bid`/`m_rid` 和互连 S0 的 `bid`/`rid` 两端都空着；交付版已按这里生成的接法修正（第 8 节）。
- **AHB 译码时序**：`tests/test_ahb.py` 里有一个生成的粘合逻辑的小仿真器，对 80 次随机背靠背读（等待拍数 0/2/1/3、未映射地址、两条总线同时跑）核对读数据和周期数，并自检"如果用组合选择会出错"。**没有跑真实的 Verilog 仿真器**（主机上没有，要跑得用 VM；已确定暂不做）。

---

## 7. 已知限制 / 后续可加

- 互连、位宽转换、协议桥都按库里的现成 IP 用，不自动生成、不自动插入。
- AXI4-Stream / ACE / CHI、由寄存器表生成 RB、IP-XACT 导出、VM 上一键编译仿真、交付包打包：未做。
- 画布在很密的时候连线标签可能压到节点上，拖动节点或放大即可。
- GUI 的地址只存在 `soc.yaml` 里，节点在画布上的位置不保存。

**待办（已定，未做）**

- **RB 接口自动识别**：寄存器块现在走"自定义成组接口"，端口映射写在 `ip/*.yaml` 里。要做到 `import` 一个寄存器块的空壳时，按端口命名习惯自动认出它的成组接口、不用手写映射。做之前需要你们 RB 的命名规则。

## 8. 对照交付包时发现的问题（`soc_v2/deliver`，已在修订 2 修掉）

对照交付版顶层逐线核对时发现三处，2026-12-11 已修并重新打包（交付包 README 第 7 节有修订记录）：

1. `modules/axi4_apb_bridge.v` 里 `paddr`、`pwdata` 被声明成 1 位，真实 RTL 是 `[ADDR_LO_W-1:0]`（默认 12 位）、`[31:0]`。原因是空壳生成脚本解析 `output reg [W]` 时丢了范围。脚本已修，空壳重新生成。
2. 顶层把 xbar 的 S1 `awlen`/`arlen` 空着，而 APB 桥的 `aw_len`/`ar_len` 接在没有驱动的线上（桥用它们判断是不是 burst，输入为 X 会让写通路状态机进入 X 态）；位宽转换器的 `m_bid`/`m_rid` 和 xbar S0 的 `bid`/`rid` 两端都空着。已按开发版顶层（仿真用的那份）接好，共 8 处。
3. 三个 `sysc2ddrphy_phy_dx_{ctlclk,ddrclk,rdclk}_gen` 输入悬空。它们是 PHY 的字节道时钟门控请求（PHY 内部和低功耗门控、CGCR 使能"或"在一起，为 1 时停时钟），已接 `9'b0`，和 `ac_*` 三根一致；IP 库里 `ddrc_top` 的描述同步改了。ddrc 的 `scan_do*` 接 `tie_gnd_0` 不是问题：这几个脚在控制器里声明为输出但没有驱动，接 tie 网和空着等价。

修完后 `soc_v2_repro` 与交付版 0 差异。修订后的交付包只跑了 pyslang（顶层 + 空壳、顶层对着总线 / 桥 / 外设的真实实现，都是 0 错误 0 警告），**没有重跑 VCS 编译**（需要 VM）。
