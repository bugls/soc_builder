/** IP 库（参考 Vivado 的 Sources）：按类别分组的树。点类别名展开 / 收起；把 IP 拖进画布或双击，加一个实例。 */
import { useState } from 'react';
import type { Catalog, CatalogIp } from './types';
import { CAT, famClass } from './util';
import { Icon } from './Icon';

export interface ExtForm { proto: string; profile: string; role: 'master' | 'slave' }

interface Props {
  catalog: Catalog | null;
  q: string;
  onQ: (q: string) => void;
  extForm: ExtForm;
  onExtForm: (f: ExtForm) => void;
  onAddExt: () => void;
  onAdd: (ip: string) => void;
}

const ORDER = ['cpu', 'fabric', 'bridge', 'mem', 'periph', 'rb', 'dft', 'glue', 'clock', 'misc'];

export function Sources({ catalog, q, onQ, extForm, onExtForm, onAddExt, onAdd }: Props) {
  const ips = catalog?.ips ?? [];
  const needle = q.trim().toLowerCase();
  const shown = ips.filter((i) => !needle || i.name.toLowerCase().includes(needle) || i.title.toLowerCase().includes(needle));
  const cats = [...new Set(shown.map((i) => i.category))]
    .sort((a, b) => ORDER.indexOf(a) + 100 - (ORDER.indexOf(b) + 100));
  const [closed, setClosed] = useState<Set<string>>(new Set());
  const [adding, setAdding] = useState(false);
  const toggle = (c: string) => setClosed((old) => {
    const n = new Set(old);
    if (n.has(c)) n.delete(c); else n.add(c);
    return n;
  });
  const profiles = catalog?.protocols.find((x) => x.name === extForm.proto)?.profiles ?? [];
  return (
    <>
      <div className="panel-h">IP 库 <span className="pcount">{ips.length}</span></div>
      <div className="src-tools">
        <span className="in-wrap">
          <Icon name="search" size={14} />
          <input className="in" placeholder="找 IP…" value={q} onChange={(e) => onQ(e.target.value)} />
        </span>
      </div>
      <div className="tree src-tree">
        {cats.map((c) => {
          const open = !!needle || !closed.has(c);          // 搜索的时候全部展开，免得匹配的 IP 藏在收起的类别里
          const items = shown.filter((i) => i.category === c);
          return (
            <div key={c}>
              <div className={`trow group lv0 ${open ? 'open' : ''}`} onClick={() => toggle(c)} title={c}>
                <span className="texp"><Icon name={open ? 'chevD' : 'chevR'} size={12} /></span>
                <span className="tname">{CAT[c] ?? c}</span><span className="thint">{items.length}</span>
              </div>
              {open && items.map((i) => <IpRow key={i.name} ip={i} onAdd={() => onAdd(i.name)} />)}
            </div>
          );
        })}
        {!cats.length && <div className="hint pad">没有匹配的 IP。</div>}
      </div>
      <div className="src-foot">
        {adding ? (
          <div className="extform">
            <div className="hint">顶层上的一组引脚，合起来充当一个主口或从口。</div>
            <select className="in" value={extForm.proto} onChange={(e) => {
              const pr = catalog?.protocols.find((x) => x.name === e.target.value);
              onExtForm({ proto: e.target.value, profile: pr?.profiles[0]?.name ?? '', role: extForm.role });
            }}>
              {catalog?.protocols.map((x) => <option key={x.name} value={x.name}>{x.title}</option>)}
            </select>
            <div className="pair">
              <select className="in" value={extForm.profile} onChange={(e) => onExtForm({ ...extForm, profile: e.target.value })}>
                {profiles.map((x) => <option key={x.name} value={x.name}>{x.label}</option>)}
                {!profiles.length && <option value="">（无版本档）</option>}
              </select>
              <select className="in" value={extForm.role} onChange={(e) => onExtForm({ ...extForm, role: e.target.value as 'master' | 'slave' })}>
                <option value="master">主口</option><option value="slave">从口</option>
              </select>
            </div>
            <div className="pair">
              <button className="btn primary" onClick={() => { onAddExt(); setAdding(false); }}>添加</button>
              <button className="btn" onClick={() => setAdding(false)}>取消</button>
            </div>
          </div>
        ) : (
          <button className="linkbtn" onClick={() => setAdding(true)} title="顶层上的一组引脚，合起来充当一个主口或从口">
            <Icon name="ext" size={14} />添加外部引脚组…
          </button>
        )}
      </div>
    </>
  );
}

function IpRow({ ip, onAdd }: { ip: CatalogIp; onAdd: () => void }) {
  return (
    <div className="trow leaf lv1 ip" draggable
         title={`${ip.title}\n${ip.name} · ${CAT[ip.category] ?? ip.category}\n拖进画布，或双击添加`}
         onDragStart={(e) => e.dataTransfer.setData('text/plain', ip.name)} onDoubleClick={onAdd}>
      <span className="ticon"><Icon name="box" size={13} /></span>
      <span className="tname mono">{ip.name}{ip.example && <span className="tag">示例</span>}</span>
      <span className="tports">
        {ip.ports.slice(0, 4).map((p) => <i key={p.name} className={`tdot f-${famClass(p)}`} title={p.label} />)}
        {ip.ports.length > 4 && <span className="thint">+{ip.ports.length - 4}</span>}
      </span>
    </div>
  );
}
