# A shared vacancy catalogue and a match per user

**Enacted:** 2026-09-26

**Area:** `backend`

| Decision | Reason |
| --- | --- |
| A vacancy is stored once for everyone and has no status; what a user thinks of it lives in a match (user × vacancy) with its own status, history and score. | The project became a service for many people with any profession. Collecting a vacancy once and judging it per user keeps sources polite and storage small. |
| A profile is never edited in place: a change makes a new version, and a score records the version it was made for. | A score can always be explained by the exact criteria it was made against, and a new version is a reason to judge again. |
