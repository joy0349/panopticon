import { HTMLSelect } from "@blueprintjs/core";

/** A category chooser for one payee; shows the current value even when it is not in the list (a proposal, "choose…"). */
export default function CategoryPick({ categories, value, onPick, label }: { categories: string[]; value: string; onPick: (c: string) => void; label: string }) {
  return (
    <HTMLSelect minimal aria-label={label} value={value} onChange={(e) => onPick(e.currentTarget.value)}>
      {!categories.includes(value) && <option value={value}>{value}</option>}
      {categories.map((c) => (
        <option key={c} value={c}>{c}</option>
      ))}
    </HTMLSelect>
  );
}
