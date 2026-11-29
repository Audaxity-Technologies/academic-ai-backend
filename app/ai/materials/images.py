"""Finding openly licensed educational images for the slides that asked for one.

The model never supplies an image or a URL. It describes what the slide needs —
the subject, a few search phrases, and words a correct result must mention — and this
module looks for it on Wikimedia Commons, the largest library of openly licensed
educational media, which publishes each file's licence and author with it.

A result is used only when all of these hold:

- its licence permits reuse in a commercial product: public domain, CC0, CC BY or
  CC BY-SA. Non-commercial (NC), no-derivatives (ND) and anything marked non-free are
  refused;
- its own title, or failing that its description, contains one of the words the
  slide said a correct image must mention. A search engine returns *something* for
  any query; this is what stops "router" returning a woodworking tool;
- it is large enough to project and not an extreme strip or sliver.

When nothing qualifies, the slide is rendered without the image and the deck's notes
say so. An unrelated picture on a projector teaches the wrong thing; an absent one
does not.

Every retrieved image's author, licence and source page are kept with the deck, shown
in small type on the slide that uses it and gathered on a credits slide, which is
what CC BY and CC BY-SA require.

No image is generated. The product has no image model, and a generated illustration
must never be presented as a photograph or a verified technical diagram.
"""
import html
import io
import logging
import os
import re
from pathlib import Path

import httpx
from PIL import Image

from app.schemas.deck import DeckPlan

logger = logging.getLogger(__name__)

API = "https://commons.wikimedia.org/w/api.php"
# Wikimedia asks automated clients to identify themselves. This names the software,
# not any user or institution.
USER_AGENT = "AudaxityDeckBuilder/1.0 (educational slide generation)"
TIMEOUT = 15.0
MAX_PX = 1600
MIN_SOURCE_PX = 500
IMAGE_LAYOUTS = {"image_focus", "concept"}

ALLOWED = ("cc0", "public domain", "pd", "cc by", "cc-by", "attribution")
REFUSED = ("nc", "nd", "non-commercial", "noncommercial", "no derivatives",
           "fair use", "copyrighted")


def enabled() -> bool:
    return os.getenv("DECK_IMAGES", "wikimedia").lower() not in ("off", "none", "0",
                                                                 "false")


def _plain(value: str | None) -> str:
    if not value:
        return ""
    text = re.sub(r"<[^>]+>", " ", value)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def licence_ok(short_name: str, non_free: str | None = None) -> bool:
    name = (short_name or "").lower()
    if non_free and str(non_free).lower() in ("true", "1", "yes"):
        return False
    if not name:
        return False
    tokens = set(re.split(r"[\s\-_/.,()]+", name))
    if tokens & {"nc", "nd"} or any(word in name for word in REFUSED[2:]):
        return False
    return any(name.startswith(prefix) or prefix in name for prefix in ALLOWED)


def _variants(word: str) -> set[str]:
    w = word.lower().strip()
    out = {w}
    if w.endswith("s"):
        out.add(w[:-1])
    else:
        out.add(w + "s")
    return out


def _mentions(text: str, term: str) -> bool:
    # A multi-word term must appear as a phrase: "admin console" is not satisfied by
    # a page that says "admin" in one place and "console" in another.
    return any(re.search(rf"\b{re.escape(form)}\b", text) for form in _variants(term))


def relevance(title: str, description: str, must_mention: list[str]) -> int:
    """Score a result; zero means it does not qualify.

    At least half of the required terms must appear (title or description), and at
    least one of them in the title itself. One generic word matching is not enough:
    a "Lua error" screenshot once passed a gate that only needed "error".
    """
    title_l, desc_l = title.lower(), description.lower()
    in_title = [t for t in must_mention if _mentions(title_l, t)]
    in_desc = [t for t in must_mention if t not in in_title and _mentions(desc_l, t)]
    needed = max(1, -(-len(must_mention) // 2))
    if not in_title or len(in_title) + len(in_desc) < needed:
        return 0
    return 3 * len(in_title) + len(in_desc)


def search(client: httpx.Client, query: str, kind: str) -> list[dict]:
    filetype = "bitmap" if kind == "photo" else "bitmap|drawing"
    params = {
        "action": "query", "format": "json", "generator": "search",
        "gsrsearch": f"{query} filetype:{filetype}", "gsrnamespace": 6,
        "gsrlimit": 10, "prop": "imageinfo",
        "iiprop": "url|size|mime|extmetadata", "iiurlwidth": MAX_PX,
    }
    response = client.get(API, params=params)
    response.raise_for_status()
    pages = (response.json().get("query") or {}).get("pages") or {}
    results = []
    for page in sorted(pages.values(), key=lambda p: p.get("index", 0)):
        info = (page.get("imageinfo") or [{}])[0]
        meta = info.get("extmetadata") or {}
        results.append({
            "title": re.sub(r"^File:|\.[A-Za-z0-9]+$", "", page.get("title", "")),
            "mime": info.get("mime", ""),
            "width": info.get("width") or 0,
            "height": info.get("height") or 0,
            "thumb": info.get("thumburl") or info.get("url"),
            "page": info.get("descriptionurl"),
            "licence": _plain((meta.get("LicenseShortName") or {}).get("value")),
            "licence_url": _plain((meta.get("LicenseUrl") or {}).get("value")),
            "author": _plain((meta.get("Artist") or {}).get("value"))[:120],
            "description": _plain((meta.get("ImageDescription") or {}).get("value"))[:600],
            "non_free": (meta.get("NonFree") or {}).get("value"),
        })
    return results


STOPWORDS = {"the", "and", "with", "showing", "shows", "from", "into", "that", "this",
             "for", "its", "their", "a", "an", "of", "on", "in", "to"}
NOT_A_PHOTO = ("concept", "diagram", "schematic", "logo", "icon", "screenshot", "chart",
               "map", "drawing", "illustration", "clipart", "svg")


def preference(item: dict, subject: str, kind: str) -> int:
    """Rank qualified results: how much of the subject they show, and whether they
    are the kind of picture that was asked for.

    The required words only decide whether a result qualifies. Among those that do,
    one titled "hard disk drive internals" should beat "hard disk front view" when the
    slide asked for the inside of a drive, and a photograph should beat a diagram
    when a photograph was asked for.
    """
    title = item["title"].lower()
    words = {w for w in re.findall(r"[a-z]{4,}", subject.lower()) if w not in STOPWORDS}
    score = min(3, sum(1 for w in words if w in title or w.rstrip("s") in title))
    if kind == "photo":
        if item["mime"] == "image/jpeg":
            score += 1
        if any(word in title for word in NOT_A_PHOTO):
            score -= 3
    return score


def choose(results: list[dict], must_mention: list[str], subject: str = "",
           kind: str = "photo") -> dict | None:
    best, best_score = None, 0
    for item in results:
        if item["mime"] not in ("image/jpeg", "image/png", "image/svg+xml"):
            continue
        if max(item["width"], item["height"]) < MIN_SOURCE_PX or not item["thumb"]:
            continue
        ratio = item["width"] / max(1, item["height"])
        if not 0.33 <= ratio <= 3.2:
            continue
        if not licence_ok(item["licence"], item["non_free"]):
            continue
        score = relevance(item["title"], item["description"], must_mention)
        if score == 0:
            continue
        # Relevance is the gate; preference only orders what passed it, and a result
        # that is plainly the wrong kind of picture can still lose its place.
        score += preference(item, subject, kind)
        if score > best_score:
            best, best_score = item, score
    return best


def _save(client: httpx.Client, url: str, destination: Path) -> tuple[Path, int, int]:
    response = client.get(url)
    response.raise_for_status()
    image = Image.open(io.BytesIO(response.content))
    image.load()
    has_alpha = image.mode in ("RGBA", "LA", "P")
    image = image.convert("RGBA" if has_alpha else "RGB")
    image.thumbnail((MAX_PX, MAX_PX), Image.LANCZOS)
    if has_alpha:
        # Transparent drawings are flattened onto white so they read on the slide.
        flat = Image.new("RGB", image.size, (255, 255, 255))
        flat.paste(image, mask=image.split()[-1])
        image = flat
    path = destination.with_suffix(".png" if has_alpha else ".jpg")
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, quality=90)
    return path, image.width, image.height


def fetch_images(plan: DeckPlan, asset_dir: str | Path,
                 client: httpx.Client | None = None) -> DeckPlan:
    """Retrieve an image for every slide that requested one. Returns an updated plan.

    Failures never fail the deck: a slide whose image cannot be found or fetched is
    rendered without it and the plan's notes record why.
    """
    # Only for layouts that actually draw an image. Fetching for any other layout
    # would credit a picture no student ever sees.
    requests = [(s.id, s.image) for s in plan.slides
                if s.image is not None and s.layout in IMAGE_LAYOUTS]
    if not requests:
        return plan
    notes, assets = list(plan.notes), [a for a in plan.assets]
    if not enabled():
        notes.append("Image retrieval is switched off (DECK_IMAGES=off); slides that "
                     "asked for an image are shown without one.")
        return plan.model_copy(update={"notes": notes})

    own_client = client is None
    client = client or httpx.Client(timeout=TIMEOUT, follow_redirects=True,
                                    headers={"User-Agent": USER_AGENT})
    try:
        for slide_id, wanted in requests:
            chosen = None
            try:
                for query in wanted.search:
                    chosen = choose(search(client, query, wanted.kind),
                                    wanted.must_mention, wanted.subject, wanted.kind)
                    if chosen:
                        break
                if chosen is None:
                    notes.append(f"Slide {slide_id}: no openly licensed image of "
                                 f"\"{wanted.subject}\" matched; shown without it.")
                    continue
                path, width, height = _save(client, chosen["thumb"],
                                            Path(asset_dir) / f"slide-{slide_id:02d}")
            except (httpx.HTTPError, OSError, ValueError) as exc:
                logger.warning("Image for slide %s failed: %s", slide_id, exc)
                notes.append(f"Slide {slide_id}: the image could not be retrieved "
                             f"({type(exc).__name__}); shown without it.")
                continue
            assets.append({
                "slide": slide_id, "file": path.name, "title": chosen["title"],
                "author": chosen["author"] or "Unknown author",
                "licence": chosen["licence"], "licence_url": chosen["licence_url"],
                "source": chosen["page"], "width": width, "height": height,
                "provider": "Wikimedia Commons",
            })
    finally:
        if own_client:
            client.close()
    return plan.model_copy(update={"notes": notes, "assets": assets})
