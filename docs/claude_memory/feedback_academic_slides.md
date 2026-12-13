---
name: academic-slides-no-big-numbers
description: "Weekly sync decks must look academic: no big-number stat callouts; numbers go in tables, plots or inline text"
metadata:
  node_type: memory
  type: feedback
  originSessionId: adb7524c-4018-437d-b0e9-489a096d8769
  modified: 2026-12-07T11:34:17.618Z
---

Don't use big-number callouts in the weekly sync decks (a 36–44pt figure with a caption under it). On 2026-12-01 the user said they look like a marketing slide, not an academic sync-up.

Instead, put results in:
- small tables (methods × metrics, with CIs where we have them);
- the plots we already make;
- inline numbers in sentences.

Sentence titles that state the claim are fine. Keep numbers exact and give their source on the slide.

**Why:** The audience is the supervisors, at an academic meeting. Stat callouts read as promotion and hide the comparison, such as the baselines and the CIs.

**How to apply:**
- When building or editing any deck slide, prefer a comparison table to a row of hero numbers.
- Reading or paper slides get a compact results table, e.g. TRACE's recall, precision, F1 and manipulation catches against MRT sequential and the whole-run monitor.


**Decks that introduce a direction (user, 2026-12-07):**
- Leave failed settings off the slides and put a one-line insight from each in the speaker notes. Focus on what holds.
- Follow the story and register of `reference_papers/Literature_review_(AI_monitoring_-_lightweight_model).pdf`:
  executive summary, vulnerability, mechanism, mitigation with a formal rule, results tables, a named exception or
  residual, positioning, then a roadmap. Each proposal gives its question, design, controls and closest prior work,
  with no cost talk.
- Match the Week 5 look: navy title slide, cream content slides, orange uppercase kicker, Georgia titles, Arial body.
- **Tooling on the Mac** (no node, no LibreOffice):
  - Build with python-pptx (`python3.11`). Add the `<p:notesMasterIdLst>` that python-pptx omits, or macOS Quick Look
    refuses the file.
  - QA by rendering each slide from a one-slide copy (`qlmanage -p -o`), converting the PDF attachments with
    `pdftocairo -transp`, and screenshotting with Playwright from `multimodal_monitoring/.venv`. Rendering a whole
    deck at once mixes up shapes between slides.
  - Draw charts as matplotlib images, because Quick Look simplifies native charts.
