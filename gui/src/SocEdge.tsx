/** 画布上的连线：一条成组连接。标签写协议和两端版本；有警告 / 错误时带记号。 */
import { BaseEdge, EdgeLabelRenderer, getSmoothStepPath } from '@xyflow/react';
import type { Edge, EdgeProps } from '@xyflow/react';
import type { SocEdge } from './types';
import { famColorOf, famOf, hex, VER } from './util';

export type SocEdgeData = { edge: SocEdge; onSelect?: () => void; labelDy?: number };
export type SocRFEdge = Edge<SocEdgeData, 'soc'>;

export function SocEdge({ id, sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition, markerEnd, data, selected }: EdgeProps<SocRFEdge>) {
  const [path, lx, ly] = getSmoothStepPath({
    sourceX, sourceY, sourcePosition, targetX, targetY, targetPosition, borderRadius: 12,
  });
  const e = data!.edge;
  const color = famColorOf(e.kind, e.proto);
  const bad = e.level === 'error';
  const warn = e.level === 'warning';
  return (
    <>
      <BaseEdge
        id={id}
        path={path}
        markerEnd={markerEnd}
        style={{ stroke: color, strokeWidth: selected ? 3.2 : 2.2, strokeDasharray: bad ? '7 4' : undefined }}
      />
      <EdgeLabelRenderer>
        <div
          className={`elabel f-${famOf(e.kind, e.proto)} ${selected ? 'sel' : ''} ${bad ? 'bad' : warn ? 'warn' : ''}`}
          style={{ transform: `translate(-50%, -50%) translate(${lx}px, ${ly + (data?.labelDy ?? 0)}px)` }}
          title={`${e.m} → ${e.s}${e.note ? `\n${e.note}` : ''}`}
          onClick={(ev) => { ev.stopPropagation(); data?.onSelect?.(); }}
        >
          <span className="l1">
            <span>{e.title}</span>
            {!e.same && <span className="e">{VER[e.pm ?? ''] ?? e.pm} → {VER[e.ps ?? ''] ?? e.ps}</span>}
            {bad && <span className="e mark">✕</span>}
            {!bad && warn && <span className="e mark">⚠</span>}
          </span>
          {e.kind === 'shared' && e.base != null && (
            <span className="e">@ {hex(e.base)}{e.auto ? ' 自动' : ''}</span>
          )}
          {e.window && <span className="e">窗口 {hex(e.window[0])}</span>}   {/* 大小在属性面板里 */}
        </div>
      </EdgeLabelRenderer>
    </>
  );
}
