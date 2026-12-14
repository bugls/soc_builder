"""ahbsim.py — 给 socgen 生成的粘合逻辑用的极小仿真器（只认 socgen 自己生成的那几种语句）。

主机上没有 Verilog 仿真器。AHB 译码（片选、数据拍选择、HREADY 相与、读数据选择）是引擎
生成的真实逻辑，pyslang 只能查语法和位宽，查不出时序对不对；所以这里直接拿生成的
assign / always 语句来跑，用主设备 / 从设备的行为模型确认时序。

认的语法（不认的直接报错，不猜）：
    assign x = expr;
    always @(posedge c or negedge r) begin  if (...) r <= v;  else if (...) {a, b} <= {x, y};  end
    表达式：常量 4'b0 / 16'h2010、网络名、位选 a[31:16]、拼接 {a, b}、~ ! & | == ?:
不模拟 x / z，所有值都是确定的整数。
"""
import re

_TOK = re.compile(r"\s*(\d+'[bB][01_]+|\d+'[hH][0-9a-fA-F_]+|\d+|[A-Za-z_]\w*|==|[~!&|?:,(){}\[\]])")


def _tokens(e: str) -> list:
    out, pos = [], 0
    while pos < len(e):
        if not e[pos:].strip():
            break
        m = _TOK.match(e, pos)
        if not m:
            raise ValueError(f"认不了的表达式: {e[pos:]!r}（在 {e!r} 里）")
        out.append(m.group(1))
        pos = m.end()
    return out


def _items(s: str) -> list:
    s = s.strip()
    return [x.strip() for x in s[1:-1].split(",")] if s.startswith("{") else [s]


def _split_top(toks: list) -> list:
    """按最外层的逗号把一组记号拆开。"""
    parts, cur, depth = [], [], 0
    for t in toks:
        if t in ("(", "{"):
            depth += 1
        elif t in (")", "}"):
            depth -= 1
        if t == "," and depth == 0:
            parts.append(cur)
            cur = []
        else:
            cur.append(t)
    parts.append(cur)
    return parts


class _Expr:
    """把一个表达式对着一组网络取值求值：返回 (值, 位宽)。"""

    def __init__(self, toks, vals, widths=None, strict=True):
        self.t, self.i, self.vals, self.strict = toks, 0, vals, strict
        self.widths = widths or {}

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else None

    def take(self, want=None):
        tok = self.peek()
        if tok is None or (want is not None and tok != want):
            raise ValueError(f"期望 {want}，遇到 {tok}（剩余 {self.t[self.i:]}）")
        self.i += 1
        return tok

    def parse(self):
        v = self.cond()
        if self.peek() is not None:
            raise ValueError(f"表达式后面还有东西: {self.t[self.i:]}")
        return v

    def cond(self):
        c = self.bor()
        if self.peek() == "?":
            self.take()
            a = self.cond()
            self.take(":")
            b = self.cond()
            return a if c[0] else b
        return c

    def bor(self):
        v = self.band()
        while self.peek() == "|":
            self.take()
            r = self.band()
            v = (v[0] | r[0], max(v[1], r[1]))
        return v

    def band(self):
        v = self.eq()
        while self.peek() == "&":
            self.take()
            r = self.eq()
            v = (v[0] & r[0], max(v[1], r[1]))
        return v

    def eq(self):
        v = self.unary()
        if self.peek() == "==":
            self.take()
            r = self.unary()
            return (int(v[0] == r[0]), 1)
        return v

    def unary(self):
        if self.peek() in ("~", "!"):
            op = self.take()
            v = self.unary()
            if op == "!":
                return (int(v[0] == 0), 1)
            return (~v[0] & ((1 << v[1]) - 1), v[1])
        return self.primary()

    def primary(self):
        tok = self.take()
        if tok == "(":
            v = self.cond()
            self.take(")")
            return v
        if tok == "{":
            parts = []
            while True:
                parts.append(self.cond())
                if self.peek() != ",":
                    break
                self.take()
            self.take("}")
            val, w = 0, 0
            for pv, pw in parts:
                val, w = (val << pw) | pv, w + pw
            return (val, w)
        if tok and tok[0].isdigit():
            m = re.fullmatch(r"(\d+)'([bBhH])([0-9a-fA-F_]+)", tok)
            if not m:                                   # 不带位宽的十进制
                return (int(tok), 32)
            return (int(m.group(3).replace("_", ""), 16 if m.group(2) in "hH" else 2), int(m.group(1)))
        if tok is None or not re.fullmatch(r"[A-Za-z_]\w*", tok):
            raise ValueError(f"认不了的记号 {tok}")
        if tok not in self.vals:
            if self.strict:
                raise KeyError(f"没有人驱动网络 {tok}")
            self.vals[tok] = 0                            # 迭代过程中还没算到的网络先按 0
        w = self.widths.get(tok, 32)
        if self.peek() == "[":
            self.take()
            hi = int(self.take())
            self.take(":")
            lo = int(self.take())
            self.take("]")
            return ((self.vals[tok] >> lo) & ((1 << (hi - lo + 1)) - 1), hi - lo + 1)
        return (self.vals[tok], w)


class GlueSim:
    """一组 assign + 寄存器 always 块。值都是 Python 整数；网络没人驱动会在求值时报错。

    widths: {网络名: 位宽}，拼接和取反要用；不认识的网络按 32 位。
    """

    def __init__(self, glue, widths=None):
        self.assigns, self.always, self.regs, self.widths = [], [], {}, widths or {}
        for _, lines in glue:
            self._load(lines)

    def _load(self, lines):
        i = 0
        while i < len(lines):
            ln = lines[i].strip()
            m = re.fullmatch(r"assign (\w+) = (.+);", ln)
            if m:
                self.assigns.append((m.group(1), _tokens(m.group(2))))
                i += 1
                continue
            m = re.fullmatch(r"always @\(posedge (\w+) or (?:negedge|posedge) (\w+)\) begin", ln)
            if not m:
                raise ValueError(f"认不了的语句: {ln}")
            branches, i = [], i + 1
            while lines[i].strip() != "end":
                m2 = re.fullmatch(r"(?:else )?if \((.+)\) (.+?) <= (.+?);", lines[i].strip())
                if not m2:
                    raise ValueError(f"认不了的语句: {lines[i].strip()}")
                rhs = _tokens(m2.group(3))
                if rhs[0] == "{" and rhs[-1] == "}":     # 右边是拼接：逐项对应左边的寄存器
                    rhs = _split_top(rhs[1:-1])
                else:
                    rhs = [rhs]
                branches.append((_tokens(m2.group(1)), _items(m2.group(2)), rhs))
                i += 1
            self.always.append(branches)
            i += 1

    def settle(self, vals: dict) -> int:
        """组合逻辑迭代到稳定，结果写回 vals。返回迭代次数（超过 50 次认为有组合环）。"""
        for n in range(1, 51):
            changed = False
            for lhs, toks in self.assigns:
                v = _Expr(toks, vals, self.widths, strict=False).parse()[0]
                v &= (1 << self.widths.get(lhs, 32)) - 1
                if vals.get(lhs) != v:
                    vals[lhs] = v
                    changed = True
            if not changed:
                for _, toks in self.assigns:              # 稳定之后再严格求一遍：没人驱动的网络在这里暴露
                    _Expr(toks, vals, self.widths).parse()
                return n
        raise AssertionError("组合逻辑 50 次迭代后还不稳定（有环）")

    def edge(self, vals: dict):
        """时钟沿：寄存器用沿之前的值更新（非阻塞赋值）。寄存器都是 1 位。"""
        new = dict(self.regs)
        for branches in self.always:
            for cond, lhs, rhs in branches:
                if not _Expr(cond, vals, self.widths).parse()[0]:
                    continue
                if len(rhs) == 1 and len(lhs) > 1:        # 一个常量给整组寄存器：按位切开
                    v = _Expr(rhs[0], vals, self.widths).parse()[0]
                    for j, r in enumerate(lhs):           # 左边从左到右是高位到低位
                        new[r] = (v >> (len(lhs) - 1 - j)) & 1
                else:
                    for r, item in zip(lhs, rhs):
                        new[r] = _Expr(item, vals, self.widths).parse()[0] & 1
                break
        self.regs = new


class AhbMaster:
    """AHB 主设备模型：一串读传输背靠背地发，记下每笔读到的数据。

    网络名：prefix + _haddr / _hready / _hrdata。
    """

    def __init__(self, prefix: str, addrs: list, idle_addr: int = 0):
        self.p, self.addrs, self.idle = prefix, list(addrs), idle_addr
        self.results: dict = {}
        self.k, self.pending = 0, None
        self._rdata = None

    def reset(self, vals):
        self.k, self.pending = 0, None
        vals[f"{self.p}_haddr"] = self.addrs[0] if self.addrs else self.idle

    def sample(self, vals):
        """沿之前：HREADY 为 1 时，数据拍完成（读到数据）、地址拍完成（下一笔进数据拍）。"""
        self._go = vals[f"{self.p}_hready"]
        self._rdata = vals[f"{self.p}_hrdata"]

    def tick(self, vals):
        if not self._go:
            return
        if self.pending is not None:
            self.results[self.pending] = self._rdata
        self.pending = self.k if self.k < len(self.addrs) else None
        self.k += 1
        vals[f"{self.p}_haddr"] = self.addrs[self.k] if self.k < len(self.addrs) else self.idle

    def busy(self) -> bool:
        return self.k < len(self.addrs) or self.pending is not None


class AhbSlave:
    """AHB 从设备模型：读数据 = (地址 * 7 + 盐) & 0xFFFFFFFF，可以插若干个等待拍。

    sel / hready / haddr 是输入网络名，hreadyout / hrdata 是输出网络名。
    """

    def __init__(self, sim: "Sim", name: str, sel: str, hready: str, haddr: str, hreadyout: str,
                 hrdata: str, waits: int, salt: int):
        self.n, self.sel, self.hready, self.haddr = name, sel, hready, haddr
        self.hreadyout, self.hrdata, self.waits, self.salt = hreadyout, hrdata, waits, salt
        self.in_data, self.count, self.addr = False, 0, 0
        sim.slaves.append(self)

    def data(self, addr=None) -> int:
        return ((self.addr if addr is None else addr) * 7 + self.salt) & 0xFFFFFFFF

    def sample(self, vals):
        self._go = vals[self.sel] & vals[self.hready]      # 我的地址拍在这个沿完成
        self._a = vals[self.haddr]

    def tick(self, vals):
        if self.in_data and vals[self.hready]:              # 数据拍完成
            self.in_data = False
        if self._go:
            self.in_data, self.count, self.addr = True, self.waits, self._a
        elif self.in_data and self.count > 0:
            self.count -= 1
        self.drive(vals)

    def drive(self, vals):
        vals[self.hreadyout] = int(not self.in_data or self.count == 0)
        vals[self.hrdata] = self.data() if self.in_data else 0


class Sim:
    """时钟推进：组合逻辑稳定 -> 测试平台采样 -> 寄存器 / 测试平台在沿上更新 -> 驱动输出。

    resets: {复位网络名: 复位撤销后的值}。前 reset_cycles 拍复位有效（网络值为 0），测试平台不动。
    """

    def __init__(self, glue, resets: dict, reset_cycles: int = 2, widths=None):
        self.dut = GlueSim(glue, widths)
        self.vals = dict.fromkeys(resets, 0)
        self.masters, self.slaves = [], []
        self.reset_cycles, self.cycle, self._resets = reset_cycles, 0, resets

    def master(self, prefix: str, addrs: list) -> AhbMaster:
        m = AhbMaster(prefix, addrs)
        m.reset(self.vals)
        self.masters.append(m)
        return m

    def slave(self, *a, **k) -> AhbSlave:
        return AhbSlave(self, *a, **k)

    def step(self):
        v = self.vals
        for s in self.slaves:
            s.drive(v)
        for r in self.dut.regs:
            v[r] = self.dut.regs[r]
        self.dut.settle(v)
        for x in self.masters + self.slaves:
            x.sample(v)
        self.dut.edge(v)                                   # 复位有效时走的是复位分支
        if self.cycle < self.reset_cycles:
            for m in self.masters:
                m.reset(v)
            for s in self.slaves:
                s.in_data, s.count = False, 0
                s.drive(v)
        else:
            for x in self.masters + self.slaves:
                x.tick(v)
        self.cycle += 1
        for n, val in self._resets.items():
            v[n] = val if self.cycle >= self.reset_cycles else 0

    def run(self, masters: list, limit: int = 400) -> int:
        while any(m.busy() for m in masters):
            if self.cycle >= limit:
                raise AssertionError(f"{limit} 拍后主设备还没完成（总线卡死？）")
            self.step()
        return self.cycle
