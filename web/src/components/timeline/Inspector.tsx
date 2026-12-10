import { Button, Classes, Icon } from "@blueprintjs/core";
import { clock, dayName, KINDS, PlaceName, type Entry } from "./entries";
import { MIN } from "./scale";

export function Line({ entry, selected, dated, onSelect }: { entry: Entry; selected?: boolean; dated?: boolean; onSelect: (e: Entry) => void }) {
  return (
    <li>
      <button type="button" className={`pn-tl-line${selected ? " pn-picked" : ""}`} onClick={() => onSelect(entry)} title={[entry.title, entry.sub].filter(Boolean).join(" — ")}>
        <span className="pn-mono pn-tl-time">{dated ? `${dayName(entry.start)}, ` : ""}{clock(entry.start)}</span>
        <Icon icon={KINDS[entry.kind].icon} size={12} style={{ color: KINDS[entry.kind].color }} />
        <span className="pn-tl-title">{entry.title}</span>
        {entry.sub && <span className={`pn-tl-sub ${Classes.TEXT_MUTED}`}>{entry.sub}</span>}
      </button>
    </li>
  );
}

interface Props {
  entry: Entry | null;
  cursor: number | null;
  near: Entry[]; // what was going on at the cursor
  placed: boolean; // the entry has a spot on the map
  onMap: () => void;
  onZoom: (e: Entry) => void;
  onNamed: () => void;
  onSelect: (e: Entry) => void;
  onClear: () => void;
  overview: React.ReactNode; // shown while nothing is picked
}

/** Everything about the one thing that was clicked. */
export default function Inspector({ entry, cursor, near, placed, onMap, onZoom, onNamed, onSelect, onClear, overview }: Props) {
  if (!entry)
    return (
      <div>
        {cursor !== null && (
          <>
            <h5 className={Classes.HEADING}>At {dayName(cursor)}, {clock(cursor)}</h5>
            {near.length ? <ul className="pn-tl-list">{near.map((e) => <Line key={e.key} entry={e} onSelect={onSelect} />)}</ul>
              : <p className={Classes.TEXT_MUTED}>Nothing recorded at this moment.</p>}
          </>
        )}
        {overview}
      </div>
    );
  const kind = KINDS[entry.kind];
  const lasts = entry.end - entry.start >= MIN;
  return (
    <article key={entry.key} className="pn-tl-detail">
      <header style={{ borderLeftColor: kind.color }}>
        <div className={`${Classes.TEXT_SMALL} ${Classes.TEXT_MUTED}`}><Icon icon={kind.icon} size={12} style={{ color: kind.color }} /> {kind.name}</div>
        <h4 className={Classes.HEADING}>{entry.title}</h4>
        <div className="pn-mono">{dayName(entry.start)}, {clock(entry.start)}{lasts && ` – ${clock(entry.end)}`}</div>
        {entry.sub && <div className={Classes.TEXT_MUTED}>{entry.sub}</div>}
      </header>
      <div className="pn-tl-actions">
        {placed && <Button size="small" icon="locate" text="Show on map" onClick={onMap} />}
        <Button size="small" icon="zoom-in" text="Zoom to it" onClick={() => onZoom(entry)} />
        <Button size="small" variant="minimal" icon="cross" text="Clear" onClick={onClear} />
      </div>
      {entry.visit && <PlaceName visit={entry.visit} onSaved={onNamed} onLocate={() => undefined} />}
      <div className="pn-tl-body">{entry.body?.()}{entry.more?.()}</div>
    </article>
  );
}
