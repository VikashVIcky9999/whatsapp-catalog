"""Replacement names for stays, so the catalog never shows a stay's real name.

"The Last Resort - Chikmagalur" -> "The Final Resort - Chikmagalur": each word of the name is swapped for a synonym,
stay-type words (Homestay, Resort, ...) and the destination after " - " are kept, and words with no synonym
(usually proper names such as "Doddamane") get a generic word. A title in overrides.csv always wins.
"""

import hashlib
import re
from difflib import SequenceMatcher

KEEP_WORDS = {"the", "and", "&", "of", "at", "by", "in", "on", "a", "an", "-"}

TYPE_WORDS = {
    "homestay", "homestays", "home-stay", "resort", "resorts", "villa", "villas", "cottage", "cottages",
    "estate", "farmhouse", "farmstay", "farm", "stay", "stays", "camp", "camps", "campsite", "tent", "tents",
    "lodge", "inn", "bungalow", "retreat", "residency", "suites", "rooms", "hostel", "dormitory",
}

SYNONYMS = {
    "last": "final", "western": "west", "eastern": "east", "valley": "vale", "green": "emerald",
    "nest": "haven", "river": "stream", "riverside": "streamside", "hill": "peak", "hills": "peaks",
    "hilltop": "summit", "mountain": "summit", "mountains": "summits", "view": "vista", "views": "vistas",
    "coffee": "bean", "mist": "haze", "misty": "hazy", "fog": "mist", "foggy": "misty", "silver": "platinum",
    "leaf": "foliage", "leaves": "foliage", "gold": "amber", "golden": "amber", "blue": "azure",
    "sky": "horizon", "sunrise": "dawn", "sunset": "dusk", "sun": "solar", "forest": "woods",
    "woods": "forest", "wood": "timber", "jungle": "wilds", "lake": "lagoon", "lakeside": "lagoonside",
    "aqua": "water", "water": "aqua", "terra": "earth", "earth": "terra", "stone": "rock", "rock": "stone",
    "garden": "grove", "gardens": "groves", "grove": "orchard", "spring": "fountain", "springs": "fountains",
    "falls": "cascade", "waterfall": "cascade", "cloud": "nimbus", "clouds": "nimbus", "rain": "monsoon",
    "royal": "regal", "grand": "majestic", "paradise": "haven", "heaven": "paradise", "nature": "wild",
    "natures": "wild", "wild": "untamed", "eco": "earthy", "rustic": "country", "old": "vintage",
    "heritage": "legacy", "new": "fresh", "home": "house", "house": "home", "nook": "corner",
    "den": "hideout", "hut": "cabin", "huts": "cabins", "cabin": "hut", "peace": "calm",
    "peaceful": "serene", "serene": "tranquil", "tranquil": "serene", "calm": "still", "happy": "joyful",
    "dream": "vision", "dreams": "visions", "star": "astra", "stars": "astra", "moon": "luna",
    "bird": "wing", "birds": "wings", "elephant": "tusker", "tiger": "stripe", "peacock": "plume",
    "white": "ivory", "black": "ebony", "red": "crimson", "little": "tiny", "big": "grand", "high": "upper",
    "top": "crest", "edge": "brink", "end": "point", "point": "edge", "bliss": "joy", "joy": "bliss",
    "breeze": "wind", "wind": "breeze", "horizon": "skyline", "meadow": "pasture", "meadows": "pastures",
    "pine": "cedar", "palm": "frond", "palms": "fronds", "bamboo": "cane", "orchid": "bloom",
    "flower": "blossom", "rose": "bloom", "lotus": "lily", "emerald": "jade", "crystal": "glass",
    "pearl": "gem", "diamond": "gem", "secret": "hidden", "hidden": "secret", "lost": "hidden",
    "cozy": "snug", "cosy": "snug", "silent": "quiet", "quiet": "silent", "ghat": "pass", "ghats": "ranges", "coorg": "kodagu", "kodagu": "coorg",
    "plantation": "estate", "plantations": "estates", "spice": "aroma", "spices": "aromas",
    "chapters": "pages", "chapter": "page", "mane": "house", "village": "hamlet", "county": "shire",
}

# For words with no synonym (usually proper names). Picked by a stable hash so the alias never changes between runs.
GENERIC_WORDS = ["Serene", "Verdant", "Hillside", "Evergreen", "Wildwood", "Highland", "Tranquil", "Mistvale",
                 "Greenacre", "Silverbrook", "Fernhill", "Cloudrest"]


def _split_title(title):
    """'The Last Resort - Chikmagalur' -> ('The Last Resort', 'Chikmagalur')."""
    if " - " in title:
        name, dest = title.rsplit(" - ", 1)
        return name.strip(), dest.strip()
    return title.strip(), ""


def _match_case(word, template):
    if template.isupper() and len(template) > 1:
        return word.upper()
    if template[:1].isupper():
        return word[:1].upper() + word[1:]
    return word


def _generic(word, used):
    start = int(hashlib.md5(word.lower().encode()).hexdigest(), 16) % len(GENERIC_WORDS)
    for i in range(len(GENERIC_WORDS)):
        candidate = GENERIC_WORDS[(start + i) % len(GENERIC_WORDS)]
        if candidate not in used:
            return candidate
    return GENERIC_WORDS[start]


def alias_name(name):
    """Synonym version of a stay name (without the destination)."""
    out, used = [], set()
    for token in re.split(r"(\s+)", name):
        if not token or token.isspace():
            out.append(token)
            continue
        m = re.match(r"^(\W*)([\w'&-]+?)(\W*)$", token)
        if not m:
            out.append(token)
            continue
        pre, word, post = m.groups()
        low = word.lower()
        if low in KEEP_WORDS or low in TYPE_WORDS:
            new = word
        elif low in SYNONYMS:
            new = _match_case(SYNONYMS[low], word)
        else:
            new = _generic(word, used)
        used.add(new)
        out.append(pre + new + post)
    alias = "".join(out)
    if alias.lower() == name.lower():  # nothing changed (only type words): make it different
        alias = f"{_generic(name, set())} {name}"
    return alias


def make_alias(title):
    name, dest = _split_title(title)
    alias = alias_name(name)
    return f"{alias} - {dest}" if dest else alias


def name_variants(title, alias):
    """[(real_text, replacement), ...] longest first, for hiding the real name in free text."""
    name, dest = _split_title(title)
    alias_n, _ = _split_title(alias)
    pairs = [(title, alias), (name, alias_n)]

    def strip_the(s):
        return re.sub(r"^the\s+", "", s, flags=re.I)

    def strip_type(s):
        words = s.split()
        while len(words) > 1 and words[-1].lower() in TYPE_WORDS:
            words.pop()
        return " ".join(words)

    for fn in (strip_the, strip_type, lambda s: strip_type(strip_the(s))):
        real, new = fn(name), fn(alias_n)
        # Single words ('Last') are too common to replace blindly; proper names are handled by _proper_words.
        if real and real.lower() != name.lower() and len(real.split()) > 1:
            pairs.append((real, new))
    seen, out = set(), []
    for real, new in sorted(pairs, key=lambda p: -len(p[0])):
        if real.lower() not in seen:
            seen.add(real.lower())
            out.append((real, new))
    return out


def _proper_words(title, alias):
    """{real proper-name word: its replacement}, e.g. {'Doddamane': 'Wildwood'}: words with no synonym."""
    name, dest = _split_title(title)
    alias_n, _ = _split_title(alias)
    real_words, new_words = name.split(), alias_n.split()
    if len(real_words) != len(new_words):  # alias from overrides.csv: no word-to-word mapping
        new_words = [alias_n] * len(real_words)
    dest_words = {w.lower() for w in re.findall(r"\w+", dest)}
    mapping = {}
    for real, new in zip(real_words, new_words):
        word = re.sub(r"\W", "", real)
        low = word.lower()
        if len(low) > 3 and low not in KEEP_WORDS | TYPE_WORDS | dest_words and low not in SYNONYMS:
            mapping[word] = new
    return mapping


def _close(a, b):
    return SequenceMatcher(None, a.lower(), b.lower()).ratio() >= 0.8


def hide_name(text, title, alias):
    """Replace every form of the real stay name in text with the alias, including misspelt proper names
    (the page says 'Doddmane' while the H1 says 'Doddamane')."""
    for real, new in name_variants(title, alias):
        text = re.sub(r"(?<!\w)" + re.escape(real) + r"(?!\w)", new, text, flags=re.I)
    proper = _proper_words(title, alias)
    if proper:
        def swap(m):
            word = m.group(0)
            for real, new in proper.items():
                if _close(word, real):
                    return new
            return word
        text = re.sub(r"[A-Za-z][A-Za-z']{3,}", swap, text)
    return text


def leftover_name_words(text, title):
    """Distinctive words of the real name (no synonym, not generic) still present in text."""
    name, dest = _split_title(title)
    dest_words = {w.lower() for w in re.findall(r"\w+", dest)}
    text_words = set(re.findall(r"[A-Za-z][A-Za-z']{3,}", text))
    found = []
    for word in re.findall(r"[\w']+", name):
        low = word.lower()
        if (len(low) > 3 and low not in KEEP_WORDS and low not in TYPE_WORDS and low not in SYNONYMS
                and low not in dest_words and any(_close(w, word) for w in text_words)):
            found.append(word)
    # The full short name surviving would mean replacement failed.
    if re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", text, re.I):
        found.append(name)
    return found
