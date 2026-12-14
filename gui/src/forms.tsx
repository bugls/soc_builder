/** 属性面板用的小控件。 */
import { useEffect, useState } from 'react';
import { parseNum } from './util';

export function Section({ title, children, right }: { title: string; children: React.ReactNode; right?: React.ReactNode }) {
  return (
    <div className="sec">
      <div className="sec-h"><span>{title}</span>{right}</div>
      {children}
    </div>
  );
}

export function Row({ label, children, hint }: { label: string; children: React.ReactNode; hint?: string }) {
  return (
    <div className="row">
      <span className="rl" title={label}>{label}</span>
      <div className="rc">{children}</div>
      {hint && <div className="rh">{hint}</div>}
    </div>
  );
}

/** 失焦或回车才提交的文本框（每个按键都改设计描述的话，光标会跳）。 */
export function TextInput({ value, onCommit, placeholder, width, disabled }: {
  value: string; onCommit: (v: string) => void; placeholder?: string; width?: number; disabled?: boolean;
}) {
  const [v, setV] = useState(value);
  useEffect(() => { setV(value); }, [value]);
  const commit = () => { if (v !== value) onCommit(v); };
  return (
    <input
      className="in" style={width ? { width } : undefined} value={v} placeholder={placeholder} disabled={disabled}
      onChange={(e) => setV(e.target.value)}
      onBlur={commit}
      onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur(); }}
    />
  );
}

/** 地址输入框：按 0x1000_0000 显示，空 = 没写。 */
export function HexInput({ value, onCommit, placeholder }: {
  value: number | undefined | null; onCommit: (v: number | undefined) => void; placeholder?: string;
}) {
  const text = value == null ? '' : '0x' + (value >>> 0).toString(16).toUpperCase().padStart(8, '0').replace(/^(.{4})(.{4})$/, '$1_$2');
  return <TextInput value={text} placeholder={placeholder} onCommit={(v) => onCommit(parseNum(v))} />;
}

export function Select({ value, options, onChange, disabled }: {
  value: string; options: { v: string; t: string }[]; onChange: (v: string) => void; disabled?: boolean;
}) {
  return (
    <select className="in" value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)}>
      {options.map((o) => <option key={o.v} value={o.v}>{o.t}</option>)}
    </select>
  );
}

/** 键值表（参数）：一行一个，值留空 = 用默认值。 */
export function KeyValue({ value, defaults, onChange }: {
  value: Record<string, any>; defaults: Record<string, any>; onChange: (next: Record<string, any>) => void;
}) {
  const keys = [...new Set([...Object.keys(defaults ?? {}), ...Object.keys(value ?? {})])];
  const val = (k: string) => String(value?.[k] ?? defaults?.[k] ?? '');
  return (
    <div className="kv">
      {keys.map((k) => (
        <div className="kv-row" key={k}>
          <span className={'kv-k' + (k in (defaults ?? {}) ? '' : ' unknown')}>{k}</span>
          <TextInput value={val(k)} onCommit={(v) => {
            const next = { ...(value ?? {}) };
            if (v.trim() === '' || v.trim() === String(defaults?.[k] ?? '')) delete next[k]; else next[k] = v;
            onChange(next);
          }} />
        </div>
      ))}
      {keys.length === 0 && <div className="dim small">没有参数</div>}
    </div>
  );
}

/** 多行文本，一行一条 "键: 值"（ties、引脚别名）。 */
export function KvLines({ value, onCommit, placeholder }: {
  value: Record<string, string> | undefined; onCommit: (next: Record<string, string>) => void; placeholder: string;
}) {
  const text = Object.entries(value ?? {}).map(([k, v]) => `${k}: ${v}`).join('\n');
  return (
    <textarea
      className="in ta" rows={3} placeholder={placeholder} defaultValue={text} key={text}
      onBlur={(e) => {
        const out: Record<string, string> = {};
        for (const raw of e.target.value.split('\n')) {
          const line = raw.trim();
          const k = line.indexOf(':');
          if (!line || k < 0) continue;
          out[line.slice(0, k).trim()] = line.slice(k + 1).trim();
        }
        onCommit(out);
      }}
    />
  );
}

export function Btn({ children, onClick, kind, title, disabled }: {
  children: React.ReactNode; onClick: () => void; kind?: 'primary' | 'danger'; title?: string; disabled?: boolean;
}) {
  return (
    <button className={`btn ${kind ?? ''}`} onClick={onClick} title={title} disabled={disabled}>{children}</button>
  );
}
