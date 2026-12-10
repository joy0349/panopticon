import { Button, Checkbox, Classes, Icon, PopoverNext, Spinner } from "@blueprintjs/core";
import { KINDS, MOST, ORDER, type Kind } from "./entries";

interface Props {
  chosen: Kind[];
  onToggle: (k: Kind) => void;
  unsaved: boolean; // what is ticked differs from the default
  onSave: () => void;
  changed: boolean; // something differs from how the timeline came
  onReset: () => void;
  loading: boolean;
}

/** Which kinds of thing the timeline has lanes for. */
export default function Sources({ chosen, onToggle, unsaved, onSave, changed, onReset, loading }: Props) {
  const full = chosen.length >= MOST;
  const content = (
    <div className="pn-tl-sources">
      <div className={`${Classes.TEXT_SMALL} ${Classes.TEXT_MUTED} pn-tl-sources-count`}>{chosen.length} of up to {MOST} shown</div>
      {ORDER.map((k) => (
        <Checkbox key={k} checked={chosen.includes(k)} disabled={full && !chosen.includes(k)} onChange={() => onToggle(k)}
          labelElement={<span><Icon icon={KINDS[k].icon} size={12} style={{ color: KINDS[k].color }} /> {KINDS[k].name}</span>} />
      ))}
      <div className="pn-tl-sources-actions">
        <Button size="small" icon="floppy-disk" text="Save as default" disabled={!unsaved} onClick={onSave} />
        <Button size="small" variant="minimal" icon="reset" text="Reset default" disabled={!changed} onClick={onReset} />
      </div>
    </div>
  );
  return (
    <PopoverNext content={content} placement="bottom-start">
      <Button variant="minimal" icon={loading ? <Spinner size={12} /> : "filter-list"} endIcon="caret-down" text="Sources" aria-label="Timeline data sources" />
    </PopoverNext>
  );
}
