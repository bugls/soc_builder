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

    irqs = [{"src": i.src, "pin": i.pin} for i in d.irqs]
    if plan:
        for (inst, irq), pin in plan.irq_pin.items():
            if not any(x["src"] == f"{inst}.{irq}" for x in irqs):
                irqs.append({"src": f"{inst}.{irq}", "pin": pin, "auto": True})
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
