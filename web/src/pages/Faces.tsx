import { Button, Callout, FileInput, Intent, Tag } from "@blueprintjs/core";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { convertPicture, searchFaces, type FaceExample, type FaceSearch, type SocialFace } from "../api";
import { inImmich } from "../immich";
import { prepare } from "../picture";
import { Block, Empty, Loading, PageHeader } from "../components/ui";

const TILE = 96;

/** The face cut out of a library photo, linked to the photo in Immich. */
function Example({ e }: { e: FaceExample }) {
  const [x1, y1, x2, y2] = e.box;
  const side = Math.max(x2 - x1, y2 - y1) * 1.5 || 1;
  const k = TILE / side;
  return (
    <a href={inImmich(e.asset)} target="_blank" rel="noreferrer" title={`${e.date}, distance ${e.distance}, open in Immich`} className="pn-face">
      <img
        alt={`matching face from ${e.date}`}
        src={`/api/photos/${e.asset}/thumb?size=preview`}
        loading="lazy"
        style={{ width: e.width * k, height: e.height * k, left: -((x1 + x2 - side) / 2) * k, top: -((y1 + y2 - side) / 2) * k }}
      />
    </a>
  );
}

/** Match strength: colour only where it changes what to believe (strong, possible); weak stays plain. */
function Strength({ value, distance }: { value: "strong" | "possible" | "weak"; distance: number | string }) {
  return (
    <>
      {value === "weak" ? <span className="pn-muted">weak match</span> : <Tag minimal intent={value === "strong" ? Intent.SUCCESS : Intent.WARNING}>{value} match</Tag>}
      <span className="pn-muted pn-meta">distance {distance}</span>
    </>
  );
}

/** A face found in a picture of a social export, with what the export says about the picture. */
function Social({ s }: { s: SocialFace }) {
  const where = s.kind === "message" ? `Message photo in "${s.thread ?? "unknown conversation"}"` : `${s.kind}${s.title ? `: ${s.title}` : ""}`;
  return (
    <div className="pn-row pn-social">
      <a href={`/api/faces/social/${s.id}?size=picture`} target="_blank" rel="noreferrer" title="Open the whole picture" className="pn-face">
        <img alt="matching face from a social export" src={`/api/faces/social/${s.id}`} loading="lazy" style={{ width: TILE, height: TILE, left: 0, top: 0 }} />
      </a>
      <div className="pn-who-else">
        <div className="pn-row">
          <Strength value={s.strength} distance={s.distance} />
          <span className="pn-muted pn-meta">{s.source}</span>
        </div>
        <div>{where}</div>
        <div className="pn-muted">
          {s.sender ? `Sent by ${s.sender}` : ""}
          {s.sender && s.date ? " on " : ""}
          {s.date && <Link to={`/timeline?date=${s.date}`}>{s.date}</Link>}
        </div>
      </div>
    </div>
  );
}

export default function FacesPage() {
  const [picture, setPicture] = useState<string | null>(null);
  const [result, setResult] = useState<FaceSearch | null>(null);
  const [selected, setSelected] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const run = useRef(0);

  useEffect(() => () => void (picture && URL.revokeObjectURL(picture)), [picture]);

  const search = async (file: File | undefined) => {
    if (!file) return;
    const mine = ++run.current;
    setBusy(true);
    setError(null);
    setResult(null);
    setSelected(0);
    try {
      const blob = await prepare(file, convertPicture);
      if (mine !== run.current) return;
      setPicture(URL.createObjectURL(blob));
      const found = await searchFaces(blob);
      if (mine === run.current) setResult(found);
    } catch (e) {
      if (mine === run.current) {
        setError(String((e as Error).message ?? e));
      }
    } finally {
      if (mine === run.current) setBusy(false);
    }
  };

  const clear = () => {
    run.current++;
    setPicture(null);
    setResult(null);
    setError(null);
    setBusy(false);
  };

  const face = result?.faces[selected];

  return (
    <>
      <PageHeader title="Face search" />
      <p className="pn-muted pn-intro">
        Compares the faces in a picture with every face in your Immich library and social exports. The picture is not saved or added to Immich. HEIC pictures are converted on the portal first.
      </p>
      <div className="pn-row pn-gap-below">
        <FileInput key={picture ?? "empty"} text="Choose a picture…" inputProps={{ accept: "image/*,.dng,.heic,.heif", onChange: (e) => {
          const input = e.target as HTMLInputElement;
          void search(input.files?.[0]);
          input.value = "";
        } }} />
        {picture && <Button variant="minimal" icon="cross" text="Clear" onClick={clear} />}
      </div>
      {error && <Callout intent={Intent.DANGER} className="pn-gap-below">{error}</Callout>}
      {picture && (
        <div className="pn-probe">
          <img src={picture} alt="the picture being searched" />
          {result?.faces.map((f, i) => (
            <button
              key={i}
              type="button"
              aria-label={`face ${i + 1}`}
              aria-pressed={i === selected}
              className={i === selected ? "pn-box pn-box-on" : "pn-box"}
              style={{ left: `${f.box[0] * 100}%`, top: `${f.box[1] * 100}%`, width: `${(f.box[2] - f.box[0]) * 100}%`, height: `${(f.box[3] - f.box[1]) * 100}%` }}
              onClick={() => setSelected(i)}
            />
          ))}
        </div>
      )}
      {busy && <Loading />}
      {result && result.detected === 0 && <Empty>No face found in that picture.</Empty>}
      {result && result.detected > result.faces.length && <p className="pn-muted">Only the {result.faces.length} largest of {result.detected} faces were searched.</p>}
      {face && face.people.length === 0 && <Empty>No one in your photo library looks like this face.</Empty>}
      {face && face.people.length > 0 && (
        <Block title="In your photo library">
          <ul className="pn-list">
            {face.people.map((p, i) => (
              <li key={p.person ?? `alone-${i}`}>
                <div className="pn-list-main">
                  <div className="pn-row">
                    <span className="pn-list-title">{p.name ?? (p.person ? "Unnamed person" : "A face not grouped with anyone")}</span>
                    <Strength value={p.strength} distance={p.distance} />
                    {p.matches > 1 && <span className="pn-muted pn-meta">{p.matches} similar faces</span>}
                  </div>
                  <div className="pn-row pn-gap-above">
                    {p.examples.map((e) => <Example key={e.asset} e={e} />)}
                  </div>
                </div>
              </li>
            ))}
          </ul>
        </Block>
      )}
      {face && face.social.length > 0 && (
        <Block title="In your social exports">
          <ul className="pn-list">
            {face.social.map((s) => (
              <li key={s.id}>
                <div className="pn-list-main"><Social s={s} /></div>
              </li>
            ))}
          </ul>
        </Block>
      )}
      {face && face.people.length + face.social.length > 0 && (
        <p className="pn-muted pn-meta">
          A smaller distance is a closer likeness. Strong matches are usually right; possible and weak ones need your eyes, since
          among thousands of faces some strangers look alike.
        </p>
      )}
    </>
  );
}
