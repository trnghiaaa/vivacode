# VivaCode — Project Design Document

VivaCode is a web app that reads a team's Git history, works out who wrote which code, and runs a short spoken oral exam (a viva) for each student about their own commits. The lecturer reviews the transcript, audio, rubric scores and flags, and always makes the final decision.

This folder is the full design, split into one file per topic so readers can open only the part they need. **VivaCode is a working title**; the final name is still open.

## Files

| File | Sections | What it covers |
| --- | --- | --- |
| [01-overview-and-scope.md](01-overview-and-scope.md) | 1–4 | Design principles, objectives (O1–O8), Must / Should / Could scope, end-to-end workflow |
| [02-features.md](02-features.md) | 5 | Feature specs M1–M20 with "Done when" checks, emails the system sends |
| [03-voice-and-integrity.md](03-voice-and-integrity.md) | 6 | How one question runs, the diagram of one answer, timing settings and derived values, browser APIs, integrity flags, Safe Exam Browser (S12), webcam option (C7) |
| [04-architecture-and-stack.md](04-architecture-and-stack.md) | 7–8 | Architecture diagram, key decisions, every technology and why |
| [05-ai-design.md](05-ai-design.md) | 9 | Provider routing (Groq, Gemini, Vertex AI), provider interface, prompts, JSON formats, free-tier budget, secrets |
| [06-viva-state-machine.md](06-viva-state-machine.md) | 10 | State diagram, stored state values, rules outside the main flow |
| [07-data-model.md](07-data-model.md) | 11 | Every table and field, relationship diagrams, column conventions, constraints and indexes |
| [08-api.md](08-api.md) | 12 | Route conventions, error codes, every endpoint by area |
| [09-frontend.md](09-frontend.md) | 13 | Site map, navigation, all 23 pages in detail, shared components, browser state |
| [10-quality-security-privacy.md](10-quality-security-privacy.md) | 14–15 | Non-functional requirements, data collected, consent, privacy and security controls, fairness |
| [11-testing-and-evaluation.md](11-testing-and-evaluation.md) | 16–17 | Test levels, fixture repos, definition of done, documentation to hand in, pilot evaluation |
| [12-deployment.md](12-deployment.md) | 18 | Environments, deployment flow, scheduled tasks, configuration, free-tier limits |
| [13-risks-and-open-questions.md](13-risks-and-open-questions.md) | 19–20 | Risk register, open questions, glossary |

## Reading guide

- **New to the project?** Read 01, then 02, then 09.
- **Building a feature?** Find its ID in 01 (scope), read its spec in 02, its page in 09, its endpoints in 08 and its tables in 07.
- **Working on the viva itself?** Read 03, 05 and 06 together.
- **Setting up or deploying?** Read 04 and 12, then the engineering guide (`docs/engineering-guide.md`).

## IDs used across the docs

| Prefix | Meaning | Defined in |
| --- | --- | --- |
| O1–O8 | Objectives and success measures | 01 |
| M1–M20 | Must features (the MVP) | 01, specs in 02 |
| S1–S16 | Should features | 01 |
| C1–C7 | Could (stretch) features | 01 |
| P1–P4 | Public pages | 09 |
| L1–L13 | Lecturer and tutor pages | 09 |
| ST1–ST6 | Student pages | 09 |

IDs never change once given. A removed feature keeps its ID retired rather than reusing it.

## Rules for changing these docs

- This folder is the **single source of truth** for the design. Change it through a pull request, like code.
- A pull request that changes behaviour also updates the matching section here (part of the definition of done in 11).
- Keep section numbers and IDs stable, because other files and code comments refer to them.
- Diagrams are Mermaid code blocks, so they can be edited as text and render on GitHub.
