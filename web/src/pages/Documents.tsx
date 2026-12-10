import { Alert, AnchorButton, Button, FormGroup, HTMLSelect, InputGroup, Intent, Spinner, Tab, Tabs, TextArea } from "@blueprintjs/core";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, send, signIn, type DocumentCard, type DocumentDetail, type DocumentLabel, type DocumentList, type DocumentMeta, type DocumentTask } from "../api";
import { FieldsPanel } from "../components/Paperwork";
import { Block, DataTable, Empty, Failed, FilterBar, Loading, PageHeader, Panel, errorText, failed, notify, type ActiveFilter } from "../components/ui";
import { useCrumb } from "../crumbs";
import { dateTime, day, plural } from "../format";
import { useDebounced, useLoad } from "../useLoad";

// Paperless runs beside the portal and shares its sign-in; its own pages stay reachable for rules, mail and settings
const PAPERLESS = `${window.location.protocol}//${window.location.hostname}:8444/`;

const NONE: DocumentMeta = { tags: [], correspondents: [], types: [] };
const SORTS = [
  ["newest", "newest first"],
  ["oldest", "oldest first"],
  ["added", "recently added"],
  ["title", "title"],
  ["best", "best match"],
];

// what was being looked at, kept while a document is open (and until the page is reloaded)
const view = { tab: "library", q: "", tag: 0, correspondent: 0, doctype: 0, start: "", end: "", order: "newest", page: 1 };

function useMeta() {
  const { data, reload } = useLoad<DocumentMeta>("/api/documents/meta");
  return [data ?? NONE, reload] as const;
}

/** Who it is from, what kind of document, and its tags, as one muted line. */
function labelsOf(d: DocumentCard, meta: DocumentMeta): string {
  const correspondent = meta.correspondents.find((c) => c.id === d.correspondent)?.name;
  const type = meta.types.find((t) => t.id === d.doctype)?.name;
  const tags = meta.tags.filter((t) => d.tags.includes(t.id)).map((t) => t.name);
  return [correspondent, type, ...tags].filter(Boolean).join(" · ");
}

function Picker({ label, any, options, value, onChange }: { label: string; any: string; options: DocumentLabel[]; value: number; onChange: (v: number) => void }) {
  return (
    <HTMLSelect value={value} onChange={(e) => onChange(Number(e.target.value))} aria-label={label}>
      <option value={0}>{any}</option>
      {options.map((o) => (
        <option key={o.id} value={o.id}>
          {o.name}
          {o.count === null ? "" : ` (${o.count})`}
        </option>
      ))}
    </HTMLSelect>
  );
}

// ---------- library ----------
function Library() {
  const [meta, loadMeta] = useMeta();
  const [filter, setFilter] = useState({ q: view.q, tag: view.tag, correspondent: view.correspondent, doctype: view.doctype, start: view.start, end: view.end, order: view.order, page: view.page });
  const [tasks, setTasks] = useState<DocumentTask[]>([]);
  const [sending, setSending] = useState(0);
  const [dragging, setDragging] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const waiting = useRef(0);

  useEffect(() => {
    Object.assign(view, filter);
  }, [filter]);
  // anything but turning the page starts again at the first one
  const change = (part: Partial<typeof filter>) => setFilter((f) => ({ ...f, page: 1, ...part }));

  const query = new URLSearchParams(Object.entries(filter).map(([k, v]) => [k, String(v)]));
  const { data, error, reload } = useLoad<DocumentList>(`/api/documents?${useDebounced(query.toString())}`);

  const checkTasks = useCallback(() => {
    api<{ tasks: DocumentTask[] }>("/api/documents/tasks")
      .then(({ tasks }) => {
        setTasks(tasks);
        const busy = tasks.filter((t) => t.status === "pending" || t.status === "started").length;
        if (busy < waiting.current) {
          reload();
          loadMeta();
        }
        waiting.current = busy;
      })
      .catch(() => undefined);
  }, [loadMeta, reload]);
  const busy = tasks.filter((t) => t.status === "pending" || t.status === "started");
  const broken = tasks.filter((t) => t.status === "failure" && !t.acknowledged);
  useEffect(checkTasks, [checkTasks]);
  useEffect(() => {
    if (!busy.length) return;
    const timer = setInterval(checkTasks, 3000);
    return () => clearInterval(timer);
  }, [busy.length, checkTasks]);

  const upload = async (files: File[]) => {
    for (const file of files) {
      setSending((n) => n + 1);
      try {
        const res = await fetch(`/api/documents/upload?filename=${encodeURIComponent(file.name)}`, { method: "POST", credentials: "same-origin", body: file });
        if (res.status === 401) signIn();
        if (!res.ok) throw new Error((await res.json().catch(() => null))?.detail ?? res.statusText);
        // counted at once, so a quick one that is done before the first look still refreshes the list
        waiting.current += 1;
        setTimeout(checkTasks, 1500);
      } catch (e) {
        notify(`${file.name}: ${errorText(e)}`, Intent.DANGER);
      } finally {
        setSending((n) => n - 1);
      }
    }
  };

  const active: ActiveFilter[] = [
    ...(filter.tag ? [{ key: "tag", label: `Tag: ${meta.tags.find((t) => t.id === filter.tag)?.name ?? filter.tag}`, clear: () => change({ tag: 0 }) }] : []),
    ...(filter.correspondent ? [{ key: "corr", label: `From: ${meta.correspondents.find((t) => t.id === filter.correspondent)?.name ?? filter.correspondent}`, clear: () => change({ correspondent: 0 }) }] : []),
    ...(filter.doctype ? [{ key: "type", label: `Type: ${meta.types.find((t) => t.id === filter.doctype)?.name ?? filter.doctype}`, clear: () => change({ doctype: 0 }) }] : []),
    ...(filter.start ? [{ key: "start", label: `From ${day(filter.start)}`, clear: () => change({ start: "" }) }] : []),
    ...(filter.end ? [{ key: "end", label: `Until ${day(filter.end)}`, clear: () => change({ end: "" }) }] : []),
  ];
  const filtered = active.length > 0 || !!filter.q;

  return (
    <div
      className={dragging ? "pn-drop" : undefined}
      onDragOver={(e) => {
        e.preventDefault();
        setDragging(true);
      }}
      onDragLeave={(e) => !e.currentTarget.contains(e.relatedTarget as Node | null) && setDragging(false)}
      onDrop={(e) => {
        e.preventDefault();
        setDragging(false);
        upload([...e.dataTransfer.files]);
      }}
    >
      <FilterBar
        search={<InputGroup leftIcon="search" value={filter.q} onValueChange={(q) => change({ q, order: q && filter.order === "newest" ? "best" : !q && filter.order === "best" ? "newest" : filter.order })} placeholder="Search titles and text" aria-label="Search documents" />}
        sort={
          <HTMLSelect value={filter.order} onChange={(e) => change({ order: e.target.value })} aria-label="Sort by">
            {SORTS.filter(([v]) => v !== "best" || filter.q).map(([v, label]) => (
              <option key={v} value={v}>
                Sort: {label}
              </option>
            ))}
          </HTMLSelect>
        }
        filters={
          <>
            <div className="pn-field"><span>Tag</span><Picker label="Tag" any="Any tag" options={meta.tags} value={filter.tag} onChange={(tag) => change({ tag })} /></div>
            <div className="pn-field"><span>Correspondent</span><Picker label="Correspondent" any="Any correspondent" options={meta.correspondents} value={filter.correspondent} onChange={(correspondent) => change({ correspondent })} /></div>
            <div className="pn-field"><span>Type</span><Picker label="Type" any="Any type" options={meta.types} value={filter.doctype} onChange={(doctype) => change({ doctype })} /></div>
            <div className="pn-field"><span>Dated from</span><InputGroup type="date" value={filter.start} onValueChange={(start) => change({ start })} /></div>
            <div className="pn-field"><span>Dated until</span><InputGroup type="date" value={filter.end} onValueChange={(end) => change({ end })} /></div>
          </>
        }
        active={active}
        onReset={() => change({ tag: 0, correspondent: 0, doctype: 0, start: "", end: "" })}
      >
        <Button icon="cloud-upload" intent={Intent.PRIMARY} text="Add documents" loading={sending > 0} onClick={() => input.current?.click()} />
        <input
          ref={input}
          type="file"
          multiple
          hidden
          onChange={(e) => {
            upload([...(e.target.files ?? [])]);
            e.target.value = "";
          }}
        />
        {data && data.total > 0 && <span className="pn-meta">{plural(data.total, "document")}</span>}
      </FilterBar>

      {busy.length > 0 && (
        <p className="pn-row pn-muted">
          <Spinner size={14} /> Reading {busy.map((t) => t.file).join(", ")}
        </p>
      )}
      {broken.map((t) => (
        <p className="pn-row pn-tone-danger" key={t.id}>
          {t.file}: {t.error ?? "could not be read"}
          <Button size="small" variant="minimal" text="Dismiss" onClick={() => send("POST", `/api/documents/tasks/${t.number}/dismiss`).then(checkTasks).catch(failed("Could not dismiss"))} />
        </p>
      ))}

      {!data ? (
        error ? <Failed error={error} title="Documents unavailable" retry={reload} /> : <Loading />
      ) : data.total === 0 ? (
        <Empty>{filtered ? "Nothing matches." : "No documents yet. Add files here, or drop them onto this page."}</Empty>
      ) : (
        <>
          <div className="pn-docs">
            {data.documents.map((d) => (
              <article key={d.id} className="pn-doc">
                <Link to={`/documents/${d.id}`} aria-hidden tabIndex={-1}>
                  <img loading="lazy" src={`/api/documents/${d.id}/thumb`} alt="" />
                </Link>
                <Link to={`/documents/${d.id}`} className="pn-doc-title">{d.title}</Link>
                <span className="pn-meta">
                  {day(d.created)}
                  {d.added && d.added.slice(0, 10) !== d.created ? ` · added ${day(d.added)}` : ""}
                  {d.pages ? ` · ${plural(d.pages, "page")}` : ""}
                </span>
                {labelsOf(d, meta) && <span className="pn-meta pn-doc-labels">{labelsOf(d, meta)}</span>}
                {d.snippet && <span className="pn-meta">{d.snippet}</span>}
              </article>
            ))}
          </div>
          {data.pages > 1 && (
            <div className="pn-row pn-gap-above">
              <Button icon="chevron-left" aria-label="Previous page" disabled={data.page <= 1} onClick={() => setFilter((f) => ({ ...f, page: data.page - 1 }))} />
              <span className="pn-muted">
                Page {data.page} of {data.pages}
              </span>
              <Button icon="chevron-right" aria-label="Next page" disabled={data.page >= data.pages} onClick={() => setFilter((f) => ({ ...f, page: data.page + 1 }))} />
            </div>
          )}
        </>
      )}
    </div>
  );
}

// ---------- trash ----------
function Trash() {
  const { data, error, reload, setData } = useLoad<{ total: number; documents: DocumentCard[] }>("/api/documents/trash");
  const [busy, setBusy] = useState(false);
  const restore = (id: number) => {
    setBusy(true);
    send("POST", `/api/documents/${id}/restore`)
      .then(() => setData((d) => d && { total: d.total - 1, documents: d.documents.filter((x) => x.id !== id) }))
      .catch(failed("Could not restore"))
      .finally(() => setBusy(false));
  };
  if (error && !data) return <Failed error={error} title="Trash unavailable" retry={reload} />;
  if (!data) return <Loading />;
  if (!data.total) return <Empty>The trash is empty.</Empty>;
  return (
    <>
      <p className="pn-muted pn-intro">Documents here are removed for good after Paperless's retention period (30 days unless changed).</p>
      <DataTable>
        <tbody>
          {data.documents.map((d) => (
            <tr key={d.id}>
              <td className="pn-when">
                <Button size="small" icon="undo" text="Restore" disabled={busy} onClick={() => restore(d.id)} />
              </td>
              <td className="pn-body">{d.title}</td>
              <td className="pn-when">{day(d.created)}</td>
              <td className="pn-muted pn-when">deleted {d.deleted ? dateTime(d.deleted) : ""}</td>
            </tr>
          ))}
        </tbody>
      </DataTable>
    </>
  );
}

// ---------- one document ----------
function NewLabel({ kind, placeholder, onMade }: { kind: string; placeholder: string; onMade: (id: number) => void }) {
  const [name, setName] = useState("");
  const make = () => {
    if (!name.trim()) return;
    send<{ id: number }>("POST", `/api/documents/meta/${kind}`, { name })
      .then((r) => {
        setName("");
        if (r) onMade(r.id);
      })
      .catch(failed("Could not add it"));
  };
  return (
    <InputGroup size="small"
      value={name}
      onValueChange={setName}
      placeholder={placeholder}
      aria-label={placeholder}
      onKeyDown={(e) => e.key === "Enter" && make()}
      rightElement={<Button size="small" variant="minimal" icon="plus" aria-label={`Add ${placeholder}`} disabled={!name.trim()} onClick={make} />}
    />
  );
}

function Viewer({ id }: { id: string }) {
  const navigate = useNavigate();
  const [meta, loadMeta] = useMeta();
  const { data: doc, error, reload } = useLoad<DocumentDetail>(`/api/documents/${id}`);
  useCrumb([doc && { label: doc.title }]);
  const [edit, setEdit] = useState<{ title: string; created: string; correspondent: number; doctype: number; tags: number[] } | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const [note, setNote] = useState("");
  const editing = useRef(false);

  // a fresh copy replaces the form, except after adding or removing a note, which must not lose unsaved edits
  useEffect(() => {
    if (!doc) return;
    setEdit((old) => (editing.current && old ? old : { title: doc.title, created: doc.created, correspondent: doc.correspondent ?? 0, doctype: doc.doctype ?? 0, tags: doc.tags }));
    editing.current = false;
  }, [doc]);

  const act = (work: Promise<unknown>, then: () => void, what: string) => {
    setBusy(true);
    work.then(then).catch(failed(what)).finally(() => setBusy(false));
  };

  if (!doc || !edit) return error ? <Failed error={error} title="Document unavailable" retry={reload} /> : <Loading />;

  const dirty =
    edit.title !== doc.title || edit.created !== doc.created || edit.correspondent !== (doc.correspondent ?? 0) || edit.doctype !== (doc.doctype ?? 0) || [...edit.tags].sort().join() !== [...doc.tags].sort().join();
  const save = () =>
    act(send("POST", `/api/documents/${id}`, { title: edit.title, created: edit.created, correspondent: edit.correspondent || null, doctype: edit.doctype || null, tags: edit.tags }), () => {
      reload();
      loadMeta();
      notify("Saved", Intent.SUCCESS);
    }, "Could not save");
  const keepEdits = () => {
    editing.current = true;
    reload();
  };
  const preview = `/api/documents/${id}/preview`;
  const meta1 = [day(doc.created), doc.pages ? plural(doc.pages, "page") : null, doc.added ? `added ${dateTime(doc.added)}` : null].filter(Boolean).join(" · ");

  return (
    <>
      <PageHeader crumbs={[{ label: "Documents", to: "/documents" }]} title={doc.title} meta={meta1}>
        <AnchorButton icon="download" text="Download" href={`/api/documents/${id}/download`} />
        <Button icon="trash" text="Move to trash" intent={Intent.DANGER} variant="minimal" disabled={busy} onClick={() => setConfirm(true)} />
      </PageHeader>
      <div className="pn-docview">
        <Panel className="pn-docpreview">{/* where Paperless made an archive copy (every scanned picture), the preview is that PDF */}{!doc.archived && doc.mime?.startsWith("image/") && doc.mime !== "image/tiff" ? <img className="pn-preview-image" src={preview} alt={doc.title} /> : <iframe src={preview} title={doc.title} />}</Panel>
        <div className="pn-docside">
          <Block title="Details">
            <FormGroup label="Title" labelFor="doc-title">
              <InputGroup id="doc-title" value={edit.title} onValueChange={(title) => setEdit({ ...edit, title })} />
            </FormGroup>
            <FormGroup label="Document date" labelFor="doc-date">
              <InputGroup id="doc-date" type="date" value={edit.created} onValueChange={(created) => setEdit({ ...edit, created })} />
            </FormGroup>
            <FormGroup label="Correspondent">
              <Picker label="Correspondent" any="None" options={meta.correspondents} value={edit.correspondent} onChange={(correspondent) => setEdit({ ...edit, correspondent })} />
              <NewLabel kind="correspondents" placeholder="New correspondent" onMade={(correspondent) => { setEdit((e) => e && { ...e, correspondent }); loadMeta(); }} />
            </FormGroup>
            <FormGroup label="Type">
              <Picker label="Type" any="None" options={meta.types} value={edit.doctype} onChange={(doctype) => setEdit({ ...edit, doctype })} />
              <NewLabel kind="types" placeholder="New type" onMade={(doctype) => { setEdit((e) => e && { ...e, doctype }); loadMeta(); }} />
            </FormGroup>
            <FormGroup label="Tags">
              <div className="pn-labels">
                {meta.tags.map((t) => {
                  const on = edit.tags.includes(t.id);
                  return <Button key={t.id} size="small" active={on} aria-pressed={on} intent={on ? Intent.PRIMARY : Intent.NONE} text={t.name} onClick={() => setEdit({ ...edit, tags: on ? edit.tags.filter((x) => x !== t.id) : [...edit.tags, t.id] })} />;
                })}
              </div>
              <NewLabel kind="tags" placeholder="New tag" onMade={(tag) => { setEdit((e) => e && { ...e, tags: [...e.tags, tag] }); loadMeta(); }} />
            </FormGroup>
            <Button intent={Intent.PRIMARY} text="Save changes" disabled={!dirty || busy || !edit.title.trim() || !edit.created} onClick={save} />
            {doc.file && <p className="pn-meta pn-gap-above">{doc.file}</p>}
          </Block>

          <FieldsPanel id={id} />

          <Block title="Notes" meta={doc.notes.length || undefined}>
            {doc.notes.map((n) => (
              <div key={n.id} className="pn-row pn-note-row">
                <span className="pn-text pn-list-main">{n.note}</span>
                <span className="pn-meta">{day(n.created)}</span>
                <Button size="small" variant="minimal" icon="cross" aria-label="Delete note" disabled={busy} onClick={() => act(send("DELETE", `/api/documents/${id}/notes/${n.id}`), keepEdits, "Could not delete the note")} />
              </div>
            ))}
            <TextArea fill value={note} onChange={(e) => setNote(e.target.value)} placeholder="Add a note" aria-label="Add a note" />
            <Button className="pn-gap-above" size="small" icon="plus" text="Add note" disabled={!note.trim() || busy} onClick={() => act(send("POST", `/api/documents/${id}/notes`, { note }), () => { setNote(""); keepEdits(); }, "Could not add the note")} />
          </Block>

          <details className="pn-details">
            <summary>Text read from the document</summary>
            <div className="pn-text">{doc.text || <span className="pn-muted">No text was found.</span>}</div>
          </details>
        </div>
      </div>
      <Alert
        isOpen={confirm}
        icon="trash"
        intent={Intent.DANGER}
        confirmButtonText="Move to trash"
        cancelButtonText="Cancel"
        onCancel={() => setConfirm(false)}
        onConfirm={() => {
          setConfirm(false);
          act(send("DELETE", `/api/documents/${id}`), () => navigate("/documents"), "Could not move it to the trash");
        }}
      >
        <p>Move “{doc.title}” to the trash? You can restore it from there.</p>
      </Alert>
    </>
  );
}

export default function DocumentsPage() {
  const { id } = useParams();
  const [tab, setTab] = useState(view.tab);
  if (id && /^\d+$/.test(id)) return <Viewer key={id} id={id} />;
  return (
    <>
      <PageHeader title="Documents">
        <AnchorButton variant="minimal" icon="share" text="Paperless" title="Rules, mail import and settings" href={PAPERLESS} />
      </PageHeader>
      <Tabs
        id="documents"
        selectedTabId={tab}
        onChange={(t) => {
          view.tab = String(t);
          setTab(String(t));
        }}
        renderActiveTabPanelOnly
        className="pn-pagetabs"
      >
        <Tab id="library" title="Library" panel={<Library />} />
        <Tab id="trash" title="Trash" panel={<Trash />} />
      </Tabs>
    </>
  );
}
