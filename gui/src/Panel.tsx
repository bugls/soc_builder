/** 画布下面的面板：诊断、地址表、顶层引脚、生成结果。 */
import { useEffect, useState } from 'react';
import type { Diag, RunResult, View } from './types';
import { hex, sizeText } from './util';
import { Icon, type IconName } from './Icon';

export type Tab = 'diag' | 'addr' | 'pins' | 'out';

interface Props {
  view: View | null;
  result: RunResult | null;
  /** 外面要求切到某一页（生成 / 检查之后自动切过去）。 */
  goto: { tab: Tab; n: number };
  onLocate: (d: Diag) => void;
  onShowFile: (path: string) => void;
}

export function Panel({ view, result, goto, onLocate, onShowFile }: Props) {
  const [tab, setTab] = useState<Tab>('diag');
  const [lv, setLv] = useState('all');
  const [q, setQ] = useState('');
  useEffect(() => { if (goto.n) setTab(goto.tab); }, [goto.n]);   // 只认计数，不认对象
  const diags = view?.diags ?? [];
  const errs = diags.filter((d) => d.level === 'error').length;
  const warns = diags.filter((d) => d.level === 'warning').length;
  const elabErr = result?.elab ? result.elab.errors : 0;
  const shown = diags.filter((d) =>
    (lv === 'all' || d.level === lv) && (!q || d.msg.includes(q) || d.code.includes(q)));
  const pins = view?.pins ?? [];
  const pinsShown = pins.filter((p) => !q || p.name.toLowerCase().includes(q.toLowerCase()));
  const byDir = (dir: string) => pins.filter((p) => p.dir === dir).length;
  const addr = view?.addr ?? [];
  return (
    <div className="panel">
      <div className="panel-tabs">
        <TabBtn on={tab === 'diag'} icon="alert" onClick={() => { setTab('diag'); setQ(''); }}>
          诊断{errs ? <b className="e">{errs}</b> : null}{warns ? <b className="w">{warns}</b> : null}
          {elabErr ? <b className="e">详细化 {elabErr}</b> : null}
        </TabBtn>
        <TabBtn on={tab === 'addr'} icon="list" onClick={() => { setTab('addr'); setQ(''); }}>地址表 <b>{addr.length}</b></TabBtn>
        <TabBtn on={tab === 'pins'} icon="pin" onClick={() => { setTab('pins'); setQ(''); }}>顶层引脚 <b>{pins.length}</b></TabBtn>
        <TabBtn on={tab === 'out'} icon="package" onClick={() => { setTab('out'); setQ(''); }}>生成结果 <b>{result?.files?.length ?? 0}</b></TabBtn>
        {tab === 'diag' && (
          <select className="in slim" value={lv} onChange={(e) => setLv(e.target.value)}>
            <option value="all">全部级别</option><option value="error">错误</option>
            <option value="warning">警告</option><option value="info">提示</option>
          </select>
        )}
        {(tab === 'diag' || tab === 'pins') && (
          <input className="in slim wide" placeholder={tab === 'diag' ? '筛选诊断…' : '找引脚…'} value={q} onChange={(e) => setQ(e.target.value)} />
        )}
        {tab === 'pins' && (
          <span className="dim small">输入 {byDir('input')} · 输出 {byDir('output')} · 双向 {byDir('inout')}</span>
        )}
        {tab === 'diag' && <span className="dim small">点一条定位到画布上的节点或连线</span>}
      </div>
      <div className="panel-body">
        {tab === 'diag' && (shown.length === 0 ? (
          <div className="empty-state">
            <span className="es-ic"><Icon name="check" size={17} /></span>
            没有诊断。
          </div>
        ) : shown.map((d, i) => (
          <div key={i} className={`diag d-${d.level}`} onClick={() => onLocate(d)}>
            <span className="ic">{d.level === 'error' ? '✕' : d.level === 'warning' ? '⚠' : 'i'}</span>
            <span className="code">{d.code}</span>
            <span className="msg">{d.msg}</span>
            {Object.entries(d.where ?? {}).map(([k, v]) => <span key={k} className="where">{k}={v}</span>)}
          </div>
        )))}
        {tab === 'addr' && (
          <table className="tbl">
            <thead><tr><th>从设备</th><th>IP</th><th>所在总线</th><th>基地址</th><th>大小</th><th></th></tr></thead>
            <tbody>
              {addr.map((a, i) => (
                <tr key={i}>
                  <td>{a.inst}</td><td className="dim">{a.ip}</td><td className="mono">{a.bus}</td>
                  <td className="mono">{hex(a.base)}</td><td>{sizeText(a.size)}</td><td>{a.auto ? '自动分配' : ''}</td>
                </tr>
              ))}
              {!addr.length && <tr><td colSpan={6} className="hint pad">共享总线上还没有从设备。</td></tr>}
            </tbody>
          </table>
        )}
        {tab === 'pins' && (
          <table className="tbl">
            <thead><tr><th>引脚</th><th>方向</th><th>位宽</th></tr></thead>
            <tbody>
              {pinsShown.slice(0, 600).map((p) => (
                <tr key={p.name}><td className="mono">{p.name}</td><td>{p.dir}</td><td>{p.width ?? 1}</td></tr>
              ))}
              {pinsShown.length > 600 && <tr><td colSpan={3} className="hint">只列出前 600 根，完整列表在生成的顶层文件里。</td></tr>}
              {!pinsShown.length && <tr><td colSpan={3} className="hint pad">{pins.length ? '没有匹配的引脚。' : '设计描述里有错误，还列不出顶层引脚。'}</td></tr>}
            </tbody>
          </table>
        )}
        {tab === 'out' && (!(result?.files?.length) ? (
          <div className="empty-state">
            <span className="es-ic"><Icon name="package" size={17} /></span>
            点工具栏的"生成"或"检查"之后，这里列出输出的文件。
          </div>
        ) : (
          <div className="outbox">
            <div className="hint">输出目录 <code>{result?.out}</code></div>
            <div className="files">
              {result!.files!.map((f) => (
                <button key={f} className="file" onClick={() => onShowFile(f)} title="点击查看内容">
                  <Icon name="fileText" size={13} />{f}
                </button>
              ))}
            </div>
            {result?.elab && <pre className="elab">{result.elab.lines.join('\n')}</pre>}
          </div>
        ))}
      </div>
    </div>
  );
}

function TabBtn({ on, onClick, icon, children }: { on: boolean; onClick: () => void; icon: IconName; children: React.ReactNode }) {
  return (
    <button className={`tab ${on ? 'on' : ''}`} onClick={onClick}><Icon name={icon} />{children}</button>
  );
}
