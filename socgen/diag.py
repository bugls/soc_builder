"""diag.py — 诊断信息（error / warning / info）的收集。"""
from dataclasses import dataclass, field

LEVELS = {"info": 0, "warning": 1, "error": 2}


@dataclass
class Diag:
    level: str
    code: str
    msg: str
    where: dict = field(default_factory=dict)     # inst / conn / pin / port ...

    def to_dict(self) -> dict:
        return {"level": self.level, "code": self.code, "msg": self.msg, "where": self.where}

    def where_text(self) -> str:
        return " / ".join(f"{k}={v}" for k, v in self.where.items())


class Diags:
    """一组诊断。errors 里有任何一条就认为校验不通过。"""

    def __init__(self):
        self.items: list[Diag] = []

    def add(self, level: str, code: str, msg: str, **where) -> Diag:
        d = Diag(level, code, msg, where)
        self.items.append(d)
        return d

    def error(self, code: str, msg: str, **where) -> Diag:
        return self.add("error", code, msg, **where)

    def warn(self, code: str, msg: str, **where) -> Diag:
        return self.add("warning", code, msg, **where)

    def info(self, code: str, msg: str, **where) -> Diag:
        return self.add("info", code, msg, **where)

    def extend(self, other: "Diags", **extra):
        """并入另一组诊断；完全相同的条目（级别、代码、消息、位置）只留一条。"""
        seen = {(d.level, d.code, d.msg, tuple(sorted(d.where.items()))) for d in self.items}
        for d in other.items:
            where = {**extra, **d.where}
            key = (d.level, d.code, d.msg, tuple(sorted(where.items())))
            if key in seen:
                continue
            seen.add(key)
            self.items.append(Diag(d.level, d.code, d.msg, where))

    @property
    def nerr(self) -> int:
        return sum(1 for d in self.items if d.level == "error")

    @property
    def nwarn(self) -> int:
        return sum(1 for d in self.items if d.level == "warning")

    def sorted(self) -> list[Diag]:
        return sorted(self.items, key=lambda d: -LEVELS[d.level])

    def lines(self, max_info=None) -> list:
        out = []
        ninfo = 0
        for d in self.sorted():
            if d.level == "info":
                ninfo += 1
                if max_info is not None and ninfo > max_info:
                    continue
            out.append(f"[{d.level:7s}] {d.code}: {d.msg}" + (f"  ({d.where_text()})" if d.where else ""))
        return out
