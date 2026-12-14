/** 和后端（socgen/view.py）约定的数据结构。 */

export type Level = 'error' | 'warning' | 'info';

export interface Port {
  id: string;                 // 实例.接口名，或外部引脚组名
  name: string;
  role: 'master' | 'slave';
  side: 'in' | 'out';         // 画在节点左侧还是右侧
  proto: string;              // axi / ahb / apb / user:xxx
  family: string;
  kind: 'bus' | 'shared' | 'user';
  title: string;
  profile: string;
  label: string;              // AXI4-S / AHB-Lite-M ...
  n: number;                  // 信号数
  clock: string | null;
  domain: string | null;
  addr: boolean;              // 互连主口：这条连接上可以写地址窗口
  conn: string | null;        // 用它的连接标签
  state: string;              // c3 / unused / expose / free
}

export interface IpNode {
  id: string; kind: 'ip'; ip: string; title: string; category: string; example: boolean;
  params: Record<string, string>; param_defaults: Record<string, string>; note: string;
  unused: string[]; expose: string[];
  clocks: { port: string; domain: string | null }[];
  irqs: { name: string; n: number; pin: string | null }[];
  pin_alias: Record<string, string>;
  ports: Port[];
  error?: boolean;
}

export interface ExtNode {
  id: string; kind: 'ext'; name: string; title: string; role: 'master' | 'slave';
  profile: string; proto: string; family: string; pkind: 'bus' | 'shared' | 'user'; proto_title: string;
  clock: string | null; params: Record<string, string>;
  naming: { prefix?: string; suffix?: string; style?: string };
  only: string[] | null; ties: Record<string, string>; pin_names: Record<string, string>;
  note: string; npins: number; pins: string[]; ports: Port[];
}

export type SNode = IpNode | ExtNode;

export interface Row {
  signal: string; m_port: string; s_port: string; m_w: number | null; s_w: number | null;
  action: string; note: string;
}

export interface Diag { level: Level; code: string; msg: string; where: Record<string, string> }

export interface SocEdge {
  id: string; m: string; s: string; proto: string; title: string; kind: 'bus' | 'shared' | 'user';
  pm: string | null; ps: string | null; same: boolean; signals: number | null;
  window: [number, number] | null; base: number | null; size: number | null; auto: boolean; async: boolean;
  note: string; ties: Record<string, string>; rows: Row[]; diags: Diag[]; level: Level | 'ok';
}

export interface Domain { name: string; clk: string; rst: string | null; pol: string; group: string; inst: string }
export interface Addr { inst: string; ip: string; tag: string; bus: string; base: number; size: number; auto: boolean }
export interface TopPin { name: string; dir: string; width: number | null }

export interface View {
  project: string; top: string; title: string; note: string; sync_groups: string[][]; domains: Domain[];
  nodes: SNode[]; edges: SocEdge[]; irqs: { src: string; pin: string | null; auto?: boolean }[];
  addr: Addr[]; pins: TopPin[]; diags: Diag[]; errors: number; warnings: number; expandable: boolean;
}

export interface RunResult {
  ok: boolean; stage: string; errors: number; warnings: number; stats: Record<string, any>; diags: Diag[];
  elab?: { ok: boolean; errors: number; warnings: number; lines: string[] } | null;
  files?: string[]; out?: string;
}

export interface RunResponse {
  ok: boolean; stage: string; yaml: string; data: Spec | null; view: View | null; result: RunResult;
  msg?: string;
}

export interface CatalogIp {
  name: string; title: string; category: string; example: boolean; params: Record<string, string>;
  domains: string[]; exports: { port: string; pin: string }[];
  ports: { name: string; role: string; proto: string; family: string; kind: string; profile: string; label: string; n: number }[];
}
export interface CatalogProto {
  name: string; title: string; kind: string; family: string;
  profiles: { name: string; label: string }[]; params: Record<string, any>;
}
export interface Catalog { protocols: CatalogProto[]; ips: CatalogIp[]; diags: Diag[] }

// ---- 设计描述（soc.yaml 的结构）----
export interface Inst {
  ip: string; name: string; params?: Record<string, any>; clocks?: Record<string, string>;
  pins?: Record<string, string>; unused?: string[]; expose?: string[]; note?: string; [k: string]: any;
}
export interface Ext {
  name: string; proto: string; profile?: string; role?: 'master' | 'slave'; clock?: string;
  params?: Record<string, any>; naming?: { prefix?: string; suffix?: string; style?: string };
  only?: string[]; pins?: Record<string, string>; ties?: Record<string, string>; note?: string; [k: string]: any;
}
export interface Conn {
  m: string; s: string; name?: string; window?: { base: number; size: number };
  base?: number; size?: number; async?: boolean; ties?: Record<string, string>; note?: string; [k: string]: any;
}
export interface Spec {
  project?: string; top?: string; title?: string; note?: string; sync_groups?: string[][]; catalog?: string;
  instances?: Inst[]; external?: Ext[]; connections?: Conn[]; irqs?: { src: string; pin?: string }[];
  [k: string]: any;
}
