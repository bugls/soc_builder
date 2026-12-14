"""pipeline.py — 读设计描述、校验、生成、详细化检查的流程。

命令行（cli.py）和本地 GUI（server.py）共用这一套：这里只返回结果字典，不打印、不退出。
结果字典的公共字段：
    ok       这一步是否通过
    stage    validate / build / check
    errors   错误数；warnings 警告数
    diags    [{level, code, msg, where}]，按严重程度排序
    stats    实例数、连接数、引脚数 ...
生成之后还有 files / out；检查之后还有 elab（pyslang 的结果）。
"""
from pathlib import Path

from . import catalog as cat
from . import emit
from .design import Design
from .diag import Diags
from .elab import elaborate
from .plan import Plan

ROOT = Path(__file__).resolve().parent.parent


class SpecError(Exception):
    """设计描述读不进来：文件不存在、YAML 语法错误、IP 库有问题。"""


def load(spec, catalog_dir=None):
    """读设计描述并展开成连线计划 -> (design, plan)。描述本身有错误时 plan 为 None。"""
    c = cat.Catalog.cached(Path(catalog_dir).resolve()) if catalog_dir else None
    try:
        d = Design(spec, c)
    except Exception as e:                          # CatalogError / OSError / yaml.YAMLError ...
        raise SpecError(str(e)) from e
    if d.diags.nerr:
        return d, None
    return d, Plan(d)


def _diags(ds) -> list:
    return [x.to_dict() for x in ds.sorted()]


def _stats(d, plan) -> dict:
    if plan is None:
        return {"instances": len(d.insts), "externals": len(d.externals)}
    return {"project": d.name, "top": d.top, "title": d.title, "instances": len(d.insts),
            "externals": len(d.externals), "connections": len(plan.buses), "pins": len(plan.pins),
            "wires": len(plan.wires)}


def validate(d=None, plan=None, *, spec=None, catalog_dir=None) -> dict:
    """校验。可以直接传已加载的 (design, plan)，也可以传设计描述的路径。"""
    if d is None:
        d, plan = load(spec, catalog_dir)
    ds = Diags()                                 # 设计描述的错误 + 展开 / 校验的错误（相同的只算一条）
    ds.extend(d.diags)
    if plan:
        ds.extend(plan.diags)
    return {"ok": plan is not None and ds.nerr == 0, "stage": "validate",
            "errors": ds.nerr, "warnings": ds.nwarn, "diags": _diags(ds), "stats": _stats(d, plan)}


def build(d=None, plan=None, *, spec=None, catalog_dir=None, out=None) -> dict:
    """生成顶层 / flist / 地址表 / 连线文档。有错误时不生成任何文件。"""
    if d is None:
        d, plan = load(spec, catalog_dir)
    r = validate(d, plan)
    r["stage"] = "build"
    if not r["ok"]:
        return r
    outdir = Path(out).resolve() if out else ROOT / "out" / d.name
    files = emit.write_outputs(d, plan, outdir)
    r["out"] = str(outdir)
    r["files"] = [Path(f).relative_to(outdir).as_posix() for f in files]
    return r


def check(d=None, plan=None, *, spec=None, catalog_dir=None, out=None) -> dict:
    """生成之后用 pyslang 详细化：要求 0 错误（端口位宽截断 / 扩展、输入悬空也算错误）。"""
    if d is None:
        d, plan = load(spec, catalog_dir)
    r = build(d, plan, out=out)
    r["stage"] = "check"
    r["elab"] = None
    if not r["ok"]:
        return r
    outdir = Path(r["out"])
    files, incdirs = [], []
    for ln in (outdir / "flist_shells.f").read_text(encoding="utf-8").splitlines():
        ln = ln.split("//")[0].strip()
        if not ln:
            continue
        if ln.startswith("+incdir+"):
            incdirs.append(outdir / ln[len("+incdir+"):])
        else:
            files.append(outdir / ln)
    res = elaborate(files, d.top, incdirs)
    r["elab"] = res.to_dict()
    r["ok"] = res.ok
    return r


def run(stage: str, spec=None, *, catalog_dir=None, out=None) -> dict:
    """按名字跑一步（validate / build / check），描述读不进来时返回一条 SPEC 错误而不是抛异常。"""
    try:
        if stage == "validate":
            return validate(spec=spec, catalog_dir=catalog_dir)
        if stage == "build":
            return build(spec=spec, catalog_dir=catalog_dir, out=out)
        return check(spec=spec, catalog_dir=catalog_dir, out=out)
    except SpecError as e:
        return {"ok": False, "stage": stage, "errors": 1, "warnings": 0, "stats": {}, "elab": None, "files": [],
                "diags": [{"level": "error", "code": "SPEC", "msg": str(e), "where": {}}]}
