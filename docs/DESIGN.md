# Design

The single source of truth for the web UI. Every UI change follows this file; every
design decision made in review is recorded here (see the decision log at the end).
Values marked **TBD** are decided in the design brief at the start of block 10.

## Product in one paragraph

Job seekers of any profession get a daily list of vacancies from Ukrainian and remote
job boards, scored 0–100 against their own criteria. The score is computed by code from
per-criterion verdicts (met / not met / unknown), each backed by a quote from the
vacancy. The UI must make three things obvious at a glance: *how good the match is*,
*why* (the criteria and quotes), and *what to do next* (open, shortlist, dismiss,
applied).

## Stack and constraints

- React 19 + TypeScript (strict) + Vite, in `frontend/`. FastAPI serves the built app
  and the JSON API under `/api` from one origin, so there is no CORS.
- All colors, fonts, spacing and radii come from `tokens.css` (CSS custom properties).
  Components never hard-code a color or a pixel size that a token covers.
- Two languages: Ukrainian and English. No text is hard-coded in components; every
  string goes through translations. Ukrainian words are ~20–30% longer: layouts must
  not break on them.
- Light and dark themes, following the system setting, with a manual switch.
- Mobile first: every screen works at 375 px wide; desktop from 1024 px.
- Accessibility: WCAG 2.2 AA. Text contrast ≥ 4.5:1 (≥ 3:1 for large text and UI
  parts), visible keyboard focus, every control reachable by keyboard, form fields
  have labels, status is never shown by color alone (icon or text too).

## Source attribution (required, not a style choice)

- Every vacancy card shows its source name and links to the original page.
- Remote OK: the link to the Remote OK page is a normal followed link (no `nofollow`)
  and the text names "Remote OK"; their logo is not used.
- State Employment Service (data.gov.ua, CC BY): name the source on the card; the
  "company" shown is the employment centre, labelled as such, because the dataset
  does not publish the employer.

## Design session (block 10, before any UI code)

The whole design is agreed in one sitting at the start of block 10, so the UI is built
once in full and later only scaled and adjusted.

1. User journey: every step a client takes, from the landing page and sign-up through
   the questionnaire, CV upload, the first feed, a vacancy's detail, adding a vacancy
   by link or text, e-mails, to coming back the next day. Where we lead the client and
   what they see at each step (empty states, errors, "a site refused the link").
2. Window system: the screens, navigation between them, modals vs. pages, what lives
   in settings.
3. Subscription and limits: plans, what is free, what a limit looks like when hit,
   where the upgrade prompt appears (shape only; payments come later).
4. A first sketch of every screen (layout, hierarchy, flow) is drawn up for review.
5. The owner edits: colors, fonts, placement, the logic of leading the client. Every
   decision goes into the decision log below and into `tokens.css`.

## Visual direction — TBD

- Mood / references: TBD (3–5 sites the owner likes).
- Typeface: TBD (must cover Cyrillic, incl. ї, є, ґ).
- Density: TBD (compact list vs. roomy cards).

## Tokens — provisional

Working values live in `src/apply_pipeline/entrypoints/web/static/css/tokens.css`.
They are neutral placeholders until the brief; replace values, keep names.

| Group | Tokens |
|---|---|
| Surfaces | `--color-bg`, `--color-surface`, `--color-surface-raised`, `--color-border` |
| Text | `--color-text`, `--color-text-muted`, `--color-text-inverse` |
| Brand | `--color-accent`, `--color-accent-hover`, `--color-on-accent` |
| Status | `--color-success`, `--color-warning`, `--color-danger`, `--color-info` |
| Score | `--color-score-high`, `--color-score-mid`, `--color-score-low` |
| Type | `--font-sans`, `--font-mono`, `--text-xs` … `--text-2xl` |
| Space | `--space-1` … `--space-8` (4 px scale) |
| Shape | `--radius-sm`, `--radius-md`, `--radius-lg`, `--shadow-sm`, `--shadow-md` |

## Screens (blocks 10–20)

| Screen | Block | Must show |
|---|---|---|
| Sign in / invite | 10 | — |
| Vacancy feed | 10 | score, title, company, location, salary, source, age, status actions |
| Vacancy detail | 10 | full text, every criterion with verdict + quote, "vacancy changed" badge |
| Questionnaire + criteria | 11 | priorities: must / important / plus / exclude / don't care |
| CV upload + confirm | 12 | extracted profile with quotes, edit before confirm |
| Similar vacancies | 13 | — |
| Add vacancy (link or text) | 10 | link first; text form when a site refuses |
| E-mail digest | 14 | same card language as the feed |
| Landing | 20 | — |

## Component rules

- **Score**: number 0–100 plus a word (e.g. "strong match"), never color alone.
  Thresholds: TBD.
- **Criterion verdict**: met / not met / unknown, each with its own icon and label;
  the quote is shown on demand (collapsed by default) — TBD.
- **Blocked match** (a must not met or an exclude met): TBD whether hidden or shown
  greyed out with the reason.
- **Empty, loading and error states** exist for every list and form.

## Copy

- Tone: TBD (plain, friendly, no hype).
- Numbers and dates are formatted per language (Ukrainian: `25 000 грн`, `5 грудня`).

## Decision log

Newest first. One line per decision: date — decision — why.

- 2026-12-06 — UI is React 19 + TypeScript + Vite, served by FastAPI from one origin
  (replaces Jinja + HTMX) — the owner writes TypeScript every day at work, the same
  setup runs in production there, and an API-first backend also serves the MCP server.
  Tokens stay CSS custom properties. ADR 12.
- 2026-12-05 — (superseded 2026-12-06) UI is server-rendered Jinja + HTMX with CSS tokens — one Python stack,
  no frontend build; tokens keep restyling to one file.
