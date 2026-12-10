import { Alert, Button, Callout, Checkbox, Code, ControlGroup, Dialog, DialogBody, FormGroup, InputGroup, Intent } from "@blueprintjs/core";
import { useState } from "react";
import { send, type Device } from "../api";
import { dateTime } from "../format";
import { Block, DataTable, Empty, Failed, Loading, errorText, failed } from "../components/ui";
import { useLoad } from "../useLoad";

const SCOPES: { id: string; label: string }[] = [
  { id: "location", label: "Location (OwnTracks)" },
  { id: "phone", label: "Phone notifications (Panopticon Link)" },
  { id: "health", label: "Health" },
  { id: "activity", label: "Screen time" },
];

/** The apps that send data in, each with its own token. */
export function DevicesPanel() {
  const { data: rows, error, reload } = useLoad<Device[]>("/api/devices");
  const [name, setName] = useState("");
  const [scopes, setScopes] = useState<string[]>(SCOPES.map((s) => s.id));
  const [created, setCreated] = useState<{ name: string; token: string } | null>(null);
  const [removing, setRemoving] = useState<Device | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  const add = async () => {
    setProblem(null);
    try {
      setCreated(await send<{ name: string; token: string }>("POST", "/api/devices", { name, scopes }));
      setName("");
      reload();
    } catch (e) {
      setProblem(errorText(e));
    }
  };

  const url = `${window.location.origin}/api/ingest/owntracks`;
  return (
    <>
      <p className="pn-muted pn-intro">
        Each app that sends data (OwnTracks, Panopticon Link) gets its own token. The phone must be connected to Tailscale.
      </p>
      <FormGroup label="New device" labelFor="device-name" helperText={problem ?? undefined} intent={problem ? Intent.DANGER : Intent.NONE}>
        <ControlGroup>
          <InputGroup id="device-name" placeholder="zfold8" value={name} onValueChange={setName} onKeyDown={(e) => e.key === "Enter" && name.trim() && add()} />
          <Button intent={Intent.PRIMARY} text="Create token" disabled={!name.trim() || !scopes.length} onClick={add} />
        </ControlGroup>
      </FormGroup>
      <FormGroup label="The token may send" helperText="A token that leaks can then only add this kind of data.">
        {SCOPES.map((s) => (
          <Checkbox key={s.id} inline label={s.label} checked={scopes.includes(s.id)}
            onChange={() => setScopes(scopes.includes(s.id) ? scopes.filter((x) => x !== s.id) : [...scopes, s.id])} />
        ))}
      </FormGroup>

      <Block title="Devices with a token" meta={rows?.length || undefined}>
        {error ? (
          <Failed inline error={error} title="Devices unavailable" retry={reload} />
        ) : !rows ? (
          <Loading />
        ) : rows.length === 0 ? (
          <Empty>No devices yet.</Empty>
        ) : (
          <DataTable>
            <thead><tr><th>Name</th><th>May send</th><th>Last seen</th><th className="pn-num">Points</th><th /></tr></thead>
            <tbody>
              {rows.map((d) => (
                <tr key={d.id}>
                  <td>{d.name}</td>
                  <td className="pn-muted">{d.scopes ? d.scopes.join(", ") : "everything"}</td>
                  <td className="pn-when">{d.last_seen ? dateTime(d.last_seen) : <span className="pn-muted">never</span>}</td>
                  <td className="pn-num">{d.points.toLocaleString()}</td>
                  <td className="pn-num"><Button variant="minimal" size="small" intent={Intent.DANGER} text="Revoke" onClick={() => setRemoving(d)} /></td>
                </tr>
              ))}
            </tbody>
          </DataTable>
        )}
      </Block>

      <Dialog isOpen={!!created} title={`Token for ${created?.name}`} onClose={() => setCreated(null)} canOutsideClickClose={false}>
        <DialogBody>
          <Callout intent={Intent.WARNING} className="pn-gap-below">Shown only once. Copy it into the app now; creating it on the phone itself lets you paste it.</Callout>
          <p>Token (the app's password): <Code>{created?.token}</Code></p>
          <Button size="small" icon="clipboard" text="Copy token" onClick={() => navigator.clipboard.writeText(created!.token)} />
          <p className="pn-gap-above"><strong>Panopticon Link</strong>: server address <Code>{window.location.origin}</Code>, device name <Code>{created?.name}</Code>, and the token.</p>
          <p><strong>OwnTracks</strong>: Preferences → Connection</p>
          <ul>
            <li>Mode: <Code>HTTP</Code></li>
            <li>URL: <Code>{url}</Code></li>
            <li>Identification → Username: <Code>{created?.name}</Code></li>
            <li>Password: <Code>{created?.token}</Code></li>
          </ul>
        </DialogBody>
      </Dialog>
      <Alert
        isOpen={!!removing}
        intent={Intent.DANGER}
        icon="trash"
        cancelButtonText="Cancel"
        confirmButtonText="Revoke token"
        onCancel={() => setRemoving(null)}
        onConfirm={() => {
          const d = removing!;
          setRemoving(null);
          send("DELETE", `/api/devices/${d.id}`).then(reload).catch(failed(`Could not revoke ${d.name}`));
        }}
      >
        {removing?.name} will no longer be able to report. Its recorded location history is kept.
      </Alert>
    </>
  );
}
