import { Dialog, InputGroup, Menu, MenuDivider, MenuItem, Spinner } from "@blueprintjs/core";
import { partsOf } from "../zone";
import { fullDay } from "../format";
import type { IconName } from "@blueprintjs/icons";
import { Fragment, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, isoDay, type PeopleList } from "../api";
import { DATA_TABS, NAV } from "../nav";

interface Command {
  group: string;
  key: string;
  icon: IconName;
  text: string;
  label?: string;
  run: () => void;
}

const MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"];

/** "today", "yesterday", 2026-12-03, 12/3, "dec 3 2025": the day meant, or null. */
function dayFrom(text: string): string | null {
  const t = text.trim().toLowerCase();
  const now = new Date();
  const here = partsOf(now.getTime());
  const make = (y: number, m: number, d: number) => {
    const at = new Date(Date.UTC(y, m, d));
    return at.getUTCMonth() === m && at.getUTCDate() === d ? `${y}-${String(m + 1).padStart(2, "0")}-${String(d).padStart(2, "0")}` : null;
  };
  // a month and day without a year means the latest one that has happened
  const latest = (m: number, d: number) => make(m > here.m - 1 || (m === here.m - 1 && d > here.d) ? here.y - 1 : here.y, m, d);
  if (t === "today") return isoDay(now);
  if (t === "yesterday") return isoDay(new Date(Date.now() - 86_400_000));
  let m = /^(\d{4})-(\d{1,2})-(\d{1,2})$/.exec(t);
  if (m) return make(+m[1], +m[2] - 1, +m[3]);
  m = /^(\d{1,2})\/(\d{1,2})(?:\/(\d{4}))?$/.exec(t);
  if (m) return m[3] ? make(+m[3], +m[1] - 1, +m[2]) : latest(+m[1] - 1, +m[2]);
  m = /^([a-z]{3,9})\.? (\d{1,2})(?:,? (\d{4}))?$/.exec(t);
  const month = m ? MONTHS.indexOf(m[1].slice(0, 3)) : -1;
  if (m && month >= 0) return m[3] ? make(+m[3], month, +m[2]) : latest(month, +m[2]);
  return null;
}

/** Ctrl+K: go to a section, a day or a person, or put a question to Ask. */
export default function CommandBar({ open, onClose }: { open: boolean; onClose: () => void }) {
  const navigate = useNavigate();
  const [text, setText] = useState("");
  const [at, setAt] = useState(0);
  const [people, setPeople] = useState<PeopleList["people"]>([]);
  const [looking, setLooking] = useState(false);
  const q = text.trim();

  useEffect(() => {
    if (!open) {
      setText("");
      setPeople([]);
    }
  }, [open]);
  useEffect(() => setAt(0), [q]);
  useEffect(() => {
    setPeople([]);
    setLooking(false);
    if (!open || q.length < 2 || dayFrom(q)) return;
    let stale = false;
    setLooking(true);
    const timer = setTimeout(() => {
      api<PeopleList>(`/api/people?show=all&limit=6&q=${encodeURIComponent(q)}`)
        .then((d) => !stale && setPeople(d.people))
        .catch(() => undefined)
        .finally(() => !stale && setLooking(false));
    }, 250);
    return () => {
      stale = true;
      clearTimeout(timer);
    };
  }, [q, open]);

  const go = (path: string, state?: unknown) => () => {
    onClose();
    navigate(path, { state });
  };
  const wanted = q.toLowerCase();
  const day = dayFrom(q);
  const commands: Command[] = [
    ...(day ? [{ group: "Day", key: "day", icon: "calendar" as const, text: `Timeline for ${fullDay(day)}`, run: go(`/timeline?date=${day}`) }] : []),
    ...NAV.flatMap(({ group, entries }) =>
      entries.filter((e) => !wanted || `${e.label} ${group}`.toLowerCase().includes(wanted))
        .map((e) => ({ group: "Go to", key: e.path, icon: e.icon, text: e.label, label: group, run: go(e.path) }))),
    ...DATA_TABS.filter((t) => !wanted || `${t.label} data`.includes(wanted))
      .map((t) => ({ group: "Go to", key: `data-${t.id}`, icon: t.icon, text: t.label, label: "Data", run: go(`/data?tab=${t.id}`) })),
    ...people.map((p) => ({ group: "People", key: `p${p.id}`, icon: "person" as const, text: p.name, run: go(`/people/${p.id}`) })),
    // the question travels with the page change, never in the address, which servers log
    ...(q.length >= 3 && !day ? [{ group: "Ask", key: "ask", icon: "chat" as const, text: `Ask “${q}”`, run: go("/ask", { question: q }) }] : []),
  ];
  const chosen = Math.min(at, commands.length - 1);

  const keys = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (commands.length) setAt((chosen + (e.key === "ArrowDown" ? 1 : commands.length - 1)) % commands.length);
    } else if (e.key === "Enter" && !e.nativeEvent.isComposing) {
      e.preventDefault();
      commands[chosen]?.run();
    }
  };
  useEffect(() => {
    document.querySelector(".pn-command .bp6-active")?.scrollIntoView({ block: "nearest" });
  }, [chosen]);

  return (
    <Dialog isOpen={open} onClose={onClose} className="pn-command" aria-label="Search or jump to">
      <InputGroup size="large" leftIcon="search" autoFocus value={text} onValueChange={setText} onKeyDown={keys}
        placeholder="Page, person, date or question" aria-label="Search or jump to" rightElement={looking ? <Spinner size={16} className="pn-looking" /> : undefined} />
      <Menu className="pn-command-list">
        {commands.map((c, i) => (
          <Fragment key={c.key}>
            {commands[i - 1]?.group !== c.group && <MenuDivider title={c.group} />}
            <MenuItem icon={c.icon} text={c.text} label={c.label} active={i === chosen} onClick={c.run} onMouseMove={() => setAt(i)} />
          </Fragment>
        ))}
        {!commands.length && <MenuItem disabled text="Nothing found" />}
      </Menu>
    </Dialog>
  );
}
