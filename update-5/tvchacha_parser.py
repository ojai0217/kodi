#!/usr/bin/env python3
"""Scrape categories, shows, episodes and .m3u8 streams from tvchacha.

This module is hot-swapped by the self-updater, so it owns *all* site
knowledge — the current domain (HOME_URL), URL shapes (page_url) and stream
resolution (resolve_stream) — so a site/domain change only needs a parser
update, not a new addon release.
"""
import html as html_lib
import re
import sys
import urllib.parse
import urllib.request

HOME_URL = "https://tvchacha06.live/"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    )
}

M3U8_URL_RE = re.compile(r"https?:(?:\\/\\/|//)[^\s\"'\\<>]+?\.m3u8[^\s\"'\\<>]*")
SIDE_NAV_RE = re.compile(r'<nav class="side-nav">(.*?)</nav>', re.DOTALL)
CATEGORY_LINK_RE = re.compile(
    r'<a href="([^"]*detail\.php\?cat=[^"]+)"[^>]*>.*?<span>([^<]*)</span>', re.DOTALL
)
EPISODE_BTN_RE = re.compile(
    r'<div class="mac-ep-btn[^"]*"\s+data-url="([^"]*)"\s+data-name="([^"]*)"'
)
SHOW_CARD_RE = re.compile(
    r'<a href="([^"]+)" class="card-img-wrap">(?:(?!</a>).)*?'
    r'<img src="([^"]*)" alt="([^"]*)"',
    re.DOTALL,
)
PAGER_RE = re.compile(r'<nav class="pager">(.*?)</nav>', re.DOTALL)
PAGER_CUR_RE = re.compile(r'<span class="cur">(\d+)</span>')
PAGER_NUM_RE = re.compile(r"[?&]page=(\d+)")


def fetch_html(url: str) -> str:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _abs(base_url: str, href: str) -> str:
    return urllib.parse.urljoin(base_url, html_lib.unescape(href))


def extract_m3u8_urls(html: str) -> list[str]:
    """Return all distinct m3u8 URLs found on the page, in page order."""
    urls = []
    for raw in M3U8_URL_RE.findall(html):
        clean = html_lib.unescape(raw.replace("\\/", "/"))
        if clean not in urls:
            urls.append(clean)
    return urls


def _is_stream_url(url: str) -> bool:
    return urllib.parse.urlparse(url).path.lower().endswith(".m3u8")


def resolve_stream(url: str) -> str | None:
    """Return a playable m3u8 URL for an episode URL.

    Episode URLs from extract_related_urls are already m3u8 streams and are
    returned as-is; any other URL is fetched and its first m3u8 returned.
    Returns None if the page has no stream. Network errors propagate.
    """
    if _is_stream_url(url):
        return url
    urls = extract_m3u8_urls(fetch_html(url))
    return urls[0] if urls else None


def extract_m3u8(url: str) -> str:
    """Return the stream URL for a page/episode URL (raises if none)."""
    stream = resolve_stream(url)
    if not stream:
        raise ValueError(f"no m3u8 url found on page: {url}")
    return stream


def extract_related_urls(html: str, base_url: str) -> list[dict]:
    """Return the episode list of a show's play page.

    Each item is {"url": <m3u8 stream url>, "label": <episode name>}, in page
    order (newest first), de-duplicated by url.
    """
    seen = set()
    episodes = []
    for href, label in EPISODE_BTN_RE.findall(html):
        url = _abs(base_url, href)
        if not url or url in seen:
            continue
        seen.add(url)
        episodes.append({"url": url, "label": html_lib.unescape(label).strip()})
    return episodes


def get_related_urls(url: str) -> list[dict]:
    """Fetch the page and return its episodes."""
    html = fetch_html(url)
    return extract_related_urls(html, url)


def extract_categories(html: str, base_url: str) -> list[dict]:
    """Return top-level categories from the home page side nav.

    Each item is {"title": str, "url": <absolute url>}, in page order.
    """
    nav = SIDE_NAV_RE.search(html)
    if not nav:
        return []
    return [
        {"title": html_lib.unescape(title).strip(), "url": _abs(base_url, href)}
        for href, title in CATEGORY_LINK_RE.findall(nav.group(1))
    ]


def get_categories(base_url: str = HOME_URL) -> list[dict]:
    """Fetch the home page and return its top-level categories."""
    html = fetch_html(base_url)
    return extract_categories(html, base_url)


def page_url(list_url: str, page: int) -> str:
    """Return the URL of page `page` of a category/show-list URL."""
    parts = urllib.parse.urlsplit(list_url)
    query = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query) if k != "page"]
    query.append(("page", str(page)))
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query)))


def get_page_info(html: str) -> tuple[int, int] | None:
    """Return (current_page, total_pages) from a show-list page, or None."""
    pager = PAGER_RE.search(html)
    if not pager:
        return None
    cur = PAGER_CUR_RE.search(pager.group(1))
    if not cur:
        return None
    current = int(cur.group(1))
    total = max([current] + [int(n) for n in PAGER_NUM_RE.findall(pager.group(1))])
    return current, total


def has_next_page(html: str) -> bool:
    """True if a show-list page has more pages after it."""
    info = get_page_info(html)
    if info is None:
        return False
    current, total = info
    return current < total


def extract_show_list(html: str, base_url: str) -> list[dict]:
    """Return shows listed on a show-list page.

    Each item is {"title": str, "thumbnail": str, "url": <absolute url>}.
    """
    return [
        {
            "title": html_lib.unescape(title).strip(),
            "thumbnail": html_lib.unescape(thumbnail),
            "url": _abs(base_url, href),
        }
        for href, thumbnail, title in SHOW_CARD_RE.findall(html)
    ]


def get_show_list(category: str, page: int = 1) -> list[dict]:
    """Fetch a show list page and return its shows.

    e.g. get_show_list("drama", 2) -> shows on
    https://tvchacha06.live/detail.php?cat=drama&page=2
    """
    url = page_url(urllib.parse.urljoin(HOME_URL, f"detail.php?cat={category}"), page)
    html = fetch_html(url)
    return extract_show_list(html, url)


def main():
    if len(sys.argv) != 2:
        print(f"usage: {sys.argv[0]} <page-url>", file=sys.stderr)
        sys.exit(1)
    page_url_arg = sys.argv[1]
    html = fetch_html(page_url_arg)

    urls = extract_m3u8_urls(html)
    if not urls:
        print("no m3u8 url found", file=sys.stderr)
    for u in urls:
        print(u)

    related = extract_related_urls(html, page_url_arg)
    if related:
        print(f"\n{len(related)} related url(s):", file=sys.stderr)
        for ep in related:
            print(f"  {ep['label']}: {ep['url']}", file=sys.stderr)


if __name__ == "__main__":
    main()
