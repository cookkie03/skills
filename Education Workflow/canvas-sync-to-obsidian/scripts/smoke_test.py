#!/usr/bin/env python3
"""Self-contained smoke test for audit_vault.py (stdlib only, no pytest required)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
AUDIT_SCRIPT = SCRIPT_DIR / "audit_vault.py"
PYTHON = sys.executable

passed = 0
failed = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS  {name}")
    else:
        failed += 1
        print(f"  FAIL  {name} {detail}")


def run_audit(root: Path, snapshot: Path | None = None, panopto: Path | None = None, strict: bool = False) -> tuple[int, dict]:
    cmd = [PYTHON, str(AUDIT_SCRIPT), "--root", str(root), "--no-audio"]
    if snapshot:
        cmd += ["--canvas-snapshot", str(snapshot)]
    if panopto:
        cmd += ["--panopto-inventory", str(panopto)]
    if strict:
        cmd += ["--strict"]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        data = {}
    return proc.returncode, data


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="audit-smoke-"))
    try:
        course = tmp / "2 - Machine Learning" / "Materials" / "Week 1 - Intro"
        course.mkdir(parents=True)

        note = course / "Week 1 materials.md"
        note.write_text(
            "---\nsource: https://tilburguniversity.instructure.com/courses/21834/pages/week-1\n---\n"
            "# Week 1\n\n"
            "- [[1_intro.pdf]]\n"
            "- [[1_intro.ipynb]]\n"
            "- [[Lecture 01 [11111111-1111-1111-1111-111111111111].m4a]]\n"
            "- [[missing-link.pdf]]\n"
            "- [Canvas page](https://tilburguniversity.instructure.com/courses/21834/pages/week-1)\n"
            "- [External reading](https://example.com/paper.pdf)\n"
            "- [Quiz](https://tilburguniversity.instructure.com/courses/21834/quizzes/999)\n"
            "- [Notion](https://tilburg.notion.site/abc123)\n",
            encoding="utf-8",
        )

        (course / "1_intro.pdf").write_bytes(b"%PDF-1.4 fake pdf content")
        (course / "1_intro.ipynb").write_text(json.dumps({"cells": [], "metadata": {}, "nbformat": 4, "nbformat_minor": 5}), encoding="utf-8")
        (course / "Lecture 01 [11111111-1111-1111-1111-111111111111].m4a").write_bytes(b"\x00" * 128)
        (course / "bad.pdf").write_bytes(b"NOTAPDF")
        (course / "empty.ipynb").write_bytes(b"")
        (course / "extract_text_extract.md").write_text("bad artifact", encoding="utf-8")

        # duplicate name to trigger ambiguous wikilink
        other = tmp / "2 - Machine Learning" / "Materials" / "Week 2"
        other.mkdir(parents=True)
        (other / "1_intro.pdf").write_bytes(b"%PDF-1.4 duplicate")
        (other / "dup note.md").write_text("- [[1_intro.pdf]]\n", encoding="utf-8")

        snapshot = tmp / "snapshot.json"
        snapshot.write_text(json.dumps({
            "courses": [{
                "id": 21834,
                "name": "Machine Learning",
                "files": [
                    {"id": 1, "display_name": "1_intro.pdf", "size": len(b"%PDF-1.4 fake pdf content"), "module": "Week 1"},
                    {"id": 2, "display_name": "new_missing_file.pdf", "size": 1234, "module": "Week 1"},
                    {"id": 3, "display_name": "bad.pdf", "size": 99999, "module": "Week 1"},
                ],
                "pages": [
                    {"title": "Week 1", "html_url": "https://tilburguniversity.instructure.com/courses/21834/pages/week-1", "depth": 0},
                    {"title": "Unsynced page", "html_url": "https://tilburguniversity.instructure.com/courses/21834/pages/unsynced", "depth": 1},
                ],
                "announcements": [
                    {"id": 10, "title": "Brand new announcement", "html_url": "https://tilburguniversity.instructure.com/courses/21834/discussion_topics/10", "posted_at": "2026-12-03T00:00:00Z"},
                ],
                "quizzes": [
                    {"title": "Quiz 1", "url": "https://tilburguniversity.instructure.com/courses/21834/quizzes/999"},
                ],
                "external_links": [
                    {"url": "https://example.com/paper.pdf", "title": "External reading", "from_page": "Week 1"},
                ],
            }]
        }), encoding="utf-8")

        panopto = tmp / "panopto.json"
        panopto.write_text(json.dumps({
            "items": [
                {"id": "11111111-1111-1111-1111-111111111111", "title": "Lecture 01", "course": "Machine Learning", "duration_sec": 0},
                {"id": "22222222-2222-2222-2222-222222222222", "title": "Lecture 02 missing", "course": "Machine Learning", "duration_sec": 3600},
            ]
        }), encoding="utf-8")

        print("== audit_vault.py smoke test ==")

        # 1. local only
        code, data = run_audit(tmp)
        check("local audit runs", code == 0, f"exit {code}")
        check("counts files", data.get("total_files", 0) >= 8, json.dumps(data))
        check("detects broken wikilink", data.get("wikilink_issues", 0) >= 1, json.dumps(data))
        check("detects ambiguous wikilink", data.get("ambiguous_wikilinks", 0) >= 1, json.dumps(data))
        check("extracts urls", data.get("extracted_urls", 0) >= 4, json.dumps(data))
        check("detects policy issues (bad pdf, empty ipynb, text extract)", data.get("policy_issues", 0) >= 3, json.dumps(data))

        # 2. canvas snapshot diff
        code, data = run_audit(tmp, snapshot=snapshot)
        canvas = data.get("canvas", {})
        check("matches existing file", canvas.get("matched_files") == 1, json.dumps(canvas))
        check("flags missing file", canvas.get("missing_files") == 1, json.dumps(canvas))
        check("flags size mismatch", canvas.get("size_mismatches") == 1, json.dumps(canvas))
        check("matches page via source frontmatter", canvas.get("matched_pages") == 1, json.dumps(canvas))
        check("flags missing page", canvas.get("missing_pages") == 1, json.dumps(canvas))
        check("flags missing announcement", canvas.get("missing_announcements") == 1, json.dumps(canvas))
        check("reports skipped quiz", canvas.get("skipped_quizzes") == 1, json.dumps(canvas))
        check("reports external notice", canvas.get("external_notices") == 1, json.dumps(canvas))

        # 3. panopto diff
        code, data = run_audit(tmp, panopto=panopto)
        pan = data.get("panopto", {})
        check("does not verify audio without duration", pan.get("verified") == 0 and pan.get("unverified") == 1, json.dumps(pan))
        check("flags missing recording", pan.get("missing") == 1, json.dumps(pan))

        # 4. strict mode fails on issues
        code, data = run_audit(tmp, snapshot=snapshot, panopto=panopto, strict=True)
        check("strict mode exits 1 on failures", code == 1, f"exit {code}")

        # 5. clean vault passes strict
        clean = tmp / "clean"
        cdir = clean / "Grow" / "Materials" / "Chapter 1"
        cdir.mkdir(parents=True)
        (cdir / "note.md").write_text("# Note\n\n- [[doc.pdf]]\n", encoding="utf-8")
        (cdir / "doc.pdf").write_bytes(b"%PDF-1.4 ok")
        code, data = run_audit(clean, strict=True)
        check("clean vault passes strict", code == 0, f"exit {code} {json.dumps(data)}")

        print(f"\n{passed} passed, {failed} failed")
        return 0 if failed == 0 else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
