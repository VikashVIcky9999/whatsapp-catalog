"""Build a Meta (WhatsApp Business) catalog feed from selected sahyadristays.com stay pages.

Usage:  python build_catalog.py

Reads   urls.txt        one stay URL per line (# comments and blank lines ignored)
        overrides.csv   optional hand-fixes: url,title,price,description,image_link
Writes  output/whatsapp_catalog.csv
        output/preview.md
        ids.csv         permanent short code (SS-0001, ...) per stay URL; new stays get the next number

Customers never see a stay's real name or page: the title is a synonym alias (see aliases.py), the real name is
replaced in the description, and every item links to the homepage.
"""

import csv
import logging
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

import requests

from aliases import hide_name, leftover_name_words, make_alias
from stay_parser import format_description, inr, parse_price, parse_stay, slug_from_url, strip_utm

HERE = Path(__file__).resolve().parent
URLS_FILE = HERE / "urls.txt"
OVERRIDES_FILE = HERE / "overrides.csv"
IDS_FILE = HERE / "ids.csv"
ID_PREFIX = "SS-"
ITEM_LINK = "https://sahyadristays.com"   # every item links here, never to the stay's own page
OUTPUT_DIR = HERE / "output"
FEED_FILE = OUTPUT_DIR / "whatsapp_catalog.csv"
PREVIEW_FILE = OUTPUT_DIR / "preview.md"

USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
REQUEST_DELAY = 1.5          # seconds between requests to the server
MAX_DESCRIPTION = 9000       # Meta's hard limit is 9,999
MAX_TITLE = 150
MAX_EXTRA_IMAGES = 10
BRAND = "Sahyadri Stays"

FEED_COLUMNS = [
    "id", "title", "description", "availability", "condition", "price", "link",
    "image_link", "additional_image_link", "brand", "origin_country",
    "wa_compliance_category", "custom_label_0", "custom_label_1",
]
OVERRIDE_COLUMNS = ["url", "title", "price", "description", "image_link"]

log = logging.getLogger("catalog")


# ---------------------------------------------------------------- HTTP

class PoliteSession:
    """requests.Session that waits REQUEST_DELAY between requests."""

    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": USER_AGENT,
            "Accept-Language": "en-IN,en;q=0.9",
        })
        self._last = 0.0

    def _wait(self):
        elapsed = time.monotonic() - self._last
        if elapsed < REQUEST_DELAY:
            time.sleep(REQUEST_DELAY - elapsed)
        self._last = time.monotonic()

    def get(self, url, retries=2):
        for attempt in range(retries + 1):
            self._wait()
            try:
                resp = self.session.get(url, timeout=30)
                resp.raise_for_status()
                resp.encoding = resp.encoding or "utf-8"
                return resp.text
            except requests.RequestException as e:
                if attempt == retries:
                    raise
                log.info("  retrying %s (%s)", url, e)

    def image_ok(self, url):
        """True if url answers with an image content type."""
        self._wait()
        try:
            resp = self.session.head(url, timeout=20, allow_redirects=True)
            return resp.ok and resp.headers.get("Content-Type", "").startswith("image/")
        except requests.RequestException:
            return False


# ---------------------------------------------------------------- inputs

def norm_url(url):
    """Key for matching URLs: ignores scheme, www., utm_ params and trailing slash."""
    parts = urlsplit(strip_utm(url.strip()))
    host = parts.netloc.lower().removeprefix("www.")
    query = f"?{parts.query}" if parts.query else ""
    return f"{host}{parts.path.rstrip('/')}{query}"


def read_urls():
    if not URLS_FILE.exists():
        sys.exit(f"Missing {URLS_FILE.name}: add one stay page URL per line.")
    urls, seen = [], set()
    for line in URLS_FILE.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if norm_url(line) in seen:
            log.warning("Duplicate URL in urls.txt skipped: %s", line)
            continue
        seen.add(norm_url(line))
        urls.append(line)
    return urls


def read_overrides():
    if not OVERRIDES_FILE.exists():
        with OVERRIDES_FILE.open("w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow(OVERRIDE_COLUMNS)
        return {}
    overrides = {}
    with OVERRIDES_FILE.open(newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            url = (row.get("url") or "").strip()
            if not url:
                continue
            filled = {k: v.strip() for k, v in row.items()
                      if k in OVERRIDE_COLUMNS and k != "url" and v and v.strip()}
            if filled:
                overrides[norm_url(url)] = filled
    return overrides


def read_previous_feed():
    """Rows of the last successful build, keyed by id."""
    if not FEED_FILE.exists():
        return {}
    with FEED_FILE.open(newline="", encoding="utf-8") as f:
        return {r["id"]: r for r in csv.DictReader(f) if r.get("id")}


def assign_ids(urls):
    """{norm_url: 'SS-0001', ...}. Codes are permanent: stored in ids.csv and never reused or renumbered,
    so a stay keeps its catalog item even if urls.txt is reordered or the stay is removed and added back."""
    ids = {}
    if IDS_FILE.exists():
        with IDS_FILE.open(newline="", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                if row.get("url") and row.get("id"):
                    ids[norm_url(row["url"])] = (row["url"], row["id"].strip())
    numbers = [int(m.group(1)) for _, code in ids.values() if (m := re.search(r"(\d+)$", code))]
    next_number = max(numbers, default=0) + 1
    added = False
    for url in urls:
        key = norm_url(url)
        if key not in ids:
            ids[key] = (strip_utm(url), f"{ID_PREFIX}{next_number:04d}")
            log.info("New stay code %s for %s", ids[key][1], strip_utm(url))
            next_number += 1
            added = True
    if added or not IDS_FILE.exists():
        with IDS_FILE.open("w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["url", "id"])
            writer.writerows(sorted(ids.values(), key=lambda r: r[1]))
    return {key: code for key, (_, code) in ids.items()}


# ---------------------------------------------------------------- images

def is_jpg_png(url):
    return bool(re.search(r"\.(jpe?g|png)$", urlsplit(url).path, re.I))


def to_jpg_png(url, http):
    """Return a JPG/PNG URL for an image, swapping .webp for .jpeg/.jpg/.png if needed."""
    if not url:
        return ""
    if is_jpg_png(url):
        return url
    path = urlsplit(url).path
    if re.search(r"\.webp$", path, re.I):
        base = url[: url.lower().rfind(".webp")]
        for ext in (".jpeg", ".jpg", ".png", ".JPG", ".JPEG"):
            if http.image_ok(base + ext):
                return base + ext
    return ""


def pick_gallery(gallery, main_image):
    """Up to MAX_EXTRA_IMAGES JPG/PNG gallery images, excluding the main image.
    WebP gallery images are skipped (not probed) to keep requests to a minimum."""
    picked = []
    for url in gallery:
        if url != main_image and is_jpg_png(url) and url not in picked:
            picked.append(url)
        if len(picked) == MAX_EXTRA_IMAGES:
            break
    return picked


# ---------------------------------------------------------------- build

def fit_description(text):
    """Trim whole lines from the end until the description fits."""
    if len(text) <= MAX_DESCRIPTION:
        return text
    cut = text[:MAX_DESCRIPTION]
    return cut[: cut.rfind("\n")].rstrip()


def normalize_price(value):
    """'1950', 'Rs. 1,950', '1950 INR' -> '1950 INR'."""
    m = re.search(r"[\d,]+(?:\.\d+)?", value)
    return f"{m.group(0).replace(',', '')} INR" if m else ""


def check_stay(stay, warn):
    """Log warnings for missing data and conflicting prices."""
    prices = [p for p, _ in stay["pricing"]]
    if not prices and not stay["starting_price"]:
        warn("no pricing found (no price table/list and no 'Starting from' price)")
    elif not prices:
        warn(f"no price table found; using 'Starting from' price Rs. {inr(stay['starting_price'])}")
    if prices and stay["starting_price"] and stay["starting_price"] != min(prices):
        warn(f"conflicting prices: 'Starting from' says Rs. {inr(stay['starting_price'])} "
             f"but lowest package price is Rs. {inr(min(prices))} (feed uses {inr(min(prices))})")
    meta_price = parse_price(stay["meta_description"])
    lowest = min(prices) if prices else stay["starting_price"]
    if meta_price and lowest and meta_price != lowest:
        warn(f"conflicting prices: meta description says Rs. {inr(meta_price)}, page price is Rs. {inr(lowest)}")
    if not stay["location"]:
        warn("no location found in Stay Overview")


def build_row(url, code, stay, override, http, warn):
    check_stay(stay, warn)

    prices = [p for p, _ in stay["pricing"]]
    lowest = min(prices) if prices else stay["starting_price"]
    price = f"{lowest} INR" if lowest else ""

    image = to_jpg_png(stay["og_image"], http)
    if stay["og_image"] and not image:
        warn(f"og:image is not JPG/PNG and no JPG/PNG version was found: {stay['og_image']}")
    if not image:
        gallery_jpg = [g for g in stay["gallery"] if is_jpg_png(g)]
        if gallery_jpg:
            image = gallery_jpg[0]
            warn(f"using first gallery image as main image: {image}")
        else:
            warn("no usable image found")

    # The real stay name must never reach customers: alias in the title, alias in the description.
    alias = override.get("title") or make_alias(stay["title"])
    description = hide_name(override.get("description", "").replace("\\n", "\n") or format_description(stay),
                            stay["title"], alias)
    leftovers = leftover_name_words(f"{alias}\n{description}", stay["title"])
    if leftovers:
        warn(f"real name may still show ({', '.join(leftovers)}); set a title/description in overrides.csv")

    row = {
        "id": code,
        "title": alias[:MAX_TITLE],
        "description": fit_description(description),
        "availability": "in stock",
        "condition": "new",
        "price": price,
        "link": ITEM_LINK,
        "image_link": image,
        "additional_image_link": "",
        "brand": BRAND,
        "origin_country": "IN",
        "wa_compliance_category": "COUNTRY_ORIGIN_EXEMPT",
        "custom_label_0": stay["property_type"],
        "custom_label_1": stay["destination"],
    }

    # Hand-made fixes from overrides.csv win over scraped values (title/description are applied above).
    for key, value in override.items():
        if key == "price":
            value = normalize_price(value)
            if not value:
                warn(f"override price {override['price']!r} is not a number; ignored")
                continue
            row[key] = value
        elif key == "image_link":
            row[key] = value
        log.info("  override applied: %s", key)

    if override.get("image_link") and not is_jpg_png(row["image_link"]):
        warn(f"override image_link is not a .jpg/.jpeg/.png URL: {row['image_link']}")
    if not row["price"]:
        warn("row has NO price; Meta will reject it (add a price in overrides.csv)")
    if not row["image_link"]:
        warn("row has NO image; Meta will reject it (add image_link in overrides.csv)")

    row["additional_image_link"] = ",".join(pick_gallery(stay["gallery"], row["image_link"]))
    return row


# ---------------------------------------------------------------- outputs

def write_feed(rows):
    OUTPUT_DIR.mkdir(exist_ok=True)
    tmp = FEED_FILE.with_suffix(".tmp")
    with tmp.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FEED_COLUMNS, quoting=csv.QUOTE_ALL)
        writer.writeheader()
        writer.writerows(rows)
    tmp.replace(FEED_FILE)


def write_preview(rows, warnings):
    lines = ["# WhatsApp catalog preview", "",
             f"{len(rows)} stays. Generated {time.strftime('%Y-%m-%d %H:%M')}.", ""]
    for row in rows:
        lines += [
            f"## {row['title']}", "",
            f"- **Code:** {row['id']} (stay page: see ids.csv)",
            f"- **Price:** {row['price'] or '⚠️ MISSING'}",
            f"- **Link:** {row['link']}",
            f"- **Image:** {row['image_link'] or '⚠️ MISSING'}",
            "",
        ]
        if row["image_link"]:
            lines += [f"![{row['title']}]({row['image_link']})", ""]
        lines += [
            f"- **Type / destination:** {row['custom_label_0']} / {row['custom_label_1']}",
            f"- **Extra images:** {len(row['additional_image_link'].split(',')) if row['additional_image_link'] else 0}",
            f"- **Description length:** {len(row['description'])} characters",
            "",
        ]
        for w in warnings.get(row["id"], []):
            lines.append(f"> ⚠️ {w}")
        if warnings.get(row["id"]):
            lines.append("")
        lines += ["```text", row["description"], "```", "", "---", ""]
    PREVIEW_FILE.write_text("\n".join(lines), encoding="utf-8")


# ---------------------------------------------------------------- main

def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)-7s %(message)s")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")

    urls = read_urls()
    if not urls:
        sys.exit("urls.txt has no URLs.")
    overrides = read_overrides()
    previous = read_previous_feed()
    ids = assign_ids(urls)
    http = PoliteSession()

    rows, warnings, failed = [], {}, 0
    for i, url in enumerate(urls, 1):
        code = ids[norm_url(url)]
        log.info("[%d/%d] %s %s", i, len(urls), code, strip_utm(url))
        page_warnings = warnings.setdefault(code, [])

        def warn(msg, _list=page_warnings, _id=f"{code} {slug_from_url(url)}"):
            _list.append(msg)
            log.warning("  %s: %s", _id, msg)

        try:
            html = http.get(url)
            stay = parse_stay(html, url)
            if not stay["title"]:
                raise ValueError("no stay name (H1) found; is this a stay page?")
            rows.append(build_row(url, code, stay, overrides.get(norm_url(url), {}), http, warn))
        except Exception as e:  # keep going; one bad page must not break the feed
            failed += 1
            old = previous.get(code)
            if old:
                warn(f"could not fetch/parse ({e}); keeping the row from the previous build")
                rows.append({k: old.get(k, "") for k in FEED_COLUMNS})
            else:
                warn(f"could not fetch/parse ({e}); stay left out of the feed")

    if not rows:
        sys.exit("No stays could be built; existing feed left unchanged.")

    write_feed(rows)
    write_preview(rows, warnings)

    n_warn = sum(len(w) for w in warnings.values())
    log.info("")
    log.info("Done: %d stays -> %s", len(rows), FEED_FILE.relative_to(HERE))
    log.info("      preview  -> %s", PREVIEW_FILE.relative_to(HERE))
    log.info("      %d warning(s), %d page(s) failed", n_warn, failed)


if __name__ == "__main__":
    main()
