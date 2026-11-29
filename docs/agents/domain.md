# Domain Docs

How the engineering skills should consume this repo's domain documentation when exploring the codebase.

## Before exploring, read these

- **`GLOSSARY.md`** at the repo root, or
- **`GLOSSARY-MAP.md`** at the repo root if it exists: it points at one `GLOSSARY.md` per context. Read each one relevant to the topic.
- **`docs/adr/`**: read ADRs that touch the area you're about to work in. In multi-context repos, also check `<context>/docs/adr/` for context-scoped decisions.

If any of these files don't exist, **proceed silently**. Don't flag their absence; don't suggest creating them upfront. The `/domain-modeling` skill (reached via `/grill-with-docs` and `/improve-codebase-architecture`) creates them lazily when terms or decisions actually get resolved.

## File structure

This repo is single-context. It is a git repo, so ADRs under `docs/` are committed normally.

```
hls_yunpan/
├── GLOSSARY.md
├── docs/
│   ├── adr/
│   │   └── 0001-....md
│   └── agents/            ← this configuration
├── app/                   ← routes/, services/, utils/
├── config/                ← settings.py
├── api/                   ← Vercel serverless entry
└── tests/
```

ADR numbering is four digits, starting at `0001`, one file per decision, `<NNNN>-<slug>.md`.

A multi-context layout (`GLOSSARY-MAP.md` at the root pointing at per-context `GLOSSARY.md`
files) is not in use here; hls_yunpan is one bounded context even though the wider
`movies_service/` workspace is a composition of several services.

## Use the glossary's vocabulary

When your output names a domain concept (in an issue title, a refactor proposal, a hypothesis, a test name), use the term as defined in `GLOSSARY.md`. Don't drift to synonyms the glossary explicitly avoids.

If the concept you need isn't in the glossary yet, that's a signal: either you're inventing language the project doesn't use (reconsider) or there's a real gap (note it for `/domain-modeling`).

## Flag ADR conflicts

If your output contradicts an existing ADR, surface it explicitly rather than silently overriding:

> _Contradicts ADR-0007 (event-sourced orders), but worth reopening because…_
