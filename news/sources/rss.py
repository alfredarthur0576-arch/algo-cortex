"""
Official RSS feeds - BLS, BEA and the Federal Reserve.

WHAT AN RSS ITEM IS, AND IS NOT
-------------------------------

An item is a PUBLICATION: something an official agency put out. It is not
a scheduled event, has no announced time of day, and is not part of a
calendar. Stage A therefore marks each one `confirmed=False` and
`impact="low"`.

That is not a judgement about the news. It is the mechanical reason these
items can be logged and shown but never gated on: only a confirmed
scheduled event is allowed to raise a refusal.

The feed's title is stored as `headline` and is inert. It is never used
to classify anything. Category comes from the feed, not from the words in
the title.

Only RSS and Atom are parsed. No HTML page is fetched and no article is
scraped.
"""
import hashlib
import xml.etree.ElementTree as ElementTree
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from ..model import NewsEvent, utc_iso
from .base import Source, SourceError

BLS_URL = "https://www.bls.gov/feed/bls_latest.rss"
BEA_URL = "https://apps.bea.gov/rss/rss.xml"
FED_URL = "https://www.federalreserve.gov/feeds/press_all.xml"


def _text(element, names):
    """The first non-empty child whose local name is in `names`."""
    for child in element:
        local = child.tag.rsplit("}", 1)[-1].lower()

        if local in names:
            text = "".join(child.itertext()).strip()

            if text:
                return text

    return ""


def _link(element):
    """RSS <link>text</link>, or Atom <link href="..."/>, or guid."""
    for child in element:
        local = child.tag.rsplit("}", 1)[-1].lower()

        if local == "link":
            href = (child.get("href") or "").strip()
            text = "".join(child.itertext()).strip()
            value = href or text

            if value:
                return value

        if local == "guid":
            value = "".join(child.itertext()).strip()

            if value:
                return value

    return ""


def _published(element):
    raw = _text(element, {"pubdate", "published", "updated", "date"})

    if not raw:
        return None

    try:
        parsed = parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        try:
            text = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)

    return parsed.astimezone(timezone.utc)


def parse_feed(body):
    """
    Parse an RSS 2.0 or Atom document into plain items.

    Returns [{title, link, published}]. Raises SourceError on malformed
    XML so the caller can mark that one source down without taking the
    others with it.
    """
    try:
        root = ElementTree.fromstring(body)
    except ElementTree.ParseError as error:
        raise SourceError("feed is not valid XML: %s" % error) from error

    items = []

    for element in root.iter():
        local = element.tag.rsplit("}", 1)[-1].lower()

        if local not in ("item", "entry"):
            continue

        title = _text(element, {"title"})

        if not title:
            continue

        items.append({
            "title": title,
            "link": _link(element),
            "published": _published(element),
        })

    return items


class RssSource(Source):
    """One official feed, with a fixed category and no gate authority."""

    def __init__(self, name, url, category, label, transport):
        self.name = name
        self.url = url
        self.category = category
        self.label = label
        self.transport = transport
        self.last_error = None

    def fetch(self, now=None):
        now = now or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)

        body = self.transport.get(self.url, timeout=8.0)
        items = parse_feed(body)
        fetched_at = utc_iso(now)
        events = []

        for item in items:
            published = item.get("published")
            link = item.get("link") or ""
            title = item.get("title") or ""

            if published is None:
                published_at = ""
                event_at = fetched_at
                confidence = "fetched"
            else:
                published_at = utc_iso(published)
                event_at = published_at
                confidence = "published"

            uid = link or hashlib.sha1(
                (title + "|" + event_at).encode("utf-8")).hexdigest()

            event = NewsEvent(
                event_id="%s:%s" % (self.name, uid),
                source=self.name,
                source_uid=uid[:500],
                name=self.label,
                # Published text, stored as data only.
                headline=title,
                category=self.category,
                impact="low",
                currency="USD",
                event_at=event_at,
                fetched_at=fetched_at,
                published_at=published_at,
                confirmed=False,
                time_confidence=confidence,
                url=link,
                table_version="rss",
            )

            events.append(event)

        return events
