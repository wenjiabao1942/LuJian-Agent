import { useState } from 'react';
import { Check, ChevronDown, Route } from 'lucide-react';
import type { RoadEntry } from './connected';
import './road-list.css';

type Props = {
  roads: RoadEntry[];
  selectedId: string | null;
  onPick: (matches: RoadEntry[]) => void;
};

export default function RoadList({ roads, selectedId, onPick }: Props) {
  const [expanded, setExpanded] = useState<string | null>(null);
  const groups = new Map<string, RoadEntry[]>();
  for (const road of roads) {
    const entries = groups.get(road.name);
    if (entries) entries.push(road);
    else groups.set(road.name, [road]);
  }

  return <section className="road-list" aria-label="道路列表" id="road-list">
    <div className="road-list-heading">
      <strong>道路列表</strong>
      <span>{groups.size} 条道路 · {roads.length} 个方向</span>
    </div>
    <div className="road-list-scroll">
      {!groups.size && <p className="road-list-empty">没有匹配的道路</p>}
      {Array.from(groups, ([name, entries]) => {
        const selected = entries.some(road => road.id === selectedId);
        const open = expanded === name;
        return <div key={name} className="road-group">
          <div className="road-row" data-selected={selected}>
            <button type="button" className="road-pick" aria-pressed={selected} onClick={() => onPick(entries)}>
              <Route size={16} aria-hidden="true" />
              {name}
              {selected && <Check size={16} aria-hidden="true" />}
            </button>
            {entries.length > 1 && <button type="button" className="road-sections" aria-expanded={open}
              aria-label={name + '的方向'} onClick={event => {
                setExpanded(open ? null : name);
                if (!open) {
                  const row = event.currentTarget.closest('.road-row');
                  requestAnimationFrame(() => row?.scrollIntoView({ block: 'start' }));
                }
              }}>
              {entries.length} 个方向 <ChevronDown size={15} aria-hidden="true" />
            </button>}
          </div>
          {open && <div className="road-directions">
            {entries.map(road => <button type="button" key={road.id} aria-pressed={road.id === selectedId}
              onClick={() => onPick([road])}>
              <span>{road.direction.normalize('NFKC')}</span>
              {road.id === selectedId && <Check size={15} aria-hidden="true" />}
            </button>)}
          </div>}
        </div>;
      })}
    </div>
  </section>;
}
