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
    def test_large_archive_uses_multipart_and_completes_upload(self) -> None:
        archive = b"x" * (sync_notion.MAX_ARCHIVE_BYTES + 1)

        with (
            patch.object(sync_notion, "api") as api,
            patch.object(
                sync_notion.requests,
                "post",
                return_value=UploadResponse(),
            ) as post,
        ):
            api.side_effect = lambda method, path, **kwargs: (
                {"id": "upload-id", "upload_url": "https://upload.example"}
                if path == "/file_uploads"
                else {}
            )

            upload_id = sync_notion.file_upload(archive, "large.zip")

        self.assertEqual(upload_id, "upload-id")
        self.assertEqual(
            api.call_args_list[0].kwargs["json"],
            {
                "mode": "multi_part",
                "number_of_parts": 3,
                "filename": "large.zip",
                "content_type": "application/zip",
            },
        )
        self.assertEqual(
            [call.kwargs["data"]["part_number"] for call in post.call_args_list],
            ["1", "2", "3"],
        )
        self.assertEqual(
            sum(
                len(call.kwargs["files"]["file"][1])
                for call in post.call_args_list
            ),
            len(archive),
        )
        self.assertEqual(
            api.call_args_list[-1].args,
            ("POST", "/file_uploads/upload-id/complete"),
        )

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
        self.assertIsNone(post.call_args.kwargs["data"])
