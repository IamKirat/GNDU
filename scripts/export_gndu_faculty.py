#!/usr/bin/env python3
"""Export GNDU's publicly listed department faculty profiles to JSON and CSV.

Run from the repository root with:
    python scripts/export_gndu_faculty.py

Only public professional fields and the university's original image/resume links
are exported. Resume files and photographs are not copied locally.
"""

from __future__ import annotations

import csv
import html
from html.parser import HTMLParser
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode, urljoin
from urllib.request import Request, urlopen


BASE = "https://digital.gndu.ac.in/"
INDEX_URL = BASE + "department.aspx?id=82"
HANDLER_URL = BASE + "Handlers/DepartmentHandler.ashx"
OUT_DIR = Path(__file__).resolve().parents[1] / "public" / "data"
FIELDS = (
    "name",
    "department",
    "designation",
    "research_interests",
    "email",
    "photo_url",
    "profile_url",
    "resume_url",
    "source_url",
    "faculty_id",
)


def get(url: str, data: bytes | None = None) -> str:
    request = Request(
        url,
        data=data,
        headers={"User-Agent": "GNDU campus map public faculty export/1.0"},
    )
    with urlopen(request, timeout=30) as response:
        charset = response.headers.get_content_charset() or "utf-8"
        return response.read().decode(charset, errors="replace")


class DepartmentLinks(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.href: str | None = None
        self.text: list[str] = []
        self.links: dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "a":
            attrs_map = dict(attrs)
            href = attrs_map.get("href") or ""
            if re.search(r"department\.aspx\?id=\d+", href, re.I):
                self.href = href
                self.text = []

    def handle_data(self, data: str) -> None:
        if self.href is not None:
            self.text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a" and self.href is not None:
            match = re.search(r"[?&]id=(\d+)", self.href, re.I)
            name = clean(" ".join(self.text))
            if match and name:
                self.links.setdefault(match.group(1), name)
            self.href = None
            self.text = []


def clean(value: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(value)).strip()


def hidden_dept_id(page: str, fallback: str) -> str:
    match = re.search(r"id=['\"]hddeptid['\"][^>]*value=['\"]([^'\"]+)", page, re.I)
    if not match:
        match = re.search(r"value=['\"]([^'\"]+)['\"][^>]*id=['\"]hddeptid['\"]", page, re.I)
    return match.group(1) if match else fallback


def page_title(page: str, fallback: str) -> str:
    match = re.search(r"<title[^>]*>(.*?)</title>", page, re.I | re.S)
    title = clean(match.group(1)) if match else fallback
    title = re.sub(r"\s*-\s*Guru Nanak Dev University\s*$", "", title, flags=re.I)
    return title or fallback


def extract_cards(markup: str, department: str, source_url: str) -> list[dict[str, str]]:
    # The markup has nested elements and departments use slightly different card
    # layouts, so slice cards by balanced div tags rather than a fixed regex shape.
    starts = list(re.finditer(r"<div\b[^>]*class=['\"][^'\"]*\bfaculty-card\b[^'\"]*['\"][^>]*>", markup, re.I))
    records: list[dict[str, str]] = []
    for start in starts:
        depth = 1
        token_re = re.compile(r"</?div\b[^>]*>", re.I)
        end_pos = start.end()
        for token in token_re.finditer(markup, start.end()):
            depth += -1 if token.group(0).startswith("</") else 1
            if depth == 0:
                end_pos = token.end()
                break
        fragment = markup[start.start():end_pos]

        def inner(class_name: str) -> str:
            match = re.search(
                rf"<div\b[^>]*class=['\"][^'\"]*\b{re.escape(class_name)}\b[^'\"]*['\"][^>]*>(.*?)</div\s*>",
                fragment,
                re.I | re.S,
            )
            return match.group(1) if match else ""

        def text_only(value: str) -> str:
            value = re.sub(r"<br\s*/?>", " ", value, flags=re.I)
            value = re.sub(r"<strong\b[^>]*>.*?</strong>", " ", value, flags=re.I | re.S)
            return clean(re.sub(r"<[^>]+>", " ", value))

        name_html = inner("faculty-name")
        email_html = inner("faculty-email")
        image_tag = re.search(r"<img\b([^>]*)>", fragment, re.I | re.S)
        photo = re.search(r"(?:^|\s)src\s*=\s*['\"]([^'\"]+)['\"]", image_tag.group(1), re.I) if image_tag else None
        name_link = re.search(r"<a\b[^>]*href=['\"]([^'\"]+)['\"][^>]*data-memberid=['\"]([^'\"]+)", name_html, re.I)
        if not name_link:
            name_link = re.search(r"<a\b[^>]*data-memberid=['\"]([^'\"]+)['\"][^>]*href=['\"]([^'\"]+)", name_html, re.I)
            profile_url = urljoin(BASE, name_link.group(2)) if name_link else ""
            faculty_id = name_link.group(1) if name_link else ""
        else:
            profile_url = urljoin(BASE, name_link.group(1))
            faculty_id = name_link.group(2)
        email = re.search(r"href=['\"]mailto:([^'\"]+)", email_html, re.I)
        resume = re.search(r"href=['\"]([^'\"]*FacultyResume/[^'\"]+)['\"]", fragment, re.I)
        record = {
            "name": text_only(name_html),
            "department": department,
            "designation": text_only(inner("faculty-designation")),
            "research_interests": text_only(inner("faculty-aoi")),
            "email": html.unescape(email.group(1)) if email else "",
            "photo_url": urljoin(BASE, html.unescape(photo.group(1))) if photo else "",
            "profile_url": profile_url,
            "resume_url": urljoin(BASE, html.unescape(resume.group(1))) if resume else "",
            "source_url": source_url,
            "faculty_id": faculty_id,
        }
        if record["name"]:
            records.append(record)
    return records


def main() -> int:
    index = get(INDEX_URL)
    links = DepartmentLinks()
    links.feed(index)
    if not links.links:
        print("No department links found on GNDU's page.", file=sys.stderr)
        return 1

    departments: list[dict[str, str]] = []
    faculties: list[dict[str, str]] = []
    failures: list[dict[str, str]] = []
    for page_id, listed_name in links.links.items():
        url = BASE + "department.aspx?id=" + page_id
        try:
            page = get(url)
            department = page_title(page, listed_name)
            internal_id = hidden_dept_id(page, page_id)
            form = urlencode({"action": "GetFacultyList", "deptId": internal_id}).encode()
            markup = get(HANDLER_URL, form)
            records = extract_cards(markup, department, url)
            faculties.extend(records)
            departments.append({"department": department, "page_id": page_id, "faculty_count": str(len(records)), "source_url": url})
            print(f"{department}: {len(records)} profiles")
        except Exception as exc:  # continue so one unavailable department doesn't lose the rest
            failures.append({"department": listed_name, "page_id": page_id, "error": str(exc), "source_url": url})
            print(f"WARNING {listed_name}: {exc}", file=sys.stderr)
        time.sleep(0.2)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    exported_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    json_path = OUT_DIR / "faculty.json"
    csv_path = OUT_DIR / "faculty.csv"
    payload = {
        "source": "GNDU public faculty listings",
        "exported_at": exported_at,
        "department_count": len(departments),
        "faculty_count": len(faculties),
        "departments": departments,
        "faculties": faculties,
        "failures": failures,
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with csv_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(faculties)
    print(f"Exported {len(faculties)} faculty profiles from {len(departments)} departments.")
    print(f"JSON: {json_path}\nCSV:  {csv_path}")
    if failures:
        print(f"{len(failures)} department(s) failed. Review the failures array in faculty.json.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
