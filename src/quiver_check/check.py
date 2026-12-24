"""The pack check: what the Quiver pack standard requires of a pack repository.

Every rule returns messages of the form ``<path>: <what is wrong>``, paths relative to the pack root.
An empty list means the pack passes. Nothing here writes, fetches or executes pack content.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import re
import struct
from dataclasses import dataclass, field
from importlib import resources
from typing import TYPE_CHECKING, Any

import yaml
from jsonschema import Draft202012Validator

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from pathlib import Path

# Context-economy budgets, in tokens estimated as four characters each: stable and dependency-free.
CHARS_PER_TOKEN = 4
CARD_BUDGET = 40
MAIN_BUDGET = 2_000
# A memory holds one ruling or lesson (standard §2 "Memories"); a longer text is a resource.
MEMORY_BUDGET = 600

KIND_DIRS = {
    "skill": "skills",
    "resource": "resources",
    "workflow": "workflows",
    "tool": "tools",
    "agent_profile": "agent_profiles",
    "memory": "memories",
}
# The entrypoint a kind has when its manifest names none.
DEFAULT_ENTRY = {"skill": "SKILL.md", "memory": "memory.md"}
SERVED_STATUSES = frozenset({"published", "deprecated"})
UNSERVED_DIRS = frozenset({"__pycache__", ".git", ".pytest_cache", ".mypy_cache", ".ruff_cache"})
RELEASE_TAG = re.compile(r"^v(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)$")
FRONTMATTER = re.compile(r"^---\n(.*?)\n---\n", re.S)
# Skill references (standard §2): `/name` as its own code span, optionally with arguments, or a line that starts
# with /name (after any indentation) inside a fenced code block. Each must name a skill of this pack.
REF_IN_SPAN = re.compile(r"(?<!`)`/([a-z][a-z0-9-]*)(?:[ \t][^`\n]*)?`(?!`)")
REF_IN_FENCE = re.compile(r"^[ \t]*/([a-z][a-z0-9-]*)(?=[ \t]|$)")
FENCE = re.compile(r"^[ \t]*(```|~~~)")
MD_LINK = re.compile(r"\]\(([^)#\s]+\.md)(?:#[^)]*)?\)")
COMPARATOR = re.compile(r"^(\^|~|>=|<=|>|<|=)?(\d+\.\d+\.\d+)$")
# Manifest fields an agent is shown; checked for forbidden names like the files themselves.
SERVED_MANIFEST_FIELDS = ("id", "title", "description", "card", "tags", "requires", "dependencies")


def tokens(text: str) -> int:
    return math.ceil(len(text) / CHARS_PER_TOKEN)


def served_body(name: str, text: str) -> str:
    """What an agent receives for a file: a SKILL.md without its frontmatter, any other file whole."""
    if name == "SKILL.md" and (m := FRONTMATTER.match(text)):
        return text[m.end() :]
    return text


def schema(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(resources.files("quiver_check").joinpath("schemas", name).read_text())
    return data


def is_hidden(rel: Path) -> bool:
    """Not part of what an agent is served: dotfiles and anything under a dot or cache directory."""
    return rel.name.startswith(".") or any(p in UNSERVED_DIRS or p.startswith(".") for p in rel.parts[:-1])


def skill_references(text: str) -> set[str]:
    """The skill names a Markdown text references, as standard §2 defines a reference."""
    names: set[str] = set()
    fence: str | None = None
    for line in text.splitlines():
        if m := FENCE.match(line):
            fence = None if fence == m.group(1) else fence or m.group(1)
            continue
        if fence:
            if ref := REF_IN_FENCE.match(line):
                names.add(ref.group(1))
        else:
            names.update(REF_IN_SPAN.findall(line))
    return names


def frontmatter(text: str) -> dict[str, Any]:
    m = FRONTMATTER.match(text)
    loaded = yaml.safe_load(m.group(1)) if m else None
    return loaded if isinstance(loaded, dict) else {}


def semver(version: str) -> tuple[int, int, int]:
    core = version.split("-", 1)[0].split("+", 1)[0]
    major, minor, patch = (int(p) for p in core.split("."))
    return major, minor, patch


def satisfies(version: str, spec: str) -> bool:
    """Whether ``version`` is in ``spec``: space-separated ``^ ~ >= <= > < =`` terms or an exact version.

    Raises ValueError for a range it does not understand."""
    have = semver(version)
    terms = spec.split()
    if not terms:
        raise ValueError(f"range {spec!r} is not understood")
    for term in terms:
        m = COMPARATOR.match(term)
        if not m:
            raise ValueError(f"range {spec!r} is not understood")
        op, want = m.group(1) or "=", semver(m.group(2))
        if op == "^":
            major, minor, patch = want
            upper = (major + 1, 0, 0) if major else (0, minor + 1, 0) if minor else (0, 0, patch + 1)
            ok = want <= have < upper
        elif op == "~":
            ok = want <= have < (want[0], want[1] + 1, 0)
        else:
            ok = {"=": have == want, ">=": have >= want, "<=": have <= want, ">": have > want, "<": have < want}[op]
        if not ok:
            return False
    return True


def cycles(graph: Mapping[str, list[str]]) -> list[list[str]]:
    """One closed path per cycle found by depth-first search."""
    found: list[list[str]] = []
    done: set[str] = set()

    def visit(node: str, path: list[str]) -> None:
        if node in path:
            found.append([*path[path.index(node) :], node])
            return
        if node in done:
            return
        for nxt in graph.get(node, []):
            visit(nxt, [*path, node])
        done.add(node)

    for node in sorted(graph):
        visit(node, [])
    return found


def name_pattern(name: str) -> re.Pattern[str]:
    """``name`` as a whole word in any case; spaces inside it match any whitespace."""
    words = r"\s+".join(re.escape(w) for w in name.split())
    return re.compile(rf"(?<![A-Za-z0-9_]){words}(?![A-Za-z0-9_])", re.IGNORECASE)


def strings(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in strings(v)]
    return []


def read_names(path: Path) -> list[str]:
    """A forbidden-names file: one name per line; blank lines and lines starting with # are ignored."""
    lines = (line.strip() for line in path.read_text(encoding="utf-8").splitlines())
    return [line for line in lines if line and not line.startswith("#")]


@dataclass
class Pack:
    """A pack repository on disk and the manifests of its artifacts."""

    root: Path
    manifests: dict[Path, dict[str, Any]] = field(default_factory=dict)

    @classmethod
    def load(cls, root: Path) -> Pack:
        pack = cls(root)
        for path in sorted(root.rglob("quiver.yaml")):
            if is_hidden(path.relative_to(root)):
                continue
            loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
            pack.manifests[path] = loaded if isinstance(loaded, dict) else {}
        return pack

    def rel(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    def files(self, artifact: Path) -> list[Path]:
        """Every file an agent may be served from one artifact: all but quiver.yaml and hidden files."""
        return [
            f
            for f in sorted(artifact.rglob("*"))
            if f.is_file() and f.name != "quiver.yaml" and not is_hidden(f.relative_to(artifact))
        ]


def manifest_errors(pack: Pack) -> list[str]:
    """Each quiver.yaml against the manifest schema, unique ids, and a skill's SKILL.md."""
    validator = Draft202012Validator(schema("manifest.schema.json"))
    errors: list[str] = []
    ids: dict[str, str] = {}
    for path, data in pack.manifests.items():
        rel = pack.rel(path)
        for err in validator.iter_errors(data):
            errors.append(f"{rel}: {'/'.join(map(str, err.absolute_path)) or '(root)'}: {err.message}")
        aid = str(data.get("id"))
        if aid in ids:
            errors.append(f"{rel}: duplicate id {aid} (also in {ids[aid]})")
        ids[aid] = rel
        kind = data.get("kind")
        if kind not in DEFAULT_ENTRY:
            continue
        entry = path.parent / str(data.get("entrypoint") or DEFAULT_ENTRY[str(kind)])
        if not entry.is_file():
            errors.append(f"{rel}: missing {entry.name}")
            continue
        if kind != "skill":
            continue
        fm = frontmatter(entry.read_text(encoding="utf-8"))
        want = aid.replace(".", "-")
        if fm.get("name") != want:
            errors.append(f"{rel}: SKILL.md name {fm.get('name')!r} != {want!r}")
        if not fm.get("description"):
            errors.append(f"{rel}: SKILL.md has no description")
    return errors


def layout_errors(pack: Pack) -> list[str]:
    """Each artifact in its kind's directory, named after its id with dots as hyphens."""
    errors: list[str] = []
    for path, data in pack.manifests.items():
        rel = path.relative_to(pack.root)
        kind = data.get("kind")
        home = KIND_DIRS.get(str(kind))
        if home is None:
            continue  # the schema reports an unknown kind
        if len(rel.parts) != 3 or rel.parts[0] != home:
            errors.append(f"{rel.as_posix()}: a {kind} belongs in {home}/<name>/quiver.yaml")
        elif rel.parts[1] != str(data.get("id")).replace(".", "-"):
            errors.append(f"{rel.as_posix()}: directory {rel.parts[1]!r} != the id with dots as hyphens")
    return errors


def dependency_errors(pack: Pack) -> list[str]:
    """Each edge A -> B: B exists in the pack and is served, its version is in A's range, it needs nothing A
    does not declare, and the graph has no cycle. Audiences are not compared: inside a pack the repository
    decides who reads (standard §1, §7)."""
    by_id = {str(d.get("id")): d for d in pack.manifests.values()}

    def listed(data: Mapping[str, Any], key: str) -> list[Any]:
        value = data.get(key)
        return list(value) if isinstance(value, list) else []

    def status(data: Mapping[str, Any]) -> object:
        lifecycle = data.get("lifecycle")
        return lifecycle.get("status") if isinstance(lifecycle, dict) else None

    errors: list[str] = []
    graph: dict[str, list[str]] = {}
    for aid, data in sorted(by_id.items()):
        for dep in listed(data, "dependencies"):
            if not isinstance(dep, dict):
                continue  # the schema reports it
            bid, spec = str(dep.get("id")), str(dep.get("range"))
            edge = f"{aid} -> {bid}"
            target = by_id.get(bid)
            if target is None:
                errors.append(f"{edge}: unknown dependency")
                continue
            graph.setdefault(aid, []).append(bid)
            if status(data) not in SERVED_STATUSES:
                continue  # an unserved artifact is not part of the release yet
            if status(target) not in SERVED_STATUSES:
                errors.append(f"{edge}: dependency is {status(target)}, not served")
            try:
                if not satisfies(str(target.get("version")), spec):
                    errors.append(f"{edge}: version {target.get('version')} is not in range {spec!r}")
            except ValueError:
                errors.append(f"{edge}: range {spec!r} is not understood")
            extra = sorted(map(str, set(listed(target, "requires")) - set(listed(data, "requires"))))
            if extra:
                errors.append(f"{edge}: dependency requires {', '.join(extra)}, which {aid} does not")
    errors += [f"dependency cycle: {' -> '.join(cycle)}" for cycle in cycles(graph)]
    return errors


def reference_errors(pack: Pack) -> list[str]:
    """Skill references that are not skills of this pack, and Markdown links that leave their artifact."""
    skills = {p.parent.name for p, d in pack.manifests.items() if d.get("kind") == "skill"}
    errors: list[str] = []
    for path in pack.manifests:
        artifact = path.parent
        for md in sorted(artifact.rglob("*.md")):
            if is_hidden(md.relative_to(artifact)):
                continue
            rel, text = pack.rel(md), md.read_text(encoding="utf-8")
            for name in sorted(skill_references(text) - skills):
                errors.append(f"{rel}: /{name} is not a skill in this pack")
            for link in sorted(set(MD_LINK.findall(text))):
                target = (md.parent / link).resolve()
                if artifact.resolve() not in target.parents or not target.is_file():
                    errors.append(f"{rel}: link {link} does not resolve to a file in this artifact")
    return errors


def budget_errors(pack: Pack) -> list[str]:
    """Cards and main documents over their budgets, measured as an agent receives them."""
    errors: list[str] = []
    for path, data in pack.manifests.items():
        card = data.get("card")
        if isinstance(card, str) and tokens(card) > CARD_BUDGET:
            errors.append(f"{pack.rel(path)}: card is {tokens(card)} tokens, over the {CARD_BUDGET} budget")
        entry = str(data.get("entrypoint") or DEFAULT_ENTRY.get(str(data.get("kind")), ""))
        main = path.parent / entry
        if not entry or not main.is_file():
            continue  # a missing entrypoint is reported by manifest_errors
        size = tokens(served_body(entry, main.read_text(encoding="utf-8")))
        if data.get("kind") == "memory" and size > MEMORY_BUDGET:
            errors.append(
                f"{pack.rel(main)}: memory is {size} tokens, over the {MEMORY_BUDGET} budget; "
                "a memory holds one ruling or lesson, a longer text is a resource"
            )
        elif size > MAIN_BUDGET:
            errors.append(
                f"{pack.rel(main)}: main document is {size} tokens, over the {MAIN_BUDGET} budget; "
                "keep every step and MUST, move explanation to a supporting file"
            )
    return errors


def frontmatter_errors(pack: Pack) -> list[str]:
    errors: list[str] = []
    for md in sorted(pack.root.rglob("*.md")):
        if is_hidden(md.relative_to(pack.root)):
            continue
        try:
            frontmatter(md.read_text(encoding="utf-8"))
        except yaml.YAMLError as e:
            errors.append(f"{pack.rel(md)}: bad frontmatter: {str(e).splitlines()[0]}")
    return errors


def forbidden_name_errors(pack: Pack, names: Iterable[str]) -> list[str]:
    """Names the pack must not carry, in any served file or served manifest field."""
    patterns = {name: name_pattern(name) for name in names}
    if not patterns:
        return []
    errors: list[str] = []
    for path, data in pack.manifests.items():
        texts = [(f"{pack.rel(path)} {f}", " ".join(strings(data.get(f)))) for f in SERVED_MANIFEST_FIELDS]
        texts += [(pack.rel(f), f.read_text(encoding="utf-8", errors="replace")) for f in pack.files(path.parent)]
        for where, text in texts:
            for name, pattern in patterns.items():
                if hit := pattern.search(text):
                    errors.append(f"{where}: carries the forbidden name {name!r} ({hit.group(0)!r})")
    return errors


# Pack media (standard §3, since 1.1): kind -> (formats allowed, largest size in bytes).
MEDIA_RULES = {
    "icon": (frozenset({"svg", "png"}), 64 * 1024),
    "banner": (frozenset({"png", "jpeg", "webp"}), 512 * 1024),
}
ICON_MIN_PX = 256
BANNER_PX = (1200, 630)
# What an SVG must not hold: scripts, event handlers, or references to anything outside the file.
SVG_UNSAFE = re.compile(
    r"<\s*script|<\s*foreignObject|\son[a-z]+\s*=|(?:xlink:)?href\s*=\s*[\"'](?!#)|url\(\s*[\"']?(?!#)|@import",
    re.IGNORECASE,
)
ACCENT_MIN_CONTRAST = 3.0  # white text on an accent button: WCAG 2.2's minimum for large text and UI components


def contrast_with_white(accent: str) -> float:
    """WCAG 2.2 contrast ratio of `#rrggbb` against white, from 1 (white) to 21 (black)."""

    def linear(channel: str) -> float:
        c = int(channel, 16) / 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (linear(accent[i : i + 2]) for i in (1, 3, 5))
    return 1.05 / (0.2126 * r + 0.7152 * g + 0.0722 * b + 0.05)


SVG_VIEWBOX = re.compile(r"viewBox\s*=\s*[\"']\s*[-\d.]+[\s,]+[-\d.]+[\s,]+([\d.]+)[\s,]+([\d.]+)\s*[\"']")


def image_format(head: bytes) -> str | None:
    """The image format from a file's first bytes, never its name."""
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    text = head.lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if text.startswith((b"<svg", b"<?xml")) and b"<svg" in head.lower():
        return "svg"
    return None


def raster_size(data: bytes, fmt: str) -> tuple[int, int] | None:
    """Width and height of a PNG, JPEG or WebP, read from its header; None when the header is not understood."""
    try:
        if fmt == "png":
            w, h = struct.unpack(">II", data[16:24])
            return int(w), int(h)
        if fmt == "webp":
            chunk = data[12:16]
            if chunk == b"VP8 ":
                w, h = struct.unpack("<HH", data[26:30])
                return w & 0x3FFF, h & 0x3FFF
            if chunk == b"VP8L":
                b = data[21:25]
                return 1 + (((b[1] & 0x3F) << 8) | b[0]), 1 + (
                    ((b[3] & 0xF) << 10) | (b[2] << 2) | ((b[1] & 0xC0) >> 6)
                )
            if chunk == b"VP8X":
                return 1 + int.from_bytes(data[24:27], "little"), 1 + int.from_bytes(data[27:30], "little")
            return None
        if fmt == "jpeg":
            i = 2
            while i + 9 < len(data):
                if data[i] != 0xFF:
                    return None
                marker, length = data[i + 1], struct.unpack(">H", data[i + 2 : i + 4])[0]
                if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                    h, w = struct.unpack(">HH", data[i + 5 : i + 9])
                    return int(w), int(h)
                i += 2 + length
    except (struct.error, IndexError):
        return None
    return None


def media_errors(pack: Pack) -> list[str]:
    """Each image the pack manifest's `media` names: inside media/, a file, its type, dimensions and size."""
    path = pack.root / "quiver-pack.yaml"
    loaded = yaml.safe_load(path.read_text(encoding="utf-8")) if path.is_file() else None
    media = loaded.get("media") if isinstance(loaded, dict) else None
    if not isinstance(media, dict):
        return []  # absent, or the schema reports it
    errors: list[str] = []
    accent = media.get("accent")
    if isinstance(accent, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", accent):
        ratio = contrast_with_white(accent)
        if ratio < ACCENT_MIN_CONTRAST:
            errors.append(
                f"quiver-pack.yaml: media/accent {accent}: white text on it has contrast {ratio:.1f}:1, "
                f"under {ACCENT_MIN_CONTRAST:.0f}:1; choose a darker colour"
            )
    for kind, (formats, max_bytes) in MEDIA_RULES.items():
        rel = media.get(kind)
        if not isinstance(rel, str):
            continue
        where = f"quiver-pack.yaml: media/{kind} {rel}"
        file = (pack.root / rel).resolve()
        if (pack.root / "media").resolve() not in file.parents or not file.is_file() or (pack.root / rel).is_symlink():
            errors.append(f"{where}: not a file under media/")
            continue
        data = file.read_bytes()
        fmt = image_format(data[:512])
        if fmt not in formats:
            errors.append(f"{where}: is {fmt or 'not an image'}; {kind} takes {', '.join(sorted(formats))}")
            continue
        if len(data) > max_bytes:
            errors.append(f"{where}: is {len(data) // 1024} KiB, over {max_bytes // 1024} KiB")
        if fmt == "svg":
            text = data.decode("utf-8", errors="replace")
            if SVG_UNSAFE.search(text):
                errors.append(f"{where}: an SVG may not hold scripts, event handlers or outside references")
            box = SVG_VIEWBOX.search(text)
            if box is None or float(box.group(1)) != float(box.group(2)):
                errors.append(f"{where}: an SVG icon needs a square viewBox")
            continue
        size = raster_size(data, fmt)
        if size is None:
            errors.append(f"{where}: its dimensions cannot be read")
        elif kind == "icon" and (size[0] != size[1] or size[0] < ICON_MIN_PX):
            errors.append(f"{where}: is {size[0]} x {size[1]} px; an icon is square, at least {ICON_MIN_PX} px")
        elif kind == "banner" and size != BANNER_PX:
            errors.append(f"{where}: is {size[0]} x {size[1]} px; a banner is {BANNER_PX[0]} x {BANNER_PX[1]} px")
    return errors


def mapping(data: dict[str, Any], key: str) -> dict[str, Any]:
    """``data[key]`` when it is a mapping, else an empty one; the schema reports the wrong shape."""
    value = data.get(key)
    return value if isinstance(value, dict) else {}


def memories(pack: Pack) -> dict[str, tuple[Path, dict[str, Any]]]:
    """The pack's memories by id, with their manifest paths."""
    return {str(d.get("id")): (p, d) for p, d in pack.manifests.items() if d.get("kind") == "memory"}


def memory_errors(pack: Pack) -> list[str]:
    """Superseding is symmetric and authority does not escalate (standard §2 "Memories")."""
    errors: list[str] = []
    mems = memories(pack)
    for mid, (path, data) in mems.items():
        block = mapping(data, "memory")
        for old in block.get("supersedes") or []:
            where = f"{pack.rel(path)}: supersedes {old}"
            if old not in mems:
                errors.append(f"{where}, which is not a memory in this pack")
                continue
            old_data = mems[old][1]
            lifecycle = mapping(old_data, "lifecycle")
            if lifecycle.get("status") not in ("deprecated", "retired"):
                errors.append(f"{where}, which is still {lifecycle.get('status')}; make it deprecated or retired")
            if lifecycle.get("replaced_by") != mid:
                errors.append(f"{where}, whose lifecycle.replaced_by is not {mid}")
            old_block = mapping(old_data, "memory")
            if old_block.get("authority") == "user" and block.get("authority") != "user":
                errors.append(f"{where}, which the user decided; only the user supersedes it")
    return errors


def memory_warnings(pack: Pack, today: dt.date | None = None) -> list[str]:
    """Published facts past their review date. A warning, never an error: a tag checks the same on any day."""
    today = today or dt.date.today()
    found: list[str] = []
    for path, data in memories(pack).values():
        block = mapping(data, "memory")
        lifecycle = mapping(data, "lifecycle")
        if block.get("type") != "fact" or lifecycle.get("status") != "published":
            continue
        try:
            due = dt.date.fromisoformat(str(block.get("review_by")))
        except ValueError:
            continue  # the schema reports a missing or malformed review_by
        if due < today:
            found.append(f"{pack.rel(path)}: a fact past its review_by {due.isoformat()}; check it again")
    return found


def warnings(root: Path, today: dt.date | None = None) -> list[str]:
    """What the pack check reports without failing: today, overdue facts."""
    return memory_warnings(Pack.load(root), today)


def pack_errors(pack: Pack, tag: str | None) -> list[str]:
    """The pack manifest, the required files, the lock file, and with a release tag: version and changelog."""
    path = pack.root / "quiver-pack.yaml"
    if not path.is_file():
        return ["quiver-pack.yaml: missing; a pack needs its manifest at the repository root"]
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    data: dict[str, Any] = loaded if isinstance(loaded, dict) else {}
    errors = [
        f"quiver-pack.yaml: {'/'.join(map(str, e.absolute_path)) or '(root)'}: {e.message}"
        for e in Draft202012Validator(schema("pack.schema.json")).iter_errors(data)
    ]
    card = data.get("card")
    if isinstance(card, str) and tokens(card) > CARD_BUDGET:
        errors.append(f"quiver-pack.yaml: card is {tokens(card)} tokens, over the {CARD_BUDGET} budget")
    errors += [f"{name}: missing" for name in ("README.md", "CHANGELOG.md") if not (pack.root / name).is_file()]
    if data.get("dependencies") and not (pack.root / "quiver-pack.lock").is_file():
        errors.append("quiver-pack.lock: missing; a pack with dependencies pins them there")
    version = str(data.get("version"))
    if tag is not None:
        m = RELEASE_TAG.match(tag)
        if not m:
            errors.append(f"tag {tag!r}: a release tag is vX.Y.Z")
        elif m.group(1) != version:
            errors.append(f"tag {tag}: quiver-pack.yaml version is {version}")
    changelog = pack.root / "CHANGELOG.md"
    if changelog.is_file():
        heading = rf"^##\s+\[?v?{re.escape(version)}\]?(.*)$"
        entry = re.search(heading, changelog.read_text(encoding="utf-8"), re.MULTILINE)
        if entry is None:
            errors.append(f"CHANGELOG.md: no entry for {version}")
        elif tag is not None and "unreleased" in entry.group(1).lower():
            errors.append(f"CHANGELOG.md: the {version} entry is still unreleased; date it before tagging")
    return errors


def check(
    root: Path,
    tag: str | None = None,
    forbidden_names: Iterable[str] = (),
) -> tuple[int, list[str]]:
    """Every rule on the pack at ``root``: the number of artifacts and the messages, pack rules first."""
    pack = Pack.load(root)
    errors = pack_errors(pack, tag)
    errors += manifest_errors(pack)
    errors += layout_errors(pack)
    errors += dependency_errors(pack)
    errors += reference_errors(pack)
    errors += budget_errors(pack)
    errors += forbidden_name_errors(pack, forbidden_names)
    errors += frontmatter_errors(pack)
    errors += media_errors(pack)
    errors += memory_errors(pack)
    return len(pack.manifests), errors
