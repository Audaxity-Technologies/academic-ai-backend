"""Free pictures for lecture notes, with a person deciding which ones are right.

"The pictures should be correct" cannot be promised by a search box. Three things stand
between a search result and a student:

1. **The article, not the image, is searched for.** Each key term is looked up as a
   Wikipedia article title (following its redirects). Candidates are the pictures
   editors placed in that article, so "Torque" offers pictures chosen to explain
   torque rather than files that happen to contain the word.
2. **The article must be about this lecture.** Its introduction has to share vocabulary
   with the section, which is what rules out the other meaning of "stack" or "kernel".
   The picture's own title or description must then mention the term.
3. **The teacher says yes.** Suggestions are shown only to the course's teacher. Nothing
   is saved, and no student sees anything, until they pick it.

Only licences that allow reuse are offered, and the author and licence travel with the
picture. No image is generated. Only the topic words go to Wikipedia: never the notes,
the transcript, or anything about a person or an institution.
"""
from __future__ import annotations

import logging
import re
import time

import httpx

from app.ai.materials.images import API as COMMONS, TIMEOUT, _mentions, _plain, licence_ok

logger = logging.getLogger(__name__)

# Originals come from the first, resized copies from the second.
HOSTS = ("https://upload.wikimedia.org/", "https://thumb.wikimedia.org/")
WIKIPEDIA = "https://en.wikipedia.org/w/api.php"
USER_AGENT = "AudaxityNotes/1.0 (educational note illustration)"
THUMB_PX = 960
MIN_PX = 220
MAX_TERMS, MAX_PER_SECTION, MAX_SAVED, MAX_SEARCHES = 4, 4, 3, 8
_MIMES = {"image/jpeg", "image/png", "image/svg+xml", "image/gif"}
# Furniture that appears in many articles and explains none of them.
_FURNITURE = re.compile(
    r"\b(?:logo|icon|symbol|flag|wiktionary|wikisource|wikibooks|commons|portal|ambox|"
    r"question book|edit-clear|padlock|crystal|nuvola|red pog|stub|signature|portrait|"
    r"stamp|coat of arms|text document|ooui|oojs|gnome|wikiversity|book cover|template)\b", re.I)
# Words that say what kind of thing a term is, not which one: a picture titled "Huffman
# tree" does show Huffman coding.
_GENERIC = {"algorithm", "problem", "coding", "method", "theorem", "technique", "principle",
            "function", "process", "approach", "model", "system", "concept", "theory"}
_COMMON = set("""the and for with from that this which are was were has have its their into
not can also used using when where more most other such than then they one two each
between any all may some these those called often many use given known being""".split())


def _vocabulary(text: str) -> set[str]:
    return {w.rstrip("s") for w in re.findall(r"[a-z][a-z-]{3,}", str(text or "").lower())
            if w not in _COMMON}


def terms_for(section: dict) -> list[str]:
    """What to look up: the terms the section defines, then names in its heading."""
    found: list[str] = []
    for item in section.get("definitions") or []:
        if isinstance(item, dict) and item.get("term"):
            found.append(str(item["term"]))
    heading = re.sub(r"^\s*(?:step|part|module)s?\s*[\d&, ]+[:.-]?\s*", "",
                     str(section.get("heading") or ""), flags=re.I)
    found += re.split(r"\s*(?::|;|,| and | & | vs\.? |\bversus\b)\s*", heading)
    out: list[str] = []
    for term in found:
        acronym = re.search(r"\(([A-Z]{2,6})\)", term)
        term = re.sub(r"\([^)]*\)", " ", term)
        term = re.sub(r"^(?:the|a|an|introduction to|concept of|core principles of|defining)\s+",
                      "", " ".join(term.split()), flags=re.I).strip(" .-")
        for candidate in (term, acronym and acronym[1]):
            # One long word or a short phrase names something; a clause does not.
            if candidate and 3 <= len(candidate) <= 60 and len(candidate.split()) <= 5 \
                    and candidate.lower() not in {o.lower() for o in out}:
                out.append(candidate)
    return out[:MAX_TERMS]


def _ask(client: httpx.Client, url: str, params: dict) -> dict:
    """One API call, waiting once when Wikimedia asks for a slower pace."""
    for attempt in range(3):
        response = client.get(url, params={**params, "format": "json", "formatversion": 2})
        if response.status_code != 429 or attempt == 2:
            break
        try:
            wait = float(response.headers.get("retry-after", ""))
        except ValueError:
            wait = 2.0 * (attempt + 1)
        time.sleep(min(8.0, max(1.0, wait)))
    response.raise_for_status()
    return response.json()


def _titles(term: str) -> list[str]:
    """The term as written and as Wikipedia writes titles: "Huffman coding"."""
    first, *rest = term.split()
    # A name keeps its capitals ("Karatsuba algorithm"), so both forms are tried.
    plain = " ".join([first, *(w if w.isupper() else w.lower() for w in rest)])
    return list(dict.fromkeys([term, plain]))


def _articles(client: httpx.Client, terms: list[str]) -> dict[str, dict]:
    """term -> its Wikipedia article, for the terms that have one of their own."""
    asked = {term: _titles(term) for term in terms}
    params = {"action": "query", "redirects": 1,
              "titles": "|".join(dict.fromkeys(t for titles in asked.values() for t in titles)),
              "prop": "extracts|pageprops|images", "exintro": 1, "explaintext": 1,
              "exlimit": "max", "imlimit": "max"}
    moved: dict[str, str] = {}
    pages: dict[str, dict] = {}
    more: dict = {}
    for _ in range(5):  # Long articles are answered in several parts.
        answer = _ask(client, WIKIPEDIA, {**params, **more})
        query = answer.get("query") or {}
        moved.update({item["from"]: item["to"] for key in ("normalized", "redirects")
                      for item in query.get(key) or []})
        for page in query.get("pages") or []:
            if page.get("missing"):
                continue
            kept = pages.setdefault(page["title"], {"title": page["title"], "images": []})
            kept["images"] += page.get("images") or []
            for key in ("extract", "pageprops"):
                if page.get(key):
                    kept[key] = page[key]
        more = answer.get("continue") or {}
        if not more:
            break
    out = {}
    for term in terms:
        for title in asked[term]:
            hops = 0
            while title in moved and hops < 4:
                title, hops = moved[title], hops + 1
            page = pages.get(title)
            if page and page.get("extract") and "disambiguation" not in (page.get("pageprops") or {}):
                out[term] = page
                break
    return out


def _files(client: httpx.Client, files: list[str]) -> dict[str, dict]:
    """Commons' own record of each file: address, size, licence and author."""
    found: dict[str, dict] = {}
    for start in range(0, len(files), 50):
        found.update(_records(client, {"titles": "|".join(files[start:start + 50])}))
    return found


def _search(client: httpx.Client, term: str) -> dict[str, dict]:
    """Commons files whose own title names the term, for a topic without an article picture."""
    return _records(client, {
        "generator": "search", "gsrnamespace": 6, "gsrlimit": 12,
        "gsrsearch": f'intitle:"{term}" filetype:bitmap|drawing'})


def _records(client: httpx.Client, query: dict) -> dict[str, dict]:
    found: dict[str, dict] = {}
    answer = _ask(client, COMMONS, {
        "action": "query", **query, "prop": "imageinfo",
        "iiprop": "url|size|mime|extmetadata", "iiurlwidth": THUMB_PX})
    for page in (answer.get("query") or {}).get("pages") or []:
        info = (page.get("imageinfo") or [None])[0]
        if page.get("missing") or not info:
            continue  # Not on Commons, so it is likely not free to reuse.
        meta = info.get("extmetadata") or {}

        def field(name: str) -> str:
            return _plain((meta.get(name) or {}).get("value"))

        found[page["title"]] = {
            "file": page["title"],
            "title": re.sub(r"^File:|\.[A-Za-z0-9]+$", "", page["title"]).replace("_", " "),
            # Without the tracking parameters the API adds.
            "url": (info.get("thumburl") or info.get("url") or "").split("?")[0],
            "source": info.get("descriptionurl"), "mime": info.get("mime", ""),
            "width": info.get("thumbwidth") or info.get("width") or 0,
            "height": info.get("thumbheight") or info.get("height") or 0,
            "full_width": info.get("width") or 0, "full_height": info.get("height") or 0,
            "author": field("Artist")[:120] or "Unknown author",
            "licence": field("LicenseShortName"),
            "licence_url": field("LicenseUrl") or None,
            "description": field("ImageDescription")[:600],
            "non_free": field("NonFree"),
        }
    return found


def usable(item: dict) -> bool:
    """Free to reuse, a real picture, and big enough to read."""
    width, height = item["full_width"], item["full_height"]
    return bool(
        item["mime"] in _MIMES and item["url"] and item["source"]
        and item["url"].startswith(HOSTS)
        and licence_ok(item["licence"], item["non_free"])
        and not _FURNITURE.search(item["title"])
        # A drawing scales, so only photographs and scans are held to a size.
        and (item["mime"] == "image/svg+xml" or max(width, height) >= MIN_PX)
        and 0.25 <= width / max(1, height) <= 5)


def about_this(article: str, section: dict) -> bool:
    """Whether an article's introduction is about what the section teaches."""
    text = " ".join([str(section.get("heading") or ""), str(section.get("explanation") or ""),
                     *(str(d.get("definition") or "") for d in section.get("definitions") or []
                       if isinstance(d, dict))])
    return len(_vocabulary(article) & _vocabulary(text)) >= 4


def _names_term(item: dict, term: str, article: str) -> int:
    """How plainly the picture says it shows the term. Zero means it does not."""
    title, description = item["title"].lower(), item["description"].lower()
    score = 0
    for name in {term.lower(), article.lower()}:
        if _mentions(title, name):
            score = max(score, 3)
        elif _mentions(description, name):
            score = max(score, 2)
        else:
            words = [w for w in re.findall(r"[a-z]{4,}", name)
                     if w not in _COMMON and w.rstrip("s") not in _GENERIC]
            if words and len(name.split()) > 1 and all(w.rstrip("s") in f"{title} {description}" for w in words):
                score = max(score, 1)
    return score


def public(item: dict, article: str | None) -> dict:
    return {**{key: item[key] for key in ("file", "title", "url", "source", "author", "licence",
                                          "licence_url", "width", "height")}, "article": article}


def suggest(content: dict, client: httpx.Client | None = None,
            section: int | None = None, query: str | None = None) -> list[dict]:
    """Pictures worth a teacher's look, per section. Sections with none say so by absence.

    With `section` and `query` the teacher has named the topic for one section, so their
    word replaces ours, including on whether the article is the right one.
    """
    sections = [s for s in (content or {}).get("sections") or [] if isinstance(s, dict)]
    if query:
        wanted = {section: [query]} if section is not None and section < len(sections) else {}
    else:
        wanted = {index: terms_for(item) for index, item in enumerate(sections)}
    every = list(dict.fromkeys(term for terms in wanted.values() for term in terms))
    if not every:
        return []
    own, client = client is None, client or httpx.Client(
        timeout=TIMEOUT, follow_redirects=True, headers={"User-Agent": USER_AGENT})
    try:
        articles: dict[str, dict] = {}
        for start in range(0, len(every), 10):
            articles.update(_articles(client, every[start:start + 10]))
        matched = [(index, term, articles[term]) for index, terms in wanted.items()
                   for term in terms if term in articles
                   and (query or about_this(articles[term]["extract"], sections[index]))]
        names = list(dict.fromkeys(
            image["title"] for _, _, page in matched for image in page.get("images") or []
            if not _FURNITURE.search(image["title"])
            and re.search(r"\.(?:svg|png|jpe?g|gif)$", image["title"], re.I)))[:200]
        files = {name: item for name, item in _files(client, names).items() if usable(item)}
        # A topic whose article had nothing: a file on Commons named after it. Only for
        # names of two words or more, since one word ("kernel") names too many things.
        named: dict[str, dict[str, dict]] = {}
        shown = {index for index, term, page in matched for image in page.get("images") or []
                 if image["title"] in files and _names_term(files[image["title"]], term, page["title"])}
        for index, terms in wanted.items():
            for term in [] if index in shown else terms:
                if term in named or len(named) >= MAX_SEARCHES:
                    continue
                if query or (len(term.split()) > 1 and term in articles):
                    title = articles[term]["title"] if term in articles else term
                    named[term] = {name: item for name, item in _search(client, title).items()
                                   if usable(item) and _names_term(item, term, title) == 3}
    finally:
        if own:
            client.close()

    out, used = [], set()
    for index, item_section in enumerate(sections):
        ranked = []
        for at, term, page in matched:
            if at != index:
                continue
            for position, image in enumerate(page.get("images") or []):
                item = files.get(image["title"])
                score = _names_term(item, term, page["title"]) if item else 0
                if score:
                    ranked.append((-score, wanted[index].index(term), position, item, page["title"]))
        for order, term in enumerate(wanted.get(index, [])):
            for position, item in enumerate(named.get(term, {}).values()):
                ranked.append((-1, order, position, item, None))
        picked = []
        for _, _, _, item, article in sorted(ranked, key=lambda r: r[:3]):
            if item["file"] in used:
                continue
            used.add(item["file"])
            picked.append(public(item, article))
            if len(picked) == MAX_PER_SECTION:
                break
        if picked:
            out.append({"section": index, "heading": str(item_section.get("heading") or ""),
                        "pictures": picked})
    return out


def confirmed(files: dict[str, str | None], client: httpx.Client | None = None) -> dict[str, dict]:
    """The chosen files, read again from Commons.

    The browser sends only file names. Address, author and licence come from Commons, so
    a request cannot put an arbitrary link or a false credit in front of students.
    """
    if not files:
        return {}
    own, client = client is None, client or httpx.Client(
        timeout=TIMEOUT, follow_redirects=True, headers={"User-Agent": USER_AGENT})
    try:
        found = _files(client, list(files))
    finally:
        if own:
            client.close()
    return {name: public(item, files[name]) for name, item in found.items()
            if name in files and usable(item)}


def with_pictures(content: dict, chosen: dict[int, list[dict]]) -> dict:
    """The note with exactly these pictures. Nothing else in it changes."""
    sections = []
    for index, section in enumerate((content or {}).get("sections") or []):
        section = {**section}
        section.pop("pictures", None)
        if chosen.get(index):
            section["pictures"] = chosen[index]
        sections.append(section)
    return {**content, "sections": sections}
