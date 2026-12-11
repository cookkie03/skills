from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


SYNC_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SYNC_DIR))

from source_config import parse_sources, source_sync_ids
import sync_upstreams


class ParseSourcesTests(unittest.TestCase):
    def test_parses_repository_subpath_and_optional_skill(self) -> None:
        source, = parse_sources(
            "owner/repository/path/to/skills --skill example-skill\n"
        )

        self.assertEqual(source["repo"], "https://github.com/owner/repository.git")
        self.assertEqual(source["subpath"], "path/to/skills")
        self.assertEqual(source["skill"], "example-skill")

    def test_rejects_duplicate_repositories_and_url_syntax(self) -> None:
        with self.assertRaisesRegex(ValueError, "duplicate repository"):
            parse_sources("owner/repository\nOWNER/REPOSITORY --skill example\n")

        with self.assertRaisesRegex(ValueError, "expected owner/repo"):
            parse_sources("https://github.com/owner/repository\n")

    def test_disambiguates_duplicate_skill_folder_names_without_changing_unique_ids(self) -> None:
        ids = source_sync_ids(
            "third_party:owner/repository",
            ["graphify", "skills/graphify", "separate-skill"],
            "repository",
        )

        self.assertEqual(ids["separate-skill"], "github-skills:third_party:owner/repository:separate-skill")
        self.assertNotEqual(ids["graphify"], ids["skills/graphify"])
        self.assertTrue(ids["skills/graphify"].endswith(":skills/graphify"))


class RefreshSourceTests(unittest.TestCase):
    def test_preserves_existing_notion_source_identity(self) -> None:
        source = {
            "id": "third_party:owner/repository",
            "repo": "https://github.com/owner/repository.git",
            "destination": "third_party/owner/repository",
        }
        previous = [{
            "id": "third_party:legacy-owner/legacy-repository",
            "repo": "https://github.com/owner/repository",
            "destination": "third_party/legacy-owner/legacy-repository",
        }]

        sync_upstreams.preserve_existing_identity([source], previous)

        self.assertEqual(source["id"], previous[0]["id"])
        self.assertEqual(source["destination"], previous[0]["destination"])

    def test_refreshes_only_selected_skill_and_support_files(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            upstream = temp / "upstream"
            upstream.mkdir()
            subprocess.run(["git", "init", "-b", "main"], cwd=upstream, check=True)
            subprocess.run(
                ["git", "config", "user.name", "Test"],
                cwd=upstream,
                check=True,
            )
            subprocess.run(
                ["git", "config", "user.email", "test@example.invalid"],
                cwd=upstream,
                check=True,
            )
            subprocess.run(
                ["git", "config", "commit.gpgsign", "false"],
                cwd=upstream,
                check=True,
            )
            for name in ("keep", "skip"):
                skill_dir = upstream / "skills" / name
                skill_dir.mkdir(parents=True)
                (skill_dir / "SKILL.md").write_text(f"# {name}\n", encoding="utf-8")
                (skill_dir / "reference.txt").write_text(name, encoding="utf-8")
            fixture_skill = upstream / "testdata" / "golden" / "fixture" / "keep"
            fixture_skill.mkdir(parents=True)
            (fixture_skill / "SKILL.md").write_text("# test fixture\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=upstream, check=True)
            subprocess.run(
                ["git", "-c", "commit.gpgsign=false", "commit", "-m", "add test skills"],
                cwd=upstream,
                check=True,
            )

            source = {
                "id": "third_party:owner/repository",
                "repository": "repository",
                "repo": str(upstream),
                "subpath": "",
                "skill": "keep",
                "destination": "third_party/owner/repository",
            }
            target_root = temp / "target"
            with patch.object(sync_upstreams, "ROOT", target_root):
                count, branch = sync_upstreams.sync_source(source)

            mirror = target_root / source["destination"]
            self.assertEqual(count, 1)
            self.assertEqual(branch, "main")
            self.assertTrue((mirror / "keep" / "SKILL.md").is_file())
            self.assertTrue((mirror / "keep" / "reference.txt").is_file())
            self.assertFalse((mirror / "skip").exists())


if __name__ == "__main__":
    unittest.main()
