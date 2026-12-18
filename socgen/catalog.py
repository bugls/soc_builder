"""catalog.py — 协议库与 IP 库：加载、接口自动识别、IP 描述导入。

IP 库是文件形式：ip_catalog/
    protocols.yaml      协议库（AXI / AHB / APB 三族 + 版本档 + 自定义成组接口）
    user.yaml           import --bundle 自动生成的自定义成组接口（可选）
    ip/<IP>.yaml        每个 IP 一份描述
    shells/<IP>.v       空壳（只有端口）
    glue/*.vh           可选的粘合逻辑模板

IP 描述里的接口保存的是"显式端口映射"（逻辑信号 -> 端口名）。import 只负责按端口
自动识别出这张映射，之后可以手改；生成 RTL 时只认映射，不依赖自动识别。
"""
import dataclasses
import hashlib
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from . import vparse
from .diag import Diags


class CatalogError(Exception):
    pass


# ----------------------------------------------------------------------------
# YAML 小工具（统一 UTF-8 + LF）
# ----------------------------------------------------------------------------
def load_yaml(path) -> dict:
    p = Path(path)
    if not p.is_file():
        raise CatalogError(f"找不到文件: {p}")
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise CatalogError(f"{p}: YAML 语法错误: {e}") from e
    return data or {}


def dump_yaml(data) -> str:
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=200, default_flow_style=False)


def write_text(path, text: str):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8", newline="\n")


# ----------------------------------------------------------------------------
# 协议库
# ----------------------------------------------------------------------------
@dataclass
class Signal:
    n: str                      # 逻辑信号名
    d: str                      # req 主->从 / rsp 从->主 / bus 总线级
    w: str | None = None        # 位宽表达式（大写名 = 版本档字段）
    when: str | None = None     # 版本档条件
    opt: bool = False           # 协议里本身可选
    tie: str | None = None      # 只有接收端时的默认值表达式，或 "ones"
    adapt: tuple = ()           # 位宽不同时允许的适配: lsb_slice / zero_ext
    narrow: str | None = None   # 低位切片丢信息的级别: warn / ok
    sel: bool = False           # shared: 由译码产生的片选
    mux: bool = False           # shared: 每个从设备一根，引擎选择后回主端
    ready: bool = False         # shared: 每个从设备一根，引擎相与后生成 bus 信号


class Protocol:
    def __init__(self, name: str, data: dict):
        self.name = name
        self.title = data.get("title", name)
        self.kind = data.get("kind", "bus")
        if self.kind not in ("bus", "shared", "user"):
            raise CatalogError(f"协议 {name}: kind 只能是 bus / shared / user")
        self.params = dict(data.get("params") or {})
        self.profiles = dict(data.get("profiles") or {})
        self.core = list(data.get("core") or [])
        self.signals: list[Signal] = []
        known = {f.name for f in dataclasses.fields(Signal)}
        for s in data.get("signals") or []:
            extra = set(s) - known
            if extra:
                raise CatalogError(f"协议 {name}: 信号 {s.get('n')} 有未知字段 {sorted(extra)}")
            if s.get("d") not in ("req", "rsp", "bus"):
                raise CatalogError(f"协议 {name}: 信号 {s.get('n')} 的 d 只能是 req / rsp / bus")
            self.signals.append(Signal(**s))
        self.by_name = {s.n: s for s in self.signals}
        for n in self.core:
            if n not in self.by_name:
                raise CatalogError(f"协议 {name}: core 信号 {n} 不在信号表里")

    @property
    def family(self) -> str:
        return self.name.split(":", 1)[-1]

    def fields(self, profile: str | None) -> dict | None:
        """版本档字段；profile 为 custom/未知时返回 None。"""
        return self.profiles.get(profile or "")

    def required(self, sig: Signal, profile: str):
        """该版本档下这个信号是否应当存在。可选信号、custom 版本档不算"应当存在"（False）；
        信号带条件而版本档未知时返回 None（不做判断）。"""
        if profile == "custom":
            return None
        if sig.opt:
            return False
        if not sig.when:
            return True
        env = self.fields(profile)
        if env is None:
            return None
        return bool(vparse.eval_int(sig.when, env))

    def label(self, profile: str | None) -> str:
        return f"{self.title}/{profile}" if profile and profile != "custom" else f"{self.title}"


# ----------------------------------------------------------------------------
# IP 描述
# ----------------------------------------------------------------------------
@dataclass
class Iface:
    name: str
    proto: str                     # axi / ahb / apb / user:<名字>
    role: str                      # master / slave
    profile: str = "custom"        # 版本档
    clock: str | None = None       # 该接口所属的时钟端口（CDC 检查用）
    sig: dict = field(default_factory=dict)      # 逻辑信号 -> 端口名
    decode: dict | None = None     # shared 主口: {signal: 端口名, shift: 低位省略的位数}
    ties: dict = field(default_factory=dict)     # 逻辑信号 -> 常量，覆盖协议默认值
    params: dict = field(default_factory=dict)   # 协议参数覆盖（ID_W / ADDR_W / DATA_W ...）
    note: str = ""
    addr: dict | None = None      # 互连从口的地址窗口 -> 模块参数：{base: 参数名, limit: 参数名}

    def to_dict(self) -> dict:
        d = {"name": self.name, "proto": self.proto, "profile": self.profile, "role": self.role}
        for k in ("clock", "decode", "sig", "ties", "params", "note", "addr"):
            v = getattr(self, k)
            if v:
                d[k] = v
        return d


_IFACE_KEYS = {"name", "proto", "profile", "role", "clock", "sig", "decode", "ties", "params", "note", "addr"}


def _iface_from_dict(d: dict, ipname: str) -> Iface:
    extra = set(d) - _IFACE_KEYS
    if extra:
        raise CatalogError(f"{ipname}: 接口 {d.get('name')} 有未知字段 {sorted(extra)}")
    if d.get("role") not in ("master", "slave"):
        raise CatalogError(f"{ipname}: 接口 {d.get('name')} 的 role 必须是 master 或 slave")
    return Iface(name=d.get("name"), proto=d["proto"], role=d["role"], profile=d.get("profile", "custom"),
                 clock=d.get("clock"), sig=dict(d.get("sig") or {}), decode=d.get("decode"),
                 ties=dict(d.get("ties") or {}), params=dict(d.get("params") or {}), note=d.get("note", ""),
                 addr=d.get("addr"))


class IP:
    """IP 库里的一个 IP：空壳模块 + 描述。"""

    def __init__(self, cat: "Catalog", name: str, data: dict):
        allowed = {"name", "title", "category", "source", "shell", "rtl", "ports_fp", "params",
                   "interfaces", "clocks", "resets", "interrupts", "domains", "pins", "glue", "signals"}
        extra = set(data) - allowed
        if extra:
            raise CatalogError(f"IP {name}: 描述里有未知字段 {sorted(extra)}")
        self.cat = cat
        self.name = name
        self.path = cat.dir / "ip" / f"{name}.yaml"
        self.title = data.get("title") or name
        self.category = data.get("category", "misc")
        self.source = data.get("source")
        self.rtl = data.get("rtl")
        self.shell = data.get("shell") or f"shells/{name}.v"
        self.ports_fp = data.get("ports_fp")
        shell_path = cat.dir / self.shell
        if not shell_path.is_file():
            raise CatalogError(f"IP {name}: 找不到空壳 {shell_path}")
        self.mod = vparse.read_module(shell_path)
        if self.mod.name != name:
            raise CatalogError(f"IP {name}: 空壳 {self.shell} 里的模块名是 {self.mod.name}")
        if data.get("name") not in (None, name):
            raise CatalogError(f"IP {name}: 描述里的 name 是 {data['name']}")
        self.param_ov = {k: str(v) for k, v in (data.get("params") or {}).items()}
        self.env()                                   # 触发未知参数检查
        self.interfaces = [_iface_from_dict(d, name) for d in data.get("interfaces") or []]
        self.clocks = list(data.get("clocks") or [])
        self.resets = list(data.get("resets") or [])
        self.interrupts = list(data.get("interrupts") or [])
        self.domains = list(data.get("domains") or [])
        self.pins = data.get("pins") or {}
        self.glue = data.get("glue")
        # signals：按信号线一根一根连的端口（RB_CTL / DFT 视图里连到别的 IP 或顶层），默认不导出
        self.signals = list(data.get("signals") or [])
        self._check(diags := Diags())
        self.load_diags = diags

    # ---- 基本访问 ----
    def env(self, override: dict | None = None) -> dict:
        env = self.mod.param_env()
        for k, v in self.param_ov.items():
            if k not in env:
                raise CatalogError(f"IP {self.name}: params 里的 {k} 不是模块参数")
            env[k] = v
        if override:
            for k, v in override.items():
                if k not in env:
                    raise CatalogError(f"IP {self.name}: 实例覆盖了不存在的参数 {k}")
                env[k] = str(v)
        return env

    def port(self, name: str) -> vparse.Port:
        try:
            return self.mod.port(name)
        except vparse.ParseError as e:
            raise CatalogError(f"IP {self.name}: {e}") from e

    def width(self, port: str, env: dict | None = None):
        return self.mod.width(port, env or self.env())

    def iface(self, name: str) -> Iface:
        for i in self.interfaces:
            if i.name == name:
                return i
        raise CatalogError(f"IP {self.name}: 没有接口 {name}")

    def clock_port(self, name: str):
        for c in self.clocks:
            if c.get("port") == name:
                return c
        return None

    def reset_port(self, name: str):
        for r in self.resets:
            if r.get("port") == name:
                return r
        return None

    def iface_port_map(self) -> dict:
        """端口名 -> (接口名, 逻辑信号)。"""
        out = {}
        for itf in self.interfaces:
            for logical, port in itf.sig.items():
                out[port] = (itf.name, logical)
        return out

    def protocol(self, itf: Iface) -> Protocol:
        return self.cat.protocol(itf.proto)

    def sig_width(self, itf: Iface, logical: str, env: dict | None = None):
        """接口上某个逻辑信号的实际位宽（按端口算）。"""
        port = itf.sig.get(logical)
        return self.width(port, env) if port else None

    def _check(self, diags: Diags):
        """检查 IP 描述自洽：引用的端口存在、同一个端口只有一种安排。"""
        names = {p.name for p in self.mod.ports}
        seen = {}                                      # 端口 -> 第一次见到它的地方

        def claim(port, where, required=True):
            if port is None:
                return
            if port not in names:
                if required:
                    diags.error("CAT_PORT", f"{where}: 端口 {port} 不存在", ip=self.name)
            elif port in seen:
                diags.error("CAT_DUPPORT", f"端口 {port} 在 {seen[port]} 和 {where} 里重复出现", ip=self.name)
            seen[port] = where

        for itf in self.interfaces:
            try:
                proto = self.cat.protocol(itf.proto)
            except CatalogError as e:
                diags.error("CAT_PROTO", str(e), ip=self.name, iface=itf.name)
                continue
            if itf.profile != "custom" and proto.fields(itf.profile) is None:
                diags.error("CAT_PROFILE", f"协议 {proto.name} 没有版本档 {itf.profile}",
                            ip=self.name, iface=itf.name)
            for logical, port in itf.sig.items():
                if logical not in proto.by_name:
                    diags.error("CAT_SIG", f"协议 {proto.name} 没有逻辑信号 {logical}",
                                ip=self.name, iface=itf.name)
                claim(port, f"接口 {itf.name}")
            # clock / decode 只是引用别的端口：可以和接口信号、clocks 表重复（例如 paddr 既是
            # APB 地址又是译码来源，aclk 同时属于多个接口）
            if itf.clock and itf.clock not in names:
                diags.error("CAT_PORT", f"接口 {itf.name} 的 clock 指向的端口 {itf.clock} 不存在",
                            ip=self.name, iface=itf.name)
            if itf.decode and itf.decode.get("signal") not in names:
                diags.error("CAT_PORT", f"接口 {itf.name} 的 decode 指向的端口 {itf.decode.get('signal')} 不存在",
                            ip=self.name, iface=itf.name)
            if itf.addr:
                for k in ("base", "limit"):
                    pn = itf.addr.get(k)
                    if pn is not None and pn not in self.mod.param_env():
                        diags.error("CAT_PARAM", f"接口 {itf.name} 的 addr.{k} 指向的参数 {pn} 不存在",
                                    ip=self.name, iface=itf.name)
                if not itf.addr.get("base"):
                    diags.error("CAT_PARAM", f"接口 {itf.name} 的 addr 需要 base（地址窗口起始地址对应的参数名）",
                                ip=self.name, iface=itf.name)
        for group in ("clocks", "resets"):
            for c in getattr(self, group):
                claim(c.get("port"), group)
                if group == "resets" and c.get("pol") not in ("low", "high"):
                    diags.error("CAT_POL", f"复位 {c.get('port')} 的 pol 必须是 low 或 high", ip=self.name)
        for dom in self.domains:
            if not dom.get("name") or not dom.get("clk"):
                diags.error("CAT_DOMAIN", f"时钟域 {dom} 需要 name 和 clk", ip=self.name)
            claim(dom.get("clk"), f"时钟域 {dom.get('name')} 的 clk")
            claim(dom.get("rst"), f"时钟域 {dom.get('name')} 的 rst")
            if dom.get("rst") and "pol" not in dom:
                diags.error("CAT_DOMAIN", f"时钟域 {dom.get('name')} 的 rst 需要 pol（low / high）",
                            ip=self.name)
        for intr in self.interrupts:
            for s in intr.get("sources") or []:
                if s.get("level") not in ("high", "low"):
                    diags.error("CAT_IRQ", f"中断 {intr.get('name')} 的 {s.get('port')} 的 level 必须是 high 或 low",
                                ip=self.name)
                claim(s.get("port"), f"中断 {intr.get('name')}")
        pins = self.pins
        for key in ("export", "tie"):
            for port, val in (pins.get(key) or {}).items():
                claim(port, f"pins.{key}")
                if key == "export" and not val:
                    diags.error("CAT_PIN", f"pins.export 的 {port} 没有引脚名", ip=self.name)
        for key in ("open", "net"):
            for port in pins.get(key) or []:
                claim(port, f"pins.{key}")
        for port in self.signals:
            claim(port, "signals")
        for pin, b in (pins.get("bus") or {}).items():
            bits = b.get("bits")
            if not isinstance(bits, (str, dict)) or (isinstance(bits, str) and "{n}" not in bits):
                diags.error("CAT_PIN", f"pins.bus 的 {pin}: bits 必须是含 {{n}} 的模板，或 {{位号: 端口名}}",
                            ip=self.name)
            for port in (bits.values() if isinstance(bits, dict) else []):
                claim(str(port), f"pins.bus 的 {pin}")
        for rule in pins.get("rules") or []:
            acts = [k for k in rule if k not in ("match", "dir")]
            if "match" not in rule or len(acts) != 1 or acts[0] not in ("open", "float", "net", "export", "tie", "bus"):
                diags.error("CAT_RULE", f"pins.rules 里的 {rule} 需要 match 加且仅加一个动作"
                                         f"（open / net / export / tie / bus）", ip=self.name)
        g = self.glue
        if g:
            if not (self.cat.dir / g.get("file", "")).is_file():
                diags.error("CAT_GLUE", f"粘合逻辑模板 {g.get('file')} 不存在", ip=self.name)
            for pin in g.get("pins") or []:
                if pin.get("dir") not in ("input", "output", "inout") or not pin.get("name"):
                    diags.error("CAT_GLUE", f"粘合逻辑引脚 {pin} 需要 name 和合法的 dir", ip=self.name)
        for name in pins.get("net") or []:
            if not g:
                diags.error("CAT_NET", f"pins.net 里的 {name} 需要有 glue 模板来用这根网络", ip=self.name)

    # ---- 引脚去向 ----
    def dispositions(self) -> dict:
        """每个端口的一个安排。优先级（高到低）：
        接口 > 时钟/复位/时钟域 > export / bus / tie / open / net > rules（正则）
        返回 {端口名: dict(kind=...)}；没安排的端口不出现在结果里。"""
        d = {}

        def put(port, disp, force=False):
            if port is None:
                return
            if force or port not in d:
                d[port] = disp

        for rule in self.pins.get("rules") or []:
            rx = re.compile(rule["match"])
            acts = [k for k in rule if k not in ("match", "dir")]
            if len(acts) != 1 or acts[0] not in ("open", "net", "export", "tie", "bus", "float"):
                raise CatalogError(f"IP {self.name}: pins.rules 里 {rule} 必须有且只有一个动作"
                                   f"（open / float / net / export / tie / bus）")
            act = acts[0]
            for p in self.mod.ports:
                if rule.get("dir") and p.dir != rule["dir"]:
                    continue
                m = rx.search(p.name)
                if not m:
                    continue
                if act == "bus":
                    b = rule["bus"]
                    disp = {"kind": "export_bit", "pin": b["pin"], "bit": int(m.group(1)), "dir": b.get("dir")}
                elif act == "tie":
                    disp = {"kind": "tie", "value": rule["tie"]}
                else:
                    disp = {"kind": act, **({"pin": p.name} if act == "export" else {})}
                put(p.name, disp)
        for itf in self.interfaces:
            for port in itf.sig.values():
                put(port, {"kind": "iface", "iface": itf.name}, force=True)
            if itf.decode:
                # 译码来源端口如果本身就是接口信号（如 paddr），保持"接口"安排，这里只补缺
                put(itf.decode.get("signal"), {"kind": "decode", "iface": itf.name})
        for intr in self.interrupts:
            for s in intr.get("sources") or []:
                put(s.get("port"), {"kind": "irq", "irq": intr.get("name")}, force=True)
        for dom in self.domains:
            put(dom.get("clk"), {"kind": "domain_clk", "domain": dom["name"]}, force=True)
            put(dom.get("rst"), {"kind": "domain_rst", "domain": dom["name"]}, force=True)
        for c in self.clocks:
            put(c.get("port"), {"kind": "clk", **c}, force=True)
        for r in self.resets:
            put(r.get("port"), {"kind": "rst", **r}, force=True)
        for port, pin in (self.pins.get("export") or {}).items():
            put(port, {"kind": "export", "pin": pin}, force=True)
        for pin, b in (self.pins.get("bus") or {}).items():
            # bits 是模板 "DDR_AD{n}"（{n} = 位号），也可以直接给 {位号: 端口名}
            if isinstance(b["bits"], dict):
                for bit, port in b["bits"].items():
                    put(str(port), {"kind": "export_bit", "pin": pin, "bit": int(bit), "dir": b.get("dir")},
                        force=True)
                continue
            rx = re.compile("^" + b["bits"].format(n=r"(\d+)") + "$")
            for p in self.mod.ports:
                m = rx.match(p.name)
                if m:
                    put(p.name, {"kind": "export_bit", "pin": pin, "bit": int(m.group(1)), "dir": b.get("dir")},
                        force=True)
        for port, v in (self.pins.get("tie") or {}).items():
            put(port, {"kind": "tie", "value": v}, force=True)
        for port in self.pins.get("open") or []:
            put(port, {"kind": "open"}, force=True)
        for port in self.pins.get("net") or []:
            put(port, {"kind": "net"}, force=True)
        for port in self.signals:
            put(port, {"kind": "signal"}, force=True)
        return d


# ----------------------------------------------------------------------------
# IP 库
# ----------------------------------------------------------------------------
class Catalog:
    _cache: dict = {}                     # {目录: (文件签名, Catalog)}，只读用途

    def __init__(self, path):
        self.dir = Path(path).resolve()
        self.protocols: dict[str, Protocol] = {}
        self.ips: dict[str, IP] = {}
        self.diags = Diags()
        self._load()

    @classmethod
    def cached(cls, path) -> "Catalog":
        """只读用途的 IP 库：同一个目录在一个进程里只读一次，目录里的文件变了（比如 import 了新 IP）才重读。
        GUI 每改一笔都要校验，读库占了校验的大半时间。要改库的命令（import）自己 new，不走这里。"""
        d = Path(path).resolve()
        try:
            sig = tuple(sorted((p.relative_to(d).as_posix(), p.stat().st_mtime_ns, p.stat().st_size)
                               for p in d.rglob("*") if p.is_file()))
        except OSError:
            sig = None
        hit = cls._cache.get(str(d))
        if hit and hit[0] == sig:
            return hit[1]
        c = cls(d)
        if len(cls._cache) >= 4:
            cls._cache.pop(next(iter(cls._cache)))
        cls._cache[str(d)] = (sig, c)
        return c

    @property
    def default(self) -> Path:
        return Path(__file__).resolve().parent.parent / "ip_catalog"

    def _load(self):
        data = load_yaml(self.dir / "protocols.yaml")
        if "user" in data and not isinstance(data["user"], dict):
            raise CatalogError("protocols.yaml: user 段必须是一个映射")
        for k, v in data.items():
            if k == "user":
                for uk, uv in (v or {}).items():
                    self.protocols[f"user:{uk}"] = Protocol(f"user:{uk}", uv)
            else:
                self.protocols[k] = Protocol(k, v)
        for f in sorted((self.dir / "ip").glob("*.yaml")):
            d = load_yaml(f)
            name = d.get("name") or f.stem
            try:
                self.ips[name] = IP(self, name, d)
            except CatalogError as e:
                self.diags.error("CAT_IP", str(e), ip=name)
        for ip in self.ips.values():
            self.diags.extend(ip.load_diags, ip=ip.name)

    def protocol(self, name: str) -> Protocol:
        if name not in self.protocols:
            raise CatalogError(f"协议库里没有 {name}")
        return self.protocols[name]

    def ip(self, name: str) -> IP:
        if name not in self.ips:
            raise CatalogError(f"IP 库里没有 {name}")
        return self.ips[name]

    def fingerprint(self, mod: vparse.Module) -> str:
        raw = "\n".join(f"{p.name}|{p.dir}|{p.msb}|{p.lsb}" for p in mod.ports)
        return f"{len(mod.ports)}:{hashlib.sha1(raw.encode()).hexdigest()[:12]}"


# ----------------------------------------------------------------------------
# 接口自动识别
# ----------------------------------------------------------------------------
def _alt(names) -> str:
    return "|".join(sorted(names, key=len, reverse=True))


def _channel_leaves(protos: dict) -> dict:
    out = {}
    for ch in ("aw", "ar", "w", "b", "r"):
        out[ch] = {n[len(ch):] for n in protos if n.startswith(ch) and len(n) > len(ch)}
    return out


def _group_ports(mod: vparse.Module, rx, logical, valid, skip: set) -> dict:
    """按正则把端口归入 (前缀, 后缀) 分组 -> {(a, z): {逻辑信号: 端口名}}。"""
    groups = {}
    for p in mod.ports:
        if p.name in skip:
            continue
        m = rx.match(p.name)
        if not m:
            continue
        lg = logical(m)
        if lg not in valid:
            continue
        key = (m.groupdict().get("a") or "", m.groupdict().get("z") or "")
        groups.setdefault(key, {})[lg] = p.name
    return groups


def _role(mod: vparse.Module, sigmap: dict, proto: Protocol, diags: Diags, where: dict) -> str:
    """按请求/响应信号的方向判断主从角色，并检查方向是否自洽。"""
    req_dir = {mod.port(p).dir for lg, p in sigmap.items() if proto.by_name[lg].d == "req"}
    if req_dir == {"input"}:
        role = "slave"
    else:
        role = "master"
        if req_dir != {"output"}:
            diags.warn("CAT_DIR", f"接口 {where} 的请求信号方向不一致，按 master 处理", **where)
    bad = [p for lg, p in sigmap.items()
           if proto.by_name[lg].d != "bus" and mod.port(p).dir !=
           ({"master": {"req": "output", "rsp": "input"}, "slave": {"req": "input", "rsp": "output"}}
            [role][proto.by_name[lg].d])]
    if bad:
        diags.warn("CAT_DIR", f"接口 {where} 里这些端口的方向与 {role} 角色不符: {bad}", **where)
    return role


def _axi_profile(mod: vparse.Module, sigmap: dict) -> str:
    if "awlen" not in sigmap and "arlen" not in sigmap:
        return "axi4lite"
    port = sigmap.get("awlen") or sigmap.get("arlen")
    return "axi3" if mod.width(port) == 4 else "axi4"


def _apb_profile(sigmap: dict) -> str:
    has = lambda n: n in sigmap
    if has("pwakeup"):
        return "apb5"
    if has("pprot") or has("pstrb"):
        return "apb4"
    if has("pready") or has("pslverr"):
        return "apb3"
    return "apb2"


def _ahb_profile(mod: vparse.Module, sigmap: dict) -> str:
    if "hwstrb" in sigmap or "hnonsec" in sigmap or "hexcl" in sigmap:
        return "ahb5"
    if "hsplit" in sigmap or "hmaster" in sigmap or "hmastlock" in sigmap:
        return "ahb"
    if "hresp" in sigmap and mod.width(sigmap["hresp"]) == 2:
        return "ahb"
    return "ahb_lite"


def _iface_name(family: str, a: str, z: str, used: set) -> str:
    n = (a.rstrip("_") + z) if a else (family + z)
    base, k = n, 2
    while n in used:
        n = f"{base}_{k}"
        k += 1
    used.add(n)
    return n


def detect_interfaces(mod: vparse.Module, cat: Catalog, diags: Diags | None = None) -> list:
    """从模块端口里识别 AXI / APB / AHB 接口，返回 [Iface]。识别结果需要人工过目。"""
    diags = diags or Diags()
    out, skip, used = [], set(), set()
    # ---- AXI：三种命名写法。三种都出候选，再按"匹配信号最多、写法最具体"择优，
    #      否则 split 规则会把 ChipTop 的 axi4_mem_0_bits_aw_valid 抢先匹配成 aw_valid ----
    axi = cat.protocols["axi"]
    leaves = _channel_leaves(axi.by_name)
    chs = "|".join(leaves)
    all_leaves = _alt(set().union(*leaves.values()))
    styles = [
        ("firrtl", rf"^(?P<a>.+)_bits_(?P<ch>({chs}))_(?:valid|ready|bits_(?P<leaf>{all_leaves}))$"),
        ("split", rf"^(?P<a>[A-Za-z0-9_]*?)(?P<ch>({chs}))_(?P<leaf>{all_leaves})(?P<z>_\d+)?$"),
        ("compact", rf"^(?P<a>[A-Za-z0-9_]*?)(?P<ch>({chs}))(?P<leaf>{all_leaves})(?P<z>_\d+)?$"),
    ]

    def logical(m):
        leaf = m.groupdict().get("leaf") or ("valid" if m.group(0).endswith("valid") else "ready")
        return m.group("ch") + leaf

    cands = []
    for prio, (_, pat) in enumerate(styles):
        for (a, z), sigmap in _group_ports(mod, re.compile(pat), logical, axi.by_name, set()).items():
            if sum(1 for c in axi.core if c in sigmap) >= 8:
                cands.append((-len(sigmap), prio, a, z, sigmap))
    cands.sort(key=lambda t: t[:2])
    for _, _, a, z, sigmap in cands:
        if not skip.isdisjoint(sigmap.values()):
            continue
        skip.update(sigmap.values())
        name = _iface_name("axi", a, z, used)
        out.append(Iface(name=name, proto="axi", role=_role(mod, sigmap, axi, diags, {"iface": name}),
                         profile=_axi_profile(mod, sigmap), sig=sigmap))
    # ---- APB ----
    apb = cat.protocols["apb"]
    rx = re.compile(rf"^(?P<a>[A-Za-z0-9_]*?)(?P<leaf>{_alt(apb.by_name)})(?P<z>_\d+)?$")
    for (a, z), sigmap in _group_ports(mod, rx, lambda m: m.group("leaf"), apb.by_name, skip).items():
        if sum(1 for c in apb.core if c in sigmap) >= 5:
            skip.update(sigmap.values())
            name = _iface_name("apb", a, z, used)
            out.append(Iface(name=name, proto="apb", role=_role(mod, sigmap, apb, diags, {"iface": name}),
                             profile=_apb_profile(sigmap), sig=sigmap))
    # ---- AHB ----
    ahb = cat.protocols["ahb"]
    rx = re.compile(rf"^(?P<a>[A-Za-z0-9_]*?)(?P<leaf>{_alt(ahb.by_name)})(?P<z>_\d+)?$")
    for (a, z), sigmap in _group_ports(mod, rx, lambda m: m.group("leaf"), ahb.by_name, skip).items():
        if sum(1 for c in ahb.core if c in sigmap) >= 4:
            skip.update(sigmap.values())
            name = _iface_name("ahb", a, z, used)
            out.append(Iface(name=name, proto="ahb", role=_role(mod, sigmap, ahb, diags, {"iface": name}),
                             profile=_ahb_profile(mod, sigmap), sig=sigmap))
    return out


# ----------------------------------------------------------------------------
# 时钟 / 复位端口猜测
# ----------------------------------------------------------------------------
_CLK_RX = re.compile(r"clk|clock", re.I)
_RST_RX = re.compile(r"rst|reset", re.I)


def guess_clocks_resets(mod: vparse.Module) -> tuple:
    """按端口名猜测时钟/复位端口（输入、1 位）。

    复位极性：名字以 n / _n / n_<数字> 结尾（aresetn、presetn、rst_n、aresetn_1）按低有效，
    其余（reset、rst）按高有效。猜测结果写进 IP 描述，可以手改。
    """
    clocks, resets = [], []
    for p in mod.ports:
        if p.dir != "input" or p.msb is not None:
            continue
        if _RST_RX.search(p.name) and not _CLK_RX.search(p.name):
            low = bool(re.search(r"n(_\d+)?$", p.name))
            resets.append({"port": p.name, "pol": "low" if low else "high"})
        elif _CLK_RX.search(p.name):
            clocks.append({"port": p.name})
    return clocks, resets


# ----------------------------------------------------------------------------
# 空壳生成与 import
# ----------------------------------------------------------------------------
def shell_text(mod: vparse.Module, header: list) -> str:
    """由模块头生成只有端口的空壳。"""
    out = list(header) + ["`timescale 1ps/1ps", ""]
    if mod.params:
        w = max(len(p.name) for p in mod.params)
        out.append(f"module {mod.name} #(")
        for k, p in enumerate(mod.params):
            out.append(f"  parameter {p.name:<{w}s} = {p.default}{',' if k != len(mod.params) - 1 else ''}")
        out.append(") (")
    else:
        out.append(f"module {mod.name} (")
    w = max(len(p.name) for p in mod.ports)
    for k, p in enumerate(mod.ports):
        rng = vparse.range_text(p)
        out.append(f"  {p.dir:<6s} {rng + ' ' if rng else ''}{p.name}{',' if k != len(mod.ports) - 1 else ''}")
    out.append(");")
    out.append("")
    out.append("endmodule")
    return "\n".join(out) + "\n"


def import_file(src, cat: Catalog, name: str | None = None, make_shell: bool = False, title: str | None = None,
                category: str | None = None, rtl: str | None = None, example: bool = False,
                bundle: str | None = None, bundle_role: str = "master", bundle_match: str = "",
                redetect: bool = False, diags: Diags | None = None) -> dict:
    """把一个空壳（或真实 RTL 的模块头）导入 IP 库：拷贝空壳、识别接口、写 IP 描述。

    已有的 IP 描述里人工填过的部分（标题、分类、接口、时钟/复位、引脚去向、粘合逻辑）
    会保留；--redetect 才重新识别接口。返回写出的描述（dict）。
    """
    diags = diags or Diags()
    src = Path(src).resolve()
    mod = vparse.read_module(src, name)
    name = mod.name
    dst = cat.dir / "shells" / f"{name}.v"
    if make_shell:
        banner = ["// -----------------------------------------------------------------------------",
                  "//  示例空壳：仅为覆盖总线 demo 而建，不是真实 IP。用真实空壳 import 即可替换。",
                  "// -----------------------------------------------------------------------------"] if example else []
        hdr = banner + [
            f"// {name}.v — EMPTY SHELL (ports only, no logic)",
            "// soc_builder: 端口名/方向/位宽与真实 RTL 一致，真实模块可原样替换。",
            f"//   source : {src.name}",
            f"//   ports  : {len(mod.ports)}",
        ]
        text = shell_text(mod, hdr)
        write_text(dst, text)
    else:
        text = src.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
        if dst.resolve() != src.resolve():
            write_text(dst, text)
    old = load_yaml(cat.dir / "ip" / f"{name}.yaml") if (cat.dir / "ip" / f"{name}.yaml").is_file() else {}
    ports = {p.name for p in mod.ports}

    data = {"name": name}
    if title or old.get("title"):
        data["title"] = title or old["title"]
    if category or old.get("category"):
        data["category"] = category or old["category"]
    if src and not make_shell and Path(src).resolve() != dst.resolve():
        data["source"] = src.name
    data["shell"] = f"shells/{name}.v"
    if rtl or old.get("rtl"):
        data["rtl"] = rtl or old["rtl"]
    if old.get("ports_fp") and old["ports_fp"] != cat.fingerprint(mod):
        diags.warn(f"PORTS_CHANGED", f"{name}: 空壳端口与上次导入时不同（{old['ports_fp']} -> "
                                      f"{cat.fingerprint(mod)}），请检查接口映射")
    data["ports_fp"] = cat.fingerprint(mod)
    if mod.params:
        data["params"] = {p.name: p.default for p in mod.params}

    # ---- 接口：保留人工确认过的，补上新识别到的 ----
    ifaces, covered = [], set()
    for d in old.get("interfaces") or []:
        itf = _iface_from_dict(d, name)
        missing = [p for p in itf.sig.values() if p not in ports]
        if missing and not redetect:
            diags.warn("IFACE_STALE", f"{name}.{itf.name}: 端口已不存在 {missing}，该接口被丢弃")
            continue
        ifaces.append(itf)
        covered.update(itf.sig.values())
    if redetect or not ifaces:
        for itf in detect_interfaces(mod, cat, diags):
            if not covered.isdisjoint(itf.sig.values()):
                continue
            ifaces.append(itf)
            covered.update(itf.sig.values())
    if bundle:
        proto = cat.protocols.get(f"user:{bundle}")
        if proto is None:
            raise CatalogError(f"自定义成组接口 {bundle} 不存在；先在 protocols.yaml 的 user 段里定义")
        take = {p.name: p.name[len(bundle_match):] for p in mod.ports
                if p.name not in covered and p.name.startswith(bundle_match)}
        sig = {lg: p for lg, p in take.items() if lg in proto.by_name}
        if not sig:
            raise CatalogError(f"{name}: 没有前缀为 {bundle_match!r} 的端口能映射到 {bundle}")
        ifaces.append(Iface(name=bundle, proto=f"user:{bundle}", role=bundle_role, sig=sig))
        covered.update(sig.values())
    if ifaces:
        data["interfaces"] = [i.to_dict() for i in ifaces]

    # ---- 时钟 / 复位 ----
    clk_key, rst_key = "clocks", "resets"
    if old.get(clk_key) is not None:
        data[clk_key] = [c for c in old[clk_key] if c.get("port") in ports]
    else:
        gc, gr = guess_clocks_resets(mod)
        data[clk_key] = [c for c in gc if c["port"] not in covered]
    if old.get(rst_key) is not None:
        data[rst_key] = [r for r in old[rst_key] if r.get("port") in ports]
    else:
        gc, gr = guess_clocks_resets(mod)
        data[rst_key] = [r for r in gr if r["port"] not in covered]
    for k in ("interrupts", "domains", "glue"):
        if old.get(k) is not None:
            data[k] = old[k]
    if old.get("pins") is not None:
        data["pins"] = old["pins"]
    write_text(cat.dir / "ip" / f"{name}.yaml", dump_yaml(data))
    return data
