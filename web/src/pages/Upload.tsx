import { Button, FormGroup, InputGroup, Intent, ProgressBar } from "@blueprintjs/core";
import { useRef, useState } from "react";
import * as tus from "tus-js-client";
import { formatBytes } from "../api";
import { Block, notify } from "../components/ui";

interface Item {
  key: string;
  file: File;
  progress: number;
  state: "uploading" | "done" | "error" | "cancelled";
  error?: string;
  upload: tus.Upload;
}

const STATE: Record<Item["state"], string> = { uploading: "Uploading", done: "Received", error: "Failed", cancelled: "Cancelled" };

/** Exports and documents into the encrypted inbox; large files resume after an interruption. */
export function UploadPanel() {
  const [items, setItems] = useState<Item[]>([]);
  const [active, setActive] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const [account, setAccount] = useState("");

  // files being sent now: choosing one again must not start a second sender for the same upload
  const sending = useRef(new Set<string>());

  const patch = (key: string, change: Partial<Item>) =>
    setItems((prev) => prev.map((it) => (it.key === key ? { ...it, ...change } : it)));

  const start = (files: FileList | null) => {
    if (!files) return;
    for (const file of Array.from(files)) {
      const same = `${file.name}-${file.size}-${file.lastModified}`;
      if (sending.current.has(same)) {
        notify(`${file.name} is already uploading`, Intent.WARNING);
        continue;
      }
      sending.current.add(same);
      const key = `${same}-${Math.random()}`;
      const upload = new tus.Upload(file, {
        endpoint: "/api/uploads",
        chunkSize: 64 * 1024 * 1024,
        retryDelays: [0, 3000, 10000, 30000, 60000],
        metadata: { filename: file.name, account: account.trim() },
        removeFingerprintOnSuccess: true,
        onProgress: (sent, total) => patch(key, { progress: total ? sent / total : 0 }),
        onSuccess: () => {
          sending.current.delete(same);
          patch(key, { state: "done", progress: 1 });
          notify(`${file.name} received`, Intent.SUCCESS);
        },
        onError: (err) => {
          sending.current.delete(same);
          patch(key, { state: "error", error: String(err.message ?? err) });
        },
      });
      setItems((prev) => [{ key, file, progress: 0, state: "uploading", upload }, ...prev]);
      upload.findPreviousUploads().then((prev) => {
        if (prev.length) upload.resumeFromPreviousUpload(prev[0]);
        upload.start();
      });
    }
  };

  return (
    <>
      <p className="pn-muted pn-intro">
        Google Takeout, Meta, Samsung Health, SMS backups and documents go into the encrypted inbox, are recognised and filed.
        Large files resume after an interruption.
      </p>
      <div className="pn-upload">
        <div
          className={`pn-dropzone${active ? " pn-active" : ""}`}
          role="button"
          tabIndex={0}
          onClick={() => input.current?.click()}
          onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && input.current?.click()}
          onDragOver={(e) => {
            e.preventDefault();
            setActive(true);
          }}
          onDragLeave={() => setActive(false)}
          onDrop={(e) => {
            e.preventDefault();
            setActive(false);
            start(e.dataTransfer.files);
          }}
        >
          <strong>Drop files here</strong>
          <span className="pn-muted">or click to choose</span>
          <input
            ref={input}
            type="file"
            multiple
            hidden
            onChange={(e) => {
              start(e.target.files);
              e.target.value = "";
            }}
          />
        </div>
        <FormGroup
          label="Account these files came from"
          labelInfo="(optional)"
          helperText="Google exports with mail are recognised by themselves. With several accounts, fill this in for exports without mail."
        >
          <InputGroup value={account} onValueChange={setAccount} placeholder="you@gmail.com" autoComplete="off" />
        </FormGroup>
      </div>

      {items.length > 0 && (
        <Block title="This session" meta={`${items.length} file${items.length === 1 ? "" : "s"}`}>
          <ul className="pn-list">
            {items.map((it) => (
              <li key={it.key}>
                <div className="pn-list-main">
                  <div className="pn-upload-line">
                    <span className="pn-ellipsis">{it.file.name}</span>
                    <span className="pn-meta">{formatBytes(it.file.size)}</span>
                    <span className={`pn-meta${it.state === "error" ? " pn-tone-danger" : ""}`}>{STATE[it.state]}</span>
                  </div>
                  <ProgressBar
                    className="pn-upload-bar"
                    value={it.progress}
                    animate={it.state === "uploading"}
                    stripes={false}
                    intent={it.state === "error" ? Intent.DANGER : it.state === "done" ? Intent.SUCCESS : Intent.PRIMARY}
                  />
                  {it.error && <div className="pn-meta pn-tone-danger">{it.error}</div>}
                </div>
                {it.state === "uploading" && (
                  <Button
                    variant="minimal"
                    size="small"
                    text="Cancel"
                    onClick={() => {
                      it.upload.abort(true);
                      sending.current.delete(`${it.file.name}-${it.file.size}-${it.file.lastModified}`);
                      patch(it.key, { state: "cancelled" });
                    }}
                  />
                )}
              </li>
            ))}
          </ul>
        </Block>
      )}
    </>
  );
}
