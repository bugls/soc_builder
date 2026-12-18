"""plan.py — 把设计描述展开成顶层网表。

"一条成组连接"在这里展开成逐信号的连线。规则对所有族和版本通用：
  1. 两端都有        -> 连一根线；位宽不同只允许低位切片 / 零扩展
  2. 只有驱动端      -> 该输出悬空
  3. 只有接收端      -> 接这个信号的语义默认值（WLAST=1、PSTRB=全 1 ...）
  4. 不同族          -> 报错，必须经过桥 IP

点对点（AXI、自定义成组接口）一主一从；共享总线（APB、AHB）一主多从，由这里生成
片选译码和读数据 / 响应选择逻辑。结果是一个 Plan：
  conn   每个实例端口接什么（表达式；"" = 悬空）
  wires  需要在顶层声明的网络
  pins   顶层引脚
  glue   引擎生成的逻辑（译码、选择、中断归并）和粘合逻辑模板展开后的语句
  rows   逐信号连接表（文档用）
  addr   地址表
"""
import re
from dataclasses import dataclass, field

from . import vparse
from .design import VERILOG_KEYWORDS, hexu, is_ident
from .diag import Diags

BIG_INSTANCE = 200          # 端口数超过它的实例放进 include 文件


@dataclass
class Wire:
    name: str
    width: int | None = None
    comment: str = ""
    kind: str = "wire"      # wire / reg


@dataclass
class Pin:
    name: str
    dir: str = ""                    # input / output / inout
    width: int | None = None
    srcs: list = field(default_factory=list)


@dataclass
class Row:
    """逐信号连接表的一行。"""
    conn: str                        # 连接标签
    signal: str
    m_port: str
    s_port: str
    m_w: object = None
    s_w: object = None
    action: str = ""                 # direct / lsb_slice / zero_ext / tie / open / decode / mux
    note: str = ""


def log2i(n: int) -> int:
    return n.bit_length() - 1


def merge_dir(a: str, b: str) -> str:
    if not a:
        return b
    if not b or a == b:
        return a
    return "inout"


def action_of(net: str, expr: str, dw, rw) -> str:
    if expr == net:
        return "direct"
    return "lsb_slice" if (dw or 0) > (rw or 0) else "zero_ext"


# 取低位会丢信息的信号：说清楚丢的是什么（{rw} = 接收端位宽，{n} = 它能表示的最大值）
NARROW_NOTE = {
    "awlen": "对端的 LEN 只有 {rw} 位，burst 最多 {n} 拍，超过时会出错",
    "arlen": "对端的 LEN 只有 {rw} 位，burst 最多 {n} 拍，超过时会出错",
    "awlock": "对端的 LOCK 只有 {rw} 位（AXI4），AXI3 的 locked 传输含义丢失",
    "arlock": "对端的 LOCK 只有 {rw} 位（AXI4），AXI3 的 locked 传输含义丢失",
    "hresp": "对端是 AHB-Lite，从设备回 RETRY / SPLIT 时主口会当成 OKAY",
}


class Plan:
    def __init__(self, design):
        self.d = design
        self.diags = Diags()
        self.diags.extend(design.diags)
        self.conn = {}                # (实例名, 端口名) -> 连接表达式；"" = 悬空
        self.wires: dict = {}         # 网络名 -> Wire
        self.pins: dict = {}          # 顶层引脚名 -> Pin
        self.glue: list = []          # (标题, [语句])：引擎生成的逻辑 + 粘合逻辑模板
        self.rows: list = []          # 逐信号连接表
        self.addr: list = []          # 地址表
        self.buses: list = []         # 每条成组连接的摘要（文档 / GUI 用）
        self.tie_nets: dict = {}      # (值, 位宽) -> (网络名, 值, 位宽, 字面量)
        self.params: dict = {}        # 实例名 -> {参数: 值}（由地址窗口推出）
        self.includes: dict = {}      # 实例名 -> include 文件名
        self.dom_net: dict = {}       # 域名 -> (时钟网络, 复位网络)
        self.port_net: dict = {}      # (实例名, 端口名) -> 网络名（粘合逻辑模板用）
        self.used_ifaces: dict = {}   # 端点引用 -> 使用它的连接标签
        self.export_pin: dict = {}    # (实例名, 端口名) -> 顶层引脚名
        self.irq_pin: dict = {}       # (实例名, 中断名) -> 顶层引脚名
        self.glue_pin: dict = {}      # (实例名, 粘合逻辑引脚名) -> 顶层引脚名
        self.ext_drv: dict = {}       # 外部引脚组的顶层引脚名 -> [(驱动表达式, 说明)]
        self.selr: dict = {}          # 从口引用 -> AHB 数据拍选择寄存器
        self.siglinks: list = []      # RB / DFT 信号级连接（文档 / GUI 用）
        self.dbgrows: list = []       # 维测信号
        self.iorows: list = []        # IO 条目
        self.pseudo: list = []        # 伪模块实例（IO 模块）：{module, instance, ports, title}
        self.io_ports: set = set()    # 被 IO 视图接管的 (实例名, 端口名)：不再走 pins.export
        self._used = set()
        self._dev_seen = set()
        self._build()

    # ---------------------------------------------------------------- 名称
    def uniq(self, base: str) -> str:
        """分配一个不重复的名字（大小写不敏感），避开关键字、实例名、引脚名。"""
        n = re.sub(r"[^A-Za-z0-9_]", "_", str(base))
        if not n or n[0].isdigit():
            n = "_" + n
        out, k, i = n, n.lower(), 2
        while k in self._used:
            out = f"{n}_{i}"
            k = out.lower()
            i += 1
        self._used.add(k)
        return out

    def wire(self, base: str, width=None, comment: str = "", kind: str = "wire") -> str:
        n = self.uniq(base)
        self.wires[n] = Wire(n, width, comment, kind)
        return n

    def claim_pin(self, name, direction: str, width, src: str):
        if not name:
            return
        if name in self.pins:
            p = self.pins[name]
            p.dir = merge_dir(p.dir, direction)
            if width is not None:
                if p.width is not None and p.width != width:
                    self.diags.error("PIN_WIDTH", f"顶层引脚 {name} 的位宽不一致：{p.width} 对 {width}",
                                     pin=name)
                p.width = width
            if src not in p.srcs:
                p.srcs.append(src)
        else:
            self.pins[name] = Pin(name, direction, width, [src])

    @staticmethod
    def short(inst_name: str) -> str:
        return inst_name[2:] if inst_name.startswith("u_") else inst_name

    @staticmethod
    def _bn(bf) -> str:
        """端点所属的实例名 / 外部引脚组名（生成网络名用）。"""
        return bf.ext.name if bf.is_ext else bf.inst.name

    # ---------------------------------------------------------------- 主流程
    def _build(self):
        self._used = ({i.name.lower() for i in self.d.insts} | {n.lower() for n in self.d.externals}
                      | {k.lower() for k in VERILOG_KEYWORDS} | {self.d.top.lower()})
        self.io_ports = {tuple(p.src.split(".", 1)) for p in self.d.io}
        self._domains()
        self._clk_rst()
        self._plan_pins()
        self._connections()
        self._irqs()
        self._exports()
        self._view_links()
        self._ext_pins()
        self._complete()
        self._final_pins()
        self.diags.extend(self.d.diags)         # 展开过程中懒加载端点时在设计这一侧补报的错误

    # ---- 时钟域 ----
    def _domains(self):
        for dom in self.d.domains.values():
            clk = self.wire(dom.clk, 1, f"时钟域 {dom.name}")
            rst = self.wire(dom.rst, 1, f"时钟域 {dom.name} 的复位") if dom.rst else None
            self.dom_net[dom.name] = (clk, rst)
            self.conn[(dom.inst, dom.clk)] = clk
            if rst:
                self.conn[(dom.inst, dom.rst)] = rst

    def _clk_rst(self):
        for inst in self.d.insts:
            if inst.ip is None:
                continue
            for c in inst.ip.clocks:
                port, dom = c["port"], inst.clk_bind.get(c["port"])
                pin = inst.top_pin(dom)
                if pin:                              # 时钟直接来自顶层引脚（不经过时钟发生器）
                    self.claim_pin(pin, "input", 1, f"{inst.name}.{port}")
                    self.conn[(inst.name, port)] = pin
                    continue
                if dom in self.dom_net:
                    self.conn[(inst.name, c["port"])] = self.dom_net[dom][0]
            for r in inst.ip.resets:
                port, dom = r["port"], inst.rst_bind.get(r["port"])
                pin = inst.top_pin(dom)
                if pin:                              # 复位直接来自顶层引脚：按引脚原极性直连，不取反
                    self.claim_pin(pin, "input", 1, f"{inst.name}.{port}")
                    self.conn[(inst.name, port)] = pin
                    continue
                if dom not in self.dom_net:
                    continue
                net = self.dom_net[dom][1]
                if net is None:
                    self.diags.error("RST_NONE", f"{inst.name}: 复位端口 {port} 绑到了 {dom}，"
                                                 f"但时钟域 {dom} 没有复位", inst=inst.name, port=port)
                    continue
                pol_dom = self.d.domains[dom].pol
                if r["pol"] == pol_dom:
                    self.conn[(inst.name, port)] = net
                else:
                    self.conn[(inst.name, port)] = f"(~{net})"
                    self.diags.info("RST_POL", f"{inst.name}.{port} 是{'低' if r['pol'] == 'low' else '高'}有效，"
                                    f"时钟域 {dom} 的复位是{'低' if pol_dom == 'low' else '高'}有效，已自动取反",
                                    inst=inst.name, port=port)

    # ---- 顶层引脚：先把名字全部定下来，之后拉线才不会撞名 ----
    def _plan_pins(self):
        d = self.d
        # 1) 外部引脚组。引脚方向是"从顶层模块内部看"的方向，和外部那颗芯片 / 模块的端口方向相反：
        #    外部是主口 -> 它的请求信号从引脚进顶层（input），顶层把响应从引脚送出去（output）
        for ext in d.externals.values():
            bf = d.bface(ext.name)
            for s in ext.proto.signals:
                if s.n not in ext.sig:
                    continue
                if s.d == "req":
                    direction = "input" if ext.role == "master" else "output"
                else:
                    direction = "output" if ext.role == "master" else "input"
                pin = ext.sig[s.n]
                if not is_ident(pin):
                    self.diags.error("PIN_NAME", f"外部引脚组 {ext.name}: 引脚名 {pin!r} 不是合法标识符",
                                     ext=ext.name, pin=pin)
                    continue
                self.claim_pin(pin, direction, bf.width(s.n), ext.name)
        # 2) 实例导出的引脚。没在设计里起别名的引脚如果重名，自动改成"实例名_端口名"
        defaults: dict = {}            # 引脚名 -> [(实例名, 端口名)]
        for inst in d.insts:
            if inst.ip is None:
                continue
            for port, disp in inst.ip.dispositions().items():
                if disp["kind"] == "export" and port not in inst.pin_alias:
                    if (inst.name, port) in self.io_ports:
                        continue
                    defaults.setdefault(disp["pin"], []).append((inst.name, port))
        for inst in d.insts:
            if inst.ip is None:
                continue
            for port, disp in inst.ip.dispositions().items():
                if (inst.name, port) in self.io_ports:      # 归 IO 视图：PAD 才是顶层引脚
                    continue
                k = disp["kind"]
                if k == "export":
                    if port in inst.pin_alias:
                        pin = inst.pin_alias[port]
                    elif len(defaults[disp["pin"]]) > 1:
                        pin = f"{inst.name}_{port}"
                    else:
                        pin = disp["pin"]
                    self.export_pin[(inst.name, port)] = pin
                    if not is_ident(pin):
                        self.diags.error("PIN_NAME", f"{inst.name}.{port}: 顶层引脚名 {pin!r} 不是合法标识符",
                                         inst=inst.name, pin=pin)
                        continue
                    self.claim_pin(pin, inst.port_dir(port), inst.width(port), f"{inst.name}.{port}")
                elif k == "export_bit":
                    pin = disp["pin"]
                    self.export_pin[(inst.name, port)] = pin
                    bus = inst.ip.pins.get("bus", {}).get(pin, {})
                    self.claim_pin(pin, bus.get("dir", inst.port_dir(port)), bus.get("width"),
                                   f"{inst.name}.{port}")
        # 2b) 原样引到顶层的接口：每个端口一根顶层引脚（名字默认 = 端口名，可用 pins 起别名）
        for inst in d.insts:
            if inst.ip is None:
                continue
            for x in inst.expose:
                for lg, port in inst.ip.iface(x).sig.items():
                    if (inst.name, port) in self.io_ports:
                        continue
                    pin = str(inst.pin_alias.get(port, port))
                    self.export_pin[(inst.name, port)] = pin
                    if not is_ident(pin):
                        self.diags.error("PIN_NAME", f"{inst.name}.{port}: 顶层引脚名 {pin!r} 不是合法标识符",
                                         inst=inst.name, pin=pin)
                        continue
                    self.claim_pin(pin, inst.port_dir(port), inst.width(port), f"{inst.name}.{port}")
        # 3) 粘合逻辑的引脚（pad）
        for inst in d.insts:
            g = inst.ip.glue if inst.ip is not None else None
            for gp in (g or {}).get("pins") or []:
                pin = str(inst.pin_alias.get(gp["name"], gp["name"]))
                self.glue_pin[(inst.name, gp["name"])] = pin
                w = gp.get("width")
                width = vparse.eval_int(w, inst.env) if w is not None else None
                self.claim_pin(pin, gp["dir"], width, f"{inst.name} 粘合逻辑")
        # 4) 中断引脚
        named = {}
        for w in d.irqs:
            inst = d.instances.get(w.inst)
            if inst is None or inst.ip is None:
                self.diags.error("IRQ_SRC", f"中断 {w.src}: 没有实例 {w.inst}")
                continue
            if not any(i["name"] == w.irq for i in inst.ip.interrupts):
                self.diags.error("IRQ_SRC", f"{inst.name}（{inst.ip.name}）没有中断 {w.irq}")
                continue
            named[(inst.name, w.irq)] = w.pin
        for inst in d.insts:
            if inst.ip is None:
                continue
            for intr in inst.ip.interrupts:
                key = (inst.name, intr["name"])
                if key in named:
                    pin = named[key]
                    if pin in self.pins:
                        self.diags.error("PIN_DUP", f"中断引脚 {pin} 和别的顶层引脚重名", inst=inst.name, pin=pin)
                else:
                    pin = f"{self.short(inst.name)}_{intr['name']}"
                    self.diags.info("IRQ_AUTO", f"{inst.name}.{intr['name']} 没有安排去向，"
                                                 f"自动引到顶层引脚 {pin}", inst=inst.name)
                self.irq_pin[key] = pin
                if is_ident(pin):
                    self.claim_pin(pin, "output", 1, f"{inst.name}.{intr['name']}")
                else:
                    self.diags.error("PIN_NAME", f"中断引脚名 {pin!r} 不是合法标识符", inst=inst.name)
        self._used |= {p.lower() for p in self.pins}

    # ---- 成组连接 ----
    def _connections(self):
        d = self.d
        shared: dict = {}              # 主端引用 -> {"bf": BFace, "slaves": [(Connection, BFace)]}
        for inst in d.insts:
            if inst.ip is None:
                continue
            for u in inst.unused:
                self.used_ifaces[f"{inst.name}.{u}"] = "unused"
            for x in inst.expose:
                self.used_ifaces[f"{inst.name}.{x}"] = "expose"
        for c in d.connections:
            bm, bs = d.bface(c.m), d.bface(c.s)
            if bm is None or bs is None:
                continue
            where = {"conn": c.tag, "m": c.m, "s": c.s}
            if bm.role != "master" or bs.role != "slave":
                if bm.role == "slave" and bs.role == "master":
                    self.diags.warn("CONN_ROLE", f"连接 {c.tag}: 主从写反了（{c.m} 是从口，{c.s} 是主口），"
                                    f"已按 {c.s} -> {c.m} 处理", **where)
                    bm, bs = bs, bm
                else:
                    self.diags.error("CONN_ROLE", f"连接 {c.tag}: {c.m}（{bm.role}）不能连 {c.s}（{bs.role}），"
                                                  f"需要一主一从", **where)
                    continue
            if bm.proto.name != bs.proto.name:
                if bm.proto.family != bs.proto.family:
                    self.diags.error("CONN_FAMILY", f"连接 {c.tag}: {bm.proto.title} 不能直接连 "
                                     f"{bs.proto.title}，中间需要一个桥 IP", **where)
                else:
                    self.diags.error("CONN_PROTO", f"连接 {c.tag}: 协议不同（{bm.proto.name} 对 "
                                                   f"{bs.proto.name}）", **where)
                continue
            cross = d.check_sync(bm, bs)
            if cross and not c.spec.get("async"):
                self.diags.warn("CONN_CDC", f"连接 {c.tag}: {c.m} -> {c.s} 跨时钟域（{cross}），这条通路上"
                                f"没有同步器；确认没问题就在连接上加 async: true", **where)
            if bm.proto.kind in ("bus", "user"):
                busy = [r for r in (bm.ref, bs.ref) if r in self.used_ifaces]
                if busy:
                    self.diags.error("CONN_BUSY", f"连接 {c.tag}: {busy[0]} 已经用在连接 "
                                     f"{self.used_ifaces[busy[0]]} 里（{bm.proto.title} 是点对点接口，"
                                     f"扇出需要互连 IP）", **where)
                    continue
                self.used_ifaces[bm.ref] = self.used_ifaces[bs.ref] = c.tag
                self._p2p(c, bm, bs)
            else:
                if bs.ref in self.used_ifaces:
                    self.diags.error("CONN_BUSY", f"连接 {c.tag}: 从口 {c.s} 已经用在连接 "
                                     f"{self.used_ifaces[bs.ref]} 里", **where)
                    continue
                self.used_ifaces[bs.ref] = c.tag
                self.used_ifaces.setdefault(bm.ref, c.tag)
                shared.setdefault(bm.ref, {"bf": bm, "slaves": []})["slaves"].append((c, bs))
        for ref, e in shared.items():
            self._shared(ref, e)
        for ref, tag in self.used_ifaces.items():
            if tag == "unused":
                self._unused(d.bface(ref))
        self._version_summary()

    def _version_summary(self):
        """两端版本档不同的连接：一条诊断汇总这条连接上取低位 / 补零 / 接默认值 / 悬空的信号。
        两种情况会丢信息，给警告：AXI4 主 -> AXI4-Lite 从、AHB-Lite 主 -> 完整 AHB 从。"""
        by: dict = {}
        for r in self.rows:
            by.setdefault(r.conn, []).append(r)
        for b in self.buses:
            if b["profile_m"] == b["profile_s"]:
                continue
            rs = by.get(b["tag"], [])
            lit = lambda r: r.note.rsplit(" ", 1)[-1]
            parts = []
            for act, word in (("lsb_slice", "取低位"), ("zero_ext", "补零")):
                sigs = [r.signal for r in rs if r.action == act]
                if sigs:
                    parts.append(word + " " + ", ".join(sigs))
            ties = [f"{r.signal}={lit(r)}" for r in rs if r.action == "tie" and "'" in lit(r)]
            if ties:
                parts.append("接默认值 " + ", ".join(ties))
            opened = [r.signal for r in rs if r.action == "open"]
            if opened:
                parts.append("悬空 " + ", ".join(opened))
            head = (f"连接 {b['tag']}：{b['m']}（{b['title']}/{b['profile_m']}）-> "
                    f"{b['s']}（{b['title']}/{b['profile_s']}）")
            fm, fs = (self.d.bface(b["m"]).fields or {}), (self.d.bface(b["s"]).fields or {})
            if b["proto"] == "axi" and fs.get("LITE") and not fm.get("LITE"):
                self.diags.warn("CONN_LITE", head + "：对端是 AXI4-Lite，只能发单拍、全数据位宽的传输；"
                                + "；".join(parts), conn=b["tag"])
            elif b["proto"] == "ahb" and fs.get("RESP", 1) > fm.get("RESP", 1):
                self.diags.warn("CONN_RETRY", head + "：主端是 AHB-Lite，从设备不能回 RETRY / SPLIT"
                                "（主端会当成 OKAY）；" + "；".join(parts), conn=b["tag"])
            else:
                self.diags.info("CONN_VERSION", head + "：" + "；".join(parts), conn=b["tag"])

    def _bus_entry(self, c, bm, bs, base=None, size=None):
        e = {"tag": c.tag, "idx": c.idx, "m": bm.ref, "s": bs.ref, "proto": bm.proto.name,
             "title": bm.proto.title, "kind": bm.proto.kind,
             "profile_m": bm.profile, "profile_s": bs.profile, "master": bm.ref,
             "window": list(c.window) if c.window else None, "base": base, "size": size}
        for i, old in enumerate(self.buses):
            if old["tag"] == c.tag:                  # 共享总线的从连接：补上地址窗口
                self.buses[i] = old | e
                return
        self.buses.append(e)

    def _deviation(self, bf):
        """接口与它标注的版本档不一致的地方，每个接口提示一次（不阻止生成）。"""
        if bf.ref in self._dev_seen or bf.is_ext or bf.profile == "custom":
            return
        self._dev_seen.add(bf.ref)
        proto, fields = bf.proto, bf.fields
        missing, extra, width = [], [], []
        for s in proto.signals:
            req = proto.required(s, bf.profile)
            if req is True and not bf.has(s.n):
                missing.append(s.n)
            elif req is False and s.when and bf.has(s.n) and vparse.eval_int(s.when, fields) == 0:
                extra.append(s.n)
        env = bf.penv()
        for lg in bf.sig:
            s = proto.by_name[lg]
            want = vparse.eval_int(s.w, env) if s.w else 1
            got = bf.width(lg)
            if want and got and want != got:
                width.append(f"{lg} 是 {got} 位（{bf.profile} 为 {want} 位）")
        if missing or extra or width:
            parts = []
            if missing:
                parts.append("缺少标准信号 " + ", ".join(missing))
            if extra:
                parts.append("多出这个版本档没有的信号 " + ", ".join(extra))
            if width:
                parts.append("位宽与版本档不同 " + "，".join(width))
            self.diags.info("IFACE_NONSTD", f"{bf.ref} 标为 {proto.title}/{bf.profile}；" + "；".join(parts)
                            + "（非标准写法，按实际端口连接）")

    # ---- 点对点 ----
    def _p2p(self, c, bm, bs):
        self._deviation(bm)
        self._deviation(bs)
        self._window_params(c, bm, bs)
        tag = bm.short()                          # 网络名取自主口；连接的 name 只是标签
        where = {"conn": c.tag}
        n = 0
        for s in bm.proto.signals:
            lg = s.n
            hm, hs = bm.has(lg), bs.has(lg)
            if not hm and not hs:
                continue
            row = Row(c.tag, lg, bm.port(lg) or "-", bs.port(lg) or "-", bm.width(lg), bs.width(lg))
            if hm and hs:
                driver, recv = (bm, bs) if bm.drives(lg) else (bs, bm)
                dw, rw = driver.width(lg), recv.width(lg)
                if recv.is_ext and not driver.is_ext and dw == rw:
                    net = recv.port(lg)               # 接收端是顶层引脚：驱动端的输出直接接上去
                    self.conn[(driver.inst.name, driver.port(lg))] = net
                    self.ext_drv.setdefault(net, []).append((None, f"{driver.ref} 的 {lg} 直连"))
                    expr = net
                else:
                    net = self._driver_net(driver, lg, f"{tag}_{lg}", dw, f"{c.m} -> {c.s}")
                    expr = self._adapt(s, net, dw, rw, lg, where)
                    if expr is None:
                        row.action = "error"
                        self.rows.append(row)
                        continue
                    self._connect(recv, lg, expr)
                row.action = action_of(net, expr, dw, rw)
                n += 1
            elif (hm and bm.drives(lg)) or (hs and bs.drives(lg)):
                self._connect(bm if hm else bs, lg, "")
                row.action = "open"
                row.note = "对端没有这个信号"
            else:
                recv = bm if hm else bs
                lit = self._tie_signal(recv, lg, where, c.spec.get("ties"))
                row.action = "tie" if lit else "error"
                row.note = f"驱动端没有这个信号，接默认值 {lit}" if lit else "驱动端没有这个信号，需要给默认值"
            self.rows.append(row)
        self._bus_entry(c, bm, bs)
        self.buses[-1]["signals"] = n

    def _unused(self, bf):
        """设计里标了 unused 的接口：输出悬空，输入接无效值（ready 类接 1，其余接 0）。"""
        if bf is None or bf.is_ext:
            return
        for lg in bf.sig:
            if bf.drives(lg):
                self._connect(bf, lg, "")
                continue
            w = bf.width(lg)
            if lg.endswith("ready"):
                lit = "1'b1" if not w or w == 1 else f"{{{w}{{1'b1}}}}"
            else:
                lit = "1'b0" if not w or w == 1 else f"{w}'b0"
            self.conn[(bf.inst.name, bf.port(lg))] = lit

    # ---- 共享总线（APB / AHB）----
    def _shared(self, ref, e):
        bm, slaves, proto = e["bf"], e["slaves"], e["bf"].proto
        d = self.d
        is_ahb = proto.name == "ahb"
        tag = bm.short()
        self._deviation(bm)
        for c, bs in slaves:
            self._deviation(bs)
        wins = self._windows(bm, slaves)
        if wins is None:
            return
        for (c, bs), (base, size) in zip(slaves, wins):
            self._bus_entry(c, bm, bs, base, size)
        addr_lg = "haddr" if is_ahb else "paddr"
        # ---- 请求信号：主端的输出广播给所有从设备 ----
        for s in proto.signals:
            if s.d != "req" or s.sel:
                continue
            hm = bm.has(s.n)
            net = None
            if hm:
                net = self._driver_net(bm, s.n, f"{tag}_{s.n}", bm.width(s.n), f"{ref}: {proto.title} 共享")
                self._connect(bm, s.n, net)
            for c, bs in slaves:
                if not bs.has(s.n):
                    if hm:                       # 主端有、这个版本的从设备没有：主端那根线悬空
                        self.rows.append(Row(c.tag, s.n, bm.port(s.n), "-", bm.width(s.n), None, "open",
                                             "从设备没有这个信号"))
                    continue
                row = Row(c.tag, s.n, bm.port(s.n) or "-", bs.port(s.n), bm.width(s.n), bs.width(s.n))
                w = {"conn": c.tag}
                if hm:
                    expr = self._adapt(s, net, bm.width(s.n), bs.width(s.n), s.n, w)
                    if expr is None:
                        row.action = "error"
                        self.rows.append(row)
                        continue
                    self._connect(bs, s.n, expr)
                    row.action = action_of(net, expr, bm.width(s.n), bs.width(s.n))
                else:
                    lit = self._tie_signal(bs, s.n, w, c.spec.get("ties"))
                    row.action = "tie" if lit else "error"
                    row.note = f"主端没有这个信号，接默认值 {lit}" if lit else "主端没有这个信号，需要给默认值"
                self.rows.append(row)
        # ---- 片选 ----
        sel_lg = "hsel" if is_ahb else "psel"
        if is_ahb:
            if not bm.has("hready"):
                self.diags.error("CONN_DECODE", f"{ref}: AHB 主口 {bm.ref} 没有 HREADY 输入")
                return
            strobe = self._driver_net(bm, "hready", f"{tag}_hready", 1, f"{ref}: 总线 HREADY")
        else:
            strobe = None
            if bm.has("psel"):
                strobe = self._driver_net(bm, "psel", f"{tag}_psel", 1, f"{ref}: APB 选通")
            elif len(slaves) > 1:
                self.diags.error("CONN_DECODE", f"{ref}: APB 主口没有 PSEL，无法给 {len(slaves)} 个从设备译码")
                return
        dec = None if bm.is_ext else bm.iface.decode
        dec_sig = (dec or {}).get("signal") or addr_lg
        shift = int((dec or {}).get("shift", 0))
        dnet, dw = None, None
        if bm.has(dec_sig):
            # 译码地址就是主口的接口信号：请求信号那一段已经为它拉过一根线，复用同一个
            dnet = bm.port(dec_sig) if bm.is_ext else self.conn.get((bm.inst.name, bm.port(dec_sig)))
            if dnet is None:
                dnet = self._driver_net(bm, dec_sig, f"{tag}_{dec_sig}", bm.width(dec_sig), f"{ref}: 译码地址")
                self._connect(bm, dec_sig, dnet)
            dw = bm.width(dec_sig)
        elif not bm.is_ext and dec_sig in {p.name for p in bm.inst.ip.mod.ports}:
            # 译码地址是主口的一根普通输出（例如桥的 paddr_hi = 地址[31:12]）
            dw = bm.inst.width(dec_sig)
            dnet = self.wire(f"{bm.inst.name}_{dec_sig}", dw, f"{bm.inst.name}: 译码用的高位地址")
            self.conn[(bm.inst.name, dec_sig)] = dnet
        elif len(slaves) > 1:
            self.diags.error("CONN_DECODE", f"{ref}: 主口 {bm.ref} 没有可用于译码的地址，只能接一个从设备")
            return
        sels = []
        for (c, bs), (base, size) in zip(slaves, wins):
            if not bs.has(sel_lg):
                self.diags.error("CONN_DECODE", f"连接 {c.tag}: 从口 {bs.ref} 没有片选信号 {sel_lg}")
                sels.append(None)
                continue
            if bs.is_ext:
                sel = bs.port(sel_lg)
            else:
                sel = self.wire(f"{bs.inst.name}_sel", 1, f"{bs.inst.name}: 片选")
                self.conn[(bs.inst.name, bs.port(sel_lg))] = sel
            sels.append(sel)
            whole = False                             # 窗口盖住了整个地址范围：不用比地址
            if dnet is None:
                expr = strobe if strobe else "1'b1"
                whole = True
            else:
                hit = self._hit(dnet, dw, shift, base, size, {"conn": c.tag})
                if hit is False:
                    sels[-1] = None
                    continue
                if hit is True:
                    expr = strobe if strobe else "1'b1"
                    whole = True
                else:
                    expr = f"{strobe} & ({hit})" if strobe else hit
            if bs.is_ext:                              # 外部从口：片选是顶层引脚
                self.ext_drv.setdefault(sel, []).append((expr, f"{bs.ref} 的片选译码"))
            else:
                title = (f"片选译码：{bs.ref}（这个主口上只有它，不用比地址）" if whole
                         else f"片选译码：{bs.ref} @ {hexu(base)}（窗口 {hexu(size)}）")
                self.glue.append((title, [f"assign {sel} = {expr};"]))
            self.rows.append(Row(c.tag, sel_lg, bm.port(dec_sig) if bm.has(dec_sig) else dec_sig, bs.port(sel_lg),
                                 dw, 1, "decode", "由地址译码产生"))
        # ---- AHB：数据拍选择、HREADY 相与 ----
        if is_ahb and not self._ahb(bm, slaves, strobe, sels):
            return
        # ---- 响应：从设备 -> 主端 ----
        for s in proto.signals:
            if s.d != "rsp" or s.ready:
                continue
            if not bm.has(s.n):
                # 主端没有这个响应信号（例如 AHB-Lite 主口对完整 AHB 从口）：
                # 从设备的输出悬空，从设备的输入接默认值
                for c, bs in slaves:
                    if not bs.has(s.n):
                        continue
                    if bs.drives(s.n):
                        self._connect(bs, s.n, "")
                        self.rows.append(Row(c.tag, s.n, "-", bs.port(s.n), None, bs.width(s.n), "open",
                                             "主端没有这个信号"))
                    else:
                        ok = self._tie_signal(bs, s.n, {"conn": c.tag}, c.spec.get("ties"))
                        self.rows.append(Row(c.tag, s.n, "-", bs.port(s.n), None, bs.width(s.n),
                                             "tie" if ok else "error", "主端没有这个信号，接默认值"))
                continue
            mw = bm.width(s.n)
            net = self._recv_net(bm, s.n, f"{tag}_{s.n}", mw, f"{ref}: {proto.title} 响应")
            terms = []
            for (c, bs), sel in zip(slaves, sels):
                if not bs.has(s.n):
                    self.rows.append(Row(c.tag, s.n, bm.port(s.n), "-", mw, None, "tie",
                                         f"从设备没有这个信号，主端接默认值 {self._rsp_default(s, mw)}"))
                    continue
                if sel is None:
                    continue
                sn = self._recv_net(bs, s.n, f"{self._bn(bs)}_{s.n}", bs.width(s.n), f"{bs.ref}: {s.n}")
                self._connect(bs, s.n, sn)
                use = self.selr[bs.ref] if is_ahb else sel
                expr = self._adapt(s, sn, bs.width(s.n), mw, s.n, {"conn": c.tag})
                if expr is None:
                    continue
                terms.append((use, expr))
                self.rows.append(Row(c.tag, s.n, bm.port(s.n), bs.port(s.n), mw, bs.width(s.n), "mux",
                                     "由引擎选择后回主端"))
            default = self._rsp_default(s, mw)
            if not terms:
                if default is not None:
                    self._connect(bm, s.n, default)  # 外部主口：这根顶层引脚由收尾的 assign 驱动
                continue
            if not bm.is_ext:                        # 外部主口的引脚由下面这条 assign 驱动
                self._connect(bm, s.n, net)
            else:
                self.ext_drv.setdefault(net, []).append((None, f"{bm.ref} 的 {s.n} 由引擎选择后回主端"))
            chain = default if default is not None else terms[-1][1]
            for use, expr in reversed(terms[:-1] if default is None else terms):
                chain = f"{use} ? {expr} : {chain}"
            self.glue.append((f"响应选择：{ref} 的 {s.n.upper()}", [f"assign {net} = {chain};"]))

    def _rsp_default(self, s, mw):
        """没有从设备被选中时主端看到的值。"""
        if s.n == "pready":
            return "1'b1"
        if s.n in ("pslverr", "hsplit", "hresp"):
            return f"{mw}'b0" if mw and mw > 1 else "1'b0"
        if s.n in ("prdata", "hrdata"):
            return f"{mw}'b0" if mw else None
        if s.n == "hready":
            return "1'b1"
        return None

    def _ahb(self, bm, slaves, strobe, sels):
        """AHB：HSEL 寄存一拍得到数据拍选择；HREADY = 被选从设备的 HREADYOUT 相与。"""
        dom = bm.domain()
        if dom is None or dom not in self.dom_net:
            self.diags.error("CONN_CLK", f"{bm.ref}: AHB 主口没有时钟域，无法生成译码逻辑"
                             f"（给接口的 clock 或外部引脚组的 clock 指定）")
            return False
        clk = self.dom_net[dom][0]
        edge, active = self.d.reset_edge(dom), self.d.reset_active(dom)
        if edge is None:
            self.diags.error("CONN_RST", f"{bm.ref}: 时钟域 {dom} 没有复位，AHB 译码逻辑需要复位")
            return False
        regs = []
        for (c, bs), sel in zip(slaves, sels):
            if sel is None:
                continue
            r = self.wire(f"{self._bn(bs)}_selr", 1, f"{bs.ref}: 数据拍选择", kind="reg")
            self.selr[bs.ref] = r
            regs.append((r, sel))
        if not regs:
            return False
        brace = lambda xs: "{" + ", ".join(xs) + "}" if len(regs) > 1 else xs[0]
        lhs = brace([r for r, _ in regs])
        rhs = brace([s for _, s in regs])
        self.glue.append((f"AHB 数据拍选择：{bm.ref}", [
            f"always @(posedge {clk} or {edge}) begin",
            f"  if ({active}) {lhs} <= {len(regs)}'b0;",
            f"  else if ({strobe}) {lhs} <= {rhs};",
            "end",
        ]))
        for c, bs in slaves:
            if bs.has("hready"):
                self._connect(bs, "hready", strobe)
        outs = []
        for (c, bs), sel in zip(slaves, sels):
            if not bs.has("hreadyout") or sel is None:
                continue
            sn = self._recv_net(bs, "hreadyout", f"{self._bn(bs)}_hreadyout", 1, f"{bs.ref}: HREADYOUT")
            self._connect(bs, "hreadyout", sn)
            outs.append(f"({self.selr[bs.ref]} ? {sn} : 1'b1)")
        ready = " & ".join(outs) if outs else "1'b1"
        if bm.is_ext:                               # 外部主口：HREADY 是顶层引脚
            self.ext_drv.setdefault(strobe, []).append((ready, f"{bm.ref} 的 HREADY"))
        else:
            self.glue.append((f"AHB HREADY：{bm.ref}", [f"assign {strobe} = {ready};"]))
        return True

    # ---- 共享总线的地址窗口 ----
    def _windows(self, bm, slaves):
        proto = bm.proto
        is_ahb = proto.name == "ahb"
        dec = None if bm.is_ext else bm.iface.decode
        shift = int((dec or {}).get("shift", 0))
        up = self._upstream(bm)
        out = []
        for c, bs in slaves:
            sw = bs.width("haddr" if is_ahb else "paddr")
            size = c.size or (1 << max(shift, min(sw or shift, 20)))
            out.append((c.base, size))
        # 没给 base 的从设备：从上游窗口的起始地址（没有上游窗口时从最小的显式基地址）起，
        # 往上找第一个不与其它从设备重叠的位置。只有一个从设备时不用译码，整个地址空间都给它
        explicit = [b for b, _ in out if b is not None]
        base0 = up[0] if up else (min(explicit) if explicit else 0)
        for i, (c, bs) in enumerate(slaves):
            if out[i][0] is not None:
                continue
            size = out[i][1]
            if len(slaves) == 1 and not explicit and c.size is None:
                base, size = up if up else (0, 1 << 32)
                self.diags.info("ADDR_AUTO", f"连接 {c.tag}: {bs.ref} 是这个主口上唯一的从设备，没有给 base，"
                                f"整个地址空间都给它", conn=c.tag)
            else:
                base = self._free_base(base0, size, [w for w in out if w[0] is not None])
                self.diags.info("ADDR_AUTO", f"连接 {c.tag}: {bs.ref} 没有给 base，自动分配 {hexu(base)}"
                                f"（大小 {hexu(size) if size >= 0x1000 else str(size)}）", conn=c.tag)
            out[i] = (base, size)
        for (c, bs), (base, size) in zip(slaves, out):
            if base % size:
                self.diags.error("ADDR_ALIGN", f"连接 {c.tag}: 基地址 {hexu(base)} 没有按窗口大小对齐"
                                 f"（{hexu(size)}）", conn=c.tag)
        for i in range(len(out)):
            for j in range(i + 1, len(out)):
                (a1, s1), (a2, s2) = out[i], out[j]
                if a1 < a2 + s2 and a2 < a1 + s1:
                    self.diags.error("ADDR_OVERLAP", f"{slaves[i][1].ref}（{hexu(a1)}）和 "
                                     f"{slaves[j][1].ref}（{hexu(a2)}）的地址窗口重叠", conn=slaves[j][0].tag)
        if up:
            ub, us = up
            for (c, bs), (base, size) in zip(slaves, out):
                if base < ub or base + size > ub + us:
                    self.diags.error("ADDR_RANGE", f"连接 {c.tag}: {bs.ref} 的地址窗口 {hexu(base)}.."
                                     f"{hexu(base + size - 1)} 不在上游窗口 {hexu(ub)}..{hexu(ub + us - 1)} 里",
                                     conn=c.tag)
        for (c, bs), (base, size) in zip(slaves, out):
            self.addr.append({"inst": bs.ref, "ip": bs.inst.ip.name if not bs.is_ext else "(外部)", "tag": c.tag,
                              "bus": bm.ref, "base": base, "size": size, "auto": c.base is None})
        return out

    @staticmethod
    def _free_base(start, size, placed):
        """从 start 起（按 size 对齐）第一个不与 placed 里任何窗口重叠的基地址。"""
        base = (start + size - 1) // size * size
        for _ in range(len(placed) + 1):
            hit = [(b, s) for b, s in placed if b < base + size and base < b + s]
            if not hit:
                break
            base = (max(b + s for b, s in hit) + size - 1) // size * size
        return base

    def _upstream(self, bm):
        """这个主口所在实例的从口上，有没有带地址窗口的连接（用来检查从设备落在窗口内）。"""
        if bm.is_ext:
            return None
        for c in self.d.connections:
            if c.window and c.window[0] is not None and str(c.s).startswith(f"{bm.inst.name}."):
                return c.window
        return None

    def _hit(self, dnet, dw, shift, base, size, where):
        """地址命中表达式。True 表示全部命中，False 表示出错。"""
        gran = 1 << shift
        if size < gran or base % gran:
            self.diags.error("ADDR_ALIGN", f"连接 {where['conn']}: 地址窗口 {hexu(base)}/大小 {hexu(size)} "
                             f"小于译码粒度 {hexu(gran)} 或没有对齐", **where)
            return False
        nb = log2i(size) - shift                      # 译码地址里不用比的低位
        if dw is None:
            return True
        if nb >= dw:
            return True
        val = (base >> shift) >> nb
        bits = dw - nb
        if val >= (1 << bits):
            self.diags.error("ADDR_RANGE", f"连接 {where['conn']}: 基地址 {hexu(base)} 超出译码地址的范围"
                             f"（只有 {bits} 位）", **where)
            return False
        lit = f"{bits}'h{val:x}"
        return f"{dnet} == {lit}" if nb == 0 else f"{dnet}[{dw - 1}:{nb}] == {lit}"

    # ---- 地址窗口 -> 互连参数 ----
    def _window_params(self, c, bm, bs):
        """互连主口上的地址窗口 -> 互连实例的参数（例如 xbar 的 DDR_BASE），并记进地址表。"""
        w = c.window
        if not w or bm.is_ext or not bm.iface.addr:
            return
        base, size = w
        if base is None or size is None:
            self.diags.error("SPEC_WIN", f"连接 {c.tag}: window 需要 base 和 size", conn=c.tag)
            return
        want = {bm.iface.addr["base"]: base}
        if bm.iface.addr.get("limit"):
            want[bm.iface.addr["limit"]] = base + size - 1
        p = self.params.setdefault(bm.inst.name, {})
        for pn, v in want.items():
            cur = bm.inst.params.get(pn)
            if cur is not None and vparse.eval_int(cur) != v:
                self.diags.error("WIN_PARAM", f"连接 {c.tag}: 地址窗口要求 {bm.inst.name} 的 {pn} = "
                                 f"{hexu(v)}，但实例参数写的是 {cur}", conn=c.tag)
            p[pn] = v
        self.addr.append({"inst": bs.ref, "ip": bs.inst.ip.name if not bs.is_ext else "(外部)", "tag": c.tag,
                          "bus": bm.ref, "base": base, "size": size, "auto": False})

    # ---- 网络与连接的小工具 ----
    def _driver_net(self, bf, lg, base, width, comment=""):
        """驱动端拉出一根网络：外部引脚组直接用它的引脚，IP 实例新声明一根线。"""
        if bf.is_ext:
            return bf.port(lg)
        n = self.wire(base, width, comment)
        self.conn[(bf.inst.name, bf.port(lg))] = n
        return n

    def _recv_net(self, bf, lg, base, width, comment=""):
        """接收端（或驱动响应的从设备）要的网络：外部引脚组就是引脚本身。"""
        return bf.port(lg) if bf.is_ext else self.wire(base, width, comment)

    def _connect(self, bf, lg, expr):
        """接收端接上表达式。外部引脚组：顶层该驱动的引脚先记下来，收尾时用 assign 驱动。"""
        if bf.is_ext:
            if expr and not bf.drives(lg):
                self.ext_drv.setdefault(bf.port(lg), []).append((expr, f"{bf.ref} 的 {lg}"))
            return
        self.conn[(bf.inst.name, bf.port(lg))] = expr

    def _adapt(self, s, net, dw, rw, lg, where):
        """把驱动端网络（dw 位）接到接收端（rw 位）。不允许时记错误并返回 None。"""
        if dw is None or rw is None:
            if dw != rw:
                self.diags.warn("WIDTH_UNKNOWN", f"连接 {where.get('conn', '')}: {lg} 的位宽无法求值，"
                                f"按直连处理", **where)
            return net
        if dw == rw:
            return net
        if rw < dw:
            if "lsb_slice" not in s.adapt:
                self.diags.error("CONN_WIDTH", f"连接 {where.get('conn', '')}: {lg} 位宽不一致（{dw} 位对 "
                                 f"{rw} 位），协议不允许自动适配，需要位宽 / ID 转换器", **where)
                return None
            if s.narrow == "warn":
                note = NARROW_NOTE.get(lg, "").format(rw=rw, n=1 << rw)
                self.diags.warn("CONN_NARROW", f"连接 {where.get('conn', '')}: {lg} 从 {dw} 位取了低 {rw} 位，"
                                             f"高位被丢弃" + (f"：{note}" if note else ""), **where)
            return f"{net}[{rw - 1}:0]"
        if "zero_ext" not in s.adapt:
            self.diags.error("CONN_WIDTH", f"连接 {where.get('conn', '')}: {lg} 位宽不一致（{dw} 位对 "
                             f"{rw} 位），协议不允许自动补零", **where)
            return None
        pad = rw - dw
        lead = f"{pad}'b0" if pad <= 32 else f"{{{pad}{{1'b0}}}}"      # {24'b0, x} / {48{1'b0}}, x
        return f"{{{lead}, {net}}}"

    def _tie_signal(self, recv, lg, where, ovr=None):
        """只有接收端：接默认值（这条连接上的 ties > 接口描述里的 ties > 协议默认值）。
        返回接上去的常量，没有默认值时返回 None。"""
        s = recv.proto.by_name[lg]
        spec = (ovr or {}).get(lg, recv.ties.get(lg, s.tie))
        lit = self._tie_lit(spec, recv.width(lg), recv.penv(), where, f"{recv.ref} 的 {lg}")
        if lit is None:
            return None
        self._tie_port(recv, lg, lit, where)
        return lit

    def _tie_lit(self, spec, width, env, where, what):
        """tie 表达式 -> Verilog 常量。"0"/"1" = 整个端口位宽；"ones" = 全 1；带 ' 的原样使用。"""
        if spec is None:
            self.diags.error("CONN_TIE", f"{what} 只有接收端，协议没有给默认值；在这条连接上加 "
                             f"ties: {{{what.rsplit(' ', 1)[-1]}: 常量}}", **where)
            return None
        t = str(spec).strip()
        if "'" in t:
            return t
        v = ((1 << width) - 1 if width else 1) if t == "ones" else vparse.eval_int(t, env)
        if v is None:
            self.diags.error("CONN_TIE", f"{what} 的默认值 {t!r} 无法求值", **where)
            return None
        if width is None:
            return str(v)
        if v < 0 or v >= (1 << width):
            self.diags.error("CONN_TIE", f"{what} 的默认值 {t!r} 超出 {width} 位", **where)
            return None
        return f"1'b{v}" if width == 1 else f"{width}'h{v:x}"

    def _tie_port(self, bf, lg, lit, where):
        """把常量接到一个端口上。输出 / 双向端口不能直接接常量，改接一根常量驱动的网络。
        外部引脚组：顶层该驱动的引脚用 assign 接常量；外部驱动的引脚只能报告没有驱动。"""
        if bf.is_ext:
            if bf.drives(lg):
                self.diags.warn("PIN_UNDRIVEN", f"顶层引脚 {bf.port(lg)} 没有驱动：对端没有 {lg} 信号，"
                                f"外部引脚组不能接常量", pin=bf.port(lg))
            else:
                self.ext_drv.setdefault(bf.port(lg), []).append((lit, f"{bf.ref} 的 {lg} 接默认值"))
            return
        port = bf.port(lg)
        if bf.inst.port_dir(port) == "input":
            self.conn[(bf.inst.name, port)] = lit
        else:
            self.conn[(bf.inst.name, port)] = self._tie_net(lit, bf.inst.width(port))

    def _tie_net(self, lit, width):
        v = vparse.eval_int(lit)
        key = (v, width)
        if key not in self.tie_nets:
            stem = "tie_hi" if v == 1 else "tie_lo" if v == 0 else f"tie_{v:x}"
            name = self.uniq(f"{stem}_{width}" if width and width > 1 else stem)
            self.tie_nets[key] = (name, v, width, lit)
        return self.tie_nets[key][0]

    # ---- 中断 ----
    def _irqs(self):
        for (inst_name, irq), pin in self.irq_pin.items():
            inst = self.d.instances[inst_name]
            intr = next(i for i in inst.ip.interrupts if i["name"] == irq)
            srcs = intr["sources"]
            if len(srcs) == 1:
                self.conn[(inst_name, srcs[0]["port"])] = pin
                continue
            terms = []
            for s in srcs:
                n = self.wire(f"{inst_name}_{s['port']}", 1, f"{inst_name}: 中断源")
                self.conn[(inst_name, s["port"])] = n
                terms.append(n if s["level"] == "high" else f"~{n}")
            self.glue.append((f"中断归并：{inst_name}.{irq}", [f"assign {pin} = {' | '.join(terms)};"]))

    # ---- 其余引脚：导出 / tie / 悬空 / 粘合逻辑 ----
    def _exports(self):
        for inst in self.d.insts:
            if inst.ip is None:
                continue
            for port, disp in inst.ip.dispositions().items():
                k = disp["kind"]
                key = (inst.name, port)
                if k == "export" and key in self.export_pin:
                    self.conn[key] = self.export_pin[key]
                elif k == "export_bit":
                    self.conn[key] = f"{disp['pin']}[{disp['bit']}]"
                elif k == "net":
                    n = self.wire(f"{inst.name}_{port}", inst.width(port), f"{inst.name}: 粘合逻辑用")
                    self.conn[key] = n
                    self.port_net[key] = n
                elif k == "tie":
                    lit = self._tie_lit(disp["value"], inst.width(port), inst.env, {}, f"{inst.name}.{port}")
                    if lit is not None:
                        if inst.port_dir(port) == "input":
                            self.conn[key] = lit
                        else:
                            self.conn[key] = self._tie_net(lit, inst.width(port))
                elif k == "float":
                    # 显式浮空：接 z。硬件含义和悬空一样，但把"有意不接"写明白，能过输入悬空检查
                    self.conn[key] = f"{inst.width(port)}'bz"
                elif k == "open" or k == "decode":
                    self.conn[key] = ""
            if inst.ip.glue:
                self._glue(inst)

    def _glue(self, inst):
        g = inst.ip.glue
        text = (self.d.cat.dir / g["file"]).read_text(encoding="utf-8")
        name = inst.name

        def sub(m):
            key = m.group(1)
            if key == "u":
                return name
            if key.startswith("pin."):
                return self.glue_pin.get((name, key[4:]), key[4:])
            if key.startswith("net."):
                key2 = (name, key[4:])
                if key2 not in self.port_net:
                    raise KeyError(f"{inst.ip.name}: 粘合逻辑模板用了 {{net.{key[4:]}}}，"
                                   f"但这个端口没有在 pins.net 里")
                return self.port_net[key2]
            if key.startswith("param."):
                return str(inst.env[key[6:]])
            raise KeyError(f"粘合逻辑模板 {g['file']} 里有未知占位符 {{{{{key}}}}}")

        try:
            body = re.sub(r"\{\{([\w.]+)\}\}", sub, text).strip("\n")
        except KeyError as e:
            self.diags.error("GLUE", str(e.args[0]), inst=name)
            return
        self.glue.append((f"粘合逻辑：{inst.name}（{g['file']}）", [ln for ln in body.split("\n")]))

    # ---- 其余视图的连线：RB / DFT 信号级连接、维测、IO ----
    def _ep(self, ref: str):
        """信号端点 -> {"kind": "inst", ...} / {"kind": "top", "pin": ...}。"""
        if ref.startswith("top:"):
            return {"kind": "top", "pin": ref[4:]}
        inst_name, port = ref.split(".", 1)
        inst = self.d.instances.get(inst_name)
        if inst is None or inst.ip is None:
            return None
        return {"kind": "inst", "inst": inst, "port": port, "dir": inst.port_dir(port),
                "w": inst.width(port)}

    def _claim_top(self, pin: str, direction: str, width, src: str):
        """新开一个顶层引脚，并把名字登记下来：后面再分配网络名时不会和它撞名。"""
        self.claim_pin(pin, direction, width, src)
        self._used.add(pin.lower())

    def _port_domain(self, inst, port: str):
        """信号级连接查跨时钟域用：端口所在实例的时钟域。这个实例的时钟口都绑在同一个域时才算数；
        没有时钟口、绑到顶层引脚（top:...，不知道和谁同频）、或者几个时钟口分属不同的域，都算不知道（None）。"""
        doms = {inst.clk_bind.get(c["port"]) for c in inst.ip.clocks}
        return next(iter(doms)) if len(doms) == 1 and None not in doms else None

    def _link(self, a: str, b: str, section: str, group: str = "", note: str = "", auto: bool = False):
        """一根信号线：a -> b（a 驱动，b 接收；top:<引脚> 表示顶层引脚）。"""
        ea, eb = self._ep(a), self._ep(b)
        if ea is None or eb is None:
            return
        tag = section.upper()
        if ea["kind"] == "top" and eb["kind"] == "top":
            self.diags.error("SIG_TOP", f"{tag} 连接 {a} -> {b}: 两端都是顶层引脚")
            return
        if ea["kind"] == "top" or eb["kind"] == "top":       # 实例 <-> 顶层引脚
            e = eb if ea["kind"] == "top" else ea
            top = ea if ea["kind"] == "top" else eb
            key, pin = (e["inst"].name, e["port"]), top["pin"]
            net = self.conn.get(key)
            if net is not None and e["dir"] != "output":
                self.diags.error("SIG_CONFLICT", f"{tag} 连接 {a} -> {b}: {e['inst'].name}.{e['port']} "
                                 f"已经连到别处（{net or '悬空'}），不能再接顶层引脚", inst=e["inst"].name, port=e["port"])
                return
            if not is_ident(pin):
                self.diags.error("PIN_NAME", f"顶层引脚名 {pin!r} 不是合法标识符", pin=pin)
                return
            if e["dir"] == "output":                        # IP 输出 -> 顶层输出引脚
                if net is not None and net not in self.wires and net not in self.pins:
                    self.diags.error("SIG_CONFLICT", f"{tag} 连接 {a} -> {b}: {e['inst'].name}.{e['port']} "
                                     f"已经接到 {net or '悬空'}，不能再引到顶层", inst=e["inst"].name, port=e["port"])
                    return
                if net is None:                             # 还没连：新开一根网络（以后还能从它扇出）
                    net = self.wire(f"{e['inst'].name}_{e['port']}", e["w"], f"{tag}：{a} -> {b}")
                    self.conn[key] = net
                self._claim_top(pin, "output", e["w"], f"{e['inst'].name}.{e['port']}")
                if pin != net:                               # pin == net：本来就导出在这个引脚上，不用再驱动
                    self.ext_drv.setdefault(pin, []).append((net, f"{tag}：{e['inst'].name}.{e['port']}"))
            elif e["dir"] == "input":                       # 顶层输入引脚 -> IP 输入
                if pin in self.pins and self.pins[pin].dir == "output":
                    self.diags.error("SIG_CONFLICT", f"{tag} 连接 {a} -> {b}: 顶层引脚 {pin} 已经是输出引脚，"
                                    f"不能再当输入用（换一个引脚名）", pin=pin)
                    return
                net = pin
                self.conn[key] = pin
                self._claim_top(pin, "input", e["w"], f"{e['inst'].name}.{e['port']}")
            else:
                self.diags.error("SIG_DIR", f"{tag} 连接 {a} -> {b}: {e['inst'].name}.{e['port']} 是双向端口，"
                                 f"不能直接接顶层引脚", inst=e["inst"].name, port=e["port"])
                return
            self.siglinks.append({"section": section, "from": a, "to": b, "net": net, "group": group,
                                  "note": note, "auto": auto})
            return
        da, db = ea["dir"], eb["dir"]
        if da == "output" and db == "input":
            drv, rcv = ea, eb
        elif db == "output" and da == "input":
            drv, rcv = eb, ea
        else:
            self.diags.error("SIG_DIR", f"{tag} 连接 {a} -> {b}: 方向不对（{a} 是 {da}，{b} 是 {db}），"
                             f"需要一端输出、一端输入", inst=ea["inst"].name)
            return
        dk, rk = (drv["inst"].name, drv["port"]), (rcv["inst"].name, rcv["port"])
        if rk in self.conn:
            self.diags.error("SIG_CONFLICT", f"{tag} 连接 {a} -> {b}: {rcv['inst'].name}.{rcv['port']} 已经连到别处"
                             f"（{self.conn[rk] or '悬空'}）", inst=rcv["inst"].name, port=rcv["port"])
            return
        if drv["w"] != rcv["w"]:
            self.diags.error("SIG_WIDTH", f"{tag} 连接 {a} -> {b}: 位宽不一致（{drv['w']} 对 {rcv['w']}）",
                             inst=drv["inst"].name)
            return
        cross = self.d.check_sync_dom(self._port_domain(drv["inst"], drv["port"]),
                                      self._port_domain(rcv["inst"], rcv["port"]))
        if cross:
            self.diags.warn("SIG_CDC", f"{tag} 连接 {a} -> {b} 跨时钟域（{cross}），这根信号线上没有同步器",
                            inst=rcv["inst"].name, port=rcv["port"])
        if dk in self.conn:                                  # 一个驱动扇出到多个接收端：共用同一根网络
            net = self.conn[dk]
            if net not in self.wires and net not in self.pins:
                why = ("它在 IP 描述里的安排是悬空（open），要当驱动用得先改 IP 描述" if net == ""
                       else f"已经接到 {net}，不能再扇出")
                self.diags.error("SIG_CONFLICT", f"{tag} 连接 {a} -> {b}: {drv['inst'].name}.{drv['port']} {why}",
                                 inst=drv["inst"].name, port=drv["port"])
                return
            self.conn[rk] = net
            self.siglinks.append({"section": section, "from": a, "to": b, "net": net, "group": group,
                                  "note": note, "auto": auto})
            return
        net = self.wire(f"{drv['inst'].name}_{drv['port']}", drv["w"], f"{tag}：{a} -> {b}")
        self.conn[dk] = net
        self.conn[rk] = net
        self.siglinks.append({"section": section, "from": a, "to": b, "net": net, "group": group,
                              "note": note, "auto": auto})

    def _signal_ports(self, inst) -> list:
        """实例上"像信号线一样一根一根连"的端口：去掉时钟、复位、中断源、总线接口。"""
        ip = inst.ip
        skip = {c["port"] for c in ip.clocks} | {r["port"] for r in ip.resets}
        for intr in ip.interrupts:
            skip |= {s["port"] for s in intr["sources"]}
        for itf in ip.interfaces:
            if ip.protocol(itf).kind != "user" or itf.name in inst.unused or itf.name in inst.expose:
                skip |= set(itf.sig.values())
        disp = ip.dispositions()
        out = []
        for p in ip.mod.ports:
            if p.name in skip:
                continue
            k = (disp.get(p.name) or {}).get("kind")
            if k not in (None, "iface", "signal"):
                continue
            out.append(p)
        return out

    # ---- 给 GUI"添加"表单用的候选端口（画布上没出现的实例也能加）----
    # 候选是从展开完的 plan 里挑的：展开收尾（_complete）会把没连的端口先记成 ""，所以不能只看 conn 里有没有值。
    def _free(self, inst, p) -> bool:
        """这个端口还能不能接新的信号线 / 维测 / IO：没连过（收尾时记成悬空的 signal 端口也算）。
        IP 描述里写明 open / float 的不算：那是"有意不接"。"""
        cur = self.conn.get((inst.name, p.name))
        if cur != "":
            return cur is None
        return (inst.ip.dispositions().get(p.name) or {}).get("kind") in (None, "signal")

    def _can_drive(self, inst, p) -> bool:
        """输出端口能不能当驱动（信号级连接 / 维测）：没连过的，或者已经连成网络 / 导出到引脚的（可以扇出）。"""
        cur = self.conn.get((inst.name, p.name))
        return self._free(inst, p) or cur in self.wires or cur in self.pins

    def _obs_skip(self, inst, clk_too: bool = False) -> set:
        """维测 / IO 不该碰的端口：时钟、复位、中断源、连着的总线接口。
        clk_too：连时钟发生器输出的时钟 / 复位也不碰（时钟可以引出去做"时钟观测"，但不能走 IO 到 PAD）。"""
        ip = inst.ip
        skip = {c["port"] for c in ip.clocks} | {r["port"] for r in ip.resets}
        if clk_too:
            for dom in ip.domains:
                skip |= {x for x in (dom.get("clk"), dom.get("rst")) if x}
        for intr in ip.interrupts:
            skip |= {s["port"] for s in intr["sources"]}
        for itf in ip.interfaces:
            if ip.protocol(itf).kind != "user" or itf.name in inst.unused or itf.name in inst.expose:
                skip |= set(itf.sig.values())
        return skip

    @staticmethod
    def _cand(inst, p) -> dict:
        return {"ref": f"{inst.name}.{p.name}", "inst": inst.name, "port": p.name,
                "dir": {"input": "in", "output": "out"}.get(p.dir, p.dir), "width": inst.width(p.name)}

    def dbg_candidates(self) -> list:
        """可以引到顶层去观测的输出端口：还没引过的；已经导出到引脚的（复用）和连成内部网络的（扇出）也能引。"""
        used = {w["src"] for w in self.dbgrows}
        out = []
        for inst in self.d.insts:
            if inst.ip is None:
                continue
            skip = self._obs_skip(inst)
            for p in inst.ip.mod.ports:
                if p.name in skip or p.dir != "output" or f"{inst.name}.{p.name}" in used:
                    continue
                if self._can_drive(inst, p):
                    out.append(self._cand(inst, p))
        return out

    def io_candidates(self) -> list:
        """可以经 IO 模块引到 PAD 的端口：不是总线 / 时钟 / 复位 / 中断，也没连到别处的。
        现在直接导出到顶层的也算（改走 PAD 时会取消原来的导出）。"""
        used = {tuple(e.src.split(".", 1)) for e in self.d.io} | {tuple(w["src"].split(".", 1)) for w in self.dbgrows}
        linked = {ref for lk in self.siglinks for ref in (lk["from"], lk["to"])}
        out = []
        for inst in self.d.insts:
            if inst.ip is None or inst.ip.category == "clock":
                continue                            # 时钟发生器的端口不走 IO（参考时钟、各域的时钟 / 复位）
            skip = self._obs_skip(inst, clk_too=True)
            disp = inst.ip.dispositions()
            for p in inst.ip.mod.ports:
                ref = f"{inst.name}.{p.name}"
                if p.name in skip or (inst.name, p.name) in used or ref in linked:
                    continue
                cur = self.conn.get((inst.name, p.name))
                exported = cur in self.pins and (disp.get(p.name) or {}).get("kind") == "export"
                if self._free(inst, p) or exported:
                    out.append(self._cand(inst, p))
        return out

    def sig_candidates(self) -> dict:
        """信号级连接可以当驱动（out）/ 接收（in）的端口：各实例上逐根连的信号端口。"""
        out = {"out": [], "in": []}
        for inst in self.d.insts:
            if inst.ip is None:
                continue
            for p in self._signal_ports(inst):
                if p.dir == "output":
                    if self._can_drive(inst, p):
                        out["out"].append(self._cand(inst, p))
                elif p.dir == "input" and self._free(inst, p):
                    out["in"].append(self._cand(inst, p))
        return out

    def _view_links(self):
        d = self.d
        hubs = {c: [i for i in d.insts if i.ip is not None and i.ip.category == c] for c in ("rb", "dft")}
        for section, explicit in (("rb", d.rb_conns), ("dft", d.dft_conns)):
            for lk in explicit:
                self._link(lk.a, lk.b, section, lk.group, lk.note, auto=False)
            # 同名自动匹配：hub（RB_CTL / DFT_CTRL）上还没连的信号，找唯一同名的对端。
            # 名字同时出现在另一个 hub 上（比如 RB_CTL 的扫描端口）→ 归那个 hub 的视图管，这里不抢。
            # 只匹配"一个输出对一个输入"；双向端口不自动连，两个同类 hub 之间也不自动连。
            other = {p.name for i in hubs.get("dft" if section == "rb" else "rb", [])
                     for p in self._signal_ports(i)}
            for hub in hubs.get(section, []):
                for p in self._signal_ports(hub):
                    if p.name in other or p.dir == "inout" or (hub.name, p.name) in self.conn:
                        continue
                    want = "input" if p.dir == "output" else "output"
                    cands = []
                    for peer in d.insts:
                        if peer is hub or peer.ip is None or peer.ip.category == section \
                                or (peer.name, p.name) in self.conn:
                            continue
                        if p.name not in {q.name for q in peer.ip.mod.ports} or peer.ip.port(p.name).dir != want:
                            continue
                        cands.append(peer)
                    if len(cands) == 1:
                        self._link(f"{hub.name}.{p.name}", f"{cands[0].name}.{p.name}", section, "", "",
                                   auto=True)
        self._dbg_links()
        self._io_links()

    def _dbg_links(self):
        """维测信号引到顶层引脚。四种情况：
        还没连 / 悬空（open、没安排）→ 直接接一根新线到引脚；
        已经导出到顶层引脚（output）→ 复用那个引脚（不新增引脚，视图里多一条维测；写了别的引脚名算冲突）；
        已经连成内部网络（output）→ 从这根网络扇出到顶层引脚（assign pin = net，不动原来的连接）；
        其它"已经连到别处"的情况报 DBG_CONFLICT。
        """
        taken: set = set()                     # 这次已经被维测占用的引脚名
        for w in self.d.dbg:
            inst_name, port = w.src.split(".", 1)
            inst = self.d.instances.get(inst_name)
            if inst is None or inst.ip is None:
                continue
            key = (inst.name, port)
            cur = self.conn.get(key)            # None = 还没安排；"" = 悬空；其它 = 引脚名或网络名
            d_, wd = inst.port_dir(port), inst.width(port)
            row = {"src": w.src, "pin": None, "group": w.group, "note": w.note, "width": wd, "dir": d_,
                   "mode": "direct"}
            if cur is not None and cur != "" and d_ == "output" and cur in self.pins \
                    and (w.pin is None or w.pin == cur):
                taken.add(cur)                  # 本来就导出到顶层的输出：复用那根引脚（没写 pin 也复用）
                row["pin"], row["mode"] = cur, "reuse"
                self.dbgrows.append(row)
                continue
            pin = w.pin or self.uniq(f"dbg_{self.short(inst.name)}_{port}")
            if not is_ident(pin):
                self.diags.error("PIN_NAME", f"维测引脚名 {pin!r} 不是合法标识符", pin=pin)
                continue
            if pin in taken:
                self.diags.error("DBG_CONFLICT", f"维测引脚 {pin} 已经被另一根维测信号占用（{w.src}）",
                                 inst=inst.name, port=port, pin=pin)
                continue
            if cur in self.wires and d_ == "output":            # 已连的网络 → 扇出到引脚
                if pin in self.pins:
                    self.diags.error("DBG_CONFLICT", f"维测引脚 {pin} 已经被 {self.pins[pin].srcs} 占用，"
                                     f"换一个引脚名（{w.src}）", inst=inst.name, port=port, pin=pin)
                    continue
                self._claim_top(pin, "output", wd, f"{inst.name}.{port}")
                self.ext_drv.setdefault(pin, []).append((cur, f"维测：{inst.name}.{port}"))
                taken.add(pin)
                row["pin"], row["mode"] = pin, "fanout"
                self.dbgrows.append(row)
                continue
            if cur is not None and cur != "":                   # 已经连到别处
                self.diags.error("DBG_CONFLICT", f"维测信号 {w.src} 已经连到别处（{cur}），不能再引到顶层",
                                 inst=inst.name, port=port)
                continue
            if pin in self.pins:                                # 还没连 / 悬空：接一个新引脚
                self.diags.error("DBG_CONFLICT", f"维测引脚 {pin} 已经被 {self.pins[pin].srcs} 占用，"
                                 f"换一个引脚名（{w.src}）", inst=inst.name, port=port, pin=pin)
                continue
            if d_ != "output":
                kind = "输入" if d_ == "input" else "双向"
                self.diags.warn("DBG_DIR", f"维测信号 {w.src} 是{kind}端口：引出来的是顶层{kind}引脚"
                                f"（{pin}），只能从外部往里注入，观测不到东西；要观测的应该是输出端口",
                                inst=inst.name, port=port, pin=pin)
            self._claim_top(pin, d_, wd, f"{inst.name}.{port}")
            self.conn[key] = pin
            taken.add(pin)
            row["pin"] = pin
            self.dbgrows.append(row)

    def _io_links(self):
        pads = self.d.io
        if not pads:
            return
        mod, iname = self.d.io_module, self.d.io_instance
        ports: list = []
        # IO 模块核心侧的端口名用"实例名_端口名"：两个实例有同名端口（比如两路 UART 的 txd）也不会撞
        lower = {e.pad.lower() for e in pads} | {iname.lower(), mod.lower()}

        def take(base: str) -> str:
            n, k = base, 2
            while n.lower() in lower:
                n, k = f"{base}_{k}", k + 1
            lower.add(n.lower())
            return n

        for entry in pads:
            inst_name, port = entry.src.split(".", 1)
            inst = self.d.instances.get(inst_name)
            if inst is None or inst.ip is None:
                continue
            key = (inst.name, port)
            if key in self.conn:
                self.diags.error("IO_CONFLICT", f"IO 信号 {entry.src} 已经连到别处（{self.conn[key] or '悬空'}），"
                                 f"不能再接 IO 模块", inst=inst.name, port=port)
                continue
            if entry.pad in self.pins or entry.pad in {p["name"] for p in ports}:
                self.diags.error("IO_CONFLICT", f"IO 的 PAD 引脚 {entry.pad} 已经被占用（{entry.src}）",
                                 pin=entry.pad)
                continue
            w, pdir = inst.width(port), inst.port_dir(port)
            cport = take(f"{inst.name}_{port}")
            core = self.wire(f"{inst.name}_{port}_io", w, f"IO：{inst.name}.{port}")
            self.conn[key] = core
            ports.append({"name": cport, "dir": {"output": "input", "input": "output"}.get(pdir, "inout"),
                          "width": w, "conn": core, "pad": entry.pad, "src": entry.src})
            self._claim_top(entry.pad, "inout", w, entry.src)
            ports.append({"name": entry.pad, "dir": "inout", "width": w, "conn": entry.pad, "core": cport})
            self.iorows.append({"src": entry.src, "pad": entry.pad, "group": entry.group, "note": entry.note,
                                "width": w, "dir": pdir, "core": core, "port": cport})
        if ports:
            self._used.add(iname.lower())
            self.pseudo.append({"module": mod, "instance": iname, "ports": ports, "title": "IO 模块"})

    # ---- 收尾检查 ----
    def _ext_pins(self):
        """外部引脚组：顶层该驱动的引脚在这里用 assign 驱动出来，并检查多处驱动 / 漏驱动。"""
        for ext in self.d.externals.values():
            bf = self.d.bface(ext.name)
            if ext.name not in self.used_ifaces:
                self.diags.error("IFACE_UNCONNECTED", f"外部引脚组 {ext.name} 没有连接", ext=ext.name)
                continue
            for lg, pin in ext.sig.items():
                if not bf.drives(lg) and pin not in self.ext_drv:
                    self.diags.error("PIN_UNDRIVEN", f"顶层引脚 {pin} 没有驱动（{ext.name} 的 {lg}）", pin=pin)
        for pin, exprs in self.ext_drv.items():
            if len(exprs) > 1:
                self.diags.error("PIN_MULTI", f"顶层引脚 {pin} 被 {len(exprs)} 处驱动："
                                 + "；".join(why for _, why in exprs), pin=pin)
                continue
            expr, why = exprs[0]
            if expr is not None:                    # None = 已经直接接在某个实例的输出上
                self.glue.append((f"顶层引脚 {pin}：{why}", [f"assign {pin} = {expr};"]))

    def _complete(self):
        bad: dict = {}                   # (实例名, 接口名) -> 没有连上的端口
        for inst in self.d.insts:
            if inst.ip is None:
                continue
            imap = inst.ip.iface_port_map()
            for p in inst.ip.mod.ports:
                key = (inst.name, p.name)
                if key in self.conn:
                    continue
                disp = inst.ip.dispositions().get(p.name)
                k = disp["kind"] if disp else "?"
                if k == "export" and key in self.export_pin:
                    self.conn[key] = self.export_pin[key]
                elif k == "iface" and key in self.export_pin:
                    self.conn[key] = self.export_pin[key]           # expose：接口原样引到顶层
                elif k == "iface":
                    itf = imap.get(p.name, ("?", ""))[0]
                    if self.used_ifaces.get(f"{inst.name}.{itf}") != "expose":
                        bad.setdefault((inst.name, itf), []).append(p.name)
                elif k in ("clk", "rst", "domain_clk", "domain_rst", "irq"):
                    continue                    # 设计时已经报过
                else:
                    self.conn[key] = ""
                    if k == "?" and p.dir == "input":
                        self.diags.error("PORT_NODEST", f"{inst.name}.{p.name} 是输入，IP 描述里没有任何安排",
                                         inst=inst.name, port=p.name)
        for (name, itf), ports in bad.items():
            ref = f"{name}.{itf}"
            if ref in self.used_ifaces:
                self.diags.error("PORT_UNCONNECTED", f"{ref} 的这些端口没有连上（这条连接展开时出了错）: "
                                 f"{', '.join(ports)}", inst=name, iface=itf)
            else:
                self.diags.error("IFACE_UNCONNECTED", f"{ref} 接口没有连接；不用的话写在实例的 unused 里，"
                                 f"要原样引到顶层写在 expose 里", inst=name, iface=itf)

    def _final_pins(self):
        for title, lines in self.glue:
            for ln in lines:                         # 生成的 assign 不能驱动自己（详细化工具查不出这种错）
                m = re.match(r"\s*assign\s+(\w+)\s*=\s*(.+);\s*$", ln)
                if m and re.search(r"(?<![\w$])" + re.escape(m.group(1)) + r"(?![\w$])", m.group(2)):
                    self.diags.error("GLUE_LOOP", f"生成的逻辑里 {m.group(1)} 又驱动自己：{ln.strip()}")
        for name, p in self.pins.items():
            if not p.dir:
                self.diags.error("PIN_DIR", f"顶层引脚 {name} 没有方向", pin=name)
            if not is_ident(name):
                self.diags.error("PIN_NAME", f"顶层引脚名 {name!r} 不是合法的 Verilog 标识符", pin=name)

    # ---------------------------------------------------------------- 对外摘要
    def sig_ends(self, lk: dict) -> tuple:
        """一条信号级连线的 (驱动端, 接收端)：按端口方向来，不看书写顺序。
        soc.yaml 里两端写反了、或者同名自动连是从接收侧那一头起算的，文档和视图里都按驱动 -> 接收写。"""
        def is_out(ref: str) -> bool:
            if ref.startswith("top:"):
                p = self.pins.get(ref[4:])
                return p is not None and p.dir == "output"
            name, port = ref.split(".", 1)
            inst = self.d.instances.get(name)
            return inst is not None and inst.ip is not None and inst.port_dir(port) == "output"
        a, b = lk["from"], lk["to"]
        return (b, a) if is_out(b) and not is_out(a) else (a, b)

    def bus_summary(self) -> list:
        return self.buses

    def conn_expr(self, inst: str, port: str):
        return self.conn.get((inst, port))
