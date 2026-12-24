"""The pack check, rule by rule, on small packs built in a temporary directory."""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
import yaml

from quiver_check import check as qc
from quiver_check.cli import main

if TYPE_CHECKING:
    from collections.abc import Callable

PACK = {
    "id": "example/engineering",
    "version": "1.0.0",
    "title": "Engineering",
    "card": "Skills for running a code base with agents.",
    "description": "A test pack.",
    "maintainers": ["example"],
    "compatibility": {"quiver": ">=1.0.0 <2.0.0"},
}
SKILL = {
    "id": "alpha",
    "kind": "skill",
    "version": "1.0.0",
    "title": "Alpha",
    "description": "A plain skill that does one thing well.",
    "owner": "example",
    "audience": ["public"],
    "lifecycle": {"status": "published"},
}


def write_manifest(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data))


def add_skill(root: Path, name: str, body: str = "# Skill\n", **fields: Any) -> Path:
    d = root / "skills" / name
    write_manifest(d / "quiver.yaml", {**SKILL, "id": name, "title": name.title(), **fields})
    (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: x\n---\n{body}")
    return d


@pytest.fixture
def pack(tmp_path: Path) -> Path:
    root = tmp_path / "pack"
    add_skill(root, "alpha")
    write_manifest(root / "quiver-pack.yaml", PACK)
    (root / "README.md").write_text("# Engineering\n")
    (root / "CHANGELOG.md").write_text("# Changelog\n\n## 1.0.0 (2026-11-12)\n\n- First release.\n")
    return root


def errors(root: Path, tag: str | None = None, **kw: Any) -> list[str]:
    return qc.check(root, tag, **kw)[1]


def with_pack(root: Path, **fields: Any) -> None:
    write_manifest(root / "quiver-pack.yaml", {**PACK, **fields})


# --- the pack ------------------------------------------------------------------


@pytest.mark.parametrize("tag", [None, "v1.0.0"])
def test_a_valid_pack_passes(pack: Path, tag: str | None) -> None:
    assert qc.check(pack, tag) == (1, [])


@pytest.mark.parametrize(
    ("change", "error"),
    [
        (lambda p: (p / "quiver-pack.yaml").unlink(), "quiver-pack.yaml: missing"),
        (lambda p: with_pack(p, owner="x"), "quiver-pack.yaml: (root): Additional properties"),
        (lambda p: with_pack(p, id="Engineering"), "quiver-pack.yaml: id: 'Engineering' does not match"),
        (lambda p: with_pack(p, card="x" * 161), "quiver-pack.yaml: card is 41 tokens, over the 40 budget"),
        (lambda p: (p / "README.md").unlink(), "README.md: missing"),
        (lambda p: (p / "CHANGELOG.md").unlink(), "CHANGELOG.md: missing"),
        (lambda p: (p / "CHANGELOG.md").write_text("## 0.9.0\n"), "CHANGELOG.md: no entry for 1.0.0"),
        (lambda p: with_pack(p, dependencies=[{"id": "x/base", "version": "^1"}]), "quiver-pack.lock: missing"),
    ],
)
def test_a_pack_rule_broken_fails(pack: Path, change: Callable[[Path], object], error: str) -> None:
    change(pack)
    assert any(e.startswith(error) for e in errors(pack)), errors(pack)


def test_a_lock_file_satisfies_dependencies(pack: Path) -> None:
    with_pack(pack, dependencies=[{"id": "x/base", "version": "^1.0.0"}])
    (pack / "quiver-pack.lock").write_text("{}\n")
    assert errors(pack) == []


@pytest.mark.parametrize(
    ("tag", "error"),
    [
        ("v1.0.1", "tag v1.0.1: quiver-pack.yaml version is 1.0.0"),
        ("1.0.0", "tag '1.0.0': a release tag is vX.Y.Z"),
        ("v1.0", "tag 'v1.0': a release tag is vX.Y.Z"),
    ],
)
def test_the_tag_must_be_the_manifest_version(pack: Path, tag: str, error: str) -> None:
    assert errors(pack, tag) == [error]


def test_an_unreleased_entry_passes_a_branch_but_not_a_tag(pack: Path) -> None:
    (pack / "CHANGELOG.md").write_text("# Changelog\n\n## 1.0.0 (unreleased)\n")
    assert errors(pack) == []
    assert errors(pack, "v1.0.0") == ["CHANGELOG.md: the 1.0.0 entry is still unreleased; date it before tagging"]


# --- artifacts -----------------------------------------------------------------


def test_the_artifact_schema_is_checked(pack: Path) -> None:
    write_manifest(pack / "skills" / "alpha" / "quiver.yaml", {**SKILL, "version": "one"})
    assert any("skills/alpha/quiver.yaml: version: 'one' does not match" in e for e in errors(pack))


def test_duplicate_ids_fail(pack: Path) -> None:
    d = add_skill(pack, "beta")
    write_manifest(d / "quiver.yaml", {**SKILL})  # id alpha again
    assert any("duplicate id alpha" in e for e in errors(pack))


@pytest.mark.parametrize(
    ("skill_md", "error"),
    [
        ("---\nname: beta\ndescription: x\n---\n", "skills/alpha/quiver.yaml: SKILL.md name 'beta' != 'alpha'"),
        ("---\nname: alpha\n---\n", "skills/alpha/quiver.yaml: SKILL.md has no description"),
    ],
)
def test_a_skills_frontmatter_must_match(pack: Path, skill_md: str, error: str) -> None:
    (pack / "skills" / "alpha" / "SKILL.md").write_text(skill_md)
    assert error in errors(pack)


def test_a_missing_entrypoint_fails(pack: Path) -> None:
    (pack / "skills" / "alpha" / "SKILL.md").unlink()
    assert errors(pack) == ["skills/alpha/quiver.yaml: missing SKILL.md"]


def test_an_artifact_outside_its_kind_directory_fails(pack: Path) -> None:
    (pack / "skills" / "alpha").rename(pack / "misc")
    (pack / "skills").rmdir()
    assert "misc/quiver.yaml: a skill belongs in skills/<name>/quiver.yaml" in errors(pack)


def test_any_kind_needs_its_directory_named_after_the_id(pack: Path) -> None:
    res = pack / "resources" / "style"
    write_manifest(res / "quiver.yaml", {**SKILL, "id": "standards.style", "kind": "resource", "entrypoint": "r.md"})
    (res / "r.md").write_text("# Style\n")
    assert "resources/style/quiver.yaml: directory 'style' != the id with dots as hyphens" in errors(pack)


# --- dependencies --------------------------------------------------------------


@pytest.mark.parametrize(
    ("beta", "dep", "error"),
    [
        (None, {"id": "beta", "range": "^1.0.0"}, "alpha -> beta: unknown dependency"),
        ({"version": "2.0.0"}, {"id": "beta", "range": "^1.0.0"}, "alpha -> beta: version 2.0.0 is not in range"),
        ({"lifecycle": {"status": "draft"}}, {"id": "beta", "range": "^1.0.0"}, "alpha -> beta: dependency is draft"),
        ({"requires": ["mail"]}, {"id": "beta", "range": "^1.0.0"}, "alpha -> beta: dependency requires mail"),
        ({}, {"id": "beta", "range": "about one"}, "alpha -> beta: range 'about one' is not understood"),
    ],
)
def test_each_broken_edge_names_its_rule(pack: Path, beta: dict[str, Any] | None, dep: Any, error: str) -> None:
    write_manifest(pack / "skills" / "alpha" / "quiver.yaml", {**SKILL, "dependencies": [dep]})
    if beta is not None:
        add_skill(pack, "beta", **beta)
    assert any(e.startswith(error) for e in errors(pack)), errors(pack)


def test_audiences_are_not_compared_inside_a_pack(pack: Path) -> None:
    write_manifest(
        pack / "skills" / "alpha" / "quiver.yaml",
        {**SKILL, "audience": ["public"], "dependencies": [{"id": "beta", "range": "^1.0.0"}]},
    )
    add_skill(pack, "beta", audience=["internal"])
    assert errors(pack) == []


def test_a_cycle_fails(pack: Path) -> None:
    write_manifest(
        pack / "skills" / "alpha" / "quiver.yaml", {**SKILL, "dependencies": [{"id": "beta", "range": "^1"}]}
    )
    add_skill(pack, "beta", dependencies=[{"id": "alpha", "range": "^1.0.0"}])
    assert "dependency cycle: alpha -> beta -> alpha" in errors(pack)


@pytest.mark.parametrize(
    ("version", "spec", "ok"),
    [
        ("1.2.3", "^1.0.0", True),
        ("2.0.0", "^1.0.0", False),
        ("0.2.5", "^0.2.0", True),
        ("0.3.0", "^0.2.0", False),
        ("1.2.9", "~1.2.0", True),
        ("1.3.0", "~1.2.0", False),
        ("1.5.0", ">=1.0.0 <2.0.0", True),
        ("1.0.0", "1.0.0", True),
        ("1.10.0", ">1.9.0", True),
    ],
)
def test_satisfies(version: str, spec: str, ok: bool) -> None:
    assert qc.satisfies(version, spec) is ok


# --- references, budgets, names, frontmatter ------------------------------------


@pytest.mark.parametrize(
    ("body", "error"),
    [
        ("Then run `/gamma` on it.\n", "skills/alpha/SKILL.md: /gamma is not a skill in this pack"),
        ("See [x](MISSING.md).\n", "skills/alpha/SKILL.md: link MISSING.md does not resolve"),
        ("See [x](../beta/SKILL.md).\n", "skills/alpha/SKILL.md: link ../beta/SKILL.md does not resolve"),
    ],
)
def test_references_must_resolve(pack: Path, body: str, error: str) -> None:
    add_skill(pack, "beta")
    add_skill(pack, "alpha", body)
    assert any(e.startswith(error) for e in errors(pack)), errors(pack)


@pytest.mark.parametrize(
    ("body", "unresolved"),
    [
        ("Run `/beta` next.\n", None),
        ("Then `/beta --fast` on the result.\n", None),
        ("Health is on `GET /healthz`.\n", None),  # a URL path with its method is no reference
        ("Run `./scripts/check.py` or `/etc/hosts`.\n", None),  # file paths are no references
        ("# /beta — a heading is prose, not a reference\n", None),
        ("Health is on `/healthz`.\n", "healthz"),
        ("Record it with `/gamma new`.\n", "gamma"),
        ("```text\n/beta  ->  plan\n  /gamma ->  map\n```\n", "gamma"),  # a line start, after indentation
        ("```\nrun /gamma here\n```\n", None),  # not at the start of the line
        ("~~~\n/beta\n~~~\nOutside: /gamma in prose.\n", None),
        ("```\n/beta\n```\nAfter the block, `/gamma`.\n", "gamma"),  # the fence closes
    ],
)
def test_skill_references_follow_the_standard(pack: Path, body: str, unresolved: str | None) -> None:
    add_skill(pack, "beta")
    add_skill(pack, "alpha", body)
    want = [] if unresolved is None else [f"skills/alpha/SKILL.md: /{unresolved} is not a skill in this pack"]
    assert errors(pack) == want


def test_a_reference_with_arguments_resolves_its_skill() -> None:
    assert qc.skill_references("Record it with `/adr new`, then `/prd`.") == {"adr", "prd"}


def test_a_main_document_over_budget_fails(pack: Path) -> None:
    add_skill(pack, "alpha", "x" * 8_001)
    assert errors(pack) == [
        "skills/alpha/SKILL.md: main document is 2001 tokens, over the 2000 budget; "
        "keep every step and MUST, move explanation to a supporting file"
    ]


def test_a_skills_frontmatter_does_not_count_toward_its_budget(pack: Path) -> None:
    add_skill(pack, "alpha", "x" * 8_000)
    assert errors(pack) == []


def test_a_card_over_budget_fails(pack: Path) -> None:
    write_manifest(pack / "skills" / "alpha" / "quiver.yaml", {**SKILL, "card": "x" * 161})
    assert any("card is 41 tokens, over the 40 budget" in e for e in errors(pack))


def test_forbidden_names_are_found_in_files_and_served_fields(pack: Path) -> None:
    add_skill(pack, "alpha", "Built for Acme Corp.\n", description="A skill the Acme team uses daily.")
    assert errors(pack, forbidden_names=["Acme"]) == [
        "skills/alpha/quiver.yaml description: carries the forbidden name 'Acme' ('Acme')",
        "skills/alpha/SKILL.md: carries the forbidden name 'Acme' ('Acme')",
    ]
    assert errors(pack, forbidden_names=["Acme Corp"])[0].endswith("('Acme Corp')")
    assert errors(pack, forbidden_names=["acm"]) == []  # whole words only


def test_hidden_files_are_not_checked_for_names(pack: Path) -> None:
    (pack / "skills" / "alpha" / ".notes").write_text("Acme")
    assert errors(pack, forbidden_names=["Acme"]) == []


def test_bad_frontmatter_anywhere_fails(pack: Path) -> None:
    (pack / "README.md").write_text("---\nkey: [unclosed\n---\n# x\n")
    assert any(e.startswith("README.md: bad frontmatter") for e in errors(pack))


# --- the schemas and the command -----------------------------------------------


def test_the_schemas_are_the_synced_ones() -> None:
    folder = Path(qc.__file__).parent / "schemas"
    source = yaml.safe_load((folder / "SOURCE.yaml").read_text())
    for name, digest in source["sha256"].items():
        assert hashlib.sha256((folder / name).read_bytes()).hexdigest() == digest, f"{name} was edited by hand"


def test_the_command_reports_and_exits(pack: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main([str(pack), "--tag", "v1.0.0"]) == 0
    assert capsys.readouterr().out == "1 artifact(s), 0 error(s)\n"
    names = tmp_path / "names.txt"
    names.write_text("# names the pack must not carry\n\nAcme\n")
    add_skill(pack, "alpha", "Built for Acme.\n")
    assert main([str(pack), "--forbid-names", str(names)]) == 1
    assert capsys.readouterr().out == (
        "skills/alpha/SKILL.md: carries the forbidden name 'Acme' ('Acme')\n1 artifact(s), 1 error(s)\n"
    )


def test_the_command_refuses_a_missing_directory(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as exc:
        main([str(tmp_path / "nope")])
    assert exc.value.code == 2


# --- media (standard §3, since 1.1): images under media/, typed by their bytes, sized and safe ---------------


def png(w: int, h: int, pad: int = 0) -> bytes:
    return (
        b"\x89PNG\r\n\x1a\n"
        + struct.pack(">I", 13)
        + b"IHDR"
        + struct.pack(">II", w, h)
        + b"\x08\x06\0\0\0"
        + b"\0" * pad
    )


def jpeg(w: int, h: int) -> bytes:
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\0" + b"\0" * 9
    sof = b"\xff\xc0" + struct.pack(">HBHH", 17, 8, h, w) + b"\x03" + b"\0" * 9
    return b"\xff\xd8" + app0 + sof + b"\xff\xd9"


def webp(w: int, h: int) -> bytes:
    vp8x = b"VP8X" + struct.pack("<I", 10) + b"\0\0\0\0" + (w - 1).to_bytes(3, "little") + (h - 1).to_bytes(3, "little")
    return b"RIFF" + struct.pack("<I", 4 + len(vp8x)) + b"WEBP" + vp8x


SVG = (
    b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><circle cx="12" cy="12" r="10" fill="url(#g)"/></svg>'
)


def media(root: Path, files: dict[str, bytes], **fields: str) -> list[str]:
    for name, data in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(data)
    with_pack(root, media=fields)
    return errors(root)


def test_good_media_pass(pack: Path) -> None:
    files = {"media/icon.svg": SVG, "media/icon.png": png(256, 256), "media/banner.jpg": jpeg(1200, 630)}
    assert media(pack, files, icon="media/icon.svg", banner="media/banner.jpg", accent="#3b6fd9") == []
    assert media(pack, {}, icon="media/icon.png", banner="media/banner.jpg") == []
    assert media(pack, {"media/c.webp": webp(1200, 630)}, banner="media/c.webp") == []
    with_pack(pack)
    assert errors(pack) == []  # media is optional


@pytest.mark.parametrize(
    ("files", "fields", "error"),
    [
        ({"media/i.png": png(256, 200)}, {"icon": "media/i.png"}, "is 256 x 200 px; an icon is square"),
        ({"media/i.png": png(128, 128)}, {"icon": "media/i.png"}, "at least 256 px"),
        ({"media/c.png": png(1200, 600)}, {"banner": "media/c.png"}, "a banner is 1200 x 630 px"),
        ({"media/i.png": jpeg(256, 256)}, {"icon": "media/i.png"}, "is jpeg; icon takes png, svg"),
        ({"media/c.png": b"not an image"}, {"banner": "media/c.png"}, "is not an image"),
        ({"media/i.png": png(256, 256, 65 * 1024)}, {"icon": "media/i.png"}, "over 64 KiB"),
        ({}, {"icon": "media/none.png"}, "not a file under media/"),
        ({"media/i.svg": SVG.replace(b"<circle", b"<script>x</script><circle")}, {"icon": "media/i.svg"}, "scripts"),
        ({"media/i.svg": SVG.replace(b"<circle", b'<circle onclick="x()"')}, {"icon": "media/i.svg"}, "scripts"),
        ({"media/i.svg": SVG.replace(b"url(#g)", b"url(https://t.example/p)")}, {"icon": "media/i.svg"}, "outside"),
        (
            {"media/i.svg": SVG.replace(b"<circle", b'<image href="https://t.example/p"/><circle')},
            {"icon": "media/i.svg"},
            "outside",
        ),
        ({"media/i.svg": SVG.replace(b"0 0 24 24", b"0 0 24 12")}, {"icon": "media/i.svg"}, "square viewBox"),
    ],
)
def test_bad_media_fail(pack: Path, files: dict[str, bytes], fields: dict[str, str], error: str) -> None:
    found = media(pack, files, **fields)
    assert any(error in e for e in found), found


@pytest.mark.parametrize(
    ("fields", "error"),
    [
        ({"icon": "https://t.example/i.png"}, "media/icon"),
        ({"icon": "../outside.png"}, "media/icon"),
        ({"banner": "media/b.svg"}, "media/banner"),
        ({"accent": "blue"}, "media/accent"),
        ({"cover": "media/c.png"}, "Additional properties"),
    ],
)
def test_the_schema_holds_media_to_its_shape(pack: Path, fields: dict[str, str], error: str) -> None:
    with_pack(pack, media=fields)
    assert any(error in e for e in errors(pack)), errors(pack)


def test_a_symlink_out_of_media_fails(pack: Path, tmp_path: Path) -> None:
    secret = tmp_path / "secret.png"
    secret.write_bytes(png(256, 256))
    (pack / "media").mkdir()
    (pack / "media" / "i.png").symlink_to(secret)
    with_pack(pack, media={"icon": "media/i.png"})
    assert any("not a file under media/" in e for e in errors(pack))


def test_formats_are_read_from_bytes() -> None:
    assert qc.image_format(png(1, 1)) == "png"
    assert qc.image_format(jpeg(1, 1)) == "jpeg"
    assert qc.image_format(webp(1, 1)) == "webp"
    assert qc.image_format(b'<?xml version="1.0"?>\n<svg/>') == "svg"
    assert qc.image_format(b"<html>") is None


@pytest.mark.parametrize(
    ("accent", "ok"), [("#3b6fd9", True), ("#000000", True), ("#ffd700", False), ("#ffffff", False)]
)
def test_an_accent_needs_contrast_with_white_text(pack: Path, accent: str, ok: bool) -> None:
    found = media(pack, {}, accent=accent)
    assert (found == []) is ok, found
    if not ok:
        assert "choose a darker colour" in found[0]


# --- memories (standard §2 "Memories") ---------------------------------------------

MEMORY_BLOCK = {"type": "ruling", "binds": ["all"], "authority": "user", "decided": "2026-12-24"}


MEMORY_BODY = "A ruling.\n\n**Why:** x.\n\n**How to apply:** y.\n"


def add_memory(root: Path, name: str, body: str = MEMORY_BODY, **fields: Any) -> Path:
    d = root / "memories" / name
    data = {**SKILL, "id": name, "kind": "memory", "title": name.title(), "memory": MEMORY_BLOCK, **fields}
    write_manifest(d / "quiver.yaml", data)
    (d / "memory.md").write_text(body)
    return d


def test_a_memory_passes(pack: Path) -> None:
    add_memory(pack, "no-force-push")
    assert errors(pack) == []


def test_a_memory_needs_its_memory_block(pack: Path) -> None:
    d = add_memory(pack, "no-force-push")
    data = yaml.safe_load((d / "quiver.yaml").read_text())
    del data["memory"]
    write_manifest(d / "quiver.yaml", data)
    assert any("'memory' is a required property" in e for e in errors(pack))


def test_a_memory_block_is_refused_on_another_kind(pack: Path) -> None:
    write_manifest(pack / "skills" / "alpha" / "quiver.yaml", {**SKILL, "memory": MEMORY_BLOCK})
    assert any("skills/alpha/quiver.yaml" in e and "should not be valid" in e for e in errors(pack))


def test_a_memory_needs_memory_md(pack: Path) -> None:
    d = add_memory(pack, "no-force-push")
    (d / "memory.md").unlink()
    assert errors(pack) == ["memories/no-force-push/quiver.yaml: missing memory.md"]


def test_a_memory_lives_in_memories(pack: Path) -> None:
    d = add_memory(pack, "no-force-push")
    d.rename(pack / "resources")
    assert any("a memory belongs in memories/<name>/quiver.yaml" in e for e in errors(pack))


def test_a_memory_over_its_budget_fails(pack: Path) -> None:
    add_memory(pack, "no-force-push", body="x" * 2_401)
    assert errors(pack) == [
        "memories/no-force-push/memory.md: memory is 601 tokens, over the 600 budget; "
        "a memory holds one ruling or lesson, a longer text is a resource"
    ]


@pytest.mark.parametrize(
    ("change", "path"),
    [
        ({"type": "opinion"}, "memory/type"),
        ({"binds": []}, "memory/binds"),
        ({"authority": "The User"}, "memory/authority"),
    ],
)
def test_the_memory_block_is_held_to_its_shape(pack: Path, change: dict[str, Any], path: str) -> None:
    add_memory(pack, "no-force-push", memory={**MEMORY_BLOCK, **change})
    assert any(f"memories/no-force-push/quiver.yaml: {path}:" in e for e in errors(pack))


def test_a_fact_needs_a_review_date(pack: Path) -> None:
    add_memory(pack, "layout", memory={**MEMORY_BLOCK, "type": "fact"})
    assert any("memories/layout/quiver.yaml: memory: 'review_by' is a required property" in e for e in errors(pack))


def test_only_a_preference_names_whose_it_is(pack: Path) -> None:
    add_memory(pack, "plain", memory={**MEMORY_BLOCK, "type": "preference", "for": "pat"})
    assert errors(pack) == []
    add_memory(pack, "plain", memory={**MEMORY_BLOCK, "for": "pat"})
    assert any("memories/plain/quiver.yaml: memory:" in e for e in errors(pack))


def test_applies_to_names_where(pack: Path) -> None:
    add_memory(pack, "push-main", memory={**MEMORY_BLOCK, "applies_to": ["web/site"]})
    assert errors(pack) == []


def supersede(pack: Path, old_status: str = "retired", replaced_by: str | None = "new", **new_block: Any) -> None:
    lifecycle = {"status": old_status, **({"replaced_by": replaced_by} if replaced_by else {})}
    add_memory(pack, "old", lifecycle=lifecycle)
    add_memory(pack, "new", memory={**MEMORY_BLOCK, "supersedes": ["old"], **new_block})


def test_a_symmetric_supersession_passes(pack: Path) -> None:
    supersede(pack)
    assert errors(pack) == []


@pytest.mark.parametrize(
    ("kw", "error"),
    [
        ({"old_status": "published"}, "supersedes old, which is still published; make it deprecated or retired"),
        ({"replaced_by": None}, "supersedes old, whose lifecycle.replaced_by is not new"),
        ({"authority": "orchestrator"}, "supersedes old, which the user decided; only the user supersedes it"),
    ],
)
def test_a_broken_supersession_fails(pack: Path, kw: dict[str, Any], error: str) -> None:
    supersede(pack, **kw)
    assert errors(pack) == [f"memories/new/quiver.yaml: {error}"]


def test_a_superseded_id_must_be_a_memory_here(pack: Path) -> None:
    add_memory(pack, "new", memory={**MEMORY_BLOCK, "supersedes": ["gone"]})
    assert errors(pack) == ["memories/new/quiver.yaml: supersedes gone, which is not a memory in this pack"]


def test_an_overdue_fact_warns_and_does_not_fail(pack: Path) -> None:
    add_memory(pack, "layout", memory={**MEMORY_BLOCK, "type": "fact", "review_by": "2027-01-31"})
    assert errors(pack) == []
    assert qc.warnings(pack, qc.dt.date(2027, 1, 31)) == []
    assert qc.warnings(pack, qc.dt.date(2027, 2, 1)) == [
        "memories/layout/quiver.yaml: a fact past its review_by 2027-01-31; check it again"
    ]
