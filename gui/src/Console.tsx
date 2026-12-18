/** 控制台（参考 Vivado 下面的 Messages / Tcl Console）：诊断、生成结果、顶层引脚、命令行。 */
import { useEffect, useRef, useState, type ReactNode } from 'react';
import type { Diag, Level, RunResult, View } from './types';
import { Icon, type IconName } from './Icon';

export type CTab = 'diag' | 'out' | 'pins' | 'term';
export interface LogLine { kind: 'cmd' | 'out' | 'ok' | 'err' | 'info'; text: string }

interface Props {
  view: View | null;
  result: RunResult | null;
  /** 外面要求切到某一页（生成 / 检查之后自动切过去）。 */
  goto: { tab: CTab; n: number };
  onLocate: (d: Diag) => void;
  onShowFile: (path: string) => void;
  log: LogLine[];
  onCommand: (cmd: string) => void;
  onCollapse: () => void;
}

const LEVELS: { lv: Level; icon: IconName; label: string }[] = [
  { lv: 'error', icon: 'xCircle', label: '错误' }, { lv: 'warning', icon: 'warn', label: '警告' }, { lv: 'info', icon: 'info', label: '提示' },
];

export function Console({ view, result, goto, onLocate, onShowFile, log, onCommand, onCollapse }: Props) {
  const [tab, setTab] = useState<CTab>('diag');
  const [show, setShow] = useState<Record<Level, boolean>>({ error: true, warning: true, info: true });
  const [q, setQ] = useState('');
  useEffect(() => { if (goto.n) setTab(goto.tab); }, [goto.n]);   // 只认计数，不认对象
  const diags = view?.diags ?? [];
  const count = (lv: Level) => diags.filter((d) => d.level === lv).length;
  const shown = diags.filter((d) => show[d.level] && (!q || d.msg.includes(q) || d.code.includes(q)));
  const elabErr = result?.elab ? result.elab.errors : 0;
  const pins = view?.pins ?? [];
  const pinsShown = pins.filter((p) => !q || p.name.toLowerCase().includes(q.toLowerCase()));
  const byDir = (dir: string) => pins.filter((p) => p.dir === dir).length;
  const files = result?.files ?? [];
  const flip = (lv: Level) => setShow((old) => ({ ...old, [lv]: !old[lv] }));
  return (
    <div className="console-box">
      <div className="panel-tabs">
        <TabBtn on={tab === 'diag'} icon="alert" onClick={() => { setTab('diag'); setQ(''); }}>
          诊断{count('error') ? <b className="e">{count('error')}</b> : null}{count('warning') ? <b className="w">{count('warning')}</b> : null}
          {elabErr ? <b className="e">详细化 {elabErr}</b> : null}
        </TabBtn>
        <TabBtn on={tab === 'out'} icon="package" onClick={() => setTab('out')}>生成结果 <b>{files.length}</b></TabBtn>
        <TabBtn on={tab === 'pins'} icon="pin" onClick={() => { setTab('pins'); setQ(''); }}>顶层引脚 <b>{pins.length}</b></TabBtn>
        <TabBtn on={tab === 'term'} icon="terminal" onClick={() => setTab('term')}>命令行</TabBtn>
        <span className="grow" />
        {tab === 'diag' && (
          <>
            {LEVELS.map((l) => (
              <button key={l.lv} className={`flt d-${l.lv} ${show[l.lv] ? 'on' : ''}`} onClick={() => flip(l.lv)}
                      title={`${show[l.lv] ? '隐藏' : '显示'}${l.label}`}>
                <Icon name={l.icon} size={14} /><span>{count(l.lv)}</span>
              </button>
            ))}
            <input className="in slim wide" placeholder="筛选诊断…" value={q} onChange={(e) => setQ(e.target.value)} />
            <span className="dim small">点一条定位到画布上的节点或连线</span>
          </>
        )}
        {tab === 'pins' && (
          <>
            <input className="in slim wide" placeholder="找引脚…" value={q} onChange={(e) => setQ(e.target.value)} />
            <span className="dim small">输入 {byDir('input')} · 输出 {byDir('output')} · 双向 {byDir('inout')}</span>
          </>
        )}
        <button className="icon-btn" onClick={onCollapse} title='收起控制台（菜单"视图"里可以再打开）'><Icon name="chevD" size={15} /></button>
      </div>
      <div className="panel-body">
        {tab === 'diag' && (shown.length === 0 ? (
          <div className="empty-state">
            <span className="es-ic"><Icon name="check" size={17} /></span>
            {diags.length ? '这一级别的诊断都隐藏了。' : '没有诊断。'}
          </div>
        ) : shown.map((d, i) => (
          <div key={i} className={`diag d-${d.level}`} onClick={() => onLocate(d)}>
            <span className="ic">{d.level === 'error' ? '✕' : d.level === 'warning' ? '⚠' : 'i'}</span>
            <span className="code">{d.code}</span>
            <span className="msg">{d.msg}</span>
            {Object.entries(d.where ?? {}).map(([k, v]) => <span key={k} className="where">{k}={v}</span>)}
          </div>
        )))}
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
        {tab === 'out' && (files.length === 0 ? (
          <div className="empty-state">
            <span className="es-ic"><Icon name="package" size={17} /></span>
            运行"生成"或"检查"之后，这里列出输出的文件。
          </div>
        ) : (
          <div className="outbox">
            <div className="hint">输出目录 <code>{result?.out}</code></div>
            <div className="files">
              {files.map((f) => (
                <button key={f} className="file" onClick={() => onShowFile(f)} title="点击查看内容">
                  <Icon name="fileText" size={13} />{f}
                </button>
              ))}
            </div>
            {result?.elab && <pre className="elab">{result.elab.lines.join('\n')}</pre>}
          </div>
        ))}
        {tab === 'term' && <Term log={log} onCommand={onCommand} />}
      </div>
    </div>
  );
}

function TabBtn({ on, onClick, icon, children }: { on: boolean; onClick: () => void; icon: IconName; children: ReactNode }) {
  return (
    <button className={`tab ${on ? 'on' : ''}`} onClick={onClick}><Icon name={icon} />{children}</button>
  );
}

/** 命令行：上面是回显，下面可以输入命令（上下方向键翻历史）。 */
function Term({ log, onCommand }: { log: LogLine[]; onCommand: (cmd: string) => void }) {
  const [hist, setHist] = useState<string[]>([]);
  const [back, setBack] = useState(-1);          // 往回翻了几条；-1 = 正在输入新命令
  const [v, setV] = useState('');
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => { ref.current?.scrollTo(0, ref.current.scrollHeight); }, [log]);
  const submit = () => {
    const c = v.trim();
    if (!c) return;
    setHist((h) => [...h, c]);
    setBack(-1);
    setV('');
    onCommand(c);
  };
  const pick = (n: number) => { setBack(n); setV(n < 0 ? '' : hist[hist.length - 1 - n] ?? ''); };
  return (
    <div className="term">
      <div className="term-log" ref={ref}>
        {log.length === 0 && <div className="tl info">输入 help 看可用命令。</div>}
        {log.map((l, i) => (
          <div key={i} className={`tl ${l.kind}`}>{l.kind === 'cmd' && <span className="prompt">soc_builder&gt; </span>}{l.text}</div>
        ))}
      </div>
      <div className="term-in">
        <span className="prompt">soc_builder&gt;</span>
        <input value={v} onChange={(e) => setV(e.target.value)} spellCheck={false} placeholder="输入命令，回车执行（help 查看）"
               onKeyDown={(e) => {
                 if (e.key === 'Enter') submit();
                 else if (e.key === 'ArrowUp') { e.preventDefault(); pick(Math.min(back + 1, hist.length - 1)); }
                 else if (e.key === 'ArrowDown') { e.preventDefault(); pick(back - 1); }
               }} />
      </div>
    </div>
  );
}
