"""elab.py — 用 pyslang 做详细化检查（主机本地就能跑，不需要仿真器）。

除了"0 错误"，还把端口位宽截断 / 扩展、输入端口悬空这几类警告升级成错误：
把 12 位的线接到 1 位的端口上，这里会直接报错，而不是悄悄通过。
"""
from pathlib import Path

# 默认升级为错误的警告（slang 的 -W 选项名）
DEFAULT_FATAL = ("port-width-truncate", "port-width-expand", "empty-input-connection")


class ElabResult:
    def __init__(self):
        self.ok = False
        self.errors = 0
        self.warnings = 0
        self.diags: list = []          # {severity, file, line, col, code, message}
        self.log = ""

    def lines(self) -> list:
        out = []
        for dg in self.diags:
            loc = f"{dg['file']}:{dg['line']}:{dg['col']}" if dg["file"] else ""
            out.append(f"[{dg['severity']:7s}] {loc + ': ' if loc else ''}{dg['code']}: {dg['message']}")
        out.append(f"RESULT: {'ELAB_OK' if self.ok else 'ELAB_FAIL'}  "
                   f"(errors {self.errors}, warnings {self.warnings})")
        return out

    def to_dict(self) -> dict:
        return {"ok": self.ok, "errors": self.errors, "warnings": self.warnings, "diags": self.diags,
                "lines": self.lines()}


def elaborate(files, top: str, incdirs=(), fatal=DEFAULT_FATAL) -> ElabResult:
    """详细化一组文件。files / incdirs 可以是绝对路径或相对 cwd 的路径。"""
    import pyslang
    from pyslang.driver import Driver

    res = ElabResult()
    files = [Path(f).resolve().as_posix() for f in files]
    incdirs = [p for p in incdirs if Path(p).is_dir()]       # 没有超大实例时不生成 include 目录
    inc = " ".join(f"+incdir+{Path(p).resolve().as_posix()}" for p in incdirs)
    cmd = f"--single-unit --top {top} --timescale 1ps/1ps {inc} " + " ".join(f'"{f}"' for f in files)
    d = Driver()
    d.addStandardArgs()
    if not d.parseCommandLine(cmd) or not d.processOptions():
        res.diags.append({"severity": "error", "file": "", "line": 0, "col": 0, "code": "elab",
                          "message": f"pyslang 无法处理命令行: {cmd}"})
        res.errors = 1
        return res
    de = d.diagEngine
    for name in fatal:
        for code in de.findFromOptionName(name):
            de.setSeverity(code, pyslang.DiagnosticSeverity.Error)
    d.parseAllSources()
    comp = d.createCompilation()
    sm = d.sourceManager
    seen = set()
    for g in comp.getAllDiagnostics():
        loc = g.location
        fname, line, col = str(sm.getFileName(loc)), sm.getLineNumber(loc), sm.getColumnNumber(loc)
        sev = de.getSeverity(g.code, loc)
        item = {"severity": str(sev).split(".")[-1].lower(), "file": Path(fname).name if fname else "",
                "line": line, "col": col, "code": str(g.code).split(".")[-1], "message": de.formatMessage(g),
                "path": fname}
        key = (item["severity"], fname, line, col, item["code"], item["message"])
        if key in seen:
            continue
        seen.add(key)
        if item["severity"] != "ignored":         # 被编译指示压掉的条目不显示
            res.diags.append(item)
    res.errors = sum(1 for x in res.diags if x["severity"] == "error")
    res.warnings = sum(1 for x in res.diags if x["severity"] == "warning")
    res.ok = res.errors == 0
    return res
