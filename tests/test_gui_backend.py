"""test_gui_backend.py — GUI 后端的三个部分：带注释读写 YAML、画布数据、本地 HTTP 接口。"""
import json
import re
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import yaml

import helpers
from helpers import PROJECTS, ROOT, catalog, spec

from socgen import pipeline, specdoc, view
from socgen.design import default_catalog_dir
from socgen.server import Session, make_handler

DEMOS = sorted(PROJECTS.glob("*/soc.yaml"))
LITE = {"ip": "axi4lite_slave_example", "name": "u_lite"}          # 从口叫 u_lite.axi
DBG = {"name": "dbg", "proto": "axi", "profile": "axi4lite", "role": "master",
       "params": {"ADDR_W": 16, "DATA_W": 32}}                     # 外部 AXI4-Lite 主口


def comment_texts(text):
    """一份 YAML 里的全部注释文字（整行注释 + 行尾注释），排序后比较。"""
    out = []
    for ln in text.splitlines():
        s = ln.strip()
        if s.startswith("#"):
            out.append(" ".join(s.split()))
        else:
            inline = specdoc._split_comment(ln)[1]
            if inline:
                out.append(" ".join(inline.split()))
    return sorted(out)


class TestSpecDoc(unittest.TestCase):
    """soc.yaml 的读和写：值不变，注释跟着内容走；手写文件重新保存后格式会规范。"""

    def test_dumps_are_stable_and_byte_exact(self):
        for p in DEMOS:
            with self.subTest(project=p.parent.name):
                once = specdoc.dump(specdoc.load(p.read_text(encoding="utf-8")), specdoc.Comments(p.read_text(encoding="utf-8")))
                twice = specdoc.dump(specdoc.load(once), specdoc.Comments(once))
                self.assertEqual(twice, once)                     # 自己写出来的再读再写，一个字节都不变
                self.assertNotIn("\r", once)
                self.assertTrue(once.endswith("\n"))

    def test_hand_written_demos_keep_values_and_comments(self):
        for p in DEMOS:
            with self.subTest(project=p.parent.name):
                text = p.read_text(encoding="utf-8")
                out = specdoc.dump(specdoc.load(text), specdoc.Comments(text))
                self.assertEqual(specdoc.load(out), specdoc.load(text))
                self.assertEqual(comment_texts(out), comment_texts(text))

    def test_formatting_is_normalized_but_meaning_is_the_same(self):
        text = ("# 说明\nproject: t\nsync_groups: [[core, bus]]\ninstances:\n"
                "  - {ip: soc_crg,     name: u_crg}   # 对齐过的空格会去掉\nconnections:\n"
                "  - {m: a, s: b, base: 0x10000000, size: 0x10000}   # 窗口大小补成 8 位\n")
        out = specdoc.dump(specdoc.load(text), specdoc.Comments(text))
        self.assertIn("  - {ip: soc_crg, name: u_crg}  # 对齐过的空格会去掉\n", out)
        self.assertIn("base: 0x10000000, size: 0x00010000}  # 窗口大小补成 8 位\n", out)
        self.assertEqual(specdoc.load(out)["connections"][0]["size"], 0x10000)
        self.assertTrue(out.startswith("# 说明\n\nproject: t\n"))

    def test_multiline_entry_becomes_one_line_with_its_comment(self):
        text = ("external:\n  - name: dbg          # 外部主口\n    proto: axi\n    profile: axi4\n"
                "    role: master\n    only: [awvalid, awaddr]\n")
        out = specdoc.dump(specdoc.load(text), specdoc.Comments(text))
        (line,) = [ln for ln in out.splitlines() if ln.startswith("  - ")]
        self.assertIn("name: dbg, proto: axi, profile: axi4, role: master, only: [awvalid, awaddr]", line)
        self.assertTrue(line.endswith("# 外部主口"))

    def test_comment_follows_a_moved_item(self):
        text = (PROJECTS / "demo_ahb" / "soc.yaml").read_text(encoding="utf-8")
        data = specdoc.load(text)
        item = data["connections"].pop(1)                 # 带着行尾注释的那一条
        data["connections"].append(item)                  # 挪到最后
        out = specdoc.dump(data, specdoc.Comments(text)).splitlines()
        at = out.index("connections:")
        last = [ln for ln in out[at:] if ln.startswith("  - ")][-1]
        self.assertIn("u_timer0.ahb", last)
        self.assertIn("AHB-Lite 多从", last)             # 注释跟着这一项走

    def test_new_item_gets_no_comment_and_removed_item_takes_its_comment(self):
        text = (PROJECTS / "demo_ahb" / "soc.yaml").read_text(encoding="utf-8")
        data = specdoc.load(text)
        data["connections"].append({"m": "u_axi2ahb.m", "s": "u_timer2.ahb"})
        data["connections"].pop(0)                       # 去掉 lit1 -> u_axi2ahb.s
        out = specdoc.dump(data, specdoc.Comments(text))
        new_line = [ln for ln in out.splitlines() if "u_axi2ahb.m, s: u_timer2.ahb}" in ln][0]
        self.assertNotIn("#", new_line)
        self.assertNotIn("{m: lit1, s: u_axi2ahb.s}", out)      # 那一条和它的行尾注释一起没了
        self.assertIn("AHB-Lite 多从", out)             # 其它注释还在
        again = specdoc.dump(specdoc.load(out), specdoc.Comments(out))
        self.assertNotIn("#", [ln for ln in again.splitlines() if "u_axi2ahb.m, s: u_timer2.ahb}" in ln][0])

    def test_without_comments_and_with_multiline_note(self):
        out = specdoc.dump({"project": "t", "note": "第一行\n第二行", "instances": [], "connections": [],
                            "irqs": [], "gui": {"zoom": 0.5}})
        self.assertNotIn("#", out)
        self.assertIn("note: |\n  第一行\n  第二行\n", out)
        self.assertIn("instances:\n  []\n", out)
        self.assertIn("gui: {zoom: 0.5}\n", out)

    def test_bad_yaml_raises(self):
        with self.assertRaises(yaml.YAMLError):
            specdoc.load("project: [unclosed")


class TestView(unittest.TestCase):
    """画布数据：节点、锚点、连线、地址表、诊断。"""

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.tmp = Path(self.td.name)

    def tearDown(self):
        self.td.cleanup()

    def view_of(self, data):
        p = self.tmp / "soc.yaml"
        p.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
        d, plan = pipeline.load(p, default_catalog_dir())
        return d, plan, view.design_view(d, plan)

    def test_demo_project_view(self):
        d, plan, v = self.view_of(specdoc.load((PROJECTS / "demo_apb_rb" / "soc.yaml").read_text(encoding="utf-8")))
        self.assertTrue(v["expandable"])
        self.assertEqual((v["errors"], v["warnings"]), (0, 0))
        self.assertEqual(v["project"], "demo_apb_rb")
        nodes = {n["id"]: n for n in v["nodes"]}
        self.assertEqual(nodes["u_xbar"]["kind"], "ip")
        self.assertEqual(nodes["u_xbar"]["ip"], "axi4_xbar_2x2")
        ports = {p["name"]: p for p in nodes["u_xbar"]["ports"]}
        self.assertEqual((ports["m0"]["label"], ports["m0"]["role"], ports["m0"]["side"], ports["m0"]["conn"]),
                         ("AXI4-S", "slave", "in", "c1"))
        self.assertEqual((ports["s0"]["label"], ports["s0"]["side"], ports["s0"]["conn"]), ("AXI4-M", "out", "c2"))
        self.assertTrue(ports["s0"]["addr"])                 # 互连主口上可以写地址窗口
        self.assertFalse(ports["m0"]["addr"])
        self.assertEqual((ports["m1"]["state"], ports["s1"]["state"]), ("unused", "unused"))
        self.assertEqual(nodes["u_crg"]["ports"], [])
        self.assertEqual(sorted(n["id"] for n in v["nodes"]),
                         ["u_apb4", "u_apb_bridge", "u_chiptop", "u_crg", "u_dw_i2c", "u_ip", "u_rb", "u_uart", "u_xbar"])

        edges = {e["id"]: e for e in v["edges"]}
        self.assertEqual(len(edges), 7)
        self.assertEqual((edges["c1"]["signals"], edges["c1"]["kind"]), (37, "bus"))
        self.assertEqual(edges["c2"]["window"], [0x10000000, 0x10000000])
        self.assertTrue(edges["c2"]["same"])
        c3 = edges["c3"]                                     # APB3 主 -> APB4 从
        self.assertEqual((c3["kind"], c3["same"], c3["pm"], c3["ps"], c3["base"], c3["auto"]),
                         ("shared", False, "apb3", "apb4", 0x10000000, False))
        self.assertEqual(c3["level"], "info")
        self.assertTrue(all(r["action"] in ("direct", "tie", "open", "lsb_slice", "zero_ext", "decode", "mux")
                             for e in edges.values() for r in e["rows"]))
        self.assertEqual([r["action"] for r in c3["rows"] if r["signal"] == "pprot"], ["tie"])
        self.assertEqual((edges["c4"]["level"], edges["c4"]["same"]), ("ok", True))
        self.assertTrue(edges["c6"]["auto"])                 # 没给 base 的 uart 自动分配
        self.assertEqual(edges["c6"]["base"], 0x10002000)
        rb = edges["c7"]                                     # 寄存器块 <-> IP：自定义成组接口
        self.assertEqual((rb["proto"], rb["kind"], rb["signals"], rb["level"]), ("user:rb_example", "user", 5, "ok"))

        by_tag = {a["tag"]: a for a in v["addr"]}
        self.assertEqual(sorted(by_tag), ["c2", "c3", "c4", "c5", "c6"])
        self.assertEqual((by_tag["c6"]["inst"], by_tag["c6"]["auto"]), ("u_uart.apb", True))
        self.assertEqual((by_tag["c5"]["base"], by_tag["c5"]["size"]), (0x10050000, 0x1000))   # i2c：8 位地址，4KB
        self.assertNotIn("c7", by_tag)                       # 寄存器块接口不是共享总线，没有地址
        pins = {p["name"]: p for p in v["pins"]}
        self.assertEqual(pins["rb_irq"], {"name": "rb_irq", "dir": "output", "width": 1})
        self.assertEqual(pins["clk_ref"]["dir"], "input")
        self.assertEqual({x["src"] for x in v["irqs"]}, {"u_rb.irq", "u_ip.irq", "u_dw_i2c.irq", "u_uart.irq"})
        self.assertIn("i2c", [x["name"] for x in v["domains"]])   # 所有时钟域都列出来，供属性面板选
        self.assertEqual({x["code"] for x in v["diags"]}, {"RST_POL", "IFACE_NONSTD", "ADDR_AUTO", "CONN_VERSION"})

    def test_external_group_is_a_node_with_pins(self):
        d, plan, v = self.view_of(spec(exts=[DBG], insts=[LITE], conns=[{"m": "dbg", "s": "u_lite.axi"}]))
        self.assertEqual((v["errors"], v["warnings"]), (0, 0))
        ext = {n["id"]: n for n in v["nodes"]}["dbg"]
        self.assertEqual((ext["kind"], ext["role"], ext["profile"], ext["proto_title"]), ("ext", "master", "axi4lite", "AXI"))
        self.assertEqual(ext["npins"], len(ext["pins"]))
        (port,) = ext["ports"]
        self.assertEqual((port["id"], port["label"], port["side"], port["conn"], port["state"]),
                         ("dbg", "AXI4-Lite-M", "out", "c1", "c1"))
        self.assertEqual(port["n"], ext["npins"])            # 19 根信号，一次全连上
        self.assertEqual(v["edges"][0]["signals"], ext["npins"])
        dbg_pins = [p for p in v["pins"] if p["name"].startswith("dbg_")]
        self.assertEqual(len(dbg_pins), ext["npins"])
        # 请求信号从引脚进顶层，响应信号（含 ready）从顶层出去
        self.assertEqual(sorted(p["name"][4:] for p in dbg_pins if p["dir"] == "output"),
                         ["arready", "awready", "bresp", "bvalid", "rdata", "rresp", "rvalid", "wready"])
        self.assertEqual(sum(1 for p in dbg_pins if p["dir"] == "input"), 11)

    def test_connections_that_cannot_be_expanded_are_drawn_as_error_edges(self):
        """角色不对、不同族直连：没有逐信号表，但连线要画出来（点得上、删得掉），并带上诊断。"""
        d, plan, v = self.view_of(spec(exts=[DBG], insts=[LITE, {"ip": "apb4_slave_example", "name": "u_apb4"}],
                                      conns=[{"m": "u_lite.axi", "s": "u_lite.axi"}, {"m": "dbg", "s": "u_apb4.apb"}]))
        self.assertTrue(v["expandable"])
        self.assertGreater(v["errors"], 0)
        self.assertEqual([(e["id"], e["m"], e["s"], e["level"]) for e in v["edges"]],
                         [("c1", "u_lite.axi", "u_lite.axi", "error"), ("c2", "dbg", "u_apb4.apb", "error")])
        self.assertEqual([x["code"] for x in v["edges"][0]["diags"]], ["CONN_ROLE"])
        self.assertEqual([x["code"] for x in v["edges"][1]["diags"]], ["CONN_FAMILY"])
        for e in v["edges"]:
            self.assertEqual((e["rows"], e["signals"], e["window"], e["base"]), ([], None, None, None))
        self.assertEqual((v["edges"][1]["proto"], v["edges"][1]["pm"]), ("axi", "axi4lite"))   # 按主口着色
        self.assertTrue(any("需要" in x["msg"] and "桥" in x["msg"] for x in v["edges"][1]["diags"]))

    def test_address_overlap_marks_the_edge(self):
        d, plan, v = self.view_of(spec(insts=[{"ip": "axi4_apb_bridge", "name": "u_pb", "unused": ["axi"]},
                                              {"ip": "apb4_slave_example", "name": "u_a"}, {"ip": "apb_uart_lite", "name": "u_b"}],
                                      conns=[{"m": "u_pb.apb", "s": "u_a.apb", "base": 0x1000},
                                             {"m": "u_pb.apb", "s": "u_b.apb", "base": 0x1000}]))
        levels = {e["id"]: e["level"] for e in v["edges"]}
        self.assertEqual(levels, {"c1": "info", "c2": "error"})            # 第二条和第一条地址重叠
        self.assertEqual([x["code"] for x in v["edges"][1]["diags"]], ["ADDR_OVERLAP", "CONN_VERSION"])

    def test_not_expandable_still_draws_nodes_and_raw_edges(self):
        d, plan, v = self.view_of(spec(insts=[{"ip": "no_such_ip", "name": "u_ghost"}],
                                        conns=[{"m": "u_ghost.s", "s": "u_ghost.m"}]))
        self.assertFalse(v["expandable"])
        self.assertGreater(v["errors"], 0)
        ghost = {n["id"]: n for n in v["nodes"]}["u_ghost"]
        self.assertTrue(ghost["error"])
        self.assertEqual((ghost["title"], ghost["ports"]), ("?", []))
        self.assertEqual([(e["id"], e["level"], e["m"], e["s"]) for e in v["edges"]], [("r1", "error", "u_ghost.s", "u_ghost.m")])
        self.assertEqual(v["edges"][0]["rows"], [])
        self.assertEqual((v["addr"], v["pins"]), ([], []))
        self.assertTrue(any(x["code"] == "SPEC_IP" and x["where"].get("inst") == "u_ghost" for x in v["diags"]))

    def test_catalog_view(self):
        v = view.catalog_view(catalog())
        self.assertEqual([p["name"] for p in v["protocols"]], ["axi", "ahb", "apb", "user:rb_example"])
        self.assertEqual([x["name"] for x in v["protocols"][0]["profiles"]], ["axi3", "axi4", "axi4lite", "axi5"])
        self.assertEqual(v["protocols"][1]["kind"], "shared")
        ips = {i["name"]: i for i in v["ips"]}
        self.assertGreaterEqual(len(ips), 18)
        self.assertFalse(ips["ChipTop"]["example"])
        self.assertTrue(ips["axi3_slave_example"]["example"])
        self.assertEqual(ips["axi3_slave_example"]["ports"][0]["label"], "AXI3-S")
        self.assertEqual([p["label"] for p in ips["axi4_xbar_2x2"]["ports"]], ["AXI4-S", "AXI4-S", "AXI4-M", "AXI4-M"])
        self.assertTrue(ips["ddrc_top"]["exports"])


class TestServer(unittest.TestCase):
    """Session（接口的逻辑）和真正的 HTTP 往返。"""

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.tmp = Path(self.td.name)
        self.session = Session(default_catalog_dir())
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.session))
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.good = spec(exts=[DBG], insts=[LITE], conns=[{"m": "dbg", "s": "u_lite.axi"}])

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        shutil.rmtree(self.session.tmp, ignore_errors=True)
        self.td.cleanup()

    def get(self, path):
        try:
            with urllib.request.urlopen(self.url + "/" + path.lstrip("/"), timeout=30) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def post(self, path, body, trusted=True):
        req = urllib.request.Request(self.url + path, data=json.dumps(body).encode("utf-8"), method="POST",
                                     headers={"Content-Type": "application/json", **({"x-socgen": "1"} if trusted else {})})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8")

    def test_session_validate_build_and_file_access(self):
        r = self.session.run("validate", {"data": self.good})
        self.assertTrue(r["ok"], r["result"])
        self.assertEqual([n["id"] for n in r["view"]["nodes"]], ["u_crg", "u_lite", "dbg"])
        self.assertIn("instances:", r["yaml"])
        self.assertIsNone(self.session.out)
        out = self.tmp / "out"
        r = self.session.run("build", {"data": self.good, "out": str(out)})
        self.assertTrue(r["ok"], r["result"])
        self.assertEqual(Path(r["result"]["out"]), out.resolve())
        self.assertIn("rtl/soc_top.v", r["result"]["files"])
        top = self.session.file("rtl/soc_top.v")
        self.assertIn("module soc_top", top.read_text(encoding="utf-8"))
        self.assertIsNone(self.session.file("nope.v"))
        self.assertIsNone(self.session.file("../../windows/system.ini"))   # 不能读生成目录以外的文件

    def test_session_reports_bad_requests_as_diagnostics(self):
        r = self.session.run("validate", {"yaml": "project: [unclosed"})
        self.assertFalse(r["ok"])
        self.assertEqual(r["result"]["diags"][0]["code"], "YAML")
        self.assertIsNone(r["view"])
        r = self.session.run("validate", {})
        self.assertEqual(r["result"]["diags"][0]["code"], "API")
        r = self.session.run("validate", {"data": {"instances": [{"ip": "no_such_ip", "name": "u_x"}], "connections": []}})
        self.assertFalse(r["ok"])
        self.assertTrue(r["view"]["nodes"][0]["error"])

    def test_comments_survive_the_session(self):
        src = PROJECTS / "demo_apb_rb" / "soc.yaml"
        text = src.read_text(encoding="utf-8")
        self.session.open(src)
        data = specdoc.load(text)
        data["title"] = "改过的标题"
        r = self.session.run("validate", {"data": data, "path": str(src)})
        self.assertEqual(specdoc.load(r["yaml"])["title"], "改过的标题")
        self.assertIn("# 总线 demo（三）", r["yaml"])                 # 文件说明还在
        self.assertIn("# 示例寄存器块", r["yaml"])                    # 条目注释还在
        self.assertIn("title: 改过的标题\n", r["yaml"])
        self.assertEqual(comment_texts(r["yaml"]), comment_texts(text))

    def test_http_end_to_end(self):
        code, body = self.get("/api/catalog")
        self.assertEqual(code, 200)
        c = json.loads(body)["catalog"]
        self.assertEqual(len(c["protocols"]), 4)
        code, body = self.get("/api/projects")
        self.assertEqual(code, 200)
        names = [p["name"] for p in json.loads(body)["projects"]]
        for p in DEMOS:
            self.assertIn(p.parent.name, names)

        self.assertEqual(self.post("/api/validate", {"data": self.good}, trusted=False)[0], 403)   # 没带请求头
        code, body = self.post("/api/validate", {"data": self.good})
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"], body)
        self.assertEqual((body["stage"], len(body["view"]["edges"])), ("validate", 1))
        code, body = self.post("/api/validate", {"yaml": "project: ["})
        self.assertFalse(body["ok"])
        self.assertEqual(body["result"]["diags"][0]["code"], "YAML")

        code, body = self.post("/api/open", {"path": str(PROJECTS / "demo_axi" / "soc.yaml")})
        self.assertTrue(body["ok"], body)
        self.assertEqual(len(body["view"]["edges"]), 5)
        self.assertEqual(Path(self.session.path), (PROJECTS / "demo_axi" / "soc.yaml").resolve())
        code, body = self.post("/api/open", {"path": str(self.tmp / "nope.yaml")})
        self.assertFalse(body["ok"])

        data = specdoc.load((PROJECTS / "demo_axi" / "soc.yaml").read_text(encoding="utf-8"))
        data["project"] = "gui_test"
        target = self.tmp / "new dir" / "soc.yaml"              # 目录不存在：保存时建出来
        code, body = self.post("/api/save", {"path": str(target), "data": data})
        self.assertTrue(body["ok"], body)
        self.assertEqual(target.read_bytes(), body["yaml"].encode("utf-8"))
        self.assertNotIn(b"\r\n", target.read_bytes())
        self.assertNotIn("# 总线 demo（一）", body["yaml"])       # 另存为新文件：不带原文件的说明
        code, body = self.post("/api/save", {"path": str(self.tmp / "x.txt"), "data": data})
        self.assertFalse(body["ok"])                            # 只保存 yaml
        code, body = self.post("/api/build", {"data": data, "path": str(target), "out": str(self.tmp / "o")})
        self.assertTrue(body["ok"], body)
        code, text = self.get("/api/file?path=sw%2Faddr_map.h")
        self.assertEqual(code, 200)
        self.assertIn("0x10000000", text.decode("utf-8"))
        self.assertEqual(self.get("/api/file?path=..%2F..%2Fx")[0], 404)
        self.assertEqual(self.post("/api/nothing", {}, trusted=True)[0], 404)

    def test_page_is_served(self):
        code, body = self.get("/")
        self.assertEqual(code, 200)
        html = body.decode("utf-8")
        if (ROOT / "gui" / "dist" / "index.html").is_file():
            self.assertIn("soc_builder", html)
            code, js = self.get(html.split('src="')[1].split('"')[0])          # 页面引用的脚本也取得到
            self.assertEqual(code, 200)
            self.assertGreater(len(js), 100000)
            css_href = re.search(r'rel="stylesheet"[^>]*href="([^"]+)"', html).group(1)   # 页面里还有图标的 data: 地址，只认样式表
            code, css = self.get(css_href)
            self.assertEqual(code, 200)
        else:                                                   # 没编译前端：给出一页说明
            self.assertIn("npm run build", html)


if __name__ == "__main__":
    unittest.main()
