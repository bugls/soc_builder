/** 主界面，布局参考 Vivado：
 *  菜单栏 + 图标工具条 / 左：流程导航 + IP 库 / 中：画布 / 右：大纲 · 属性 · 地址表 / 下：控制台 / 状态栏。
 *
 *  设计描述（soc.yaml 的数据）是唯一的"真相"：任何改动都先改它，再交给后端校验，
 *  后端返回的画布数据（节点、连线、诊断）用来重画。
 *  画布有 7 个视图：总线视图里连线是一条成组连接，不是一根根信号线；其余 6 个（时钟复位 / RB_CTL / DFT /
 *  中断 / 维测 / IO）是同一份顶层连线的不同视角，一行一根信号。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Background, MiniMap, Panel as FlowPanel, ReactFlow, ReactFlowProvider, MarkerType, ConnectionLineType,
  useReactFlow, useStore,
  type Connection, type Edge, type FinalConnectionState, type OnConnectStartParams, type OnNodesChange, type OnEdgesChange,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import { api } from './api';
import { SocEdge, type SocEdgeData, type SocRFEdge } from './SocEdge';
import { SocNode, type SocNodeData, type SocRFNode } from './SocNode';
import { Inspector } from './Inspector';
import { SigView, NO_SIG_SEL, type FlowCtl, type SigSel } from './SigView';
import { SigInspector } from './SigInspector';
import { MenuBar, type Menu } from './MenuBar';
import { FlowNav, type LastRun, type Stage } from './FlowNav';
import { Sources, type ExtForm } from './Sources';
import { AddrTable, Outline } from './Outline';
import { Console, type CTab, type LogLine } from './Console';
import { Icon, type IconName } from './Icon';
import { anchorY, autoLayout, COL_STEP, heightOf, type XY } from './layout';
import type { Catalog, Conn, Diag, Port, RunResponse, RunResult, SigLink, SigNode, SigRow, Spec, TabId, View } from './types';
import type { SocEdge as SocEdgeView } from './types';
import { bindRow, canJoin, CAT, connIndex, famClass, famColorOf, nodeIdOf, rowPorts, sameIds } from './util';

const nodeTypes = { soc: SocNode };
const edgeTypes = { soc: SocEdge };
const STAGE_NAME: Record<string, string> = { validate: '校验', build: '生成', check: '检查' };

/** 画布的 7 个视图：总线只连总线，其余每个视图是同一份顶层连线的另一个视角。 */
const TABS: { id: TabId; label: string; tip: string }[] = [
  { id: 'bus', label: '总线', tip: '总线视图：成组连接（AXI / AHB / APB）' },
  { id: 'crg', label: '时钟复位', tip: '时钟复位：每个 IP 的时钟 / 复位绑到哪个域，哪些直接来自顶层引脚' },
  { id: 'rb', label: 'RB_CTL', tip: 'RB_CTL：寄存器块的 cfg / sts 信号接到哪些 IP、GLUE' },
  { id: 'dft', label: 'DFT', tip: 'DFT：扫描 / 测试控制信号接到哪些 IP，扫描链怎么串' },
  { id: 'irq', label: '中断', tip: 'CPU 中断：中断来自哪个 IP、号是多少、送给哪个 CPU' },
  { id: 'dbg', label: '维测', tip: '维测：观测信号直接引到顶层引脚' },
  { id: 'io', label: 'IO', tip: 'IO：小 IP 的对外端口经 IO 模块送到顶层 PAD' },
];
/** 这些诊断码说的是信号视图里的东西：点它们定位到对应的视图，而不是总线画布上的模块。 */
const SIG_CODE = /^(SIG_|RB_|DBG_|IO_|SPEC_RB|SPEC_DFT|SPEC_DBG|SPEC_IO|IRQ_|DOM_)/;

const EMPTY: Spec = {
  project: 'soc', top: 'soc_top', title: 'SoC',
  sync_groups: [['core', 'bus', 'apb']],
  instances: [{ ip: 'soc_crg', name: 'u_crg' }],
};
const NO_SEL = { nodes: [] as string[], edges: [] as string[] };
type Theme = 'light' | 'dark';
const THEME_KEY = 'socgen.theme';
type Sel = { nodes: string[]; edges: string[] };

const HELP = `画布（7 个视图，在画布上方切）
  · 总线：从主口引脚拖到从口引脚 = 整组连接，一个锚点连一次，全部信号自动展开
  · APB / AHB 主口可以连多个从设备，地址自动分配；也可以先点选多个从口，再点一下主口一次连上（Esc 取消）
  · 跨族不能直连（比如 AXI 直连 APB），中间需要一个桥 IP
  · 时钟复位：从中间的时钟域拖到右边 IP 的时钟那一行 = 成组绑定；从左边的顶层引脚拖过去 = 直接用顶层引脚
  · RB_CTL / DFT：从输出那一行拖到输入那一行 = 一根信号线（虚线是同名自动连的，不用手连）
  · 维测 / IO：从信号行拖到顶层的箭头上 = 换一根引脚；要加新的用右侧"属性"里的"添加"
  · 点一行信号或一条线，右边的"属性"里改；Delete 删掉选中的连线（同名自动连的删不掉）

总线视图
  · 点模块或连线，右边的"属性"里改参数、基地址、时钟域；点连线能看逐信号表

快捷键
  · Ctrl+O 打开   Ctrl+S 保存   Ctrl+Z 撤销
  · Delete 删除选中的节点或连线   Esc 取消选择

命令行（控制台 → 命令行）
  · validate / build / check   校验、生成、检查（也可以写中文：校验 / 生成 / 检查）
  · layout 自动布局   fit 适应窗口   open <soc.yaml 的路径>   save   new   undo
  · theme dark | light   clear 清屏   help 这份说明`;

/** 小地图里节点的颜色：外部引脚组按族，IP 按类别。写的是 CSS 变量，跟着主题走。 */
const miniColor = (n: { data?: unknown }): string => {
  const sn = (n.data as SocNodeData | undefined)?.node;
  const p = sn?.ports[0];
  if (!sn || !p) return 'var(--faint)';
  if (sn.kind === 'ext') return `var(--${famClass(p)})`;
  return sn.category in CAT ? `var(--c-${sn.category})` : 'var(--faint)';
};

/** 不重复的名字。 */
const uniq = (base: string, taken: Set<string>) => {
  if (!taken.has(base)) return base;
  for (let k = 2; ; k++) if (!taken.has(`${base}_${k}`)) return `${base}_${k}`;
};
const namesOf = (s: Spec) =>
  new Set([...(s.instances ?? []).map((i) => i.name), ...(s.external ?? []).map((e) => e.name)]);
const outdated = (r?: LastRun): LastRun | undefined => (r ? { ...r, stale: true } : undefined);

export default function App() {
  return (
    <ReactFlowProvider>
      <Shell />
    </ReactFlowProvider>
  );
}

function Shell() {
  const { screenToFlowPosition, fitView, zoomIn, zoomOut } = useReactFlow();
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [projects, setProjects] = useState<{ name: string; path: string; title: string }[]>([]);
  const [path, setPath] = useState('');
  const pathRef = useRef<HTMLInputElement>(null);
  const [data, setData] = useState<Spec>(EMPTY);
  const dataRef = useRef<Spec>(EMPTY);
  const [view, setView] = useState<View | null>(null);
  const [yaml, setYaml] = useState('');
  const [result, setResult] = useState<RunResult | null>(null);
  const [sel, setSel] = useState<Sel>(NO_SEL);
  const selRef = useRef(sel);
  selRef.current = sel;
  const [pos, setPos] = useState<Record<string, XY>>({});
  const measured = useRef(new Map<string, { width: number; height: number }>());   // 节点量好的尺寸
  const [busy, setBusy] = useState(false);
  const [stage, setStage] = useState('validate');
  const [toast, setToast] = useState<{ msg: string; kind: 'info' | 'warn' } | null>(null);
  const [connecting, setConnecting] = useState<{ from: Port; valid: string[] } | null>(null);
  const connectingRef = useRef(connecting);
  /** 让所有节点都在视野里（节点还没量好尺寸时 React Flow 会等量好再适配）。
   *  总线画布用的是外面这层 provider；信号画布各自带一层，实例由 SigView 挂上以后报上来。 */
  const busFlow = useMemo<FlowCtl>(() => ({ fitView, zoomIn, zoomOut }), [fitView, zoomIn, zoomOut]);
  const sigInst = useRef<FlowCtl | null>(null);
  const flowNow = () => (tabRef.current === 'bus' ? busFlow : sigInst.current);
  const [sigZoom, setSigZoom] = useState(1);
  const fitAll = () => {
    const f = flowNow();
    if (f) window.setTimeout(() => { void f.fitView({ padding: 0.15, duration: 300, maxZoom: 1 }); }, 60);
  };
  const zoomStep = (dir: number) => {
    const f = flowNow();
    if (f) void (dir > 0 ? f.zoomIn({ duration: 200 }) : f.zoomOut({ duration: 200 }));
  };
  const [picked, setPicked] = useState<Port[]>([]);
  /** 画布上现在是哪个视图；sigSel 是信号视图里选中的行 / 线；sigEpoch 加一 = 把信号画布重新挂一遍（回到后端的布局）。 */
  const [tab, setTab] = useState<TabId>('bus');
  const tabRef = useRef<TabId>('bus');
  tabRef.current = tab;
  const [sigSel, setSigSel] = useState<SigSel>(NO_SIG_SEL);
  const [sigEpoch, setSigEpoch] = useState(0);
  const [dirty, setDirty] = useState(false);
  const dirtyRef = useRef(false);
  const setD = (v: boolean) => { dirtyRef.current = v; setDirty(v); };
  const [modal, setModal] = useState<'yaml' | 'file' | 'help' | 'about' | null>(null);
  const [file, setFile] = useState({ name: '', text: '' });
  const [yamlText, setYamlText] = useState('');
  const [palQ, setPalQ] = useState('');
  const [extForm, setExtForm] = useState<ExtForm>({ proto: 'axi', profile: 'axi4', role: 'master' });
  const [goto, setGoto] = useState<{ tab: CTab; n: number }>({ tab: 'diag', n: 0 });
  const gotoN = useRef(0);
  const [bottomOpen, setBottomOpen] = useState(true);
  const [rightTab, setRightTab] = useState<'outline' | 'props' | 'addr'>('outline');
  const [showMini, setShowMini] = useState(true);
  /** 生成 / 检查上一次的结果；设计改过之后标成"已改动"（stale）。 */
  const [lastRun, setLastRun] = useState<Partial<Record<Stage, LastRun>>>({});
  /** 控制台里"命令行"页的回显：用户主动做的操作会记一条等价的命令行命令 + 结果。 */
  const [log, setLog] = useState<LogLine[]>([]);
  const seq = useRef(0);                // 请求序号：回来的响应比它旧就丢掉
  const fitAfter = useRef(false);       // 下一次画布数据回来之后适应窗口
  const timer = useRef<number | undefined>(undefined);
  const toastTimer = useRef<number | undefined>(undefined);
  const history = useRef<Spec[]>([]);

  // 浅色 / 深色主题。index.html 里的脚本在页面画出来之前已经按上次的选择设好了 <html data-theme>
  const [theme, setTheme] = useState<Theme>(() => (document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light'));
  const applyTheme = (next: Theme) => {
    setTheme(next);
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem(THEME_KEY, next); } catch { /* 写不进去（隐私模式）：只对这次打开有效 */ }
  };

  const say = useCallback((kind: LogLine['kind'], text: string) => setLog((old) => [...old, { kind, text }]), []);
  const showToast = useCallback((msg: string, kind: 'info' | 'warn' = 'warn') => {
    setToast({ msg, kind });
    window.clearTimeout(toastTimer.current);
    toastTimer.current = window.setTimeout(() => setToast(null), kind === 'warn' ? 5600 : 2800);
  }, []);

  // ---------------------------------------------------------------- 和后端打交道
  /** 采用后端返回的画布 / YAML / 结果。设计描述只在"发出去之后没再改过"时才用后端规范化后的那份。 */
  const apply = useCallback((r: RunResponse, takeData: boolean) => {
    setView(r.view);
    setYaml(r.yaml);
    setResult(r.result);
    if (takeData && r.data) { dataRef.current = r.data; setData(r.data); }
    if (!r.view) return;
    // 新加的外部引脚组排在所有模块的左边：等后端把它送回来再适应窗口，不然它在视野外
    if (fitAfter.current) {
      fitAfter.current = false;
      window.setTimeout(() => { void fitView({ padding: 0.15, duration: 300, maxZoom: 1 }); }, 60);
    }
    const byId = new Map(r.view.nodes.map((n) => [n.id, n]));
    setPos((p) => {
      if (r.view!.nodes.every((n) => n.id in p)) return p;
      const next = { ...p };
      let bottom = -200;                 // 新出现的节点排在已有节点的下面
      for (const [id, q] of Object.entries(p)) {
        const n = byId.get(id);
        bottom = Math.max(bottom, q.y + (n ? heightOf(n) : 200));
      }
      for (const n of r.view!.nodes) {
        if (!(n.id in next)) { next[n.id] = { x: 40, y: bottom + 40 }; bottom += heightOf(n) + 40; }
      }
      return next;
    });
  }, []);

  /** quiet：设计描述一改就自动做的校验，不往命令行里记（不然每拖一下就刷一屏）。 */
  const run = useCallback(async (st: Stage, body: { data?: Spec; yaml?: string }, quiet = false) => {
    const my = ++seq.current;
    setBusy(true);
    setStage(st);
    if (!quiet) say('cmd', `python -m socgen ${st}${path && !dirtyRef.current ? ' ' + path : ' <画布上的设计>'}`);
    try {
      const r = await api.run(st, { ...body, path: path || null });
      if (my !== seq.current) return;
      if (r.msg) { showToast(r.msg); if (!quiet) say('err', r.msg); return; }
      apply(r, body.data === undefined || dataRef.current === body.data);
      if (body.yaml !== undefined) setD(true);
      if (st !== 'validate') {
        setLastRun((o) => ({ ...o, [st]: { ...r.result, stale: false } }));
        setGoto({ tab: r.ok ? 'out' : 'diag', n: ++gotoN.current });
      }
      if (!quiet) {
        r.result.diags.filter((d) => d.level === 'error').slice(0, 20).forEach((d) => say('err', `${d.code}: ${d.msg}`));
        r.result.elab?.lines.forEach((l) => say(r.result.ok ? 'ok' : 'err', l));
        say(r.result.ok ? 'ok' : 'err', `${STAGE_NAME[st]}${r.result.ok ? '通过' : '没通过'}：${r.result.errors} 个错误，${r.result.warnings} 个警告`);
      }
    } catch (e) {
      showToast(`后端没有应答：${e}`);
      if (!quiet) say('err', `后端没有应答：${e}`);
    } finally {
      if (my === seq.current) setBusy(false);
    }
  }, [path, apply, showToast, say]);

  /** 改设计描述：记到撤销栈，稍等一下（合并连续改动）再交给后端校验。 */
  const commit = useCallback((next: Spec) => {
    if (next === dataRef.current) return;
    history.current.push(dataRef.current);
    if (history.current.length > 100) history.current.shift();
    dataRef.current = next;
    setData(next);
    setD(true);
    setLastRun((o) => ({ build: outdated(o.build), check: outdated(o.check) }));
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => { void run('validate', { data: next }, true); }, 140);
  }, [run]);

  const undo = useCallback(() => {
    const prev = history.current.pop();
    if (!prev) { showToast('没有可以撤销的了', 'info'); return; }
    window.clearTimeout(timer.current);
    dataRef.current = prev;
    setData(prev);
    setD(true);
    setSel(NO_SEL);
    void run('validate', { data: prev }, true);
  }, [run, showToast]);

  const open = async (p: string) => {
    say('cmd', `open ${p}`);
    const r = await api.open(p);
    if (r.msg || !r.view) { showToast(r.msg ?? '打不开这个文件'); say('err', r.msg ?? '打不开这个文件'); return; }
    window.clearTimeout(timer.current);
    seq.current++;
    setBusy(false);
    setPath(p); setSel(NO_SEL); setPicked([]); setD(false); history.current = [];
    setTab('bus'); setSigSel(NO_SIG_SEL);
    setView(r.view); setYaml(r.yaml); setResult(r.result);
    setLastRun({});
    dataRef.current = r.data ?? EMPTY; setData(r.data ?? EMPTY);
    setPos(autoLayout(r.view));
    say('info', `${r.view.project}：${r.view.nodes.length} 个模块（实例 / 外部引脚组），${r.view.edges.length} 条连接`);
    window.setTimeout(() => { void fitView({ padding: 0.12, duration: 300 }); }, 60);
  };

  const fresh = () => {
    if (dirty && !window.confirm('当前的设计还没保存，要新建吗？')) return;
    window.clearTimeout(timer.current);
    seq.current++;
    setBusy(false);
    setPath(''); setSel(NO_SEL); setPicked([]); setD(false); history.current = []; setResult(null);
    setTab('bus'); setSigSel(NO_SIG_SEL);
    setLastRun({});
    setPos({ u_crg: { x: 0, y: 0 } });
    dataRef.current = EMPTY; setData(EMPTY);
    say('info', '新建设计：只带一个时钟复位（soc_crg）');
    fitAll();
    void run('validate', { data: EMPTY }, true);
  };

  const save = async () => {
    let p = path.trim();
    if (!p) {
      p = (window.prompt('保存到哪个文件？（soc.yaml 的完整路径）', '') ?? '').trim();
      if (!p) return;
    }
    say('cmd', `save ${p}`);
    const r = await api.save(p, { data: dataRef.current });
    if (r.ok) {
      setPath(r.path ?? p); setD(false);
      if (r.yaml) setYaml(r.yaml);
      showToast(`已保存到 ${r.path ?? p}`, 'info');
      say('ok', `已保存到 ${r.path ?? p}`);
    } else { showToast(r.msg ?? '保存失败'); say('err', r.msg ?? '保存失败'); }
  };

  // 启动：取 IP 库和工程列表；服务端带着文件启动的话就打开它，否则从只带时钟复位的新设计开始
  const booted = useRef(false);
  useEffect(() => {
    if (booted.current) return;
    booted.current = true;
    void api.catalog().then((r) => {
      if (!r.catalog) { showToast(r.msg ?? '取不到 IP 库'); return; }
      setCatalog(r.catalog);
      const p = r.catalog.protocols[0];
      if (p) setExtForm({ proto: p.name, profile: p.profiles[0]?.name ?? '', role: 'master' });
    });
    void api.projects().then((r) => {
      if (r.projects) setProjects(r.projects);
      if (r.path) { void open(r.path); } else { fitAll(); void run('validate', { data: EMPTY }, true); }
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // ---------------------------------------------------------------- 改设计描述
  /** 把一个主口和若干从口连起来；这些口如果写着"不用 / 引到顶层"，就改回待连接。 */
  const connect = (mp: Port, targets: Port[]) => {
    const spec = dataRef.current;
    const have = spec.connections ?? [];
    const extra: Conn[] = [];
    let skipped = 0;
    for (const t of targets) {
      if (mp.kind !== 'shared' && extra.length) { skipped++; continue; }
      if (!have.some((c) => c.m === mp.id && c.s === t.id)) extra.push({ m: mp.id, s: t.id });
    }
    if (!extra.length) { showToast('这两个口已经连上了', 'info'); return; }
    const unflag = new Set([mp.id, ...extra.map((c) => c.s)]);   // 没连上的目标不动
    const next: Spec = {
      ...spec,
      instances: (spec.instances ?? []).map((i) => {
        const drop = (list?: string[]) => {
          const keep = (list ?? []).filter((x) => !unflag.has(`${i.name}.${x}`));
          return keep.length !== (list ?? []).length ? (keep.length ? keep : undefined) : list;
        };
        const unused = drop(i.unused), expose = drop(i.expose);
        return unused === i.unused && expose === i.expose ? i : { ...i, unused, expose };
      }),
      connections: [...have, ...extra],
    };
    commit(next);
    if (skipped) showToast(`${mp.title} 是点对点接口，只连了 ${extra[0].s}；其余 ${skipped} 个没连`);
  };

  const addIp = (ipName: string, at?: XY) => {
    const spec = dataRef.current;
    const name = uniq(`u_${ipName}`, namesOf(spec));
    if (at) setPos((p) => ({ ...p, [name]: at }));
    commit({ ...spec, instances: [...(spec.instances ?? []), { ip: ipName, name }] });
    return name;
  };
  /** 从 IP 库里双击添加：放在画布中间。 */
  const addFromLibrary = (ipName: string) =>
    addIp(ipName, screenToFlowPosition({ x: window.innerWidth / 2 - 140, y: window.innerHeight / 2 - 150 }));

  const place = (side: 'left' | 'right'): XY => {
    const ps = Object.values(pos);
    if (!ps.length) return { x: 0, y: 0 };
    const x = side === 'left' ? Math.min(...ps.map((q) => q.x)) - COL_STEP : Math.max(...ps.map((q) => q.x)) + COL_STEP;
    return { x, y: Math.min(...ps.map((q) => q.y)) };
  };

  const addExt = () => {
    const spec = dataRef.current;
    const slave = extForm.role === 'slave';
    const name = uniq(`x_${extForm.profile || extForm.proto.split(':').pop()}${slave ? '_s' : '_m'}`, namesOf(spec));
    setPos((p) => ({ ...p, [name]: place(slave ? 'right' : 'left') }));
    fitAfter.current = true;
    commit({
      ...spec,
      external: [...(spec.external ?? []), {
        name, proto: extForm.proto, profile: extForm.profile || undefined, role: extForm.role,
        clock: spec.sync_groups?.[0]?.[0],
      }],
    });
  };

  const del = () => {
    const spec = dataRef.current;
    const { nodes, edges } = selRef.current;
    const indexOf = (tag: string) => {
      const i = connIndex(spec, tag);
      return i >= 0 ? i : /^r\d+$/.test(tag) ? Number(tag.slice(1)) - 1 : -1;
    };
    if (edges.length) {
      const drop = new Set(edges.map(indexOf).filter((i) => i >= 0));
      commit({ ...spec, connections: (spec.connections ?? []).filter((_, i) => !drop.has(i)) });
      setSel(NO_SEL);
    } else if (nodes.length) {
      const gone = new Set(nodes);
      commit({
        ...spec,
        instances: (spec.instances ?? []).filter((i) => !gone.has(i.name)),
        external: (spec.external ?? []).filter((e) => !gone.has(e.name)),
        connections: (spec.connections ?? []).filter((c) => !gone.has(nodeIdOf(c.m)) && !gone.has(nodeIdOf(c.s))),
        // 中断：来源没了的整条删掉；只是"送给它"的那个 CPU 没了，去掉 cpu
        irqs: (spec.irqs ?? [])
          .filter((x) => !gone.has(nodeIdOf(x.src)))
          .map((x) => (x.cpu && gone.has(x.cpu) ? { ...x, cpu: undefined } : x)),
        rb_conns: (spec.rb_conns ?? []).filter((c) => !gone.has(nodeIdOf(c.from)) && !gone.has(nodeIdOf(c.to))),
        dft_conns: (spec.dft_conns ?? []).filter((c) => !gone.has(nodeIdOf(c.from)) && !gone.has(nodeIdOf(c.to))),
        dbg: (spec.dbg ?? []).filter((x) => !gone.has(nodeIdOf(x.src))),
        io: (spec.io ?? []).filter((x) => !gone.has(nodeIdOf(x.src))),
      });
      setSigSel(NO_SIG_SEL);
      setPos((p) => { const n = { ...p }; gone.forEach((g) => delete n[g]); return n; });
      setSel(NO_SEL);
    }
  };

  const onPick = (p: Port) => {
    if (p.side === 'out') {
      const same = picked.filter((q) => q.proto === p.proto && !q.conn);
      if (same.length) { connect(p, same); setPicked([]); }
      else showToast('从主口的引脚拖到从口引脚就是整组连接。APB / AHB 可以先点选多个从口，再点主口一次连上', 'info');
    } else if (p.conn) {
      showToast(`${p.id} 已经连在 ${p.conn} 上了；要换先点那条连线，再按删除键`);
    } else {
      setPicked((old) => (old.some((q) => q.id === p.id) ? old.filter((q) => q.id !== p.id) : [...old, p]));
    }
  };

  // ---------------------------------------------------------------- 连线时的吸附和提示
  const ports = useMemo(() => {
    const m = new Map<string, Port>();
    view?.nodes.forEach((n) => n.ports.forEach((p) => m.set(p.id, p)));
    return m;
  }, [view]);

  const onConnectStart = useCallback((_: unknown, { handleId }: OnConnectStartParams) => {
    const from = ports.get(handleId ?? '');
    if (!from) return;
    const valid: string[] = [];
    ports.forEach((p) => { if (p.id !== from.id && canJoin(from, p).ok) valid.push(p.id); });
    connectingRef.current = { from, valid };
    setConnecting({ from, valid });
  }, [ports]);

  const onConnectEnd = useCallback((_: unknown, state: FinalConnectionState) => {
    const from = connectingRef.current?.from;
    connectingRef.current = null;
    setConnecting(null);
    const s = state as { isValid?: boolean | null; toHandle?: { id?: string | null } | null };
    if (from && s.isValid === false && s.toHandle?.id) {
      const to = ports.get(s.toHandle.id);
      if (to) showToast(canJoin(from, to).why || '这两个口不能连');
    }
  }, [ports, showToast]);

  const isValidConnection = useCallback((c: Connection | Edge) => {
    const a = ports.get(c.sourceHandle ?? ''), b = ports.get(c.targetHandle ?? '');
    return !!a && !!b && canJoin(a, b).ok;
  }, [ports]);

  const onConnect = useCallback((c: Connection) => {
    const a = ports.get(c.sourceHandle ?? ''), b = ports.get(c.targetHandle ?? '');
    if (!a || !b) return;
    const targets: Port[] = [b];
    if (a.kind === 'shared') {
      picked.forEach((p) => { if (p.proto === a.proto && p.id !== b.id && !p.conn) targets.push(p); });
    }
    connect(a, targets);
    setPicked([]);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ports, picked]);

  // ---------------------------------------------------------------- 多视图：一行一根信号，拖一行到另一行 = 改设计描述
  const sigData = tab === 'bus' ? null : (view?.views?.[tab] ?? null);
  const rowMap = useMemo(() => {
    const m = new Map<string, { node: SigNode; row: SigRow }>();
    sigData?.nodes.forEach((n) => n.rows.forEach((r) => m.set(r.id, { node: n, row: r })));
    return m;
  }, [sigData]);

  /** 切换视图：选择清掉；信号视图的右边只留"属性"。 */
  const switchTab = (t: TabId) => {
    setTab(t); setSigSel(NO_SIG_SEL); setPicked([]);
    if (t !== 'bus') setRightTab('props');
  };

  const sigLink = useCallback((aId: string, bId: string) => {
    const A = rowMap.get(aId), B = rowMap.get(bId);
    if (!A || !B || A === B) return;
    const spec = dataRef.current;
    const top = [A, B].find((x) => x.node.kind === 'pin');
    if (tab === 'crg') {
      // 来源只能是中间的时钟域那一行，或者左边进来的顶层引脚
      const src = top && top.row.dir === 'in' ? top : [A, B].find((x) => x.node.kind === 'hub' && x.row.kind === 'domain');
      const dst = src === A ? B : A;
      if (!src || dst.node.kind !== 'ip') {
        showToast('时钟复位视图：从中间的时钟域（或左边进来的顶层引脚）拖到右边 IP 的时钟 / 复位那一行');
        return;
      }
      if (src.node.kind === 'hub') {              // 从时钟域拖过来：时钟和复位成组，一起绑到这个域
        commit(bindRow(spec, dst.node.id, dst.row, src.row.label));
      } else {                                    // 从顶层引脚拖过来：只绑对应那根（clk 还是 rst 看引脚名）
        const pin = src.row.label;
        const ps = rowPorts(dst.row);
        const rstish = /rst|reset|_n$/.test(pin);
        const t = ps.find((p) => p.kind === (rstish ? 'rst' : 'clk')) ?? ps[0];
        commit(bindRow(spec, dst.node.id, dst.row, `top:${pin}`, t.port));
      }
      return;
    }
    if (tab === 'rb' || tab === 'dft') {
      const out = [A, B].find((x) => x.row.dir === 'out');
      const inn = [A, B].find((x) => x.row.dir === 'in');
      if (!out || !inn || out === inn) { showToast('要从输出那一行拖到输入那一行（顶层引脚也是一头）'); return; }
      const key = tab === 'rb' ? 'rb_conns' : 'dft_conns';
      const list = (spec[key] ?? []) as SigLink[];
      if (list.some((c) => c.from === out.row.id && c.to === inn.row.id)) { showToast('这条连线已经写在 soc.yaml 里了', 'info'); return; }
      // 一个接收端只能接一根线。已经被显式连线占住的不能接；只是同名自动连上的可以（显式的优先，会替掉自动的）。
      // 顶层引脚那一头不看：它可能同时是别的视图里导出的引脚，交给后端判断。
      const taken = inn.node.kind !== 'pin' && list.some((c) => c.from === inn.row.id || c.to === inn.row.id);
      if (taken) { showToast(`${inn.row.id} 已经连着一条显式连线，先把它删掉`); return; }
      const same = sigData?.edges.some((e) => e.auto && e.from === out.row.id && e.to === inn.row.id);
      if (same) { showToast('这两个端口已经同名自动连上了，不用再连', 'info'); return; }
      commit({ ...spec, [key]: [...list, { from: out.row.id, to: inn.row.id }] });
      return;
    }
    if (tab === 'dbg' || tab === 'io') {
      const ip = [A, B].find((x) => x.node.kind === 'ip');
      if (!top || !ip) { showToast('从 IP 的信号那一行拖到顶层引脚（箭头）上：换到这根引脚'); return; }
      const pin = top.row.label;
      if (tab === 'dbg') {
        const list = (spec.dbg ?? []).filter((x) => x.pin !== pin && x.src !== ip.row.id);
        commit({ ...spec, dbg: [...list, { src: ip.row.id, pin, group: top.row.group || undefined }] });
      } else {
        const list = (spec.io ?? []).filter((x) => x.pad !== pin && x.src !== ip.row.id);
        commit({ ...spec, io: [...list, { pad: pin, src: ip.row.id, group: top.row.group || undefined }] });
      }
      setSigSel(NO_SIG_SEL);
    }
  }, [rowMap, tab, sigData, commit, showToast]);

  /** 信号视图里按 Delete：删掉选中的那条连线 / 维测 / IO 条目。同名自动连上的线不是 soc.yaml 里写的，删不掉。 */
  const sigDel = () => {
    const s = sigSel;
    const spec = dataRef.current;
    const pickedRow = s.row ? rowMap.get(s.row) : undefined;
    if (tab === 'rb' || tab === 'dft') {
      const key = tab === 'rb' ? 'rb_conns' : 'dft_conns';
      const list = (spec[key] ?? []) as SigLink[];
      const edge = s.edge ? sigData?.edges.find((e) => e.id === s.edge) : undefined;
      const id = pickedRow?.row.id;
      // 选中的是一条线：删它（两端写反了的也算）；选中的是一行：删掉连在它上面的所有显式连线
      const drop = list.filter((c) => (edge
        ? (c.from === edge.from && c.to === edge.to) || (c.from === edge.to && c.to === edge.from)
        : !!id && (c.from === id || c.to === id)));
      if (!drop.length) {
        const auto = edge?.auto || (pickedRow && sigData?.edges.some((e) => e.auto && (e.from === id || e.to === id)));
        showToast(auto ? '这根线是同名自动连上的，删不掉：要断开就改端口名，或者给它显式连到别处' : '这里没有 soc.yaml 里显式写的连线', 'info');
        return;
      }
      commit({ ...spec, [key]: list.filter((c) => !drop.includes(c)) });
    } else if (tab === 'dbg' || tab === 'io') {
      if (!pickedRow) return;
      const onPin = pickedRow.node.kind === 'pin';
      const isIt = (ref: string, pin?: string) => (onPin ? pin === pickedRow.row.label : ref === pickedRow.row.id);
      if (tab === 'dbg') {
        const list = (spec.dbg ?? []).filter((x) => !isIt(x.src, x.pin));
        if (list.length === (spec.dbg ?? []).length) { showToast(onPin ? '这根引脚不是维测引脚' : '这个信号没有引出去做维测', 'info'); return; }
        commit({ ...spec, dbg: list });
      } else {
        const list = (spec.io ?? []).filter((x) => !isIt(x.src, x.pad));
        if (list.length === (spec.io ?? []).length) { showToast(onPin ? '这根引脚不是 IO PAD' : '这个端口没有走 IO', 'info'); return; }
        commit({ ...spec, io: list });
      }
    } else showToast('这个视图里没有可删的东西（时钟复位在右边的"属性"里改）', 'info');
    setSigSel(NO_SIG_SEL);
  };

  // ---------------------------------------------------------------- React Flow 的节点和连线
  // React Flow 在这里是"受控"的：尺寸、选择这些改动不会自己生效，只通过下面两个回调通知出来，
  // 要由我们应用到自己的状态上，再经 nodes / edges 传回去。
  const multiActive = useStore((s) => s.multiSelectionActive);
  const multi = useRef(multiActive);
  multi.current = multiActive;
  /** 把选择改动合并成一组 id：按着 Ctrl 多选时在原有选择上增减，否则就是新的选择。 */
  const pickedIds = (old: string[], changes: { id: string; selected: boolean }[]) => {
    if (!multi.current) return changes.filter((c) => c.selected).map((c) => c.id);
    let nodes = [...old];
    for (const c of changes) {
      nodes = nodes.filter((x) => x !== c.id);
      if (c.selected) nodes.push(c.id);
    }
    return nodes;
  };
  const onNodesChange = useCallback<OnNodesChange<SocRFNode>>((changes) => {
    for (const c of changes) if (c.type === 'dimensions' && c.dimensions) measured.current.set(c.id, c.dimensions);
    const sel = changes.flatMap((c) => (c.type === 'select' ? [c] : []));
    if (sel.length) setSel((old) => { const nodes = pickedIds(old.nodes, sel); return sameIds(old.nodes, nodes) ? old : { nodes, edges: old.edges }; });
  }, []);
  const onEdgesChange = useCallback<OnEdgesChange<SocRFEdge>>((changes) => {
    const sel = changes.flatMap((c) => (c.type === 'select' ? [c] : []));
    if (sel.length) setSel((old) => { const edges = pickedIds(old.edges, sel); return sameIds(old.edges, edges) ? old : { nodes: old.nodes, edges }; });
  }, []);

  const selNode = sel.nodes[0], selEdge = sel.edges[0];
  // 在画布上选中了东西就切到"属性"页（像 Vivado：点一个对象，右边看它的属性）。
  // 从大纲 / 地址表里点一行只是定位，右边停在原来的页，不然点一行面板就跳走了。
  const keepTab = useRef(false);
  useEffect(() => {
    if (!(selNode || selEdge)) return;
    if (keepTab.current) { keepTab.current = false; return; }
    setRightTab('props');
  }, [selNode, selEdge]);
  const pickFrom = (s: Sel) => {
    const now = selRef.current;
    if (s.nodes[0] !== now.nodes[0] || s.edges[0] !== now.edges[0]) keepTab.current = true;   // 选择没变的话上面那个 effect 不会跑，也就不用留标记
    setSel(s);
  };
  const rfNodes: SocRFNode[] = useMemo(() => (view?.nodes ?? []).map((n) => ({
    id: n.id, type: 'soc' as const, position: pos[n.id] ?? { x: 40, y: 40 }, selected: sel.nodes.includes(n.id),
    measured: measured.current.get(n.id),      // 带上量好的尺寸：重建对象时节点不会先藏起来再出现
    data: {
      node: n, dragging: connecting?.from.id ?? null, canTarget: connecting?.valid ?? [],
      picked: picked.map((p) => p.id), onPick,
    } satisfies SocNodeData,
    // eslint-disable-next-line react-hooks/exhaustive-deps
  })), [view, pos, sel.nodes, connecting, picked]);

  const zoom = useStore((s) => s.transform[2]);
  const rfEdges: SocRFEdge[] = useMemo(() => {
    const nodesById = new Map((view?.nodes ?? []).map((n) => [n.id, n]));
    const list = (view?.edges ?? []).filter((e) => ports.has(e.m) && ports.has(e.s)).map((e: SocEdgeView) => ({
      id: e.id, type: 'soc' as const, source: nodeIdOf(e.m), target: nodeIdOf(e.s),
      sourceHandle: e.m, targetHandle: e.s, selected: sel.edges.includes(e.id),
      markerEnd: { type: MarkerType.ArrowClosed, color: famColorOf(e.kind, e.proto), width: 18, height: 18 },
      data: { edge: e, onSelect: () => setSel({ nodes: [], edges: [e.id] }), labelDy: 0 } satisfies SocEdgeData,
    }));
    // 同一条竖直段上的标签上下错开：两条平行的连线，中点常常是重合的
    const byCol = new Map<number, { data: SocEdgeData; natural: number; y: number }[]>();
    for (const ed of list) {
      const col = Math.round(((pos[ed.source]?.x ?? 0) + (pos[ed.target]?.x ?? 0)) / 2);
      const natural = (anchorY(nodesById.get(ed.source), ed.sourceHandle!) + (pos[ed.source]?.y ?? 0)
        + anchorY(nodesById.get(ed.target), ed.targetHandle!) + (pos[ed.target]?.y ?? 0)) / 2;
      if (!byCol.has(col)) byCol.set(col, []);
      byCol.get(col)!.push({ data: ed.data, natural, y: natural });
    }
    const minGap = 34 / (zoom || 1);          // 标签在屏幕上的大小不变，所以按缩放换算
    for (const rows of byCol.values()) {
      rows.sort((p, q) => p.natural - q.natural);
      rows.forEach((r, i) => { if (i) r.y = Math.max(r.y, rows[i - 1].y + minGap); });
      for (let i = rows.length - 2; i >= 0; i--) rows[i].y = Math.min(rows[i].y, rows[i + 1].y - minGap);
      rows.forEach((r) => { r.data.labelDy = r.y - r.natural; });
    }
    return list;
  }, [view, ports, sel.edges, pos, zoom]);

  const locate = (d: Diag) => {
    const w = d.where ?? {};
    // 说的是信号视图里的东西（一根信号线 / 一根顶层引脚）：切到那个视图，选中那一行
    if (SIG_CODE.test(d.code) && view?.views) {
      const rowRef = w.inst && w.port ? `${w.inst}.${w.port}` : '';
      const pinRef = w.pin ? `top:${w.pin}` : '';
      for (const [t, vd] of Object.entries(view.views)) {
        const n = vd.nodes.find((x) => x.rows.some((r) => r.id === rowRef || (pinRef && r.id === pinRef)));
        if (!n) continue;
        const r = n.rows.find((x) => x.id === rowRef || (pinRef && x.id === pinRef));
        if (!r) continue;
        switchTab(t as TabId);
        setSigSel({ node: n.id, row: r.id, edge: '' });
        setRightTab('props');
        return;
      }
    }
    const node = view?.nodes.find((n) => n.id === w.inst || n.id === w.ext)
      ?? (w.ip ? view?.nodes.find((n) => n.kind === 'ip' && n.ip === w.ip) : undefined);
    if (node && tabRef.current !== 'bus') switchTab('bus');       // 模块只画在总线画布上
    if (w.conn && view?.edges.some((e) => e.id === w.conn)) { if (tabRef.current !== 'bus') switchTab('bus'); setSel({ nodes: [], edges: [w.conn] }); }
    else if (node) setSel({ nodes: [node.id], edges: [] });
    else if (w.pin) showToast(`这条诊断说的是顶层引脚 ${w.pin}，见控制台的"顶层引脚"`, 'info');
    else if (w.file) showToast(`出错的是文件 ${w.file}`, 'info');
  };

  const relayout = () => {
    if (!view) return;
    if (tab !== 'bus') { setSigEpoch((e) => e + 1); return; }   // 信号画布重新挂一遍 = 回到后端算好的分列布局，挂上以后自己适应窗口
    setPos(autoLayout(view));
    window.setTimeout(() => { void fitView({ padding: 0.12, duration: 300 }); }, 60);
  };

  const openYaml = () => { setYamlText(yaml); setModal('yaml'); };
  const focusPath = () => { pathRef.current?.focus(); pathRef.current?.select(); };

  const showFile = async (f: string) => {
    const r = await api.file(f);
    if (r.ok) { setFile({ name: f, text: r.text ?? '' }); setModal('file'); } else showToast(r.msg ?? '读不到文件');
  };

  /** 控制台里输入的命令：和菜单 / 按钮是同一套动作，只是多了回显。 */
  const exec = (raw: string) => {
    const [c0, ...rest] = raw.trim().split(/\s+/);
    const c = (c0 ?? '').toLowerCase();
    const arg = rest.join(' ').replace(/^"|"$/g, '').trim();
    const goTab = (tab: CTab) => setGoto({ tab, n: ++gotoN.current });
    switch (c) {
      case 'help': case '?': case '帮助':
        HELP.split('\n').forEach((t) => say('info', t));
        break;
      case 'validate': case '校验': case 'v': void run('validate', { data: dataRef.current }); break;
      case 'build': case '生成': case 'b': void run('build', { data: dataRef.current }); break;
      case 'check': case '检查': case 'c': void run('check', { data: dataRef.current }); break;
      case 'layout': case '自动布局': relayout(); say('info', tab === 'bus' ? '已按连线分层重新布局' : '已回到按列排的布局'); break;
      case 'fit': case '适应窗口': fitAll(); break;
      case 'open': case '打开':
        if (!arg) say('err', '用法：open <soc.yaml 的路径>');
        else void open(arg);
        break;
      case 'save': case '保存': void save(); break;
      case 'new': case '新建': fresh(); break;
      case 'undo': case '撤销': undo(); break;
      case 'theme': case '主题': {
        const dark = arg === 'dark' || arg === '深色';
        applyTheme(dark ? 'dark' : 'light');
        say('info', `主题：${dark ? '深色' : '浅色'}`);
        break;
      }
      case 'clear': case '清空': setLog([]); break;
      case 'diag': case '诊断': goTab('diag'); break;
      case 'out': case '结果': goTab('out'); break;
      case 'pins': case '引脚': goTab('pins'); break;
      default: say('err', `不认识的命令：${raw}（输入 help 看可用命令）`);
    }
  };

  // 快捷键：删除 / Ctrl+S 保存 / Ctrl+Z 撤销 / Ctrl+O 打开 / Esc 取消点选
  const sigSelRef = useRef(sigSel);
  sigSelRef.current = sigSel;
  const keys = useRef({ del, sigDel, save, undo, focusPath });
  keys.current = { del, sigDel, save, undo, focusPath };
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT' || t.isContentEditable)) return;
      if (e.key === 'Escape') { setPicked([]); setSel(NO_SEL); setSigSel(NO_SIG_SEL); return; }
      const ctrl = e.ctrlKey || e.metaKey;
      if (e.key === 'Delete' || e.key === 'Backspace') {
        // 总线视图删画布上选中的模块 / 连线；信号视图删选中的那根线（总线上的选择在这里看不见，不能被误删）
        if (tabRef.current === 'bus') {
          if (selRef.current.nodes.length || selRef.current.edges.length) { e.preventDefault(); keys.current.del(); }
        } else if (sigSelRef.current.row || sigSelRef.current.edge) {
          e.preventDefault(); keys.current.sigDel();
        }
      } else if (ctrl && e.key.toLowerCase() === 's') { e.preventDefault(); void keys.current.save(); }
      else if (ctrl && e.key.toLowerCase() === 'z' && !e.shiftKey) { e.preventDefault(); keys.current.undo(); }
      else if (ctrl && e.key.toLowerCase() === 'o') { e.preventDefault(); keys.current.focusPath(); }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const errs = view?.errors ?? 0, warns = view?.warnings ?? 0;
  const tabName = view?.project ?? data.project ?? '未命名';

  const menus: Menu[] = [
    { label: '文件', items: [
      { label: '打开…', shortcut: 'Ctrl+O', action: focusPath },
      { label: '保存', shortcut: 'Ctrl+S', action: () => void save() },
      'sep',
      { label: '新建', action: fresh },
      'sep',
      { label: '编辑 YAML…', action: openYaml },
    ] },
    { label: '工程', items: [
      { label: '校验', disabled: busy, action: () => void run('validate', { data: dataRef.current }) },
      { label: '生成', disabled: busy, action: () => void run('build', { data: dataRef.current }) },
      { label: '检查', disabled: busy, action: () => void run('check', { data: dataRef.current }) },
      'sep',
      ...projects.map((p) => ({ label: `打开示例 ${p.name}`, action: () => void open(p.path) })),
    ] },
    { label: '视图', items: [
      { label: '自动布局', action: relayout },
      { label: '适应窗口', action: fitAll },
      { label: '放大', action: () => zoomStep(1) },
      { label: '缩小', action: () => zoomStep(-1) },
      'sep',
      ...TABS.map((t) => ({ label: `${t.label}视图`, checked: tab === t.id, action: () => switchTab(t.id) })),
      'sep',
      { label: '浅色主题', checked: theme === 'light', action: () => applyTheme('light') },
      { label: '深色主题', checked: theme === 'dark', action: () => applyTheme('dark') },
      'sep',
      { label: '显示控制台', checked: bottomOpen, action: () => setBottomOpen(!bottomOpen) },
      { label: '显示小地图', checked: showMini, action: () => setShowMini(!showMini) },
    ] },
    { label: '帮助', items: [
      { label: '操作说明…', action: () => setModal('help') },
      'sep',
      { label: '关于 soc_builder…', action: () => setModal('about') },
    ] },
  ];

  return (
    <div className={`app ${bottomOpen ? '' : 'nobottom'}`}>
      <MenuBar menus={menus} />

      <div className="toolbar">
        <Tb icon="folderOpen" title="打开上面路径的设计（Ctrl+O）" onClick={() => path.trim() && void open(path.trim())} />
        <Tb icon="save" title="保存（Ctrl+S）" onClick={() => void save()} />
        <Tb icon="filePlus" title="新建：从只带时钟复位的新设计开始" onClick={fresh} />
        <Tb icon="undo" title="撤销（Ctrl+Z）" onClick={undo} />
        <span className="sep" />
        <Tb icon="check" title="校验设计描述" disabled={busy} onClick={() => void run('validate', { data: dataRef.current })} />
        <Tb icon="fileCode" title="生成顶层和文档" disabled={busy} onClick={() => void run('build', { data: dataRef.current })} />
        <Tb icon="shield" title="生成之后用 pyslang 详细化，要求 0 错误" disabled={busy} onClick={() => void run('check', { data: dataRef.current })} />
        <span className="sep" />
        <Tb icon="network" title="自动布局：按连线分层排一下" onClick={relayout} />
        <Tb icon="code" title="直接编辑 soc.yaml" onClick={openYaml} />
        <span className="grow" />
        <span className="in-wrap">
          <Icon name="fileText" size={14} />
          <input ref={pathRef} className="in path" value={path} placeholder="soc.yaml 的路径" spellCheck={false}
                 title="soc.yaml 的路径，回车打开"
                 onChange={(e) => setPath(e.target.value)}
                 onKeyDown={(e) => { if (e.key === 'Enter') void open((e.target as HTMLInputElement).value.trim()); }} />
        </span>
        <select className="in proj" value="" title="打开一个示例工程" onChange={(e) => { if (e.target.value) void open(e.target.value); }}>
          <option value="">示例工程…</option>
          {projects.map((p) => <option key={p.path} value={p.path}>{p.name} — {p.title}</option>)}
        </select>
        {busy && <span className="busy"><span className="spinner" />{STAGE_NAME[stage] ?? stage}中…</span>}
        {!busy && result && (
          <span className={`st ${result.ok ? 'ok' : 'bad'}`}
                title={result.diags.filter((d) => d.level === 'error').map((d) => d.msg).join('\n')}>
            {STAGE_NAME[result.stage] ?? result.stage}{result.ok ? '通过' : `没通过（${result.errors} 个错误）`}
          </span>
        )}
        <Tb icon={theme === 'dark' ? 'sun' : 'moon'} title={theme === 'dark' ? '切到浅色主题' : '切到深色主题'}
            onClick={() => applyTheme(theme === 'dark' ? 'light' : 'dark')} />
      </div>

      <aside className="side left">
        <section className="pane flownav">
          <FlowNav busy={busy} stage={stage} last={lastRun} valid={view ? { errs, warns } : null}
                   onOpen={focusPath} onSave={() => void save()} onNew={fresh} onYaml={openYaml}
                   onRun={(st) => void run(st, { data: dataRef.current })} onLayout={relayout} onFit={fitAll}
                   onOut={() => setGoto({ tab: 'out', n: ++gotoN.current })} />
        </section>
        <section className="pane sources">
          <Sources catalog={catalog} q={palQ} onQ={setPalQ} extForm={extForm} onExtForm={setExtForm}
                   onAddExt={addExt} onAdd={addFromLibrary} />
        </section>
      </aside>

      <section className="work">
        <div className="etabs">
          <div className={`etab ${dirty ? 'dirty' : ''}`} title={path || '还没有保存到文件'}>
            <Icon name="network" size={13} />
            <span>{tabName}</span>
            <span className="dim">— 画布（{view?.top ?? data.top ?? 'soc_top'}）</span>
            {dirty && <span className="dirty-dot" title="有未保存的修改" />}
          </div>
          {/* 视图切换：总线 + 6 个信号视图（同一个顶层的不同视角） */}
          <div className="vseg" role="tablist">
            {TABS.map((t) => (
              <button key={t.id} role="tab" aria-selected={tab === t.id} className={`vbtn ${tab === t.id ? 'on' : ''}`}
                      title={t.tip} onClick={() => switchTab(t.id)}>{t.label}</button>
            ))}
          </div>
          <span className="grow" />
          <div className="ctools">
            <Tb icon="check" title="校验设计描述" disabled={busy} onClick={() => void run('validate', { data: dataRef.current })} />
            <Tb icon="network" title={tab === 'bus' ? '自动布局' : '回到按列排的布局'} onClick={relayout} />
            <Tb icon="fit" title="适应窗口" onClick={fitAll} />
            <span className="sep" />
            <Tb icon="zoomOut" title="缩小" onClick={() => zoomStep(-1)} />
            <span className="zoom">{Math.round((tab === 'bus' ? zoom : sigZoom) * 100)}%</span>
            <Tb icon="zoomIn" title="放大" onClick={() => zoomStep(1)} />
          </div>
        </div>
        <div className="canvas"
             onDragOver={(e) => e.preventDefault()}
             onDrop={(e) => {
               e.preventDefault();
               const ip = e.dataTransfer.getData('text/plain');
               if (!ip) return;
               // 位置是总线画布的事：信号视图里不能拖放（双击 IP 库里的名字照样能加，哪个视图都行）
               if (tab !== 'bus') { showToast('IP 要拖到「总线」视图的画布上；或者双击 IP 库里的名字（哪个视图都能加）', 'info'); return; }
               addIp(ip, screenToFlowPosition({ x: e.clientX - 130, y: e.clientY - 24 }));
             }}>
          {tab === 'bus' && (
          <ReactFlow
            nodes={rfNodes} edges={rfEdges} nodeTypes={nodeTypes} edgeTypes={edgeTypes}
            onConnect={onConnect} isValidConnection={isValidConnection}
            onConnectStart={onConnectStart} onConnectEnd={onConnectEnd}
            onNodesChange={onNodesChange} onEdgesChange={onEdgesChange}
            onNodeDragStop={(_, n) => setPos((p) => ({ ...p, [n.id]: n.position }))}
            onPaneClick={() => setPicked([])}
            connectionLineType={ConnectionLineType.SmoothStep}
            connectionLineStyle={{ stroke: 'var(--accent)', strokeWidth: 2, strokeDasharray: '6 4' }}
            deleteKeyCode={null} minZoom={0.12} maxZoom={2.5}
          >
            <Background gap={24} size={1.5} />
            {showMini && <MiniMap pannable zoomable nodeColor={miniColor} style={{ width: 160, height: 104 }} />}
            <FlowPanel position="top-left" className="legend-panel">
              从主口引脚拖到从口引脚 = 整组连接 · 点连线看逐信号表 · APB / AHB 可先点选多个从口再点主口
            </FlowPanel>
          </ReactFlow>
          )}
          {tab !== 'bus' && sigData && (
            <SigView key={`${tab}:${sigEpoch}`} data={sigData} sel={sigSel} showMini={showMini}
                     onReady={(i) => { sigInst.current = i; }} onZoom={setSigZoom}
                     onRow={(n, r) => setSigSel({ node: n.id, row: r.id, edge: '' })}
                     onEdge={(id) => setSigSel({ node: '', row: '', edge: id })}
                     onClear={() => setSigSel(NO_SIG_SEL)}
                     onLink={sigLink} />
          )}
          {tab !== 'bus' && !sigData && <div className="hint pad">这个视图还没有数据，先校验一下设计。</div>}
          {tab === 'bus' && picked.length > 0 && (
            <div className="picked-tip">已点选 {picked.length} 个从口：点一个同族主口就一次连上（Esc 取消）</div>
          )}
        </div>
      </section>

      <aside className="side right">
        <div className="rtabs">
          {tab === 'bus' && (
            <>
              <RTab on={rightTab === 'outline'} icon="tree" label="大纲" onClick={() => setRightTab('outline')} />
              <RTab on={rightTab === 'props'} icon="sliders" label="属性" onClick={() => setRightTab('props')} />
              <RTab on={rightTab === 'addr'} icon="table" label="地址表" onClick={() => setRightTab('addr')} />
            </>
          )}
          {tab !== 'bus' && <RTab on icon="sliders" label="属性" onClick={() => undefined} />}
        </div>
        <div className={`rbody ${rightTab === 'props' || tab !== 'bus' ? 'inspector' : ''}`}>
          {tab === 'bus' && rightTab === 'outline' && <Outline view={view} sel={sel} onSelect={pickFrom} />}
          {tab === 'bus' && rightTab === 'props' && (
            <Inspector spec={data} view={view} catalog={catalog} sel={{ node: selNode, edge: selEdge }}
                       onChange={commit} onDelete={del} onToast={showToast} />
          )}
          {tab === 'bus' && rightTab === 'addr' && (
            <AddrTable addr={view?.addr ?? []} selEdge={selEdge} onPick={(tag) => pickFrom({ nodes: [], edges: [tag] })} />
          )}
          {tab !== 'bus' && (
            <SigInspector spec={data} view={view} tab={tab} sel={sigSel} onChange={commit} onToast={showToast} />
          )}
        </div>
      </aside>

      {bottomOpen && (
        <div className="console">
          <Console view={view} result={result} goto={goto} onLocate={locate} onShowFile={(f) => void showFile(f)}
                   log={log} onCommand={exec} onCollapse={() => setBottomOpen(false)} />
        </div>
      )}

      <div className="status">
        <span className={`dirty ${dirty ? 'on' : ''}`}><Icon name="fileText" size={13} />{path || '（未保存的设计）'}{dirty ? ' · 未保存' : ''}</span>
        <span className="grow" />
        {view ? (
          <>
            <span className={`dot ${errs ? 'e' : ''}`}>{errs} 个错误</span>
            <span className={`dot ${warns ? 'w' : ''}`}>{warns} 个警告</span>
          </>
        ) : (
          <span>还没有校验结果</span>
        )}
        {!bottomOpen && <button className="link" onClick={() => setBottomOpen(true)}>展开控制台</button>}
      </div>

      {toast && <div className={`toast ${toast.kind}`}>{toast.msg}</div>}

      {modal === 'yaml' && (
        <div className="overlay" onClick={() => setModal(null)}>
          <div className="dialog" onClick={(e) => e.stopPropagation()}>
            <div className="dlg-h">编辑 soc.yaml
              <span className="grow" />
              <button className="btn primary" onClick={() => { setModal(null); void run('validate', { yaml: yamlText }); }}>应用</button>
              <button className="btn" onClick={() => setModal(null)}>取消</button>
            </div>
            <textarea className="in yaml" value={yamlText} onChange={(e) => setYamlText(e.target.value)} spellCheck={false} />
          </div>
        </div>
      )}
      {modal === 'file' && (
        <div className="overlay" onClick={() => setModal(null)}>
          <div className="dialog wide" onClick={(e) => e.stopPropagation()}>
            <div className="dlg-h">{file.name}
              <span className="grow" />
              <button className="btn" onClick={() => void navigator.clipboard?.writeText(file.text)}>复制</button>
              <button className="btn" onClick={() => setModal(null)}>关闭</button>
            </div>
            <pre className="filepre">{file.text}</pre>
          </div>
        </div>
      )}
      {modal === 'help' && (
        <div className="overlay" onClick={() => setModal(null)}>
          <div className="dialog" onClick={(e) => e.stopPropagation()}>
            <div className="dlg-h">操作说明<span className="grow" /><button className="btn" onClick={() => setModal(null)}>关闭</button></div>
            <pre className="filepre help">{HELP}</pre>
          </div>
        </div>
      )}
      {modal === 'about' && (
        <div className="overlay" onClick={() => setModal(null)}>
          <div className="dialog" onClick={(e) => e.stopPropagation()}>
            <div className="dlg-h">关于 soc_builder<span className="grow" /><button className="btn" onClick={() => setModal(null)}>关闭</button></div>
            <pre className="filepre help">{`soc_builder — SoC 顶层集成工具

IP 库（空壳 .v + YAML 描述）+ soc.yaml 设计描述 → 顶层 Verilog、地址表、连线文档。
引擎：Python（PyYAML + pyslang）；界面：React + React Flow。
后端只监听 127.0.0.1，和命令行（python -m socgen）用的是同一套引擎。`}</pre>
          </div>
        </div>
      )}
    </div>
  );
}

function Tb({ icon, title, onClick, disabled }: { icon: IconName; title: string; onClick: () => void; disabled?: boolean }) {
  return <button className="tb" title={title} onClick={onClick} disabled={disabled}><Icon name={icon} size={16} /></button>;
}

function RTab({ on, icon, label, onClick }: { on: boolean; icon: IconName; label: string; onClick: () => void }) {
  return <button className={`rtab ${on ? 'on' : ''}`} onClick={onClick}><Icon name={icon} size={14} />{label}</button>;
}
