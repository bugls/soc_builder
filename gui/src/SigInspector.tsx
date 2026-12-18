/** 多视图的属性面板：选中的视图不同，能改的东西不同。
 *  时钟复位 = 每个 IP 的时钟 / 复位绑到哪个域（或顶层引脚）；RB_CTL / DFT = 信号级连线与分组；
 *  CPU 中断 = 中断号和归到哪个 CPU；维测 / IO = 信号送到哪根顶层引脚 / PAD。
 *  画布上只能给"已经出现的"信号拖线；要给还没出现的端口加连线，用这里的"添加"表单（候选端口由后端给出）。 */
import { useEffect, useState } from 'react';
import type { DbgWire, IoPad, SigCand, SigGroup, SigLink, SigNode, SigRow, SigViewData, Spec, TabId, View } from './types';
import type { SigSel } from './SigView';
import { Btn, Section, Select, TextInput } from './forms';
import { bindRow, rowPorts } from './util';

interface Props {
  spec: Spec;
  view: View | null;
  tab: TabId;
  sel: SigSel;
  onChange: (next: Spec) => void;
  onToast: (m: string) => void;
}

const short = (inst: string) => inst.replace(/^u_/, '');
const DIR_NAME: Record<string, string> = { in: '输入', out: '输出', inout: '双向' };
/** Verilog 标识符：字母 / 下划线开头。引脚名、PAD 名写了就得合法，不然等后端报错。 */
const isIdent = (s: string) => /^[A-Za-z_]\w*$/.test(s);
const candText = (c: SigCand) => `${c.ref}（${DIR_NAME[c.dir] ?? c.dir}，${c.width} 位）`;
/** 候选端口的两种形状：RB / DFT 是 { out, in}，维测 / IO 是一个数组。 */
const asPair = (c: SigViewData['cand']): { out: SigCand[]; in: SigCand[] } => (c && !Array.isArray(c) ? c : { out: [], in: [] });
const asList = (c: SigViewData['cand']): SigCand[] => (Array.isArray(c) ? c : []);

export function SigInspector({ spec, view, tab, sel, onChange, onToast }: Props) {
  const data = view?.views?.[tab];
  if (!data) return <div className="empty">这个视图还没有数据（先校验一下设计）。</div>;
  const node: SigNode | undefined = data.nodes.find((n) => n.id === sel.node);
  const row: SigRow | undefined = node?.rows.find((r) => r.id === sel.row);
  const edge = sel.edge ? data.edges.find((e) => e.id === sel.edge) : undefined;
  return (
    <>
      <div className="insp-head">
        <div className="insp-title">{data.title}</div>
        <div className="hint">{data.note}</div>
      </div>
      {edge && (
        <Section title="选中的连线">
          <div className="mono big">{edge.from} <span className="arrow">→</span> {edge.to}</div>
          <div className="hint">
            {edge.auto ? '同名自动连上的：不是 soc.yaml 里写的，删不掉（要断开就改端口名，或者给它显式连到别处）。'
              : 'soc.yaml 里显式写的连线。'}
            {edge.label && edge.label !== '同名' && <> 分组 <b>{edge.label}</b>。</>}
          </div>
        </Section>
      )}
      {row && !edge && (
        <Section title="选中的信号">
          <div className="mono big">{row.id}</div>
          <div className="hint">
            {node?.title}{node?.sub ? `（${node.sub}）` : ''}
            {DIR_NAME[row.dir] ? ` · ${DIR_NAME[row.dir]}` : ''}
            {' · '}{row.state === 'ok' ? '已连接' : row.state === 'warn' ? '有时钟复位的问题' : '没连接'}
            {row.group ? ` · 分组 ${row.group}` : ''}
          </div>
          {row.note && <div className="hint">{row.note}</div>}
        </Section>
      )}
      {tab === 'crg' && <CrgPanel spec={spec} view={view} data={data} selRow={row} onChange={onChange} />}
      {tab === 'rb' && <SigLinkPanel spec={spec} data={data} section="rb" sel={sel} onChange={onChange} onToast={onToast} />}
      {tab === 'dft' && <SigLinkPanel spec={spec} data={data} section="dft" sel={sel} onChange={onChange} onToast={onToast} />}
      {tab === 'irq' && <IrqPanel spec={spec} view={view} onChange={onChange} />}
      {tab === 'dbg' && <PinPanel spec={spec} tab="dbg" data={data} selRow={row} onChange={onChange} onToast={onToast} />}
      {tab === 'io' && <PinPanel spec={spec} tab="io" data={data} selRow={row} onChange={onChange} onToast={onToast} />}
    </>
  );
}

// ---------------------------------------------------------------- 时钟复位
function CrgPanel({ spec, view, data, selRow, onChange }: {
  spec: Spec; view: View | null; data: SigViewData; selRow?: SigRow; onChange: (s: Spec) => void;
}) {
  const domains = view?.domains ?? [];
  const nodes = (data.nodes as SigNode[]).filter((n) => n.kind === 'ip');
  if (!nodes.length) return <div className="hint pad">没有需要绑定时钟 / 复位的 IP。</div>;
  return (
    <Section title="时钟 / 复位绑定">
      <div className="hint">
        时钟和复位成组出现：一行就是一对 clk / rst，绑定时一起绑到同一个域；也可以各自选「顶层引脚…」直接接顶层（不经过 CRG）。
        画布上从中间的时钟域拖到 IP 的那一行，也是成组绑定。
      </div>
      {nodes.map((n) => {
        const inst = spec.instances?.find((i) => i.name === n.id);
        return (
          <div className="crg-inst" key={n.id}>
            <div className="crg-name">{n.id}<span className="dim small"> {n.sub}</span></div>
            {n.rows.filter((r) => r.kind === 'clk' || r.kind === 'rst').map((r) => (
              <div className={`bind-pair${selRow?.id === r.id ? ' sel' : ''}`} key={r.id}>
                <div className="bind-pair-h">
                  {rowPorts(r).map((p) => (
                    <span key={p.port} className={`bind-p k-${p.kind}`} title={p.kind === 'clk' ? '时钟' : '复位'}>{p.port}</span>
                  ))}
                  {r.state === 'warn' && <span className="bind-warn" title={r.note}>只绑了一半</span>}
                </div>
                {rowPorts(r).map((p) => {
                  const cur = ((p.kind === 'clk' ? inst?.clocks?.[p.port] : inst?.resets?.[p.port]) ?? '') || '';
                  const isTop = cur.startsWith('top:');
                  const v = isTop ? '__top__' : cur;
                  return (
                    <div className="bind-row" key={p.port}>
                      <Select
                        value={v}
                        options={[
                          { v: '', t: `默认${r.def ? '（' + r.def + '）' : ''}` },
                          ...domains.map((d) => ({ v: d.name, t: d.name })),
                          { v: '__top__', t: '顶层引脚…' },
                        ]}
                        // 选域名（或回到默认）：这一对 clk / rst 一起绑，和画布上拖线的做法一样；
                        // 选"顶层引脚…"只动这一根（时钟和复位各有一根顶层引脚，名字要分开填）
                        onChange={(x) => onChange(x === '__top__'
                          ? bindRow(spec, n.id, { label: p.port, kind: p.kind }, 'top:')
                          : bindRow(spec, n.id, r, x))}
                      />
                      {isTop && (
                        <TextInput
                          value={cur.slice(4)} placeholder="顶层引脚名"
                          onCommit={(x) => onChange(bindRow(spec, n.id, { label: p.port, kind: p.kind },
                            x.trim() ? `top:${x.trim()}` : ''))}
                        />
                      )}
                    </div>
                  );
                })}
              </div>
            ))}
          </div>
        );
      })}
    </Section>
  );
}

// ---------------------------------------------------------------- RB_CTL / DFT 信号级连线 + 分组
function SigLinkPanel({ spec, data, section, sel, onChange, onToast }: {
  spec: Spec; data: SigViewData; section: 'rb' | 'dft'; sel: SigSel;
  onChange: (s: Spec) => void; onToast: (m: string) => void;
}) {
  const key = section === 'rb' ? 'rb_conns' : 'dft_conns';
  const conns = (spec[key] ?? []) as SigLink[];
  const hub = (data.nodes as SigNode[]).find((n) => n.kind === 'hub');
  const hubSignals = (hub?.rows ?? []).map((r) => r.label);
  const groups = (spec.rb_groups ?? []) as SigGroup[];
  const [gname, setGname] = useState('');

  const drop = (i: number) => onChange({ ...spec, [key]: conns.filter((_, k) => k !== i) });
  const setGroup = (gi: number, f: (g: SigGroup) => SigGroup) =>
    onChange({ ...spec, rb_groups: groups.map((g, k) => (k === gi ? f(g) : g)) });
  const cand = asPair(data.cand);

  const add = (from: string, to: string) => {
    const list = (spec[key] ?? []) as SigLink[];
    if (list.some((c) => c.from === from && c.to === to)) { onToast('这条连线已经写在 soc.yaml 里了'); return; }
    onChange({ ...spec, [key]: [...list, { from, to }] });
  };

  return (
    <>
      <Section title="信号级连接">
        <div className="hint">一般同名相连；不同名的在画布上从一行拖到另一行，或在这里删掉重连。同名自动连上的线不列在这里（画布上是虚线）。</div>
        {conns.length === 0 && <div className="hint">还没有显式连线。</div>}
        {conns.map((c, i) => {
          const on = sel.edge ? data.edges.some((e) => e.id === sel.edge && e.from === c.from && e.to === c.to)
            : !!sel.row && (c.from === sel.row || c.to === sel.row);
          return (
            <div className={`link-row${on ? ' sel' : ''}`} key={`${c.from}>${c.to}`}>
              <span className="lk-a" title={c.from}>{c.from}</span>
              <span className="lk-arrow">→</span>
              <span className="lk-b" title={c.to}>{c.to}</span>
              {c.group && <span className="tag">{c.group}</span>}
              <button className="icon-btn sm" title="删掉这条连线" onClick={() => drop(i)}>×</button>
            </div>
          );
        })}
      </Section>
      <AddLink candOut={cand.out} candIn={cand.in} onAdd={add} />
      {section === 'rb' && (
        <Section title="信号分组" right={
          <Btn onClick={() => {
            const n = gname.trim();
            if (!n) { onToast('先填分组名'); return; }
            if (groups.some((g) => g.name === n)) { onToast(`分组 ${n} 已经有了`); return; }
            onChange({ ...spec, rb_groups: [...groups, { name: n, signals: [] }] });
            setGname('');
          }}>新建</Btn>
        }>
          <div className="hint">寄存器信号的分组（比如按功能分）；分组只是给视图里的连线打标签，不改连线。</div>
          <div className="row">
            <span className="rl">新分组</span>
            <div className="rc"><TextInput value={gname} onCommit={setGname} placeholder="比如 cfg / status" /></div>
          </div>
          {groups.map((g, gi) => (
            <div className="grp" key={g.name}>
              <div className="grp-h">
                <TextInput value={g.name} onCommit={(v) => {
                  const n = v.trim();
                  if (!n || groups.some((x, k) => k !== gi && x.name === n)) return;
                  // 连线上的分组标签跟着改名
                  onChange({
                    ...spec,
                    rb_groups: groups.map((x, k) => (k === gi ? { ...x, name: n } : x)),
                    rb_conns: (spec.rb_conns ?? []).map((c) => (c.group === g.name ? { ...c, group: n } : c)),
                  });
                }} />
                <button className="icon-btn sm" title="删掉这个分组（连线上的这个标签一起去掉）"
                        onClick={() => onChange({
                          ...spec, rb_groups: groups.filter((_, k) => k !== gi),
                          rb_conns: (spec.rb_conns ?? []).map((c) => (c.group === g.name ? { ...c, group: undefined } : c)),
                        })}>×</button>
              </div>
              <div className="grp-sig">
                {g.signals.map((s) => (
                  <span className="chip mini f-user" key={s}>
                    {s}
                    <button className="chip-x" title="移出分组"
                            onClick={() => setGroup(gi, (x) => ({ ...x, signals: x.signals.filter((q) => q !== s) }))}>×</button>
                  </span>
                ))}
              </div>
              <Select
                value=""
                options={[
                  { v: '', t: '加信号到分组…' },
                  ...hubSignals.filter((s) => !g.signals.includes(s)).map((s) => ({ v: s, t: s })),
                ]}
                onChange={(v) => { if (v) setGroup(gi, (x) => ({ ...x, signals: [...x.signals, v] })); }}
              />
            </div>
          ))}
        </Section>
      )}
    </>
  );
}

/** 添加一条信号级连线：驱动端选一个输出端口，接收端选一个输入端口；一端也可以直接写顶层引脚名。 */
function AddLink({ candOut, candIn, onAdd }: { candOut: SigCand[]; candIn: SigCand[]; onAdd: (from: string, to: string) => void }) {
  const [a, setA] = useState(''), [at, setAt] = useState(''), [b, setB] = useState(''), [bt, setBt] = useState('');
  const from = a === '__top__' ? `top:${at.trim()}` : a;
  const to = b === '__top__' ? `top:${bt.trim()}` : b;
  // 顶层引脚名必须是合法标识符，没填好不让连（不然写进去的是 "top:"，要等后端报错）
  const ready = !!from && !!to && (a !== '__top__' || isIdent(at.trim())) && (b !== '__top__' || isIdent(bt.trim()));
  const opts = (cs: SigCand[], what: string) => [
    { v: '', t: `选一个${what}端口…` },
    ...cs.map((c) => ({ v: c.ref, t: candText(c) })),
    { v: '__top__', t: '顶层引脚…' },
  ];
  const clear = () => { setA(''); setAt(''); setB(''); setBt(''); };
  return (
    <Section title="添加连线">
      <div className="hint">驱动端（输出）→ 接收端（输入）。一端是顶层引脚的话，选「顶层引脚…」再填名字。</div>
      {candOut.length + candIn.length === 0 && <div className="hint">没有还能连的端口。</div>}
      <div className="row">
        <span className="rl">驱动端</span>
        <div className="rc"><Select value={a} options={opts(candOut, '输出')} onChange={setA} /></div>
        {a === '__top__' && <div className="rc2"><TextInput value={at} onCommit={setAt} placeholder="顶层输入引脚名" /></div>}
      </div>
      <div className="row">
        <span className="rl">接收端</span>
        <div className="rc"><Select value={b} options={opts(candIn, '输入')} onChange={setB} /></div>
        {b === '__top__' && <div className="rc2"><TextInput value={bt} onCommit={setBt} placeholder="顶层输出引脚名" /></div>}
      </div>
      <Btn kind="primary" disabled={!ready} onClick={() => { onAdd(from, to); clear(); }}>连接</Btn>
      {!ready && (a === '__top__' || b === '__top__') && (a === '__top__' ? !isIdent(at.trim()) : !isIdent(bt.trim())) && (
        <div className="hint">顶层引脚名要是合法的标识符（字母 / 下划线开头）。</div>
      )}
    </Section>
  );
}

// ---------------------------------------------------------------- CPU 中断
function IrqPanel({ spec, view, onChange }: { spec: Spec; view: View | null; onChange: (s: Spec) => void }) {
  const irqs = view?.irqs ?? [];
  const cpus = spec.instances ?? [];
  const setIrq = (src: string, patch: { num?: number | null; cpu?: string | null }) => {
    const list = [...(spec.irqs ?? [])];
    const i = list.findIndex((x) => x.src === src);
    const cur = i >= 0 ? { ...list[i] } : { src };
    if ('num' in patch) {
      if (patch.num == null) delete cur.num; else cur.num = patch.num;
    }
    if ('cpu' in patch) {
      if (!patch.cpu) delete cur.cpu; else cur.cpu = patch.cpu;
    }
    if (i >= 0) list[i] = cur; else list.push(cur);
    onChange({ ...spec, irqs: list });
  };
  return (
    <Section title="中断号 / CPU">
      <div className="hint">中断号可以直接改；同一个 CPU 上不能有重复的中断号。CPU 选实例（比如 u_chiptop）。</div>
      {irqs.length === 0 && <div className="hint">没有中断。</div>}
      {irqs.map((x) => (
        <div className={`irq-row${x.num == null ? ' todo' : ''}`} key={x.src}>
          <div className="irq-src" title={x.src}>{x.src}</div>
          <div className="irq-ctl">
            <TextInput
              value={x.num == null ? '' : String(x.num)} placeholder="中断号"
              onCommit={(v) => {
                const t = v.trim();
                if (!t) { setIrq(x.src, { num: null }); return; }
                const n = Number(t);
                if (!Number.isFinite(n) || n < 0) { setIrq(x.src, { num: null }); return; }
                setIrq(x.src, { num: Math.floor(n) });
              }}
            />
            <Select
              value={x.cpu ?? ''}
              options={[{ v: '', t: '（不指定 CPU）' }, ...cpus.map((i) => ({ v: i.name, t: i.name }))]}
              onChange={(v) => setIrq(x.src, { cpu: v || null })}
            />
          </div>
        </div>
      ))}
    </Section>
  );
}

// ---------------------------------------------------------------- 维测 / IO
function PinPanel({ spec, tab, data, selRow, onChange, onToast }: {
  spec: Spec; tab: 'dbg' | 'io'; data: SigViewData; selRow?: SigRow;
  onChange: (s: Spec) => void; onToast: (m: string) => void;
}) {
  const key = tab === 'dbg' ? 'dbg' : 'io';
  const list = (spec[key] ?? []) as (DbgWire & IoPad)[];
  const cand = asList(data.cand);
  const nameOf = (c: SigCand) => (tab === 'dbg' ? `dbg_${short(c.inst)}_${c.port}` : `pad_${short(c.inst)}_${c.port}`);
  const [pick, setPick] = useState('');
  const [name, setName] = useState('');
  const [grp, setGrp] = useState('');
  const chosen = cand.find((c) => c.ref === pick);
  useEffect(() => { setName(chosen ? nameOf(chosen) : ''); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [pick]);

  const upd = (i: number, patch: Record<string, any>) =>
    onChange({ ...spec, [key]: list.map((e, k) => (k === i ? { ...e, ...patch } : e)) });
  const drop = (i: number) => onChange({ ...spec, [key]: list.filter((_, k) => k !== i) });
  // 引脚 / PAD 的名字：IO 必须有，维测可以不写（自动起名）；写了就得是合法标识符
  const badName = tab === 'io' ? !isIdent(name.trim()) : (name.trim() !== '' && !isIdent(name.trim()));
  const add = () => {
    if (!chosen) { onToast('先选一个端口'); return; }
    const nm = name.trim();
    if (list.some((e) => e.src === chosen.ref)) { onToast(`${chosen.ref} 已经在列表里了`); return; }
    const entry = tab === 'dbg'
      ? { src: chosen.ref, pin: nm || undefined, group: grp.trim() || undefined }
      : { pad: nm, src: chosen.ref, group: grp.trim() || undefined };
    onChange({ ...spec, [key]: [...list, entry] });
    setPick(''); setGrp('');
  };

  return (
    <>
      <Section title={tab === 'dbg' ? '添加维测信号' : '添加 IO'}>
        <div className="hint">
          {tab === 'dbg' ? '把一个输出端口引到顶层引脚去观测（已经导出 / 已经连成网络的也能引：前者复用引脚，后者从网络扇出）。'
            : '把一个端口经 IO 模块引到顶层 PAD。PAD 是顶层 inout 引脚。'}
        </div>
        {cand.length === 0 && <div className="hint">没有还能加的端口。</div>}
        {cand.length > 0 && (
          <>
            <div className="row">
              <span className="rl">端口</span>
              <div className="rc"><Select value={pick} options={[{ v: '', t: '选一个端口…' }, ...cand.map((c) => ({ v: c.ref, t: candText(c) }))]} onChange={setPick} /></div>
            </div>
            <div className="row">
              <span className="rl">{tab === 'dbg' ? '顶层引脚' : 'PAD'}</span>
              <div className="rc">
                <TextInput value={name} onCommit={setName} placeholder={tab === 'dbg' ? '留空 = 自动起名' : `比如 ${nameOf(cand[0])}`} />
              </div>
            </div>
            <div className="row">
              <span className="rl">分组</span>
              <div className="rc"><TextInput value={grp} onCommit={setGrp} placeholder="可不填" /></div>
            </div>
            <Btn kind="primary" disabled={!chosen || badName} onClick={add}>添加</Btn>
            {badName && <div className="hint">{tab === 'io' ? 'PAD 名' : '引脚名'}要是合法的标识符（字母 / 下划线开头）。</div>}
          </>
        )}
      </Section>
      <Section title={tab === 'dbg' ? '维测信号 → 顶层引脚' : 'IO 端口 → 顶层 PAD'}>
        <div className="hint">点画布上的信号行或箭头，这里对应的那一条会亮起来。</div>
        {list.length === 0 && <div className="hint">还没有。</div>}
        {list.map((e, i) => (
          <div className={`pin-row${e.src === selRow?.id ? ' sel' : ''}`} key={`${e.src}-${i}`}>
            <div className="pin-src" title={e.src}>{e.src}</div>
            <div className="pin-ctl">
              <TextInput
                value={tab === 'dbg' ? (e.pin ?? '') : (e.pad ?? '')} placeholder={tab === 'dbg' ? '顶层引脚名（留空自动）' : 'PAD 名'}
                onCommit={(v) => upd(i, tab === 'dbg' ? { pin: v.trim() || undefined } : { pad: v.trim() })}
              />
              <TextInput value={e.group ?? ''} placeholder="分组" onCommit={(v) => upd(i, { group: v.trim() || undefined })} />
              <button className="icon-btn sm" title="删掉这一条" onClick={() => drop(i)}>×</button>
            </div>
          </div>
        ))}
      </Section>
    </>
  );
}
