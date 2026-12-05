import { useEffect, useState } from "react";
import { getToken } from "../auth";

/**
 * `<img src>` cannot send an Authorization header, so document previews are
 * fetched with the token and shown through an object URL.
 */
export function useAuthedImage(url: string | null): { src: string | null; error: string | null } {
  const [state, setState] = useState<{ src: string | null; error: string | null }>({ src: null, error: null });
  useEffect(() => {
    if (!url) return;
    const controller = new AbortController();
    let objectUrl: string | null = null;
    setState({ src: null, error: null });
    const token = getToken();
    fetch(url, { headers: token ? { Authorization: `Bearer ${token}` } : {}, signal: controller.signal })
      .then(async (r) => {
        if (!r.ok) throw new Error(`Preview unavailable (HTTP ${r.status})`);
        objectUrl = URL.createObjectURL(await r.blob());
        setState({ src: objectUrl, error: null });
      })
      .catch((e: unknown) => {
        if (!controller.signal.aborted) setState({ src: null, error: e instanceof Error ? e.message : String(e) });
      });
    return () => {
      controller.abort();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [url]);
  return state;
}
