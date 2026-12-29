# Product Page Parser

Turns messy online shop pages into clean prices for every shade or size of a product, and keeps a history of price changes.

Some shops show a product's shades as one unbroken line of text:

```
176176649 ₴366 ₴181 43%649 ₴366 ₴
```

Is that shade "176" at 649 ₴, or something at 176,649 ₴? This parser works it out:

| Shade | Old price | Price |
|---|---|---|
| 176 | 649 | 366 |
| 181 | 649 | 366 |

## How it works

1. **It reads each page in three ways:** JSON inside script tags, individual page elements, and the joined page text. It then merges the results, so a shade found by only one method is kept.
2. **It checks prices against each other.** Shades of one product usually share a base price. If the others cost 629 and one reads "N" at 2629, it becomes "N2" at 629.
3. **It ignores numbers that aren't prices,** such as review counts and offers like "2=4".
4. **It records only changes.** SQLite keeps current prices, and a history row is added when a price is new or different.

## Try it

You need Python 3.10 or newer.

```bash
pip install -r requirements.txt
python -m product_parser samples/product_1001.html samples/product_1002.html --db prices.db --excel prices.xlsx
```

```
Помада Demo Brand Velvet
  176                           649 -> 366      c100001
  181                           649 -> 366      c100001
  N2                            649 -> 366      c100001
  3 new or changed prices saved
```

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest
```

## Limits

- It reads HTML files you already have and makes no network requests.
- The text rules expect Ukrainian or Russian pages with prices in hryvnia (₴).
- All sample pages and products are invented.
