# soc_builder 变更说明（相对原始 git 提交 `4a1d1a2`）

> 对比基准：仓库初始提交 `4a1d1a2 soc_builder 初版入库：SoC 顶层集成工具（引擎 + 本地 GUI）`
> 对比时间：2026-12-18　工作目录：`/Coze/Drive/MCU专家/soc_builder`
> 统计：改动 16 个文件（+1276 / −104 行），新增 28 个文件（源码 / 文档约 2.8k 行，另含 2 个前端构建产物 + 8 张截图），新增 `docs/`、`projects/demo_views/`

---

## 1 一句话总结

原始版只有「总线视图」：soc.yaml → 顶层 / flist / 地址表 + 画布拖总线。
这次加的是**六个信号视图**（时钟复位 CRG、RB_CTL、DFT、CPU 中断、维测、IO）和它们背后的数据模型、连线引擎、画布、文档；
顺带把 demo 工程 `demo_views` 做成真实 IP 搭的 MCU 顶层，并加了一个「输入件模板」生成器。

---

## 2 按模块的改动

### 2.1 数据模型 `socgen/design.py`（+181）

- soc.yaml 新增 6 个顶层段并做校验：
  `rb_groups`（寄存器块分组）、`rb_conns`（RB 信号连线）、`dft_conns`（DFT 信号连线）、`dbg`（维测引出）、`io`（IO PAD）、`io_module` / `io_instance`（伪 IO 模块名，默认 `soc_io` / `u_io`）。
- 实例级新增 `unused`（整口不用的端口）与时钟/复位的 `top:引脚名` 绑定（时钟复位直连顶层、不走 CRG）。
- 新数据结构：`SigLink`（信号连线，section = rb / dft，可带 group / note / auto）、`DbgWire`、`IoPad`；顶层引脚 `top_pin()` 解析 `top:` 前缀。
- 新增诊断码：`SPEC_RB` / `SPEC_DFT` / `SPEC_DBG` / `SPEC_IO` / `SPEC_SIG` / `SPEC_CLK_TOP` 等（连线两端必须是合法 `inst.port` 或 `top:pin`，同一端口不能重复连，pad 名不能重复…）。

### 2.2 展开引擎 `socgen/plan.py`（+240）

- 新增 `_view_links()`：把 `rb_conns` / `dft_conns` 展开成成对信号链接 `plan.siglinks`，同名端口自动连（`auto=True`）、显式写优先；
  归属哪个视图由端口 disposition 决定（`signal` → RB / DFT）。
- 新增 `_dbg_links()`：维测四种情况——已导出同名引脚复用、已连成网络扇出、新开顶层引脚、名字冲突报错。
- 新增 `_io_links()`：IO PAD 走伪 `soc_io` 模块（`u_io`），PAD 变成顶层引脚，原端口不再直接进顶层。
- `_ext_pins` / `_complete` / `_final_pins` 扩展：信号视图的顶层引脚（DFT 时钟、维测、PAD）统一进 `plan.pins`。
- 新增 `plan.dbgrows` / `plan.iorows` / `plan.siglinks` / `plan.rb_groups` 等字段供视图和 emit 使用。

### 2.3 视图数据 `socgen/view.py`（新增，577 行）

- 六个视图的 payload 生成器：`crg_view` / `sig_view(section)` / `irq_view` / `dbg_view` / `io_view`，统一结构
  `{title, note, nodes[{id,title,sub,kind,rows,x,y}], edges[{id,from,to,label,level}]}`。
- 布局：`_step()` / `_split()`（一列太高按数量均分折列）/ `_layout()`（箭头列 x+104，列间距 470）。
- 顶层引脚渲染成箭头节点 `_pin_node`（`kind="pin"`）。
- **CRG 时钟复位成组**：`_clk_rst_pairs()` 把同域时钟与复位一对一配成一行（`pclk / presetn`，row 带 `ports: [...]`）；
  没复位的时钟（`osc_clk`）单列并注明「无复位」；进 CRG 的顶层引脚也成组（`clk_ref / por_n`）；
  只绑一半 / 域不一致的行标 `warn`。

### 2.4 顶层生成 `socgen/emit.py`（+73）

- 伪 IO 模块 `soc_io` 的生成（`pseudo_module_text` / `pseudo_text`）：PAD 端口 + 双向三态；flist 带上。
- 新增顶层引脚（DFT / 维测 / PAD）与 `unused` 端口的处理；wiring.md 等文档同步。

### 2.5 IP 库 `socgen/catalog.py`（+8）与 6 个新空壳

- IP yaml 新增字段 `signals`：逐根连的信号端口（不进总线、默认不导出），disposition 记 `signal`。
- 新增 6 个空壳 IP（yaml + shells/*.v）：

| IP | 用途 |
|---|---|
| `rb_ctl` | 系统控制寄存器块（APB 从口 + cfg/sts 信号，真实外设规模） |
| `glue_sys` | 系统粘合逻辑（同名自动连的接收端、时钟复位直连顶层） |
| `dft_ctrl` | DFT 控制器（`dft_` 开头扫描 / 测试信号） |
| `rb_demo` / `glue_demo` / `dft_dummy` | 示例空壳（小规模，给别的 demo 工程和测试用） |

### 2.6 新增演示工程 `projects/demo_views/soc.yaml`（109 行）

- 真实 IP 搭的 MCU 顶层：BOOM `ChipTop`（真实 AXI4 / 串口 / JTAG 端口）+ `ddrc_top` + 互连 / 位宽转换 / APB 桥 + `DW_apb_ssi` / `DW_apb_i2c` / `apb_uart_lite` / `apb_gpio_lite` + `soc_crg` + `rb_ctl` / `glue_sys` / `dft_ctrl`。
- 覆盖：进 CRG 的顶层时钟、CRG 直出到顶层的时钟、顶层直连时钟（`u_glue`、`u_ddrc_top.osc_clk`）、扫描链、维测（BOOM 真实端口）、IO（UART/SPI/I2C 经 `soc_io`）。
- `check` 结果：0 错误 + 2 条已知 `CONN_NARROW`（`awlen`/`arlen` 8→4 位，真实设计也是截位）。

### 2.7 前端 `gui/src`（+288 行）+ 重新构建的 `gui/dist`

- 新增 `SigView.tsx`：信号卡片 `SigCard` + 箭头形顶层引脚节点 `PinCard`（Handle id `t|rowId` / `s|rowId`）。
- 新增 `SigInspector.tsx`：右侧面板按视图切换——CRG 成对绑定（`.bind-pair`，一对 clk/rst 两个下拉并排，可改「顶层引脚」）、RB/DFT 连线列表 + 分组编辑、中断号/CPU、维测/IO 引脚条目。
- `App.tsx`：视图 tab（总线 / 时钟复位 / RB_CTL / DFT / CPU 中断 / 维测 / IO）、`sigLink()` 拖线落点判定（hub 源 → 整行绑域；pin 源 → 按名字猜 clk/rst 只绑对应端口）、视图切换时调 `/api/view`。
- `util.ts`：`rowPorts()` / `bindRow()`（整行成组绑定）/ `setBind()`（单端口）/ `sameIds()` / `connIndex()` 等。
- `types.ts`：`SigRow.ports`、`ViewNode`、`ViewEdge` 等类型。
- `styles.css`：信号卡片、引脚箭头（clip-path）、分组标签、`.bind-pair` 等样式；卡片宽 236→252，成对名字不折行。
- `gui/dist`：重建（`index-ChoxA4tf.js` / `index-n73-B3BN.css`），旧 hash 资源删除。

### 2.8 CLI / YAML 文档

- `socgen/cli.py`：新增 `template` 子命令（见 2.10）。
- `socgen/specdoc.py`：YAML 编辑器认识新段 `rb_groups / rb_conns / dft_conns / dbg / io / io_module / io_instance`，固定输出顺序。
- `socgen/server.py` 未改（视图走通用 `/api/view`）。

### 2.9 测试

- 新增 `tests/test_views.py`（380 行，35 个用例）：demo_views 0 错误 / 段解析 / 真实 IP 实例 / 中断号 / 同名自动连 / 显式优先 / 顶层绑定时钟复位 / CRG 直出时钟 / 维测复用导出引脚 / 伪 IO 模块 / 视图 payload（含 CRG 成组断言）/ 输入件模板。
- `tests/test_regress.py`：`demo_views` 加入回归列表。
- 全量：**128 个测试（3 skip）全过**（原来 93 个，+35）。

### 2.10 输入件模板 `socgen/template.py`（新增 252 行）+ `docs/输入件模板.md`

- `python3 -m socgen.cli template <soc.yaml> [-o 路径]`：生成「所有 IP + 芯片顶层」的填空表。
  - 第 0 节：分类词表 / 时钟复位成组约定 / 6 种连线写法 / 提示词示例；
  - 第 1 节：顶层引脚按类归堆（时钟 / 复位 / DFT / 维测 / IO PAD / 外部接口 / 普通导出）+ 全表；
  - 第 2 节：IP 库 25 个 IP 的端口表（接口整组、clk/rst 成对、中断、引脚导出、tie/open、总线导出、signals），大端口按前缀压成 `DDR_DQ[0..71]`；
  - 每表最后两列「要填：分类」「要填：连到哪」留空。

### 2.11 文档与截图

- `README.md`（+64 行）：命令、目录、六视图说明、CRG 成组、输入件模板、demo_views 描述、测试数 128。
- `docs/输入件模板.md`：模板产物（701 行）。
- `docs/screenshots_demo_views/`：7 个视图 + CRG 放大截图（bus / crg / crg_zoom / rb / dft / irq / dbg / io）。
- 需求文档（在上一级目录）：`/Coze/Drive/MCU专家/soc_builder_多视图需求分析_20261217.md`。

---

## 3 文件清单

### 修改（16）
```
README.md
gui/dist/index.html
gui/src/App.tsx
gui/src/styles.css
gui/src/types.ts
gui/src/util.ts
socgen/catalog.py
socgen/cli.py
socgen/design.py
socgen/emit.py
socgen/plan.py
socgen/specdoc.py
socgen/view.py
tests/test_regress.py
gui/dist/assets/index-CwM5vx63.js   (删除，旧构建)
gui/dist/assets/index-qWpwpjjf.css  (删除，旧构建)
```

### 新增（28）
```
socgen/view.py                 socgen/template.py
gui/src/SigView.tsx            gui/src/SigInspector.tsx
gui/dist/assets/index-ChoxA4tf.js
gui/dist/assets/index-n73-B3BN.css
ip_catalog/ip/{rb_ctl,glue_sys,dft_ctrl,rb_demo,glue_demo,dft_dummy}.yaml
ip_catalog/shells/{rb_ctl,glue_sys,dft_ctrl,rb_demo,glue_demo,dft_dummy}.v
projects/demo_views/soc.yaml
tests/test_views.py
docs/输入件模板.md
docs/screenshots_demo_views/*.png（8 张）
```

---

## 4 怎么复现

```bash
cd soc_builder
python -m unittest discover -s tests                       # 128 tests, OK (skipped=3)
python -m socgen check projects/demo_views/soc.yaml        # CHECK_OK（2 条 CONN_NARROW 警告）
python -m socgen gui   projects/demo_views/soc.yaml        # 打开七视图
python -m socgen template projects/demo_views/soc.yaml     # 重新生成 docs/输入件模板.md
```

---

## 5 验收修订（2026-12-18，合入主仓库时）

上面 1–4 节是交付当时的记录，原样保留。交付包在主仓库上验收时（主仓库此时已有一版 Vivado 风格的界面改版，提交 `b1d41da`），修掉了下面这些问题，合入后的状态以 `README.md` 为准。

**验收结果**：原有 5 个工程生成结果逐字节不变（只有 3 个 `docs/wiring.md` 末尾多一节"中断"，纯插入）；6 个工程 `check` 全部 CHECK_OK、详细化 0 错误 0 警告；测试 128 → **153 个**全过。

**后端（展开引擎 / 视图 / 生成）**

| 问题 | 改法 |
|---|---|
| 已引到顶层引脚的输出不能再扇出（`conn` 里记的是引脚名，被当成"已接到别处"） | `_link` 区分"网络 / 引脚"和"接常量 / 悬空"：前两者可扇出，后两者报 `SIG_CONFLICT` |
| soc.yaml 里两端写反（`from` 是接收端）时，视图把顶层引脚画成反的，文档 / `conn.csv` 也按书写顺序输出 | 新增 `plan.sig_ends()`：按端口方向判定驱动端 / 接收端，视图、`wiring.md`、`conn.csv` 统一成"驱动 → 接收" |
| 信号级连接不查跨时钟域 | 实例 ↔ 实例的信号线按两端时钟域报 `SIG_CDC`（时钟直接来自顶层引脚的实例不参与判断） |
| 寄存器块的双向端口、两个同类 hub 之间也会被"同名自动连" | 自动连只认"一个输出对一个输入"，且 peer 不限类别但排除同类 hub |
| 时钟直接绑顶层引脚的实例被报 `DOM_UNKNOWN` | 实例时钟全部绑在顶层引脚时不再要求有域 |
| `rb_groups` 不校验（组名重复、信号名不存在都没提示） | 报 `RB_GROUP` |
| 两路 UART 的 `txd` 在伪 IO 模块里撞名 | IO 模块 core 侧端口名改成"实例名_端口名" |
| `io_module` 和已有模块重名会覆盖别人的文件 | 设计阶段报错，提示换模块名 |
| 同一个端口写两条维测 / 两条 IO | 报 `SPEC_DBG` / `SPEC_IO` |
| 维测挂在输入端口上，生成顶层输入引脚却没有任何提示 | 报 `DBG_DIR` 警告 |
| 空的 `soc_io`（`io:` 为空）生成的模块悬空 | 改成两头接通：单向 `assign`、双向 `tran`（原来写的 `tran a, b;` 不是合法 Verilog，详细化会报错，已改为 `tran (a, b);` 并加了详细化测试） |
| `conn.csv` 只有总线连接 | 追加 RB / DFT / 维测 / IO 行 |
| 视图里行的方向用 `input/output`，前端按 `in/out` 判断，拖线对不上 | payload 统一成 `in/out/inout` |
| "添加"表单里画布上没出现的端口加不了 | 三个视图的 payload 带 `cand`（可接的输出 / 输入端口） |

**文档**：输入件模板里的命令改成 `python -m socgen template`（原文写的 `python3 -m socgen.cli template` 跑不了）；模板里原来嵌的是 IP 库的本机绝对路径，改成相对仓库的 `ip_catalog`（加了测试，防止把本机路径写进要发出去的文档）；模板已重新生成。

**前端**：移植到 Vivado 风格布局（菜单栏 / 流程导航 / IP 库 / 画布 / 属性 / 控制台）。和 2.7 节描述的差别：

- 视图切换不在画布上方的 tab 条，在页签栏（`demo_views` 那一行）的右边；信号视图里右侧只有"属性"一个页签。
- 每个信号画布自带一层 React Flow 状态：原来新挂上来的画布第一帧会读到上一个画布的连线（切视图后残留"幽灵"连线）。
- 时钟复位：从时钟域那一行拖到 IP 的任意一行都能整对绑（原来只有从域行拖才行）；右侧下拉选域名时 `clk / rst` 一起绑（原来只绑了一根）。
- RB_CTL / DFT：拖线落点按 `in/out` 判断（原来到处都拖不上去）；同名自动连的线画成虚线，显式的能删、自动的删不掉。
- Delete 只删当前视图里的东西（原来在信号视图按 Delete 会删掉看不见的总线节点）；删实例时同时清掉指向它的 `cpu`。
- 添加连线 / 维测 / IO 的表单用下拉选端口（只列还能接的），引脚名要填合法标识符才能提交。
- 新类别 `dft` / `glue` 有颜色和名字。

**截图**：`docs/screenshots_demo_views/` 的 8 张按新布局重拍（路径栏只显示相对路径）。

**现在怎么复现**

```bash
cd soc_builder
python -m unittest discover -s tests                       # 153 tests, OK (skipped=3)
python -m socgen check projects/demo_views/soc.yaml        # CHECK_OK（详细化 0 错误 0 警告；校验阶段 2 条 CONN_NARROW）
python -m socgen gui projects/demo_views/soc.yaml          # 页签栏右边切 7 个视图
python -m socgen template projects/demo_views/soc.yaml     # 重新生成 docs/输入件模板.md
```
