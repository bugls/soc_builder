"""helpers.py — 测试公用的小工具：从字典构造设计、收集诊断、找到某个 IP 库。"""
import sys
import tempfile
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent                       # soc_builder/
for _p in (str(ROOT), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from socgen import catalog as cat  # noqa: E402
from socgen.design import Design, default_catalog_dir  # noqa: E402
from socgen.plan import Plan  # noqa: E402

DELIVER = ROOT.parent / "soc_v2" / "deliver"      # 回归基准：现有的手工顶层（没有也不影响其它测试）
PROJECTS = ROOT / "projects"
_CAT = None


def catalog() -> cat.Catalog:
    """IP 库只加载一次（解析 18 个空壳要 0.3 秒）。"""
    global _CAT
    if _CAT is None:
        _CAT = cat.Catalog(default_catalog_dir())
    return _CAT


def plan_of(spec: dict):
    """从字典构造设计描述并展开 -> (design, plan)。描述本身有错误时 plan 为 None。"""
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "soc.yaml"
        p.write_text(yaml.safe_dump(spec, allow_unicode=True, sort_keys=False), encoding="utf-8")
        d = Design(p, catalog())
    return d, (Plan(d) if not d.diags.nerr else None)


def plan_file(path):
    d = Design(path, catalog())
    return d, Plan(d)


def spec(insts=(), conns=(), exts=(), groups=(("core", "bus", "apb"),), **kw) -> dict:
    """一份最小的设计描述：自带 u_crg（提供时钟域），同步组默认 core + bus + apb。"""
    s = {"project": "t", "top": "soc_top", "sync_groups": [list(g) for g in groups],
         "instances": [dict(ip="soc_crg", name="u_crg")] + [dict(i) for i in insts],
         "connections": [dict(c) for c in conns]}
    if exts:
        s["external"] = [dict(e) for e in exts]
    s.update(kw)
    return s


def diags(d, plan, code, level=None) -> list:
    ds = (plan.diags if plan else d.diags).items
    return [x for x in ds if x.code == code and (level is None or x.level == level)]


def has(d, plan, code, *needles, level=None) -> bool:
    """有没有一条这样代码的诊断；给了 needles 时要求消息里都包含这些片段。"""
    return any(all(n in x.msg for n in needles) for x in diags(d, plan, code, level))


def rows(plan, tag: str) -> dict:
    """某条连接的逐信号连线表：{逻辑信号: Row}。"""
    return {r.signal: r for r in plan.rows if r.conn == tag}


def glue_text(plan) -> str:
    return "\n".join(ln for _, lines in plan.glue for ln in lines)


def conn_of(plan, d, ref: str, signal: str):
    """某个接口端点上一个逻辑信号的实际连接表达式（实例端口 -> plan.conn）。"""
    bf = d.bface(ref)
    if bf.is_ext:
        return plan.pins[bf.port(signal)].dir
    return plan.conn.get((bf.inst.name, bf.port(signal)))
