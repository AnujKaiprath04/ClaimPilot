import { useQueryClient } from "@tanstack/react-query";
import { useState, type DragEvent, type FormEvent } from "react";
import { useNavigate } from "react-router";
import { PageHead } from "../../components/Common";
import { errorMessage, useApi } from "../../auth";

const ACCEPT = ".pdf,.png,.jpg,.jpeg";
const MAX_FILES = 5;
const MAX_MB = 10;

export interface ClaimDraft {
  policyNumber: string;
  memberId: string;
  files: File[];
}

/** Client-side checks; the API re-checks everything (type by magic bytes, size, count). */
export function validateDraft(d: ClaimDraft): Partial<Record<keyof ClaimDraft, string>> {
  const errors: Partial<Record<keyof ClaimDraft, string>> = {};
  if (!d.policyNumber.trim()) errors.policyNumber = "Enter the policy number from your policy schedule.";
  if (!d.memberId.trim()) errors.memberId = "Enter the member ID printed on your health card.";
  if (d.files.length === 0) errors.files = "Attach the claim form, the hospital bill and the discharge summary.";
  else if (d.files.length > MAX_FILES) errors.files = `Attach at most ${MAX_FILES} files.`;
  else {
    const bad = d.files.find((f) => !/\.(pdf|png|jpe?g)$/i.test(f.name));
    const big = d.files.find((f) => f.size > MAX_MB * 1024 * 1024);
    if (bad) errors.files = `${bad.name}: only PDF, PNG or JPEG files are accepted.`;
    else if (big) errors.files = `${big.name} is larger than ${MAX_MB} MB.`;
  }
  return errors;
}

export function NewClaim() {
  const api = useApi();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [draft, setDraft] = useState<ClaimDraft>({ policyNumber: "", memberId: "", files: [] });
  const [errors, setErrors] = useState<ReturnType<typeof validateDraft>>({});
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [over, setOver] = useState(false);

  const addFiles = (list: FileList | null) => {
    if (!list) return;
    const incoming = Array.from(list);
    setDraft((d) => ({ ...d, files: [...d.files.filter((f) => !incoming.some((n) => n.name === f.name)), ...incoming] }));
  };

  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setOver(false);
    addFiles(e.dataTransfer.files);
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const found = validateDraft(draft);
    setErrors(found);
    if (Object.keys(found).length > 0) return;
    setBusy(true);
    setSubmitError(null);
    const { data, error } = await api.client.POST("/api/claims", {
      body: { policy_number: draft.policyNumber.trim(), member_id: draft.memberId.trim(), files: [] },
      bodySerializer: () => {
        const form = new FormData();
        form.append("policy_number", draft.policyNumber.trim());
        form.append("member_id", draft.memberId.trim());
        for (const f of draft.files) form.append("files", f, f.name);
        return form;
      },
    });
    setBusy(false);
    if (!data) {
      setSubmitError(errorMessage(error, "The claim could not be submitted."));
      return;
    }
    void queryClient.invalidateQueries({ queryKey: ["my-claims"] });
    navigate(`/my/claims/${data.claim_number}`, { state: { justSubmitted: true } });
  };

  return (
    <>
      <PageHead title="New claim" sub="Upload your documents. We check them against your policy and keep you posted." />
      <form className="card" style={{ maxWidth: 640 }} onSubmit={submit} noValidate>
        <div className="grid-2">
          <div className="field">
            <label htmlFor="policy">Policy number</label>
            <input id="policy" value={draft.policyNumber} placeholder="e.g. HLT-2026-000123"
                   onChange={(e) => setDraft({ ...draft, policyNumber: e.target.value })} aria-invalid={!!errors.policyNumber} />
            {errors.policyNumber ? <div className="field-error">{errors.policyNumber}</div> : null}
          </div>
          <div className="field">
            <label htmlFor="member">Member ID</label>
            <input id="member" value={draft.memberId}
                   onChange={(e) => setDraft({ ...draft, memberId: e.target.value })} aria-invalid={!!errors.memberId} />
            {errors.memberId ? <div className="field-error">{errors.memberId}</div> : null}
          </div>
        </div>
        <div className="field">
          <label htmlFor="files">Documents</label>
          <div
            className={`dropzone${over ? " over" : ""}`}
            onDragOver={(e) => { e.preventDefault(); setOver(true); }}
            onDragLeave={() => setOver(false)}
            onDrop={onDrop}
          >
            <p>Drop the claim form, hospital bill and discharge summary here, or</p>
            <input id="files" type="file" multiple accept={ACCEPT} onChange={(e) => addFiles(e.target.files)} style={{ maxWidth: 320 }} />
            <p className="muted small" style={{ marginTop: 8 }}>PDF, PNG or JPEG · up to {MAX_FILES} files · {MAX_MB} MB each</p>
          </div>
          {draft.files.length > 0 ? (
            <ul className="small" style={{ paddingLeft: 18 }}>
              {draft.files.map((f) => (
                <li key={f.name}>
                  {f.name} <span className="muted">({Math.ceil(f.size / 1024)} KB)</span>{" "}
                  <button type="button" style={{ padding: "0 6px" }} aria-label={`Remove ${f.name}`}
                          onClick={() => setDraft({ ...draft, files: draft.files.filter((x) => x !== f) })}>✕</button>
                </li>
              ))}
            </ul>
          ) : null}
          {errors.files ? <div className="field-error">{errors.files}</div> : null}
        </div>
        {submitError ? <div className="alert error" role="alert" style={{ marginBottom: 12 }}>{submitError}</div> : null}
        <button className="primary" type="submit" disabled={busy}>{busy ? "Uploading…" : "Submit claim"}</button>
      </form>
    </>
  );
}
