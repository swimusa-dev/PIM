// Simplified workflow (2026-12-10): export templates. The built-in setup file and the channels are listed for
// reference; the team builds new ones by uploading the file a retailer or marketplace handed them, mapping each
// column to a PIM field, and saving it. A saved template then appears in every work list's template picker.

import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import { useMe } from "../api/hooks";
import type { ExportSource, ExportTemplateColumn, ExportTemplateSpec } from "../api/types";
import { Badge, Confirm, Empty, ErrorBox, Spinner, useToast } from "../components/Common";
import { formatDate } from "../lib/format";

const KIND_LABEL: Record<string, string> = { setup_file: "Built in", master_file: "Built in", channel: "Channel", saved: "Saved" };

interface Draft {
  id?: string;
  name: string;
  description: string;
  file_format: "xlsx" | "csv";
  source_file_name?: string | null;
  key_headers: Record<string, string>;
  columns: ExportTemplateColumn[];
}

function emptyDraft(): Draft {
  return { name: "", description: "", file_format: "xlsx", key_headers: {}, columns: [] };
}

function SourceSelect({ value, sources, onChange }: { value: string; sources: ExportSource[]; onChange: (s: string) => void }) {
  const groups = useMemo(() => {
    const m = new Map<string, ExportSource[]>();
    for (const s of sources) {
      const list = m.get(s.group) ?? [];
      list.push(s);
      m.set(s.group, list);
    }
    return Array.from(m.entries());
  }, [sources]);
  const known = sources.some((s) => s.source === value);
  return (
    <select value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">Leave blank (not filled by the PIM)</option>
      {!known && value && <option value={value}>{value}</option>}
      {groups.map(([g, list]) => (
        <optgroup key={g} label={g}>
          {list.map((s) => (
            <option key={s.source} value={s.source}>
              {s.label}
              {s.level ? ` (${s.level.replace("_", "-")})` : ""}
            </option>
          ))}
        </optgroup>
      ))}
    </select>
  );
}

function Editor({ initial, sources, onSaved, onCancel }: { initial: Draft; sources: ExportSource[]; onSaved: () => void; onCancel: () => void }) {
  // Each column keeps its suggested source chain, so picking the suggestion back restores its fallbacks after reorders.
  const [draft, setDraft] = useState<Draft>(() => ({ ...initial, columns: initial.columns.map((c) => ({ ...c, suggested: c.sources })) }));
  const toast = useToast();
  const save = useMutation({
    mutationFn: () => {
      const body = {
        name: draft.name,
        description: draft.description || null,
        file_format: draft.file_format,
        key_headers: draft.key_headers,
        source_file_name: draft.source_file_name ?? null,
        columns: draft.columns.map((c) => ({ header: c.header, group: c.group ?? "", sources: c.sources, width: c.width, required: c.required })),
      };
      return draft.id ? api.exportTemplates.update(draft.id, body) : api.exportTemplates.create(body);
    },
    onSuccess: (t) => {
      toast(`Template "${t.name}" saved`, "ok");
      onSaved();
    },
  });
  const setCol = (i: number, patch: Partial<ExportTemplateColumn>) =>
    setDraft((d) => ({ ...d, columns: d.columns.map((c, j) => (j === i ? { ...c, ...patch } : c)) }));
  const move = (i: number, dir: -1 | 1) =>
    setDraft((d) => {
      const cols = d.columns.slice();
      const j = i + dir;
      if (j < 0 || j >= cols.length) return d;
      [cols[i], cols[j]] = [cols[j], cols[i]];
      return { ...d, columns: cols };
    });
  const mapped = draft.columns.filter((c) => c.sources.length).length;
  return (
    <div className="panel">
      <div className="panel-header">
        <h3>{draft.id ? `Edit "${initial.name}"` : "New template"}</h3>
      </div>
      <div className="panel-body stack gap12">
        <div className="row" style={{ flexWrap: "wrap" }}>
          <label className="row">
            <span className="small muted">Name</span>
            <input value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} placeholder="Amazon flat file" style={{ width: 260 }} />
          </label>
          <label className="row">
            <span className="small muted">Format</span>
            <select value={draft.file_format} onChange={(e) => setDraft({ ...draft, file_format: e.target.value as "xlsx" | "csv" })}>
              <option value="xlsx">Excel (.xlsx)</option>
              <option value="csv">CSV</option>
            </select>
          </label>
          <label className="row" style={{ flex: 1 }}>
            <span className="small muted">Notes</span>
            <input value={draft.description} onChange={(e) => setDraft({ ...draft, description: e.target.value })} placeholder="Where this layout came from, who uses it" style={{ width: "100%" }} />
          </label>
        </div>
        {draft.source_file_name && <div className="faint small">Columns read from {draft.source_file_name}</div>}
        <table className="template-map">
          <thead>
            <tr>
              <th style={{ width: 28 }} />
              <th>Column in the file</th>
              <th>Filled from</th>
              <th title="A required column counts as a gap when the PIM has nothing for it">Counts as a gap</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {draft.columns.map((c, i) => (
              <tr key={i}>
                <td className="faint small">{i + 1}</td>
                <td>
                  <input value={c.header} onChange={(e) => setCol(i, { header: e.target.value })} style={{ width: 220 }} />
                  {c.group && <div className="faint small">{c.group}</div>}
                </td>
                <td>
                  <SourceSelect
                    value={c.sources[0] ?? ""}
                    sources={sources}
                    onChange={(s) => setCol(i, { sources: s ? (s === c.suggested?.[0] ? c.suggested : [s]) : [], required: !!s && c.required })}
                  />
                  {c.sources.length > 1 && <div className="faint small">then {c.sources.slice(1).join(", ")}</div>}
                </td>
                <td>
                  <input type="checkbox" checked={c.required && c.sources.length > 0} disabled={!c.sources.length} onChange={(e) => setCol(i, { required: e.target.checked })} />
                </td>
                <td className="row">
                  <button className="link small" onClick={() => move(i, -1)} disabled={i === 0} title="Move up">
                    ↑
                  </button>
                  <button className="link small" onClick={() => move(i, 1)} disabled={i === draft.columns.length - 1} title="Move down">
                    ↓
                  </button>
                  <button className="link small" onClick={() => setDraft({ ...draft, columns: draft.columns.filter((_, j) => j !== i) })}>
                    Remove
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <div className="row">
          <button
            className="small"
            onClick={() => setDraft({ ...draft, columns: [...draft.columns, { header: "", group: "", sources: [], width: 16, required: false }] })}
          >
            Add a column
          </button>
          <span className="faint small">
            {mapped} of {draft.columns.length} columns read a PIM field. Unmapped columns are exported blank and never count as gaps.
          </span>
        </div>
        {save.isError && <ErrorBox error={save.error} title="Could not save the template" />}
        <div className="row">
          <button className="primary" disabled={!draft.name.trim() || draft.columns.length === 0 || save.isPending} onClick={() => save.mutate()}>
            {save.isPending ? "Saving" : draft.id ? "Save changes" : "Save template"}
          </button>
          <button onClick={onCancel}>Cancel</button>
        </div>
      </div>
    </div>
  );
}

export function ExportTemplatesPage() {
  const qc = useQueryClient();
  const me = useMe();
  const templates = useQuery({ queryKey: ["export-templates"], queryFn: api.exportTemplates.list });
  const sources = useQuery({ queryKey: ["export-templates", "sources"], queryFn: api.exportTemplates.sources });
  const [file, setFile] = useState<File | null>(null);
  const [editing, setEditing] = useState<Draft | null>(null);
  const [retire, setRetire] = useState<ExportTemplateSpec | null>(null);
  const canExport = !!me.data?.permissions.includes("export");

  const suggest = useMutation({
    mutationFn: () => api.exportTemplates.suggest(file!),
    onSuccess: (s) => {
      setEditing({
        ...emptyDraft(),
        name: s.source_file_name.replace(/\.(xlsx|xlsm|csv|txt)$/i, "").replace(/[_-]+/g, " "),
        source_file_name: s.source_file_name,
        key_headers: s.key_headers,
        columns: s.columns,
      });
      setFile(null);
    },
  });
  const remove = useMutation({
    mutationFn: (id: string) => api.exportTemplates.remove(id),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["export-templates"] });
      setRetire(null);
    },
  });
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ["export-templates"] });
    setEditing(null);
  };

  return (
    <div className="stack gap16">
      <div className="page-header">
        <div>
          <h1>Export templates</h1>
          <div className="muted">The layouts a work list can export to. Build one from any file you are handed.</div>
        </div>
        <div className="actions">
          <Link to="/work" className="btn">
            Back to work lists
          </Link>
        </div>
      </div>

      {editing && sources.data && <Editor initial={editing} sources={sources.data} onSaved={refresh} onCancel={() => setEditing(null)} />}

      {!editing && canExport && (
        <div className="panel">
          <div className="panel-header">
            <h3>New template from a file</h3>
          </div>
          <div className="panel-body stack gap8">
            <p className="small muted">
              Upload the template a channel gave you (CSV or Excel). Its header row becomes the columns; each one is matched to a PIM
              field where the name is recognizable, and you confirm the rest.
            </p>
            <div className="row">
              <input type="file" accept=".csv,.txt,.xlsx,.xlsm" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
              <button className="primary" disabled={!file || suggest.isPending} onClick={() => suggest.mutate()}>
                {suggest.isPending ? "Reading" : "Read columns"}
              </button>
              <button className="small" onClick={() => setEditing(emptyDraft())}>
                Start empty
              </button>
            </div>
            {suggest.isError && <ErrorBox error={suggest.error} title="Could not read that file" />}
          </div>
        </div>
      )}

      <div className="panel">
        <div className="panel-body flush">
          {templates.isLoading && <Spinner label="Loading templates" />}
          {templates.isError && <ErrorBox error={templates.error} title="Could not load templates" />}
          {templates.data && templates.data.length === 0 && <Empty title="No templates" />}
          {templates.data && templates.data.length > 0 && (
            <table className="data">
              <thead>
                <tr>
                  <th>Template</th>
                  <th>Kind</th>
                  <th>Columns</th>
                  <th>Format</th>
                  <th>Saved by</th>
                  <th>Last used</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {templates.data.map((t) => (
                  <tr key={t.id}>
                    <td>
                      <strong>{t.name}</strong>
                      {t.description && <div className="faint small">{t.description}</div>}
                    </td>
                    <td>
                      <Badge color={t.kind === "saved" ? "teal" : undefined}>{KIND_LABEL[t.kind]}</Badge>
                    </td>
                    <td>{t.kind === "channel" ? <span className="faint">channel fields</span> : `${t.columns.length} (${t.columns.filter((c) => c.required).length} checked for gaps)`}</td>
                    <td>{t.kind === "channel" ? <span className="faint">by channel</span> : t.file_format}</td>
                    <td className="small">{t.created_by ?? <span className="faint">built in</span>}</td>
                    <td className="small">{t.last_used_at ? formatDate(t.last_used_at) : <span className="faint">never</span>}</td>
                    <td className="row">
                      {t.editable && canExport && (
                        <>
                          <button
                            className="link small"
                            onClick={() =>
                              setEditing({
                                id: t.id,
                                name: t.name,
                                description: t.description ?? "",
                                file_format: t.file_format,
                                source_file_name: t.source_file_name,
                                key_headers: t.key_headers,
                                columns: t.columns,
                              })
                            }
                          >
                            Edit
                          </button>
                          <button className="link small" onClick={() => setRetire(t)}>
                            Retire
                          </button>
                        </>
                      )}
                      {t.kind === "setup_file" && (
                        <Link to="/setup-file" className="link small">
                          Fill an existing setup file
                        </Link>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>
      {retire && (
        <Confirm
          title={`Retire "${retire.name}"?`}
          message="It disappears from the template picker. Exports already made with it are unchanged."
          confirmLabel="Retire"
          busy={remove.isPending}
          onCancel={() => setRetire(null)}
          onConfirm={() => remove.mutate(retire.id)}
        />
      )}
    </div>
  );
}
