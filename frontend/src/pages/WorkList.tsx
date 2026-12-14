// Simplified workflow (2026-12-10), stages 2 to 4 of a work list: review every field in one grid, pick an export
// template to see the gaps highlighted, fill them in place, then export with that template.

import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, channelApi, type FileDownload } from "../api/client";
import { channelRight, useChannels, useMe } from "../api/hooks";
import type { ExportTemplateSpec, GapAnalysis, WorkList } from "../api/types";
import { Badge, Dialog, ErrorBox, Spinner, useToast } from "../components/Common";
import { formatDate } from "../lib/format";
import { ProductGridPage } from "./ProductGrid";

const KIND_LABEL: Record<string, string> = { setup_file: "Built in", master_file: "Built in", channel: "Channel", saved: "Saved template" };

function useObjectUrl(result: FileDownload | undefined): string | undefined {
  const [url, setUrl] = useState<string>();
  useEffect(() => {
    if (!result) return undefined;
    const u = URL.createObjectURL(result.blob);
    setUrl(u);
    return () => URL.revokeObjectURL(u);
  }, [result]);
  return url;
}

function Stages({ current }: { current: 1 | 2 | 3 | 4 }) {
  const steps = ["Upload and match", "Review every field", "Pick a template, see the gaps", "Export"];
  return (
    <div className="stages" aria-label="Workflow stages">
      {steps.map((label, i) => {
        const n = (i + 1) as 1 | 2 | 3 | 4;
        const cls = n < current ? "done" : n === current ? "current" : "";
        return (
          <div key={label} className={`stage ${cls}`}>
            <span className="num">{n < current ? "✓" : n}</span>
            {label}
          </div>
        );
      })}
    </div>
  );
}

function MatchSummary({ wl, onAdd, canEdit }: { wl: WorkList; onAdd: (text: string) => void; canEdit: boolean }) {
  const [open, setOpen] = useState(false);
  const [more, setMore] = useState("");
  const [adding, setAdding] = useState(false);
  const loaded = wl.loaded_columns.filter((c) => c.written || c.rejected || c.unchanged || c.kept_erp);
  return (
    <div className="panel">
      <div className="panel-body stack gap8">
        <div className="row" style={{ justifyContent: "space-between" }}>
          <div className="row">
            <span>
              <strong>{wl.matched}</strong> style-color{wl.matched === 1 ? "" : "s"} from {wl.lines} line{wl.lines === 1 ? "" : "s"}
              {wl.source_file_name ? ` in ${wl.source_file_name}` : " pasted"}
            </span>
            {wl.unmatched.length > 0 && (
              <button className="link small" onClick={() => setOpen((o) => !o)}>
                <Badge color="amber">{wl.unmatched.length} not found</Badge>
              </button>
            )}
            {wl.values_written > 0 && <Badge color="green">{wl.values_written} values loaded from the file</Badge>}
            {wl.key_kinds.length > 0 && <span className="faint small">matched by {wl.key_kinds.map((k) => k.replace("_", "-")).join(", ")}</span>}
          </div>
          <div className="row">
            {canEdit && (
              <button className="small" onClick={() => setAdding((a) => !a)}>
                Add lines
              </button>
            )}
            <button className="link small" onClick={() => setOpen((o) => !o)}>
              {open ? "Hide details" : "Details"}
            </button>
          </div>
        </div>
        {adding && (
          <div className="row">
            <textarea value={more} onChange={(e) => setMore(e.target.value)} placeholder={"6000150\n840000000011"} style={{ width: 360, minHeight: 60 }} />
            <button
              className="primary small"
              disabled={!more.trim()}
              onClick={() => {
                onAdd(more);
                setMore("");
                setAdding(false);
              }}
            >
              Match and add
            </button>
          </div>
        )}
        {open && (
          <div className="two-col">
            <div>
              <h4>Lines not found</h4>
              {wl.unmatched.length === 0 && <div className="faint small">Every line matched.</div>}
              {wl.unmatched.length > 0 && (
                <table className="data">
                  <thead>
                    <tr>
                      <th>Line</th>
                      <th>Value</th>
                      <th>Why</th>
                    </tr>
                  </thead>
                  <tbody>
                    {wl.unmatched.slice(0, 200).map((u, i) => (
                      <tr key={i}>
                        <td>{u.line || ""}</td>
                        <td>{u.value}</td>
                        <td className="small">{u.reason}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
              {wl.unmatched.length > 200 && <div className="faint small">and {wl.unmatched.length - 200} more</div>}
            </div>
            <div>
              <h4>Columns loaded from the file</h4>
              {loaded.length === 0 && <div className="faint small">The file had no other columns the PIM knows.</div>}
              {loaded.length > 0 && loaded.every((c) => c.written === 0 && c.rejected > 0) && (
                <div className="banner warn small" role="status">
                  Nothing from the file was saved: every value was rejected. The reasons are listed per column below. If they say
                  "No edit rights", your account needs a PIM role with edit rights on those groups before you upload again.
                </div>
              )}
              {loaded.length > 0 && (
                <table className="data">
                  <thead>
                    <tr>
                      <th>File column</th>
                      <th>PIM field</th>
                      <th>Written</th>
                      <th>Unchanged</th>
                      <th title="Blue Cherry already had a value, so the PIM kept it">Kept Blue Cherry value</th>
                      <th>Rejected</th>
                    </tr>
                  </thead>
                  <tbody>
                    {loaded.map((c) => (
                      <tr key={c.header}>
                        <td>{c.header}</td>
                        <td className="small">{c.attribute_code}</td>
                        <td>{c.written}</td>
                        <td>{c.unchanged}</td>
                        <td>{c.kept_erp ?? 0}</td>
                        <td>
                          {c.rejected}
                          {c.reasons.length > 0 && <div className="faint small">{c.reasons.join("; ")}</div>}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
              {wl.skipped_columns.length > 0 && (
                <div className="faint small" style={{ marginTop: 6 }}>
                  Not loaded: {wl.skipped_columns.join(", ")}
                </div>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

export function WorkListPage() {
  const { id = "" } = useParams();
  const qc = useQueryClient();
  const toast = useToast();
  const navigate = useNavigate();
  const me = useMe();
  const channels = useChannels();
  const wl = useQuery({ queryKey: ["worklists", id], queryFn: () => api.worklists.detail(id), enabled: !!id });
  const templates = useQuery({ queryKey: ["export-templates"], queryFn: api.exportTemplates.list });

  const [templateId, setTemplateId] = useState<string>("");
  const [onlyGaps, setOnlyGaps] = useState(false);
  const [exportResult, setExportResult] = useState<FileDownload>();
  const [renaming, setRenaming] = useState(false);
  const [newName, setNewName] = useState("");
  const downloadUrl = useObjectUrl(exportResult);

  // Start on the template the list was last worked with, once; the user can clear the picker afterwards.
  const appliedSaved = useRef(false);
  useEffect(() => {
    if (appliedSaved.current || !wl.data) return;
    appliedSaved.current = true;
    if (wl.data.template_id) setTemplateId(wl.data.template_id);
  }, [wl.data]);

  const template: ExportTemplateSpec | undefined = useMemo(
    () => templates.data?.find((t) => t.id === templateId),
    [templates.data, templateId],
  );

  const gaps = useQuery({
    queryKey: ["worklists", id, "gaps", templateId, wl.data?.entity_ids.length, wl.data?.updated_at],
    queryFn: () => api.worklists.gaps(id, templateId),
    enabled: !!id && !!templateId && !!wl.data,
  });

  const gapCells = useMemo(() => {
    const m = new Map<string, Set<string>>();
    for (const r of gaps.data?.rows ?? []) {
      const codes = new Set(r.missing.map((x) => x.attribute_code).filter((c): c is string => !!c));
      if (codes.size) m.set(r.entity_id, codes);
    }
    return m;
  }, [gaps.data]);
  // The template's columns, in its own order, so the grid's columns stay put while the gaps are filled. A channel has
  // no column list, so its gap columns are shown by header name instead.
  const gapColumns = useMemo(() => {
    if (template && template.kind !== "channel") {
      return Array.from(new Set(template.columns.filter((c) => c.attribute_code).map((c) => `attr:${c.attribute_code}`)));
    }
    return (gaps.data?.columns ?? [])
      .filter((c) => c.attribute_code)
      .sort((a, b) => a.header.localeCompare(b.header))
      .map((c) => `attr:${c.attribute_code}`);
  }, [template, gaps.data]);
  const gapRowIds = useMemo(() => new Set((gaps.data?.rows ?? []).filter((r) => r.missing.length).map((r) => r.entity_id)), [gaps.data]);
  const readyIds = useMemo(() => (gaps.data?.rows ?? []).filter((r) => r.ready).map((r) => r.entity_id), [gaps.data]);

  const entityIds = useMemo(() => {
    const all = wl.data?.entity_ids ?? [];
    return onlyGaps && gaps.data ? all.filter((e) => gapRowIds.has(e)) : all;
  }, [wl.data?.entity_ids, onlyGaps, gaps.data, gapRowIds]);

  const invalidate = () => void qc.invalidateQueries({ queryKey: ["worklists"] });
  const addLines = useMutation({
    mutationFn: (text: string) => api.worklists.addLines(id, text),
    onSuccess: (res) => {
      invalidate();
      toast(`${res.matched} style-colors in the list now`, "ok");
    },
  });
  const rename = useMutation({
    mutationFn: (name: string) => api.worklists.patch(id, { name }),
    onSuccess: () => {
      invalidate();
      setRenaming(false);
    },
  });
  const pickTemplate = useMutation({ mutationFn: (template_id: string) => api.worklists.patch(id, { template_id }) });
  const exportFile = useMutation({
    mutationFn: (ids?: string[]) => api.worklists.export(id, { template_id: templateId, entity_ids: ids }),
    onSuccess: (res) => {
      setExportResult(res);
      invalidate();
    },
  });
  const buildPackage = useMutation({
    mutationFn: () =>
      api.packages.create({ channel_code: template!.channel_code!, selection: { entity_ids: entityIds }, snapshot: { mode: "api" } }),
    onSuccess: (pkg) => navigate(`/packages/${encodeURIComponent(pkg.id)}`),
  });
  const runChannel = useMutation({
    mutationFn: (mode: "dry_run" | "publish") =>
      (mode === "dry_run" ? channelApi.dryRun : channelApi.publish)(template!.channel_code!, { selection: { entity_ids: entityIds }, mode: "full", preview: 5 }),
    onSuccess: (p) => navigate(`/exports/${encodeURIComponent(p.id)}`),
  });

  if (wl.isLoading) return <Spinner label="Loading the list" />;
  if (wl.isError || !wl.data) return <ErrorBox error={wl.error} title="Could not load this list" />;
  const list = wl.data;
  const canEditList = list.created_by === me.data?.email || !!me.data?.permissions.includes("admin_metadata");
  const canExport = !!me.data?.permissions.includes("export");
  const stage: 1 | 2 | 3 | 4 = !templateId ? 2 : exportResult || list.last_exported_at ? 4 : 3;
  const channel = template?.channel_code ? channels.data?.find((c) => c.code === template.channel_code) : undefined;
  const canRunChannel = !!template?.channel_code && channelRight(me.data, template.channel_code, "run");

  const chooseTemplate = (tid: string) => {
    setTemplateId(tid);
    setExportResult(undefined);
    setOnlyGaps(false);
    if (tid && canEditList) pickTemplate.mutate(tid);
  };

  return (
    <div className="worklist-page">
      <div className="page-header" style={{ marginBottom: 0 }}>
        <div>
          <div className="row">
            <Link to="/work" className="small muted">
              Work a list
            </Link>
            <span className="faint">/</span>
            {renaming ? (
              <form
                className="row"
                onSubmit={(e) => {
                  e.preventDefault();
                  if (newName.trim()) rename.mutate(newName.trim());
                }}
              >
                <input value={newName} onChange={(e) => setNewName(e.target.value)} autoFocus style={{ width: 320 }} />
                <button type="submit" className="primary small">
                  Save
                </button>
                <button type="button" className="small" onClick={() => setRenaming(false)}>
                  Cancel
                </button>
              </form>
            ) : (
              <h1 style={{ margin: 0 }}>
                {list.name}{" "}
                {canEditList && (
                  <button
                    className="link small"
                    onClick={() => {
                      setNewName(list.name);
                      setRenaming(true);
                    }}
                  >
                    rename
                  </button>
                )}
              </h1>
            )}
          </div>
          <div className="faint small">
            Started by {list.created_by} {formatDate(list.created_at)}
            {list.last_exported_at ? `, last exported ${formatDate(list.last_exported_at)}` : ""}
          </div>
        </div>
        <div className="actions row">
          <label className="row">
            <span className="small muted">Export template</span>
            <select value={templateId} onChange={(e) => chooseTemplate(e.target.value)} style={{ minWidth: 260 }}>
              <option value="">Pick a template to see the gaps</option>
              {(["setup_file", "saved", "channel"] as const).map((kind) => {
                // The built-in group holds both the setup file and the Master File.
                const group = (templates.data ?? []).filter((t) => t.kind === kind || (kind === "setup_file" && t.kind === "master_file"));
                if (!group.length) return null;
                return (
                  <optgroup key={kind} label={KIND_LABEL[kind]}>
                    {group.map((t) => (
                      <option key={t.id} value={t.id}>
                        {t.name}
                      </option>
                    ))}
                  </optgroup>
                );
              })}
            </select>
          </label>
          <Link to="/export-templates" className="btn small">
            Manage templates
          </Link>
        </div>
      </div>
      <Stages current={stage} />
      <MatchSummary wl={list} onAdd={(t) => addLines.mutate(t)} canEdit={canEditList} />
      {addLines.isError && <ErrorBox error={addLines.error} title="Could not add those lines" />}

      {templateId && (
        <div className="panel">
          <div className="panel-body stack gap8">
            {gaps.isLoading && <Spinner label="Checking the gaps" />}
            {gaps.isError && <ErrorBox error={gaps.error} title="Could not run the gap analysis" />}
            {gaps.data && <GapPanel gaps={gaps.data} onlyGaps={onlyGaps} setOnlyGaps={setOnlyGaps} />}
            <div className="row" style={{ justifyContent: "space-between", flexWrap: "wrap" }}>
              <span className="small muted">
                {template?.kind === "channel"
                  ? `Gaps are ${template.name}'s required fields. The file is built by the channel itself.`
                  : "Highlighted cells are what this export would leave blank. Type straight into the grid; every edit is saved to the PIM."}
              </span>
              <div className="row">
                {template && template.kind !== "channel" && canExport && (
                  <>
                    <button className="primary" disabled={exportFile.isPending || entityIds.length === 0} onClick={() => exportFile.mutate(undefined)}>
                      {exportFile.isPending ? "Building" : `Export ${list.entity_ids.length} rows (${template.file_format})`}
                    </button>
                    {gaps.data && readyIds.length > 0 && readyIds.length < list.entity_ids.length && (
                      <button disabled={exportFile.isPending} onClick={() => exportFile.mutate(readyIds)} title="Only the rows with no gaps">
                        Export the {readyIds.length} complete rows
                      </button>
                    )}
                  </>
                )}
                {template?.kind === "channel" && channel?.kind === "dtc" && (
                  <button className="primary" disabled={!canRunChannel || buildPackage.isPending || entityIds.length === 0} onClick={() => buildPackage.mutate()}
                          title={canRunChannel ? "Builds the Shopify update package (review workbook plus Matrixify file) for this list" : "You need run rights on this channel"}>
                    {buildPackage.isPending ? "Building" : "Build Shopify package"}
                  </button>
                )}
                {template?.kind === "channel" && channel && channel.kind !== "dtc" && (
                  <>
                    <button disabled={!canRunChannel || runChannel.isPending || entityIds.length === 0} onClick={() => runChannel.mutate("dry_run")}
                            title={canRunChannel ? "Validates the feed without sending it" : "You need run rights on this channel"}>
                      Dry run
                    </button>
                    <button className="primary" disabled={!canRunChannel || runChannel.isPending || entityIds.length === 0} onClick={() => runChannel.mutate("publish")}>
                      {runChannel.isPending ? "Running" : `Run ${channel.label} export`}
                    </button>
                  </>
                )}
                {!canExport && template?.kind !== "channel" && <span className="faint small">Your role cannot export.</span>}
              </div>
            </div>
            {exportFile.isError && <ErrorBox error={exportFile.error} title="Could not build the export" />}
            {buildPackage.isError && <ErrorBox error={buildPackage.error} title="Could not build the package" />}
            {runChannel.isError && <ErrorBox error={runChannel.error} title="Could not run the channel export" />}
            {exportResult && downloadUrl && (
              <div className="row">
                <a className="btn primary" href={downloadUrl} download={exportResult.fileName}>
                  Download {exportResult.fileName}
                </a>
                <span className="small muted">
                  {exportResult.summary.rows_exported} rows, {exportResult.summary.cells_filled} cells filled, {exportResult.summary.cells_blank} still blank.
                  {exportResult.fileName.endsWith(".xlsx") ? " The PIM Export Report sheet lists every blank cell per row." : ""}
                </span>
              </div>
            )}
          </div>
        </div>
      )}

      <ProductGridPage entityIds={entityIds} gapCells={gapCells} extraColumns={gapColumns} />
      {pickTemplate.isError && (
        <Dialog title="Could not remember the template" onClose={() => pickTemplate.reset()}>
          <ErrorBox error={pickTemplate.error} />
        </Dialog>
      )}
    </div>
  );
}

function GapPanel({ gaps, onlyGaps, setOnlyGaps }: { gaps: GapAnalysis; onlyGaps: boolean; setOnlyGaps: (b: boolean) => void }) {
  const [showAll, setShowAll] = useState(false);
  const hot = gaps.columns.filter((c) => c.missing > 0);
  const shown = showAll ? gaps.columns : hot;
  return (
    <div className="stack gap8">
      <div className="row" style={{ justifyContent: "space-between", flexWrap: "wrap" }}>
        <div className="row">
          <strong>{gaps.template.name}</strong>
          {gaps.rows_with_gaps === 0 ? (
            <Badge color="green">Every row is complete</Badge>
          ) : (
            <Badge color="amber">
              {gaps.rows_with_gaps} of {gaps.total_rows} rows have gaps, {gaps.cells_missing} cells
            </Badge>
          )}
          {gaps.rows_ready > 0 && gaps.rows_with_gaps > 0 && <Badge color="green">{gaps.rows_ready} ready</Badge>}
          {gaps.rows.some((r) => !r.eligible) && (
            <Badge color="red" title="Not eligible for this channel by brand or division">
              {gaps.rows.filter((r) => !r.eligible).length} not eligible
            </Badge>
          )}
        </div>
        <label className="inline">
          <input type="checkbox" checked={onlyGaps} onChange={(e) => setOnlyGaps(e.target.checked)} disabled={gaps.rows_with_gaps === 0} />
          Show only rows with gaps
        </label>
      </div>
      {hot.length === 0 && gaps.columns.length > 0 && <div className="small muted">Every checked column is filled for every row.</div>}
      <div className="gap-columns">
        {shown.map((c) => (
          <span key={c.header} className={`chip ${c.missing > 0 ? "hot" : "ok"}`} title={c.attribute_code ? `PIM field ${c.attribute_code}` : "Not a PIM attribute"}>
            {c.header} <span className="count">{c.missing}</span>
          </span>
        ))}
        {gaps.columns.length > hot.length && (
          <button className="link small" onClick={() => setShowAll((s) => !s)}>
            {showAll ? "Only the gaps" : `Show the ${gaps.columns.length - hot.length} complete columns`}
          </button>
        )}
      </div>
    </div>
  );
}
