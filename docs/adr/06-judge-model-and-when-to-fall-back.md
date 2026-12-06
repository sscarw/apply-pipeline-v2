# Judge model, and when to fall back to another

**Enacted:** 2026-12-05

**Area:** `llm`

| Decision | Reason |
| --- | --- |
| The judge runs on `gpt-6-luna` with reasoning effort `none`, falling back to `gpt-5.6-luna`, then to Claude Haiku when its key is set. | In the comparison on 30 labelled vacancies `gpt-6-luna` kept every vacancy the owner would apply to (7 of 7) at a fifth of the cost of `gpt-4.1-mini` (docs/measurements.md). A second provider covers a full OpenAI outage. |
| Fall back only on 429, 5xx and connection errors. Any other 4xx is recorded as `rejected` and stops the run. | A 4xx means our request or configuration is wrong. Falling back would hide that bug behind a more expensive model, which is what happened before this rule. |
