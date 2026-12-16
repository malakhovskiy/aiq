# Contributing

Thanks for taking the interest. Small, focused pull requests are easiest to
merge.

## Before you open a pull request

```bash
git checkout -b my-topic main
python3 -m unittest discover -s tests -t .      # must stay green
python3 -m pip install -e .                      # so that aiq runs from the tree
```

Every new behaviour needs a test, and every fixed bug needs a test that would
have caught it. The suite runs without network access and without third-party
packages: keep it that way. Where a test needs the network, replace
`ChatClient._open` rather than reaching for `responses` or `requests-mock`. Only
`tests/test_pipeline.py`, which runs real shells, uses a server on localhost.

## Conventions

- Python 3.11+, standard library only in `src/`; dev-only extras belong in
  `[project.optional-dependencies]`.
- 100 character lines, four space indent, double quotes, `snake_case` for
  functions, `PascalCase` for classes.
- Type hints on public functions, and `from __future__ import annotations` at
  the top of every module.
- No bare `except`, and no `print()`: write to the `out` and `err` streams
  passed into the command functions, so the tests can capture them.
- User facing strings are English. An error message ends with an actionable
  `hint=` whenever the cause is something the reader can fix.
- CLI flags are backwards compatible once released, and the documented exit
  codes are part of the contract: scripts depend on them.

## Adding a provider preset

Presets live in `PRESETS` in `src/aiq/config.py`: `base_url`, the
`api_key_env` convention, a sensible default `model`, the `models` worth
advertising and how thinking is toggled. Add a recipe to `docs/providers.md`
and a case to `tests/test_config.py` in the same commit.

## Commit messages

One imperative summary of at most 72 characters, then the reason for the
change when the diff does not explain it:

```text
Retry once when a reasoning model exhausts the token budget

The gateway returns an empty completion instead of an error when thinking
consumes max_tokens, which looked like a silent failure.
```
