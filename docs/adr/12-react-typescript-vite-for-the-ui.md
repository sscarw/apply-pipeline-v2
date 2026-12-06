# React, TypeScript and Vite for the UI

**Enacted:** 2026-12-06

**Area:** `frontend`, `backend`

| Decision | Reason |
| --- | --- |
| The UI is a React 19 + TypeScript (strict) + Vite app in `frontend/`. FastAPI serves its built files and the JSON API under `/api` from one origin. This replaces server-rendered Jinja + HTMX. | The owner writes TypeScript every day at work, where the same setup runs in production; it is what frontend job ads ask for. One origin means no CORS and cookies that just work. |
| The backend is API-first: every screen reads and writes through `/api`. | The same API serves the UI, the MCP server (block 17) and tests, so there is one way in. |
| Design tokens stay CSS custom properties in `tokens.css`, imported by the app. | Restyling stays one file, whatever renders the markup. |
