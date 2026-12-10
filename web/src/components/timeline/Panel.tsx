import { Icon } from "@blueprintjs/core";
import type { IconName } from "@blueprintjs/icons";

/** A titled panel on the timeline page: always open, scrolling inside itself when long. */
export default function Panel({ title, icon, extra, className, innerRef, children }:
  { title: string; icon: IconName; extra?: string; className?: string; innerRef?: React.Ref<HTMLElement>; children: React.ReactNode }) {
  return (
    <section className={`pn-tl-panel${className ? ` ${className}` : ""}`} ref={innerRef} aria-label={title}>
      <header>
        <Icon icon={icon} size={12} className="pn-muted" /> <strong>{title}</strong>
        {extra && <span className="pn-meta">{extra}</span>}
      </header>
      <div className="pn-tl-body">{children}</div>
    </section>
  );
}
