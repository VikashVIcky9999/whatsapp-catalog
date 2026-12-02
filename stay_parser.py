"""Parse a sahyadristays.com stay page into structured data.

The page is flattened into a sequence of blocks (headings, paragraphs, lists,
tables). Every block is filed under the most recent heading, and sections are
then found by keywords in their heading text, so wording changes such as
"Price at X" vs "Pricing at X" or <h2> vs <p><strong> headings don't matter.
"""

import re
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

SKIP_TAGS = {"script", "style", "svg", "noscript", "form", "button", "input", "label", "template"}
HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5"}

# Section keyword rules: first heading that matches wins.
SECTION_KEYWORDS = {
    "about": [r"^about\b"],
    "pricing": [r"\bpric(e|es|ing)\b", r"\btariff", r"\brates?\b"],
    "facilities": [r"facilit", r"amenit"],
    "activities": [r"activit", r"\bgames\b"],
    "nearby": [r"nearby", r"attraction", r"places to visit", r"sightseeing", r"places near"],
    "inclusions": [r"\binclu(ded|sions?)\b"],
    "exclusions": [r"\bexclu(ded|sions?)\b"],
}
# Headings that look like a section but are not (FAQ questions, etc.)
HEADING_EXCLUDE = re.compile(r"^(?!what.?s (in|ex)cluded).*\?$|frequently asked", re.I)

PRICE_RE = re.compile(r"(?:rs\.?|inr|₹)\s*([\d,]{3,})(?:\s*/-)?", re.I)


def clean(text):
    return re.sub(r"\s+", " ", (text or "").replace("\xa0", " ")).strip()


def strip_utm(url):
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if not k.lower().startswith("utm_")]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))


def slug_from_url(url):
    return urlsplit(url).path.rstrip("/").split("/")[-1]


def parse_price(text):
    """First rupee amount in text as int, or None."""
    m = PRICE_RE.search(text or "")
    if not m:
        return None
    digits = m.group(1).replace(",", "")
    return int(digits) if digits.isdigit() else None


# ---------------------------------------------------------------- flattening

def _is_bold_heading(p):
    """<p><strong>Pricing at X</strong></p> style pseudo-headings."""
    text = clean(p.get_text())
    if not text or len(text) > 90:
        return False
    bold = clean(" ".join(b.get_text() for b in p.find_all(["strong", "b"])))
    return bold == text


def _list_items(ul):
    items = []
    for li in ul.find_all("li"):
        if li.find(["ul", "ol"]):
            continue  # wrapper item; its nested leaves are collected separately
        text = clean(li.get_text(" "))
        if text:
            items.append(text)
    return items


def _table_rows(table):
    rows = []
    for tr in table.find_all("tr"):
        cells = [clean(c.get_text(" ")) for c in tr.find_all(["th", "td"])]
        if any(cells):
            rows.append({"cells": cells, "header": all(c.name == "th" for c in tr.find_all(["th", "td"]))})
    return rows


def flatten(node, out):
    for child in node.children:
        if isinstance(child, Comment) or not isinstance(child, Tag):
            continue
        name = child.name
        if name in SKIP_TAGS:
            continue
        if name in HEADING_TAGS:
            text = clean(child.get_text(" "))
            if text:
                out.append({"type": "heading", "text": text})
        elif name == "p":
            text = clean(child.get_text(" "))
            if not text:
                continue
            out.append({"type": "heading" if _is_bold_heading(child) else "para", "text": text})
        elif name in ("ul", "ol"):
            items = _list_items(child)
            if items:
                out.append({"type": "list", "items": items})
        elif name == "table":
            rows = _table_rows(child)
            if rows:
                out.append({"type": "table", "rows": rows})
        else:
            flatten(child, out)
    return out


def group_sections(blocks):
    """[(heading_text, [blocks...]), ...] in page order."""
    sections = []
    current = ("", [])
    for b in blocks:
        if b["type"] == "heading":
            sections.append(current)
            current = (b["text"], [])
        else:
            current[1].append(b)
    sections.append(current)
    return [s for s in sections if s[0] or s[1]]


def find_section(sections, key):
    patterns = SECTION_KEYWORDS[key]
    for heading, blocks in sections:
        if HEADING_EXCLUDE.search(heading):
            continue
        if any(re.search(p, heading, re.I) for p in patterns) and blocks:
            return heading, blocks
    return None, []


# ---------------------------------------------------------------- extractors

def section_items(blocks):
    """Bullet items from a section: lists, plus tables flattened to lines."""
    items = []
    for b in blocks:
        if b["type"] == "list":
            items.extend(b["items"])
        elif b["type"] == "table":
            items.extend(_table_as_items(b["rows"]))
    return _dedupe(items)


def _table_as_items(rows):
    """Header row + one data row (e.g. Outdoor Games | Indoor Games) becomes
    'Outdoor Games: ...'; otherwise each row is joined with ' - '."""
    header = next((r["cells"] for r in rows if r["header"]), None)
    data = [r["cells"] for r in rows if not r["header"]]
    items = []
    if header and len(data) == 1 and len(header) == len(data[0]) and len(header) > 1:
        for h, v in zip(header, data[0]):
            if v:
                items.append(f"{h}: {v}")
        return items
    for cells in data:
        line = " - ".join(c for c in cells if c)
        if line:
            items.append(line)
    return items


def _dedupe(items):
    seen, out = set(), []
    for i in items:
        k = i.lower()
        if k not in seen:
            seen.add(k)
            out.append(i)
    return out


def extract_pricing(blocks):
    """[(price_int, label), ...] from a pricing table or list."""
    prices = []
    for b in blocks:
        if b["type"] == "table":
            header = next((r["cells"] for r in b["rows"] if r["header"]), [])
            for r in b["rows"]:
                if r["header"]:
                    continue
                cells = r["cells"]
                price_idx = next((i for i, c in enumerate(cells) if parse_price(c)), None)
                if price_idx is None:
                    continue
                label = next((c for i, c in enumerate(cells) if i != price_idx and c), "")
                prices.append((parse_price(cells[price_idx]), label))
        elif b["type"] in ("list", "para"):
            for text in b.get("items", [b.get("text", "")]):
                price = parse_price(text)
                if price is None:
                    continue
                prices.append((price, _price_label(text)))
    return prices


def _price_label(text):
    """'Breakfast and Dinner: Rs. 1,950 per person per night' -> 'Breakfast and Dinner'."""
    label = PRICE_RE.sub("", text)
    label = re.sub(r"\b(per|/)\s*(person|head|pax|couple|room)?\s*(per|/)?\s*(night|day)?\b", " ", label, flags=re.I)
    label = re.sub(r"\(\s*\)", "", label)
    return clean(label).strip(" :-–—,()")


def extract_about(sections, stay_name):
    _, blocks = find_section(sections, "about")
    paras = [b["text"] for b in blocks if b["type"] == "para"]
    return " ".join(paras)


def shorten(text, max_sentences=4):
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z])", clean(text))
    return " ".join(sentences[:max_sentences])


def extract_overview(soup):
    """{'property type': 'Resort', 'location': 'Tarikere, Chikmagalur', ...}"""
    overview = {}
    for label in soup.select(".overview-details-label"):
        sib = label.find_next_sibling()
        if sib is not None:
            overview[clean(label.get_text()).lower()] = clean(sib.get_text(" "))
    if overview:
        return overview
    # Fallback: "Location: X" style text anywhere near the top.
    text = clean(soup.get_text(" "))
    for key in ("property type", "location", "ideal for", "when to go"):
        m = re.search(key + r"\s*:?\s*([A-Z][^|•\n]{2,60}?)\s{2,}", text, re.I)
        if m:
            overview[key] = clean(m.group(1))
    return overview


def extract_starting_price(soup):
    el = soup.select_one(".tour-price-amount") or soup.select_one(".tour-price")
    if el:
        m = re.search(r"([\d,]{3,})", el.get_text(" "))
        if m:
            return int(m.group(1).replace(",", ""))
    m = re.search(r"starting from\s*(?:inr|rs\.?|₹)\s*([\d,]{3,})", clean(soup.get_text(" ")), re.I)
    return int(m.group(1).replace(",", "")) if m else None


def extract_destination(soup, location, stay_name):
    for a in soup.select("nav[aria-label=Breadcrumb] a[href*='/destination/'], .breadcrumb-tr a[href*='/destination/']"):
        m = re.search(r"/destination/([^/]+)", a["href"])
        if m:
            return m.group(1).replace("-", " ").title()
    if location and "," in location:
        return location.split(",")[-1].strip()
    if " - " in stay_name:
        return stay_name.rsplit(" - ", 1)[1].strip()
    return location or ""


def meta(soup, *, prop=None, name=None):
    tag = soup.find("meta", attrs={"property": prop} if prop else {"name": name})
    return clean(tag.get("content")) if tag and tag.get("content") else ""


def extract_gallery(soup):
    gallery = soup.select_one(".section-gallery-tr") or soup.select_one("[class*=gallery]")
    imgs = gallery.find_all("img") if gallery else []
    urls = []
    for img in imgs:
        src = img.get("src") or img.get("data-src") or ""
        if src.startswith("http") and src not in urls:
            urls.append(src)
    return urls


# ---------------------------------------------------------------- description

def inr(amount):
    """Indian digit grouping: 125000 -> '1,25,000'."""
    s = str(int(amount))
    if len(s) <= 3:
        return s
    head, tail = s[:-3], s[-3:]
    head = re.sub(r"(\d)(?=(\d{2})+$)", r"\1,", head)
    return f"{head},{tail}"


def format_description(stay, max_sentences=4):
    """WhatsApp-style description. Missing sections are left out."""
    parts = []
    if stay["location"]:
        parts.append(f"📌 {stay['location']}")
    if stay["about"]:
        parts.append(shorten(stay["about"], max_sentences))

    def bullet_section(heading, items):
        if items:
            parts.append(f"*{heading}:*\n\n" + "\n".join(f"- {i}" for i in items))

    if stay["pricing"]:
        parts.append("*The prices mentioned are per person per night*")
        lines = [f"Rs. {inr(p)} ({label})" if label else f"Rs. {inr(p)}"
                 for p, label in stay["pricing"]]
        bullet_section("Pricing", lines)
    bullet_section("Inclusions", stay["inclusions"])
    bullet_section("Activities", stay["activities"])
    bullet_section("Places to visit", stay["nearby"])
    return "\n\n".join(parts)


# ---------------------------------------------------------------- main entry

def parse_stay(html, url):
    soup = BeautifulSoup(html, "html.parser")
    for c in soup.find_all(string=lambda s: isinstance(s, Comment)):
        c.extract()

    h1 = soup.find("h1")
    title = clean(h1.get_text(" ")) if h1 else meta(soup, prop="og:title")
    short_name = title.rsplit(" - ", 1)[0].strip() if " - " in title else title

    root = soup.select_one(".content-left-tr") or soup.body or soup
    sections = group_sections(flatten(root, []))

    overview = extract_overview(soup)
    location = overview.get("location", "")

    _, price_blocks = find_section(sections, "pricing")
    pricing = extract_pricing(price_blocks)

    about = extract_about(sections, title)
    if not about:
        short = soup.select_one(".section-short-description-tr")
        about = clean(short.get_text(" ")) if short else meta(soup, prop="og:description")

    return {
        "url": url,
        "id": slug_from_url(url),
        "title": title,
        "short_name": short_name,
        "property_type": overview.get("property type", ""),
        "location": location,
        "destination": extract_destination(soup, location, title),
        "overview": overview,
        "starting_price": extract_starting_price(soup),
        "pricing": pricing,
        "about": about,
        "facilities": section_items(find_section(sections, "facilities")[1]),
        "activities": section_items(find_section(sections, "activities")[1]),
        "nearby": section_items(find_section(sections, "nearby")[1]),
        "inclusions": section_items(find_section(sections, "inclusions")[1]),
        "exclusions": section_items(find_section(sections, "exclusions")[1]),
        "og_image": meta(soup, prop="og:image"),
        "og_description": meta(soup, prop="og:description"),
        "meta_description": meta(soup, name="description"),
        "gallery": extract_gallery(soup),
    }
