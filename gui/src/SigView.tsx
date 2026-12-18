/** 多视图画布：时钟复位 / RB_CTL / DFT / CPU 中断 / 维测 / IO。
 *
 *  每个节点是一张"信号卡片"（模块 / 顶层引脚 / CPU），每一行是一根信号；行左右两端是锚点。
 *  从一行拖到另一行 = 改 soc.yaml 里对应的那条连线（由 App 的 onLink 决定改哪一段）。
 *  节点位置先用后端算好的分列坐标，拖过以后记住拖到哪儿了。
 *
 *  每个信号画布自带一层 ReactFlowProvider（自己的一份状态），不跟总线画布共用；画布挂上以后把实例报给 App，
 *  工具条上的缩放 / 适应窗口通过它作用到当前这个画布。 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Background, Handle, MiniMap, Position, ReactFlow, ReactFlowProvider, useStore,
  type Connection, type Edge, type EdgeMouseHandler, type Node, type NodeProps, type ReactFlowInstance,
} from '@xyflow/react';
import type { SigNode, SigRow, SigViewData } from './types';
import type { XY } from './layout';

/** 信号视图里选中的东西：一行（node + row），或者一条线（edge）。 */
export interface SigSel { node: string; row: string; edge: string }
export const NO_SIG_SEL: SigSel = { node: '', row: '', edge: '' };
/** App 在工具条上要对"当前这个画布"做的操作：总线画布和信号画布都按这个形状给。 */
export interface FlowCtl {
  fitView(o?: { padding?: number; duration?: number; maxZoom?: number }): Promise<boolean>;
  zoomIn(o?: { duration?: number }): void;
  zoomOut(o?: { duration?: number }): void;
}

type SigCardData = { node: SigNode; sel: SigSel; onRow: (node: SigNode, row: SigRow) => void };
type SigRF = Node<SigCardData, 'sig'>;
type PinRF = Node<SigCardData, 'pin'>;
type SigInst = ReactFlowInstance<SigRF | PinRF, Edge>;

/** 锚点的颜色跟着方向走：输出 / 输入 / 双向。 */
const hd = (r: SigRow) => (r.dir === 'out' ? 'o' : r.dir === 'in' ? 'i' : 'b');
const DIR_NAME: Record<string, string> = { in: '输入', out: '输出', inout: '双向' };

function SigCard({ data }: NodeProps<SigRF>) {
  const n = data.node;
  return (
    <div className={`scard k-${n.kind}`}>
      <div className="scard-h">
        <div className="scard-t" title={n.title}>{n.title}</div>
        {n.sub && <div className="scard-s" title={n.sub}>{n.sub}</div>}
      </div>
      <div className="scard-b">
        {n.rows.map((r) => (
          <div key={r.id} className={`srow st-${r.state} k-${r.kind}${data.sel.row === r.id ? ' sel' : ''}`}>
            {/* 输出行只有右边的锚点，输入行只有左边的：拖不出反方向的线 */}
            {r.dir !== 'out' && <Handle type="target" position={Position.Left} id={`t|${r.id}`} className={`shd ${hd(r)}`} />}
            <button
              className="srow-l"
              onClick={(e) => { e.stopPropagation(); data.onRow(n, r); }}
              title={`${r.label}${DIR_NAME[r.dir] ? '（' + DIR_NAME[r.dir] + '）' : ''}${r.note ? ' — ' + r.note : ''}${r.group ? '（分组 ' + r.group + '）' : ''}`}
            >
              <span className="srow-name">{r.label}</span>
              {r.note && <span className="srow-note">{r.note}</span>}
              {r.group && <span className="srow-grp">{r.group}</span>}
            </button>
            {r.dir !== 'in' && <Handle type="source" position={Position.Right} id={`s|${r.id}`} className={`shd ${hd(r)}`} />}
          </div>
        ))}
        {n.rows.length === 0 && <div className="srow-empty">（没有信号）</div>}
      </div>
    </div>
  );
}

/** 顶层引脚：一支尖头朝右的箭头（不是一张卡片），一个引脚一个节点。
 *  进来 / 出去的信号都从左往右走：左边（平的那头）接进来的线，右边（尖头）接线出去的线，所以两头都有锚点。 */
function PinCard({ data }: NodeProps<PinRF>) {
  const n = data.node;
  const r = n.rows[0];
  const d = r ? hd(r) : 'b';
  return (
    <div className={`sig-pin k-${d}${r && data.sel.row === r.id ? ' sel' : ''}`}>
      <button
        className="tp-shape"
        onClick={(e) => { e.stopPropagation(); if (r) data.onRow(n, r); }}
        title={`${n.title}${DIR_NAME[r?.dir ?? ''] ? '（顶层' + DIR_NAME[r.dir] + '引脚）' : ''}${n.sub ? ' — ' + n.sub : ''}`}
      >
        <span className="tp-body">
          <span className="tp-name">{n.title}</span>
          {n.sub && n.sub !== n.title && <span className="tp-sub">{n.sub}</span>}
        </span>
      </button>
      {r && (
        <>
          <Handle type="target" position={Position.Left} id={`t|${r.id}`} className={`shd ${d}`} />
          <Handle type="source" position={Position.Right} id={`s|${r.id}`} className={`shd ${d}`} />
        </>
      )}
    </div>
  );
}

const nodeTypes = { sig: SigCard, pin: PinCard };

const EDGE_COLOR: Record<string, string> = { ok: 'var(--accent)', warn: 'var(--warn)', info: 'var(--line-strong)' };
const miniColor = (n: { data?: unknown }): string => {
  const k = (n.data as SigCardData | undefined)?.node.kind;
  return k === 'hub' ? 'var(--accent)' : k === 'cpu' ? 'var(--c-cpu)' : k === 'pin' ? 'var(--line-strong)'
    : 'var(--c-fabric)';
};

interface SigProps {
  data: SigViewData;
  sel: SigSel;
  showMini: boolean;
  onRow: (node: SigNode, row: SigRow) => void;
  onEdge: (id: string) => void;
  onClear: () => void;
  onLink: (a: string, b: string) => void;
  /** 画布挂上 / 卸下：App 用这个实例做工具条上的缩放、适应窗口。 */
  onReady: (inst: FlowCtl | null) => void;
  onZoom: (z: number) => void;
}

export function SigView(props: SigProps) {
  const { data } = props;
  const [pos, setPos] = useState<Record<string, XY>>(() => {
    const out: Record<string, XY> = {};
    data.nodes.forEach((n) => { out[n.id] = { x: n.x, y: n.y }; });
    return out;
  });
  const [inst, setInst] = useState<SigInst | null>(null);

  // 视图刷新后新出现的节点：按后端给的列坐标摆上
  useEffect(() => {
    setPos((p) => {
      let changed = false;
      const next = { ...p };
      for (const n of data.nodes) {
        if (!(n.id in next)) { next[n.id] = { x: n.x, y: n.y }; changed = true; }
      }
      return changed ? next : p;
    });
  }, [data]);

  const ready = useRef(props.onReady);
  ready.current = props.onReady;
  useEffect(() => { ready.current(inst); }, [inst]);

  // 换视图 / 节点集合变了就适配视野（节点要量完尺寸才适配得准，所以稍等一下）
  const ids = data.nodes.map((n) => n.id).join(',');
  useEffect(() => {
    const t = window.setTimeout(() => { void inst?.fitView({ padding: 0.18, duration: 240, maxZoom: 1 }); }, 80);
    return () => window.clearTimeout(t);
  }, [ids, inst]);

  // 自带一层 provider：每个信号画布有自己的一份状态。不跟总线画布共用——共用的话，
  // 刚挂上来的第一帧会读到上一个画布的节点和连线（它们要等卸载后的收尾才清掉）。
  return (
    <ReactFlowProvider>
      <SigFlow {...props} pos={pos} onDragStop={(id, p) => setPos((old) => ({ ...old, [id]: p }))} onInit={setInst} />
    </ReactFlowProvider>
  );
}

function SigFlow({ data, sel, showMini, pos, onDragStop, onRow, onEdge, onClear, onLink, onInit, onZoom }: SigProps & {
  pos: Record<string, XY>; onDragStop: (id: string, p: XY) => void; onInit: (inst: SigInst) => void;
}) {
  const rowNode = useMemo(() => {
    const m = new Map<string, string>();
    for (const n of data.nodes) for (const r of n.rows) m.set(r.id, n.id);
    return m;
  }, [data]);

  const rfNodes: (SigRF | PinRF)[] = useMemo(() => data.nodes.map((n) => ({
    id: n.id, type: n.kind === 'pin' ? ('pin' as const) : ('sig' as const),
    position: pos[n.id] ?? { x: n.x, y: n.y },
    data: { node: n, sel, onRow },
    draggable: true,
    // eslint-disable-next-line react-hooks/exhaustive-deps
  })), [data, pos, sel.row]);

  const rfEdges: Edge[] = useMemo(() => data.edges
    .filter((e) => rowNode.has(e.from) && rowNode.has(e.to))
    .map((e) => ({
      id: e.id, source: rowNode.get(e.from)!, target: rowNode.get(e.to)!,
      sourceHandle: `s|${e.from}`, targetHandle: `t|${e.to}`,
      label: e.label || undefined,
      // 同名自动连的画成虚线，和 soc.yaml 里显式写的区分开
      style: {
        stroke: EDGE_COLOR[e.level] ?? EDGE_COLOR.ok, strokeWidth: sel.edge === e.id ? 3 : 1.6,
        strokeDasharray: e.auto ? '5 4' : undefined,
      },
      labelStyle: { fontSize: 10, fill: 'var(--mute)' },
      labelBgStyle: { fill: 'var(--surface)', fillOpacity: .85 },
      labelBgPadding: [3, 1] as [number, number],
      type: 'default',
      // eslint-disable-next-line react-hooks/exhaustive-deps
    })), [data, rowNode, sel.edge]);
  const onConnect = useCallback((c: Connection) => {
    const a = (c.sourceHandle ?? '').split('|')[1];
    const b = (c.targetHandle ?? '').split('|')[1];
    if (a && b && a !== b) onLink(a, b);
  }, [onLink]);

  const onEdgeClick = useCallback<EdgeMouseHandler>((_, e) => { e.id && onEdge(e.id); }, [onEdge]);

  return (
    <ReactFlow
      nodes={rfNodes} edges={rfEdges} nodeTypes={nodeTypes}
      onInit={onInit}
      onConnect={onConnect} onEdgeClick={onEdgeClick}
      onPaneClick={onClear}
      onNodeDragStop={(_, n) => onDragStop(n.id, n.position)}
      connectionLineStyle={{ stroke: 'var(--accent)', strokeWidth: 2, strokeDasharray: '6 4' }}
      deleteKeyCode={null} minZoom={0.12} maxZoom={2.5}
    >
      <Background gap={24} size={1.5} />
      {showMini && <MiniMap pannable zoomable nodeColor={miniColor} style={{ width: 160, height: 104 }} />}
      <ZoomProbe onZoom={onZoom} />
    </ReactFlow>
  );
}

/** 把这份画布自己的缩放比例报给 App（工具条上显示的百分比）。 */
function ZoomProbe({ onZoom }: { onZoom: (z: number) => void }) {
  const z = useStore((s) => s.transform[2]);
  const report = useRef(onZoom);
  report.current = onZoom;
  useEffect(() => { report.current(z); }, [z]);
  return null;
}
