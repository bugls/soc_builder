"""specdoc.py — 设计描述（soc.yaml）的带注释读写。

GUI 改的是结构化的数据，但工程文件里的注释是有用的说明。这里按"内容"把注释找回来：
  * instances / connections / external / irqs 的每一项写成一行；哪一项的内容没变，就把它原来的
    行尾注释和紧挨着上方的注释接回去（位置变了、内容没变，注释照样跟着走）
  * 顶层键的行尾注释和上方的注释按键名保留
  * 文件开头的说明块原样保留
地址类的数字（base / size / window）仍然写成 0x1000_0000 的样子。
"""
import json
import re

import yaml

FLOW_KEYS = ("instances", "connections", "external", "irqs",
             "rb_groups", "rb_conns", "dft_conns", "dbg", "io")   # 这些键下每一项一行
LINE_LIST_KEYS = ("sync_groups",)                                 # 每一项是一个短的列表
HEX_KEYS = {"base", "size"}                                       # 这些键下的整数写成十六进制
_ORDER = ["project", "top", "title", "note", "sync_groups", "instances", "external", "connections", "irqs",
          "rb_groups", "rb_conns", "dft_conns", "dbg", "io", "io_module", "io_instance", "gui"]


class HexInt(int):
    pass


class _Dumper(yaml.SafeDumper):
    pass


def _hex(dumper, v):
    return dumper.represent_scalar("tag:yaml.org,2002:int", f"0x{v:08X}" if 0 <= v < (1 << 32) else hex(v))


_Dumper.add_representer(HexInt, _hex)


def _one_line(value) -> str:
    """一个值写成一行（流式）；位宽不受限，不会被折行。"""
    s = yaml.dump(value, Dumper=_Dumper, default_flow_style=True, sort_keys=False, width=1000000,
                  allow_unicode=True).strip()
    return s[:-4].rstrip() if s.endswith("\n...") else s       # 单个标量的结尾会带一个文档结束符


def _hexify(v, key=None):
    if isinstance(v, dict):
        return {k: _hexify(x, k) for k, x in v.items()}
    if isinstance(v, list):
        return [_hexify(x) for x in v]
    if isinstance(v, int) and not isinstance(v, bool) and key in HEX_KEYS:
        return HexInt(v)
    return v


def _canon(v) -> str:
    """内容的指纹：用来认出"还是原来那一项"。"""
    return json.dumps(v, sort_keys=True, ensure_ascii=False, default=str)


def _split_comment(line: str) -> tuple:
    """把一行分成（正文, 行尾注释）。引号里的 # 不算。"""
    q = None
    i = 0
    while i < len(line):
        c = line[i]
        if q:
            if c == q:
                if q == "'" and line[i + 1:i + 2] == "'":
                    i += 1
                else:
                    q = None
            elif c == "\\" and q == '"':
                i += 1
        elif c in "\"'":
            q = c
        elif c == "#" and (i == 0 or line[i - 1] in " \t"):
            return line[:i].rstrip(), line[i:].rstrip()
        i += 1
    return line.rstrip(), ""


def _is_comment(line: str) -> bool:
    s = line.strip()
    return s.startswith("#")


class Comments:
    """从一份 soc.yaml 文本里记下所有注释的位置。"""

    def __init__(self, text: str):
        self.header: list = []            # 文件开头的注释 / 空行
        self.above: dict = {}             # 顶层键 -> 紧挨上方的注释行
        self.key_inline: dict = {}        # 顶层键 -> 行尾注释
        self.item: dict = {}              # (键, 内容指纹) -> (上方注释行, 行尾注释)
        self.footer: list = []            # 文件末尾的注释行
        self.pending: list = []           # 当前攒着的注释行
        self.key = None
        self._parse(text or "")

    def _flush_to(self, store, k):
        if self.pending:
            store[k] = self.pending
        self.pending = []

    def _parse(self, text):
        lines = text.replace("\r\n", "\n").split("\n")
        in_header = True
        i = 0
        while i < len(lines):
            line = lines[i].rstrip()
            s = line.strip()
            if not s:
                if i == len(lines) - 1:      # 文件最后一个换行
                    break
                if in_header:
                    self.header.append("")
                else:
                    self.pending = []        # 空行隔开：后面的注释不属于下面那一项
                i += 1
                continue
            if _is_comment(s):
                if in_header and not line.startswith(" "):
                    self.header.append(line)
                else:
                    self.pending.append(line)
                i += 1
                continue
            in_header = False
            m = re.match(r"^([A-Za-z_]\w*):(?:\s|$)", line)
            if m and not line.startswith(" "):            # 顶层键
                self.key = m.group(1)
                self.key_inline[self.key] = _split_comment(line)[1]
                self._flush_to(self.above, self.key)
                i += 1
                continue
            m = re.match(r"^(\s*)- (.*)$", line)
            if m and self.key:                            # 列表项
                indent = len(m.group(1))
                body, inline = _split_comment(m.group(2))
                extra, j = [], i + 1
                while j < len(lines):                     # 写成多行的项：把它下面缩进的行一起取
                    nxt = lines[j]
                    if not nxt.strip() or _is_comment(nxt):
                        break
                    if len(nxt) - len(nxt.lstrip()) <= indent:
                        break
                    extra.append(nxt)
                    j += 1
                try:                                # 多行的项：首行要和后面的缩进对齐才是一个映射
                    val = (yaml.safe_load(body) if not extra
                           else yaml.safe_load(" " * (indent + 2) + body + "\n" + "\n".join(extra)))
                except yaml.YAMLError:
                    val = body
                self.item.setdefault((self.key, _canon(val)), (self.pending, inline))
                self.pending = []
                i = j
                continue
            self.pending = []
            i += 1
        self.footer = self.pending


def load(text: str):
    return yaml.safe_load(text)


def dump(data: dict, cm: "Comments | None" = None) -> str:
    """设计描述 -> YAML 文本。cm 是原来那份文件的注释（没有也能输出，只是没有注释）。"""
    cm = cm or Comments("")
    out: list = []
    if cm.header:
        out += [ln for ln in cm.header]
        while out and out[-1] == "":
            out.pop()
        out.append("")
    keys = [k for k in _ORDER if k in data] + [k for k in data if k not in _ORDER]
    for n, key in enumerate(keys):
        value = data[key]
        if n and (key in cm.above or out[-1] != ""):
            out.append("")
        out += cm.above.get(key, [])
        if key in FLOW_KEYS and isinstance(value, list):
            out.append(f"{key}:{cm.key_inline.get(key, '')}")
            for item in value:
                above, inline = cm.item.get((key, _canon(item)), ([], ""))
                out += above
                out.append(f"  - {_one_line(_hexify(item))}" + (f"  {inline}" if inline else ""))
            if not value:
                out.append("  []")
        elif key in LINE_LIST_KEYS and isinstance(value, list) and all(isinstance(x, list) for x in value):
            out.append(f"{key}:{cm.key_inline.get(key, '')}")
            for item in value:
                above, inline = cm.item.get((key, _canon(item)), ([], ""))
                out += above
                out.append(f"  - {_one_line(item)}" + (f"  {inline}" if inline else ""))
        elif key == "note" and isinstance(value, str) and "\n" in value:
            out.append(f"{key}: |{cm.key_inline.get(key, '')}")
            for ln in value.strip("\n").split("\n"):
                out.append(f"  {ln}".rstrip())
        else:
            out.append(f"{key}: {_one_line(_hexify(value, key))}{cm.key_inline.get(key, '')}")
    if cm.footer:
        out.append("")
        out += cm.footer
    return "\n".join(out) + "\n"
