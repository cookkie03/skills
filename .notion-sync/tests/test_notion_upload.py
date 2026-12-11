from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


SYNC_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SYNC_DIR))

os.environ["NOTION_API_TOKEN"] = "test-token"
os.environ["NOTION_DATABASE_ID"] = "test-database"
os.environ["NOTION_DATA_SOURCE_ID"] = "test-data-source"

import sync_notion


class UploadResponse:
    status_code = 200
    ok = True
    headers: dict[str, str] = {}
    text = ""

    @staticmethod
    def json() -> dict[str, str]:
        return {"status": "uploaded"}


class FileUploadTests(unittest.TestCase):
    def test_large_archive_links_to_github_instead_of_exceeding_plan_limit(self) -> None:
        entry = {
            "archive": b"x" * (sync_notion.MAX_NOTION_FREE_FILE_BYTES + 1),
            "path": "third_party/owner/repository/skill/SKILL.md",
            "supporting_files_url": "https://github.com/owner/repository/tree/main/skill",
        }

        with patch.object(sync_notion, "file_upload") as file_upload:
            values = sync_notion.supporting_file_values(entry)

        self.assertEqual(
            values,
            [{
                "type": "external",
                "external": {"url": entry["supporting_files_url"]},
                "name": "Supporting files on GitHub",
            }],
        )
        file_upload.assert_not_called()

    def test_small_archive_keeps_single_part_upload(self) -> None:
        with (
            patch.object(sync_notion, "api") as api,
            patch.object(
                sync_notion.requests,
                "post",
                return_value=UploadResponse(),
            ) as post,
        ):
            api.return_value = {
                "id": "upload-id",
                "upload_url": "https://upload.example",
            }

            sync_notion.file_upload(b"small", "small.zip")

        self.assertEqual(api.call_args.kwargs["json"]["mode"], "single_part")
        self.assertEqual(post.call_count, 1)
