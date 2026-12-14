"""compare_top.py — 两个顶层网表的结构比对：逐个实例端口比较"连到了谁"。

用途：验证 soc_builder 生成的顶层与手工顶层在结构上等价（回归）。

比较的是每个实例端口的连接对象：
  * 悬空 / 常量（0、全 1、具体值）/ 表达式（拼接、位选、取反）里出现的网络
  * 网络用"它还连着哪些实例端口 / 顶层引脚"来代表，所以网络名不同不影响结果
不比较：由逻辑（assign / always）驱动的网络的内容本身。

用法：
    python compare_top.py A.v  --mods DIR_A [--inc DIR_A] \\
                            B.v --mods DIR_B [--inc DIR_B] [--expect u_x.port ...]
退出码 0 表示差异都在 --expect 里。
"""
import argparse
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from socgen import vparse  # noqa: E402

ID = re.compile(vparse.IDENT)
LIT = re.compile(r"\d*'[sS]?[bBoOdDhH][0-9a-fA-F_xXzZ?]+|'[01xXzZ]")
LIT_ANY = re.compile(r"(?:\d*)'(?:[sS]?[bBoOdDhH][0-9a-fA-F_xXzZ?]+|[01xXzZ])")
TOKEN = re.compile(r"(" + LIT_ANY.pattern + r")|(" + vparse.IDENT + r")")


def _balanced(e: str) -> bool:
    """以 '(' 开头、')' 结尾的表达式，最外层括号是否正好包住整个表达式。"""
    depth = 0
    for k, ch in enumerate(e):
        if ch == "[":
            depth += 10
        elif ch == "]":
            depth -= 10
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return k == len(e) - 1
    return False


def norm_lit(lit: str) -> str:
    m = re.fullmatch(r"(\d*)'[sS]?([bBoOdDhH])([0-9a-fA-F_xXzZ?]+)", lit)
    if not m:
        return "1" if lit in ("'1",) else "0" if lit in ("'0",) else "x"
    width = int(m.group(1)) if m.group(1) else None
    digits, base = m.group(3).replace("_", ""), {"b": 2, "o": 8, "d": 10, "h": 16}[m.group(2).lower()]
    if re.search(r"[xXzZ?]", digits):
        return "x" if re.search(r"[xX?]", digits) else "z"
    v = int(digits, base)
    if v == 0:
        return "0"
    if width and v == (1 << width) - 1:
        return "ones"
    return f"{v:x}"


def inline(text: str, incdirs) -> str:
    def sub(m):
        name = m.group(1)
        for d in incdirs:
            if (Path(d) / name).is_file():
                return inline((Path(d) / name).read_text(encoding="utf-8"), incdirs)
        raise SystemExit(f"找不到 include 文件 {name}")
    return re.sub(r'`include\s+"([^"]+)"', sub, text)


def module_dirs(paths) -> dict:
    """模块名 -> {端口名: 方向}。"""
    out = {}
    for p in paths:
        for f in sorted(Path(p).glob("*.v")) + sorted(Path(p).glob("*.sv")):
            src = vparse.uncomment(f.read_text(encoding="utf-8", errors="replace"))
            for m in re.finditer(r"(?<![\w$])module\s+(" + vparse.IDENT + r")", src):
                try:
                    mod = vparse.parse_module_text(src, m.group(1))
                except vparse.ParseError:
                    continue
                out[mod.name] = {p.name: p.dir for p in mod.ports}
    return out


class Netlist:
    def __init__(self, top: Path, mods: dict, incdirs=()):
        src = vparse.uncomment(inline(top.read_text(encoding="utf-8"), incdirs))
        self.insts = vparse.parse_instances(src)
        self.pins = vparse.parse_top_pins(src)
        self.mods = mods
        self.const: dict = {}
        self.parent: dict = {}
        self.conns: dict = {}
        self.members: dict = defaultdict(set)
        self.expr: dict = {}
        for m in re.finditer(r"\bassign\s+(\w+)\s*=\s*(" + LIT_ANY.pattern + r")\s*;", src):
            self.const[m.group(1)] = norm_lit(m.group(2))
        for m in re.finditer(r"\bwire\s*(?:\[[^\]]*\])?\s*(\w+)\s*=\s*(" + LIT_ANY.pattern + r")\s*;", src):
            self.const[m.group(1)] = norm_lit(m.group(2))
        for m in re.finditer(r"\bsupply([01])\s*(?:\[[^\]]*\])?\s*([^;]+);", src):
            for n in ID.findall(m.group(2)):
                self.const[n] = "ones" if m.group(1) == "1" else "0"
        for m in re.finditer(r"\bassign\s+(\w+)\s*=\s*(\w+)\s*;", src):      # 简单别名：a = b
            self.union(m.group(1), m.group(2))
        for i in self.insts:
            for port, expr in i["conns"].items():
                key = (i["inst"], port)
                self.conns[key] = expr
                self.expr[key] = re.sub(r"\s+", "", expr)
                for n in ID.findall(LIT_ANY.sub("", expr)):
                    self.members[self.find(n)].add(key)
        for pin in self.pins:                       # 顶层引脚也是网络的成员：连到引脚不算悬空
            self.members[self.find(pin)].add(("<top>", pin))

    def find(self, x):
        self.parent.setdefault(x, x)
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra

    def port_dir(self, key):
        mod = next((i["module"] for i in self.insts if i["inst"] == key[0]), None)
        return (self.mods.get(mod) or {}).get(key[1])

    def canon(self, key) -> str:
        """实例端口连接的规范形式。几种写法不同但含义相同的，归成一类：
        输出 / 双向端口接常量 ≈ 悬空；输入端口接 z ≈ 悬空；多余的外层括号忽略；
        只连着一个输出端口的网络 ≈ 悬空；只连着一个输入端口的网络 = 没有驱动（UNDRIVEN）。
        """
        if key not in self.conns:
            return "<没有这个端口>"
        e = self.expr[key]
        while e.startswith("(") and e.endswith(")") and _balanced(e):
            e = e[1:-1]
        if e == "":
            return "OPEN"
        out, pos = [], 0
        for m in TOKEN.finditer(e):
            out.append(e[pos:m.start()])
            pos = m.end()
            t = m.group(0)
            if m.group(1):                                       # 常量字面量
                v = norm_lit(t)
            elif t in self.const:                               # 常量网络（tie_*）
                v = self.const[t]
            else:
                others = sorted(x if x[0] != "<top>" else (x[1], "\u0000") for x in self.members[self.find(t)] if x != key)
                if not others:
                    out.append("OPEN" if self.port_dir(key) in ("output", "inout") else "UNDRIVEN")
                    continue
                out.append("K(" + ",".join(f"{a}.{b}" if b != "\u0000" else f"pin:{a}" for a, b in others) + ")")
                continue
            d = self.port_dir(key)
            if (d in ("output", "inout")) or (d == "input" and v == "z"):
                out.append("OPEN")
            else:
                out.append("C:" + v)
        out.append(e[pos:])
        return "".join(out)


def compare(a: Netlist, b: Netlist, insts=None) -> list:
    keys = sorted(set(a.conns) | set(b.conns))
    if insts:
        keys = [k for k in keys if k[0] in insts]
    return [(k, a.canon(k), b.canon(k)) for k in keys if a.canon(k) != b.canon(k)]


def _pin(p) -> str:
    """引脚的规范形式：方向 + 位宽。"""
    d, msb, lsb = p
    hi, lo = vparse.eval_int(msb), vparse.eval_int(lsb)
    w = "?" if hi is None or lo is None else str(hi - lo + 1)
    return f"{d}[{w}]"


def pin_compare(a: Netlist, b: Netlist) -> list:
    """顶层引脚差异：[(名字, A 侧, B 侧)]，一侧没有这个引脚时写 <没有>。"""
    out = []
    for n in sorted(set(a.pins) | set(b.pins)):
        pa = _pin(a.pins[n]) if n in a.pins else "<没有>"
        pb = _pin(b.pins[n]) if n in b.pins else "<没有>"
        if pa != pb:
            out.append((n, pa, pb))
    return out


def main(argv=None):
    p = argparse.ArgumentParser(description="两个顶层网表的结构比对")
    p.add_argument("a")
    p.add_argument("b")
    p.add_argument("--mods-a", required=True, help="A 侧的模块目录（空壳所在目录）")
    p.add_argument("--mods-b", required=True)
    p.add_argument("--inc-a", default=None)
    p.add_argument("--inc-b", default=None)
    p.add_argument("--expect", nargs="*", default=[], help="允许不同的 实例.端口")
    p.add_argument("--expect-pin", nargs="*", default=[], help="允许不同的顶层引脚")
    p.add_argument("--insts", nargs="*", default=None, help="只比较这些实例")
    a = p.parse_args(argv)
    A = Netlist(Path(a.a), module_dirs([a.mods_a]), [a.inc_a] if a.inc_a else [])
    B = Netlist(Path(a.b), module_dirs([a.mods_b]), [a.inc_b] if a.inc_b else [])
    diffs = compare(A, B, a.insts)
    n = len([k for k in set(A.conns) | set(B.conns) if not a.insts or k[0] in a.insts])
    print(f"比较 {n} 个实例端口，不同 {len(diffs)} 个")
    for (inst, port), x, y in diffs:
        print(f"  {inst}.{port}\n      A: {x}\n      B: {y}")
    pdiffs = pin_compare(A, B)
    print(f"比较 {len(set(A.pins) | set(B.pins))} 个顶层引脚，不同 {len(pdiffs)} 个")
    for name, x, y in pdiffs:
        print(f"  {name}: A {x} / B {y}")
    unexpected = [f"{k[0]}.{k[1]}" for k, _, _ in diffs if f"{k[0]}.{k[1]}" not in a.expect]
    unexpected += [f"pin:{k}" for k, _, _ in pdiffs if k not in a.expect_pin]
    if unexpected:
        print("预料之外的不同: " + ", ".join(unexpected))
        return 1
    print("RESULT: " + ("STRUCT_EQUIV（差异都在预期之内）" if diffs or pdiffs else "STRUCT_EQUIV（完全一致）"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
