# Quick filters in code before the judge

**Enacted:** 2026-12-05

**Area:** `backend`, `llm`

| Decision | Reason |
| --- | --- |
| Region, office city, salary and seniority are checked by code before a vacancy reaches the model; a vacancy that fails is filtered out with the filter named as the reason, with no model call and no decision row. | Most of Remote OK's vacancies are limited to the US and similar (99 → 13 on 2026-12-05). Paying a model to read them is waste, and these facts are plain enough for code. |
| A filter only fires on what the vacancy states; a vacancy that says nothing passes to the judge. | A missing fact is not a reason to drop a vacancy. |
