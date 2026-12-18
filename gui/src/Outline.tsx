/** 大纲（参考 Vivado 的 Outline）和地址表（参考 Address Editor）。点一行就选中画布上对应的节点或连线。 */
import { Fragment, useState, type CSSProperties } from 'react';
import type { Addr, View } from './types';
import { famClass, hex, sizeText } from './util';
import { Icon } from './Icon';

interface Props {
  view: View | null;
  sel: { nodes: string[]; edges: string[] };
  onSelect: (s: { nodes: string[]; edges: string[] }) => void;
}

const lv = (n: number) => ({ '--lv': n } as CSSProperties);

export function Outline({ view, sel, onSelect }: Props) {
  const [closed, setClosed] = useState<Set<string>>(new Set());
  const toggle = (k: string) => setClosed((old) => {
    const n = new Set(old);
    if (n.has(k)) n.delete(k); else n.add(k);
    return n;
  });
  if (!view) return <div className="empty">还没有打开设计。</div>;
  const exts = view.nodes.filter((n) => n.kind === 'ext');
  const insts = view.nodes.filter((n) => n.kind === 'ip');
  return (
    <div className="tree outline">
      <div className="trow root" style={lv(0)}>
        <span className="ticon"><Icon name="cpu" size={13} /></span>
        <span className="tname">{view.project}</span><span className="thint mono">{view.top}</span>
      </div>
      <Group label="端口" count={exts.length} open={!closed.has('ext')} onToggle={() => toggle('ext')} />
      {!closed.has('ext') && exts.map((n) => {
        const p = n.ports[0];
        return (
          <div key={n.id} className={`trow leaf ${sel.nodes.includes(n.id) ? 'on' : ''}`} style={lv(2)}
               onClick={() => onSelect({ nodes: [n.id], edges: [] })}>
            <span className="ticon"><Icon name="ext" size={13} /></span>
            <span className="tname">{n.id}</span>
            {p && <span className={`lab f-${famClass(p)}`}>{p.label}</span>}
            <span className="thint">{n.npins} 根</span>
          </div>
        );
      })}
      <Group label="实例" count={insts.length} open={!closed.has('inst')} onToggle={() => toggle('inst')} />
      {!closed.has('inst') && insts.map((n) => {
        const open = !closed.has(`i:${n.id}`);
        return (
          <Fragment key={n.id}>
            <div className={`trow inst ${open ? 'open' : ''} ${sel.nodes.includes(n.id) ? 'on' : ''}`} style={lv(2)}
                 onClick={() => onSelect({ nodes: [n.id], edges: [] })} title={n.title}>
              <span className="texp" onClick={(e) => { e.stopPropagation(); toggle(`i:${n.id}`); }}>
                <Icon name={open ? 'chevD' : 'chevR'} size={12} />
              </span>
              <span className="ticon"><Icon name="box" size={13} /></span>
              <span className="tname">{n.id}</span>
              <span className="thint">{n.ip}</span>
            </div>
            {open && n.ports.map((p) => (
              <div key={p.id} className={`trow leaf ${sel.nodes.includes(n.id) ? 'on' : ''}`} style={lv(3)}
                   title={`${p.title}/${p.profile} ${p.role === 'master' ? '主口' : '从口'}，${p.n} 根信号`}>
                <span className="texp" />
                <span className="tname">{p.name}</span>
                <span className={`lab f-${famClass(p)}`}>{p.label}</span>
                <span className="thint">{p.conn ?? (p.state === 'unused' ? '不用' : p.state === 'expose' ? '引到顶层' : '待连接')}</span>
              </div>
            ))}
          </Fragment>
        );
      })}
      <Group label="连接" count={view.edges.length} open={!closed.has('conn')} onToggle={() => toggle('conn')} />
      {!closed.has('conn') && view.edges.map((e) => (
        <div key={e.id} className={`trow leaf ${sel.edges.includes(e.id) ? 'on' : ''}`} style={lv(2)}
             onClick={() => onSelect({ nodes: [], edges: [e.id] })} title={`${e.title}${e.same ? '' : `：${e.pm} → ${e.ps}`}`}>
          <span className="ticon"><Icon name="link" size={13} /></span>
          <span className="tname">{e.m} <span className="arrow">→</span> {e.s}</span>
          <span className="thint mono">{e.id}</span>
        </div>
      ))}
    </div>
  );
}

function Group({ label, count, open, onToggle }: { label: string; count: number; open: boolean; onToggle: () => void }) {
  return (
    <div className={`trow group ${open ? 'open' : ''}`} style={lv(1)} onClick={onToggle}>
      <span className="texp"><Icon name={open ? 'chevD' : 'chevR'} size={12} /></span>
      <span className="tname">{label}</span><span className="thint">{count}</span>
    </div>
  );
}

/** 地址表：共享总线（APB / AHB）上每个从设备一行；点一行选中那条连接。 */
export function AddrTable({ addr, selEdge, onPick }: { addr: Addr[]; selEdge?: string; onPick: (tag: string) => void }) {
  if (!addr.length) return <div className="hint pad">共享总线（APB / AHB）上还没有从设备。</div>;
  return (
    <table className="tbl addr">
      <thead><tr><th>从设备</th><th>总线</th><th>基地址</th><th>大小</th></tr></thead>
      <tbody>
        {addr.map((a) => (
          <tr key={a.tag + a.inst} className={selEdge === a.tag ? 'on' : ''} onClick={() => onPick(a.tag)} title={a.ip}>
            <td>{a.inst}</td>
            <td className="mono">{a.bus}</td>
            <td className="mono">{hex(a.base)}{a.auto && <span className="auto"> 自动</span>}</td>
            <td>{sizeText(a.size)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
