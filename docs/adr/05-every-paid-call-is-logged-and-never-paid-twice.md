# Every paid call is logged and never paid for twice

**Enacted:** 2026-09-27

**Area:** `llm`, `backend`

| Decision | Reason |
| --- | --- |
| Every judge call is stored with the model, tokens, cache reads and cost, whatever its outcome. | The bill must be explainable per user and per vacancy, and budgets need the spend. |
| The key of a call is (match, profile version, prompt version, vacancy hash). A success or an invalid answer under the same key is not paid for again; a refused or unavailable call cost nothing and is retried. | Crashes, retries and overlapping runs must not multiply the cost. Any real change (profile, prompt, vacancy text) makes a new key and is judged again. |
| The database enforces one success per key (a partial unique index). | Two runs racing each other cannot both store a success. |
