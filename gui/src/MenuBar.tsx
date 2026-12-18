/** 菜单栏（参考 Vivado / Eclipse）：点一下展开，点外面或 Esc 收起；菜单开着时鼠标移到别的菜单上直接切过去。 */
import { useEffect, useRef, useState } from 'react';

export type MenuEntry = { label: string; shortcut?: string; checked?: boolean; disabled?: boolean; action?: () => void };
export type Menu = { label: string; items: (MenuEntry | 'sep')[] };

export function MenuBar({ menus }: { menus: Menu[] }) {
  const [open, setOpen] = useState<string | null>(null);
  const clicked = useRef<string | null>(null);   // 用"点"的方式打开的那个菜单
  const ref = useRef<HTMLDivElement>(null);
  /** 点标题：只有点开的那个菜单再点一次才收起；别的菜单是鼠标移过来切到的，点它就让它留在这。 */
  const tap = (label: string) => {
    if (open === label && clicked.current === label) { setOpen(null); clicked.current = null; }
    else { setOpen(label); clicked.current = label; }
  };
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) { setOpen(null); clicked.current = null; } };
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') { e.stopPropagation(); setOpen(null); clicked.current = null; } };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => { document.removeEventListener('mousedown', onDown); document.removeEventListener('keydown', onKey); };
  }, [open]);
  return (
    <div className="menubar" ref={ref}>
      {menus.map((m) => (
        <div key={m.label} className="menuwrap">
          <button className={`mbtn ${open === m.label ? 'on' : ''}`}
                  onClick={() => tap(m.label)}
                  onMouseEnter={() => { if (open) setOpen(m.label); }}>{m.label}</button>
          {open === m.label && (
            <div className="menu-pop">
              {m.items.map((it, i) => it === 'sep' ? <div key={i} className="menu-sep" /> : (
                <button key={it.label} className="mitem" disabled={it.disabled}
                        onClick={() => { setOpen(null); it.action?.(); }}>
                  <span className="mcheck">{it.checked ? '✓' : ''}</span>{it.label}
                  {it.shortcut && <span className="msc">{it.shortcut}</span>}
                </button>
              ))}
            </div>
          )}
        </div>
      ))}
    </div>
  );
}
