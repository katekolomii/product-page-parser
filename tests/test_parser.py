from pathlib import Path

from product_parser import Product, Variant, parse_listing, parse_product_page, storage
from product_parser.parser import (
    belongs_to_brand,
    dedupe_repeat,
    guess_brand_from_names,
    money,
    unglue_shade_digits,
)

SAMPLES = Path(__file__).parent.parent / "samples"


def load(pid):
    html = (SAMPLES / f"product_{pid}.html").read_text(encoding="utf-8")
    return parse_product_page(html, pid, Product(pid, "", ""))


def test_shade_number_is_not_read_as_part_of_the_price():
    prices = {v.shade: (v.old_price, v.price) for v in load("1001").variants}
    assert prices == {"176": (649, 366), "181": (649, 366), "N2": (649, 366)}


def test_variants_from_embedded_json():
    found = {v.shade: (v.price, v.sku_code) for v in load("1002").variants}
    assert found == {"Rose Demo": (199, "c100002"), "Plum Demo": (210, "c100003")}


def test_review_count_is_not_read_as_part_of_the_price():
    html = (SAMPLES / "listing.html").read_text(encoding="utf-8")
    first, second = (p.variants[0] for p in parse_listing(html))
    assert (first.old_price, first.price, first.discount_pct) == (649, 366, 43)
    assert second.price == 1267


def test_digits_move_back_to_the_shade_name():
    variants = [
        Variant("N1", 629, 441),
        Variant("N3", 629, 441),
        Variant("N", 2629, 441),
    ]
    fixed = unglue_shade_digits(variants)[2]
    assert (fixed.shade, fixed.old_price) == ("N2", 629)


def test_brand_matching():
    names = ["Помада Démo’s Lab Velvet", "Туш Démo’s Lab Long", "Тіні Démo’s Lab Soft"]
    assert guess_brand_from_names(names) == "Démo's Lab"
    assert belongs_to_brand("Помада DEMOS LAB", "Démo’s Lab")


def test_small_helpers():
    assert money("1\u00a0267,50") == 1267.5
    assert dedupe_repeat("N2N2") == "N2"


def test_history_records_only_changes(tmp_path):
    conn = storage.connect(str(tmp_path / "t.db"))
    product = load("1001")
    assert storage.save(conn, product) == 3
    assert storage.save(conn, product) == 0
    product.variants[0].price = 300
    assert storage.save(conn, product) == 1
