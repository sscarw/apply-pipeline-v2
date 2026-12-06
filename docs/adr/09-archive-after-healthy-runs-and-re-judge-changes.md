# Archive only after healthy runs; re-judge what changed

**Enacted:** 2026-12-06

**Area:** `backend`, `sources`

| Decision | Reason |
| --- | --- |
| A vacancy not seen for 30 days is archived, and only at the end of a run of its source that was not blocked, had no errors and saw something. | After a refusal or a broken page the vacancies we did not see may simply not have been read; archiving them would empty the feed whenever a site has a bad day. |
| When a vacancy's text changes, every scored match that the user has not yet acted on beyond the shortlist gets a stale score and is judged again. The system moves `judged` and `filtered_out` by the new score; a status the user chose is kept. | Users see current judgements without losing their own decisions; after "applied" a new score has no use. |
| Sources that need a request per vacancy skip pages read in the last 7 days and only mark them seen. | Happy Monday's run went from 148 s to 16 s; a change on a skipped page shows up within a week. |
