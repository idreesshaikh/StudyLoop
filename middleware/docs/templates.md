# Finding designs in the literature

The mining script groups the papers of the literature library by recurring design words. It
shows which designs people use that StudyLoop doesn't offer yet. A matching title or abstract
doesn't show that the papers share a valid design, so read their methods before you use one.

From the repository root:

```bash
uv run python -m middleware literature
uv run python scripts/mine_templates.py
uv run python scripts/mine_templates.py --gaps
```

These commands report candidates and design words that no design of StudyLoop covers
(`COVERED` in `mine_designs.py`). Add `--write` to write the candidates under
`templates/drafts/`.

A candidate is a starting point for reading. To offer a design, describe it in
`templates/designs.yaml`: [Add a study design](../../docs/reference/designs.md).
