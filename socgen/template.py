"""template.py — 输入件模板：把所有 IP 的端口按分类摆好，留两列空白给你填「分类 / 连到哪」。

    python -m socgen template [<soc.yaml>] [-o docs/输入件模板.md]

没给 soc.yaml 时只列 IP 库里的 IP；给了就把芯片顶层（顶层引脚分类）也按当前工程列出来。
"""
import re
from pathlib import Path

from . import pipeline

# 分类词表：写进模板第 0 节，也是「提示词里怎么说」的对照表
CATS = [
    ("clk / rst", "ip yaml 的 clocks / resets（成对）", "时钟复位 CRG", "一行一对，clk 在前 rst 在后；只有时钟没有复位要注明"),
    ("总线", "ip yaml 的 interfaces", "总线", "协议 + 主/从，整组连，带地址窗口"),
    ("中断", "ip yaml 的 interrupts + soc.yaml 的 irqs", "CPU 中断", "写中断号 + CPU"),
    ("rb_cfg / rb_sts", "signals + soc.yaml 的 rb_groups / rb_conns", "RB_CTL", "cfg 从寄存器块出、sts 回寄存器块"),
    ("dft", "signals + soc.yaml 的 dft_conns", "DFT", "dft_ 开头，扫描链用 chain 分组"),
    ("维测", "soc.yaml 的 dbg", "维测", "引到顶层引脚；已导出同名的复用，已连网络的扇出"),
    ("io", "soc.yaml 的 io", "IO", "经 soc_io 到 PAD 引脚"),
    ("tie / open / net", "ip yaml 的 pins", "—", "常量 / 悬空 / 内部网络"),
    ("unused", "soc.yaml 实例的 unused", "—", "整个 IP 不用这个端口"),
]


def _stem(n: str) -> str:
    return re.sub(r"\d+$", "", n)


def _groups(ports: list) -> list:
    """把连续的「同前缀 + 尾号递增」的端口压成一组：DDR_AD[0-15] ×16。"""
    out, i = [], 0
    while i < len(ports):
        p = ports[i]
        st = _stem(p.name)
        if st != p.name and len(st) >= 2:
            j = i + 1
            while j < len(ports) and _stem(ports[j].name) == st:
                j += 1
            if j - i >= 3:
                out.append((f"{st}[{p.name[len(st):]}..{ports[j - 1].name[len(st):]}]", ports[i:j], True))
                i = j
                continue
        out.append((p.name, [p], False))
        i += 1
    return out


def _dir(p) -> str:
    return {"input": "in", "output": "out", "inout": "inout"}.get(p.dir, p.dir)


def _shown_dir(d) -> str:
    """文档里写 IP 库目录：在仓库里就写相对仓库的路径（ip_catalog），不把本机的绝对路径写进要发出去的文档；
    库在仓库外面时只写目录名。"""
    try:
        rel = Path(d).resolve().relative_to(Path(__file__).resolve().parent.parent)
    except ValueError:
        return Path(d).name
    return rel.as_posix()


def _pairs(ip) -> list:
    rsts = list(ip.resets)
    used = [False] * len(rsts)
    out = []
    for c in ip.clocks:
        mate = None
        for i, r in enumerate(rsts):
            if not used[i] and r.get("domain") == c.get("domain"):
                mate, used[i] = r, True
                break
        out.append((c, mate))
    for i, r in enumerate(rsts):
        if not used[i]:
            out.append((None, r))
    return out


def _ip_block(ip) -> list:
    """一个 IP 一段：接口 / 时钟复位（成组）/ 中断 / 已分类引脚 / 待分类端口。"""
    ports = {p.name: p for p in ip.mod.ports}
    lines = [f"#### {ip.name} · {ip.title}", "",
             f"分类 `{ip.category}` ｜ {len(ip.mod.ports)} 端口" +
             (f" ｜ 来源 `{ip.source}`" if ip.source else "") + (f" ｜ 真实 RTL `{ip.rtl}`" if ip.rtl else ""), ""]
    lines += ["| 端口 | 方向 | 宽 | 现在的分类 | 要填：分类 | 要填：连到哪 |", "|---|---|---|---|---|---|"]
    seen = set()
    for itf in ip.interfaces:
        w = sum(1 for _ in itf.sig.values())
        clk = f"，时钟 `{itf.clock}`" if itf.clock else ""
        lines.append(f"| `{itf.name}`（整组 {w} 根） | {'主' if itf.role == 'master' else '从'} | "
                     f"{itf.proto}/{itf.profile} | 总线{clk} |  |  |")
        seen |= set(itf.sig.values())
    for clk, rst in _pairs(ip):
        cp = clk["port"] if clk else None
        rp = rst["port"] if rst else None
        label = f"{cp} / {rp}" if (cp and rp) else (cp or rp)
        dom = (clk or rst).get("domain") or "?"
        pol = f"，{'低' if (rst or {}).get('pol') == 'low' else '高'}有效" if rp else "，无复位"
        w = f"{ip.width(cp) if cp else '-'} / {ip.width(rp) if rp else '-'}"
        lines.append(f"| `{label}` | in | {w} | 时钟复位（成组，默认域 `{dom}`{pol}） |  |  |")
        seen |= {x for x in (cp, rp) if x}
    for intr in ip.interrupts:
        src = ", ".join(s["port"] for s in intr.get("sources") or [])
        lv = "/".join(sorted({s.get("level", "") for s in intr.get("sources") or []}))
        lines.append(f"| `{src}` | in | 1 | 中断 `{intr['name']}`（{lv} 有效） |  |  |")
        seen |= {s["port"] for s in intr.get("sources") or []}
    disp = ip.dispositions()
    pins = ip.pins or {}
    for port, pin in (pins.get("export") or {}).items():
        lines.append(f"| `{port}` | {_dir(ports[port]) if port in ports else ''} | {ip.width(port)} | "
                     f"引脚导出 → `{pin}` |  |  |")
    for bname, b in (pins.get("bus") or {}).items():
        bits = b.get("bits", "")
        if not isinstance(bits, str):
            bits = " / ".join(str(x) for x in (bits.values() if isinstance(bits, dict) else bits))
        lines.append(f"| `{bname}`（{b['width']} 位，位名 `{bits}`） | {b.get('dir', '')} | "
                     f"{b['width']} | 总线导出（位级引脚） |  |  |")
    for port, val in (pins.get("tie") or {}).items():
        lines.append(f"| `{port}` | {_dir(ports[port]) if port in ports else ''} | {ip.width(port)} | "
                     f"tie 常量 `{val}` |  |  |")
    for key, name in (("open", "open 悬空"), ("net", "net 内部网络")):
        for port in pins.get(key) or []:
            lines.append(f"| `{port}` | {_dir(ports[port]) if port in ports else ''} | {ip.width(port)} | {name} |  |  |")
    sig = [ports[x] for x in ip.signals if x in ports]
    for label, grp, big in _groups(sig):
        kinds = " ".join(sorted({disp.get(p.name, {}).get("kind", "?") for p in grp}))
        lines.append(f"| `{label}` | {_dir(grp[0])} | {ip.width(grp[0].name)}"
                     f"{' ×' + str(len(grp)) if big else ''} | 信号（逐根连，{kinds}） |  |  |")
        seen |= {p.name for p in grp}
    rest = [p for p in ip.mod.ports if p.name not in seen and p.name not in disp]
    for label, grp, big in _groups(rest):
        lines.append(f"| `{label}` | {_dir(grp[0])} | {ip.width(grp[0].name)}"
                     f"{' ×' + str(len(grp)) if big else ''} | ⚠ 还没分类 |  |  |")
    if not rest:
        lines += ["", "> 没有待分类端口。"]
    lines.append("")
    return lines


def _top_block(d, plan) -> list:
    """芯片顶层：顶层引脚按类归堆（数量 + 例子），再给一张全表（大总线按前缀压缩）。"""
    if plan is None:
        return ["（设计描述有错，顶层引脚没法列；先把 validate 跑过再来。）", ""]
    dbg = {r["pin"] for r in plan.dbgrows}
    pad = {r["pad"] for r in plan.iorows}
    dft = set()
    for x in d.dft_conns:
        for ref in (x.a, x.b):
            if ref.startswith("top:"):
                dft.add(ref[4:])
    def _top(v):
        return v[4:] if isinstance(v, str) and v.startswith("top:") else None
    clk, rst = set(), set()
    for inst in d.insts:
        for v in inst.clk_bind.values():
            if _top(v):
                clk.add(_top(v))
        for v in inst.rst_bind.values():
            if _top(v):
                rst.add(_top(v))
    ext_of = {}                              # 顶层引脚 -> 它属于哪个外部接口
    for e in d.externals.values():
        for n in plan.pins:
            if n == e.name or n.startswith(e.name + "_"):
                ext_of[n] = e.name
    clk_re = re.compile(r"(^|_)(clk|clock)(_|$)", re.I)
    rst_re = re.compile(r"(^|_)(rst|reset|por)(_|$)", re.I)
    rows = []
    for name, pin in plan.pins.items():
        if name in dbg:
            k = "维测"
        elif name in pad:
            k = "IO PAD"
        elif name in dft or name.startswith("dft"):
            k = "DFT"
        elif name in clk:
            k = "时钟"
        elif name in rst:
            k = "复位"
        elif name in ext_of:
            k = f"外部接口 {ext_of[name]}"
        elif clk_re.search(name):
            k = "时钟"
        elif rst_re.search(name):
            k = "复位"
        else:
            k = "普通导出引脚"
        rows.append((name, k, pin))
    order = ["时钟", "复位", "DFT", "维测", "IO PAD", "外部接口", "普通导出引脚"]
    lines = [f"顶层模块 `{d.top}`（工程 `{d.name}`）｜ 顶层引脚 {len(plan.pins)} 个 ｜ 外部接口 "
             f"{len(d.externals)} 个", "", "| 类 | 数量 | 例子 |", "|---|---|---|"]
    for k in order:
        hit = [r for r in rows if r[1] == k or r[1].startswith(k)]
        if hit:
            lines.append(f"| {k} | {len(hit)} | {', '.join('`' + h[0] + '`' for h in hit[:6])}"
                         f"{' …' if len(hit) > 6 else ''} |")
    lines += ["", "全表（大总线按前缀压缩；要改分类就填最后两列）：", "",
              "| 顶层引脚 | 方向 | 宽 | 现在的分类 | 要填：分类 | 要填：连到哪 |", "|---|---|---|---|---|---|"]
    port_names = [type("P", (), {"name": n, "dir": p.dir})() for n, p in plan.pins.items()]
    klass = {r[0]: r[1] for r in rows}
    for label, grp, big in _groups(port_names):
        n0 = grp[0].name
        lines.append(f"| `{label}` | {_dir(grp[0])} | {plan.pins[n0].width or 1}"
                     f"{' ×' + str(len(grp)) if big else ''} | {klass.get(n0, '')} |  |  |")
    lines.append("")
    return lines


def render(catalog=None, spec=None, catalog_dir=None) -> str:
    from . import catalog as cat_mod
    from .design import default_catalog_dir
    c = catalog if catalog is not None else cat_mod.Catalog(catalog_dir or default_catalog_dir())
    d = plan = None
    if spec:
        d, plan = pipeline.load(spec, catalog_dir)
    out = ["# 输入件模板：所有 IP + 芯片顶层", "",
           "> 这是「你口述、我落地」用的填空表：每个 IP 的端口已经按现在的分类摆好了，",
           "> 你要改分类 / 加连接，就在最后两列填，或者直接在提示词里按 `u_a.port → u_b.port` 说。",
           "> 重新生成：`python -m socgen template <soc.yaml> -o docs/输入件模板.md`（会覆盖本文件）。", "",
           "## 0 怎么填（四条约定）", "",
           "> 下面的写法举例取自多视图示例工程 `projects/demo_views`，名字换成你自己的即可。", "",
           "### 0.1 分类词表（一根信号只归一类）", "",
           "| 分类 | 写到哪 | 哪个视图 | 说明 |", "|---|---|---|---|"]
    for a, b, v, note in CATS:
        out.append(f"| `{a}` | {b} | {v} | {note} |")
    out += ["", "### 0.2 时钟和复位一定成组", "",
            "一个 IP 的时钟和复位写成一对：`pclk / presetn（低有效，域 apb）`。有几对写几对；",
            "只有时钟没有复位（比如 `osc_clk`）要单独写并注明「无复位」。",
            "绑定时成组绑：`u_dw_ssi 的 pclk/presetn → 域 apb`；`u_glue 的 clk/rst_n → 顶层引脚 clk_glue / rst_glue_n`。",
            "CRG 视图里一行就是一对，时钟和复位不会拆开出现。", "",
            "### 0.3 连接怎么写", "",
            "- 点对点：`u_rb.cfg_uart_en → u_glue.cfg_uart_en`",
            "- 引到顶层：`u_crg.clk_core → 顶层引脚 clk_core_out`（已连成网络的会自动扇出）",
            "- 绑域（成组）：`u_uart 的 pclk/presetn → 域 apb`",
            "- 同名自动连：`u_rb 和 u_glue 的同名端口自动连`（不用一根根写）",
            "- 总线：`u_chiptop.axi4_mem_0 → u_xbar.m0`（带地址窗口就写 `0x10000000/0x40000000`）",
            "- 中断：`u_uart.irq → 中断号 5（CPU u_chiptop）`",
            "- 维测：`u_chiptop.jtag_TDO → 顶层引脚 jtag_TDO（组 jtag）`",
            "- IO：`u_uart.uart_txd → PAD pad_uart_txd（组 uart）`", "",
            "### 0.4 提示词示例", "",
            "> 分类：`u_rb` 的 `cfg_uart_en`、`cfg_uart_baud` 归 RB 分组 `uart`；`dft_scan_*` 归 DFT。",
            "> 连接：`u_rb.cfg_uart_en → u_glue.cfg_uart_en`；`u_dft.dft_scan_en → u_rb.dft_scan_en`、`u_glue.dft_scan_en`。",
            "> CRG：`u_glue` 的 `clk/rst_n` 成组绑顶层引脚 `clk_glue / rst_glue_n`；`u_ddrc_top` 的 `osc_clk` 无复位，绑顶层引脚 `osc_clk`。",
            "> 顶层：`clk_ref` 是时钟、`por_n`/`ext_rst_n` 是复位、`dft_scan_clk` 是 DFT 时钟、`pad_*` 是 IO PAD。", "",
            "## 1 芯片顶层", ""]
    out += _top_block(d, plan) if d is not None else ["（没给 soc.yaml，只列 IP 库）", ""]
    out += ["## 2 IP 清单", "",
            f"IP 库共 {len(c.ips)} 个 IP（目录 `{_shown_dir(c.dir)}`）。按分类分组：", ""]
    cats = {}
    for ip in c.ips.values():
        cats.setdefault(ip.category, []).append(ip)
    for k in sorted(cats):
        out += [f"### {k}（{len(cats[k])} 个）", ""]
        for ip in sorted(cats[k], key=lambda x: x.name):
            out += _ip_block(ip)
    return "\n".join(out).rstrip() + "\n"


def write(path, catalog_dir=None, spec=None) -> Path:
    txt = render(None, spec, catalog_dir)
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(txt, encoding="utf-8", newline="\n")
    return p
