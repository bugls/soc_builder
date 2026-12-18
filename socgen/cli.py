"""cli.py — 命令行入口。

    python -m socgen import <空壳.v>... [--make-shell] [--rtl PATH] [--title T] [--category C] [--example]
    python -m socgen import <空壳.v> --bundle <名> --bundle-role master|slave [--bundle-match 前缀]
    python -m socgen catalog [IP]                列出 IP 库 / 一个 IP 的详情
    python -m socgen validate <soc.yaml>         只做校验
    python -m socgen build <soc.yaml>            生成顶层 / flist / 地址表 / 连线文档
    python -m socgen check <soc.yaml>            build 之后用 pyslang 详细化
    python -m socgen gui [<soc.yaml>]            启动本地 GUI
    python -m socgen template [<soc.yaml>] [-o F] 生成输入件模板（所有 IP + 芯片顶层，留空列给你填分类/连线）

validate / build / check 的流程在 pipeline.py 里，本地 GUI 用的是同一套。
"""
import argparse
import sys
from pathlib import Path

from . import catalog as cat
from . import pipeline
from .design import default_catalog_dir
from .diag import Diags


def _print(diags: Diags, show_info=False, prefix=""):
    for ln in diags.lines(max_info=None if show_info else 0):
        print(prefix + ln)


def _print_result(r: dict, show_info=False, prefix=""):
    for dg in r["diags"]:
        if dg["level"] == "info" and not show_info:
            continue
        w = " / ".join(f"{k}={v}" for k, v in dg["where"].items())
        print(prefix + f"[{dg['level']:7s}] {dg['code']}: {dg['msg']}" + (f"  ({w})" if w else ""))


def cmd_import(a):
    diags = Diags()
    cdir = Path(a.catalog).resolve() if a.catalog else default_catalog_dir()
    if not (cdir / "protocols.yaml").is_file():
        sys.exit(f"IP 库里没有 protocols.yaml: {cdir}")
    for f in a.files:
        try:
            data = cat.import_file(f, cat.Catalog(cdir), make_shell=a.make_shell, title=a.title,
                                   category=a.category, rtl=a.rtl, example=a.example, bundle=a.bundle,
                                   bundle_role=a.bundle_role, bundle_match=a.bundle_match,
                                   redetect=a.redetect, diags=diags)
        except Exception as e:                      # 单个文件失败不影响其余文件
            diags.error("IMPORT", f"{f}: {e}", file=str(f))
            continue
        print(f"{data['name']}: 已导入 -> {cdir / 'ip' / (data['name'] + '.yaml')}")
        for itf in data.get("interfaces") or []:
            print(f"    {itf['name']:<14s} {itf['proto']:<18s} {itf['profile']:<9s} {itf['role']:<6s} "
                  f"{len(itf.get('sig') or {}):3d} 根")
    _print(diags, show_info=True)
    if a.files:
        c = cat.Catalog(cdir)
        for ip in c.ips.values():
            missing = [p.name for p in ip.mod.ports if p.name not in ip.dispositions()]
            if missing and any(f.endswith(ip.name + ".v") or Path(f).stem == ip.name for f in a.files):
                print(f"    {ip.name}: 还有 {len(missing)} 个端口没有安排（在 IP 描述的 pins 里补上）: "
                      f"{missing[:10]}{' ...' if len(missing) > 10 else ''}")
    sys.exit(1 if diags.nerr else 0)


def cmd_catalog(a):
    cdir = Path(a.catalog).resolve() if a.catalog else default_catalog_dir()
    c = cat.Catalog(cdir)
    if not a.ip:
        print(f"IP 库: {cdir}")
        print("协议: " + ", ".join(f"{p.title}（{', '.join(p.profiles) or '自定义'}）" for p in c.protocols.values()))
        for name, ip in sorted(c.ips.items()):
            ifs = "; ".join(f"{i.name}:{i.proto}/{i.profile}/{i.role}" for i in ip.interfaces)
            print(f"  {name:<26s} {ip.category:<8s} {len(ip.mod.ports):5d} 端口  {ip.title}")
            if ifs:
                print(f"  {'':<26s} 接口 {ifs}")
        _print(c.diags, show_info=True, prefix="  ")
        sys.exit(1 if c.diags.nerr else 0)
    ip = c.ip(a.ip)
    print(f"{ip.name}: {ip.title}   分类 {ip.category}   空壳 {ip.shell}")
    if ip.source:
        print(f"  来源 {ip.source}")
    if ip.rtl:
        print(f"  真实 RTL {ip.rtl}")
    print(f"  参数 " + ", ".join(f"{k}={v}" for k, v in ip.env().items()))
    for itf in ip.interfaces:
        print(f"  接口 {itf.name}: {itf.proto} {itf.profile} {itf.role}  时钟 {itf.clock}"
              + (f"  译码 {itf.decode['signal']}" if itf.decode else ""))
        for lg, port in itf.sig.items():
            print(f"      {lg:<10s} -> {port:<28s} {ip.width(port)}")
    print(f"  时钟 " + ", ".join(f"{x['port']}({x.get('domain', '?')})" for x in ip.clocks))
    print(f"  复位 " + ", ".join(f"{x['port']}({x['pol']},{x.get('domain', '?')})" for x in ip.resets))
    for intr in ip.interrupts:
        print(f"  中断 {intr['name']}: " + ", ".join(f"{s['port']}({s['level']})" for s in intr["sources"]))
    for dom in ip.domains:
        print(f"  时钟域 {dom['name']}: {dom['clk']} / {dom.get('rst', '-')}")
    und = [p.name for p in ip.mod.ports if p.name not in ip.dispositions()]
    print(f"  引脚去向 " + (f"{len(und)} 个端口没有安排: {und}" if und else "全部已安排"))


def cmd_validate(a):
    r = pipeline.run("validate", a.spec, catalog_dir=a.catalog)
    _print_result(r, show_info=a.verbose)
    s = r["stats"]
    print(f"RESULT: {'VALIDATE_OK' if r['ok'] else 'VALIDATE_FAIL'}  "
          f"{s.get('instances', 0)} 个实例，{s.get('connections', 0)} 条成组连接，{s.get('pins', 0)} 个顶层引脚，"
          f"{s.get('wires', 0)} 根网络（errors {r['errors']}, warnings {r['warnings']}）")
    sys.exit(0 if r["ok"] else 1)


def cmd_build(a):
    r = pipeline.run("build", a.spec, catalog_dir=a.catalog, out=a.out)
    _print_result(r, show_info=a.verbose)
    if not r["ok"]:
        print(f"RESULT: BUILD_FAIL（{r['errors']} 个错误，没有生成文件）")
        sys.exit(1)
    print(f"已生成 {len(r['files'])} 个文件 -> {r['out']}")
    for f in r["files"]:
        print("  " + f)
    print("RESULT: BUILD_OK")


def cmd_check(a):
    r = pipeline.run("check", a.spec, catalog_dir=a.catalog, out=a.out)
    _print_result(r, show_info=a.verbose)
    if r["elab"] is None:
        print(f"RESULT: BUILD_FAIL（{r['errors']} 个错误，没有生成文件）")
        sys.exit(1)
    print(f"已生成 {len(r['files'])} 个文件 -> {r['out']}")
    for f in r["files"]:
        print("  " + f)
    for ln in r["elab"]["lines"]:
        print("  " + ln)
    print(f"RESULT: {'CHECK_OK' if r['ok'] else 'CHECK_FAIL'}")
    sys.exit(0 if r["ok"] else 1)


def cmd_template(a):
    from . import template
    txt = template.render(None, a.spec, a.catalog)
    if a.out == "-":
        sys.stdout.write(txt)
        return
    p = Path(a.out) if a.out else Path(__file__).resolve().parent.parent / "docs" / "输入件模板.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(txt, encoding="utf-8", newline="\n")
    print(f"已生成输入件模板 -> {p}（{len(txt.splitlines())} 行，{len(txt)} 字符）")


def cmd_gui(a):
    from .server import serve
    serve(a.spec, port=a.port, catalog_dir=a.catalog, open_browser=not a.no_browser)


def main(argv=None):
    for s in (sys.stdout, sys.stderr):             # 输出被重定向时按本地编码，遇到编不了的字符不要抛异常
        if hasattr(s, "reconfigure"):
            s.reconfigure(errors="replace")
    p = argparse.ArgumentParser(prog="socgen", description="SoC 顶层集成：IP 库 + 设计描述 -> 顶层 RTL")
    sub = p.add_subparsers(dest="cmd", required=True)
    q = sub.add_parser("import", help="把空壳导入 IP 库")
    q.add_argument("files", nargs="+")
    q.add_argument("--catalog", help="IP 库目录（默认 soc_builder/ip_catalog）")
    q.add_argument("--make-shell", action="store_true", help="从真实 RTL 的模块头生成空壳")
    q.add_argument("--rtl", help="真实实现的路径（相对 IP 库目录）")
    q.add_argument("--title")
    q.add_argument("--category", choices=["cpu", "mem", "fabric", "bridge", "periph", "clock", "rb", "dft", "glue", "misc"])
    q.add_argument("--example", action="store_true", help="标记为示例空壳")
    q.add_argument("--bundle", help="自定义成组接口名（如 rb_example）")
    q.add_argument("--bundle-role", default="master", choices=["master", "slave"])
    q.add_argument("--bundle-match", default="", help="成组接口的端口前缀")
    q.add_argument("--redetect", action="store_true", help="重新识别接口（会丢掉手改过的映射）")
    q.set_defaults(fn=cmd_import)
    q = sub.add_parser("catalog", help="列出 IP 库")
    q.add_argument("ip", nargs="?")
    q.add_argument("--catalog")
    q.set_defaults(fn=cmd_catalog)
    for name, fn in (("validate", cmd_validate), ("build", cmd_build), ("check", cmd_check)):
        q = sub.add_parser(name)
        q.add_argument("spec")
        q.add_argument("--catalog", help="IP 库目录（默认用 soc.yaml 里的 catalog，否则 soc_builder/ip_catalog）")
        q.add_argument("--out", help="输出目录（默认 soc_builder/out/<工程名>）")
        q.add_argument("--verbose", "-v", action="store_true", help="显示 info 级诊断")
        q.set_defaults(fn=fn)
    q = sub.add_parser("gui", help="启动本地 GUI")
    q.add_argument("spec", nargs="?")
    q.add_argument("--catalog")
    q.add_argument("--port", type=int, default=8765)
    q.add_argument("--no-browser", action="store_true")
    q.set_defaults(fn=cmd_gui)
    q = sub.add_parser("template", help="生成输入件模板（所有 IP + 芯片顶层）")
    q.add_argument("spec", nargs="?", help="soc.yaml（给了才列芯片顶层）")
    q.add_argument("--catalog")
    q.add_argument("--out", "-o", default=None, help="输出路径，- 表示打到标准输出（默认 docs/输入件模板.md）")
    q.set_defaults(fn=cmd_template)
    a = p.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
