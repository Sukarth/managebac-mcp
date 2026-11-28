"""Class and group file browser (`/files`, `/files/folder/{id}`)."""

from __future__ import annotations

import re

from bs4 import BeautifulSoup

from .util import id_from_href, main_content, next_page_href, parse_full_datetime, text_of


def parse_file_listing(soup: BeautifulSoup) -> dict:
    content = main_content(soup)
    folders, files = [], []
    for row in content.select(".total-commander .row.file"):
        folder_link = row.select_one(".title a[href*='/files/folder/']")
        if folder_link is not None:
            modified = row.select_one(".d-none.d-md-block") or row.select_one(".text-right div")
            folders.append(
                {
                    "id": id_from_href(folder_link["href"], "folder"),
                    "name": text_of(folder_link),
                    "modified": parse_full_datetime(text_of(modified)),
                }
            )
            continue
        link = row.select_one(".details a[href]")
        if link is None:
            continue
        file_id = (row.get("id") or "").removeprefix("asset_") or id_from_href(link["href"], "file")
        author = re.sub(r"^by\s+", "", text_of(row.select_one(".details label")), flags=re.I)
        modified = row.select_one(".d-none.d-md-inline")
        files.append(
            {
                "id": file_id,
                "name": text_of(link),
                "size": text_of(row.select_one(".size span")) or None,
                "modified": parse_full_datetime(text_of(modified)),
                "author": author or None,
                "_url": link["href"],
            }
        )
    crumbs = [text_of(li) for li in content.select(".breadcrumb li") if text_of(li)]
    nxt = next_page_href(soup)
    m = re.search(r"/page/(\d+)", nxt or "")
    return {
        "path": crumbs or None,
        "folders": folders,
        "files": files,
        "next_page": int(m.group(1)) if m else None,
    }
