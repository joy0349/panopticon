import { Button, Classes, Dialog } from "@blueprintjs/core";
import { useState } from "react";
import { Link } from "react-router-dom";
import type { Source } from "../api";

interface Guide {
  summary: string;
  steps: string[];
  tip?: string;
}

const UPLOAD = "Open Data → Import and drop the file in (or upload it from your phone). Panopticon recognises the kind by itself and files it.";
const DEVICES = "Open Data → Devices & access and create an app token for the device.";

/** How to link or import each source. Keys: the source id; uploaded exports are prefixed `upload:`. */
const GUIDES: Record<string, Guide> = {
  location: {
    summary: "Your phone sends its position as it moves, using the OwnTracks app.",
    steps: [
      "Install OwnTracks on the phone.",
      DEVICES,
      "In OwnTracks set the mode to HTTP, the URL to this portal's /api/ingest/owntracks address, and the device's token as the password.",
      "Move around; points show up on the Map within a minute or two.",
    ],
  },
  health: {
    summary: "The Panopticon Link Android app reads Health Connect and sends it here.",
    steps: ["Install the Panopticon Link app on the phone.", DEVICES, "Enter the portal address and token in the app, then turn on Health.", "Grant the Health Connect permissions it asks for."],
    tip: "Samsung Health history from before the app can be added with a Samsung Health export (see that source below).",
  },
  screen: {
    summary: "Screen time comes from ActivityWatch on a computer and from Panopticon Link on the phone.",
    steps: ["Computer: install ActivityWatch and run the Panopticon sync script (clients/windows/panopticon-aw-sync.ps1) with a device token.", "Phone: turn on Screen time in Panopticon Link.", DEVICES],
  },
  phone: {
    summary: "Notifications, charging and Wi-Fi state are sent by Panopticon Link.",
    steps: ["Install Panopticon Link and sign in with a device token.", "Turn on Phone monitoring in the app.", "Grant Notification access when Android asks; without it only data use arrives."],
  },
  sms: {
    summary: "Texts and call logs are backed up on the phone and sent over Syncthing.",
    steps: ["Install Syncthing on the phone and a backup app that writes SMS and call-log files to a folder.", "Pair the phone with the server's Syncthing device (done with panopticon-syncthing-setup add-phone) over Tailscale.", "Share the backup folder to the server; files are picked up and imported automatically."],
  },
  mail: {
    summary: "Mail is fetched every hour from Proton through the Proton Bridge.",
    steps: ["Nothing to do day to day.", "If it stops, check that Proton Bridge is running and signed in, then look at the Sources page for the last run."],
  },
  bank: {
    summary: "Bank accounts are pulled nightly through SimpleFIN.",
    steps: ["Create a SimpleFIN Bridge account and link your banks there.", "Make a setup token and claim it for an access URL.", "Store the access URL as SIMPLEFIN_ACCESS_URL in Infisical; the nightly job picks it up."],
    tip: "SimpleFIN sends charges up to a few days late, so recent days may look incomplete.",
  },
  photos: {
    summary: "Photos come from Immich, nightly.",
    steps: ["Upload photos to Immich (the Immich mobile app can back up automatically).", "Nothing else to do; the nightly import reads Immich."],
  },
  tasks: {
    summary: "TickTick tasks are fetched every 15 minutes.",
    steps: ["Sign in to TickTick from the connect script on the server (panopticon-ticktick) once.", "The token is stored and refreshed by the importer."],
  },
  watched: {
    summary: "What you watch is read from Jellyfin hourly.",
    steps: ["Watch in Jellyfin while signed in as your user.", "Make sure the Jellyfin API key is saved for the importer; nothing else to do."],
  },
  chats: {
    summary: "AI conversations are read from Open WebUI hourly.",
    steps: ["Use Open WebUI as normal.", "The importer reads the chats with its stored API key; deleted chats are marked gone, not removed."],
  },
  spotify: {
    summary: "The last 50 plays are polled every 30 minutes through the Spotify Web API.",
    steps: ["Run the Spotify connect script on your PC (clients/windows/panopticon-spotify-connect.ps1).", "Sign in to Spotify in the window it opens and approve access.", "Plays begin to arrive at the next poll."],
    tip: "For your full listening history, also upload a Spotify data export.",
  },
  weather: {
    summary: "Daily weather comes from Open-Meteo with no account needed.",
    steps: ["Nothing to do. It uses the places from your timeline."],
  },
  drive: {
    summary: "Instagram export ZIPs saved to Dropbox are picked up automatically.",
    steps: ["Request your Instagram data (see the Instagram export guide) and choose to save the download to Dropbox, or put the ZIP anywhere in Dropbox named instagram-….zip.", "Connect Dropbox once with clients/windows/panopticon-drive-connect.ps1.", "About every 3 hours new ZIPs are copied in, imported, and then the Dropbox copy is deleted."],
  },
  maildocs: {
    summary: "Documents attached to your mail are found and filed every 20 minutes.",
    steps: ["Nothing to do once Mail is working."],
  },
  tailscale: {
    summary: "Devices on your tailnet are listed every 5 minutes.",
    steps: ["In the Tailscale admin console create an API access token (tskey-api-…, not an auth key).", "Save it as TAILSCALE_API_KEY in Infisical.", "It expires after at most 90 days; renew it before then."],
  },
  gateway: {
    summary: "Devices behind the home gateway are read over SSH every 5 minutes.",
    steps: ["Create an SSH key for the gateway and authorise it there.", "Save the private key as GATEWAY_SSH_KEY in Infisical."],
  },
  authentik: {
    summary: "Sign-in events come from Authentik every 15 minutes.",
    steps: ["In Authentik create a token of intent API for a user who can view events.", "Save it as AUTHENTIK_EVENTS_TOKEN in Infisical."],
  },

  "upload:google-takeout": {
    summary: "Google Takeout covers mail, Drive, YouTube, Chrome, Fit and more in one archive.",
    steps: ["Go to takeout.google.com and choose the products to include.", "Pick .zip and a size that splits into several files if it is large.", "Create the export and download the ZIPs when Google emails you.", UPLOAD],
    tip: "Do not select Location History here; use the Maps Timeline export instead.",
  },
  "upload:google-timeline": {
    summary: "Your Google Maps Timeline, exported from the phone.",
    steps: ["On the phone open Google Maps → profile → Settings → Your Timeline (or Location and privacy).", "Choose Export Timeline data and save the JSON file.", UPLOAD],
  },
  "upload:meta-instagram": {
    summary: "An Instagram 'Download your information' export.",
    steps: ["In Instagram open Accounts Center → Your information and permissions → Export your information.", "Choose Export to device, your Instagram account, all time, format JSON.", "Download the ZIP when it is ready.", "Upload it here, or save it to Dropbox as instagram-….zip and it is picked up automatically."],
  },
  "upload:meta-facebook": {
    summary: "A Facebook 'Download your information' export.",
    steps: ["Open Accounts Center → Your information and permissions → Download your information.", "Choose your Facebook account, the categories you want, all time, format JSON.", "Download the ZIP when it is ready.", UPLOAD],
  },
  "upload:samsung-health": {
    summary: "Samsung Health's 'Download personal data' export.",
    steps: ["In Samsung Health open Settings (⋮) → Download personal data.", "Confirm with your Samsung account and wait for the notification.", "Copy the ZIP off the phone.", UPLOAD],
  },
  "upload:spotify": {
    summary: "Spotify's extended streaming history.",
    steps: ["On spotify.com open Account → Privacy settings → Download your data.", "Tick Extended streaming history and request it.", "Confirm from the email; it can take up to 30 days to arrive.", UPLOAD],
  },
  "upload:discord": {
    summary: "Discord's 'Request all of my Data' package.",
    steps: ["In Discord open User Settings → Data & Privacy → Request all of my Data.", "Click the link in the email when it arrives.", UPLOAD],
  },
  "upload:hinge": {
    summary: "Hinge's 'Download my data' export (counts of likes, passes and chats only).",
    steps: ["In Hinge open Settings → Account → Download my data and request it.", "Download the ZIP from the email Hinge sends.", UPLOAD],
  },
  "upload:linkedin": {
    summary: "LinkedIn's data archive.",
    steps: ["On LinkedIn open Settings & Privacy → Data privacy → Get a copy of your data.", "Choose the larger archive if you want messages and connections, then request it.", "Download the ZIP from the email.", UPLOAD],
    tip: "The router needs Connections.csv plus Profile.csv or messages.csv in the ZIP.",
  },
  "upload:amazon": {
    summary: "Amazon's order history.",
    steps: ["Go to Amazon's Request My Data page and choose Your Orders.", "Confirm the request from the email and wait for the ZIP.", "The older Order History Report CSV also works.", UPLOAD],
  },
  "upload:telegram": {
    summary: "A Telegram Desktop chat export.",
    steps: ["In Telegram Desktop open Settings → Advanced → Export Telegram data.", "Choose Machine-readable JSON, and the chats and media you want.", "Zip the export folder.", UPLOAD],
  },
  "upload:contacts": {
    summary: "Your contacts as a vCard (.vcf) file.",
    steps: ["Export from the phone's Contacts app (Manage contacts → Export) or from contacts.google.com → Export → vCard.", UPLOAD],
  },
  "upload:outlook-pst": {
    summary: "An Outlook data file (.pst).",
    steps: ["In Outlook choose File → Open & Export → Import/Export → Export to a file → Outlook Data File (.pst).", "Pick the mailbox and save it.", UPLOAD],
  },
};

const guideFor = (s: Source): Guide | undefined => GUIDES[s.automatic ? s.id : `upload:${s.id}`];

/** A small ? next to a source's name that opens how to link or import it. */
export function SourceGuideButton({ source }: { source: Source }) {
  const [open, setOpen] = useState(false);
  const guide = guideFor(source);
  if (!guide) return null;
  return (
    <>
      <Button minimal small icon="help" className="pn-s-help" aria-label={`How to connect ${source.name}`} title="How to connect this source" onClick={() => setOpen(true)} />
      <Dialog isOpen={open} onClose={() => setOpen(false)} title={source.name} icon="help" className="pn-guide">
        <div className={Classes.DIALOG_BODY}>
          <p>{guide.summary}</p>
          <ol>
            {guide.steps.map((step, i) => <li key={i}>{step}</li>)}
          </ol>
          {guide.tip && <p className="pn-muted">{guide.tip}</p>}
          {!source.automatic && <p><Link to="/data?tab=import" onClick={() => setOpen(false)}>Go to Import</Link></p>}
        </div>
      </Dialog>
    </>
  );
}
