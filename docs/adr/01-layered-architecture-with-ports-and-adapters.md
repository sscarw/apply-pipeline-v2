# Layered architecture with ports and adapters

**Enacted:** 2026-09-15

**Area:** `backend`

| Decision | Reason |
| --- | --- |
| Code is split into `domain`, `adapters`, `services` and `entrypoints`; a layer imports only the layers below it, and import-linter fails CI otherwise. | The rules (scoring, statuses, filters) stay testable without a database, a network or a model, and a dependency in the wrong direction is caught by a machine, not in review. |
| The domain declares ports (protocols); adapters implement them; `bootstrap.py` is the only place that wires concrete classes together. | Services run in tests against fakes in memory, so 900+ tests take seconds, and swapping a model, a database or a site touches one adapter. |
| Repositories never commit; a unit of work owns the transaction. | One place decides what is atomic, and a service can keep a transaction closed while it waits on the network. |
