// App shell: left nav (Phase 4 adds AI, AI-04), top bar with signed-in email and notification bell (DM-09), ERP
// staleness banner (IMP-09).

import { useState } from "react";
import { NavLink, Outlet, useLocation } from "react-router-dom";
import { useHealth, useMe } from "../api/hooks";
import { formatDate, hoursSince } from "../lib/format";
import { NotificationBell } from "./NotificationBell";

// Simplified workflow (2026-12-10): the nav leads with the four-stage flow (Work a list), the all-products grid, the
// export templates and Admin. Everything else stays reachable under Advanced until the team asks for it back.
type NavItem = { to: string; label: string; end?: boolean; sub?: boolean };
const NAV: NavItem[] = [
  { to: "/", label: "Home", end: true },
  { to: "/work", label: "Work a list" },
  { to: "/products", label: "All products" },
  { to: "/export-templates", label: "Export templates" },
  { to: "/admin", label: "Admin", end: true },
];
const ADVANCED: NavItem[] = [
  { to: "/workflows", label: "My Work" },
  { to: "/approvals", label: "Approvals" },
  { to: "/imports", label: "Imports" },
  { to: "/worksheets", label: "Worksheets" },
  { to: "/setup-file", label: "Setup file" },
  { to: "/bulk", label: "Bulk actions" },
  { to: "/exports", label: "Exports" },
  { to: "/packages", label: "Packages" },
  { to: "/images", label: "Images" },
  { to: "/ai", label: "AI" },
  { to: "/reference", label: "Reference data" },
  { to: "/admin/rules", label: "Rules" },
];
const LS_ADVANCED = "pim.nav.advanced";

export function AppShell() {
  const me = useMe();
  const health = useHealth();
  const loc = useLocation();
  const flush = loc.pathname === "/products";
  const onAdvancedPage = ADVANCED.some((n) => loc.pathname === n.to || loc.pathname.startsWith(n.to + "/"));
  const [advanced, setAdvanced] = useState<boolean>(() => {
    try {
      return localStorage.getItem(LS_ADVANCED) === "1";
    } catch {
      return false;
    }
  });
  const showAdvanced = advanced || onAdvancedPage;
  const toggleAdvanced = () => {
    const next = !showAdvanced;
    setAdvanced(next);
    try {
      localStorage.setItem(LS_ADVANCED, next ? "1" : "0");
    } catch {
      // ignore storage failures
    }
  };

  const h = health.data;
  const stale = h?.erp_stale;
  const age = hoursSince(h?.erp_last_load_at);

  return (
    <div className="shell">
      <aside className="shell-nav">
        <div className="shell-brand">
          <span className="dot" />
          The Fitting Room PIM
        </div>
        <nav>
          {NAV.map((n) => (
            <NavLink
              key={n.to}
              to={n.to}
              end={n.end}
              className={({ isActive }) => `${isActive ? "active" : ""}${n.sub ? " sub" : ""}`}
            >
              {n.label}
            </NavLink>
          ))}
          <button type="button" className="nav-section" onClick={toggleAdvanced} aria-expanded={showAdvanced}>
            {showAdvanced ? "▾" : "▸"} Advanced
          </button>
          {showAdvanced &&
            ADVANCED.map((n) => (
              <NavLink key={n.to} to={n.to} end={n.end} className={({ isActive }) => `${isActive ? "active" : ""} sub`}>
                {n.label}
              </NavLink>
            ))}
        </nav>
        <div style={{ marginTop: "auto", padding: 12 }} className="faint small">
          {h ? `Version ${h.version}` : ""}
          {h?.erp_last_load_at && (
            <div title="Last successful Style Master load">ERP load {formatDate(h.erp_last_load_at)}</div>
          )}
        </div>
      </aside>
      <header className="shell-topbar">
        <span className="app-name">The Fitting Room PIM</span>
        <span className="user">
          <NotificationBell />
          {me.isLoading && <span>Signing in</span>}
          {me.isError && <span style={{ color: "var(--red)" }}>Could not load /api/me</span>}
          {me.data && (
            <>
              <span>{me.data.email}</span>
              {me.data.roles.length > 0 && <span className="badge teal">{me.data.roles.join(", ")}</span>}
            </>
          )}
        </span>
      </header>
      <div className="shell-banner">
        {me.data && me.data.roles.length === 0 && (
          <div className="banner error" role="status">
            Your account {me.data.email} has no PIM role yet, so you can see products but no attribute values, and nothing you
            upload or edit will be saved. Ask a PIM Admin to add you under Admin, User roles.
          </div>
        )}
        {stale && (
          <div className="banner warn" role="status">
            Style Master data is older than {h?.erp_stale_threshold_hours} hours
            {age !== null ? ` (${age} hours old)` : ""}, last load at{" "}
            {h?.erp_last_load_at ? formatDate(h.erp_last_load_at) : "unknown"}. Check the ingest job under Admin, Telemetry.
          </div>
        )}
        {health.isError && (
          <div className="banner error" role="status">
            The API is not responding. Data on this page may be unavailable.
          </div>
        )}
      </div>
      <main className={`shell-main${flush ? " flush" : ""}`}>
        <Outlet />
      </main>
    </div>
  );
}
