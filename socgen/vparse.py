"""vparse.py — 轻量 Verilog 端口/参数解析（只读模块头，不依赖任何 EDA 工具）。

解析三种模块头写法：
  * ANSI Verilog-2001，可带 #() 参数表，方向/位宽可继承（input a, b）
  * ANSI SystemVerilog，带类型关键字（output reg [W] x / input logic y）
  * non-ANSI：端口表里只有名字，方向在模块体里声明（ddrc_top、DW_apb_*）

移植自 soc_v2/tools/gen_shells.py，修了两处：
  * `output reg [ADDR_LO_W-1:0] paddr` 以前把范围跟在 reg 后面的写法丢成 1 位
  * 参数表以前只保存原文，现在解析成 名称/默认值
"""
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

DIRS = ("input", "output", "inout")
NET_TYPES = ("wire", "reg", "logic", "var", "signed", "unsigned", "tri", "wand", "wor", "uwire")
IDENT = r"[A-Za-z_][A-Za-z0-9_$]*"


class ParseError(Exception):
    pass


@dataclass
class Port:
    name: str
    dir: str            # input / output / inout
    msb: str | None = None
    lsb: str | None = None


@dataclass
class Param:
    name: str
    default: str        # 原文，例如 "4" / "32'h8000_0000"


@dataclass
class Module:
    name: str
    params: list = field(default_factory=list)   # list[Param]
    ports: list = field(default_factory=list)    # list[Port]

    def param_env(self, override: dict | None = None) -> dict:
        """参数名 -> 默认值（未做数值求值），叠加实例覆盖。"""
        env = {p.name: p.default for p in self.params}
        if override:
            for k, v in override.items():
                if k not in env:
                    raise ParseError(f"{self.name}: 未知参数 {k}")
                env[k] = str(v)
        return env

    def port(self, name: str) -> Port:
        for p in self.ports:
            if p.name == name:
                return p
        raise ParseError(f"{self.name}: 没有端口 {name}")

    def width(self, name: str, env: dict | None = None) -> int | None:
        """端口位宽；不给 env 时用模块自己的参数默认值。表达式无法求值时返回 None。"""
        p = self.port(name)
        if p.msb is None:
            return 1
        v = eval_int(f"({p.msb}) - ({p.lsb})", self.param_env() if env is None else env)
        return None if v is None else abs(v) + 1


# ----------------------------------------------------------------------------
# 文本级工具
# ----------------------------------------------------------------------------
def uncomment(src: str) -> str:
    """去掉注释：块注释换成空格（保留换行），行注释删除。

    单遍从左到右扫描：行注释里的 /* 不算块注释的开始，字符串里的 // 不算行注释。
    （先用正则分别处理两种注释是有坑的：`// modules/*.v` 里的 /* 会和后面另一个行注释里的 */
    配成一对，把中间的代码整段抹掉。）
    """
    out, i, n = [], 0, len(src)
    while i < n:
        c = src[i]
        if c == "/" and i + 1 < n and src[i + 1] == "/":
            j = src.find("\n", i)
            i = n if j < 0 else j
        elif c == "/" and i + 1 < n and src[i + 1] == "*":
            j = src.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append(re.sub(r"[^\n]", " ", src[i:j]))
            i = j
        elif c == '"':
            j = i + 1
            while j < n and src[j] != '"':
                j += 2 if src[j] == "\\" else 1
            out.append(src[i:min(j + 1, n)])
            i = j + 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


def paren_group(s: str, i: int):
    """s[i] 必须是 '('。返回 (括号内文本, 右括号下标)。"""
    depth = 0
    for j in range(i, len(s)):
        if s[j] == "(":
            depth += 1
        elif s[j] == ")":
            depth -= 1
            if depth == 0:
                return s[i + 1:j], j
    raise ParseError("unbalanced parentheses")


def split_items(text: str) -> list:
    """按顶层逗号切分（跟踪 () 和 [] 的深度）。"""
    out, depth, cur = [], 0, []
    for ch in text:
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        if ch == "," and depth == 0:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    out.append("".join(cur))
    return [x.strip() for x in out if x.strip()]


def load_macros(paths) -> dict:
    macros = {}
    for p in paths:
        for line in uncomment(Path(p).read_text(errors="replace")).splitlines():
            m = re.match(r"^\s*`define\s+(\w+)\s+(.+?)\s*$", line)
            if m:
                macros[m.group(1)] = m.group(2)
    return macros


# ----------------------------------------------------------------------------
# 数值表达式求值（只用于位宽）：小型递归下降求值器，不使用 eval
# ----------------------------------------------------------------------------
class _EvalFail(Exception):
    pass


_TOK = re.compile(r"\s*(\d*'[sS]?[bBoOdDhH][0-9a-fA-F_xXzZ?]+|'[01]|<<<?|>>>?|<=|>=|==|!=|===|!==|"
                  r"&&|\|\||\$[cC]log2\b|\$[cC]log10\b|\$[cC]eil\b|\$[fF]loor\b|\$[pP]ow\b|"
                  r"[A-Za-z_][A-Za-z0-9_$]*|\d+|.)")
_BASE = {"b": 2, "o": 8, "d": 10, "h": 16}


def _tokens(e: str) -> list:
    out, i = [], 0
    while i < len(e):
        m = _TOK.match(e, i)
        t = m.group(1)
        i = m.end()
        if t.strip():
            out.append(t)
    return out


class _Expr:
    """Verilog 整数表达式求值。支持的运算优先级从低到高：
    ?:  ||  &&  |  ^  &  ==/!=  </<=/>/>=  << / >>  + -  * / %  一元  基本项
    """

    def __init__(self, expr: str, env: dict, depth: int):
        self.t = _tokens(expr)
        self.i = 0
        self.env = env
        self.depth = depth

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else None

    def take(self, tok=None):
        cur = self.peek()
        if tok is not None and cur != tok:
            raise _EvalFail
        self.i += 1
        return cur

    def parse(self) -> int:
        if not self.t:
            raise _EvalFail
        v = self.ternary()
        if self.peek() is not None:
            raise _EvalFail
        return v

    def ternary(self) -> int:
        c = self.lor()
        if self.peek() == "?":
            self.take()
            a = self.ternary()
            self.take(":")
            b = self.ternary()
            return a if c else b
        return c

    def _binary(self, nxt, ops, fn):
        v = nxt()
        while self.peek() in ops:
            op = self.take()
            r = nxt()
            v = fn[op](v, r)
        return v

    def lor(self):
        return self._binary(self.land, ("||",), {"||": lambda a, b: int(bool(a) or bool(b))})

    def land(self):
        return self._binary(self.bor, ("&&",), {"&&": lambda a, b: int(bool(a) and bool(b))})

    def bor(self):
        return self._binary(self.bxor, ("|",), {"|": lambda a, b: a | b})

    def bxor(self):
        return self._binary(self.band, ("^", "~^", "^~"),
                            {"^": lambda a, b: a ^ b, "~^": lambda a, b: ~(a ^ b), "^~": lambda a, b: ~(a ^ b)})

    def band(self):
        return self._binary(self.eq, ("&",), {"&": lambda a, b: a & b})

    def eq(self):
        return self._binary(self.rel, ("==", "!=", "===", "!=="),
                            {"==": lambda a, b: int(a == b), "!=": lambda a, b: int(a != b),
                             "===": lambda a, b: int(a == b), "!==": lambda a, b: int(a != b)})

    def rel(self):
        return self._binary(self.shift, ("<", "<=", ">", ">="),
                            {"<": lambda a, b: int(a < b), "<=": lambda a, b: int(a <= b),
                             ">": lambda a, b: int(a > b), ">=": lambda a, b: int(a >= b)})

    def shift(self):
        return self._binary(self.add, ("<<", ">>", "<<<", ">>>"),
                            {"<<": lambda a, b: a << b, "<<<": lambda a, b: a << b,
                             ">>": lambda a, b: a >> b, ">>>": lambda a, b: a >> b})

    def add(self):
        return self._binary(self.mul, ("+", "-"), {"+": lambda a, b: a + b, "-": lambda a, b: a - b})

    def mul(self):
        # Verilog 整数除法向零截断
        return self._binary(self.unary, ("*", "/", "%"),
                            {"*": lambda a, b: a * b, "/": lambda a, b: int(a / b) if b else 0,
                             "%": lambda a, b: int(math.fmod(a, b)) if b else 0})

    def unary(self) -> int:
        t = self.peek()
        if t in ("-", "+", "~", "!"):
            self.take()
            v = self.unary()
            return {"-": lambda: -v, "+": lambda: v, "~": lambda: ~v, "!": lambda: int(not v)}[t]()
        return self.primary()

    def primary(self) -> int:
        t = self.take()
        if t is None:
            raise _EvalFail
        m = re.fullmatch(r"(\d*)'[sS]?([bBoOdDhH])([0-9a-fA-F_xXzZ?]+)", t)
        if m:
            digits = m.group(3).replace("_", "")
            base = _BASE[m.group(2).lower()]
            if base != 10:
                digits = re.sub(r"[xXzZ?]", "0", digits)
            return int(digits, base)
        if re.fullmatch(r"'[01]", t):
            return int(t[1])
        if re.fullmatch(r"\d+", t):
            return int(t)
        if t in ("$clog2", "$clog10", "$ceil", "$floor", "$pow"):
            self.take("(")
            args = [self.ternary()]
            while self.peek() == ",":
                self.take()
                args.append(self.ternary())
            self.take(")")
            fn = {
                "$clog2": lambda x: (x - 1).bit_length() if x > 1 else 0,
                "$clog10": lambda x: len(str(x)) - 1 if x > 0 else 0,
                "$ceil": math.ceil, "$floor": math.floor, "$pow": lambda a, b: a ** b,
            }[t]
            return fn(*args)
        if t == "(":
            v = self.ternary()
            self.take(")")
            return v
        if re.fullmatch(IDENT, t):
            if t in self.env:
                return _int(self.env[t], self.env, self.depth + 1)
            raise _EvalFail
        raise _EvalFail


def _int(expr, env: dict, depth: int = 0) -> int:
    """Verilog 整数表达式 -> int。求不出来抛 _EvalFail。"""
    if depth > 30:
        raise _EvalFail
    if expr is None:
        raise _EvalFail
    if isinstance(expr, int):
        return expr
    return _Expr(str(expr), env, depth).parse()


def eval_int(expr, env: dict | None = None) -> int | None:
    """求 Verilog 整数表达式的值；求不出来返回 None。

    env: 标识符 -> 值（整数，或可继续求值的表达式字符串）
    """
    try:
        return _int(expr, dict(env or {}))
    except (_EvalFail, Exception):
        return None


# ----------------------------------------------------------------------------
# 模块头解析
# ----------------------------------------------------------------------------
def parse_item(item: str, state: dict) -> tuple:
    """解析一个 ANSI 端口项。state 在各项之间延续方向和位宽（继承）。"""
    m = re.match(r"^(input|output|inout)\b\s*(.*)$", item, re.S)
    if m:
        state["dir"] = m.group(1)
        state["range"] = None
        item = m.group(2).strip()
    # 类型关键字可以出现在范围之前（output reg [W] x），也可以在之后（output [W] reg x）
    item = re.sub(r"^(?:" + "|".join(NET_TYPES) + r")\b\s*", "", item)
    m = re.match(r"^\[(.*?)\]\s*(.*)$", item, re.S)
    if m:
        state["range"] = re.sub(r"\s+", "", m.group(1))
        item = m.group(2).strip()
    item = re.sub(r"^(?:" + "|".join(NET_TYPES) + r")\b\s*", "", item)
    names = re.findall(IDENT, item)
    if not names:
        raise ParseError(f"cannot parse port item: {item!r}")
    rng = state.get("range")
    if rng is None:
        msb = lsb = None
    elif ":" in rng:
        msb, lsb = rng.split(":", 1)
    else:                      # [N] 这种写法 = N 位向下到 0
        msb, lsb = f"({rng})-1", "0"
    return names[-1], state.get("dir"), msb, lsb


def body_ports(src: str, header_end: int) -> dict:
    """non-ANSI：方向/位宽在模块体里声明。返回 {名字: (方向, msb, lsb)}。"""
    end = src.find("endmodule", header_end)
    body = src[header_end: end if end > 0 else len(src)]
    table = {}
    for stmt in body.split(";"):
        m = re.match(r"^\s*(input|output|inout)\s+(.*)$", stmt, re.S)
        if not m:
            continue
        d, rest = m.group(1), m.group(2)
        rest = re.sub(r"^(?:" + "|".join(NET_TYPES) + r")\b\s*", "", rest.strip())
        msb = lsb = None
        m2 = re.match(r"^\[(.*?)\]\s*(.*)$", rest, re.S)
        if m2:
            rng = re.sub(r"\s+", "", m2.group(1))
            msb, lsb = (rng.split(":", 1) if ":" in rng else (f"({rng})-1", "0"))
            rest = m2.group(2)
        rest = re.sub(r"^(?:" + "|".join(NET_TYPES) + r")\b\s*", "", rest.strip())
        for n in re.findall(IDENT, re.sub(r"=\s*\S+\s*$", "", rest.strip())):
            table[n] = (d, msb, lsb)
    return table


def parse_params(text: str) -> list:
    """解析 #(...) 参数表 -> list[Param]（跳过 localparam）。"""
    out = []
    for it in split_items(text):
        it = re.sub(r"^localparam\b.*$", "", it.strip(), flags=re.S)
        if not it:
            continue
        it = re.sub(r"^parameter\b\s*", "", it)
        it = re.sub(r"^(?:(?:integer|real|time|string|bit|int|longint|shortint|byte)\b\s*)", "", it)
        it = re.sub(r"^(?:" + "|".join(NET_TYPES) + r")\b\s*", "", it)
        it = re.sub(r"^\[[^\]]*\]\s*", "", it)
        it = re.sub(r"^(?:" + "|".join(NET_TYPES) + r")\b\s*", "", it)
        m = re.match(r"^(" + IDENT + r")\s*(?:=\s*(.+))?$", it.strip(), re.S)
        if not m:
            raise ParseError(f"cannot parse parameter: {it!r}")
        if m.group(2) is None:
            raise ParseError(f"parameter {m.group(1)} 没有默认值")
        out.append(Param(m.group(1), re.sub(r"\s+", "", m.group(2)) if "'" not in m.group(2)
                         else re.sub(r"\s+", " ", m.group(2).strip())))
    return out


def parse_module_text(src: str, name: str | None = None) -> Module:
    """解析模块头（端口表、参数表）。name 为空时取第一个 module。

    源码可以带注释：去注释是幂等的，所以先去一遍也不会破坏已经去过注释的文本。
    """
    src = uncomment(src)
    pat = (r"(?<![\w$])module\s+" + re.escape(name) + r"\b") if name else r"(?<![\w$])module\s+(" + IDENT + r")"
    m = re.search(pat, src)
    if not m:
        raise ParseError(f"module {name} not found")
    mod = Module(name or m.group(1))
    i = m.end()
    while i < len(src) and src[i].isspace():
        i += 1
    if i < len(src) and src[i] == "#":
        inner, j = paren_group(src, src.index("(", i))
        mod.params = parse_params(inner)
        i = j + 1
        while i < len(src) and src[i].isspace():
            i += 1
    if i >= len(src) or src[i] != "(":
        raise ParseError(f"{mod.name}: 模块头没有端口表")
    ports_text, j = paren_group(src, i)
    if src[j + 1:j + 2] != ";":
        raise ParseError(f"{mod.name}: unsupported module header style")
    state = {}
    items = [(n, d, a, b) for n, d, a, b in (parse_item(it, state) for it in split_items(ports_text))]
    table = {}
    if any(d is None for _, d, _, _ in items):
        table = body_ports(src, j + 2)
        resolved = []
        for n, d, a, b in items:
            if d is None:
                if n not in table:
                    raise ParseError(f"{mod.name}: no direction declaration for port {n}")
                d, a, b = table[n]
            resolved.append((n, d, a, b))
        items = resolved
    mod.ports = [Port(n, d, a, b) for n, d, a, b in items]
    return mod


def read_module(path, name: str | None = None) -> Module:
    raw = Path(path).read_text(encoding="utf-8", errors="replace")
    return parse_module_text(uncomment(raw), name)


def range_text(p: Port) -> str | None:
    """"[msb:lsb]"，1 位端口返回 None。"""
    if p.msb is None:
        return None
    return f"[{p.msb}:{p.lsb}]"


# ----------------------------------------------------------------------------
# 实例连接解析（结构等价比对用）
# ----------------------------------------------------------------------------
def parse_instances(text: str) -> list:
    """从顶层源码里抽出所有实例：[{module, inst, conns: {port: expr}}]。

    expr 是端口括号内的原文（去首尾空白）；`.x()` 空连接是 ""。
    """
    src = uncomment(text)
    out = []
    for m in re.finditer(r"(?<![\w$])(" + IDENT + r")\s*(?:#\s*\((?:[^()]|\([^()]*\))*\)\s*)?("
                         + IDENT + r")\s*\(", src):
        mod, inst = m.group(1), m.group(2)
        if mod in ("module", "macromodule", "function", "task", "case", "generate", "if", "for",
                   "begin", "end", "endmodule", "endgenerate", "assign", "always", "initial",
                   "localparam", "parameter", "typedef", "struct", "union", "enum", "input",
                   "output", "inout", "wire", "reg", "logic", "genvar", "integer", "and", "or",
                   "not", "nand", "nor", "xor", "xnor", "buf", "supply0", "supply1", "defparam"):
            continue
        try:
            inner, _ = paren_group(src, m.end() - 1)
        except ParseError:
            continue
        conns = {}
        for cm in re.finditer(r"\.(" + IDENT + r")\s*\(", inner):
            try:
                expr, _ = paren_group(inner, cm.end() - 1)
            except ParseError:
                continue
            conns[cm.group(1)] = expr.strip()
        if conns:
            out.append({"module": mod, "inst": inst, "conns": conns})
    return out


def parse_top_pins(text: str) -> dict:
    """顶层模块的端口表：{名字: (方向, msb, lsb)}。"""
    mod = parse_module_text(uncomment(text))
    return {p.name: (p.dir, p.msb, p.lsb) for p in mod.ports}
