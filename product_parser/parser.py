"""Parse product pages that mix names, badges, review counts and prices.

Works on HTML you already have. It makes no network requests.
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field

from selectolax.lexbor import LexborHTMLParser as HTMLParser

BASE = "https://shop.example"
log = logging.getLogger("product_parser")

PRICE = r"(\d[\d\s\u00a0\u202f]*(?:[.,]\d+)?)\s*₴"

PRICE_TIGHT = r"(\d[\d\u00a0\u202f]*(?:[.,]\d+)?)\s*₴"

PRICE_RE = re.compile(PRICE)

DISCOUNT_RE = re.compile(r"-\s*(\d{1,2})\s*%")

PRODUCT_ID_RE = re.compile(r"/pr(\d+)")

VARIANT_ID_RE = re.compile(r"[?&]variant=(\d+)")

SKU_RE = re.compile(r"Код\s*товар[уа]\s*:?\s*([A-Za-z]?\d{6})")

SKU_RE_LOOSE = re.compile(
    r"(?:Код\s*товар[уа]|Артикул)\s*:?\s*([A-Za-z]?\d{5,8})(?![\d])"
)

SKU_RE_BARE = re.compile(r"(?<![A-Za-z0-9])([cсCС]\d{6})(?![\d])")

TOTAL_RE = re.compile(r"Показ(?:ати|ать)\s+(\d[\d\s]*)\s+товар")

OUT_OF_STOCK = ("немає в наявності", "нет в наличии")

VARIANT_LINE = re.compile(
    rf"^(?P<shade>.+?)\s*(?:(?P<disc>\d{{1,2}})\s*%)?\s*{PRICE_TIGHT}\s*{PRICE_TIGHT}$"
)

PROMO_PATTERNS = (
    re.compile(r"\d\s*\+\s*\d\s*=\s*\d"),
    re.compile(r"(?<![+\d])\d\s*=\s*\d"),
    re.compile(r"[ДД]о\s*-\d{1,2}%\s*на\s+[^.\d]{4,45}"),
    re.compile("Ексклюзив|Эксклюзив"),
)


def money(raw) -> float | None:
    """Turn a price string such as '1 267,50' into a float."""
    try:
        return float(re.sub(r"[\s\u00a0\u202f]", "", str(raw)).replace(",", "."))
    except (ValueError, TypeError):
        return None


MAX_PLAUSIBLE_PRICE = 20000

KEEP_OUT_OF_STOCK = False

APOSTROPHES = re.compile(r"[\u2018\u2019\u02bc\u00b4`]")


def prices_in(card) -> list[float]:
    """Read prices from leaf nodes only. In joined text, '484' reviews next to '649 ₴' would read as 484649."""
    out: list[float] = []
    for n in card.css("*"):
        if n.child is not None and n.child.tag != "-text":
            continue
        t = n.text(strip=True)
        if not t or "₴" not in t:
            continue
        if re.fullmatch(rf"\s*{PRICE}\s*", t):
            v = money(PRICE_RE.search(t).group(1))
            if v and v <= MAX_PLAUSIBLE_PRICE:
                out.append(v)
    if out:
        return out
    return [
        v
        for v in (
            money(x) for x in PRICE_RE.findall(card.text(separator=" ", strip=True))
        )
        if v and v <= MAX_PLAUSIBLE_PRICE
    ]


def squash(text: str) -> str:
    """Reduce text to plain letters and digits, so accent and apostrophe variants match."""
    t = unicodedata.normalize("NFKD", text)
    t = "".join((c for c in t if not unicodedata.combining(c)))
    return re.sub(r"[^0-9a-z\u0400-\u04ff]", "", t.lower())


def belongs_to_brand(name: str, brand: str) -> bool:
    """Filter out products from recommendation blocks, which belong to other brands."""
    if not brand:
        return True
    return squash(brand) in squash(name)


def guess_brand_from_names(names: list[str]) -> str:
    """Return the longest phrase shared by at least 85% of the product names."""
    if len(names) < 2:
        return ""
    norm = [APOSTROPHES.sub("'", n) for n in names]
    need = max(2, round(len(norm) * 0.85))
    best, words = ("", norm[0].split())
    for i in range(len(words)):
        for j in range(len(words), i, -1):
            cand = " ".join(words[i:j])
            if len(cand) <= len(best) or len(cand) < 3:
                continue
            if sum((cand in n for n in norm)) >= need:
                best = cand
    return best.strip(" ,.-")


@dataclass
class Variant:
    """One shade or size of a product."""

    shade: str
    old_price: float | None = None
    price: float | None = None
    discount_pct: int | None = None
    sku_code: str | None = None
    variant_id: str | None = None
    in_stock: bool = True


@dataclass
class Product:
    """A product with its variants."""

    product_id: str
    name: str
    url: str
    brand: str = ""
    category: str = ""
    promo: str = ""
    variants: list[Variant] = field(default_factory=list)


def detect_brand(tree: HTMLParser, cards: list[Product]) -> str:
    """Guess the brand from shared names, then card labels, then the active filter."""
    by_name = guess_brand_from_names([c.name for c in cards])
    if by_name:
        return by_name
    labels = [c.brand for c in cards if c.brand]
    if labels:
        return Counter(labels).most_common(1)[0][0]
    body = tree.body.text(separator=" ", strip=True) if tree.body else ""
    m = re.search(
        r"(?:Обран[іи]|Выбранные)\s+ф[іи]льтр[иы]:?\s*\d*\s*(?:Очистити|Очистить)\s*(.{2,40}?)\s{2,}",
        body,
    )
    if m:
        return m.group(1).strip()
    return ""


def detect_category(tree: HTMLParser) -> str:
    """Read the category from the heading, or from the page title."""
    h1 = tree.css_first("h1")
    if h1:
        return h1.text(strip=True)
    t = tree.css_first("title")
    return t.text(strip=True).split("—")[0].strip() if t else ""


def detect_total(tree: HTMLParser) -> int | None:
    """Read how many products the page says it has."""
    body = tree.body.text(separator=" ", strip=True) if tree.body else ""
    m = TOTAL_RE.search(body)
    return int(re.sub(r"\s", "", m.group(1))) if m else None


def parse_listing(html: str) -> list[Product]:
    """Find each product link and climb up to the card that holds its price."""
    tree = HTMLParser(html)
    out: dict[str, Product] = {}
    for link in tree.css("a[href]"):
        m = PRODUCT_ID_RE.search(link.attributes.get("href", ""))
        if not m or m.group(1) in out:
            continue
        pid = m.group(1)
        card = link
        for _ in range(6):
            if card.parent is None:
                break
            card = card.parent
            t = card.text(separator=" ", strip=True)
            if "₴" in t or any((s in t.lower() for s in OUT_OF_STOCK)):
                break
        else:
            continue
        text = card.text(separator=" ", strip=True)
        name = (link.attributes.get("title") or link.text(strip=True) or "").strip()
        if len(name) < 5:
            continue
        brand = ""
        idx = text.find(name)
        if idx > 0:
            brand = text[:idx].strip()[-40:].strip()
        prices = prices_in(card)
        disc = DISCOUNT_RE.search(text)
        old = cur = None
        if len(prices) >= 2:
            old, cur = (max(prices[:2]), min(prices[:2]))
        elif prices:
            cur = prices[0]
        p = Product(pid, name, f"{BASE}/ua/pr{pid}/", brand=brand)
        p.variants = [
            Variant(
                "—",
                old if old != cur else None,
                cur,
                int(disc.group(1)) if disc else None,
                in_stock=not any((s in text.lower() for s in OUT_OF_STOCK)),
            )
        ]
        out[pid] = p
    return list(out.values())


def extract_promo(tree: HTMLParser) -> str:
    """Collect promo codes and offer labels from the page."""
    text = tree.body.text(separator=" ", strip=True)[:20000] if tree.body else ""
    found: list[str] = []
    code = re.search(r"промокод(?:ом)?\s+([A-Z0-9]{5,})", text)
    till = re.search(r"[ДдO]о\s+(\d{2}\.\d{2}\.\d{4})", text)
    if code:
        found.append(
            f"промокод {code.group(1)}" + (f" до {till.group(1)}" if till else "")
        )
    for pat in PROMO_PATTERNS:
        for m in pat.finditer(text):
            frag = m.group(0).strip()
            if frag not in found:
                found.append(frag)
    uniq = [f for f in found if not any((f != o and f in o for o in found))]
    return "; ".join(list(dict.fromkeys(uniq))[:3])[:150]


def parse_variants(tree: HTMLParser, pid: str = "") -> list[Variant]:
    """Method 2: read variants from individual page elements."""
    seen: dict[str, Variant] = {}
    for node in tree.css("li, a, button, div, span, option"):
        if len(node.css("li, a, button")) > 1:
            continue
        text = node.text(separator=" ", strip=True)
        if not text or len(text) > 120:
            continue
        href = str(node.attributes.get("href") or node.attributes.get("value") or "")
        vm = VARIANT_ID_RE.search(href)
        vid = vm.group(1) if vm else None
        text = BADGE_NOPCT.sub(" ", text).strip()
        m = VARIANT_LINE.match(text)
        if m and "₴" in text:
            other = PRODUCT_ID_RE.search(href)
            if other and pid and (other.group(1) != pid):
                continue
            shade = clean_shade(m.group("shade").strip(" ,·"))
            p1, p2 = (money(m.group(3)), money(m.group(4)))
            if not valid_shade(shade) or p1 is None or p2 is None:
                continue
            old, cur = (max(p1, p2), min(p1, p2))
            disc = (
                int(m.group("disc"))
                if m.group("disc")
                else round(100 * (old - cur) / old) if old != cur else None
            )
            seen.setdefault(
                shade,
                Variant(shade, old if old != cur else None, cur, disc, variant_id=vid),
            )
        elif (
            KEEP_OUT_OF_STOCK
            and vid
            and ("₴" not in text)
            and (2 < len(text) < 60)
            and (not text.lower().startswith(("показ", "ще", "детал", "подроб")))
        ):
            seen.setdefault(text, Variant(text, variant_id=vid, in_stock=False))
    return list(seen.values())


BADGE_WORD = r"(?:\s*(?:Промокод|Промокоду|Знижка|Скидка|Акція|Акция|Новинка|Бестселер|Бестселлер|Подарунок|Подарок|Ексклюзив|Эксклюзив|\d\s*=\s*\d))*"

TEXT_VARIANT = re.compile(
    rf"([^₴%]{{2,60}}?)\s*(?:(\d{{1,2}})\s*%)?{BADGE_WORD}\s*{PRICE_TIGHT}\s*{PRICE_TIGHT}"
)

SHADE_LABEL = re.compile(r"(?:Відтінок|Оттенок|Колір|Цвет)\s*:", re.I)

SHADE_START = re.compile(r"\d{1,3}(?:[.,]\d{1,2})?\s+\S")

BADGE_NOPCT = re.compile(
    r"\s*(?:\d\s*=\s*\d?|Промокод|Промокоду|Знижка|Скидка|Акція|Акция|Новинка|Бестселер|Бестселлер|Подарунок|Подарок|Ексклюзив|Эксклюзив|Доставка\s*0)\s*",
    re.I,
)

BADGES = re.compile(
    r"\s*(?:\d{1,2}\s*%|\d\s*=\s*\d?|Промокод|Промокоду|Знижка|Скидка|Акція|Акция|Новинка|Бестселер|Бестселлер|Подарунок|Подарок|Ексклюзив|Эксклюзив|Доставка\s*0)\s*",
    re.I,
)


def valid_shade(shade: str) -> bool:
    """Reject names that contain prices or percentages."""
    if not shade or "₴" in shade or "%" in shade:
        return False
    if len(shade) < 2 or len(shade) > 60:
        return False
    return bool(re.search(r"[0-9A-Za-z\u0400-\u04ff]", shade))


def clean_shade(shade: str) -> str:
    """Remove badges and extra spaces from a shade name."""
    return re.sub(r"\s{2,}", " ", BADGES.sub(" ", shade)).strip(" ,·|-")


def shade_key(shade: str) -> str:
    """Key used to match the same shade across methods."""
    return re.sub(r"[^0-9a-z\u0400-\u04ff]", "", clean_shade(shade).lower())


def merge_variants(*groups: list[Variant]) -> list[Variant]:
    """Merge results from all methods, preferring records with an id or a price."""
    best: dict[str, Variant] = {}
    for group in groups:
        for v in group:
            v.shade = clean_shade(v.shade)
            if not valid_shade(v.shade):
                continue
            k = shade_key(v.shade)
            if not k:
                continue
            cur = best.get(k)
            if cur is None:
                best[k] = v
                continue
            if v.variant_id and (not cur.variant_id) or (v.price and (not cur.price)):
                v.shade = cur.shade if len(cur.shade) > len(v.shade) else v.shade
                best[k] = v
    return list(best.values())


def trim_shade(raw: str, selected: str = "") -> str:
    """Remove text stuck to the left side of a shade name."""
    s = raw.replace(selected, " ") if selected else raw
    starts = [m.start() for m in SHADE_START.finditer(s)]
    if starts:
        s = s[starts[-1] :]
    s = s.strip(" ,·|")
    return s or selected


def dedupe_repeat(shade: str) -> str:
    """Collapse a name printed twice, such as 'N2N2' to 'N2'."""
    n = len(shade)
    if n > 3 and n % 2 == 0 and (shade[: n // 2] == shade[n // 2 :]):
        return shade[: n // 2]
    return shade


def unglue_shade_digits(variants: list[Variant]) -> list[Variant]:
    """Move digits back from the price to the name. 'N2629 ₴' is 'N2' at 629 when the other shades cost 629."""
    prices = [v.old_price for v in variants if v.old_price]
    if len(prices) < 2:
        return variants
    counts = Counter(prices)
    top = counts.most_common(1)[0][1]
    mode = min((v for v, c in counts.items() if c == top))
    for v in variants:
        if not v.old_price or v.old_price == mode:
            continue
        odd, norm = (f"{v.old_price:.0f}", f"{mode:.0f}")
        if len(odd) > len(norm) and odd.endswith(norm):
            v.shade = (v.shade + odd[: len(odd) - len(norm)]).strip()
            v.old_price = mode
            if v.price and mode:
                v.discount_pct = round(100 * (mode - v.price) / mode)
    return variants


def drop_inconsistent_numeric(variants: list[Variant]) -> list[Variant]:
    """Drop variants whose base price differs from the clear majority."""
    prices = [v.old_price for v in variants if v.old_price]
    if len(prices) < 2:
        return variants
    counts = Counter(prices)
    top = counts.most_common(1)[0][1]
    mode = min((v for v, c in counts.items() if c == top))
    if top < 2:
        return variants
    return [v for v in variants if v.old_price in (mode, None)]


def parse_variants_from_text(tree: HTMLParser) -> list[Variant]:
    """Method 3: read variants from the joined page text when the layout gives no structure."""
    body = tree.body.text(separator="", strip=True) if tree.body else ""
    m = SHADE_LABEL.search(body)
    if not m:
        return []
    tail = body[m.end() : m.end() + 160].lstrip()
    sel_m = re.match(r"(.{1,60}?)\1", tail)
    selected = sel_m.group(1).strip() if sel_m else ""
    end = re.search(
        "(Особливості товару|Детальніше|Подробнее|Характеристик|Натякнути|Покупці також)",
        body[m.end() :],
    )
    segment = body[m.end() : m.end() + (end.start() if end else 4000)]
    out: dict[str, Variant] = {}
    cursor = 0
    segment = segment.lstrip()
    if selected and segment.startswith(selected + selected):
        rest = segment[len(selected) * 2 :]
        head = re.match(
            rf"\s*(?:(\d{{1,2}})\s*%)?{BADGE_WORD}\s*{PRICE}\s*{PRICE}", rest
        )
        if head:
            p1, p2 = (money(head.group(2)), money(head.group(3)))
            if p1 and p2 and (max(p1, p2) <= MAX_PLAUSIBLE_PRICE):
                old, cur = (max(p1, p2), min(p1, p2))
                disc = (
                    int(head.group(1))
                    if head.group(1)
                    else round(100 * (old - cur) / old) if old != cur else None
                )
                out[selected] = Variant(
                    selected, old if old != cur else None, cur, disc
                )
                cursor = len(selected) * 2 + head.end()
    for mm in TEXT_VARIANT.finditer(segment):
        if mm.start() < cursor:
            continue
        if mm.start() > cursor:
            break
        cursor = mm.end()
        shade = trim_shade(dedupe_repeat(mm.group(1).strip(" ,·|")), selected)
        p1, p2 = (money(mm.group(3)), money(mm.group(4)))
        if not shade or p1 is None or p2 is None:
            continue
        if p1 > 10000000 or p2 > MAX_PLAUSIBLE_PRICE:
            continue
        old, cur = (max(p1, p2), min(p1, p2))
        disc = (
            int(mm.group(2))
            if mm.group(2)
            else round(100 * (old - cur) / old) if old != cur else None
        )
        out.setdefault(shade, Variant(shade, old if old != cur else None, cur, disc))
    fixed = drop_inconsistent_numeric(unglue_shade_digits(list(out.values())))
    for v in fixed:
        v.shade = trim_shade(dedupe_repeat(v.shade), selected)
    seen_shades: set[str] = set()
    result = []
    for v in fixed:
        if not valid_shade(v.shade) or v.shade in seen_shades:
            continue
        seen_shades.add(v.shade)
        result.append(v)
    return result


def parse_variants_from_scripts(tree: HTMLParser, pid: str) -> list[Variant]:
    """Method 1: read variants from JSON in script tags. Most reliable when present."""
    out: dict[str, Variant] = {}

    def as_price(x):
        v = money(x)
        return v if v and v <= MAX_PLAUSIBLE_PRICE else None

    def walk(node):
        if isinstance(node, list):
            for x in node:
                walk(x)
            return
        if not isinstance(node, dict):
            return
        name = None
        for k in ("color", "colour", "shade", "variantName", "colorName", "name"):
            if isinstance(node.get(k), str) and 1 < len(node[k]) < 60:
                name = node[k].strip()
                break
        price = None
        for k in ("price", "currentPrice", "salePrice", "special_price"):
            if node.get(k) is not None:
                price = as_price(node[k])
                if price:
                    break
        old = None
        for k in ("oldPrice", "old_price", "regularPrice", "basePrice", "listPrice"):
            if node.get(k) is not None:
                old = as_price(node[k])
                if old:
                    break
        offers = node.get("offers")
        if price is None and isinstance(offers, (dict, list)):
            o = offers[0] if isinstance(offers, list) and offers else offers
            if isinstance(o, dict):
                price = as_price(o.get("price"))
        sku = node.get("sku") or node.get("skuCode") or node.get("code")
        vid = node.get("variantId") or node.get("variant_id") or node.get("id")
        stock = node.get("inStock", node.get("available", node.get("isAvailable")))
        looks_like_product = any(
            (
                isinstance(node.get(k), (list, dict))
                for k in ("offers", "variants", "items", "skus")
            )
        )
        if name and price and (not name.isdigit()) and (not looks_like_product):
            k = shade_key(name)
            if k and k not in out:
                disc = round(100 * (old - price) / old) if old and old > price else None
                sku_s = str(sku) if sku is not None else ""
                out[k] = Variant(
                    clean_shade(name),
                    old if old and old != price else None,
                    price,
                    disc,
                    sku_code=(
                        sku_s if re.fullmatch(r"[A-Za-z]?\d{5,7}", sku_s) else None
                    ),
                    variant_id=str(vid) if vid and str(vid).isdigit() else None,
                    in_stock=bool(stock) if stock is not None else True,
                )
        for v in node.values():
            walk(v)

    for tag in tree.css("script"):
        text = tag.text() or ""
        if "₴" not in text and "price" not in text.lower():
            continue
        for candidate in _json_candidates(text):
            try:
                walk(json.loads(candidate))
            except (json.JSONDecodeError, RecursionError):
                continue
    return list(out.values())


def _json_candidates(text: str):
    """Yield JSON fragments found in a script."""
    t = text.strip()
    if t.startswith(("{", "[")):
        yield t
        return
    for m in re.finditer(r"=\s*(\{.*?\})\s*(?:;|$)", t, re.S):
        yield m.group(1)


def parse_product_page(html: str, pid: str, fallback: Product) -> Product:
    """Run all three methods on a product page and merge the results."""
    tree = HTMLParser(html)
    h1 = tree.css_first("h1")
    name = h1.text(strip=True) if h1 else fallback.name
    body = tree.body.text(separator=" ", strip=True) if tree.body else ""
    by_script = parse_variants_from_scripts(tree, pid)
    by_node = parse_variants(tree, pid)
    by_text = parse_variants_from_text(tree)
    variants = merge_variants(by_script, by_node, by_text)
    log.debug(
        "variants: script %d + nodes %d + text %d -> %d",
        len(by_script),
        len(by_node),
        len(by_text),
        len(variants),
    )
    p = Product(
        pid,
        name,
        f"{BASE}/ua/pr{pid}/",
        brand=fallback.brand,
        category=fallback.category,
        promo=extract_promo(tree),
        variants=variants,
    )
    if not p.variants:
        p.variants = list(fallback.variants) or [Variant("—")]
    sku = (
        SKU_RE_LOOSE.search(body)
        or SKU_RE.search(body)
        or SKU_RE_BARE.search(body[:6000])
    )
    if not sku:
        log.warning("no product code on %s", p.url)
    if sku:
        for v in p.variants:
            if not v.sku_code:
                v.sku_code = sku.group(1)
    for v in p.variants:
        if v.shade and v.shade in p.name:
            p.name = re.sub(r",?\s*" + re.escape(v.shade) + r"\s*,?", ", ", p.name)
            p.name = re.sub(r"\s*,\s*,", ",", p.name)
            p.name = re.sub(r"\s{2,}", " ", p.name).strip(" ,")
            break
    return p
