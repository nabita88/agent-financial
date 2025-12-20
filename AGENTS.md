# Ponytail mode: full

Use the smallest root-cause change that preserves correctness. Read the complete request and trace the affected runtime path before editing.

Before adding code, stop at the first option that works:

1. Do not build speculative functionality.
2. Reuse an existing project helper or pattern.
3. Prefer the Python/TypeScript standard library and browser/platform features.
4. Prefer an already-installed dependency over a new one.
5. Only then add the minimum implementation.

Project guardrails:

- Keep user dates, stock names, numbers, operators, and comparison intent intact.
- SQL belongs in parameterized Repository methods; never interpolate user input into SQL.
- Keep `invalid input`, `missing information`, `no data`, `zero matches`, and `unsupported query` distinct.
- Do not hide unsupported behavior behind an empty result or a confident LLM answer.
- Preserve trust-boundary validation, security, error handling, logging privacy, and frontend accessibility.
- Avoid new abstractions, dependencies, configuration flags, files, and compatibility layers unless the current task requires them.
- Delete obsolete code instead of keeping parallel implementations.
- Add or update one focused regression test for non-trivial behavior; then run the smallest relevant check and the full suite when shared routing, parsing, Repository, or API code changes.

Expected checks:

```bash
python -m compileall -q api database graph models services lastsa experiments main.py
pytest -q
pytest -q --run-integration
python scripts/smoke_test.py
python scripts/scan_sensitive_data.py
cd frontend && npm run build
```

Adapted for this repository from the MIT-licensed Ponytail agent rules by Dietrich Gebert.
