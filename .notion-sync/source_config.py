#!/usr/bin/env python3
"""Read the human-maintained third-party skill list from others.md."""
from __future__ import annotations

import re
import shlex
from pathlib import Path, PurePosixPath


ROOT = Path(__file__).resolve().parents[1]
SOURCES_FILE = ROOT / "others.md"
SEGMENT = re.compile(r"^[A-Za-z0-9._-]+$")


def parse_sources(contents: str) -> list[dict[str, str]]:
    sources = []
    seen = set()

    for line_number, raw_line in enumerate(contents.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue

        try:
            parts = shlex.split(line)
        except ValueError as exc:
            raise ValueError(f"others.md:{line_number}: {exc}") from exc

        repo_path = parts.pop(0)
        path_parts = repo_path.split("/")
        if len(path_parts) < 2 or any(
            not SEGMENT.fullmatch(part) or part in {".", ".."}
            for part in path_parts
        ):
            raise ValueError(
                f"others.md:{line_number}: expected owner/repo[/subpath], "
                f"got {repo_path!r}"
            )

        skill = ""
        if parts:
            if (
                len(parts) != 2
                or parts[0] != "--skill"
                or not SEGMENT.fullmatch(parts[1])
            ):
                raise ValueError(
                    f"others.md:{line_number}: expected optional '--skill <name>'"
                )
            skill = parts[1]

        owner, repository, *subpath_parts = path_parts
        repo_key = f"{owner.casefold()}/{repository.casefold()}"
        if repo_key in seen:
            raise ValueError(
                f"others.md:{line_number}: duplicate repository {owner}/{repository}; "
                "combine its selection into one entry"
            )
        seen.add(repo_key)

        sources.append({
            "id": f"third_party:{owner}/{repository}",
            "label": f"{owner}/{repository}",
            "owner": owner,
            "repository": repository,
            "repo": f"https://github.com/{owner}/{repository}.git",
            "subpath": "/".join(subpath_parts),
            "skill": skill,
            "destination": f"third_party/{owner}/{repository}",
        })

    if not sources:
        raise ValueError("others.md contains no third-party skill sources.")
    return sources


def load_sources() -> list[dict[str, str]]:
    return parse_sources(SOURCES_FILE.read_text(encoding="utf-8"))


def source_sync_ids(
    source_id: str,
    skill_directories: list[str],
    root_skill_name: str,
) -> dict[str, str]:
    names = [
        PurePosixPath(directory).name or root_skill_name
        for directory in skill_directories
    ]
    name_counts = {name: names.count(name) for name in set(names)}
    return {
        directory: (
            f"github-skills:{source_id}:"
            f"{directory if name_counts[name] > 1 else name}"
        )
        for directory, name in zip(skill_directories, names)
    }
