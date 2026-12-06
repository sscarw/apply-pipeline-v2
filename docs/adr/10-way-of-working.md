# Way of working: documents in the repository, one block at a time

**Enacted:** 2026-12-06

**Area:** `process`

| Decision | Reason |
| --- | --- |
| SPEC.md (the system as it is), PLAN.md (blocks, status, known issues), docs/adr/ (decisions), docs/measurements.md (numbers) and CHANGELOG.md live in the repository and change with the code. | Until now the plan, the decisions and the measurements lived only in notes outside the repository. Anyone opening the repository, including the owner months later, could not tell what the system does or why. Taken from the projects the owner works on. |
| One block at a time: planned with acceptance criteria before code, built, checked by running the real thing with an honest "not tested" list, verified by the owner. | "The code exists and the tests pass" is not the same as "it works"; the difference shows up only when someone runs it. |
| No feature branches: every block is committed to `main`, protected by CI and by the owner's verification. | One developer; branches and pull requests would add ceremony with no second reviewer to use them. |
