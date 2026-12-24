# Changelog

## 0.2.0 (unreleased)

- The GitLab template's check job uses `uv:0.10.4-python3.12-trixie-slim`; the `bookworm-slim` tag it named is not
  published, so the job could never start.

- Memories (standard 1.2, §2 "Memories"): `memory` is a kind, at home in `memories/<name>/`. A memory needs its
  `memory.md` (the entrypoint when the manifest names none) and keeps it within 600 tokens. The manifest's
  `memory` block is checked by the schema: required on a memory, refused on any other kind.
- Superseding is symmetric: a memory named in `supersedes` is in the pack, is `deprecated` or `retired`, and
  names the new one in `lifecycle.replaced_by`. Authority does not escalate: only a memory the user decided
  supersedes one the user decided.
- A published fact past its `review_by` is a warning (`warnings()`, and `warning:` lines from the command); the
  check does not fail on a date, so a tag checks the same on any day.
- Schemas from `agent-quiver/pack-standard` at commit `5c7c576` (standard 1.2: `applies_to`, `for` on a
  preference, `review_by` required on a fact).

## 0.1.0 (unreleased)

- The pack check, extracted from Quiver's `quiver.py check --pack`: the pack manifest, required files, layout,
  artifact manifests, skill frontmatter, dependencies, references, budgets, frontmatter and the release tag.
- Left out, because they are one organisation's: the list of names a shared surface must not carry (now the
  optional `--forbid-names FILE`) and the rule against naming a project's copy under
  `.agents/`. Audiences are not compared between dependencies: inside a pack the repository decides who reads.
- A GitHub Action (with a gitleaks scan of the history) and a GitLab CI template for `include: remote`.
- Schemas from `agent-quiver/pack-standard` at commit `9c35889` (standard 1.1), pinned by commit until the
  standard's first tag.
- Pack media (standard 1.1): the `icon` and `banner` the manifest names are files under `media/`, of a type read
  from their first bytes (PNG, JPEG, WebP, SVG), within their dimensions and size; an SVG icon has a square
  viewBox and no script, event handler or outside reference; white text on the `accent` reaches a contrast of
  3:1.
- Skill references follow the standard's §2 exactly: `` `/name` `` as its own code span (arguments allowed) or a
  line starting with `/name` in a fenced block. `` `GET /healthz` ``, file paths and headings are not references.
  No exceptions option: content that is not a reference is written so it does not read as one.
