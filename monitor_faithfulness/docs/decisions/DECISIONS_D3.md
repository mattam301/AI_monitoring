# Decisions: Direction 3, white-box and self-reflective monitoring

Shared log between the user and Claude Code for `../D3_WHITEBOX.md`. Newest entries first.

## Settings (the user edits these)

| Setting | Value | Set by | Date |
|---|---|---|---|
| API budget, Phase 1 (USD) | not approved | | |
| GPU server and hours | to decide | | |
| Open models | to decide; candidates Llama-3.3-70B, Qwen3, `gpt-oss-120b` | | |

## Decision log

Format: `YYYY-MM-DD · who · decision · why · alternatives considered`

- 2026-11-18 · Claude Code · Framed the direction as three architectures (probe the agent; small fine-tuned monitor; self-reflection), with "interrogate, then distill" (W1) first · supervisors' suggestion; elicitation works on closed flagships; a 2026-11-18 search found no prior work distilling self-reports into cheap monitors · probes first (W2), which only works on open agents.
- 2026-11-18 · user · After review with the supervisors: Direction 3 is the third priority: white-box monitoring, including techniques that make a flagship model reflect on itself, then distilling that or otherwise using it to monitor · stronger models need monitoring that does not require an equally strong monitor · —

## Open questions

- [open] May SHADE-Arena tasks or transcripts (including MRT) be used to *train* monitors, probes or attackers? The
  SHADE-Arena canary says the data "must not be used for training". This blocks W1 step 3 and W2 on that data; other
  environments are the alternative. (user, with the supervisors)
- [open] Are fresh agent runs in SHADE-Arena's environments in scope? They remove the "presented history" caveat of
  interrogating a current model about an old model's episode. (user)
- [open] Phase 1 API budget and models. (user)
