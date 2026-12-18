"""design.py — 设计描述（soc.yaml）的加载与绑定。

设计描述是唯一的"事实来源"：实例、外部引脚组、成组连接、时钟域、地址、中断。
GUI 只是这份文件的可视化编辑器，命令行和脚本也可以直接改它。

    project: demo                    # 工程名
    top: soc_top                     # 顶层模块名
    sync_groups: [[core, bus, apb]]  # 同频同相的时钟域（这些域之间不算跨时钟域）
    instances:
      - {ip: ChipTop, name: u_chiptop, clocks: {clock_clock: core}}   # 实例：IP + 参数 + 时钟域绑定
    external:                        # 顶层引脚组：一组引脚充当一个总线接口
      - {name: dbg, proto: axi, profile: axi3, role: master, naming: {prefix: dbg_}}
    connections:                     # 成组连接：主侧接口 -> 从侧接口，连一次展开全部信号
      - {m: u_chiptop.axi4_mem_0, s: u_xbar.m0}
      - {m: u_xbar.s1, s: u_apb_bridge.axi, window: {base: 0x10000000, size: 0x50000000}}
      - {m: u_apb_bridge.apb, s: u_dw_ssi.apb, base: 0x10040000}
    irqs:
      - {src: u_dw_ssi.irq, pin: irq_spi}
"""
import re
from dataclasses import dataclass
from pathlib import Path

from . import catalog as cat
from . import vparse
from .diag import Diags

VERILOG_KEYWORDS = frozenset("""
always and assign automatic begin buf bufif0 bufif1 case casex casez cell cmos config deassign
default defparam design disable edge else end endcase endconfig endfunction endgenerate endmodule
endprimitive endspecify endtable endtask event for force forever fork function generate genvar
highz0 highz1 if ifnone incdir include initial inout input instance integer join large liblist
library localparam macromodule medium module nand negedge nmos nor noshowcancelled not notif0
notif1 or output parameter pmos posedge primitive pull0 pull1 pulldown pullup pulsestyle_onevent
pulsestyle_ondetect rcmos real realtime reg release repeat rnmos rpmos rtran rtranif0 rtranif1
scalared showcancelled signed small specify specparam strong0 strong1 supply0 supply1 table task
time tran tranif0 tranif1 tri tri0 tri1 triand trior trireg unsigned use uwire vectored wait wand
weak0 weak1 while wire wor xnor xor
""".split())

IDENT_RX = re.compile(vparse.IDENT)
TOP_KEYS = {"project", "top", "title", "note", "catalog", "sync_groups", "instances", "external",
            "connections", "irqs", "gui",
            "rb_groups", "rb_conns", "dft_conns", "dbg", "io", "io_module", "io_instance"}
INST_KEYS = {"ip", "name", "params", "clocks", "resets", "pins", "unused", "expose", "note"}
EXT_KEYS = {"name", "proto", "profile", "role", "params", "naming", "only", "pins", "ties", "clock", "note"}
CONN_KEYS = {"m", "s", "name", "window", "base", "size", "async", "ties", "note"}
IRQ_KEYS = {"src", "pin", "num", "cpu", "note"}
SIGLINK_KEYS = {"from", "to", "group", "note"}
RB_GROUP_KEYS = {"name", "signals", "note"}
DBG_KEYS = {"src", "pin", "group", "note"}
IO_KEYS = {"group", "pad", "src", "note"}


def parse_int(v):
    """0x.. / 0b.. / 十进制，允许下划线。"""
    if isinstance(v, int):
        return v
    if v is None:
        return None
    try:
        return int(str(v).strip().replace("_", ""), 0)
    except ValueError:
        return None


def hexu(v: int, pad: int = 8) -> str:
    """带下划线的十六进制，例如 0x1004_0000。"""
    s = f"{v:0{pad}X}"
    return "0x" + "_".join(s[i:i + 4] for i in range(0, len(s), 4)) if len(s) > 4 else "0x" + s


def is_ident(s) -> bool:
    return isinstance(s, str) and bool(IDENT_RX.fullmatch(s)) and s not in VERILOG_KEYWORDS


def top_pin(bind) -> str | None:
    """"top:<引脚名>" 绑定（时钟 / 复位直接来自顶层引脚，不经过时钟发生器）里的引脚名；
    不是顶层绑定返回 None。"""
    s = str(bind or "")
    return s[4:] if s.startswith("top:") else None


def render_name(logical: str, style: str) -> str:
    """外部引脚组的引脚名写法：compact = awvalid；split = aw_valid（通道和信号之间加下划线）。"""
    if style != "split":
        return logical
    for ch in ("aw", "ar", "w", "b", "r"):
        if logical.startswith(ch) and len(logical) > len(ch):
            return f"{ch}_{logical[len(ch):]}"
    return logical


def default_catalog_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "ip_catalog"


@dataclass
class Domain:
    name: str
    inst: str               # 提供该时钟域的实例（一般是 soc_crg）
    clk: str                # 时钟端口名（同时是网络名）
    rst: str | None         # 复位端口名（同时是网络名）
    pol: str                # 复位极性 low / high
    group: str = ""         # 同步组


class Instance:
    """设计里的一个 IP 实例。"""

    def __init__(self, design: "Design", idx: int, spec: dict, diags: Diags):
        if not isinstance(spec, dict):
            diags.error("SPEC", f"第 {idx + 1} 个实例不是映射", inst=f"#{idx + 1}")
            spec = {}
        self.design, self.idx, self.spec = design, idx, spec
        self.name = str(spec.get("name") or "")
        self.ip = None
        self.params: dict = {}
        self.env: dict = {}
        self.clk_bind: dict = {}
        self.rst_bind: dict = {}
        self.pin_alias = {str(k): str(v) for k, v in (spec.get("pins") or {}).items()}
        self.unused = [str(u) for u in spec.get("unused") or []]
        self.expose = [str(x) for x in spec.get("expose") or []]      # 接口原样引到顶层（每个端口一根引脚）
        extra = set(spec) - INST_KEYS
        if extra:
            diags.error("SPEC_KEY", f"实例里有未知字段 {sorted(extra)}（可用：{sorted(INST_KEYS)}）",
                        inst=self.name)
        if not is_ident(self.name):
            diags.error("SPEC_NAME", f"实例名 {self.name!r} 不是合法的 Verilog 标识符")
        try:
            self.ip = design.cat.ip(spec.get("ip"))
        except cat.CatalogError as e:
            diags.error("SPEC_IP", str(e), inst=self.name)
            return
        self.params = {str(k): str(v) for k, v in (spec.get("params") or {}).items()}
        try:
            self.env = self.ip.env(self.params)
        except cat.CatalogError as e:
            diags.error("SPEC_PARAM", str(e), inst=self.name)
            self.env = self.ip.env()
        # ---- 时钟 / 复位绑定：设计里的覆盖 > IP 描述里的推荐默认 ----
        clk_ports = [c["port"] for c in self.ip.clocks]
        rst_ports = [r["port"] for r in self.ip.resets]
        for port, dom in (spec.get("clocks") or {}).items():
            if str(port) not in clk_ports:
                diags.error("SPEC_CLK", f"{self.name}: {port} 不是时钟端口", inst=self.name, port=port)
        for port, dom in (spec.get("resets") or {}).items():
            if str(port) not in rst_ports:
                diags.error("SPEC_RST", f"{self.name}: {port} 不是复位端口", inst=self.name, port=port)
        for c in self.ip.clocks:
            port = c["port"]
            dom = (spec.get("clocks") or {}).get(port) or c.get("domain")
            if not dom:
                diags.error("CLK_UNBOUND", f"{self.name}: 时钟端口 {port} 没有绑定时钟域"
                                            f"（在实例的 clocks 里写 {port}: <域名>）", inst=self.name, port=port)
            else:
                self.clk_bind[port] = str(dom)
        for r in self.ip.resets:
            port = r["port"]
            dom = (spec.get("resets") or {}).get(port) or r.get("domain")
            if not dom:
                diags.error("RST_UNBOUND", f"{self.name}: 复位端口 {port} 没有绑定时钟域"
                                           f"（在实例的 resets 里写 {port}: <域名>）", inst=self.name, port=port)
            else:
                self.rst_bind[port] = str(dom)
        for u in self.unused:
            if not any(i.name == u for i in self.ip.interfaces):
                diags.error("SPEC_IFACE", f"{self.name}: IP 没有 {u} 这个接口", inst=self.name, iface=u)
        for x in self.expose:
            if not any(i.name == x for i in self.ip.interfaces):
                diags.error("SPEC_IFACE", f"{self.name}: IP 没有 {x} 这个接口", inst=self.name, iface=x)
            if x in self.unused:
                diags.error("SPEC_IFACE", f"{self.name}: 接口 {x} 不能同时写在 unused 和 expose 里",
                            inst=self.name, iface=x)
        port_names = {p.name for p in self.ip.mod.ports}
        for port in self.pin_alias:
            if port not in port_names:
                diags.error("SPEC_PIN", f"{self.name}: pins 里的端口 {port} 不存在", inst=self.name)
        for port, dom in {**self.clk_bind, **self.rst_bind}.items():
            pin = top_pin(dom)
            if pin:                                    # 直接来自顶层引脚（不经过时钟发生器）
                if not is_ident(pin):
                    diags.error("SPEC_CLK", f"{self.name}: {port} 绑定的顶层引脚名 {pin!r} 不是合法标识符",
                                inst=self.name, port=port)
                continue
            if dom not in design.domains and dom not in design._pending_domains:
                diags.error("DOM_UNKNOWN", f"{self.name}: 时钟域 {dom} 不存在（没有时钟发生器提供这个域）",
                            inst=self.name, port=port)

    @staticmethod
    def top_pin(bind) -> str | None:
        return top_pin(bind)

    def width(self, port: str):
        return self.ip.width(port, self.env) if self.ip else None

    def port_dir(self, port: str) -> str:
        return self.ip.port(port).dir

    def ref(self, iface: str) -> str:
        return f"{self.name}.{iface}"


class ExtFace:
    """外部引脚组：顶层上的一组引脚，合起来充当一个总线接口。"""

    def __init__(self, design: "Design", spec: dict, diags: Diags):
        if not isinstance(spec, dict):
            diags.error("SPEC", "外部引脚组不是映射", ext=f"#{spec!r}")
            spec = {}
        self.spec = spec
        self.name = str(spec.get("name") or "")
        extra = set(spec) - EXT_KEYS
        if extra:
            diags.error("SPEC_KEY", f"外部引脚组里有未知字段 {sorted(extra)}（可用：{sorted(EXT_KEYS)}）",
                        ext=self.name)
        if not is_ident(self.name):
            diags.error("SPEC_NAME", f"外部引脚组名 {self.name!r} 不是合法的 Verilog 标识符")
        try:
            self.proto = design.cat.protocol(spec.get("proto"))
        except cat.CatalogError as e:
            diags.error("SPEC_PROTO", str(e), ext=self.name)
            self.proto = design.cat.protocol("axi")
        self.role = spec.get("role", "master")
        if self.role not in ("master", "slave"):
            diags.error("SPEC_ROLE", f"外部引脚组 {self.name}: role 必须是 master 或 slave", ext=self.name)
            self.role = "master"
        self.profile = spec.get("profile", "custom")
        if self.profile != "custom" and self.proto.fields(self.profile) is None:
            diags.error("SPEC_PROFILE", f"协议 {self.proto.name} 没有版本档 {self.profile}", ext=self.name)
        self.params = dict(self.proto.params)
        for k, v in (spec.get("params") or {}).items():
            if k not in self.params:
                diags.error("SPEC_PARAM", f"外部引脚组 {self.name}: 协议 {self.proto.name} 没有参数 {k}",
                            ext=self.name)
            self.params[k] = str(v)
        self.clock = spec.get("clock")           # 所属时钟域（CDC 检查、AHB 译码逻辑的时钟）
        if self.clock is not None:
            self.clock = str(self.clock)
        naming = spec.get("naming") or {}
        prefix = str(naming.get("prefix", f"{self.name}_"))
        suffix = str(naming.get("suffix", ""))
        style = str(naming.get("style", "compact"))
        only = spec.get("only")
        self.sig: dict = {}
        self.ties = {str(k): v for k, v in (spec.get("ties") or {}).items()}
        for s in self.proto.signals:
            req = self.proto.required(s, self.profile)
            want = (s.n in only) if only is not None else bool(req) or (req is None and not s.when)
            if not want:
                continue
            pin = (spec.get("pins") or {}).get(s.n) or prefix + render_name(s.n, style) + suffix
            self.sig[s.n] = str(pin)
        for lg in (spec.get("pins") or {}):
            if lg not in self.sig:
                diags.error("SPEC_SIG", f"外部引脚组 {self.name}: pins 里的 {lg} 不在引出的信号里",
                            ext=self.name)
        for lg in self.ties:
            if lg not in self.proto.by_name:
                diags.error("SPEC_SIG", f"外部引脚组 {self.name}: ties 里的 {lg} 不是协议信号", ext=self.name)
        if not self.sig:
            diags.error("SPEC_EXT", f"外部引脚组 {self.name} 没有任何引脚", ext=self.name)

    def ref(self) -> str:
        return self.name


class BFace:
    """绑定到一个具体端点上的接口：IP 实例的某个接口，或一个外部引脚组。"""

    def __init__(self, design: "Design", ref: str, inst: Instance | None = None, iface=None,
                 ext: ExtFace | None = None):
        self.design, self.ref = design, ref
        self.inst, self.iface, self.ext = inst, iface, ext
        if ext is not None:
            self.proto, self.role, self.profile = ext.proto, ext.role, ext.profile
            self.sig, self.ties = ext.sig, ext.ties
        else:
            self.proto = inst.ip.protocol(iface)
            self.role, self.profile = iface.role, iface.profile
            self.sig, self.ties = iface.sig, iface.ties

    @property
    def is_ext(self) -> bool:
        return self.ext is not None

    @property
    def fields(self) -> dict:
        return self.proto.fields(self.profile) or {}

    def short(self) -> str:
        """生成网络名用的短名：外部组用组名；IP 实例用"实例名(去掉 u_)_接口名"。"""
        if self.is_ext:
            return self.ext.name
        n = self.inst.name[2:] if self.inst.name.startswith("u_") else self.inst.name
        return f"{n}_{self.iface.name}"

    def has(self, lg: str) -> bool:
        return lg in self.sig

    def port(self, lg: str) -> str:
        return self.sig.get(lg)

    def width(self, lg: str):
        """这个端点上某个逻辑信号的位宽（外部引脚组按协议表达式算）。"""
        if lg not in self.sig:
            return None
        if self.is_ext:
            s = self.proto.by_name[lg]
            return vparse.eval_int(s.w, self.penv()) if s.w else 1
        return self.inst.width(self.sig[lg])

    def drives(self, lg: str) -> bool:
        """该端点是否驱动这个逻辑信号。sel / mux / ready / bus 类型的信号由引擎的译码逻辑驱动。"""
        s = self.proto.by_name[lg]
        if s.d == "bus":
            return False
        if s.sel:
            return self.role == "master"
        return (self.role == "master") == (s.d == "req")

    def penv(self) -> dict:
        """协议参数取值：显式给的 > 按端口位宽推出来的 > 协议默认值。"""
        explicit = self.ext.params if self.is_ext else dict(self.iface.params)
        env = dict(self.proto.params)
        derived = {}
        for k, lgs in (("DATA_W", ("wdata", "rdata", "hwdata", "hrdata", "pwdata", "prdata")),
                       ("ADDR_W", ("awaddr", "araddr", "haddr", "paddr")),
                       ("ID_W", ("awid", "arid", "wid", "bid", "rid"))):
            if k in explicit:
                continue
            for lg in lgs:
                if lg in self.sig:
                    w = self.width(lg)
                    if w:
                        derived[k] = w
                        break
        env.update(derived)
        env.update(explicit)
        env.update(self.fields)
        return env

    def domain(self):
        """该接口所属的时钟域（不知道时返回 None）。"""
        if self.is_ext:
            return self.ext.clock
        port = self.iface.clock
        return self.inst.clk_bind.get(port) if port else None

    def label(self) -> str:
        return f"{self.proto.title}/{self.profile}" if self.profile != "custom" else self.proto.title


@dataclass
class Connection:
    idx: int
    spec: dict
    m: str
    s: str

    @property
    def base(self):
        return parse_int(self.spec.get("base"))

    @property
    def size(self):
        return parse_int(self.spec.get("size"))

    @property
    def window(self):
        w = self.spec.get("window")
        if not w:
            return None
        return parse_int(w.get("base")), parse_int(w.get("size"))

    @property
    def tag(self) -> str:
        return str(self.spec.get("name") or f"c{self.idx + 1}")


@dataclass
class IrqWire:
    src: str                 # "u_x.irq"
    pin: str | None          # None = 自动命名
    inst: str
    irq: str
    num: int | None = None   # CPU 中断号（可编辑）
    cpu: str | None = None   # 送给哪个 CPU 实例
    note: str = ""


@dataclass
class SigLink:
    """信号级点对点连接：RB_CTL / DFT 这类"一根一根信号"的连线。
    a / b 是端点，写成 实例.端口 或 top:顶层引脚；from 是驱动侧，to 是接收侧。"""
    section: str             # "rb" | "dft"
    a: str
    b: str
    group: str = ""
    note: str = ""
    auto: bool = False       # 同名自动匹配出来的


@dataclass
class DbgWire:
    """维测信号：直接引到顶层引脚，带分组标签。"""
    src: str                 # "u_x.pc"
    pin: str | None
    group: str = ""
    note: str = ""


@dataclass
class IoPad:
    """IO 视图条目：小 IP 的端口经伪 IO 模块送到顶层 PAD。"""
    src: str                 # "u_uart.uart_txd"
    pad: str                 # 顶层 PAD 引脚名
    group: str = ""
    note: str = ""


class Design:
    def __init__(self, path, catalog=None):
        self.path = Path(path).resolve()
        self.diags = Diags()
        self._pending_domains: set = set()
        self.instances: dict[str, Instance] = {}
        self.insts: list[Instance] = []
        self.externals: dict[str, ExtFace] = {}
        self.domains: dict[str, Domain] = {}
        self.connections: list[Connection] = []
        self.irqs: list[IrqWire] = []
        self.rb_groups: list[dict] = []
        self.rb_conns: list[SigLink] = []
        self.dft_conns: list[SigLink] = []
        self.dbg: list[DbgWire] = []
        self.io: list[IoPad] = []
        self.io_module, self.io_instance = "soc_io", "u_io"
        self.sync_groups: list = []
        self.gui: dict = {}
        self.name, self.top, self.title, self.note = "soc", "soc_top", "soc", ""
        self.data: dict = {}
        if catalog is None:
            c = cat.load_yaml(self.path).get("catalog")
            catalog = cat.Catalog.cached((self.path.parent / c).resolve() if c else default_catalog_dir())
        self.cat = catalog
        self._load()

    def _load(self):
        diags = self.diags
        data = cat.load_yaml(self.path)
        if not isinstance(data, dict):
            diags.error("SPEC", f"{self.path}: 顶层必须是一个映射")
            return
        self.data = data
        extra = set(data) - TOP_KEYS
        if extra:
            diags.error("SPEC_KEY", f"设计描述里有未知字段 {sorted(extra)}（可用：{sorted(TOP_KEYS)}）")
        self.name = str(data.get("project") or self.path.parent.name)
        self.top = str(data.get("top") or f"soc_top_{self.name}")
        self.title = str(data.get("title") or self.name)
        self.note = str(data.get("note") or "")
        if not is_ident(self.top):
            diags.error("SPEC_NAME", f"顶层模块名 {self.top!r} 不是合法的 Verilog 标识符")
        self.sync_groups = [list(g) for g in data.get("sync_groups") or []]
        self.gui = data.get("gui") or {}
        diags.extend(self.cat.diags)
        # 时钟域由"提供域的 IP"给出（一般是 soc_crg）：先把域名预告出来，实例绑定时才能检查
        for spec in data.get("instances") or []:
            try:
                ip = self.cat.ip(spec.get("ip"))
                self._pending_domains.update(d["name"] for d in ip.domains)
            except (cat.CatalogError, AttributeError, TypeError):
                pass
        for idx, spec in enumerate(data.get("instances") or []):
            inst = Instance(self, idx, spec, diags)
            if inst.name in self.instances:
                diags.error("SPEC_NAME", f"实例名重复: {inst.name}", inst=inst.name)
                continue
            self.instances[inst.name] = inst
            self.insts.append(inst)
        self._domains()
        for spec in data.get("external") or []:
            ext = ExtFace(self, spec, diags)
            if ext.name in self.externals or ext.name in self.instances:
                diags.error("SPEC_NAME", f"名字重复: {ext.name}", ext=ext.name)
                continue
            self.externals[ext.name] = ext
        owner: dict = {}
        for ext in self.externals.values():
            for lg, pin in ext.sig.items():
                if pin in owner:
                    diags.error("PIN_DUP", f"顶层引脚 {pin} 在 {owner[pin]} 和 {ext.name} 里重复",
                                ext=ext.name, pin=pin)
                owner[pin] = ext.name
                if not is_ident(pin):
                    diags.error("SPEC_NAME", f"顶层引脚名 {pin!r} 不是合法的 Verilog 标识符", ext=ext.name)
        for idx, spec in enumerate(data.get("connections") or []):
            if not isinstance(spec, dict):
                diags.error("SPEC_CONN", f"第 {idx + 1} 个连接不是映射", conn=f"c{idx + 1}")
                continue
            extra_k = set(spec) - CONN_KEYS
            if extra_k:
                diags.error("SPEC_KEY", f"连接里有未知字段 {sorted(extra_k)}（可用：{sorted(CONN_KEYS)}）",
                            conn=f"c{idx + 1}")
            m, s = spec.get("m"), spec.get("s")
            if not m or not s:
                diags.error("SPEC_CONN", "连接需要 m（主侧）和 s（从侧）", conn=f"c{idx + 1}")
                continue
            self.connections.append(Connection(idx, spec, str(m), str(s)))
        for spec in data.get("irqs") or []:
            if not isinstance(spec, dict) or set(spec) - IRQ_KEYS:
                diags.error("SPEC_IRQ", f"中断条目只能有 src / pin / num / cpu / note: {spec!r}")
                continue
            src = str(spec.get("src") or "")
            if "." not in src:
                diags.error("SPEC_IRQ", f"中断的 src {src!r} 应写成 实例.中断名")
                continue
            pin = spec.get("pin")
            if pin is not None and not is_ident(str(pin)):
                diags.error("SPEC_IRQ", f"中断引脚名 {pin!r} 不是合法标识符")
            inst_name, irq = src.split(".", 1)
            num = spec.get("num")
            if num is not None and not isinstance(num, bool):
                try:
                    num = int(str(num), 0)
                except ValueError:
                    diags.error("SPEC_IRQ", f"中断 {src} 的编号 {num!r} 不是整数")
                    num = None
                if num is not None and num < 0:
                    diags.error("SPEC_IRQ", f"中断 {src} 的编号不能是负数（{num}）")
                    num = None
            else:
                num = None
            cpu = spec.get("cpu")
            if cpu is not None:
                cpu = str(cpu)
                if cpu not in self.instances:
                    diags.error("SPEC_IRQ", f"中断 {src} 归属的 CPU 实例 {cpu!r} 不存在", inst=cpu)
                    cpu = None
            self.irqs.append(IrqWire(src, str(pin) if pin else None, inst_name, irq, num, cpu,
                                     str(spec.get("note") or "")))
        seen_num: dict = {}
        for w in self.irqs:
            if w.num is None:
                continue
            k = (w.cpu or "", w.num)
            if k in seen_num:
                diags.error("IRQ_NUM_DUP", f"中断 {w.src} 和 {seen_num[k]} 用了同一个中断号 {w.num}", inst=w.inst)
            else:
                seen_num[k] = w.src
        self._load_views(data)

    # ---- 其余视图的连线数据（RB / DFT / 维测 / IO）----
    def _sigref(self, ref, code: str, where: str):
        """校验信号端点：实例.端口 或 top:顶层引脚。"""
        s = str(ref or "")
        if s.startswith("top:"):
            pin = s[4:]
            if not is_ident(pin):
                self.diags.error(code, f"{where}: 顶层引脚名 {pin!r} 不是合法标识符")
                return None
            return s
        if "." not in s:
            self.diags.error(code, f"{where}: 信号端点 {s!r} 应写成 实例.端口 或 top:引脚名")
            return None
        inst_name, port = s.split(".", 1)
        inst = self.instances.get(inst_name)
        if inst is None:
            self.diags.error(code, f"{where}: 实例 {inst_name!r} 不存在", inst=inst_name)
            return None
        if inst.ip is None:
            return None
        if port not in {p.name for p in inst.ip.mod.ports}:
            self.diags.error(code, f"{where}: {inst_name} 没有端口 {port}", inst=inst_name, port=port)
            return None
        return s

    def _load_views(self, data: dict):
        diags = self.diags
        self.io_module = str(data.get("io_module") or "soc_io")
        self.io_instance = str(data.get("io_instance") or "u_io")
        if not is_ident(self.io_module):
            diags.error("SPEC_IO", f"io_module {self.io_module!r} 不是合法标识符")
        if not is_ident(self.io_instance):
            diags.error("SPEC_IO", f"io_instance {self.io_instance!r} 不是合法标识符")
        if self.io_instance in self.instances or self.io_instance in self.externals:
            diags.error("SPEC_IO", f"io_instance 名字 {self.io_instance!r} 和已有实例 / 外部引脚组重复")
        if data.get("io"):
            # 伪模块会写成 rtl/modules/<io_module>.v：和顶层或某个 IP 的模块重名，就会覆盖那个文件
            owners = {self.top: f"顶层模块 {self.top}"}
            for inst in self.insts:
                if inst.ip is not None:
                    owners.setdefault(inst.ip.name, f"IP 模块 {inst.ip.name}（实例 {inst.name}）")
            if self.io_module in owners:
                diags.error("SPEC_IO", f"io_module {self.io_module!r} 和 {owners[self.io_module]} 重名，"
                                        f"换一个模块名（默认 soc_io）")
        names: set = set()
        for idx, spec in enumerate(data.get("rb_groups") or []):
            where = f"rb_groups 第 {idx + 1} 条"
            if not isinstance(spec, dict) or set(spec) - RB_GROUP_KEYS:
                diags.error("SPEC_RB", f"{where}: RB 分组条目只能有 name / signals / note: {spec!r}")
                continue
            name = str(spec.get("name") or "")
            sigs = spec.get("signals")
            if sigs is None:
                sigs = []
            if not isinstance(sigs, list) or any(not isinstance(x, str) or not x for x in sigs):
                diags.error("SPEC_RB", f"{where}: signals 要写成端口名的列表（{name + ': ' if name else ''}"
                                        f"[cfg_en, cfg_mode]）")
                sigs = [x for x in sigs if isinstance(x, str)] if isinstance(sigs, list) else []
            if not name:
                diags.error("SPEC_RB", f"{where}: 分组要有名字")
            elif name in names:
                diags.error("SPEC_RB", f"{where}: 分组名 {name!r} 重复")
            names.add(name)
            self.rb_groups.append({"name": name, "signals": [str(x) for x in sigs],
                                   "note": str(spec.get("note") or "")})
        for key, out, section, code in (("rb_conns", self.rb_conns, "rb", "SPEC_RB"),
                                        ("dft_conns", self.dft_conns, "dft", "SPEC_DFT")):
            for idx, spec in enumerate(data.get(key) or []):
                where = f"{key} 第 {idx + 1} 条"
                if not isinstance(spec, dict) or set(spec) - SIGLINK_KEYS:
                    diags.error(code, f"{where}: 条目只能有 from / to / group / note: {spec!r}")
                    continue
                a = self._sigref(spec.get("from"), code, where)
                b = self._sigref(spec.get("to"), code, where)
                if not a or not b:
                    continue
                if a == b:
                    diags.error(code, f"{where}: 两端是同一个端口 {a}")
                    continue
                out.append(SigLink(section, a, b, str(spec.get("group") or ""), str(spec.get("note") or "")))
        # 分组里写的信号名：要么是某个寄存器块上的端口，要么出现在显式连线里（写错了只是标签打不上，警告）
        known = {p.name for i in self.insts if i.ip is not None and i.ip.category == "rb" for p in i.ip.mod.ports}
        known |= {ref.split(".", 1)[1] for lk in self.rb_conns for ref in (lk.a, lk.b) if not ref.startswith("top:")}
        for g in self.rb_groups:
            for s in g["signals"]:
                if s not in known:
                    diags.warn("RB_GROUP", f"RB 分组 {g['name']} 的信号 {s}：寄存器块上没有这个端口，"
                                            f"这个标签打不到任何行上")
            if g["name"] and not g["signals"]:
                diags.info("RB_GROUP", f"RB 分组 {g['name']} 里还没有信号")
        seen_dbg: set = set()
        for idx, spec in enumerate(data.get("dbg") or []):
            where = f"dbg 第 {idx + 1} 条"
            if not isinstance(spec, dict) or set(spec) - DBG_KEYS:
                diags.error("SPEC_DBG", f"{where}: 条目只能有 src / pin / group / note: {spec!r}")
                continue
            src = self._sigref(spec.get("src"), "SPEC_DBG", where)
            if not src or src.startswith("top:"):
                if src:
                    diags.error("SPEC_DBG", f"{where}: src 必须是 实例.端口")
                continue
            if src in seen_dbg:               # 同一根信号写两条：视图里会出现两行同名的行，连线也对不上
                diags.error("SPEC_DBG", f"{where}: {src} 已经在前面写过一条维测了")
                continue
            seen_dbg.add(src)
            pin = spec.get("pin")
            if pin is not None and not is_ident(str(pin)):
                diags.error("SPEC_DBG", f"{where}: 引脚名 {pin!r} 不是合法标识符")
                pin = None
            self.dbg.append(DbgWire(src, str(pin) if pin else None, str(spec.get("group") or ""),
                                    str(spec.get("note") or "")))
        for idx, spec in enumerate(data.get("io") or []):
            where = f"io 第 {idx + 1} 条"
            if not isinstance(spec, dict) or set(spec) - IO_KEYS:
                diags.error("SPEC_IO", f"{where}: 条目只能有 group / pad / src / note: {spec!r}")
                continue
            src = self._sigref(spec.get("src"), "SPEC_IO", where)
            if not src or src.startswith("top:"):
                if src:
                    diags.error("SPEC_IO", f"{where}: src 必须是 实例.端口")
                continue
            pad = spec.get("pad")
            if not pad or not is_ident(str(pad)):
                diags.error("SPEC_IO", f"{where}: pad 引脚名 {pad!r} 不是合法标识符")
                continue
            self.io.append(IoPad(src, str(pad), str(spec.get("group") or ""), str(spec.get("note") or "")))
        pads = [p.pad for p in self.io]
        for pad in {x for x in pads if pads.count(x) > 1}:
            diags.error("SPEC_IO", f"IO 条目里 PAD 引脚名 {pad} 重复", pin=pad)
        srcs = [p.src for p in self.io]
        for src in {x for x in srcs if srcs.count(x) > 1}:
            diags.error("SPEC_IO", f"端口 {src} 写了多条 IO：一个端口只能引到一个 PAD")

    def _domains(self):
        for inst in self.insts:
            if inst.ip is None:
                continue
            for dom in inst.ip.domains:
                name = dom["name"]
                if name in self.domains:
                    diags.error("DOM_DUP", f"时钟域 {name} 被多个实例提供", inst=inst.name)
                    continue
                self.domains[name] = Domain(name, inst.name, dom["clk"], dom.get("rst"),
                                            dom.get("pol", "low"))
        listed = set()
        for gi, group in enumerate(self.sync_groups):
            for n in group:
                if n in listed:
                    self.diags.error("DOM_GROUP", f"时钟域 {n} 出现在两个同步组里")
                listed.add(n)
                if n not in self.domains:
                    self.diags.warn("DOM_GROUP", f"sync_groups 里的时钟域 {n} 不存在（设计里没有这个域）")
                else:
                    self.domains[n].group = f"g{gi}"
        for dom in self.domains.values():
            if not dom.group:
                dom.group = dom.name

    def bface(self, ref: str):
        """"实例.接口名" 或外部引脚组名 -> BFace；写错时记一条诊断并返回 None。"""
        ref = str(ref).strip()
        if ref in self.externals:
            return BFace(self, ref, ext=self.externals[ref])
        if "." not in ref:
            self.diags.error("CONN_REF", f"连接端点 {ref!r} 写不出来源：应写成 实例.接口名，或外部引脚组名")
            return None
        inst_name, iface_name = ref.split(".", 1)
        inst = self.instances.get(inst_name)
        if inst is None or inst.ip is None:
            self.diags.error("CONN_REF", f"连接端点 {ref!r}: 没有实例 {inst_name}")
            return None
        try:
            iface = inst.ip.iface(iface_name)
        except cat.CatalogError:
            self.diags.error("CONN_REF", f"{inst_name}（{inst.ip.name}）没有接口 {iface_name}")
            return None
        return BFace(self, ref, inst=inst, iface=iface)

    def check_sync(self, bf_m: BFace, bf_s: BFace):
        """两个接口是否在同一个同步组；跨组时返回 "域A -> 域B"，否则 None。"""
        return self.check_sync_dom(bf_m.domain(), bf_s.domain())

    def check_sync_dom(self, a, b):
        """两个时钟域是否在同一个同步组（上面那个的域名版，信号级连接也用它）。
        直接来自顶层引脚的时钟（top:...）不知道和谁同频，不参与判断。"""
        for dom in (a, b):
            if dom and not top_pin(dom) and dom not in self.domains:
                self.diags.error("DOM_UNKNOWN", f"时钟域 {dom} 不存在（没有时钟发生器提供这个域）")
                return None
        if not a or not b or a == b or top_pin(a) or top_pin(b):
            return None
        if self.domains[a].group == self.domains[b].group:
            return None
        return f"{a} -> {b}"

    def reset_active(self, dom: str):
        """复位有效时的表达式（时序逻辑的异步复位用）。没有复位时返回 None。"""
        d = self.domains[dom]
        if d.rst is None:
            return None
        return f"!{d.rst}" if d.pol == "low" else d.rst

    def reset_edge(self, dom: str):
        """复位边沿：negedge / posedge <网络名>。"""
        d = self.domains[dom]
        if d.rst is None:
            return None
        return f"{'negedge' if d.pol == 'low' else 'posedge'} {d.rst}"

    def domain_summary(self) -> list:
        return [{"name": d.name, "clk": d.clk, "rst": d.rst, "pol": d.pol, "group": d.group, "inst": d.inst}
                for d in self.domains.values()]
