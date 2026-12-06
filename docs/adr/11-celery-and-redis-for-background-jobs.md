# Celery and Redis for background jobs

**Enacted:** 2026-12-06

**Area:** `backend`, `infra`

| Decision | Reason |
| --- | --- |
| Scheduled collection and judging run as Celery tasks with Redis as the broker and Celery beat as the scheduler. | Celery is what Python vacancies ask for, and Redis is already in the stack. The owner chose it over procrastinate (a PostgreSQL queue that fits async code and transactional enqueueing better) knowing that trade-off. |
| Each worker process owns one event loop and one database engine; tasks are enqueued only after the transaction they depend on commits; per-source and per-user locks in Redis keep two runs from overlapping. | These close the known weak spots of Celery with async code: loops and pools shared across tasks, tasks that run before their data exists, and duplicate paid work. |
