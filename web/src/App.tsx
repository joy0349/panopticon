import {
  Alignment,
  Button,
  Classes,
  Menu,
  MenuDivider,
  MenuItem,
  Navbar,
  NonIdealState,
  Popover,
  Spinner,
} from "@blueprintjs/core";
import { Fragment, lazy, Suspense, useEffect, useRef, useState } from "react";
import { Link, Navigate, Route, Routes, useLocation, useNavigate, useNavigationType } from "react-router-dom";
import { api, type Me } from "./api";
import CommandBar from "./components/CommandBar";
import { SetLeaf, type Part } from "./crumbs";
import SideNav, { useSideNav } from "./components/SideNav";
import { DATA_TABS, dataTab, placeOf } from "./nav";
import { OverviewPage } from "./pages/Overview";
import { useDateFormat } from "./format";
import { useSettingsVersion } from "./settings";
import { setThemeMode, useThemeMode, type ThemeMode } from "./theme";

// the map library is large: load it only for the pages that draw a map
const MapPage = lazy(() => import("./pages/Map"));
const TimelinePage = lazy(() => import("./pages/Timeline"));
const FacesPage = lazy(() => import("./pages/Faces"));
const PeoplePage = lazy(() => import("./pages/People"));
const DocumentsPage = lazy(() => import("./pages/Documents"));
const AskPage = lazy(() => import("./pages/Ask"));
const TasksPage = lazy(() => import("./pages/Tasks"));
const HealthPage = lazy(() => import("./pages/Health"));
const SpendingPage = lazy(() => import("./pages/Spending"));
const TransactionsPage = lazy(() => import("./pages/Transactions"));

// the pages are separate downloads; fetch them once the first one is up, so no page waits on its own code
const PAGES = [() => import("./pages/Timeline"), () => import("./pages/People"), () => import("./pages/Spending"), () => import("./pages/Transactions"), () => import("./pages/Ask"),
  () => import("./pages/Health"), () => import("./pages/Tasks"), () => import("./pages/Documents"), () => import("./pages/Faces"), () => import("./pages/Analytics")];
const PatternsPage = lazy(() => import("./pages/Patterns"));
const AnalyticsPage = lazy(() => import("./pages/Analytics"));
const DataPage = lazy(() => import("./pages/Data"));
const SettingsPage = lazy(() => import("./pages/Settings"));

const THEMES: [ThemeMode, string][] = [["system", "Match system"], ["light", "Light"], ["dark", "Dark"], ["darker", "Darker"]];

/** Signing out is a POST (a link must not be able to do it). It uses fetch, not a form: under the no-referrer policy a
 * form POST sends `Origin: null`, which the server refuses. The answer says where to go (the OIDC provider, or home). */
async function signOut() {
  let target = "/";
  try {
    const res = await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" });
    if (res.ok) target = (await res.json()).redirect ?? "/";
  } catch {
    /* offline: go home, which asks to sign in if the session is gone */
  }
  location.assign(target);
}

export function App() {
  const [me, setMe] = useState<Me | null>(null);
  const [searching, setSearching] = useState(false);
  const navigate = useNavigate();
  const location = useLocation();
  const menu = useSideNav(location.pathname);
  const content = useRef<HTMLElement>(null);
  const here = placeOf(location.pathname);
  const themeMode = useThemeMode();
  const dateFormat = useDateFormat();
  const settingsVersion = useSettingsVersion(); // other pages draw again when a setting changes; Settings itself stays put, so its scroll is kept
  // on the Data page, the tab is the page: "Data / Inbox"
  const tab = here?.entry.path === "/data" ? dataTab(new URLSearchParams(location.search).get("tab")) : null;

  useEffect(() => {
    api<Me>("/api/me").then(setMe).catch(() => undefined);
    const timer = setTimeout(() => PAGES.forEach((load) => void load().catch(() => undefined)), 1500);
    return () => clearTimeout(timer);
  }, []);

  // where each visited page was scrolled to, so that going back lands where you left
  const [leaf, setLeaf] = useState<Part[]>([]);
  const scrolled = useRef(new Map<string, number>());
  const how = useNavigationType();
  useEffect(() => {
    document.title = here ? `${tab ? tab.label : here.entry.label} · Panopticon` : "Panopticon";
    const box = content.current;
    const wanted = how === "POP" ? scrolled.current.get(location.key) : undefined;
    if (!box) return undefined;
    if (!wanted) {
      box.scrollTo(0, 0);
      return undefined;
    }
    // the page is still loading its data: try until it is tall enough, then leave the reader alone
    let tries = 0;
    const timer = setInterval(() => {
      box.scrollTo(0, wanted);
      if (box.scrollTop >= wanted - 2 || ++tries > 30) clearInterval(timer);
    }, 100);
    const stop = () => clearInterval(timer);
    box.addEventListener("wheel", stop, { once: true });
    box.addEventListener("touchstart", stop, { once: true });
    return () => {
      clearInterval(timer);
      box.removeEventListener("wheel", stop);
      box.removeEventListener("touchstart", stop);
    };
  }, [location.pathname, tab?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  const keys = useRef<(e: KeyboardEvent) => void>(() => undefined);
  keys.current = (e) => {
    const target = e.target as HTMLElement;
    const typing = target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName);
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      setSearching((open) => !open);
    } else if (!typing && !e.ctrlKey && !e.metaKey && !e.altKey && e.key === "[") menu.toggle();
    else if (e.key === "Escape" && menu.covering) menu.close();
  };
  useEffect(() => {
    const listen = (e: KeyboardEvent) => keys.current(e);
    window.addEventListener("keydown", listen);
    return () => window.removeEventListener("keydown", listen);
  }, []);

  if (!me) {
    return <NonIdealState icon={<Spinner />} title="Signing in…" />;
  }

  const userMenu = (
    <Menu>
      <MenuItem disabled icon="person" text={me.name ?? me.username} label={me.email ?? undefined} />
      <MenuDivider />
      <MenuItem icon="contrast" text="Theme">
        {THEMES.map(([mode, label]) => (
          <MenuItem key={mode} text={label} roleStructure="listoption" selected={themeMode === mode} onClick={() => setThemeMode(mode)} />
        ))}
      </MenuItem>
      <MenuItem icon="log-out" text="Sign out" onClick={signOut} />
    </Menu>
  );

  return (
    <div className={`pn-shell${menu.open ? "" : " pn-slim"}${menu.fold ? " pn-fold" : ""}${menu.covering ? " pn-menu-over" : ""}`}>
      <Navbar className="pn-navbar">
        <Navbar.Group align={Alignment.START}>
          <Button variant="minimal" className="pn-brand" icon="eye-open" text={<strong>Panopticon</strong>} aria-label="Panopticon, overview" onClick={() => navigate("/")} />
          {here && (
            <>
              <Navbar.Divider />
              <span className="pn-crumbs">
                {tab ? (
                  <>
                    <Link to="/data" className="pn-crumb-link">Data</Link>
                    <span className={Classes.TEXT_MUTED} aria-hidden="true">/</span>
                    <span>{tab.label}</span>
                  </>
                ) : (
                  <>
                    <span className={`${Classes.TEXT_MUTED} pn-crumb-group`}>{here.group}</span>
                    <span className={`${Classes.TEXT_MUTED} pn-crumb-group`} aria-hidden="true">/</span>
                    {leaf.length > 0 ? <Link to={here.entry.path} className="pn-crumb-link">{here.entry.label}</Link> : <span>{here.entry.label}</span>}
                    {leaf.map((p, i) => (
                      <Fragment key={i}>
                        <span className={Classes.TEXT_MUTED} aria-hidden="true">/</span>
                        {p.to ? <Link to={p.to} state={p.state} className="pn-crumb-link">{p.label}</Link> : <span className="pn-crumb-leaf" title={p.label}>{p.label}</span>}
                      </Fragment>
                    ))}
                  </>
                )}
              </span>
            </>
          )}
        </Navbar.Group>
        <Navbar.Group align={Alignment.END}>
          <Button variant="outlined" className="pn-search" icon="search" aria-label="Search or jump to" title="Search or jump to  Ctrl+K" onClick={() => setSearching(true)}
            text={<span className="pn-search-text">Search or jump to <kbd>Ctrl K</kbd></span>} />
          <Popover content={userMenu} placement="bottom-end">
            <Button variant="minimal" icon="user" endIcon="caret-down" aria-label={`Account: ${me.username}`} text={<span className="pn-username">{me.username}</span>} />
          </Popover>
        </Navbar.Group>
      </Navbar>
      <CommandBar open={searching} onClose={() => setSearching(false)} />

      <SideNav path={location.pathname} menu={menu} />

      <main key={location.pathname === "/settings" ? "settings" : `${dateFormat}-${settingsVersion}`} className="pn-content" ref={content} onScroll={(e) => scrolled.current.set(location.key, e.currentTarget.scrollTop)}>
        <SetLeaf.Provider value={setLeaf}>
        <Suspense fallback={<NonIdealState icon={<Spinner />} />}>
        <Routes>
          <Route path="/ask" element={<AskPage />} />
          <Route path="/tasks" element={<TasksPage />} />
          <Route path="/health" element={<HealthPage />} />
          <Route path="/spending" element={<SpendingPage />} />
          <Route path="/transactions" element={<TransactionsPage />} />
          <Route path="/patterns" element={<PatternsPage />} />
          <Route path="/analytics" element={<AnalyticsPage />} />
          <Route path="/timeline" element={<TimelinePage />} />
          <Route path="/map" element={<MapPage />} />
          <Route path="/faces" element={<FacesPage />} />
          <Route path="/people/:id?" element={<PeoplePage />} />
          <Route path="/" element={<OverviewPage />} />
          <Route path="/data" element={<DataPage />} />
          <Route path="/settings" element={<SettingsPage />} />
          {/* the pages that became tabs of Data keep their old addresses */}
          {DATA_TABS.flatMap((t) => t.old.map((path) => <Route key={path} path={path} element={<Navigate replace to={`/data?tab=${t.id}`} />} />))}
          <Route path="/documents/:id?" element={<DocumentsPage />} />
          <Route path="*" element={<NonIdealState icon="search" title="Page not found" action={<Button text="Go to Overview" onClick={() => navigate("/")} />} />} />
        </Routes>
        </Suspense>
        </SetLeaf.Provider>
      </main>
    </div>
  );
}
