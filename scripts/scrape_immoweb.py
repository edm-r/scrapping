from __future__ import annotations

import argparse
import sys
from dataclasses import asdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from immoweb_scraper.scraper import (
    DEFAULT_SOURCE_URL,
    DEFAULT_SEARCH_URL,
    ImmowebScraper,
    save_listings_csv,
    save_listings_json,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Scrape Immoweb rental listings.")
    parser.add_argument(
        "--mode",
        choices=["home", "browser-search"],
        default="browser-search",
        help="home is fast but limited; browser-search paginates search results.",
    )
    parser.add_argument("--source-url", default=DEFAULT_SOURCE_URL)
    parser.add_argument("--search-url", default=DEFAULT_SEARCH_URL)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--max-items", type=int, default=300)
    parser.add_argument("--max-pages", type=int, default=20)
    parser.add_argument("--wait-seconds", type=float, default=12.0)
    parser.add_argument("--browser-profile-dir", default=None)
    parser.add_argument("--proxy-server", default=None)
    parser.add_argument(
        "--proxy-list-file",
        default=None,
        help="Optional newline-delimited proxy list for rotation/retries.",
    )
    parser.add_argument(
        "--manual-unblock-timeout",
        type=int,
        default=0,
        help="Seconds to keep the browser open if Immoweb asks for CAPTCHA/manual verification.",
    )
    parser.add_argument(
        "--scrape-details",
        action="store_true",
        help="Visit each classified page and extract full window.classified details.",
    )
    parser.add_argument(
        "--detail-concurrency",
        type=int,
        default=2,
        help="Number of detail tabs to open in parallel when --scrape-details is enabled.",
    )
    parser.add_argument(
        "--detail-wait-seconds",
        type=float,
        default=None,
        help="Override wait time for detail pages.",
    )
    parser.add_argument(
        "--rotate-proxy-every-pages",
        type=int,
        default=0,
        help="Restart the browser with the next proxy every N search pages.",
    )
    parser.add_argument("--output-csv", default="data/raw/immoweb_rentals.csv")
    parser.add_argument("--output-json", default="data/raw/immoweb_rentals.json")
    parser.add_argument(
        "--property-types",
        nargs="+",
        default=["APARTMENT", "HOUSE"],
        help="Immoweb property types to keep.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    scraper = ImmowebScraper(source_url=args.source_url)
    target_count = args.limit or args.max_items
    if args.mode == "browser-search":
        listings = scraper.scrape_search_pages(
            search_url=args.search_url,
            max_items=target_count,
            max_pages=args.max_pages,
            wait_seconds=args.wait_seconds,
            browser_profile_dir=args.browser_profile_dir,
            proxy_server=args.proxy_server,
            proxy_list_file=args.proxy_list_file,
            manual_unblock_timeout=args.manual_unblock_timeout,
            property_types=args.property_types,
            scrape_details=args.scrape_details,
            detail_concurrency=args.detail_concurrency,
            detail_wait_seconds=args.detail_wait_seconds,
            checkpoint_csv_path=args.output_csv,
            checkpoint_json_path=args.output_json,
            rotate_proxy_every_pages=args.rotate_proxy_every_pages,
        )
    else:
        listings = scraper.scrape(property_types=args.property_types, limit=args.limit)
    save_listings_csv(listings, args.output_csv)
    save_listings_json(listings, args.output_json)

    source = args.search_url if args.mode == "browser-search" else args.source_url
    print(f"Scraped {len(listings)} rental listings from {source}")
    print(f"CSV: {args.output_csv}")
    print(f"JSON: {args.output_json}")
    if listings:
        preview = asdict(listings[0])
        print("First listing:")
        for key in ("id", "title", "price", "surface_m2", "bedrooms", "locality", "url"):
            print(f"  {key}: {preview.get(key)}")


if __name__ == "__main__":
    main()
