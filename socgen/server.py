"""server.py — 本地 GUI 的后端（Python 标准库，不需要额外依赖）。

    python -m socgen gui [soc.yaml] [--port 8765] [--no-browser]

提供静态页面（gui/dist）和一组 JSON 接口：
    GET  /api/catalog          IP 库和协议库
    GET  /api/projects         examples：projects/ 下的工程
    POST /api/open             {path}                  打开一份 soc.yaml
    POST /api/validate         {data | yaml}           校验（展开，不生成文件）
    POST /api/build            {data | yaml, out?}     生成
    POST /api/check            {data | yaml, out?}     生成 + pyslang 详细化
    POST /api/save             {path, data | yaml}     保存
    GET  /api/file             ?path=                  看一个生成的文件（限最近一次生成的目录）
只监听 127.0.0.1；写操作要求带自定义请求头，别的网页没法从浏览器里跨站调用它。
"""
import json
import shutil
import tempfile
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from . import pipeline, specdoc, view
from .design import default_catalog_dir

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "gui" / "dist"
PROJECTS = ROOT / "projects"
MARK = "x-socgen"
MIME = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
        ".mjs": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".json": "application/json",
        ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon", ".woff2": "font/woff2",
        ".woff": "font/woff", ".map": "application/json", ".v": "text/yaml; charset=utf-8"}

FALLBACK = """<!doctype html><html lang="zh"><head><meta charset="utf-8"><title>soc_builder</title>
<style>body{font-family:system-ui,sans-serif;max-width:40rem;margin:4rem auto;padding:0 1rem;line-height:1.7;color:#1f2937}
code{background:#f3f4f6;padding:.1em .35em;border-radius:3px}pre{background:#f3f4f6;padding:.8rem;border-radius:6px;overflow:auto}</style>
</head><body><h1>前端页面还没有编译</h1>
<p>命令行已经可以用了；要在浏览器里画，需要先编译一次前端（只做一次，之后运行时只要 Python）：</p>
<pre>cd gui
npm install
npm run build</pre>
<p>然后刷新这个页面。<code>gui/dist/</code> 是预编译产物，仓库里带着的话就不用做这一步。</p>
</body></html>"""


class Session:
    """一次 GUI 会话里记住的东西：当前文件的路径、它的注释、最近一次生成的目录。"""

    def __init__(self, catalog_dir=None):
        self.catalog_dir = Path(catalog_dir).resolve() if catalog_dir else None
        self.path: Path | None = None
        self.comments = specdoc.Comments("")
        self.tmp = Path(tempfile.mkdtemp(prefix="socgen_gui_"))
        self.out: Path | None = None
        self.lock = threading.Lock()

    def open(self, path: Path) -> str:
        text = path.read_text(encoding="utf-8")
        self.path, self.comments = path, specdoc.Comments(text)
        return text

    def ip_catalog_dir(self) -> Path:
        """IP 库目录：命令行给的 > 当前文件里的 catalog > 默认的 ip_catalog。"""
        if self.catalog_dir:
            return self.catalog_dir
        if self.path and self.path.is_file():
            try:
                data = specdoc.load(self.path.read_text(encoding="utf-8"))
                c = data.get("catalog") if isinstance(data, dict) else None
                if c:
                    return (self.path.parent / c).resolve()
            except Exception:
                pass
        return default_catalog_dir()

    def from_body(self, body: dict):
        """请求体里的 data 或 yaml -> (YAML 文本, 数据, 错误诊断)。"""
        if body.get("yaml") is not None:
            text = str(body["yaml"])
            try:
                data = specdoc.load(text)
            except Exception as e:                      # yaml.YAMLError
                return text, None, {"level": "error", "code": "YAML", "msg": f"YAML 语法错误: {e}", "where": {}}
            return text, (data if isinstance(data, dict) else None), (None if isinstance(data, dict) else
                                                                      {"level": "error", "code": "YAML",
                                                                       "msg": "顶层必须是一个映射", "where": {}})
        data = body.get("data")
        if not isinstance(data, dict):
            return "", None, {"level": "error", "code": "API", "msg": "请求里没有 data 也没有 yaml", "where": {}}
        cm = self.comments if body.get("path") in (None, str(self.path)) else None
        return specdoc.dump(data, cm), data, None

    def run(self, stage: str, body: dict) -> dict:
        text, data, err = self.from_body(body)
        if err:
            return {"ok": False, "stage": stage, "yaml": text, "data": data, "view": None,
                    "result": {"ok": False, "stage": stage, "errors": 1, "warnings": 0, "stats": {}, "elab": None,
                               "files": [], "diags": [err]}}
        spec = self.tmp / "soc.yaml"
        spec.write_text(text, encoding="utf-8", newline="\n")
        out = body.get("out") or None
        with self.lock:                                  # 同一时间只跑一个（pyslang 不是线程安全的）
            try:
                d, plan = pipeline.load(spec, self.ip_catalog_dir())
            except pipeline.SpecError as e:
                d, plan, err = None, None, {"level": "error", "code": "SPEC", "msg": str(e), "where": {}}
            if d is None:
                r = {"ok": False, "stage": stage, "errors": 1, "warnings": 0, "stats": {}, "elab": None,
                     "files": [], "diags": [err]}
                return {"ok": False, "stage": stage, "yaml": text, "data": data, "view": None, "result": r}
            if stage == "validate":
                r = pipeline.validate(d, plan)
            elif stage == "build":
                r = pipeline.build(d, plan, out=out)
            else:
                r = pipeline.check(d, plan, out=out)
            if r.get("out"):
                self.out = Path(r["out"])
            return {"ok": r["ok"], "stage": stage, "yaml": text, "data": data,
                    "view": view.design_view(d, plan), "result": r}

    def file(self, rel: str):
        """最近一次生成的目录里的一个文本文件。"""
        if self.out is None or not self.out.is_dir():
            return None
        p = (self.out / unquote(rel)).resolve()
        if not p.is_relative_to(self.out.resolve()) or not p.is_file():
            return None
        return p


def make_handler(session: Session):
    class Handler(BaseHTTPRequestHandler):
        server_version = "socgen"

        # ---- 基础 ----
        def log_message(self, fmt, *args):               # 默认的访问日志太吵
            pass

        def _send(self, code: int, body: bytes, ctype: str):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code=200):
            self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def _trusted(self, post: bool) -> bool:
            host = (self.headers.get("Host") or "").lower()
            if not any(h in host for h in ("127.0.0.1", "localhost", "[::1]")):
                return False
            if post and self.headers.get(MARK) != "1":   # 跨站的网页发不出自定义请求头
                return False
            return True

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            if n > 8 * 1024 * 1024:
                raise ValueError("请求太大")
            raw = self.rfile.read(n) if n else b""
            return json.loads(raw.decode("utf-8")) if raw else {}

        # ---- GET ----
        def do_GET(self):
            if not self._trusted(post=False):
                return self._send(403, b"forbidden", "text/plain; charset=utf-8")
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                if u.path == "/api/catalog":
                    from . import catalog as cat
                    return self._json({"ok": True, "catalog": view.catalog_view(cat.Catalog.cached(session.ip_catalog_dir()))})
                if u.path == "/api/projects":
                    items = []
                    for p in sorted(PROJECTS.glob("*/soc.yaml")):
                        try:
                            data = specdoc.load(p.read_text(encoding="utf-8")) or {}
                        except Exception:
                            data = {}
                        items.append({"name": p.parent.name, "path": str(p), "title": data.get("title", "")})
                    return self._json({"ok": True, "projects": items,
                                       "path": str(session.path) if session.path else None})
                if u.path == "/api/file":
                    p = session.file(q.get("path", ""))
                    if p is None:
                        return self._json({"ok": False, "msg": "没有这个生成的文件"}, 404)
                    return self._json({"ok": True, "path": q.get("path", ""),
                                       "text": p.read_text(encoding="utf-8", errors="replace")})
                return self._static(u.path)
            except BrokenPipeError:
                pass
            except Exception as e:                       # 接口出错也回 JSON，页面好提示
                return self._json({"ok": False, "msg": f"{type(e).__name__}: {e}"}, 500)

        def _static(self, url_path: str):
            rel = unquote(url_path).lstrip("/")
            if rel in ("", "index.html"):
                rel = "index.html"
            f = (DIST / rel).resolve()
            if f.is_relative_to(DIST.resolve()) and f.is_file():
                ctype = MIME.get(f.suffix.lower(), "application/octet-stream")
                return self._send(200, f.read_bytes(), ctype)
            if not (DIST / "index.html").is_file():
                return self._send(200, FALLBACK.encode("utf-8"), "text/html; charset=utf-8")
            return self._send(200, (DIST / "index.html").read_bytes(), "text/html; charset=utf-8")

        # ---- POST ----
        def do_POST(self):
            if not self._trusted(post=True):
                return self._send(403, b"forbidden", "text/plain; charset=utf-8")
            try:
                body = self._body()
            except Exception as e:
                return self._json({"ok": False, "msg": f"请求体不是合法的 JSON: {e}"}, 400)
            try:
                path = urlparse(self.path).path
                if path in ("/api/validate", "/api/build", "/api/check"):
                    return self._json(session.run(path.rsplit("/", 1)[1], body))
                if path == "/api/open":
                    p = Path(str(body.get("path", ""))).resolve()
                    if not p.is_file():
                        return self._json({"ok": False, "msg": f"找不到文件: {p}"})
                    text = session.open(p)
                    return self._json(session.run("validate", {"yaml": text, "path": str(p)}))
                if path == "/api/save":
                    return self._save(body)
                return self._json({"ok": False, "msg": f"没有这个接口: {path}"}, 404)
            except BrokenPipeError:
                pass
            except Exception as e:
                return self._json({"ok": False, "msg": f"{type(e).__name__}: {e}"}, 500)

        def _save(self, body: dict):
            p = Path(str(body.get("path", ""))).resolve()
            if p.suffix.lower() not in (".yaml", ".yml"):
                return self._json({"ok": False, "msg": "只保存 .yaml / .yml 文件"})
            p.parent.mkdir(parents=True, exist_ok=True)
            if body.get("yaml") is not None:
                text = str(body["yaml"])
            elif p == session.path:
                text = specdoc.dump(body.get("data") or {}, session.comments)
            elif p.is_file():                             # 另存到一个已有文件：接着用它自己的注释
                text = specdoc.dump(body.get("data") or {}, specdoc.Comments(p.read_text(encoding="utf-8")))
            else:                                         # 新文件：只带走和内容对得上的条目注释，不带文件说明
                old = specdoc.Comments(specdoc.dump(body.get("data") or {}, session.comments))
                old.header, old.footer = [], []
                text = specdoc.dump(body.get("data") or {}, old)
            try:
                specdoc.load(text)
            except Exception as e:
                return self._json({"ok": False, "msg": f"没有保存：YAML 语法错误: {e}"})
            tmp = p.with_name(p.name + ".tmp")
            tmp.write_text(text, encoding="utf-8", newline="\n")
            tmp.replace(p)
            session.path, session.comments = p, specdoc.Comments(text)
            return self._json({"ok": True, "path": str(p), "yaml": text})

    return Handler


def serve(spec=None, port=8765, catalog_dir=None, open_browser=True):
    session = Session(catalog_dir)
    if spec:
        p = Path(spec).resolve()
        if p.is_file():
            session.open(p)
        else:
            print(f"（找不到 {p}，从空白设计开始）")
    httpd = None
    for cand in range(port, port + 20):
        try:
            httpd = ThreadingHTTPServer(("127.0.0.1", cand), make_handler(session))
            break
        except OSError:
            continue
    if httpd is None:
        raise SystemExit(f"端口 {port}..{port + 19} 都被占用了")
    httpd.daemon_threads = True
    url = f"http://127.0.0.1:{httpd.server_address[1]}/"
    print(f"soc_builder GUI: {url}   （Ctrl+C 退出）")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已退出")
    finally:
        httpd.server_close()
        shutil.rmtree(session.tmp, ignore_errors=True)   # 校验用的临时文件
