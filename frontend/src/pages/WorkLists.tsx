// Simplified workflow (2026-12-10), stage 1: start a work list from a file of style numbers, style-colors, SKUs or
// UPCs the ERP already knows (or paste them), and pick up lists already started.

import { useState, type DragEvent } from "react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api/client";
import { useMe } from "../api/hooks";
import type { WorkList } from "../api/types";
import { ColumnMapping } from "../components/ColumnMapping";
import { Confirm, Empty, ErrorBox, Spinner, useToast } from "../components/Common";
import { formatDate } from "../lib/format";

export function WorkListsPage() {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const toast = useToast();
  const me = useMe();
  const lists = useQuery({ queryKey: ["worklists"], queryFn: () => api.worklists.list(false) });

  const [file, setFile] = useState<File | null>(null);
  const [text, setText] = useState("");
  const [name, setName] = useState("");
  const [drag, setDrag] = useState(false);
  const [approveAll, setApproveAll] = useState(false);
  const [toDelete, setToDelete] = useState<WorkList | null>(null);
  // the person's own picks in the mapping step: file column -> PIM field, "" to leave a column out
  const [columnMap, setColumnMap] = useState<Record<string, string>>({});

  const preview = useQuery({
    queryKey: ["worklist-preview", file?.name, file?.size, file?.lastModified, columnMap],
    queryFn: () => api.worklists.preview(file as File, columnMap),
    enabled: !!file,
    placeholderData: keepPreviousData,
    retry: false,
    staleTime: Infinity,
  });

  const create = useMutation({
    mutationFn: () => api.worklists.create({ file, text: file ? undefined : text, name, approveAll: !!file && approveAll, columnMap }),
    onSuccess: (wl) => {
      void qc.invalidateQueries({ queryKey: ["worklists"] });
      toast(`${wl.matched} style-color${wl.matched === 1 ? "" : "s"} matched`, wl.matched ? "ok" : "warn");
      navigate(`/work/${encodeURIComponent(wl.id)}`);
    },
  });
  const remove = useMutation({
    mutationFn: (id: string) => api.worklists.remove(id),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["worklists"] });
      setToDelete(null);
    },
  });

  const onDrop = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setDrag(false);
    const f = e.dataTransfer.files?.[0];
    if (f) chooseFile(f);
  };
  const needsConfirmation = !!preview.data?.needs_confirmation;
  const canStart = file ? !!preview.data && !preview.isFetching && (!needsConfirmation || approveAll) : text.trim().length > 0;
  const chooseFile = (f: File | null) => {
    setFile(f);
    setApproveAll(false);
    setColumnMap({});
  };
  const pickField = (header: string, code: string) => {
    setColumnMap((m) => ({ ...m, [header]: code }));
    setApproveAll(false);
  };

  return (
    <div className="stack gap16">
      <div className="page-header">
        <div>
          <h1>Work a list</h1>
          <div className="muted">Upload the styles you are working on, see what the PIM already has, fill the gaps, and export.</div>
        </div>
      </div>

      <div className="two-col">
        <div className="panel">
          <div className="panel-header">
            <h3>Start from a file</h3>
          </div>
          <div className="panel-body stack gap12">
            <p className="small muted">
              A CSV or Excel file with a Style #, Style-Color, SKU or UPC column. The PIM matches every other column to a PIM field
              and shows you the match before anything loads, so you can confirm it or pick another field. Loaded values land as
              approved, so the file is the place to get them right. Edits made later in the grid go through the usual approval step.
            </p>
            <div
              className={`dropzone${drag ? " active" : ""}`}
              onDragOver={(e) => {
                e.preventDefault();
                setDrag(true);
              }}
              onDragLeave={() => setDrag(false)}
              onDrop={onDrop}
            >
              {file ? (
                <div>
                  <strong>{file.name}</strong>{" "}
                  <button className="link small" onClick={() => chooseFile(null)}>
                    remove
                  </button>
                </div>
              ) : (
                <div>
                  Drop a file here, or <input type="file" accept=".csv,.txt,.xlsx,.xlsm" onChange={(e) => chooseFile(e.target.files?.[0] ?? null)} />
                </div>
              )}
            </div>
          </div>
        </div>
        <div className="panel">
          <div className="panel-header">
            <h3>Or paste a list</h3>
          </div>
          <div className="panel-body stack gap12">
            <p className="small muted">
              One identifier per line: a style number brings every color, 6000150-MBU one color, a SKU or UPC rolls up to its style-color.
            </p>
            <textarea
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder={"6000150\n6131286-KLP\n840000000011"}
              style={{ width: "100%", minHeight: 120 }}
              disabled={!!file}
            />
          </div>
        </div>
      </div>

      {file && (
        <div className="panel">
          <div className="panel-header">
            <h3>Check the columns of {file.name}</h3>
          </div>
          <div className="panel-body stack gap12">
            {preview.isLoading && <Spinner label="Reading the file and matching its columns" />}
            {preview.isError && <ErrorBox error={preview.error} title="Could not read the file" />}
            {preview.data && (
              <ColumnMapping preview={preview.data} columnMap={columnMap} onChange={pickField} busy={preview.isFetching} />
            )}
            {needsConfirmation && (
              <label className="small" style={{ display: "flex", flexWrap: "nowrap", alignItems: "flex-start", gap: 8, cursor: "pointer" }}>
                <input type="checkbox" checked={approveAll} onChange={(e) => setApproveAll(e.target.checked)} style={{ marginTop: 3 }} />
                <span>
                  I confirm that every value in <strong>{file.name}</strong> is approved. Each column marked to load is loaded as approved
                  data and replaces what the PIM holds for those style-colors, with no approval step. Rejected values are left out. The
                  upload is recorded as a change set that an admin can roll back.
                </span>
              </label>
            )}
          </div>
        </div>
      )}

      <div className="panel">
        <div className="panel-body row" style={{ justifyContent: "space-between" }}>
          <label className="row">
            <span className="small muted">List name</span>
            <input value={name} onChange={(e) => setName(e.target.value)} placeholder={file?.name ?? "Resort 2027 drop 2"} style={{ width: 280 }} />
          </label>
          <div className="row">
            {create.isError && <ErrorBox error={create.error} title="Could not start the list" />}
            <button className="primary" disabled={!canStart || create.isPending} onClick={() => create.mutate()}>
              {create.isPending ? "Matching against the PIM" : "Match and open"}
            </button>
          </div>
        </div>
      </div>

      <div className="panel">
        <div className="panel-header">
          <h3>Lists already started</h3>
        </div>
        <div className="panel-body flush">
          {lists.isLoading && <Spinner label="Loading lists" />}
          {lists.isError && <ErrorBox error={lists.error} title="Could not load work lists" />}
          {lists.data && lists.data.length === 0 && <Empty title="No lists yet">Start one above.</Empty>}
          {lists.data && lists.data.length > 0 && (
            <table className="data">
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Style-colors</th>
                  <th>Not found</th>
                  <th>Values loaded</th>
                  <th>Last export</th>
                  <th>By</th>
                  <th>Updated</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {lists.data.map((wl) => (
                  <tr key={wl.id}>
                    <td>
                      <Link to={`/work/${encodeURIComponent(wl.id)}`}>{wl.name}</Link>
                      {wl.source_file_name && <div className="faint small">{wl.source_file_name}</div>}
                    </td>
                    <td>{wl.matched}</td>
                    <td>{wl.unmatched.length ? <span className="badge amber">{wl.unmatched.length}</span> : <span className="faint">0</span>}</td>
                    <td>{wl.values_written}</td>
                    <td>{wl.last_exported_at ? formatDate(wl.last_exported_at) : <span className="faint">never</span>}</td>
                    <td className="small">{wl.created_by}</td>
                    <td className="small">{formatDate(wl.updated_at)}</td>
                    <td>
                      {(wl.created_by === me.data?.email || me.data?.permissions.includes("admin_metadata")) && (
                        <button className="link small" onClick={() => setToDelete(wl)}>
                          Delete
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>
      {toDelete && (
        <Confirm
          title={`Delete the list "${toDelete.name}"?`}
          onCancel={() => setToDelete(null)}
          onConfirm={() => remove.mutate(toDelete.id)}
          confirmLabel="Delete list"
          busy={remove.isPending}
          message="The list itself goes away. Every value it loaded into the PIM stays."
        />
      )}
    </div>
  );
}
