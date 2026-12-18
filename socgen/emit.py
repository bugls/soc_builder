"""emit.py — 由 Plan 生成文件：顶层 RTL、flist、地址表、连线文档。

生成的顶层风格与交付版一致：ANSI 端口、命名连接、中文分段注释、LF 行尾。
端口数很多的实例（例如 ddrc_top）单独放进 rtl/include/。
"""
import csv
import io
import re
import shutil
from pathlib import Path

from .design import hexu
from .plan import Plan

BIG_INSTANCE = 200          # 端口数超过它的实例放进 include 文件


# ---------------------------------------------------------------------------- 小工具
def _param_val(v):
    """实例参数：纯数字转成整数（统一格式），表达式字符串原样保留。"""
    s = str(v).strip()
    if re.fullmatch(r"\d+", s):
        return int(s)
    if re.fullmatch(r"0[xX][0-9a-fA-F_]+", s):
        return int(s.replace("_", ""), 16)
    return s


def _lit(v) -> str:
    """参数值的 Verilog 写法：较大的数用带下划线的 32 位十六进制。"""
    if not isinstance(v, int):
        return str(v)
    if v < 0x1000:
        return str(v)
    return "32'h" + "_".join(f"{v:08X}"[i:i + 4] for i in range(0, 8, 4))


def _rng(width) -> str:
    """位宽范围 "[31:0] "；1 位是空串。"""
    return f"[{width - 1}:0] " if width and width > 1 else ""


def _rngl(width) -> str:
    """位宽范围 "[31:0]"；1 位是空串。"""
    return f"[{width - 1}:0]" if width and width > 1 else ""


def _fmt_size(size) -> str:
    """窗口大小的显示：256B / 4KB / 64KB / 1MB / 4GB。"""
    if not size:
        return "?"
    for shift, unit in ((30, "GB"), (20, "MB"), (10, "KB")):
        if size >= 1 << shift and size % (1 << shift) == 0:
            return f"{size >> shift}{unit}"
    return str(size)


def _profile(p) -> str:
    """版本档的显示后缀："/axi4"；自定义或没有版本档时为空。"""
    return "" if p in (None, "custom") else f"/{p}"


def _ver(pm, ps) -> str:
    """两端版本一样就写一个，不一样写成 "AXI4 -> AXI3"。"""
    a, b = (pm or "custom").split("/")[-1], (ps or "custom").split("/")[-1]
    return a if a == b else f"{a} -> {b}"


def _wire_groups(wires: list) -> list:
    """把相邻、位宽相同的网络并到一行（交付版的写法）。"""
    out, cur = [], []
    for w in wires:
        if cur and (w.width != cur[0].width or w.kind != cur[0].kind or len(", ".join(x.name for x in cur)) > 96):
            out.append(cur)
            cur = []
        cur.append(w)
    if cur:
        out.append(cur)
    return out


# ---------------------------------------------------------------------------- RTL
def header_comment(design, plan: Plan) -> list:
    d = design
    out = [f"// {d.top}.v — 由 soc_builder 生成，不要手改；改 {d.path.name} 后重新生成。",
           "//", f"//   工程：{d.title}"]
    for ln in (d.note or "").strip().splitlines():
        out.append(f"//   {ln}")
    out += ["//", "//   成组连接（一条连接在 GUI / 描述里是一根线，这里展开成逐信号连线）："]
    for b in plan.buses:
        ver = _ver(b["profile_m"], b["profile_s"])
        line = f"//     {b['title']}{ver:<24s} {b['m']}  ->  {b['s']}"
        if b.get("window") and b["window"][0] is not None:
            line += f"    窗口 {hexu(b['window'][0])} / {hexu(b['window'][1])}"
        elif b.get("base") is not None:
            line += f"    @ {hexu(b['base'])}（{_fmt_size(b['size'])}）"
        out.append(line)
    doms = d.domain_summary()
    if doms:
        out += ["//", "//   时钟域（来自 " + ", ".join(sorted({x['inst'] for x in doms})) + "）："]
        for dom in doms:
            out.append(f"//     {dom['name']:<10s} 时钟 {dom['clk']:<14s} 复位 {(dom['rst'] or '无复位'):<16s}"
                       f" 同步组 {dom['group']}")
    if plan.siglinks:
        out += ["//", "//   信号级连接（RB_CTL / DFT 视图）："]
        for s in plan.siglinks:
            a, b = plan.sig_ends(s)                   # 驱动 -> 接收（不看书写的先后）
            out.append(f"//     {s['section'].upper():<4s} {a}  ->  {b}"
                       f"{'    （同名自动匹配）' if s['auto'] else ''}")
    if plan.dbgrows:
        out += ["//", "//   维测信号（直接引到顶层引脚）："]
        for w in plan.dbgrows:
            out.append(f"//     {w['src']}  ->  {w['pin']}" + (f"    [{w['group']}]" if w["group"] else ""))
    if plan.iorows:
        out += ["//", f"//   IO 视图：经 IO 模块 {design.io_instance}（{design.io_module}）送到顶层 PAD："]
        for w in plan.iorows:
            out.append(f"//     {w['src']}  ->  {design.io_instance}  ->  {w['pad']}"
                       + (f"    [{w['group']}]" if w["group"] else ""))
    return out


def pseudo_text(plan: Plan, p: dict) -> list:
    """伪模块实例（IO 模块）的文本。"""
    out = ["  // " + "=" * 75,
           f"  // {p['title']}（伪模块，端口按 soc.yaml 的 io 条目生成）    {p['instance']}    （{p['module']}）",
           "  // " + "=" * 75, f"  {p['module']} {p['instance']} ("]
    pw = max(len(x["name"]) for x in p["ports"])
    n = len(p["ports"])
    for k, x in enumerate(p["ports"]):
        out.append(f"    .{x['name']:<{pw}s} ( {x['conn']} ){',' if k != n - 1 else ''}")
    out.append("  );")
    return out


def pseudo_module_text(plan: Plan, p: dict) -> str:
    """伪模块的文件：PAD 侧端口 inout，核心侧端口方向与小 IP 相反，里面把两头接通。
    真实设计里这个模块换成 IO pad cell / IO 复用逻辑，端口契约不变。"""
    L = [f"// {p['module']}.v — {p['title']}（由 soc_builder 生成，不要手改）。",
         "// PAD 侧端口是 inout，直接送到顶层引脚；核心侧端口和小 IP 的端口相连。",
         "// 现在只是把两头接通（单向的用 assign，双向的用 tran）；真实设计里换成 IO pad cell / IO 复用逻辑。",
         "`timescale 1ps/1ps", "", f"module {p['module']} ("]
    ports = p["ports"]
    w = max(len(x["name"]) for x in ports)
    for k, x in enumerate(ports):
        rng = f"[{x['width'] - 1}:0] " if x["width"] and x["width"] > 1 else ""
        L.append(f"  {x['dir']:<6s} {rng}{x['name']:<{w}s}{',' if k != len(ports) - 1 else ''}")
    L += [");", ""]
    for x in ports:
        pad = x.get("pad")
        if not pad:
            continue
        if x["dir"] == "input":                  # 小 IP 的输出 -> IO 模块的输入 -> PAD
            L.append(f"  assign {pad} = {x['name']};")
        elif x["dir"] == "output":               # PAD -> IO 模块的输出 -> 小 IP 的输入
            L.append(f"  assign {x['name']} = {pad};")
        else:                                    # 双向：PAD 和核心侧直接接通（双向开关 tran）
            L.append(f"  tran ({pad}, {x['name']});")
    L += ["", "endmodule", ""]
    return "\n".join(L)


def instance_text(design, inst, plan: Plan) -> list:
    """一个实例的文本（含注释头）。每个端口都显式列出。"""
    ip = inst.ip
    out = ["  // " + "=" * 75, f"  // {ip.title}    {inst.name}    （{ip.name}）", "  // " + "=" * 75]
    params = {k: v for k, v in plan.params.get(inst.name, {}).items()}
    for k, v in inst.params.items():
        params.setdefault(k, _param_val(v))
    head = f"  {ip.name} "
    if params:
        w = max(len(k) for k in params)
        head += "#(\n" + ",\n".join(f"    .{k:<{w}s} ( {_lit(v)} )" for k, v in params.items()) + "\n  ) "
    out.append(head + f"{inst.name} (")
    pw = max(len(p.name) for p in ip.mod.ports)
    n = len(ip.mod.ports)
    for k, p in enumerate(ip.mod.ports):
        expr = plan.conn.get((inst.name, p.name)) or ""
        out.append(f"    .{p.name:<{pw}s} ( {expr} ){',' if k != n - 1 else ''}")
    out.append("  );")
    return out


def top_text(design, plan: Plan) -> str:
    """完整的顶层文件。大实例的文件名记进 plan.includes。"""
    d = design
    L = header_comment(d, plan) + ["", "`timescale 1ps/1ps", "", f"module {d.top} ("]
    # ---- 端口表：按时钟发生器 / 实例 / 外部引脚组分段 ----
    by_owner: dict = {}
    for name, p in plan.pins.items():
        owner = (p.srcs[0].split(".")[0].split(" ")[0] if p.srcs else "") or "其它"
        by_owner.setdefault(owner, []).append(name)
    order = ([i.name for i in d.insts if i.name in by_owner] + [e for e in d.externals if e in by_owner]
             + [s for s in by_owner if s not in d.instances and s not in d.externals])
    names = [n for s in order for n in by_owner[s]]
    rng_w = max((len(_rng(plan.pins[n].width)) for n in names), default=0)
    for owner in order:
        inst, ext = d.instances.get(owner), d.externals.get(owner)
        if inst is not None and inst.ip is not None:
            title = f"{inst.ip.title}：{owner} 的引脚"
        elif ext is not None:
            title = f"外部引脚组 {owner}：{ext.proto.title}{_profile(ext.profile)} {ext.role}"
        else:
            title = "其它引脚"
        L += ["", f"  // ---- {title} ----"]
        for n in by_owner[owner]:
            p = plan.pins[n]
            decl = _rng(p.width)
            L.append(f"  {p.dir:<6s} wire {decl}{' ' * (rng_w - len(decl))}{n}{',' if n != names[-1] else ''}")
    L += [");", ""]

    def bar(title):
        L.extend(["  // " + "=" * 75, f"  // {title}", "  // " + "=" * 75])

    # ---- 1. 网络声明（按用途分段）----
    bar("1. 网络（由成组连接展开；每个分段的注释写明属于哪条连接）")
    groups: dict = {}
    for w in plan.wires.values():
        groups.setdefault(w.comment or "其它", []).append(w)
    for gi, (comment, ws) in enumerate(groups.items()):
        if gi:
            L.append("")
        L.append(f"  // {comment}")
        for grp in _wire_groups(ws):
            L.append(f"  {grp[0].kind} {_rng(grp[0].width)}{', '.join(x.name for x in grp)};")
    # ---- 2. 常量网络 ----
    if plan.tie_nets:
        L += ["", "  // 常量网络：输出 / 双向端口不能直接接常量"]
        for (v, width), (name, _vv, ww, lit) in plan.tie_nets.items():
            L.append(f"  supply{v} {_rng(width)}{name};" if v in (0, 1) else f"  wire {_rng(ww)}{name} = {lit};")
    # ---- 3. 译码 / 选择 / 中断归并 / 粘合逻辑 ----
    if plan.glue:
        L.append("")
        bar("2. 译码 / 选择 / 中断归并 / 粘合逻辑（由 socgen 生成）")
        for title, lines in plan.glue:
            L.append(f"  // ---- {title} ----")
            for ln in lines:
                L.append("  " + ln if ln.strip() else ln)
            L.append("")
    # ---- 4. 实例 ----
    L.append("")
    bar("3. 实例")
    for inst in d.insts:
        if inst.ip is None:
            continue
        if len(inst.ip.mod.ports) > BIG_INSTANCE:
            fname = f"{inst.name}_inst.vh"
            plan.includes[inst.name] = fname
            L += [f"  // 端口数 {len(inst.ip.mod.ports)}，实例放在 rtl/include/{fname}",
                  f'  `include "{fname}"', ""]
        else:
            L += instance_text(d, inst, plan) + [""]
    for p in plan.pseudo:
        L += pseudo_text(plan, p) + [""]
    L += ["endmodule", ""]
    return "\n".join(L)


def include_text(design, inst, plan: Plan) -> str:
    head = [f"// {inst.name}_inst.vh — {inst.ip.title}的实例 {inst.name}（由 soc_builder 生成，不要手改）。",
            f"// 被 {design.top}.v 包含。", ""]
    return "\n".join(head + instance_text(design, inst, plan) + [""])


# ---------------------------------------------------------------------------- 文档
def addr_map_text(design, plan: Plan) -> str:
    L = [f"# 地址表 — {design.title}", "",
         "由 soc_builder 生成。`是` 表示设计描述里没有给 base，由工具按顺序分配。", "",
         "| 从设备 | IP | 挂在哪条总线下 | 基地址 | 大小 | 自动 |", "|---|---|---|---|---|---|"]
    for a in sorted(plan.addr, key=lambda x: (x["base"] is None, x["base"] or 0)):
        L.append(f"| {a['inst']} | {a['ip']} | {a['bus']} | {hexu(a['base'])} | {_fmt_size(a['size'])} | "
                 f"{'是' if a.get('auto') else ''} |")
    return "\n".join(L) + "\n"


def addr_map_header(design, plan: Plan) -> str:
    L = [f"/* addr_map.h — {design.title} 的地址表（由 soc_builder 生成，不要手改） */",
         "#ifndef SOC_ADDR_MAP_H", "#define SOC_ADDR_MAP_H", ""]
    for a in sorted(plan.addr, key=lambda x: (x["base"] is None, x["base"] or 0)):
        stem = re.sub(r"[^A-Za-z0-9]", "_", a["inst"]).upper()
        L.append(f"#define {stem}_BASE 0x{a['base']:08X}UL")
        if a["size"]:
            L.append(f"#define {stem}_SIZE 0x{a['size']:X}UL")
    return "\n".join(L + ["", "#endif", ""])


def wiring_doc(design, plan: Plan) -> str:
    d = design
    L = [f"# 连线说明 — {d.title}", "", "由 soc_builder 生成：每条成组连接展开后的逐信号连线。", ""]
    L += ["## 成组连接一览", "",
          "| 连接 | 主侧 | 从侧 | 协议 | 版本 | 地址 / 窗口 |", "|---|---|---|---|---|---|"]
    for b in plan.buses:
        pm, ps = _profile(b["profile_m"]), _profile(b["profile_s"])
        if b.get("window") and b["window"][0] is not None:
            w = f"{hexu(b['window'][0])} / {hexu(b['window'][1])}"
        elif b.get("base") is not None:
            w = f"{hexu(b['base'])}（{_fmt_size(b['size'])}）"
        else:
            w = ""
        L.append(f"| {b['tag']} | {b['m']} | {b['s']} | {b['title']} | {_ver(b['profile_m'], b['profile_s'])} | {w} |")
    L += ["", "## 逐信号连线", ""]
    by_tag: dict = {}
    for r in plan.rows:
        by_tag.setdefault(r.conn, []).append(r)
    for b in plan.buses:
        rows = by_tag.get(b["tag"], [])
        if not rows:
            continue
        pm, ps = _profile(b["profile_m"]), _profile(b["profile_s"])
        L += [f"### {b['tag']}：{b['m']} -> {b['s']}（{b['title']}，{_ver(b['profile_m'], b['profile_s'])}）",
              "", "| 信号 | 主侧端口 | 从侧端口 | 主侧位宽 | 从侧位宽 | 处理 | 说明 |",
              "|---|---|---|---|---|---|---|"]
        for r in rows:
            L.append(f"| {r.signal} | `{r.m_port}` | `{r.s_port}` | {r.m_w} | {r.s_w} | {r.action} | {r.note} |")
        L.append("")
    doms = d.domain_summary()
    if doms:
        L += ["## 时钟域", "", "| 域 | 时钟 | 复位 | 极性 | 同步组 | 提供者 |", "|---|---|---|---|---|---|"]
        for dom in doms:
            L.append(f"| {dom['name']} | {dom['clk']} | {dom['rst'] or '无'} | {dom['pol']} | {dom['group']} | "
                     f"{dom['inst']} |")
    if plan.siglinks:
        L += ["", "## 信号级连接（RB_CTL / DFT）", "", "| 视图 | 驱动 | 接收 | 网络 | 分组 | 来源 |",
              "|---|---|---|---|---|---|"]
        for s in plan.siglinks:
            a, b = plan.sig_ends(s)
            L.append(f"| {s['section'].upper()} | `{a}` | `{b}` | `{s['net']}` | {s['group']} | "
                     f"{'同名自动' if s['auto'] else '显式'} |")
    if plan.dbgrows:
        L += ["", "## 维测信号", "", "| 信号 | 顶层引脚 | 分组 | 位宽 |", "|---|---|---|---|"]
        for w in plan.dbgrows:
            L.append(f"| `{w['src']}` | `{w['pin']}` | {w['group']} | {w['width']} |")
    if plan.iorows:
        L += ["", f"## IO 视图（经 {design.io_instance} / {design.io_module}）", "",
              "| 信号 | 核心侧网络 | 顶层 PAD | 分组 | 位宽 |", "|---|---|---|---|---|"]
        for w in plan.iorows:
            L.append(f"| `{w['src']}` | `{w['core']}` | `{w['pad']}` | {w['group']} | {w['width']} |")
    if d.irqs:
        L += ["", "## 中断", "", "| 来源 | 顶层引脚 | 编号 | CPU |", "|---|---|---|---|"]
        for w in d.irqs:
            L.append(f"| `{w.src}` | `{w.pin or '自动'}` | {'' if w.num is None else w.num} | {w.cpu or ''} |")
    return "\n".join(L) + "\n"


def conn_csv(plan: Plan) -> str:
    """连线的机器可读版本：总线连接逐信号一行；信号级连接（RB / DFT）、维测、IO 各自接在后面。"""
    buf = io.StringIO()
    wr = csv.writer(buf, lineterminator="\n")
    wr.writerow(["conn", "signal", "m_port", "s_port", "m_width", "s_width", "action", "note"])
    for r in plan.rows:
        wr.writerow([r.conn, r.signal, r.m_port, r.s_port, r.m_w, r.s_w, r.action, r.note])
    for s in plan.siglinks:
        a, b = plan.sig_ends(s)
        wr.writerow([s["section"].upper(), s["net"], a, b, "", "",
                     "same_name" if s["auto"] else "direct", s["group"] or s["note"]])
    for w in plan.dbgrows:
        wr.writerow(["DBG", w["pin"], w["src"], "top:" + w["pin"], w["width"], w["width"],
                     w.get("mode", "direct"), w["group"] or w["note"]])
    for w in plan.iorows:
        wr.writerow(["IO", w["core"], w["src"], f"{plan.d.io_instance}.{w['port']}", w["width"], w["width"],
                     "pad " + w["pad"], w["group"] or w["note"]])
    return buf.getvalue()


def used_ips(design) -> list:
    out, seen = [], set()
    for inst in design.insts:
        if inst.ip is not None and inst.ip.name not in seen:
            seen.add(inst.ip.name)
            out.append(inst.ip)
    return out


def flist_text(design, real: bool, plan: Plan | None = None) -> str:
    """编译列表。real=True 时，IP 描述里登记了真实 RTL 的用真实 RTL，其余仍用空壳。"""
    name = "flist_rtl.f" if real else "flist_shells.f"
    L = [f"// {name} — {design.title}（由 soc_builder 生成）",
         "// 在工程输出目录（本文件所在目录）下执行：",
         f"//   <仿真器> -sverilog -top {design.top} -f {name}",
         "+incdir+rtl/include",
         f"rtl/{design.top}.v"]
    missing = []
    for ip in used_ips(design):
        if real and ip.rtl:
            L.append((design.cat.dir / ip.rtl).resolve().as_posix() + f"   // {ip.name} 的真实实现")
        else:
            L.append(f"rtl/modules/{ip.name}.v")
            if real:
                missing.append(ip.name)
    if real:
        L.insert(4, "// 仍用空壳的 IP（描述里没有登记真实 RTL）：" + (", ".join(missing) or "无"))
    for p in plan.pseudo if plan is not None else []:
        L.append(f"rtl/modules/{p['module']}.v   // IO 模块（伪模块空壳）")
    return "\n".join(L) + "\n"


def _w(path: Path, text: str) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return str(path)


def write_outputs(design, plan: Plan, outdir) -> list:
    """把生成物写到 outdir，返回写出的文件列表。"""
    out = Path(outdir)
    files = [_w(out / "rtl" / f"{design.top}.v", top_text(design, plan))]
    for inst in design.insts:
        if inst.ip is not None and inst.name in plan.includes:
            files.append(_w(out / "rtl" / "include" / plan.includes[inst.name],
                            include_text(design, inst, plan)))
    (out / "rtl" / "modules").mkdir(parents=True, exist_ok=True)
    for ip in used_ips(design):
        shutil.copyfile(design.cat.dir / ip.shell, out / "rtl" / "modules" / f"{ip.name}.v")
    for p in plan.pseudo:
        files.append(_w(out / "rtl" / "modules" / f"{p['module']}.v", pseudo_module_text(plan, p)))
    files.append(_w(out / "flist_shells.f", flist_text(design, False, plan)))
    if any(ip.rtl for ip in used_ips(design)):
        files.append(_w(out / "flist_rtl.f", flist_text(design, True, plan)))
    files.append(_w(out / "sw" / "addr_map.h", addr_map_header(design, plan)))
    files.append(_w(out / "docs" / "addr_map.md", addr_map_text(design, plan)))
    files.append(_w(out / "docs" / "wiring.md", wiring_doc(design, plan)))
    files.append(_w(out / "reports" / "conn.csv", conn_csv(plan)))
    return files
