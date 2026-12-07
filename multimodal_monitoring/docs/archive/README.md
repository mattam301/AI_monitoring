# Archived wording of D2's documents

On 2026-12-07, at the user's request, `docs/EXPERIMENTS.md` and `docs/DECISIONS_D2.md` were rewritten to be easier to
follow. The rewrite changed presentation only: no rule, threshold, prompt, number, date or decision. Before it, both files
were copied here byte for byte, because their latest wording was not yet in git.

| File | What it is | SHA-256 |
|---|---|---|
| `EXPERIMENTS_before_rewrite_2026-12-07.md` | the pre-registrations of the confirmatory test and E5–E8 (§7–§11), with every logged addition up to 2026-12-07 | `e260941b00ae62c3286b35877ca046e1cd2321d3b5f9c0953641f0276396ee24` |
| `DECISIONS_D2_before_rewrite_2026-12-07.md` | the decision log up to 2026-12-07 | `52d374200043d03bc91ee353b8a3207ccf777b679249e89bf5201d5e4ae37670` |

**Which wording counts.** Where a rewritten sentence seems to differ in meaning from the archived one, the archived
wording governs the runs it registered (E5–E8 and the confirmatory test). Report any such difference as an error in the
rewrite.

**Check a copy:** `shasum -a 256 docs/archive/*.md`.
