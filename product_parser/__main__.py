"""Usage: python -m product_parser samples/product_*.html [--db prices.db] [--excel prices.xlsx]"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

from . import storage
from .parser import Product, parse_product_page


def main() -> None:
    ap = argparse.ArgumentParser(description="Parse saved product pages.")
    ap.add_argument("files", nargs="+", type=Path)
    ap.add_argument("--db", help="save prices and price changes to this SQLite file")
    ap.add_argument("--excel", help="also export current prices (needs --db)")
    args = ap.parse_args()
    if args.excel and not args.db:
        ap.error("--excel needs --db")

    conn = storage.connect(args.db) if args.db else None
    for path in args.files:
        match = re.search(r"\d+", path.stem)
        pid = match.group() if match else path.stem
        product = parse_product_page(
            path.read_text(encoding="utf-8"), pid, Product(pid, path.stem, "")
        )
        print(f"\n{product.name}")
        for v in product.variants:
            old = f"{v.old_price:g}" if v.old_price else "-"
            price = f"{v.price:g}" if v.price is not None else "-"
            print(f"  {v.shade:<24} {old:>8} -> {price:<8} {v.sku_code or ''}")
        if conn:
            print(f"  {storage.save(conn, product)} new or changed prices saved")
    if args.excel:
        print(
            f"\n{storage.export_excel(conn, args.excel)} rows written to {args.excel}"
        )


if __name__ == "__main__":
    main()
