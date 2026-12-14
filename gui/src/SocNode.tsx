/** 画布上的节点。IP 实例是一张卡片：每个接口一行，行两端是 React Flow 的锚点。
 *  外部引脚组（和顶层打交道的信号）不画成方块，画成一支箭头形的端口标签：尖头指着信号的流向。 */
import { Handle, Position } from '@xyflow/react';
import type { Node, NodeProps } from '@xyflow/react';
import type { ExtNode, IpNode, Port, SNode } from './types';
import { CAT, famClass } from './util';

export type SocNodeData = {
  node: SNode;
  dragging: string | null;   // 正在从这个主口拖线（是它的 id）
  canTarget: string[];        // 拖线时可以落下的从口
  picked: string[];           // 点选出来准备一次连上的从口
  onPick: (p: Port) => void;
};
export type SocRFNode = Node<SocNodeData, 'soc'>;

const stateClass = (p: Port): string =>
  /^c\d+$/.test(p.state) ? 'on' : /^r\d+$/.test(p.state) ? 'bad' : p.state;

/** 锚点上的类：按族着色；拖线时能落的放大发亮，不能落的变淡。 */
const handleClass = (p: Port, { dragging, canTarget }: Pick<SocNodeData, 'dragging' | 'canTarget'>): string =>
  `f-${famClass(p)} ${dragging ? (canTarget.includes(p.id) ? 'yes' : p.id === dragging ? 'from' : 'no') : ''}`;

const hint = (p: Port) =>
  `${p.title}/${p.profile} ${p.role === 'master' ? '主口' : '从口'}，${p.n} 根信号` +
  (p.domain ? `，${p.domain} 时钟域` : '') +
  (p.kind === 'bus' ? '；点对点，只能连一个' : '；可以连多个从口');

export function SocNode({ data }: NodeProps<SocRFNode>) {
  const n = data.node;
  return n.kind === 'ext' ? <ExtTag n={n} data={data} /> : <IpCard n={n} data={data} />;
}

function IpCard({ n, data }: { n: IpNode; data: SocNodeData }) {
  const { picked, onPick } = data;
  const cat = CAT[n.category] ?? n.category;
  return (
    <div className={`soc ip cat-${n.category} ${n.error ? 'bad' : ''}`}>
      <div className="soc-head">
        <div className="soc-title" title={n.title}>{n.title}</div>
        <div className="soc-sub">
          <span className="sub-id">{n.id}</span>
          <span className="sub2">{n.ip}</span>
          <span className="tag">{n.example ? '示例空壳' : cat}</span>
        </div>
      </div>
      <div className="soc-body">
        {n.ports.length === 0 && (
          <div className="soc-empty">
            {n.error ? 'IP 库里没有这个 IP' : '没有总线接口（只提供时钟 / 复位 / 引脚）'}
          </div>
        )}
        {n.ports.map((p) => (
          <div key={p.id} className={`port-row p-${p.side}`}>
            {p.side === 'in' && <Handle type="target" position={Position.Left} id={p.id} className={handleClass(p, data)} />}
            <button
              className={`chip f-${famClass(p)} s-${stateClass(p)} ${picked.includes(p.id) ? 'pick' : ''}`}
              onClick={(e) => { e.stopPropagation(); onPick(p); }}
              title={`${hint(p)}\n${cat}`}
            >
              <span className="chip-label">{p.label}</span>
              <span className="chip-name">{p.name}</span>
              <span className="chip-n">{p.n}</span>
            </button>
            {p.side === 'out' && <Handle type="source" position={Position.Right} id={p.id} className={handleClass(p, data)} />}
          </div>
        ))}
      </div>
      {n.note && <div className="soc-note" title={n.note}>{n.note}</div>}
    </div>
  );
}

/** 外部引脚组：一支箭头形的标签，颜色跟协议族走。主口尖头朝右、线从尖头出来；从口线从左边进去。 */
function ExtTag({ n, data }: { n: ExtNode; data: SocNodeData }) {
  const p = n.ports[0];
  if (!p) return <div className="ext-tag" />;
  const role = n.role === 'master' ? '主口' : '从口';
  const cls = `f-${famClass(p)} ${data.picked.includes(p.id) ? 'pick' : ''}`;
  const hs = { id: p.id, className: handleClass(p, data) };
  return (
    <div className={`ext-tag ${cls}`}>
      {p.side === 'out'
        ? <Handle type="source" position={Position.Right} {...hs} />
        : <Handle type="target" position={Position.Left} {...hs} />}
      <button className="ext-shape"
              onClick={(e) => { e.stopPropagation(); data.onPick(p); }}
              title={`${n.title}\n${p.title}/${p.profile} ${role}，${p.n} 根引脚${p.domain ? `，${p.domain} 时钟域` : ''}`}>
        <span className="ext-body">
          <span className="ext-l1">
            <span className="ext-name">{n.name}</span>
            <span className="ext-ver">{p.label}</span>
          </span>
          <span className="ext-l2">顶层引脚 · {role} · {n.npins} 根</span>
        </span>
      </button>
    </div>
  );
}
