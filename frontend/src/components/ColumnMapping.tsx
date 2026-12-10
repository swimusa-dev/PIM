// The mapping step of a work list upload: every column of the file, the PIM field the PIM matched it to, and what
// loading it would do, checked value by value. The person confirms the match or picks another field (or "Don't load").
// Their picks are remembered for the next file with the same headers.

import type { UploadColumnPlan, UploadFieldChoice, UploadPreview } from "../api/types";

const NOT_LOADED: Record<string, string> = {
  erp: "Owned by Blue Cherry",
  derived: "Worked out by the PIM",
  reference_record: "From a reference record",
  sku: "Size-level field",
  no_rights: "No edit rights",
  duplicate: "Already loaded by another column",
};

function statusBadge(c: UploadColumnPlan) {
  if (c.status === "key") return <span className="badge teal">Identifier</span>;
  if (c.status === "load") {
    if (c.invalid && !c.ok) return <span className="badge red">{c.invalid} rejected</span>;
    if (c.invalid)
      return (
        <span className="badge amber">
          {c.ok} load, {c.invalid} rejected
        </span>
      );
    return <span className="badge green">{c.ok} load</span>;
  }
  if (c.status === "empty") return <span className="badge">Blank</span>;
  if (c.status === "skipped") return <span className="badge">Not loaded</span>;
  if (c.status === "unmapped") return <span className="badge amber">{c.filled ? "Pick a field" : "Blank"}</span>;
  return <span className="badge blue">{NOT_LOADED[c.status] ?? "Not loaded"}</span>;
}

function groupChoices(choices: UploadFieldChoice[]) {
  const out = new Map<string, UploadFieldChoice[]>();
  for (const c of choices) out.set(c.group, [...(out.get(c.group) ?? []), c]);
  return [...out.entries()];
}

export function summarize(preview: UploadPreview) {
  const cols = preview.columns.filter((c) => c.status !== "key");
  return {
    load: cols.filter((c) => c.status === "load").length,
    rejected: cols.reduce((n, c) => n + (c.status === "load" ? c.invalid : 0), 0),
    pick: cols.filter((c) => c.status === "unmapped" && c.filled).length,
    notLoaded: cols.filter((c) => !["load", "unmapped", "empty"].includes(c.status)).length,
    blank: cols.filter((c) => c.status === "empty" || (c.status === "unmapped" && !c.filled)).length,
  };
}

export function ColumnMapping({
  preview,
  columnMap,
  onChange,
  busy,
}: {
  preview: UploadPreview;
  columnMap: Record<string, string>;
  onChange: (header: string, code: string) => void;
  busy?: boolean;
}) {
  const grouped = groupChoices(preview.choices);
  const known = new Set(preview.choices.map((c) => c.code));
  const s = summarize(preview);
  return (
    <div className="stack gap12">
      <div className="row small" style={{ gap: 8, flexWrap: "wrap" }}>
        <span className="muted">
          {preview.rows} row{preview.rows === 1 ? "" : "s"}
          {preview.sheet ? ` on sheet "${preview.sheet}"` : ""}, headers on row {preview.header_row}.
        </span>
        <span className="badge green">{s.load} columns load</span>
        {s.rejected > 0 && <span className="badge red">{s.rejected} values rejected</span>}
        {s.pick > 0 && <span className="badge amber">{s.pick} need a field</span>}
        {s.notLoaded > 0 && <span className="badge blue">{s.notLoaded} not loaded</span>}
        {s.blank > 0 && <span className="badge">{s.blank} blank</span>}
        {busy && <span className="faint">Checking...</span>}
      </div>
      <div className="mapping-scroll">
        <table className="data compact mapping">
          <thead>
            <tr>
              <th>File column</th>
              <th>Sample</th>
              <th>PIM field</th>
              <th>Check</th>
            </tr>
          </thead>
          <tbody>
            {preview.columns.map((c) => {
              const picked = c.header in columnMap ? columnMap[c.header] : (c.attribute_code ?? "");
              const value = known.has(picked) ? picked : "";
              return (
                <tr key={c.header} className={c.status === "key" ? "key-row" : undefined}>
                  <td>
                    <strong>{c.header.trim()}</strong>
                    {c.group && <div className="faint small">{c.group}</div>}
                  </td>
                  <td className="small sample">
                    {c.samples.length ? c.samples.map((v) => <div key={v}>{v.length > 60 ? `${v.slice(0, 60)}...` : v}</div>) : <span className="faint">blank</span>}
                  </td>
                  <td>
                    {c.status === "key" ? (
                      <span className="muted small">Matches the product</span>
                    ) : (
                      <>
                        <select value={value} onChange={(e) => onChange(c.header, e.target.value)} aria-label={`PIM field for ${c.header.trim()}`}>
                          <option value="">Don't load</option>
                          {grouped.map(([group, opts]) => (
                            <optgroup key={group} label={group}>
                              {opts.map((o) => (
                                <option key={o.code} value={o.code}>
                                  {o.label}
                                </option>
                              ))}
                            </optgroup>
                          ))}
                        </select>
                        {c.matched_by === "saved" && <div className="faint small">Your earlier choice</div>}
                        {c.matched_by === "auto" && c.status === "load" && <div className="faint small">Matched by name</div>}
                      </>
                    )}
                  </td>
                  <td className="small">
                    {statusBadge(c)}
                    {c.reason && (c.erp_fill || !["key", "load", "empty"].includes(c.status)) && <div className="muted">{c.reason}</div>}
                    {c.invalid_samples.map((x) => (
                      <div key={x.value} className="mapping-error">
                        {x.error}
                      </div>
                    ))}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
