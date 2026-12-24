# quiver-check

Checks a [Quiver pack](https://github.com/agent-quiver/pack-standard) against the pack standard: the same check a
pack's CI runs on every change, and Quiver runs again before it serves a release.

## What it checks

- `quiver-pack.yaml` against the pack schema; its card within 40 tokens.
- `README.md` and `CHANGELOG.md` present; `quiver-pack.lock` present when the pack has dependencies.
- Each artifact's `quiver.yaml` against the artifact schema; unique ids; each artifact in its kind's directory
  (`skills/`, `resources/`, `workflows/`, `tools/`, `agent_profiles/`, `memories/`), named after its id with dots as
  hyphens. A memory needs its `memory.md`, within 600 tokens.
- Memories: a memory it supersedes is in the pack, `deprecated` or `retired`, and names it in
  `lifecycle.replaced_by`; only a memory the user decided supersedes one the user decided. A published fact past
  its `review_by` is printed as a `warning:` line and does not fail the check.
- A skill's `SKILL.md`: `name` equals the directory, a `description` is present.
- Dependencies between artifacts: each exists, is served, is in range, needs nothing undeclared; no cycles.
- References: every skill reference (`` `/name` `` as its own code span, or a line starting with `/name` in a
  fenced block; standard §2) names a skill of this pack, and every Markdown link stays inside its artifact.
- Budgets: a card within 40 tokens, a main document within 2,000 (a token is four characters).
- Valid frontmatter in every Markdown file.
- Media (standard 1.1): the `icon` and `banner` are files under `media/`, of an allowed type read from their bytes,
  within their dimensions and size; an SVG icon is square and holds no script or outside reference.
- With a release tag: the tag is `vX.Y.Z`, equals `version`, and its CHANGELOG entry is dated.
- Optional: names the pack must not carry (`--forbid-names FILE`).
- In CI: the git history, with gitleaks.

## Use it

**Command** (Python 3.11+, [uv](https://docs.astral.sh/uv/)):

```bash
uvx --from git+https://github.com/agent-quiver/quiver-check@<commit> quiver-check path/to/pack --tag v1.0.0
```

Options: `--tag vX.Y.Z`, `--forbid-names FILE` (one name per line). Exit status 1 when anything fails.

**GitHub Action:**

```yaml
- uses: actions/checkout@v4
  with:
    fetch-depth: 0   # the secret scan reads the history
- uses: agent-quiver/quiver-check@<commit>
  with:
    path: .            # the pack's root
    # tag: v1.0.0      # default: the pushed tag on refs/tags/v*
    # forbid-names: .quiver/forbidden-names.txt
    # secret-scan: "true"
```

**GitLab CI**, once this repository is public:

```yaml
include:
  - remote: https://raw.githubusercontent.com/agent-quiver/quiver-check/<commit>/gitlab/quiver-check.yml
    inputs:
      ref: <commit>
```

Pin every use to a commit until the first release tag.

## Schemas

The schemas come from [`agent-quiver/pack-standard`](https://github.com/agent-quiver/pack-standard), **pinned by
commit** until the standard is tagged `v1.0.0` (`src/quiver_check/schemas/SOURCE.yaml`). They change only through
`scripts/sync_schemas.sh <pack-standard checkout> <commit or tag>`; a test fails if a schema is edited by hand.

## Develop

```bash
uv sync
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest -q
```

## Licence

Apache-2.0 (`LICENSE`).
