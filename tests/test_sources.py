"""Tests for pluggable source fetchers: ArXiv 4-stage fallback, RSS/Atom, Web HTML & JSON."""

from __future__ import annotations

from datetime import datetime, timezone

from research_radar.sources import fetch_all_sources
from research_radar.sources.arxiv import ArxivSource
from research_radar.sources.rss import RssSource
from research_radar.sources.web import WebSource


def _now_rfc2822() -> str:
    return datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S +0000")


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


SAMPLE_ARXIV_RSS = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>cs.AI updates</title>
    <item>
      <title>Agentic Reasoning at Scale</title>
      <link>https://arxiv.org/abs/2612.10001v1</link>
      <description>arXiv:2612.10001v1 Announce Type: new Abstract: We study agentic reasoning with verifiable tools.</description>
      <pubDate>{_now_rfc2822()}</pubDate>
      <category>cs.AI</category>
    </item>
    <item>
      <title>Natural Gradient LoRA</title>
      <link>https://arxiv.org/abs/2612.10002v1</link>
      <description>arXiv:2612.10002v1 Announce Type: cross Abstract: Closed-form natural gradient low-rank adaptation.</description>
      <pubDate>{_now_rfc2822()}</pubDate>
      <category>cs.LG</category>
      <category>cs.AI</category>
    </item>
  </channel>
</rss>"""

SAMPLE_ARXIV_ATOM = f"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <id>http://arxiv.org/abs/2612.20001v2</id>
    <title>Atom Fallback Paper</title>
    <summary>Retrieved via Atom API fallback.</summary>
    <published>{_now_iso()}</published>
    <author><name>Jane Doe</name></author>
  </entry>
</feed>"""

SAMPLE_ARXIV_HTML = """
<html><body>
<dt><a href="/abs/2612.30001">arXiv:2612.30001</a></dt>
<dd><div class="list-title mathjax"><span class="descriptor">Title:</span> HTML Scrape Paper</div></dd>
</body></html>
"""


def test_arxiv_rss_and_donor_split():
    def fake_fetch(url, **kwargs):
        if "rss.arxiv.org/rss/cs.AI" in url:
            return SAMPLE_ARXIV_RSS
        if "rss.arxiv.org/rss/cs.LG" in url:
            # Empty weekend feed triggers donor split from cs.AI!
            return "<rss><channel></channel></rss>"
        raise RuntimeError("unexpected url: " + url)

    src = ArxivSource(
        {"id": "arxiv", "name": "ArXiv", "categories": ["cs.AI", "cs.LG"], "max_items_per_cat": 5},
        http_fetcher=fake_fetch,
    )
    items, errors = src.fetch()
    assert not errors
    links = {i.link for i in items}
    assert "https://arxiv.org/abs/2612.10001" in links
    assert "https://arxiv.org/abs/2612.10002" in links
    # cs.LG recovered via donor split
    lg_items = [i for i in items if i.category == "cs.LG"]
    assert len(lg_items) == 1
    assert lg_items[0].canonical_id == "arxiv:2612.10002"


def test_arxiv_atom_and_html_fallbacks():
    def fake_atom_only(url, **kwargs):
        if "export.arxiv.org" in url:
            return SAMPLE_ARXIV_ATOM
        raise RuntimeError("rss down")

    src_atom = ArxivSource(
        {"id": "arxiv", "name": "ArXiv", "categories": ["cs.CL"]},
        http_fetcher=fake_atom_only,
    )
    items, errors = src_atom.fetch()
    assert not errors
    assert len(items) == 1
    assert items[0].canonical_id == "arxiv:2612.20001"
    assert items[0].authors == ["Jane Doe"]

    def fake_html_only(url, **kwargs):
        if "arxiv.org/list/" in url:
            return SAMPLE_ARXIV_HTML
        raise RuntimeError("rss and api down")

    src_html = ArxivSource(
        {"id": "arxiv", "name": "ArXiv", "categories": ["cs.CL"]},
        http_fetcher=fake_html_only,
    )
    items_h, errors_h = src_html.fetch()
    assert not errors_h
    assert len(items_h) == 1
    assert items_h[0].title == "HTML Scrape Paper"


def test_rss_and_atom_sources():
    atom_feed = f"""<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <title>New Research Release</title>
        <link rel="alternate" href="https://example.org/blog/release?utm_source=rss"/>
        <summary>&lt;p&gt;Important &lt;b&gt;milestone&lt;/b&gt;.&lt;/p&gt;</summary>
        <published>{_now_iso()}</published>
      </entry>
    </feed>"""

    src = RssSource(
        {"id": "blog", "name": "Example Blog", "url": "https://example.org/feed.xml"},
        http_fetcher=lambda url, **kw: atom_feed,
    )
    items, errors = src.fetch()
    assert not errors
    assert len(items) == 1
    assert items[0].link == "https://example.org/blog/release"
    assert items[0].summary == "Important milestone."


def test_web_source_html_and_json():
    html_page = """
    <html><body>
      <nav><a href="/">Home</a></nav>
      <main>
        <a href="/news/model-launch">Introducing Next-Gen Reasoning Model</a>
        <a href="/news/safety-update">Update on Safety Cases and Governance</a>
        <a href="/careers">Join Us Today Now</a>
      </main>
    </body></html>
    """
    web_html = WebSource(
        {
            "id": "web1",
            "name": "Lab News",
            "url": "https://lab.example.com/news",
            "link_pattern": "/news/",
        },
        http_fetcher=lambda url, **kw: html_page,
    )
    items, errs = web_html.fetch()
    assert not errs
    assert len(items) == 2
    assert items[0].link == "https://lab.example.com/news/model-launch"

    json_body = '{"data": {"posts": [{"title": "API Post", "url": "https://api.example.com/p/1", "summary": "Hello"}]}}'
    web_json = WebSource(
        {
            "id": "web2",
            "name": "API Feed",
            "url": "https://api.example.com/feed.json",
            "response_format": "json",
            "items_path": "data.posts",
        },
        http_fetcher=lambda url, **kw: json_body,
    )
    j_items, j_errs = web_json.fetch()
    assert not j_errs
    assert len(j_items) == 1
    assert j_items[0].title == "API Post"


def test_fetch_all_sources_concurrent():
    def router(url, **kw):
        if "arxiv" in url:
            return SAMPLE_ARXIV_RSS
        return f"""<rss><channel><item><title>Blog Item</title><link>https://openai.com/index/a</link><pubDate>{_now_rfc2822()}</pubDate></item></channel></rss>"""

    items, errors = fetch_all_sources(
        [
            {"id": "a", "type": "arxiv", "name": "ArXiv", "enabled": True, "categories": ["cs.AI"]},
            {"id": "b", "type": "rss", "name": "OpenAI", "enabled": True, "url": "https://openai.com/news/rss.xml"},
            {"id": "c", "type": "rss", "name": "Disabled", "enabled": False, "url": "https://skip.me"},
        ],
        http_fetcher=router,
    )
    assert not errors
    assert len(items) == 3
