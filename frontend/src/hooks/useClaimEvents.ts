import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import type { ClaimEvent, Schemas } from "../api/client";
import { useApi } from "../auth";

export interface ClaimProgress {
  steps: Schemas["StepOut"][];
  status: Schemas["ClaimStatus"] | null;
  done: boolean;
  error: string | null;
}

/**
 * Follow a claim's live progress over server-sent events. When the stream
 * ends, cached claim queries are refreshed so the page shows the outcome.
 */
export function useClaimEvents(claimNumber: string | null, enabled = true): ClaimProgress {
  const api = useApi();
  const queryClient = useQueryClient();
  const [progress, setProgress] = useState<ClaimProgress>({ steps: [], status: null, done: false, error: null });

  useEffect(() => {
    if (!claimNumber || !enabled) return;
    const controller = new AbortController();
    setProgress({ steps: [], status: null, done: false, error: null });
    const onEvent = (event: ClaimEvent) => {
      setProgress((p) => ({
        steps: event.step && !p.steps.some((s) => s.id === event.step?.id) ? [...p.steps, event.step] : p.steps,
        status: event.status,
        done: event.final,
        error: event.error ?? p.error,
      }));
    };
    api
      .streamClaimEvents(claimNumber, onEvent, controller.signal)
      .then(() => {
        setProgress((p) => ({ ...p, done: true }));
        void queryClient.invalidateQueries({ queryKey: ["claim", claimNumber] });
        void queryClient.invalidateQueries({ queryKey: ["my-claims"] });
      })
      .catch((e: unknown) => {
        if (controller.signal.aborted) return;
        setProgress((p) => ({ ...p, done: true, error: e instanceof Error ? e.message : String(e) }));
      });
    return () => controller.abort();
  }, [api, claimNumber, enabled, queryClient]);

  return progress;
}
