import { Button, HTMLSelect, SegmentedControl } from "@blueprintjs/core";
import { useMemo } from "react";
import { Block, PageHeader } from "../components/ui";
import { DATE_FORMATS, clock, dateTime, day, distance, degrees, degreeUnit, setDateFormat, useDateFormat, type DateFormat } from "../format";
import { ACCENTS, browserZone, resetSettings, setSetting, useSetting, useSettingsVersion, type Settings } from "../settings";
import { setThemeMode, useThemeMode, type ThemeMode } from "../theme";

const THEMES: { value: ThemeMode; label: string }[] = [
  { value: "system", label: "System" },
  { value: "light", label: "Light" },
  { value: "dark", label: "Dark" },
  { value: "darker", label: "Darker" },
];

const SWATCH: Record<(typeof ACCENTS)[number], string> = { blue: "#2d72d2", teal: "#008075", green: "#238551", violet: "#7961db", orange: "#c87619", rose: "#db2c6f" };

function Choice<K extends Exclude<keyof Settings, "zone">>({ name, options, label }: { name: K; options: { value: Settings[K]; label: string }[]; label: string }) {
  const value = useSetting(name);
  return <SegmentedControl aria-label={label} options={options} value={value as string} onValueChange={(v) => setSetting(name, v as Settings[K])} />;
}

export default function SettingsPage() {
  const mode = useThemeMode();
  const format = useDateFormat();
  const zone = useSetting("zone");
  const accent = useSetting("accent");
  const zones = useMemo(() => (Intl as unknown as { supportedValuesOf?: (k: string) => string[] }).supportedValuesOf?.("timeZone") ?? [], []);
  useSettingsVersion(); // the previews follow every choice
  const now = new Date();
  return (
    <div className="pn-settings">
      <PageHeader title="Settings" meta="Kept in this browser"><Button variant="minimal" icon="reset" text="Reset these to defaults" onClick={() => {
        const zoneChanged = zone !== "browser";
        resetSettings();
        setDateFormat("iso");
        setThemeMode("system");
        if (zoneChanged) location.reload();
      }} /></PageHeader>
      <Block title="Theme">
        <SegmentedControl options={THEMES} value={mode} onValueChange={(v) => setThemeMode(v as ThemeMode)} />
      </Block>
      <Block title="Accent color" meta="Menu highlight, links and charts">
        <div className="pn-swatches" role="radiogroup" aria-label="Accent color">
          {ACCENTS.map((a) => (
            <button key={a} type="button" role="radio" aria-checked={accent === a} aria-label={a} title={a}
              className={`pn-swatchbtn${accent === a ? " pn-on" : ""}`} style={{ background: SWATCH[a] }} onClick={() => setSetting("accent", a)} />
          ))}
        </div>
      </Block>
      <Block title="Date and time format" meta={`Preview: ${dateTime(now)} · ${day(now, { weekday: true })} · ${clock(now)}`}>
        <HTMLSelect value={format} onChange={(e) => setDateFormat(e.target.value as DateFormat)}
          options={DATE_FORMATS.map((f) => ({ value: f.id, label: f.label }))} aria-label="Date and time format" />
      </Block>
      <Block title="Clock">
        <Choice name="clock" label="Clock" options={[{ value: "auto", label: "With date format" }, { value: "12", label: "12-hour" }, { value: "24", label: "24-hour" }]} />
      </Block>
      <Block title="Time zone" meta="Which day an event belongs to, and the clock it is shown on; the page reloads when this changes">
        <HTMLSelect value={zone} aria-label="Time zone" onChange={(e) => { setSetting("zone", e.target.value); location.reload(); }}>
          <option value="browser">Browser ({browserZone})</option>
          {zones.map((z) => <option key={z} value={z}>{z}</option>)}
          {zone !== "browser" && !zones.includes(zone) && <option value={zone}>{zone}</option>}
        </HTMLSelect>
      </Block>
      <Block title="Week starts on" meta="Timeline weeks. Weekly totals computed by the server (Health, 365-day range) still start on Monday">
        <Choice name="week" label="Week starts on" options={[{ value: "mon", label: "Monday" }, { value: "sun", label: "Sunday" }, { value: "sat", label: "Saturday" }]} />
      </Block>
      <Block title="Units" meta={`Preview: ${distance(10)} · ${degrees(50)} ${degreeUnit()}`}>
        <div className="pn-settings-rows">
          <label><span className="pn-settings-name">Distance</span> <Choice name="distance" label="Distance" options={[{ value: "km", label: "km" }, { value: "mi", label: "miles" }, { value: "m", label: "meters" }, { value: "lus", label: "light-µs" }]} /></label>
          <label><span className="pn-settings-name">Temperature</span> <Choice name="temperature" label="Temperature" options={[{ value: "f", label: "°F" }, { value: "c", label: "°C" }, { value: "k", label: "K" }, { value: "r", label: "°R" }]} /></label>
          <label><span className="pn-settings-name">Weight</span> <Choice name="weight" label="Weight" options={[{ value: "kg", label: "kg" }, { value: "lb", label: "lb" }, { value: "g", label: "g" }]} /></label>
        </div>
      </Block>
      <Block title="Side menu" meta="Starting state; the collapse button still works, and choosing here replaces what it remembered">
        <Choice name="nav" label="Side menu" options={[{ value: "auto", label: "By screen shape" }, { value: "open", label: "Always open" }, { value: "icons", label: "Always icons" }]} />
      </Block>
    </div>
  );
}
