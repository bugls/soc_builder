/** 小工具：地址的写法、颜色、设计描述的不可变修改。 */
import type { Conn, Ext, Inst, Port, Spec } from './types';

/** 0x1000_0000 这样的地址（和引擎生成的文档一致）。 */
export const hex = (n: number | null | undefined): string => {
  if (n == null) return '';
  if (n < 0 || n > 0xffffffff) return String(n);
  return '0x' + (n >>> 0).toString(16).toUpperCase().padStart(8, '0').replace(/^(.{4})(.{4})$/, '$1_$2');
};
/** 大小：4KB / 64KB / 1MB / 4GB / 256B。 */
export const sizeText = (n: number | null | undefined): string => {
  if (n == null) return '';
  for (const [shift, unit] of [[30, 'GB'], [20, 'MB'], [10, 'KB']] as const) {
    if (n >= 1 << shift && n % (1 << shift) === 0) return `${n >> shift}${unit}`;
  }
  return String(n);
};
export const parseNum = (s: string): number | undefined => {
  const t = s.trim().replace(/_/g, '');
  if (!t) return undefined;
  const v = Number(t);
  return Number.isFinite(v) ? v : undefined;
};

/** 族的颜色（连线的线条和箭头用）：AXI 蓝、AHB 橙、APB 绿、自定义紫。写的是 CSS 变量，跟着浅色 / 深色主题走。 */
export const famColor: Record<string, string> = {
  axi: 'var(--axi)', ahb: 'var(--ahb)', apb: 'var(--apb)', user: 'var(--user)',
};
/** 一个接口 / 一条连线算哪个族的样式名：自定义成组接口统一算 user（紫色），其余按协议。 */
export const famOf = (kind: string, proto: string): string => (kind === 'user' ? 'user' : proto);
export const famClass = (p: { kind: string; family: string }): string => famOf(p.kind, p.family);
export const famColorOf = (kind: string, proto: string): string => famColor[famOf(kind, proto)] ?? 'var(--line-strong)';
export const VER: Record<string, string> = {
  axi3: 'AXI3', axi4: 'AXI4', axi4lite: 'AXI4-Lite', axi5: 'AXI5',
  ahb: 'AHB', ahb_lite: 'AHB-Lite', ahb5: 'AHB5', apb2: 'APB2', apb3: 'APB3', apb4: 'APB4', apb5: 'APB5',
  custom: '自定义',
};
export const CAT: Record<string, string> = {
  cpu: '处理器', mem: '存储', fabric: '互连', bridge: '桥', periph: '外设', clock: '时钟', rb: '寄存器块',
  dft: 'DFT', glue: '粘合逻辑', misc: '其它',
};

export const setInst = (s: Spec, name: string, f: (i: Inst) => Inst): Spec => ({
  ...s, instances: (s.instances ?? []).map((i) => (i.name === name ? f(i) : i)),
});
export const setExt = (s: Spec, name: string, f: (e: Ext) => Ext): Spec => ({
  ...s, external: (s.external ?? []).map((e) => (e.name === name ? f(e) : e)),
});
export const setConn = (s: Spec, idx: number, f: (c: Conn) => Conn): Spec => ({
  ...s, connections: (s.connections ?? []).map((c, i) => (i === idx ? f(c) : c)),
});
/** 连接标签（c1、c2 ...，或者写了 name）-> 在 connections 里的下标。 */
export const connIndex = (s: Spec, tag: string): number =>
  (s.connections ?? []).findIndex((c, i) => (c.name || `c${i + 1}`) === tag);

const renameRef = (ref: string, from: string, to: string) =>
  ref === from || ref.startsWith(from + '.') ? to + ref.slice(from.length) : ref;

/** 改实例 / 外部引脚组的名字：连到它上面的连线、中断去向一起改。 */
export function renameNode(s: Spec, from: string, to: string): Spec {
  const fix = (r: string) => renameRef(r, from, to);
  return {
    ...s,
    instances: (s.instances ?? []).map((i) => (i.name === from ? { ...i, name: to } : i)),
    external: (s.external ?? []).map((e) => (e.name === from ? { ...e, name: to } : e)),
    connections: (s.connections ?? []).map((c) => ({ ...c, m: fix(c.m), s: fix(c.s) })),
    irqs: (s.irqs ?? []).map((x) => ({
      ...x, src: renameRef(x.src, from, to),
      ...(x.cpu === from ? { cpu: to } : {}),
    })),
    rb_conns: (s.rb_conns ?? []).map((c) => ({ ...c, from: fix(c.from), to: fix(c.to) })),
    dft_conns: (s.dft_conns ?? []).map((c) => ({ ...c, from: fix(c.from), to: fix(c.to) })),
    dbg: (s.dbg ?? []).map((x) => ({ ...x, src: fix(x.src) })),
    io: (s.io ?? []).map((x) => ({ ...x, src: fix(x.src) })),
  };
}

/** 给新实例起一个不重复的名字：u_ + IP 名去掉示例 / lite 之类的前后缀。 */
export function uniqName(ip: string, taken: Set<string>): string {
  let base = ip.replace(/^DW_/, '').replace(/_(slave|master)_example$/, '').replace(/_example$/, '')
    .replace(/_lite$/, '').replace(/^axi4_/, '').replace(/_to_.*$/, '');
  base = 'u_' + base;
  if (!taken.has(base)) return base;
  for (let k = 2; ; k++) if (!taken.has(`${base}_${k}`)) return `${base}_${k}`;
}

/** 两个锚点能不能连：主口 -> 从口、同一种协议、从口没被占、点对点的主口不能扇出。 */
export function canJoin(a: Port, b: Port): { ok: boolean; why: string } {
  if (a.side === 'in' || b.side === 'out') return { ok: false, why: '方向不对：要从主口拖到从口' };
  if (a.proto !== b.proto) {
    const cross = a.family !== b.family;
    return { ok: false, why: cross ? `${a.title} 不能直接连 ${b.title}，中间需要一个桥 IP` : `协议不同（${a.proto} 对 ${b.proto}）` };
  }
  if (b.conn) return { ok: false, why: `从口 ${b.id} 已经连在 ${b.conn} 上了` };
  if (a.kind !== 'shared' && a.conn) {
    return { ok: false, why: `${a.title} 是点对点接口，${a.id} 已经连在 ${a.conn} 上了；扇出需要互连 IP` };
  }
  return { ok: true, why: '' };
}

/** 从 IP 的端口方向看它在节点上的位置：外部引脚组和 IP 相反（这样它总在画布的两边）。 */
export const nodeIdOf = (portRef: string) => (portRef.includes('.') ? portRef.split('.')[0] : portRef);

export function parseKv(text: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const raw of text.split('\n')) {
    const line = raw.trim();
    if (!line || line.startsWith('#')) continue;
    const k = line.indexOf(':');
    if (k < 0) continue;
    out[line.slice(0, k).trim()] = line.slice(k + 1).trim();
  }
  return out;
}
export const kvText = (v: Record<string, string> | undefined): string =>
  Object.entries(v ?? {}).map(([k, x]) => `${k}: ${x}`).join('\n');

/** 两组 id 的内容是否完全一样（不看数组本身是不是同一个）。 */
export const sameIds = (a: string[], b: string[]): boolean =>
  a.length === b.length && a.every((x, i) => x === b[i]);

/** 一行里的端口：CRG 的行把时钟和复位成组（ports = ["pclk","presetn"]），第一个是时钟、第二个是复位。 */
export function rowPorts(row: { label: string; kind: string; ports?: string[] }): { port: string; kind: string }[] {
  const ps = row.ports && row.ports.length ? row.ports : [row.label];
  if (ps.length <= 1) return [{ port: ps[0], kind: row.kind }];
  return ps.map((p, i) => ({ port: p, kind: i === 0 ? 'clk' : 'rst' }));
}

/** 只绑一个端口：value 是时钟域名，或者 "top:<顶层引脚名>"，空 = 回到 IP 默认的域。 */
export function setBind(spec: Spec, instName: string, port: string, kind: string, value: string): Spec {
  return {
    ...spec,
    instances: (spec.instances ?? []).map((i) => {
      if (i.name !== instName) return i;
      const key = kind === 'clk' ? 'clocks' : 'resets';
      const m: Record<string, string> = { ...((i as any)[key] ?? {}) };
      if (value) m[port] = value; else delete m[port];
      return { ...i, [key]: Object.keys(m).length ? m : undefined } as Inst;
    }),
  };
}

/** 绑一整行：时钟和复位成组，一起绑到同一个域（或同一个顶层引脚）。
 *  onlyPort 给定时只绑这一根（顶层引脚通常是时钟、复位各拖一次）。 */
export function bindRow(spec: Spec, instName: string, row: { label: string; kind: string; ports?: string[] },
                        value: string, onlyPort?: string): Spec {
  let s = spec;
  for (const { port, kind } of rowPorts(row)) {
    if (onlyPort && port !== onlyPort) continue;
    s = setBind(s, instName, port, kind, value);
  }
  return s;
}
