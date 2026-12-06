# Criteria answered by the model, scored by code

**Enacted:** 2026-09-26

**Area:** `llm`, `backend`

| Decision | Reason |
| --- | --- |
| A user's wishes are criteria with a priority: must, important, nice, exclude, ignore. The model only answers met / not met / unknown for each, with a quote from the vacancy for met and not met. | The model does what it is good at, reading text; the arithmetic and the rules stay in code where they are tested and do not drift between runs. A quote makes every answer checkable. |
| A quote that is not in the text the model saw is discarded and the criterion counts as unknown. | A made-up quote is worse than no answer: it looks like evidence. |
| Weights must 3, important 2, nice 1; unknown earns half; must not met or exclude met blocks the match. | Silence in a vacancy should neither reward nor sink it, while a stated deal-breaker always wins. |
