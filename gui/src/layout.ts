/** 自动布局：按连线分层，主设备在左、从设备在右；同一层的节点竖着排。
 *
 *  节点的尺寸写死在这里，和 css 里的 .soc（IP 卡片）/ .ext-tag（外部引脚组的端口标签）对应：
 *  画布靠它知道新节点该排多高、某个接口的锚点离节点顶部多远。改 css 的尺寸要一起改这里。 */
import type { SNode, View } from './types';

export interface XY { x: number; y: number }

const COL_W = 252;          // IP 卡片的宽度（css 里 .soc 的宽度）
const GAP_X = 150;          // 列之间留出放连线标签的地方
const GAP_Y = 34;
/** 相邻两列的间距：卡片宽度 + 放标签的地方。 */
export const COL_STEP = COL_W + GAP_X;

// ---- 节点的尺寸（px）----
const HEAD_H = 52;          // IP 卡片的头：1px 边框 + 51
const ROW_H = 27;           // 每个接口一行
const PAD_TOP = 6;          // 主体上下的留白
const PAD_BOTTOM = 7;
const NOTE_H = 28;          // 备注一行
const EXT_H = 52;           // 外部引脚组的端口标签

/** 节点在画布上的高度：新节点排在已有节点下面、自动布局时用。 */
export const heightOf = (n: SNode): number =>
  n.kind === 'ext' ? EXT_H
    : HEAD_H + PAD_TOP + PAD_BOTTOM + Math.max(1, n.ports.length) * ROW_H + (n.note ? NOTE_H : 0) + 1;

/** 接口锚点到节点顶部的距离（外部引脚组只有正中那一个锚点）。 */
export const anchorY = (n: SNode | undefined, portId: string): number => {
  if (!n) return HEAD_H;
  if (n.kind === 'ext') return EXT_H / 2;
  const row = Math.max(0, n.ports.findIndex((q) => q.id === portId));
  return HEAD_H + PAD_TOP + ROW_H / 2 + row * ROW_H;
};

export function autoLayout(view: View): Record<string, XY> {
  const nodes = view.nodes;
  const ids = new Set(nodes.map((n) => n.id));
  const succ = new Map<string, string[]>(nodes.map((n) => [n.id, [] as string[]]));
  const indeg = new Map<string, number>(nodes.map((n) => [n.id, 0]));
  const linked = new Set<string>();
  for (const e of view.edges) {
    const a = e.m.includes('.') ? e.m.split('.')[0] : e.m;
    const b = e.s.includes('.') ? e.s.split('.')[0] : e.s;
    if (ids.has(a) && ids.has(b) && a !== b) {
      succ.get(a)!.push(b);
      indeg.set(b, (indeg.get(b) ?? 0) + 1);
      linked.add(a);
      linked.add(b);
    }
  }
  const level = new Map<string, number>(nodes.map((n) => [n.id, 0]));
  const queue = nodes.filter((n) => !indeg.get(n.id)).map((n) => n.id);
  const seen = new Set(queue);
  while (queue.length) {
    const u = queue.shift()!;
    for (const v of succ.get(u)!) {
      level.set(v, Math.max(level.get(v) ?? 0, (level.get(u) ?? 0) + 1));
      const d = (indeg.get(v) ?? 0) - 1;
      indeg.set(v, d);
      if (d <= 0 && !seen.has(v)) {
        seen.add(v);
        queue.push(v);
      }
    }
  }
  let maxLevel = 0;
  level.forEach((l) => { maxLevel = Math.max(maxLevel, l); });
  const cols = new Map<number, SNode[]>();
  for (const n of nodes) {
    let l = level.get(n.id) ?? 0;
    if (!linked.has(n.id)) l = 0;               // 没有连线的节点（时钟复位、新拖进来的）放最左边
    maxLevel = Math.max(maxLevel, l);
    if (!cols.has(l)) cols.set(l, []);
    cols.get(l)!.push(n);
  }
  const pos: Record<string, XY> = {};
  // 有连线的层数从左往右排；"没有连线"的那一层紧挨着最后一层，避免留一大段空白
  const layers = [...cols.keys()].sort((a, b) => a - b);
  const xOf = new Map<number, number>();
  let x = 0;
  for (const l of layers) {
    xOf.set(l, x);
    x += COL_STEP;
  }
  cols.forEach((list, l) => {
    list.sort((a, b) => a.id.localeCompare(b.id));
    const total = list.reduce((s, n) => s + heightOf(n), 0) + GAP_Y * (list.length - 1);
    let y = -total / 2;
    for (const n of list) {
      pos[n.id] = { x: xOf.get(l) ?? 0, y };
      y += heightOf(n) + GAP_Y;
    }
  });
  return pos;
}
