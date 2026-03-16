"""
update.py - Detective Conan index.html sync utility.

This file patches index.html with new DoodStream links and can also do a
bulk sync from the DoodStream API by reading file titles.
"""

import argparse
import json
import os
import re
import sys

import requests

from conan_utils import xor_encrypt

DOODSTREAM_API_KEY = os.environ.get("DOODSTREAM_API_KEY", "554366xrjxeza9m7e4m02v")
HTML_FILE = os.environ.get("HTML_FILE", "index.html")
XOR_KEY = "DetectiveConan2024"

TITLE_RE = re.compile(
    r"Detective Conan\s*(Movie)?\s*[-\u2013]?\s*(\d+)\s+(HS|SS|DUB)",
    re.IGNORECASE,
)


# File I/O

def read_html() -> str:
    with open(HTML_FILE, "r", encoding="utf-8") as f:
        return f.read()


def write_html(content: str) -> None:
    with open(HTML_FILE, "w", encoding="utf-8") as f:
        f.write(content)
    print(f"  Saved {HTML_FILE}")


# Episode helpers

def _replace_block_body(html: str, start_pat: str, end_pat: str, transform) -> str:
    pattern = re.compile(start_pat + r"(?P<body>.*?)" + end_pat, re.DOTALL)
    match = pattern.search(html)
    if not match:
        raise ValueError("Could not find target block in index.html")
    body = match.group("body")
    new_body = transform(body)
    return html[: match.start("body")] + new_body + html[match.end("body"):]


def patch_hs(html: str, ep: int, url: str) -> str:
    """Insert or replace a hard-sub entry in ENCRYPTED_REMASTERED_HARD."""
    encrypted = xor_encrypt(url, XOR_KEY)
    entry_re = re.compile(rf"^(\s*){ep}:\s*\".*?\",?\s*$", re.MULTILINE)

    def transform(body: str) -> str:
        new_line = f"      {ep}: \"{encrypted}\","  # match existing indentation
        if entry_re.search(body):
            print(f"  [EP HS] Updated episode {ep}")
            return entry_re.sub(new_line, body)
        if body and not body.endswith("\n"):
            body_with_nl = body + "\n"
        else:
            body_with_nl = body
        print(f"  [EP HS] Inserted episode {ep}")
        return body_with_nl + new_line + "\n"

    return _replace_block_body(
        html,
        r"const ENCRYPTED_REMASTERED_HARD\s*=\s*\{\s*\n",
        r"\s*\};",
        transform,
    )


def _episode_line_re(ep: int) -> re.Pattern:
    return re.compile(rf"^(?P<indent>\s*)EP_DB\[{ep}\]\s*=\s*(?P<obj>\{{.*?\}});\s*$", re.MULTILINE)


def _insert_episode_line(html: str, ep: int, obj: dict) -> str:
    line = f"    EP_DB[{ep}] = {json.dumps(obj, ensure_ascii=True)};"
    last_ep = None
    for match in re.finditer(r"^\s*EP_DB\[(\d+)\]\s*=\s*\{.*?\};\s*$", html, re.MULTILINE):
        last_ep = match
    if last_ep:
        insert_at = last_ep.end()
        return html[:insert_at] + "\n" + line + html[insert_at:]

    anchor = re.search(r"^\s*function\s+hasEpisodeLink\s*\(", html, re.MULTILINE)
    if anchor:
        return html[: anchor.start()] + line + "\n" + html[anchor.start():]

    return html + "\n" + line + "\n"


def _update_episode_original_field(html: str, ep: int, field: str, url: str) -> str:
    line_re = _episode_line_re(ep)
    match = line_re.search(html)

    if not match:
        obj = {"original": {field: url}, "remastered": {}}
        print(f"  [EP {field.upper()}] Inserted episode {ep}")
        return _insert_episode_line(html, ep, obj)

    obj = json.loads(match.group("obj"))
    obj.setdefault("original", {})
    obj.setdefault("remastered", {})
    obj["original"][field] = url

    indent = match.group("indent")
    new_line = f"{indent}EP_DB[{ep}] = {json.dumps(obj, ensure_ascii=True)};"
    print(f"  [EP {field.upper()}] Updated episode {ep}")
    return html[: match.start()] + new_line + html[match.end():]


def patch_ss(html: str, ep: int, url: str) -> str:
    """Insert or replace a soft-sub URL in EP_DB[ep].original.soft."""
    return _update_episode_original_field(html, ep, "soft", url)


# Movie patching

def _movie_pattern(num: int, field: str) -> re.Pattern:
    return re.compile(
        rf'^([ \t]*MOVIE_DB\[{num}\]\.original\.{field}\s*=\s*)"[^"]*"(;.*)?\s*$',
        re.MULTILINE,
    )


def _movie_anchor(html: str) -> int:
    anchor = re.search(r"^\s*const\s+EP_DB\s*=\s*\{\};\s*$", html, re.MULTILINE)
    if anchor:
        return anchor.start()
    match = None
    for match in re.finditer(r"^\s*MOVIE_DB\[\d+\]\.original\.(?:hard|soft)\s*=.*$", html, re.MULTILINE):
        pass
    if match:
        return match.end() + 1
    return len(html)


def patch_movie_hs(html: str, num: int, url: str) -> str:
    pat = _movie_pattern(num, "hard")
    new_line = f'    MOVIE_DB[{num}].original.hard = "{url}"; // Movie {num} HS'
    if pat.search(html):
        print(f"  [MV HS] Updated movie {num}")
        return pat.sub(new_line, html)
    print(f"  [MV HS] Inserted movie {num}")
    anchor = _movie_anchor(html)
    return html[:anchor] + new_line + "\n" + html[anchor:]


def patch_movie_ss(html: str, num: int, url: str) -> str:
    pat = _movie_pattern(num, "soft")
    new_line = f'    MOVIE_DB[{num}].original.soft = "{url}"; // Movie {num} SS'
    if pat.search(html):
        print(f"  [MV SS] Updated movie {num}")
        return pat.sub(new_line, html)
    print(f"  [MV SS] Inserted movie {num}")
    anchor = _movie_anchor(html)
    return html[:anchor] + new_line + "\n" + html[anchor:]


# Single-entry patch

def apply_patch(ep: int | None = None, movie: int | None = None,
                hs_url: str | None = None, ss_url: str | None = None) -> None:
    if not hs_url and not ss_url:
        print("Nothing to patch.")
        return

    html = read_html()

    if ep is not None:
        if hs_url:
            html = patch_hs(html, ep, hs_url)
        if ss_url:
            html = patch_ss(html, ep, ss_url)
    elif movie is not None:
        if hs_url:
            html = patch_movie_hs(html, movie, hs_url)
        if ss_url:
            html = patch_movie_ss(html, movie, ss_url)

    write_html(html)


# Bulk sync

def fetch_all_dood_files() -> list:
    files = []
    page = 1
    while True:
        try:
            resp = requests.get(
                "https://doodapi.co/api/file/list",
                params={"key": DOODSTREAM_API_KEY, "page": page, "per_page": 200},
                timeout=30,
            ).json()
        except Exception as exc:
            print(f"  DoodStream API error (page {page}): {exc}", file=sys.stderr)
            break

        if resp.get("status") != 200:
            break

        result = resp.get("result") or {}
        rows = result.get("results") or []
        if not rows:
            break

        files.extend(rows)
        if page >= int(result.get("pages", 1)):
            break
        page += 1

    return files


def _sync_sort_key(item: tuple) -> tuple:
    is_movie, num, kind, title, url = item
    kind_order = {"HS": 0, "SS": 1, "DUB": 2}.get(kind, 9)
    return (1 if is_movie else 0, int(num), kind_order, title.lower())


def bulk_sync() -> int:
    print("Fetching all DoodStream files...")
    files = fetch_all_dood_files()
    print(f"  Found {len(files)} total files")

    parsed = []
    for row in files:
        title = (row.get("title") or "").strip()
        match = TITLE_RE.search(title)
        if not match:
            continue

        is_movie = bool(match.group(1))
        num = int(match.group(2))
        kind = match.group(3).upper()
        url = row.get("download_url") or row.get("embed_url") or row.get("protected_embed") or ""
        if not url:
            continue

        parsed.append((is_movie, num, kind, title, url))

    parsed.sort(key=_sync_sort_key)

    html = read_html()
    patched = 0
    for is_movie, num, kind, title, url in parsed:
        if is_movie:
            if kind == "HS":
                html = patch_movie_hs(html, num, url)
            elif kind in ("SS", "DUB"):
                html = patch_movie_ss(html, num, url)
        else:
            if kind == "HS":
                html = patch_hs(html, num, url)
            elif kind in ("SS", "DUB"):
                html = patch_ss(html, num, url)
        patched += 1

    if patched:
        write_html(html)
        print(f"  Bulk sync complete - {patched} entries updated")
    else:
        print("  No matching files found")

    return patched


# CLI

def main() -> None:
    parser = argparse.ArgumentParser(description="Patch index.html with DoodStream links")
    parser.add_argument("--ep", type=int, help="Episode number")
    parser.add_argument("--movie", type=int, help="Movie number")
    parser.add_argument("--hs", metavar="URL", help="Hard-sub URL")
    parser.add_argument("--ss", metavar="URL", help="Soft-sub URL")
    parser.add_argument("--bulk-sync", action="store_true", help="Sync all files from DoodStream API")
    args = parser.parse_args()

    if args.bulk_sync:
        bulk_sync()
    elif args.ep is not None or args.movie is not None:
        apply_patch(ep=args.ep, movie=args.movie, hs_url=args.hs, ss_url=args.ss)
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
