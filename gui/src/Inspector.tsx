/** 属性面板：选中什么就编辑什么 —— 没选中是工程设置；选中节点是实例 / 外部引脚组；选中连线是这条连接。 */
import { useState } from 'react';
import type { Catalog, CatalogIp, Conn, Ext, ExtNode, Inst, IpNode, Port, SocEdge, Spec, View } from './types';
import { Btn, HexInput, KeyValue, KvLines, Row, Section, Select, TextInput } from './forms';
import { CAT, connIndex, famClass, hex, renameNode, setConn, setExt, setInst, sizeText, VER } from './util';

interface Props {
  spec: Spec;
  view: View | null;
  catalog: Catalog | null;
  sel: { node?: string; edge?: string };
  onChange: (next: Spec) => void;
  onDelete: () => void;
  onToast: (m: string) => void;
}

const ACTION: Record<string, string> = {
  direct: '直连', lsb_slice: '取低位', zero_ext: '补零', tie: '接默认值', open: '悬空', decode: '译码', mux: '选择',
};

export function Inspector(p: Props) {
  const node = p.view?.nodes.find((n) => n.id === p.sel.node) ?? null;
  if (p.sel.edge) return <EdgePanel {...p} tag={p.sel.edge} />;
  if (node?.kind === 'ip') return <IpPanel {...p} node={node} />;
  if (node?.kind === 'ext') return <ExtPanel {...p} node={node} />;
  return <ProjectPanel {...p} />;
}

// ---------------------------------------------------------------- 工程
function ProjectPanel({ spec, view, onChange }: Props) {
  const groups = spec.sync_groups ?? [];
  const domains = view?.domains ?? [];
  const all = [...new Set([...domains.map((d) => d.name), ...groups.flat()])];
  const reassign = (dom: string, target: number): Spec => {
    const g = (spec.sync_groups ?? []).map((x) => [...x]);
    const anchor = target >= 0 ? (g[target] ?? []).find((d) => d !== dom) : undefined;
    g.forEach((x) => { const k = x.indexOf(dom); if (k >= 0) x.splice(k, 1); });
    const ng = g.filter((x) => x.length > 0);
    if (target >= 0) {
      const at = anchor ? ng.findIndex((x) => x.includes(anchor)) : -1;
      if (at >= 0) ng[at] = [...ng[at], dom]; else ng.push([dom]);
    }
    return { ...spec, sync_groups: ng };
  };
  const irqs = view?.irqs ?? [];
  return (
    <>
      <Section title="工程">
        <Row label="工程名"><TextInput value={spec.project ?? ''} onCommit={(v) => onChange({ ...spec, project: v })} /></Row>
        <Row label="顶层模块"><TextInput value={spec.top ?? ''} onCommit={(v) => onChange({ ...spec, top: v })} /></Row>
        <Row label="标题"><TextInput value={spec.title ?? ''} onCommit={(v) => onChange({ ...spec, title: v })} /></Row>
        <Row label="说明">
          <textarea className="in ta" rows={3} key={spec.note ?? ''} defaultValue={spec.note ?? ''}
                    onBlur={(e) => onChange({ ...spec, note: e.target.value })} />
        </Row>
      </Section>
      <Section title="时钟域 / 同步组">
        <div className="hint">同一个同步组里的时钟域同频同相，它们之间的总线连接不算跨时钟域。</div>
        {all.length === 0 && <div className="hint">设计里还没有提供时钟域的 IP（比如 soc_crg）。</div>}
        {all.map((dom) => {
          const d = domains.find((x) => x.name === dom);
          const gi = groups.findIndex((g) => g.includes(dom));
          return (
            <div className="dom-row" key={dom}>
              <span className="dom-name">{dom}</span>
              <span className="dom-info">{d ? `${d.clk}${d.rst ? ' / ' + d.rst : ''}` : '没用到的域'}</span>
              <Select
                value={String(gi)}
                options={[
                  { v: '-1', t: '独立时钟' },
                  ...groups.map((g, i) => ({ v: String(i), t: `同步组 ${i + 1}（${g.filter((x) => x !== dom).join(', ') || '空'}）` })),
                  { v: '-2', t: '新建同步组' },
                ]}
                onChange={(v) => onChange(reassign(dom, Number(v)))}
              />
            </div>
          );
        })}
      </Section>
      <Section title="中断">
        {irqs.length === 0 && <div className="hint">没有中断。IP 的中断不写去向时自动引到顶层引脚。</div>}
        {irqs.map((x) => {
          const i = (spec.irqs ?? []).findIndex((q) => q.src === x.src);
          const pin = i >= 0 ? (spec.irqs![i].pin ?? '') : '';
          return (
            <Row key={x.src} label={x.src}>
              <TextInput
                value={pin} placeholder={i < 0 ? `${x.pin ?? ''}（自动命名）` : '自动命名'}
                onCommit={(v) => {
                  const list = [...(spec.irqs ?? [])];
                  if (v.trim()) {
                    if (i >= 0) list[i] = { src: x.src, pin: v.trim() }; else list.push({ src: x.src, pin: v.trim() });
                  } else if (i >= 0) {
                    list[i] = { src: x.src };
                  }
                  onChange({ ...spec, irqs: list });
                }}
              />
              {x.auto && <span className="tag">自动</span>}
            </Row>
          );
        })}
      </Section>
    </>
  );
}

// ---------------------------------------------------------------- IP 实例
function IpPanel({ spec, view, catalog, node, onChange, onDelete, onToast }: Props & { node: IpNode }) {
  const ip: CatalogIp | undefined = catalog?.ips.find((x) => x.name === node.ip);
  const inst = spec.instances?.find((i) => i.name === node.id);
  if (!inst) return <div className="empty">设计描述里没有实例 {node.id}</div>;
  const up = (f: (i: Inst) => Inst) => onChange(setInst(spec, node.id, f));
  const domainNames = (view?.domains ?? []).map((d) => d.name);
  const setPortState = (p: Port, st: string) => up((i) => {
    let unused = (i.unused ?? []).filter((x) => x !== p.name);
    let expose = (i.expose ?? []).filter((x) => x !== p.name);
    if (st === 'unused') unused = [...unused, p.name];
    if (st === 'expose') expose = [...expose, p.name];
    const next = { ...i };
    if (unused.length) next.unused = unused; else delete next.unused;
    if (expose.length) next.expose = expose; else delete next.expose;
    return next;
  });
  const alias = inst.pins ?? {};
  const freeExports = (ip?.exports ?? []).filter((e) => !(e.port in alias));
  return (
    <>
      <Section title="IP 实例" right={<Btn kind="danger" onClick={onDelete}>删除</Btn>}>
        <div className="big">{node.title}{node.example && <span className="tag">示例空壳</span>}</div>
        <div className="hint">{node.ip} · {CAT[node.category] ?? node.category}{ip ? ` · 可引出的引脚 ${ip.exports.length} 根` : ''}</div>
        {node.error && <div className="err">IP 库里没有 {node.ip}</div>}
        <Row label="实例名">
          <TextInput value={inst.name} onCommit={(v) => {
            const name = v.trim();
            if (!name || name === inst.name) return;
            if (/^[A-Za-z_]\w*$/.test(name)) onChange(renameNode(spec, inst.name, name));
            else onToast('实例名要是合法的 Verilog 标识符');
          }} />
        </Row>
        <Row label="备注">
          <TextInput value={inst.note ?? ''} onCommit={(v) => up((i) => ({ ...i, note: v || undefined }))} />
        </Row>
      </Section>

      <Section title="参数">
        <KeyValue value={inst.params ?? {}} defaults={node.param_defaults}
                  onChange={(next) => up((i) => ({ ...i, params: Object.keys(next).length ? next : undefined }))} />
      </Section>

      <Section title="时钟域">
        {node.clocks.length === 0 && <div className="hint">这个 IP 没有时钟端口。</div>}
        {node.clocks.map((c) => (
          <Row key={c.port} label={c.port}>
            <Select value={c.domain ?? ''} disabled={!domainNames.length}
                    options={[{ v: '', t: domainNames.length ? '（未绑定）' : '没有时钟域可用' },
                              ...domainNames.map((d) => ({ v: d, t: d }))]}
                    onChange={(v) => up((i) => {
                      const clocks = { ...(i.clocks ?? {}) };
                      if (v && v !== ip?.params?.[c.port]) clocks[c.port] = v; else delete clocks[c.port];
                      return { ...i, clocks: Object.keys(clocks).length ? clocks : undefined };
                    })} />
          </Row>
        ))}
      </Section>

      <Section title="接口">
        {node.ports.length === 0 && <div className="hint">没有识别出总线接口。</div>}
        {node.ports.map((p) => {
          const st = p.state === 'unused' ? 'unused' : p.state === 'expose' ? 'expose' : 'free';
          return (
            <Row key={p.id} label={p.name}
                 hint={p.conn ? undefined : p.kind === 'bus' ? '点对点：只能连一个从口' : '共享总线：可以连多个从口'}>
              <span className={`chip mini f-${famClass(p)}`}>{p.label}</span>
              {p.conn ? (
                <Select value="conn" disabled options={[{ v: 'conn', t: `已连接（${p.conn}）` }]} onChange={() => undefined} />
              ) : (
                <Select
                  value={st}
                  options={[{ v: 'free', t: '待连接' },
                            { v: 'unused', t: '不用（输入接无效值，输出悬空）' },
                            { v: 'expose', t: '原样引到顶层引脚' }]}
                  onChange={(v) => setPortState(p, v)}
                />
              )}
            </Row>
          );
        })}
      </Section>

      <Section title="中断">
        {node.irqs.length === 0 && <div className="hint">没有中断输出。</div>}
        {node.irqs.map((q) => {
          const src = `${node.id}.${q.name}`;
          const i = (spec.irqs ?? []).findIndex((x) => x.src === src);
          return (
            <Row key={q.name} label={q.name} hint={`${q.n} 根中断线归并成一根`}>
              <TextInput value={i >= 0 ? (spec.irqs![i].pin ?? '') : ''} placeholder={q.pin ? `${q.pin}（自动命名）` : ''}
                        onCommit={(v) => {
                          const list = [...(spec.irqs ?? [])];
                          if (v.trim()) { if (i >= 0) list[i] = { src, pin: v.trim() }; else list.push({ src, pin: v.trim() }); }
                          else if (i >= 0) list[i] = { src };
                          onChange({ ...spec, irqs: list });
                        }} />
            </Row>
          );
        })}
      </Section>

      <Section title="引脚别名" right={
        <Select value="" options={[{ v: '', t: '添加…' }, ...freeExports.map((e) => ({ v: e.port, t: e.port }))]}
                onChange={(v) => { if (v) up((i) => ({ ...i, pins: { ...(i.pins ?? {}), [v]: '' } })); }} />
      }>
        <div className="hint">引到顶层的引脚名。留空用 IP 描述里的默认名。</div>
        {Object.entries(alias).length === 0 && <div className="hint">都用默认名。</div>}
        {Object.entries(alias).map(([port, pin]) => (
          <Row key={port} label={port}>
            <TextInput value={pin} placeholder={ip?.exports.find((e) => e.port === port)?.pin}
                      onCommit={(v) => up((i) => ({ ...i, pins: { ...(i.pins ?? {}), [port]: v } }))} />
            <Btn onClick={() => up((i) => {
              const pins = { ...(i.pins ?? {}) };
              delete pins[port];
              return { ...i, pins: Object.keys(pins).length ? pins : undefined };
            })}>×</Btn>
          </Row>
        ))}
      </Section>
    </>
  );
}

// ---------------------------------------------------------------- 外部引脚组
function ExtPanel({ spec, view, catalog, node, onChange, onDelete, onToast }: Props & { node: ExtNode }) {
  const ext = spec.external?.find((e) => e.name === node.id);
  if (!ext) return <div className="empty">设计描述里没有外部引脚组 {node.id}</div>;
  const up = (f: (e: Ext) => Ext) => onChange(setExt(spec, node.id, f));
  const proto = catalog?.protocols.find((p) => p.name === node.proto);
  const domainNames = (view?.domains ?? []).map((d) => d.name);
  const defaults: Record<string, any> = proto?.params ?? {};
  return (
    <>
      <Section title="外部引脚组" right={<Btn kind="danger" onClick={onDelete}>删除</Btn>}>
        <div className="big">{node.proto_title} {VER[node.profile] ?? node.profile}</div>
        <div className="hint">顶层上的一组引脚，合起来充当一个{node.role === 'master' ? '主' : '从'}口。{node.npins} 根引脚。</div>
        <Row label="名字">
          <TextInput value={ext.name} onCommit={(v) => {
            const name = v.trim();
            if (!name || name === ext.name) return;
            if (/^[A-Za-z_]\w*$/.test(name)) onChange(renameNode(spec, ext.name, name));
            else onToast('名字要是合法的 Verilog 标识符');
          }} />
        </Row>
        <Row label="协议">{node.proto_title}</Row>
        <Row label="版本档">
          <Select value={node.profile} options={(proto?.profiles ?? [{ name: node.profile, label: node.profile }]).map((x) => ({ v: x.name, t: x.label }))}
                  onChange={(v) => up((e) => ({ ...e, profile: v }))} />
        </Row>
        <Row label="角色">
          <Select value={ext.role ?? 'master'} options={[{ v: 'master', t: '主口（信号从引脚进顶层）' }, { v: 'slave', t: '从口（顶层把信号送出去）' }]}
                  onChange={(v) => up((e) => ({ ...e, role: v as 'master' | 'slave' }))} />
        </Row>
        <Row label="时钟域">
          <Select value={ext.clock ?? ''} options={[{ v: '', t: '（未指定）' }, ...domainNames.map((d) => ({ v: d, t: d }))]}
                  onChange={(v) => up((e) => ({ ...e, clock: v || undefined }))} />
        </Row>
        <Row label="备注"><TextInput value={ext.note ?? ''} onCommit={(v) => up((e) => ({ ...e, note: v || undefined }))} /></Row>
      </Section>

      <Section title="参数">
        <KeyValue value={ext.params ?? {}} defaults={defaults}
                  onChange={(next) => up((e) => ({ ...e, params: Object.keys(next).length ? next : undefined }))} />
      </Section>

      <Section title="引脚">
        <Row label="名字前缀" hint="引脚名 = 前缀 + 信号名，例如 dbg_ + awvalid">
          <TextInput value={ext.naming?.prefix ?? ''} placeholder={`${node.id}_`}
                    onCommit={(v) => up((e) => {
                      const naming = { ...(e.naming ?? {}) };
                      if (v && v !== `${node.id}_`) naming.prefix = v; else delete naming.prefix;
                      return { ...e, naming: Object.keys(naming).length ? naming : undefined };
                    })} />
        </Row>
        <Row label="只引出" hint="逗号分隔的信号名；留空 = 这个版本档该有的信号都引出">
          <TextInput value={(ext.only ?? []).join(', ')} placeholder="全部"
                    onCommit={(v) => up((e) => {
                      const only = v.split(',').map((x) => x.trim()).filter(Boolean);
                      return { ...e, only: only.length ? only : undefined };
                    })} />
        </Row>
        <Row label="引脚别名">
          <KvLines value={ext.pins} placeholder="信号名: 引脚名" onCommit={(pins) => up((e) => ({ ...e, pins: Object.keys(pins).length ? pins : undefined }))} />
        </Row>
        <Row label="默认值" hint="对端没有这个信号时接的常量">
          <KvLines value={ext.ties} placeholder="信号名: 常量（如 1'b0）" onCommit={(ties) => up((e) => ({ ...e, ties: Object.keys(ties).length ? ties : undefined }))} />
        </Row>
        <Row label="现在的引脚"><div className="pin-list">{node.pins.map((x) => <code key={x}>{x}</code>)}</div></Row>
      </Section>
    </>
  );
}

// ---------------------------------------------------------------- 连线
function EdgePanel({ spec, view, tag, onChange, onDelete }: Props & { tag: string }) {
  let idx = connIndex(spec, tag);
  if (idx < 0 && /^r\d+$/.test(tag)) idx = Number(tag.slice(1)) - 1;      // 还展不开时的临时编号
  const conn = spec.connections?.[idx];
  if (!conn) return <div className="empty">这条连线已经不在设计描述里了</div>;
  const edge: SocEdge | null = view?.edges.find((e) => e.id === tag) ?? null;
  const ports = view?.nodes.flatMap((n) => n.ports) ?? [];
  const pm = ports.find((p) => p.id === conn.m);
  const ps = ports.find((p) => p.id === conn.s);
  const up = (f: (c: Conn) => Conn) => onChange(setConn(spec, idx, f));
  const shared = pm?.kind === 'shared' || ps?.kind === 'shared';
  const addr = view?.addr.find((a) => a.tag === tag);
  const name = (p: Port | undefined) => (p ? `${p.title}/${VER[p.profile] ?? p.profile} ${p.role === 'master' ? '主口' : '从口'}` : '?');
  return (
    <>
      <Section title="成组连接" right={<Btn kind="danger" onClick={onDelete}>断开</Btn>}>
        <div className="big">{conn.m} <span className="arrow">→</span> {conn.s}</div>
        <div className="hint">{name(pm)} → {name(ps)}{edge?.signals != null ? ` · ${edge.signals} 根信号` : ''}</div>
        {edge && !edge.same && (
          <div className="hint">{VER[edge.pm ?? ''] ?? edge.pm} → {VER[edge.ps ?? ''] ?? edge.ps}：两端版本不同，下面列出逐信号的处理。</div>
        )}
        <Row label="备注"><TextInput value={conn.note ?? ''} onCommit={(v) => up((c) => ({ ...c, note: v || undefined }))} /></Row>
      </Section>

      {shared && (
        <Section title="地址">
          <div className="hint">共享总线（APB / AHB）上每个从设备一个基地址。
            {addr?.auto ? ` 这一条是自动分配的：${hex(addr.base)}（${sizeText(addr.size)}）。` : ' 留空 = 自动分配。'}</div>
          <Row label="基地址"><HexInput value={conn.base} onCommit={(v) => up((c) => ({ ...c, base: v }))} placeholder="自动" /></Row>
          <Row label="窗口大小"><HexInput value={conn.size} onCommit={(v) => up((c) => ({ ...c, size: v }))} placeholder={sizeText(addr?.size) || '按地址位宽'} /></Row>
        </Section>
      )}
      {pm?.addr && (
        <Section title="地址窗口（上游译码）">
          <div className="hint">互连主口上的地址窗口：写进互连的参数，决定这个口响应哪一段地址。</div>
          <Row label="起点"><HexInput value={conn.window?.base} onCommit={(v) => up((c) => ({ ...c, window: v != null ? { base: v, size: conn.window?.size ?? 0 } : undefined }))} /></Row>
          <Row label="大小"><HexInput value={conn.window?.size} onCommit={(v) => up((c) => ({ ...c, window: conn.window?.base != null && v != null ? { base: conn.window.base, size: v } : undefined }))} /></Row>
        </Section>
      )}
      <Section title="其它">
        <label className="check">
          <input type="checkbox" checked={!!conn.async}
                 onChange={(e) => up((c) => ({ ...c, async: e.target.checked || undefined }))} />
          这条通路跨时钟域是有意的（不再提醒）
        </label>
        <Row label="默认值" hint="对端没有这个信号时接的常量；写在这里比写在 IP 描述里优先">
          <KvLines value={conn.ties} placeholder="信号名: 常量（如 1'b0）" onCommit={(ties) => up((c) => ({ ...c, ties: Object.keys(ties).length ? ties : undefined }))} />
        </Row>
      </Section>

      {edge && <SignalTable edge={edge} />}
    </>
  );
}

/** 这条连接展开后的逐信号表。 */
function SignalTable({ edge }: { edge: SocEdge }) {
  const [filter, setFilter] = useState(0);
  const rows = edge.rows.filter((r) => filter === 0 || r.action !== 'direct');
  return (
    <Section title="逐信号" right={
      <Select value={String(filter)} onChange={(v) => setFilter(Number(v))}
              options={[{ v: '0', t: '全部' }, { v: '1', t: '只看非直连' }]} />
    }>
      {edge.rows.length === 0 && <div className="hint">还没有展开结果（设计描述里有错误）。</div>}
      <table className="sig">
        <thead><tr><th>信号</th><th>主口</th><th>从口</th><th>处理</th></tr></thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i} className={`a-${r.action}`}>
              <td>{r.signal}</td>
              <td className="mono">{r.m_port !== '-' ? r.m_port : ''}{r.m_w != null ? ` ⟨${r.m_w}⟩` : ''}</td>
              <td className="mono">{r.s_port !== '-' ? r.s_port : ''}{r.s_w != null ? ` ⟨${r.s_w}⟩` : ''}</td>
              <td title={r.note}>{ACTION[r.action] ?? r.action}{r.note && <span className="sig-note">{r.note}</span>}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {edge.diags.length > 0 && (
        <div className="hint">
          {edge.diags.map((d, i) => <div key={i} className={`d-${d.level}`}>{d.code}：{d.msg}</div>)}
        </div>
      )}
    </Section>
  );
}
