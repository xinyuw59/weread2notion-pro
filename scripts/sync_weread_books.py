"""
Syncs WeChat Reading (微信读书) book metadata, status, progress and reading
time into the user's existing "微信读书笔记" Notion database.

This replaces the original book.py/notion_helper.py pipeline, which was
written against a different (all-Chinese, multi-database/relation) Notion
schema that no longer matches this database. This script talks to the
Notion REST API directly (pinned to the stable 2022-06-28 version) and
only touches the specific English-named properties that already exist on
this database, so it is safe to run alongside the manually-imported rows
and the Kindle-sourced rows (identified by the "来源" property).

Required environment variables:
  NOTION_TOKEN      - Notion integration token
  BOOK_DATABASE_ID  - the Notion database id for "微信读书笔记"
  WEREAD_COOKIE     - a fresh WeRead web login cookie
"""

import os
from datetime import datetime, timezone

import requests
from retrying import retry

from weread_api import WeReadApi
from utils import (
    get_title,
    get_rich_text,
    get_url,
    get_file,
    get_multi_select,
    get_icon,
    get_select,
    get_number,
)

NOTION_API = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"
SOURCE_VALUE = "微信读书"


def notion_headers():
    return {
        "Authorization": f"Bearer {os.getenv('NOTION_TOKEN')}",
        "Notion-Version": NOTION_VERSION,
        "Content-Type": "application/json",
    }


@retry(stop_max_attempt_number=3, wait_fixed=5000)
def notion_request(method, path, **kwargs):
    r = requests.request(method, f"{NOTION_API}{path}", headers=notion_headers(), **kwargs)
    if not r.ok:
        print(f"Notion API error {r.status_code}: {r.text}")
        r.raise_for_status()
    return r.json()


def get_database_id():
    db_id = os.getenv("BOOK_DATABASE_ID")
    if not db_id:
        raise Exception("BOOK_DATABASE_ID environment variable is not set")
    return db_id


def query_all_existing_books(database_id):
    """Returns {bookId: page_id} for every row that already has a BookId."""
    books = {}
    start_cursor = None
    while True:
        payload = {"page_size": 100}
        if start_cursor:
            payload["start_cursor"] = start_cursor
        resp = notion_request("POST", f"/databases/{database_id}/query", json=payload)
        for page in resp.get("results", []):
            props = page.get("properties", {})
            rich_text = props.get("BookId", {}).get("rich_text", [])
            book_id = rich_text[0]["plain_text"] if rich_text else None
            if book_id:
                books[book_id] = page.get("id")
        if resp.get("has_more"):
            start_cursor = resp.get("next_cursor")
        else:
            break
    return books


def format_reading_time(minutes):
    minutes = int(minutes or 0)
    hours, mins = divmod(minutes, 60)
    if hours > 0:
        return f"{hours}时{mins}分"
    return f"{mins}分"


def high_res_cover(cover_url):
    if cover_url and cover_url.startswith("http"):
        return cover_url.replace("/s_", "/t7_")
    return cover_url


def build_properties(book_info, read_info, book_id):
    title = book_info.get("title") or "未命名"
    authors = book_info.get("author")
    if isinstance(authors, list):
        author_str = ", ".join(str(a) for a in authors)
    else:
        author_str = authors or ""
    author_str = author_str.strip()
    if author_str == "公众号":
        author_str = "公众号"

    categories = [
        c.get("title") for c in (book_info.get("categories") or []) if c.get("title")
    ]

    marked_status = read_info.get("markedStatus")
    reading_progress = read_info.get("readingProgress", 0) or 0
    if marked_status == 4:
        status = "读完"
        progress = 100
    else:
        status = "在读"
        progress = reading_progress

    reading_time_minutes = read_info.get("readingTime", 0)

    date_ts = (
        read_info.get("finishedDate")
        or read_info.get("lastReadingDate")
        or read_info.get("readingBookDate")
    )

    properties = {
        "BookName": get_title(title),
        "Author": get_rich_text(author_str),
        "BookId": get_rich_text(book_id),
        "来源": get_select(SOURCE_VALUE),
        "Status": get_select(status),
        "Progress": get_number(progress),
        "ReadingTime": get_rich_text(format_reading_time(reading_time_minutes)),
        "URL": get_url(f"https://weread.qq.com/web/reader/{book_id}"),
    }
    if categories:
        properties["Categories"] = get_multi_select(categories)
    isbn = book_info.get("isbn")
    if isbn:
        properties["ISBN"] = get_rich_text(isbn)
    if date_ts:
        iso_date = datetime.fromtimestamp(date_ts, tz=timezone.utc).strftime("%Y-%m-%d")
        properties["Date"] = {"date": {"start": iso_date}}
    cover = high_res_cover(book_info.get("cover"))
    if cover:
        properties["Cover"] = get_file(cover)
    return properties, cover


@retry(stop_max_attempt_number=3, wait_fixed=5000)
def create_page(database_id, properties, icon_url=None):
    payload = {"parent": {"database_id": database_id}, "properties": properties}
    if icon_url:
        payload["icon"] = get_icon(icon_url)
    return notion_request("POST", "/pages", json=payload)


@retry(stop_max_attempt_number=3, wait_fixed=5000)
def update_page(page_id, properties, icon_url=None):
    payload = {"properties": properties}
    if icon_url:
        payload["icon"] = get_icon(icon_url)
    return notion_request("PATCH", f"/pages/{page_id}", json=payload)


if __name__ == "__main__":
    database_id = get_database_id()
    weread_api = WeReadApi()

    print("正在从 Notion 读取已有书籍...")
    existing_books = query_all_existing_books(database_id)
    print(f"已有 {len(existing_books)} 条带 BookId 的记录")

    bookshelf = weread_api.get_bookshelf()
    shelf_books = [b["bookId"] for b in bookshelf.get("books", []) if "bookId" in b]
    try:
        notebooks = weread_api.get_notebooklist()
        notebook_ids = [b["bookId"] for b in notebooks if "bookId" in b]
    except Exception as e:
        print(f"获取笔记本列表失败,跳过: {e}")
        notebook_ids = []

    all_book_ids = list(set(shelf_books) | set(notebook_ids))
    print(f"微信读书书架共 {len(all_book_ids)} 本书需要同步")

    ok, failed = 0, 0
    for idx, book_id in enumerate(all_book_ids):
        try:
            book_info = weread_api.get_bookinfo(book_id)
            if not book_info:
                print(f"[{idx + 1}/{len(all_book_ids)}] 跳过 {book_id}: 无法获取书籍信息")
                failed += 1
                continue
            read_info = weread_api.get_read_info(book_id)
            read_info.update(read_info.get("readDetail", {}) or {})
            read_info.update(read_info.get("bookInfo", {}) or {})

            properties, cover = build_properties(book_info, read_info, book_id)
            page_id = existing_books.get(book_id)
            if page_id:
                update_page(page_id, properties, icon_url=cover)
                action = "更新"
            else:
                create_page(database_id, properties, icon_url=cover)
                action = "新增"
            print(f"[{idx + 1}/{len(all_book_ids)}] {action}《{book_info.get('title')}》")
            ok += 1
        except Exception as e:
            print(f"[{idx + 1}/{len(all_book_ids)}] 处理 {book_id} 失败: {e}")
            failed += 1
            continue

    print(f"完成: 成功 {ok} 本, 失败 {failed} 本")
