/** 流程导航（参考 Vivado 的 Flow Navigator）：一组一组的步骤。
 *  能运行的项前面带绿色 ▶，跑完在下面显示结果；设计改过之后，上一次的结果标成"已改动"。 */
import { Icon, type IconName } from './Icon';
import type { RunResult } from './types';

export type Stage = 'validate' | 'build' | 'check';
export type LastRun = RunResult & { stale: boolean };

interface Props {
  busy: boolean;
  stage: string;
  /** 生成 / 检查上一次的结果（校验的结果直接看当前设计的诊断数）。 */
  last: Partial<Record<Stage, LastRun>>;
  /** 当前设计的校验结果；还没校验过是 null。 */
  valid: { errs: number; warns: number } | null;
  onOpen: () => void;
  onSave: () => void;
  onNew: () => void;
  onYaml: () => void;
  onRun: (st: Stage) => void;
  onLayout: () => void;
  onFit: () => void;
  onOut: () => void;
}

interface Stat { text: string; tone: 'ok' | 'warn' | 'bad' | 'mute' }

const done = (r: LastRun | undefined, okText: (r: RunResult) => string): Stat | null =>
  !r ? null
    : r.stale ? { text: '设计已改动，重新运行', tone: 'mute' }
    : r.ok ? { text: okText(r), tone: 'ok' }
    : { text: `没通过（${r.errors} 个错误）`, tone: 'bad' };

export function FlowNav(p: Props) {
  const running = (st: Stage) => p.busy && p.stage === st;
  const v: Stat | null = !p.valid ? null
    : p.valid.errs ? { text: `${p.valid.errs} 个错误`, tone: 'bad' }
    : p.valid.warns ? { text: `通过 · ${p.valid.warns} 个警告`, tone: 'warn' }
    : { text: '通过', tone: 'ok' };
  const built = p.last.build;
  const files = built && !built.stale && built.ok ? built.files?.length ?? 0 : 0;
  return (
    <>
      <div className="panel-h">流程导航</div>
      <div className="flow">
        <div className="fsec">工程管理</div>
        <Item icon="folderOpen" label="打开…" shortcut="Ctrl+O" onClick={p.onOpen} />
        <Item icon="save" label="保存" shortcut="Ctrl+S" onClick={p.onSave} />
        <Item icon="filePlus" label="新建" onClick={p.onNew} />
        <Item icon="code" label="编辑 YAML…" onClick={p.onYaml} />

        <div className="fsec">集成</div>
        <Run label="校验" running={running('validate')} stat={v} onClick={() => p.onRun('validate')}
             hint="校验设计描述：角色、位宽、地址窗口、时钟域……" />
        <Item icon="network" label="自动布局" onClick={p.onLayout} />
        <Item icon="fit" label="适应窗口" onClick={p.onFit} />

        <div className="fsec">生成</div>
        <Run label="生成" running={running('build')} stat={done(built, (r) => `完成 · ${r.files?.length ?? 0} 个文件`)}
             onClick={() => p.onRun('build')} hint="生成顶层 Verilog、地址表、连线文档" />
        <Item icon="package" label="打开生成结果" sub disabled={!files} onClick={p.onOut} />
        <Run label="检查" running={running('check')} onClick={() => p.onRun('check')}
             stat={done(p.last.check, (r) => (r.elab ? `ELAB_OK · ${r.elab.errors} 错误 ${r.elab.warnings} 警告` : '完成'))}
             hint="生成之后用 pyslang 详细化，要求 0 错误" />
      </div>
    </>
  );
}

function Item({ icon, label, shortcut, sub, disabled, onClick }: {
  icon: IconName; label: string; shortcut?: string; sub?: boolean; disabled?: boolean; onClick: () => void;
}) {
  return (
    <button className={`fitem ${sub ? 'sub' : ''}`} onClick={onClick} disabled={disabled}>
      <Icon name={icon} size={14} /><span className="fl">{label}</span>
      {shortcut && <span className="ksc">{shortcut}</span>}
    </button>
  );
}

function Run({ label, running, stat, onClick, hint }: { label: string; running: boolean; stat: Stat | null; onClick: () => void; hint: string }) {
  return (
    <>
      <button className={`fitem run ${running ? 'busy' : ''}`} onClick={onClick} disabled={running} title={hint}>
        <span className="runic">{running ? <span className="spinner" /> : <Icon name="play" size={13} />}</span>
        <span className="fl">{label}{running ? '中…' : ''}</span>
      </button>
      {stat && <div className={`fstat ${stat.tone}`}>{stat.text}</div>}
    </>
  );
}
