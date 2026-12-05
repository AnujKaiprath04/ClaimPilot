# Frontend

React 19 + TypeScript + Vite web app for ClaimPilot.

```bash
npm install          # or `make web-install` from the repo root
npm run dev          # http://localhost:5173; /api is proxied to http://localhost:8000
npm test             # vitest component tests
npm run typecheck
npm run build        # production bundle in dist/
```

Run the API first: `make api` (needs LLM keys in your local `.env`) or `make demo` (no keys).

| Folder | What |
|---|---|
| `src/api` | Typed client; `schema.d.ts` is generated from `openapi.json` (`make client`) |
| `src/pages/claimant` | My claims, new claim, claim status with live progress |
| `src/pages/reviewer` | Review queue, workbench, review form |
| `src/pages/ops` | Dashboard, all claims, eval center, audit explorer |
| `src/components` | Document viewer with field boxes, badges, bars, step timeline |
