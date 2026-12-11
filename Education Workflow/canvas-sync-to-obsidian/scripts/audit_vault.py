#!/usr/bin/env python3
"""Deterministic local vault + Canvas snapshot audit for Tilburg Obsidian sync."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

DEFAULT_VAULT_ROOT = Path("/Users/luca/Documents/Second-Brain/learning/tilburg-university")
FFPROBE_BIN = "/opt/homebrew/bin/ffprobe"

SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".staging_unified", ".serena", ".pytest_cache"}
AUDIO_EXTS = {".m4a", ".mp3", ".wav", ".ogg", ".aac"}
VIDEO_EXTS = {".mp4", ".mkv", ".webm", ".mov", ".avi"}

COURSE_FOLDER_HINTS = {
    21834: "2 - Machine Learning",
    22132: "2e - AI in Business",
    22169: "2 - Data Regulation & Law",
    23416: "2 - Thesis Proposal",
    22720: "Multi-Agent Systems",
    23020: "Grow",
    22823: "_Archieve/1 - Data Mining",
    21939: "_Archieve/1e - Interactive Data Transformation",
    22866: "_Archieve/1 - Programming for Data Science",
    24011: "_Archieve/1 - Statistics and Methodology",
}

FENCE_RE = re.compile(r"```.*?```|~~~.*?~~~", re.DOTALL)
OBSIDIAN_COMMENT_RE = re.compile(r"%%.*?%%", re.DOTALL)
INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
WIKILINK_RE = re.compile(r"(!?)\[\[([^\[\]\n]+)\]\]")
MD_LINK_RE = re.compile(r"(!?)\[([^\]]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
URL_RE = re.compile(r"https?://[^\s<>\"')`]+")
PANOPTO_ID_RE = re.compile(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})", re.IGNORECASE)
FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def probe_audio(path: Path, ffprobe_bin: str = FFPROBE_BIN) -> dict[str, Any]:
    if not Path(ffprobe_bin).exists():
        return {"ok": False, "error": f"ffprobe not found at {ffprobe_bin}"}
    try:
        proc = subprocess.run(
            [ffprobe_bin, "-v", "error", "-show_entries", "format=duration:stream=codec_type,codec_name", "-of", "json", str(path)],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "ffprobe timeout"}
    if proc.returncode != 0:
        return {"ok": False, "error": proc.stderr.strip() or f"exit {proc.returncode}"}
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": f"invalid ffprobe json: {exc}"}
    streams = data.get("streams") or []
    audio_streams = [s for s in streams if s.get("codec_type") == "audio"]
    dur_raw = (data.get("format") or {}).get("duration")
    try:
        duration = float(dur_raw) if dur_raw is not None else 0.0
    except ValueError:
        duration = 0.0
    ok = len(audio_streams) > 0 and duration > 0.0
    return {
        "ok": ok,
        "duration": round(duration, 3),
        "codec": audio_streams[0].get("codec_name") if audio_streams else None,
        "error": None if ok else "missing audio stream or zero duration",
    }


def strip_non_prose(text: str) -> str:
    text = FENCE_RE.sub("", text)
    text = OBSIDIAN_COMMENT_RE.sub("", text)
    text = INLINE_CODE_RE.sub("", text)
    return text


def parse_frontmatter(text: str) -> dict[str, str]:
    m = FRONTMATTER_RE.match(text)
    if not m:
        return {}
    out: dict[str, str] = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def classify_url(url: str) -> str:
    low = url.lower()
    if "instructure.com" in low:
        if "/quizzes/" in low:
            return "canvas_quiz"
        if "/pages/" in low:
            return "canvas_page"
        if "/files/" in low:
            return "canvas_file"
        if "/discussion_topics/" in low:
            return "canvas_discussion"
        if "/assignments/" in low:
            return "canvas_assignment"
        return "canvas_other"
    if "panopto" in low:
        return "panopto"
    if "notion.site" in low or "notion.so" in low:
        return "notion"
    if "drive.google.com" in low or "docs.google.com" in low:
        return "google_drive"
    return "external"


def scan_vault(root: Path, check_audio: bool = True, check_hashes: bool = True) -> dict[str, Any]:
    files: list[dict[str, Any]] = []
    by_rel: dict[str, dict[str, Any]] = {}
    by_name: dict[str, list[str]] = {}
    by_stem_md: dict[str, list[str]] = {}

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".staging"))
        for fname in sorted(filenames):
            if fname == ".DS_Store":
                continue
            fpath = Path(dirpath) / fname
            if fpath.is_symlink():
                continue
            rel = fpath.relative_to(root).as_posix()
            st = fpath.stat()
            ext = fpath.suffix.lower()
            rec: dict[str, Any] = {
                "rel": rel,
                "name": fname,
                "ext": ext,
                "size": st.st_size,
                "mtime": int(st.st_mtime),
            }
            if check_hashes and st.st_size <= 500 * 1024 * 1024:
                rec["sha256"] = sha256_file(fpath)

            # Gate 2: Integrity checks
            if st.st_size == 0 and ext in {".pdf", ".ipynb", *AUDIO_EXTS}:
                rec["integrity"] = {"ok": False, "error": "zero-byte file"}
            elif ext == ".pdf":
                with fpath.open("rb") as f:
                    hdr = f.read(5)
                ok = hdr == b"%PDF-"
                rec["integrity"] = {"ok": ok, "error": None if ok else "invalid PDF header"}
            elif ext == ".ipynb":
                try:
                    json.loads(fpath.read_text(encoding="utf-8"))
                    rec["integrity"] = {"ok": True, "error": None}
                except Exception as exc:
                    rec["integrity"] = {"ok": False, "error": f"invalid ipynb json: {exc}"}
            elif ext in AUDIO_EXTS:
                m_id = PANOPTO_ID_RE.search(fname)
                if m_id:
                    rec["panopto_id"] = m_id.group(1).lower()
                if check_audio:
                    rec["integrity"] = probe_audio(fpath)
                else:
                    rec["integrity"] = {"ok": st.st_size > 0, "error": None if st.st_size > 0 else "zero-byte audio"}
            elif ext in VIDEO_EXTS and "/Materials/" in f"/{rel}":
                rec["integrity"] = {"ok": False, "error": "residual_video_in_materials"}
            else:
                rec["integrity"] = {"ok": True, "error": None}

            files.append(rec)
            by_rel[rel.lower()] = rec
            by_name.setdefault(fname.lower(), []).append(rel)
            if ext == ".md":
                by_stem_md.setdefault(fpath.stem.lower(), []).append(rel)

    # Gate 3 & 4: Destination policy + Wikilinks + External URLs
    policy_issues: list[dict[str, Any]] = []
    wikilink_issues: list[dict[str, Any]] = []
    ambiguous_wikilinks: list[dict[str, Any]] = []
    extracted_urls: list[dict[str, Any]] = []
    markdown_sources: dict[str, str] = {}

    for rec in files:
        rel = rec["rel"]
        if rel.endswith("_text_extract.md") or rel.endswith("_transcript.md"):
            policy_issues.append({"type": "forbidden_artifact_name", "path": rel})
        if not rec["integrity"]["ok"]:
            policy_issues.append({"type": "integrity_failure", "path": rel, "error": rec["integrity"]["error"]})

        if rec["ext"] != ".md":
            continue

        fpath = root / rel
        raw = fpath.read_text(encoding="utf-8", errors="replace")
        fm = parse_frontmatter(raw)
        for key in ("source", "source_url", "url"):
            if key in fm and fm[key].startswith("http"):
                markdown_sources[fm[key]] = rel

        if "/image/" in raw and ("notion" in raw.lower() or "Materials" in rel):
            if re.search(r"!\[[^\]]*\]\([^)]*/image/[^)]*\)", raw):
                policy_issues.append({"type": "notion_proxy_image_url", "path": rel})

        prose = strip_non_prose(raw)
        rel_dir = Path(rel).parent

        for _embed, target_raw in WIKILINK_RE.findall(prose):
            target = target_raw.split("|", 1)[0].split("#", 1)[0].strip()
            if not target:
                continue
            t_low = target.lower()
            if "/" in t_low:
                cand_rel = t_low
                cand_rel_md = f"{t_low}.md" if not t_low.endswith(".md") else t_low
                if cand_rel in by_rel or cand_rel_md in by_rel:
                    continue
                rel_from_parent = (rel_dir / target).as_posix().lower()
                rel_from_parent_md = f"{rel_from_parent}.md" if not rel_from_parent.endswith(".md") else rel_from_parent
                if rel_from_parent in by_rel or rel_from_parent_md in by_rel:
                    continue
                # Try suffix match across vault
                suffix_matches = [k for k in by_rel if k.endswith("/" + cand_rel) or k.endswith("/" + cand_rel_md)]
                if len(suffix_matches) == 1:
                    continue
                if len(suffix_matches) > 1:
                    ambiguous_wikilinks.append({"source": rel, "target": target, "candidates": suffix_matches[:5]})
                    continue
                wikilink_issues.append({"source": rel, "target": target, "kind": "wikilink"})
            else:
                matches = by_name.get(t_low, []) or by_stem_md.get(t_low, [])
                if not matches:
                    wikilink_issues.append({"source": rel, "target": target, "kind": "wikilink"})
                elif len(matches) > 1:
                    ambiguous_wikilinks.append({"source": rel, "target": target, "candidates": matches[:5]})

        for _embed, _label, href in MD_LINK_RE.findall(prose):
            if href.startswith(("http://", "https://", "#", "mailto:")):
                continue
            clean = href.split("#", 1)[0].strip()
            if not clean:
                continue
            cand = Path(os.path.normpath((rel_dir / clean).as_posix())).as_posix().lower()
            if cand not in by_rel and f"{cand}.md" not in by_rel:
                wikilink_issues.append({"source": rel, "target": href, "kind": "markdown_link"})

        for u in URL_RE.findall(prose):
            u_clean = u.rstrip(".,;:)")
            extracted_urls.append({"source": rel, "url": u_clean, "category": classify_url(u_clean)})

    return {
        "vault_root": str(root),
        "total_files": len(files),
        "files": files,
        "by_name": by_name,
        "by_rel": by_rel,
        "markdown_sources": markdown_sources,
        "policy_issues": policy_issues,
        "wikilink_issues": wikilink_issues,
        "ambiguous_wikilinks": ambiguous_wikilinks,
        "extracted_urls": extracted_urls,
    }


def diff_canvas_snapshot(vault: dict[str, Any], snapshot: dict[str, Any]) -> dict[str, Any]:
    missing_files: list[dict[str, Any]] = []
    size_mismatches: list[dict[str, Any]] = []
    missing_pages: list[dict[str, Any]] = []
    missing_announcements: list[dict[str, Any]] = []
    skipped_quizzes: list[dict[str, Any]] = []
    external_notices: list[dict[str, Any]] = []
    matched_files = 0
    matched_pages = 0
    renamed_candidates: list[dict[str, Any]] = []

    by_name = vault["by_name"]
    by_rel = vault["by_rel"]
    md_sources = vault["markdown_sources"]

    for course in snapshot.get("courses", []):
        cid = course.get("id")
        cname = course.get("name", str(cid))
        folder_hint = COURSE_FOLDER_HINTS.get(cid, "")
        prefix = folder_hint.lower() + "/" if folder_hint else ""

        def local_candidates(filename: str) -> list[dict[str, Any]]:
            cands = [by_rel[p.lower()] for p in by_name.get(filename.lower(), [])]
            if prefix:
                scoped = [c for c in cands if c["rel"].lower().startswith(prefix)]
                if scoped:
                    return scoped
            return cands

        for f in course.get("files", []):
            dname = f.get("display_name") or f.get("title") or ""
            rsize = f.get("size")
            cands = local_candidates(dname)
            if not cands:
                same_size = [rec["rel"] for rec in by_rel.values() if prefix and rec["rel"].lower().startswith(prefix) and rsize and rec["size"] == rsize]
                missing_files.append({"course_id": cid, "course": cname, "file_id": f.get("id"), "name": dname, "size": rsize, "module": f.get("module")})
                if same_size:
                    renamed_candidates.append({"course_id": cid, "file_id": f.get("id"), "name": dname, "local_candidates": same_size, "verification": "size_only_not_identity"})
            elif rsize is not None and all(c["size"] != rsize for c in cands):
                size_mismatches.append({
                    "course_id": cid,
                    "course": cname,
                    "file_id": f.get("id"),
                    "name": dname,
                    "remote_size": rsize,
                    "local_sizes": [{"rel": c["rel"], "size": c["size"]} for c in cands],
                })
            else:
                matched_files += 1

        for p in course.get("pages", []):
            purl = p.get("html_url") or ""
            ptitle = p.get("title") or p.get("page_url") or ""
            in_source = purl in md_sources
            in_name = any(
                (not prefix or rel.lower().startswith(prefix))
                for rel in by_name.get(f"{ptitle}.md".lower(), [])
            )
            if in_source or in_name:
                matched_pages += 1
            else:
                missing_pages.append({"course_id": cid, "course": cname, "title": ptitle, "url": purl, "depth": p.get("depth", 0)})

        for a in course.get("announcements", []):
            aurl = a.get("html_url") or ""
            atitle = a.get("title") or ""
            if aurl not in md_sources and not any(
                atitle.lower()[:25] in rel.lower() and (not prefix or rel.lower().startswith(prefix))
                for rel in by_rel
            ):
                missing_announcements.append({"course_id": cid, "course": cname, "id": a.get("id"), "title": atitle, "url": aurl, "posted_at": a.get("posted_at")})

        for q in course.get("quizzes", []):
            skipped_quizzes.append({"course_id": cid, "course": cname, "title": q.get("title"), "url": q.get("url"), "reason": "interactive_quiz_read_only_rule"})

        for ext in course.get("external_links", []):
            external_notices.append({"course_id": cid, "course": cname, "url": ext.get("url"), "title": ext.get("title"), "from_page": ext.get("from_page"), "category": classify_url(ext.get("url", ""))})

    return {
        "matched_files": matched_files,
        "matched_pages": matched_pages,
        "missing_files": missing_files,
        "renamed_candidates": renamed_candidates,
        "size_mismatches": size_mismatches,
        "missing_pages": missing_pages,
        "missing_announcements": missing_announcements,
        "skipped_quizzes": skipped_quizzes,
        "external_notices": external_notices,
    }


def diff_panopto(vault: dict[str, Any], panopto_items: list[dict[str, Any]]) -> dict[str, Any]:
    local_by_id: dict[str, dict[str, Any]] = {}
    for rec in vault["files"]:
        pid = rec.get("panopto_id")
        if pid:
            local_by_id[pid] = rec

    missing: list[dict[str, Any]] = []
    duration_mismatch: list[dict[str, Any]] = []
    unverified: list[dict[str, Any]] = []
    verified = 0

    for item in panopto_items:
        pid = (item.get("id") or item.get("session_id") or item.get("panoptoId") or "").lower()
        if not pid:
            m_url = PANOPTO_ID_RE.search(item.get("externalUrl") or item.get("destination") or "")
            if m_url:
                pid = m_url.group(1).lower()
        if not pid:
            unverified.append({"title": item.get("title"), "reason": "missing session ID"})
            continue
        loc = local_by_id.get(pid)
        if not loc:
            missing.append({"id": pid, "title": item.get("title"), "course": item.get("course")})
            continue
        src_dur = item.get("duration_sec") or item.get("sourceDuration") or item.get("duration")
        integrity = loc.get("integrity") or {}
        loc_dur = integrity.get("duration")
        if not integrity.get("ok") or not src_dur or not loc_dur:
            unverified.append({"id": pid, "rel": loc["rel"], "reason": "audio integrity or source/local duration not verified"})
            continue
        if abs(float(src_dur) - float(loc_dur)) > 3.0:
            duration_mismatch.append({"id": pid, "rel": loc["rel"], "source_sec": src_dur, "local_sec": loc_dur})
        else:
            verified += 1

    return {"verified": verified, "missing": missing, "duration_mismatch": duration_mismatch, "unverified": unverified}


def diff_notion(vault: dict[str, Any], snapshot: dict[str, Any]) -> dict[str, Any]:
    """Match page IDs to source URLs; presence is not content parity."""
    by_id: dict[str, set[str]] = {}
    for entry in vault["extracted_urls"]:
        if entry.get("category") != "notion":
            continue
        match = re.search(r"([a-f0-9]{32}|[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12})(?:[/?#]|$)", entry["url"], re.I)
        if match:
            by_id.setdefault(match.group(1).replace("-", "").lower(), set()).add(entry["source"])
    matched, missing = [], []
    for page in snapshot.get("pages", []):
        paths = sorted(by_id.get(page.get("id", "").replace("-", "").lower(), set()))
        (matched if paths else missing).append({**page, "local_candidates": paths, "content_verified": False})
    return {"matched_presence_only": matched, "missing_candidates": missing,
            "errors": snapshot.get("errors", []), "crawl_complete": bool(snapshot.get("complete", False)),
            "coverage": snapshot.get("coverage", "Unknown")}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Deterministic audit for Tilburg Obsidian vault and Canvas snapshot.")
    parser.add_argument("--root", type=Path, default=DEFAULT_VAULT_ROOT, help="Vault root directory")
    parser.add_argument("--canvas-snapshot", type=Path, help="JSON snapshot from canvas_browser_audit.js")
    parser.add_argument("--notion-snapshot", type=Path, help="JSON inventory from notion_browser_audit.js")
    parser.add_argument("--panopto-inventory", type=Path, help="JSON inventory of Panopto sessions")
    parser.add_argument("--out", type=Path, help="Write full JSON report to path")
    parser.add_argument("--no-audio", action="store_true", help="Skip ffprobe audio checks")
    parser.add_argument("--no-hash", action="store_true", help="Skip SHA-256 hashing")
    parser.add_argument("--strict", action="store_true", help="Exit 1 if any gate fails")
    args = parser.parse_args(argv)

    if not args.root.exists():
        print(f"ERROR: vault root not found: {args.root}", file=sys.stderr)
        return 2

    vault = scan_vault(args.root, check_audio=not args.no_audio, check_hashes=not args.no_hash)
    report: dict[str, Any] = {
        "vault_root": vault["vault_root"],
        "total_files": vault["total_files"],
        "policy_issues": vault["policy_issues"],
        "wikilink_issues_count": len(vault["wikilink_issues"]),
        "wikilink_issues": vault["wikilink_issues"],
        "ambiguous_wikilinks_count": len(vault["ambiguous_wikilinks"]),
        "extracted_urls_count": len(vault["extracted_urls"]),
    }

    if args.canvas_snapshot:
        snap = json.loads(args.canvas_snapshot.read_text(encoding="utf-8"))
        report["canvas_diff"] = diff_canvas_snapshot(vault, snap)

    if args.notion_snapshot:
        report["notion_diff"] = diff_notion(vault, json.loads(args.notion_snapshot.read_text(encoding="utf-8")))

    if args.panopto_inventory:
        p_data = json.loads(args.panopto_inventory.read_text(encoding="utf-8"))
        p_items = p_data if isinstance(p_data, list) else p_data.get("items", [])
        report["panopto_diff"] = diff_panopto(vault, p_items)

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    summary = {
        "total_files": report["total_files"],
        "policy_issues": len(report["policy_issues"]),
        "wikilink_issues": report["wikilink_issues_count"],
        "ambiguous_wikilinks": report["ambiguous_wikilinks_count"],
        "extracted_urls": report["extracted_urls_count"],
    }
    if "canvas_diff" in report:
        cd = report["canvas_diff"]
        summary["canvas"] = {
            "matched_files": cd["matched_files"],
            "matched_pages": cd["matched_pages"],
            "missing_files": len(cd["missing_files"]),
            "size_mismatches": len(cd["size_mismatches"]),
            "missing_pages": len(cd["missing_pages"]),
            "missing_announcements": len(cd["missing_announcements"]),
            "skipped_quizzes": len(cd["skipped_quizzes"]),
            "external_notices": len(cd["external_notices"]),
        }
    if "notion_diff" in report:
        nd = report["notion_diff"]
        summary["notion"] = {"matched_presence_only": len(nd["matched_presence_only"]), "missing_candidates": len(nd["missing_candidates"]), "errors": len(nd["errors"]), "crawl_complete": nd["crawl_complete"]}
    if "panopto_diff" in report:
        pd = report["panopto_diff"]
        summary["panopto"] = {
            "verified": pd["verified"],
            "missing": len(pd["missing"]),
            "duration_mismatch": len(pd["duration_mismatch"]),
            "unverified": len(pd["unverified"]),
        }

    print(json.dumps(summary, indent=2, ensure_ascii=False))

    if args.strict:
        has_err = bool(report["policy_issues"] or report["wikilink_issues"])
        if "canvas_diff" in report:
            cd = report["canvas_diff"]
            has_err = has_err or bool(cd["missing_files"] or cd["missing_pages"] or cd["missing_announcements"])
        if "notion_diff" in report:
            nd = report["notion_diff"]
            has_err = has_err or bool(nd["missing_candidates"] or nd["errors"] or not nd["crawl_complete"])
        if "panopto_diff" in report:
            pd = report["panopto_diff"]
            has_err = has_err or bool(pd["missing"] or pd["duration_mismatch"] or pd["unverified"])
        if has_err:
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
