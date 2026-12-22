# Learning docs: know every file, explain every choice

Written alongside the code, so the author can explain any file, flow or decision in the walkthrough or an interview.

| Doc | Use it to |
|---|---|
| [files/](files/) | One note per source file: what it does, who calls it, the key lines and why, and examiner questions |
| [flows.md](flows.md) | Follow a real request hop by hop: the headline order, an injection attempt, a double `place_order` |
| [concepts.md](concepts.md) | Map each AI-system-design idea (tool calling, MCP, guardrails, evals…) to where it lives in our code |
| [qa-bank.md](qa-bank.md) | Rehearse: the 3 walkthrough questions plus likely follow-ups, with answers |
| [kanban.md](kanban.md) | See what is built, in progress and next |
| [../decisions.md](../decisions.md) | The reason behind every choice (D1–D36) |

## How to study (20 minutes a day)
1. Read today's new or changed `files/` notes **with the code open beside them**.
2. Trace one flow in `flows.md` through the actual code.
3. Cover the answers in `qa-bank.md` and answer out loud; open the note when you can't.
4. Mark the `AUTHOR-WRITTEN` functions: be able to rewrite them from memory.

## The per-file note template
Every terminal writes or updates the note for each source file it changes, **in the same commit** (`docs/build/README.md`, rule 10). Path: `files/<source path>.md`, e.g. `files/app/guardrails.py.md`.

```markdown
# <source path>
Owner: core|mcp|genie · Status: stub|built|tested · Decisions: D6, D9

## What it does
Two or three plain sentences. No jargon you couldn't explain.

## Where it sits
Called by: … · Calls: … · Data it touches: …

## Key lines
- `<the line or signature>`: why it is written this way, and what was rejected.

## If you changed it
What would break, and which test catches it.

## Examiner questions
- **Q:** … **A:** …
```
