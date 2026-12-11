#!/usr/bin/env python3
"""Refresh third-party skills selected in others.md."""
from __future__ import annotations

import json
import posixpath
import shutil
import subprocess
import tempfile
from pathlib import Path, PurePosixPath
from urllib.parse import urlparse

from source_config import load_sources


ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / ".notion-sync" / "upstreams-manifest.json"
IGNORED_SKILL_PATH_PARTS = {
    ".git", "__pycache__", "test", "tests", "testdata", "__tests__",
}


def run(
    command: list[str],
    *,
    cwd: Path | None = None,
    input_text: str | None = None,
    capture_output: bool = False,
) -> subprocess.CompletedProcess:
    return subprocess.run(
        command,
        check=True,
        cwd=cwd,
        input=input_text,
        text=True,
        capture_output=capture_output,
    )


def find_skill_file(skill_dir: Path) -> Path | None:
    if not skill_dir.is_dir() or skill_dir.is_symlink():
        return None
    for item in sorted(skill_dir.iterdir()):
        if item.is_file() and not item.is_symlink() and item.name.casefold() == "skill.md":
            return item
    return None


def copy_skill_tree(source_dir: Path, target_dir: Path) -> None:
    target_dir.mkdir(parents=True, exist_ok=True)
    for item in source_dir.rglob("*"):
        if item.is_symlink():
            continue
        relative = item.relative_to(source_dir)
        if any(part in {".git", "__pycache__"} for part in relative.parts):
            continue
        if item.name == ".DS_Store":
            continue
        destination = target_dir / relative
        if item.is_dir():
            destination.mkdir(parents=True, exist_ok=True)
        elif item.is_file():
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, destination)


def managed_destination(value: str) -> Path:
    base = (ROOT / "third_party").resolve()
    target = (ROOT / value).resolve()
    try:
        relative = target.relative_to(base)
    except ValueError as exc:
        raise RuntimeError(
            f"Managed destination must be inside third_party/: {value}"
        ) from exc
    if not relative.parts:
        raise RuntimeError("A source cannot own the third_party/ root itself.")
    return target


def normalize_repo_url(value: str) -> str:
    parsed = urlparse(value)
    path = parsed.path.removesuffix(".git").strip("/")
    return f"{(parsed.hostname or '').casefold()}/{path.casefold()}"


def preserve_existing_identity(sources: list[dict], previous: list[dict]) -> None:
    old_by_repo: dict[str, dict | None] = {}
    for item in previous:
        key = normalize_repo_url(item.get("repo", ""))
        if not key:
            continue
        old_by_repo[key] = item if key not in old_by_repo else None

    for source in sources:
        old = old_by_repo.get(normalize_repo_url(source["repo"]))
        if old:
            source["id"] = old.get("id", source["id"])
            source["destination"] = old.get("destination", source["destination"])


def discover_skill_directories(checkout: Path, source: dict) -> list[PurePosixPath]:
    result = run(
        ["git", "-C", str(checkout), "ls-tree", "-r", "--name-only", "HEAD"],
        capture_output=True,
    )
    subpath = source["subpath"].strip("/")
    skill_dirs = set()
    for raw_path in result.stdout.splitlines():
        skill_file = PurePosixPath(raw_path)
        if skill_file.name.casefold() != "skill.md":
            continue
        if any(part.casefold() in IGNORED_SKILL_PATH_PARTS for part in skill_file.parts):
            continue
        skill_dir = skill_file.parent
        directory = skill_dir.as_posix()
        if subpath and directory != subpath and not directory.startswith(subpath + "/"):
            continue
        skill_name = skill_dir.name or source["repository"]
        if source["skill"] and skill_name.casefold() != source["skill"].casefold():
            continue
        skill_dirs.add(skill_dir)

    if not skill_dirs:
        selection = source["subpath"] or "the repository"
        if source["skill"]:
            selection += f" (skill {source['skill']})"
        raise RuntimeError(f"{source['id']}: no SKILL.md found in {selection}.")
    return sorted(skill_dirs, key=lambda item: item.as_posix())


def mirror_relative_path(
    skill_dir: PurePosixPath,
    skill_dirs: list[PurePosixPath],
    source: dict,
) -> Path:
    if source["subpath"]:
        base = PurePosixPath(source["subpath"])
    else:
        common = PurePosixPath(posixpath.commonpath(
            [item.as_posix() for item in skill_dirs]
        ))
        base = common.parent if common in skill_dirs else common

    relative = skill_dir.relative_to(base)
    if relative == PurePosixPath("."):
        relative = PurePosixPath(skill_dir.name or source["repository"])
    return Path(*relative.parts)


def sync_source(source: dict) -> tuple[int, str]:
    destination = managed_destination(source["destination"])
    with tempfile.TemporaryDirectory(prefix="skills-upstream-") as temp:
        checkout = Path(temp) / "checkout"
        stage = Path(temp) / "stage"
        # actions/checkout stores its token as a repository-local Git extraheader.
        run([
            "git", "clone", "--depth", "1", "--filter=blob:none",
            "--sparse", "--single-branch", source["repo"], str(checkout),
        ], cwd=Path(temp))

        skill_dirs = discover_skill_directories(checkout, source)
        sparse_paths = "\n".join(item.as_posix() for item in skill_dirs)
        run(
            ["git", "-C", str(checkout), "sparse-checkout", "set", "--stdin"],
            input_text=sparse_paths,
        )

        for skill_dir in skill_dirs:
            source_dir = checkout / Path(*skill_dir.parts)
            if not find_skill_file(source_dir):
                raise RuntimeError(
                    f"{source['id']}: selected skill disappeared during checkout: "
                    f"{skill_dir.as_posix()}"
                )
            target = stage / mirror_relative_path(skill_dir, skill_dirs, source)
            copy_skill_tree(source_dir, target)

        skill_files = [
            path for path in stage.rglob("*")
            if path.is_file() and path.name.casefold() == "skill.md"
        ]
        if not skill_files:
            raise RuntimeError(f"{source['id']}: selected skills produced no SKILL.md files.")

        if destination.exists():
            shutil.rmtree(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(stage, destination)
        branch = run(
            ["git", "-C", str(checkout), "branch", "--show-current"],
            capture_output=True,
        ).stdout.strip()

    print(
        f"{source['id']}: refreshed {len(skill_files)} skill(s) into "
        f"{source['destination']}."
    )
    return len(skill_files), branch


def main() -> None:
    sources = load_sources()
    try:
        previous_data = json.loads(MANIFEST.read_text(encoding="utf-8"))
    except FileNotFoundError:
        previous_data = {"sources": []}
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Invalid upstream manifest: {exc}") from exc

    previous = previous_data.get("sources", [])
    preserve_existing_identity(sources, previous)
    ids = [source["id"] for source in sources]
    destinations = [source["destination"] for source in sources]
    if len(ids) != len(set(ids)):
        raise RuntimeError("Duplicate upstream source IDs.")
    if len(destinations) != len(set(destinations)):
        raise RuntimeError("Duplicate upstream destinations.")

    current_destinations = {
        str(managed_destination(source["destination"]))
        for source in sources
    }
    ordered_destinations = sorted(current_destinations)
    for index, destination in enumerate(ordered_destinations):
        for other in ordered_destinations[index + 1:]:
            if other.startswith(destination + "/"):
                raise RuntimeError(
                    f"Overlapping upstream destinations are not allowed: "
                    f"{destination} and {other}"
                )

    refreshed_sources = []
    total = 0
    for source in sources:
        count, branch = sync_source(source)
        total += count
        refreshed_sources.append({
            "id": source["id"],
            "label": source["label"],
            "repo": source["repo"],
            "branch": branch,
            "subpath": source["subpath"],
            "skill": source["skill"],
            "destination": source["destination"],
        })

    for old_source in previous:
        old_destination = old_source.get("destination")
        if not old_destination:
            continue
        old_path = managed_destination(old_destination)
        old_resolved = str(old_path)
        if old_resolved in current_destinations:
            continue
        for active_destination in current_destinations:
            if (
                active_destination.startswith(old_resolved + "/")
                or old_resolved.startswith(active_destination + "/")
            ):
                raise RuntimeError(
                    "An old mirror overlaps a currently configured destination. "
                    "Move the destination manually before syncing: "
                    f"{old_destination} vs {active_destination}"
                )
        if old_path.exists():
            shutil.rmtree(old_path)
            print(
                f"Removed upstream mirror no longer listed in others.md: "
                f"{old_destination}"
            )

    MANIFEST.write_text(
        json.dumps(
            {"version": 1, "sources": refreshed_sources},
            indent=2,
            ensure_ascii=False,
        ) + "\n",
        encoding="utf-8",
    )
    print(
        f"Third-party refresh complete: {total} selected skills "
        f"across {len(sources)} sources."
    )


if __name__ == "__main__":
    main()
