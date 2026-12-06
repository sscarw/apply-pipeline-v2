# LangGraph for the judge's steps, Pydantic AI for the model call

**Enacted:** 2026-09-17

**Area:** `llm`

| Decision | Reason |
| --- | --- |
| The judge is a LangGraph graph (`prepare → call_model → finalize / fail_open`); inside the node the call is a Pydantic AI agent with typed output. | LangGraph gives explicit steps and branches that can grow (tools, a second pass). Pydantic AI gives a validated Pydantic result, an automatic retry on invalid output, a fallback chain across providers and token usage, without writing them by hand. |
| A failed call becomes a verdict with a failure reason, never an exception that escapes the graph. | The service decides what a failure means for money and for the match; the graph only reports it. |
