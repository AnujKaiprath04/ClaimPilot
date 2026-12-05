import { useMemo, useState } from "react";
import type { Schemas } from "../api/client";
import { useAuthedImage } from "../hooks/useAuthedImage";
import { documentTypeLabel, fieldLabel, formatPct } from "../lib/format";
import { ErrorBox, Loading } from "./Common";

const LOW_CONFIDENCE = 0.8;

/**
 * The claim's documents with every extracted field drawn as a box on the
 * page. Boxes are normalised to [0, 1], so they are placed in percentages
 * and stay aligned at any width. Clicking a box or a table row links the two.
 */
export function DocumentViewer({
  claimNumber,
  documents,
  fields,
}: {
  claimNumber: string;
  documents: Schemas["DocumentOut"][];
  fields: Schemas["FieldOut"][];
}) {
  const [docId, setDocId] = useState(documents[0]?.id ?? null);
  const [page, setPage] = useState(0);
  const [active, setActive] = useState<string | null>(null);
  const doc = documents.find((d) => d.id === docId) ?? documents[0];

  const docFields = useMemo(() => fields.filter((f) => f.document_id === doc?.id), [fields, doc]);
  const boxes = docFields.filter((f) => f.bbox && f.bbox.page === page);
  const url = doc
    ? `/api/claims/${encodeURIComponent(claimNumber)}/documents/${doc.id}/preview?page=${page}`
    : null;
  const { src, error } = useAuthedImage(url);

  if (!doc) return <p className="muted">No documents.</p>;

  const select = (f: Schemas["FieldOut"]) => {
    setActive(f.path);
    if (f.bbox && f.bbox.page !== page) setPage(f.bbox.page);
  };

  return (
    <div>
      <div className="tabs" role="tablist">
        {documents.map((d) => (
          <button
            key={d.id}
            role="tab"
            aria-selected={d.id === doc.id}
            className={d.id === doc.id ? "on" : ""}
            onClick={() => {
              setDocId(d.id);
              setPage(0);
              setActive(null);
            }}
          >
            {d.document_type ? documentTypeLabel[d.document_type] : d.file_name}
          </button>
        ))}
      </div>
      {doc.page_count > 1 ? (
        <div className="row small" style={{ marginBottom: 8 }}>
          <button disabled={page === 0} onClick={() => setPage(page - 1)}>‹ Prev</button>
          <span>Page {page + 1} of {doc.page_count}</span>
          <button disabled={page >= doc.page_count - 1} onClick={() => setPage(page + 1)}>Next ›</button>
        </div>
      ) : null}
      <div className="viewer">
        {error ? <ErrorBox error={error} /> : null}
        {!src && !error ? <div style={{ padding: 20 }}><Loading label="Rendering page…" /></div> : null}
        {src ? <img src={src} alt={`${doc.file_name}, page ${page + 1}`} /> : null}
        {src
          ? boxes.map((f) => {
              const b = f.bbox!;
              const cls = ["bbox", f.confidence < LOW_CONFIDENCE ? "low" : "", active === f.path ? "active" : ""].join(" ");
              return (
                <button
                  key={f.path}
                  className={cls}
                  aria-label={`${fieldLabel(f.path)}: ${f.value}`}
                  title={`${fieldLabel(f.path)}: ${f.value} (${formatPct(f.confidence)})`}
                  onClick={() => setActive(f.path)}
                  style={{
                    left: `${b.x0 * 100}%`,
                    top: `${b.y0 * 100}%`,
                    width: `${(b.x1 - b.x0) * 100}%`,
                    height: `${(b.y1 - b.y0) * 100}%`,
                  }}
                />
              );
            })
          : null}
      </div>
      <div className="legend">
        <span><span className="swatch" style={{ background: "var(--accent)" }} />Extracted field</span>
        <span><span className="swatch" style={{ background: "var(--serious)" }} />Confidence under {formatPct(LOW_CONFIDENCE)}</span>
      </div>
      <div className="fields-table" style={{ marginTop: 10 }}>
        <table>
          <thead>
            <tr><th>Field</th><th>Value</th><th className="num">Confidence</th></tr>
          </thead>
          <tbody>
            {docFields.map((f) => (
              <tr
                key={f.path}
                className={`clickable ${active === f.path ? "active" : ""}`}
                onClick={() => select(f)}
              >
                <td>{fieldLabel(f.path)}</td>
                <td>
                  {f.corrected_value ? <><s className="muted">{f.value}</s> {f.corrected_value}</> : f.value}
                </td>
                <td className="num" style={{ color: f.confidence < LOW_CONFIDENCE ? "var(--ink)" : undefined }}>
                  {f.confidence < LOW_CONFIDENCE ? "⚠ " : ""}{formatPct(f.confidence)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {docFields.length === 0 ? <p className="muted small">No fields were extracted from this document.</p> : null}
      </div>
    </div>
  );
}
