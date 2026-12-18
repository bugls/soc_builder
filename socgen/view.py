"""view.py — 本地 GUI 用的画布数据：把设计描述和连线计划整理成节点、连线、地址表、诊断。

节点 = IP 实例或外部引脚组；每个接口是节点上的一个锚点（主口在右侧，从口在左侧；
外部主口的主口也在右侧，这样线总是从左往右）。连线 = 一条成组连接，带逐信号的展开结果。
设计描述本身有错、还没法展开时，节点和连线仍然按原始描述画出来，诊断照常给。
"""
LEVEL_RANK = {"info": 0, "warning": 1, "error": 2}
PROFILE_LABEL = {"axi3": "AXI3", "axi4": "AXI4", "axi4lite": "AXI4-Lite", "axi5": "AXI5",
                 "ahb": "AHB", "ahb_lite": "AHB-Lite", "ahb5": "AHB5",
                 "apb2": "APB2", "apb3": "APB3", "apb4": "APB4", "apb5": "APB5"}


def port_label(proto_title: str, profile: str | None, role: str) -> str:
    """锚点上的标签：AXI4-S / AHB-Lite-M / APB2-S；自定义接口用协议名。"""
    ver = PROFILE_LABEL.get(profile or "", proto_title)
    return f"{ver}-{'M' if role == 'master' else 'S'}"


def _port(proto, ref, name, role, profile, n, clock, domain, used, addr=False) -> dict:
    return {"id": ref, "name": name, "role": role, "side": "out" if role == "master" else "in",
            "proto": proto.name, "family": proto.family, "kind": proto.kind, "title": proto.title,
            "profile": profile, "label": port_label(proto.title, profile, role), "n": n,
            "clock": clock, "domain": domain, "addr": bool(addr),      # addr: 这个主口上可以写地址窗口
            "conn": used if used and used not in ("unused", "expose") else None,
            "state": used or "free"}            # c3 / unused / expose / free


def _worst(diags: list) -> str:
    return max((x["level"] for x in diags), key=lambda lv: LEVEL_RANK[lv], default="ok")


def design_view(d, plan=None) -> dict:
    """d: Design（已经读进来）；plan: Plan（设计描述有错时是 None）。"""
    used = dict(plan.used_ifaces) if plan else {}
    nodes = []
    for inst in d.insts:
        ip = inst.ip
        node = {"id": inst.name, "kind": "ip", "ip": inst.spec.get("ip"), "title": ip.title if ip else "?",
                "category": ip.category if ip else "?", "example": bool(ip and "示例" in ip.title),
                "params": dict(inst.params), "param_defaults": ip.env() if ip else {},
                "note": inst.spec.get("note") or "", "unused": list(inst.unused), "expose": list(inst.expose),
                "clocks": [{"port": c["port"], "domain": inst.clk_bind.get(c["port"])} for c in (ip.clocks if ip else [])],
                "irqs": [], "pin_alias": dict(inst.pin_alias), "ports": []}
        if ip is None:
            node["error"] = True
        for itf in (ip.interfaces if ip else []):
            proto = ip.protocol(itf)
            ref = f"{inst.name}.{itf.name}"
            node["ports"].append(_port(proto, ref, itf.name, itf.role, itf.profile, len(itf.sig), itf.clock,
                                       inst.clk_bind.get(itf.clock) if itf.clock else None, used.get(ref),
                                       getattr(itf, "addr", None)))
        for intr in (ip.interrupts if ip else []):
            node["irqs"].append({"name": intr["name"], "n": len(intr["sources"]),
                                 "pin": plan.irq_pin.get((inst.name, intr["name"])) if plan else None})
        nodes.append(node)

    for ext in d.externals.values():
        proto, sp = ext.proto, ext.spec
        node = {"id": ext.name, "kind": "ext", "name": ext.name, "title": f"外部引脚组 {ext.name}",
                "role": ext.role, "profile": ext.profile, "proto": proto.name, "family": proto.family,
                "pkind": proto.kind, "proto_title": proto.title, "clock": ext.clock, "params": dict(ext.params),
                "naming": dict(sp.get("naming") or {}), "only": sp.get("only"), "ties": dict(ext.ties),
                "pin_names": dict(sp.get("pins") or {}), "note": sp.get("note") or "",
                "npins": len(ext.sig), "pins": sorted(ext.sig.values()), "ports": []}
        node["ports"].append(_port(proto, ext.name, ext.name, ext.role, ext.profile, len(ext.sig), ext.clock,
                                   ext.clock, used.get(ext.name)))
        nodes.append(node)

    all_diags = [x.to_dict() for x in (plan.diags if plan else d.diags).sorted()]
    edges = []
    port_of = {p["id"]: p for n in nodes for p in n["ports"]}

    def blank_edge(tag: str, m: str, s: str) -> dict:
        """还没有逐信号表的连线：只有两个端点，按端点的协议着色。"""
        e = {"id": tag, "m": m, "s": s, "proto": "", "title": "", "kind": "bus", "pm": None, "ps": None,
             "same": True, "signals": None, "window": None, "base": None, "size": None, "auto": False,
             "async": False, "note": "", "ties": {}, "rows": [], "diags": [], "level": "error"}
        for ref, key in ((m, "pm"), (s, "ps")):
            p = port_of.get(ref)
            if p:
                e.update({key: p["profile"], "proto": e["proto"] or p["proto"], "title": e["title"] or p["title"],
                          "kind": p["kind"]})
        return e

    if plan:
        rows_by: dict = {}
        for r in plan.rows:
            rows_by.setdefault(r.conn, []).append(
                {"signal": r.signal, "m_port": r.m_port, "s_port": r.s_port, "m_w": r.m_w, "s_w": r.s_w,
                 "action": r.action, "note": r.note})
        auto = {a["tag"] for a in plan.addr if a.get("auto")}
        specs = {c.tag: c.spec for c in d.connections}
        for b in plan.buses:
            spec, dg = specs.get(b["tag"], {}), []
            for x in all_diags:
                if x["where"].get("conn") == b["tag"]:
                    dg.append(x)
            edges.append({"id": b["tag"], "m": b["m"], "s": b["s"], "proto": b["proto"], "title": b["title"],
                          "kind": b["kind"], "pm": b["profile_m"], "ps": b["profile_s"],
                          "same": b["profile_m"] == b["profile_s"], "signals": b.get("signals"),
                          "window": b["window"], "base": b["base"], "size": b["size"], "auto": b["tag"] in auto,
                          "async": bool(spec.get("async")), "note": spec.get("note") or "",
                          "ties": dict(spec.get("ties") or {}), "rows": rows_by.get(b["tag"], []),
                          "diags": dg, "level": _worst(dg)})
        drawn = {e["id"] for e in edges}
        for c in d.connections:
            if c.tag in drawn:
                continue
            # 展不开的连接（角色不对、不同族直连…）也要画出来：一条出错的连线，点得上、删得掉
            e = blank_edge(c.tag, c.m, c.s)
            e["diags"] = [x for x in all_diags if x["where"].get("conn") == c.tag]
            e["level"] = _worst(e["diags"]) if e["diags"] else "error"
            e.update(note=c.spec.get("note") or "", ties=dict(c.spec.get("ties") or {}))
            e["async"] = bool(c.spec.get("async"))
            edges.append(e)
    else:                                               # 设计描述本身有错：按原始描述把连线画出来
        for i, c in enumerate(d.connections):
            edges.append(blank_edge(f"r{i + 1}", c.m, c.s))

    irqs = [{"src": i.src, "pin": i.pin, "num": i.num, "cpu": i.cpu} for i in d.irqs]
    if plan:
        for (inst, irq), pin in plan.irq_pin.items():
            if not any(x["src"] == f"{inst}.{irq}" for x in irqs):
                irqs.append({"src": f"{inst}.{irq}", "pin": pin, "num": None, "cpu": None, "auto": True})
    try:
        domains = d.domain_summary()
    except Exception:
        domains = []
    return {
        "project": d.name, "top": d.top, "title": d.title, "note": d.note,
        "sync_groups": d.sync_groups, "domains": domains, "nodes": nodes, "edges": edges, "irqs": irqs,
        "addr": [dict(a) for a in plan.addr] if plan else [],
        "pins": [{"name": n, "dir": p.dir, "width": p.width} for n, p in sorted(plan.pins.items())] if plan else [],
        "diags": all_diags,
        "errors": sum(1 for x in all_diags if x["level"] == "error"),
        "warnings": sum(1 for x in all_diags if x["level"] == "warning"),
        "expandable": plan is not None,
        "views": {"crg": crg_view(d, plan), "rb": sig_view(d, plan, "rb"), "dft": sig_view(d, plan, "dft"),
                  "irq": irq_view(d, plan), "dbg": dbg_view(d, plan), "io": io_view(d, plan)},
    }


def catalog_view(cat) -> dict:
    """IP 库：左侧的 IP 列表，以及新建外部引脚组时用的协议 / 版本档 / 参数。"""
    protos = [{"name": p.name, "title": p.title, "kind": p.kind, "family": p.family,
               "profiles": [{"name": n, "label": PROFILE_LABEL.get(n, n)} for n in p.profiles],
               "params": dict(p.params)} for p in cat.protocols.values()]
    ips = []
    for name, ip in sorted(cat.ips.items()):
        ips.append({"name": name, "title": ip.title, "category": ip.category, "example": "示例" in ip.title,
                    "params": ip.env(), "domains": [dm["name"] for dm in ip.domains],
                    "exports": [{"port": port, "pin": d["pin"]} for port, d in ip.dispositions().items()
                                if d["kind"] == "export"],
                    "ports": [{"name": i.name, "role": i.role, "proto": ip.protocol(i).name,
                               "family": ip.protocol(i).family, "kind": ip.protocol(i).kind, "profile": i.profile,
                               "label": port_label(ip.protocol(i).title, i.profile, i.role), "n": len(i.sig)}
                              for i in ip.interfaces]})
    return {"protocols": protos, "ips": ips, "diags": [x.to_dict() for x in cat.diags.sorted()]}


# ---------------------------------------------------------------------------- 多视图
# 每个视图都是同一份 soc_top 连线的视角：节点（模块 / 顶层引脚 / CPU）上每一行是一个信号，
# 连线 = 信号之间的连接。前端用同一套"信号卡片"渲染，只是数据不同。
VIEW_TABS = [("bus", "总线"), ("crg", "时钟复位"), ("rb", "RB_CTL"), ("dft", "DFT"),
             ("irq", "CPU 中断"), ("dbg", "维测"), ("io", "IO")]


def _node(nid, title, sub, kind, rows) -> dict:
    return {"id": nid, "title": title, "sub": sub, "kind": kind, "rows": rows, "x": 0, "y": 0}


def _row(rid, label, kind, dir="", state="ok", note="", default=None, group="", ports=None) -> dict:
    # 方向统一写成 in / out / inout（空 = 这一行没有方向，比如时钟域）：前端按 in / out 判断拖线的驱动方向
    dir = {"input": "in", "output": "out"}.get(dir, dir)
    r = {"id": rid, "label": label, "kind": kind, "dir": dir, "state": state, "note": note,
         "def": default, "group": group}
    if ports:                       # 成组的行：一行里是哪几个端口（CRG 的 clk / rst 对）
        r["ports"] = list(ports)
    return r


def _edge(frm, to, label="", level="ok") -> dict:
    return {"id": f"{frm}->{to}", "from": frm, "to": to, "label": label, "level": level}


DBG_MODE = {"reuse": "复用已经导出的引脚", "fanout": "从内部网络扇出，不影响原来的连接",
            "direct": ""}


def _pin_dir(pin, fallback_in: bool = True) -> str:
    """顶层引脚在视图里的方向：有 plan 里登记的引脚就按它的实际方向，没有就按连线两端猜。"""
    d = getattr(pin, "dir", None)
    if d:
        return {"input": "in", "output": "out"}.get(d, d)
    return "in" if fallback_in else "out"


def _pin_node(pin: str, direction: str, sub: str = "", group: str = "") -> dict:
    """顶层引脚节点：一个引脚一支箭头（不是一张卡片），节点里只有它自己那一行。"""
    rid = f"top:{pin}"
    kind = {"in": "顶层输入", "out": "顶层输出", "inout": "顶层 PAD"}.get(direction, "顶层引脚")
    return _node(rid, pin, sub or kind, "pin", [_row(rid, pin, "top", direction, "ok", "", group=group)])


def _step(n) -> int:
    """一个节点在画布上占的高度：箭头引脚矮，信号卡片按行数算。"""
    if n["kind"] == "pin":
        return 56
    return 76 + 26 * max(1, len(n["rows"]))


def _split(col: list, limit: int = 900) -> list:
    """一列太长（13 个 IP 叠起来比屏幕还高）就折成几列，按高度尽量平均分。"""
    total = sum(_step(n) for n in col)
    if total <= limit or len(col) < 2:
        return [col]
    k = (total + limit - 1) // limit
    per = (len(col) + k - 1) // k
    return [col[i:i + per] for i in range(0, len(col), per)]


COL_STEP = 380                   # 信号视图里相邻两列起点的间距（卡片宽 252，中间留 128 给连线）
PIN_NUDGE = 104                  # 箭头列比卡片列往右挪一点：箭头宽 176，尖头和下一列的卡片之间留 100


def _layout(cols) -> None:
    """按列摆开：每列垂直堆叠，太高的列自动折成多列（箭头引脚列不折）。"""
    x = 0
    for col in cols:
        if not col:
            continue
        arrow = all(n["kind"] == "pin" for n in col)
        groups = [col] if arrow else _split(col)
        for gi, g in enumerate(groups):
            y = 0
            for n in g:
                n["x"] = x + (PIN_NUDGE if (arrow and gi == 0) else 0)
                n["y"] = y
                y += _step(n)
            x += COL_STEP


def _sig_ports(plan, inst) -> list:
    if plan is not None:
        try:
            return plan._signal_ports(inst)
        except Exception:
            pass
    return []


def _clk_rst_pairs(ip) -> list:
    """把 IP 的时钟和复位成对：[({"port":..}, {"port":..}|None)]。
    规则：同一个域里按声明顺序一对一配；配不上的时钟（如 osc_clk）单列，复位同理。"""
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


def crg_view(d, plan) -> dict:
    """时钟复位视图：中间是提供时钟域的 CRG，左边是进 CRG 的顶层引脚（参考时钟 / 复位），
    右边是各 IP 的时钟 / 复位；CRG 直接输出到顶层的时钟挂在最右边一列。
    时钟和复位成组出现：一个 IP 的一对 clk / rst 就是一行。"""
    hub, leaves, edges = [], [], []
    pin_in: dict = {}
    pin_out: dict = {}
    conn = plan.conn if plan else {}
    pins = plan.pins if plan else {}
    dbg_by_src = {w["src"]: w for w in (plan.dbgrows if plan else [])}

    def pin(p, direction, sub="", group=""):
        bucket = pin_in if direction == "in" else pin_out
        if p not in bucket:
            bucket[p] = _pin_node(p, direction, sub, group)
        return f"top:{p}"

    by_inst: dict = {}
    for dom in d.domains.values():
        by_inst.setdefault(dom.inst, []).append(dom)
    used_doms = set()
    for inst in d.insts:
        for b in list(inst.clk_bind.values()) + list(inst.rst_bind.values()):
            if b in d.domains:
                used_doms.add(b)

    for inst_name, doms in by_inst.items():
        inst = d.instances.get(inst_name)
        in_rows, dom_rows, out_rows = [], [], []
        # 1) hub 自己从顶层进来的端口：参考时钟 / 上电复位 / 外部复位，同样按 clk+rst 成组
        if inst is not None and inst.ip is not None:
            ports = []
            for p in inst.ip.mod.ports:
                rid = f"{inst_name}.{p.name}"
                c = conn.get((inst_name, p.name))
                if rid in dbg_by_src or c is None or c not in pins:
                    continue
                kind = "rst" if ("rst" in p.name or p.name.endswith("_n")) else "clk"
                ports.append((p.name, kind, c))
            clks = [x for x in ports if x[1] == "clk"]
            rsts = [x for x in ports if x[1] == "rst"]
            groups = []
            for i, c in enumerate(clks):
                groups.append((c, rsts[i] if i < len(rsts) else None))
            for r in rsts[len(clks):]:
                groups.append((None, r))
            for c, r in groups:
                head = c or r
                rid = f"{inst_name}.{head[0]}"
                label = f"{c[0]} / {r[0]}" if (c and r) else head[0]
                note = f"顶层引脚 {c[2]} / {r[2]}" if (c and r) else f"顶层引脚 {head[2]}"
                in_rows.append(_row(rid, label, "clk" if c else "rst", "in", "ok", note,
                                    ports=[head[0]] + ([r[0]] if r else [])))
                for x in (c, r):
                    if x:
                        pid = pin(x[2], "in", f"{inst_name}.{x[0]}")
                        edges.append(_edge(pid, rid, "顶层"))
        # 2) hub 提供的时钟域（没人绑定的域标灰）
        for x in doms:
            st = "ok" if x.name in used_doms else "free"
            note = (f"clk {x.clk} / rst {x.rst}（{'低' if x.pol == 'low' else '高'}有效）" if x.rst
                    else f"clk {x.clk} / 无复位")
            if st == "free":
                note += "；没有实例绑定这个域"
            dom_rows.append(_row(f"{inst_name}.{x.name}", x.name, "domain", "", st, note))
        # 3) hub 自己引到顶层的端口：直接输出的时钟、锁定指示
        for src, w in dbg_by_src.items():
            if src.split(".", 1)[0] != inst_name:
                continue
            port = src.split(".", 1)[1]
            kind = "clk" if "clk" in port else "rst" if "rst" in port else "dbg"
            pid = pin(w["pin"], "out", src, w.get("group") or "")
            out_rows.append(_row(src, port, kind, "out", "ok", f"→ 顶层引脚 {w['pin']}",
                                 group=w.get("group") or ""))
            edges.append(_edge(src, pid, w.get("group") or "顶层"))
        hub.append(_node(inst_name, f"{inst_name}（时钟复位）", inst.ip.title if inst and inst.ip else "",
                         "hub", in_rows + dom_rows + out_rows))
    for inst in d.insts:
        if inst.ip is None or inst.name in by_inst:
            continue
        pairs = _clk_rst_pairs(inst.ip)
        if not pairs:
            continue
        rows = []
        for clk, rst in pairs:
            cp = clk["port"] if clk else None
            rp = rst["port"] if rst else None
            cd = inst.clk_bind.get(cp) if cp else None
            rd = inst.rst_bind.get(rp) if rp else None
            ctop, rtop = inst.top_pin(cd), inst.top_pin(rd)
            cdom, rdom = (cd in d.domains), (rd in d.domains)
            cok, rok = bool(cdom or ctop), bool(rdom or rtop)
            notes = []
            if cdom:
                notes.append(f"域 {cd}")
            elif ctop:
                notes.append(f"顶层引脚 {ctop}")
            if rp:
                if rdom:
                    notes.append(f"复位域 {rd}（{'低' if d.domains[rd].pol == 'low' else '高'}有效）")
                    if d.domains[rd].pol != rst["pol"]:
                        notes.append("极性相反，自动取反")
                elif rtop:
                    notes.append(f"复位顶层引脚 {rtop}")
            st = "ok"
            if cp and rp:
                if not (cok and rok):
                    st = "free" if not (cok or rok) else "warn"
                    if st == "warn":
                        notes.append("时钟复位只绑了一半")
                elif cdom and rdom and cd != rd:
                    st = "warn"
                    notes.append(f"时钟域 {cd} 和复位域 {rd} 不一样")
            else:
                if not (cok or rok):
                    st = "free"
                notes.append("无复位" if cp else "无时钟")
            if not notes:
                notes.append("未绑定")
            rows.append(_row(f"{inst.name}.{cp or rp}", f"{cp} / {rp}" if (cp and rp) else (cp or rp),
                             "clk" if cp else "rst", "in", st, "；".join(notes),
                             (clk or rst).get("domain"), ports=[x for x in (cp, rp) if x]))
        leaves.append(_node(inst.name, inst.name, inst.ip.title, "ip", rows))
        for clk, rst in pairs:
            rid = f"{inst.name}.{(clk or rst)['port']}"
            for x in (clk, rst):
                if not x:
                    continue
                bind = inst.clk_bind.get(x["port"]) if x is clk else inst.rst_bind.get(x["port"])
                if bind in d.domains:
                    edges.append(_edge(f"{d.domains[bind].inst}.{bind}", rid, bind))
                elif inst.top_pin(bind):
                    pid = pin(inst.top_pin(bind), "in", rid)
                    edges.append(_edge(pid, rid, "顶层"))
    top_in, top_out = list(pin_in.values()), list(pin_out.values())
    _layout([top_in, hub, leaves, top_out])
    return {"id": "crg", "title": "时钟复位（CRG）", "nodes": top_in + hub + leaves + top_out, "edges": edges,
            "groups": [],
            "note": "中间是提供时钟域的 CRG：左边是从顶层进来给 CRG 的参考时钟 / 复位，右边是各 IP 的时钟和复位"
                    "（时钟和复位成组，一对一行）；IP 也可以直接用顶层引脚（不经过 CRG），CRG 也能把时钟直接输出到顶层。"}


def sig_view(d, plan, section: str) -> dict:
    """RB_CTL / DFT 视图：hub（寄存器块 / DFT 控制器）与各 IP 之间的信号级连线。"""
    hubs = [i for i in d.insts if i.ip is not None and i.ip.category == section]
    hub_names = {i.name for i in hubs}
    links = [x for x in (plan.siglinks if plan else []) if x["section"] == section]
    conn = plan.conn if plan else {}
    pins = plan.pins if plan else {}
    linked = {lk["from"] for lk in links} | {lk["to"] for lk in links}
    all_linked = ({lk["from"] for lk in plan.siglinks} | {lk["to"] for lk in plan.siglinks}) if plan else set()
    # 名字同时出现在另一个 hub 上（RB_CTL 的扫描端口 / DFT 控制器的扫描端口）→ 归另一个视图，这里不显示
    other = {p.name for i in d.insts if i.ip is not None and i.ip.category in ("rb", "dft")
             and i.ip.category != section for p in _sig_ports(plan, i)}
    hub_nodes, leaf_rows, pin_in, pin_out = [], {}, {}, {}

    def pin(p, direction, sub="", group=""):
        bucket = pin_in if direction == "in" else pin_out
        if p not in bucket:
            bucket[p] = _pin_node(p, direction, sub, group)
        return f"top:{p}"

    # hub：列出它的信号端口（本视图里连上的，或者只属于这个 hub、又没连到别处的）
    for hub in hubs:
        rows = []
        for p in _sig_ports(plan, hub):
            rid = f"{hub.name}.{p.name}"
            if rid not in linked and (rid in all_linked or p.name in other):
                continue
            c = conn.get((hub.name, p.name))
            rows.append(_row(rid, p.name, section, p.dir, "ok" if c else "free",
                             "" if c else "未连接"))
        hub_nodes.append(_node(hub.name, hub.name, hub.ip.title, "hub", rows))
    hub_ports = {r["label"] for n in hub_nodes for r in n["rows"]}
    # 叶子：出现在连线里的，以及有同名端口的实例
    names = set()
    for lk in links:
        for ref in (lk["from"], lk["to"]):
            if not ref.startswith("top:"):
                names.add(ref.split(".", 1)[0])
    for inst in d.insts:
        if inst.ip is None or inst.name in hub_names:
            continue
        for p in inst.ip.mod.ports:
            if p.name in hub_ports:
                names.add(inst.name)
    for inst in d.insts:
        if inst.name not in names or inst.name in hub_names or inst.ip is None:
            continue
        rows = []
        for p in inst.ip.mod.ports:
            if f"{inst.name}.{p.name}" not in linked and p.name not in hub_ports:
                continue
            c = conn.get((inst.name, p.name))
            rows.append(_row(f"{inst.name}.{p.name}", p.name, section, p.dir, "ok" if c else "free",
                             "" if c else "未连接"))
        if rows:
            leaf_rows[inst.name] = _node(inst.name, inst.name, inst.ip.title, "ip", rows)
    # 顶层引脚：一个引脚一支箭头（进来的在左，出去的挂在最右）。方向按引脚的实际方向来
    # （连线两端写反了，这里的箭头也不会指错）。
    edges = []
    for lk in links:
        # auto：同名自动连的线（前端靠它区分"显式写的"和"自动的"：显式的能删，自动的删不掉）。
        # 两端按端口方向排成 驱动 -> 接收：行上靠方向决定有没有锚点，写反了这根线就画不出来。
        a, b = plan.sig_ends(lk) if plan else (lk["from"], lk["to"])
        edges.append({**_edge(a, b, lk.get("group") or ("同名" if lk.get("auto") else ""),
                              "ok" if lk.get("net") else "warn"), "auto": bool(lk.get("auto"))})
        for ref in (a, b):
            if ref.startswith("top:"):
                pin(ref[4:], _pin_dir(pins.get(ref[4:]), ref == a), b if ref == a else a)
    # 分组（RB）：给行打上分组标签
    groups = [dict(g) for g in d.rb_groups] if section == "rb" else []
    gmap = {sig: g["name"] for g in groups for sig in g["signals"]}
    for n in hub_nodes + list(leaf_rows.values()):
        for r in n["rows"]:
            r["group"] = gmap.get(r["label"], "")
    leaves = list(leaf_rows.values())
    top_in, top_out = list(pin_in.values()), list(pin_out.values())
    _layout([top_in, hub_nodes, leaves, top_out])
    title = "RB_CTL（寄存器读写）" if section == "rb" else "DFT（扫描 / 测试）"
    note = ("RB_CTL 输出寄存器值给小 IP 和 GLUE；一般同名相连，不同名在这里连。"
            if section == "rb" else "DFT_CTRL 给各 IP 提供扫描 / 测试控制；扫描时钟 / 复位来自芯片顶层，"
                                     "扫描链把各 IP 串起来。")
    return {"id": section, "title": title, "nodes": top_in + hub_nodes + leaves + top_out, "edges": edges,
            "groups": groups, "note": note,
            "cand": plan.sig_candidates() if plan else {"out": [], "in": []}}   # "添加连线"表单的候选端口


def irq_view(d, plan) -> dict:
    """CPU 中断视图：每个中断来自哪个 IP，送给哪个 CPU，中断号是多少。"""
    src_rows: dict = {}
    cpu_rows: dict = {}
    edges = []
    wires = []
    for w in d.irqs:
        wires.append({"src": w.src, "inst": w.inst, "irq": w.irq, "pin": w.pin, "num": w.num, "cpu": w.cpu})
    if plan:
        for (inst_name, irq), pin in plan.irq_pin.items():
            if not any(x["src"] == f"{inst_name}.{irq}" for x in wires):
                wires.append({"src": f"{inst_name}.{irq}", "inst": inst_name, "irq": irq, "pin": pin,
                              "num": None, "cpu": None})
    for w in wires:
        pin = plan.irq_pin.get((w["inst"], w["irq"])) if plan else w["pin"]
        rid = w["src"]
        src_rows.setdefault(w["inst"], []).append(
            _row(rid, w["irq"], "irq", "out", "ok" if pin else "free", f"顶层引脚 {pin or '?'}"))
        cpu = w["cpu"] or "__none__"
        cid = f"cpu:{w['src']}"
        num = w["num"]
        cpu_rows.setdefault(cpu, []).append(
            _row(cid, f"#{num}" if num is not None else "未编号", "irqnum", "in",
                 "ok" if num is not None else "warn", w["src"]))
        edges.append(_edge(rid, cid, "" if num is None else f"#{num}",
                           "ok" if num is not None else "warn"))
    src_nodes = []
    for inst_name, rows in src_rows.items():
        inst = d.instances.get(inst_name)
        src_nodes.append(_node(inst_name, inst_name, inst.ip.title if inst and inst.ip else "", "ip", rows))
    cpu_nodes = []
    for cpu, rows in cpu_rows.items():
        if cpu == "__none__":
            cpu_nodes.append(_node(cpu, "未指定 CPU", "在右侧填 cpu: 实例名", "cpu", rows))
        else:
            inst = d.instances.get(cpu)
            cpu_nodes.append(_node(cpu, f"{cpu}（CPU）", inst.ip.title if inst and inst.ip else "", "cpu", rows))
    _layout([src_nodes, cpu_nodes])
    return {"id": "irq", "title": "CPU 中断", "nodes": src_nodes + cpu_nodes, "edges": edges,
            "groups": [], "note": "中断来自哪些 IP、送给哪个 CPU、中断号多少（中断号可在右侧改）。"}


def dbg_view(d, plan) -> dict:
    """维测视图：pc/lr、时钟观测、模拟观测这类信号，直接引到顶层引脚。"""
    src_rows: dict = {}
    pin_out: dict = {}
    edges = []
    rows = plan.dbgrows if plan else [{"src": w.src, "pin": w.pin or "自动", "group": w.group,
                                       "note": w.note, "width": None, "dir": ""} for w in d.dbg]
    for w in rows:
        inst_name, port = w["src"].split(".", 1)
        src_rows.setdefault(inst_name, []).append(
            _row(w["src"], port, "dbg", w.get("dir") or "", "ok", DBG_MODE.get(w.get("mode"), ""),
                 group=w["group"]))
        pid = f"top:{w['pin']}"
        if w["pin"] not in pin_out:
            # 箭头方向按引脚的实际方向来（维测挂在输入端口上时，引出来的是顶层输入引脚）
            pin_out[w["pin"]] = _pin_node(w["pin"], _pin_dir(plan.pins.get(w["pin"]) if plan else None, False),
                                          w["src"], w["group"])
        edges.append(_edge(w["src"], pid, w["group"]))
    src_nodes = []
    for inst_name, rws in src_rows.items():
        inst = d.instances.get(inst_name)
        src_nodes.append(_node(inst_name, inst_name, inst.ip.title if inst and inst.ip else "", "ip", rws))
    top = list(pin_out.values())
    _layout([src_nodes, top])
    groups = sorted({w["group"] for w in rows if w["group"]})
    return {"id": "dbg", "title": "维测", "nodes": src_nodes + top, "edges": edges,
            "groups": [{"name": g, "signals": []} for g in groups],
            "note": "pc/lr、时钟观测、模拟观测等维测信号独立显示，直接引到顶层引脚。",
            "cand": plan.dbg_candidates() if plan else []}      # "添加维测"表单的候选端口


def io_view(d, plan) -> dict:
    """IO 视图：小 IP 的端口经伪 IO 模块送到顶层 PAD。"""
    inst_name = d.io_instance
    rows = plan.iorows if plan else [{"src": w.src, "pad": w.pad, "group": w.group, "note": w.note,
                                      "width": None, "dir": "", "core": ""} for w in d.io]
    io_rows, src_rows, pin_out, edges = [], {}, {}, []
    for w in rows:
        s_inst, port = w["src"].split(".", 1)
        src_rows.setdefault(s_inst, []).append(_row(w["src"], port, "io", w.get("dir") or "", "ok", w["group"]))
        # IO 模块核心侧的端口名是"实例名_端口名"（两路 UART 的 txd 不会撞）；行 id 再带上实例名，保证唯一
        core_id = f"{inst_name}.{s_inst}.{port}"
        core_port = w.get("port", port)
        pad_id = f"{inst_name}.{w['pad']}"
        io_rows.append(_row(core_id, core_port, "io", {"output": "in", "input": "out"}.get(w.get("dir") or "", "inout"),
                            "ok", f"核心侧（{w['src']}）", group=w["group"]))
        io_rows.append(_row(pad_id, w["pad"], "pad", "inout", "ok", "PAD 侧 -> 顶层", group=w["group"]))
        if w["pad"] not in pin_out:
            pin_out[w["pad"]] = _pin_node(w["pad"], "inout", w["src"], w["group"])
        edges.append(_edge(w["src"], core_id, w["group"]))
        edges.append(_edge(pad_id, f"top:{w['pad']}", w["group"]))
    src_nodes = []
    for s_inst, rws in src_rows.items():
        inst = d.instances.get(s_inst)
        src_nodes.append(_node(s_inst, s_inst, inst.ip.title if inst and inst.ip else "", "ip", rws))
    io_nodes = []
    if io_rows:
        io_nodes.append(_node(inst_name, f"{inst_name}（IO 模块）", f"{d.io_module}：PAD 侧 inout 到顶层", "hub",
                              io_rows))
    top = list(pin_out.values())
    _layout([src_nodes, io_nodes, top])
    groups = sorted({w["group"] for w in rows if w["group"]})
    return {"id": "io", "title": "IO", "nodes": src_nodes + io_nodes + top, "edges": edges,
            "groups": [{"name": g, "signals": []} for g in groups],
            "note": f"小 IP 的端口经 IO 模块 {inst_name}（{d.io_module}）送到顶层 PAD；PAD 端口是 inout。",
            "cand": plan.io_candidates() if plan else []}       # "添加 IO"表单的候选端口
