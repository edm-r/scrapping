from __future__ import annotations

import csv
import asyncio
import json
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urljoin, urlparse

import cloudscraper
from bs4 import BeautifulSoup
from curl_cffi import requests as curl_requests


BASE_URL = "https://www.immoweb.be"
DEFAULT_SOURCE_URL = f"{BASE_URL}/en"
DEFAULT_SEARCH_URL = f"{BASE_URL}/en/search/apartment/for-rent"


class ScrapingBlockedError(RuntimeError):
    """Raised when Immoweb returns an anti-bot or captcha page."""


@dataclass(slots=True)
class Listing:
    id: int
    url: str | None
    title: str | None
    transaction_type: str | None
    property_type: str | None
    property_subtype: str | None
    price: int | float | None
    charges: int | float | None
    display_price: str | None
    surface_m2: int | float | None
    bedrooms: int | None
    rooms: int | None
    locality: str | None
    postal_code: str | None
    province: str | None
    region: str | None
    street: str | None
    number: str | None
    latitude: float | None
    longitude: float | None
    construction_year: int | None
    epc_score: str | None
    publication_date: str | None
    last_modification_date: str | None
    customer_name: str | None
    image_url: str | None
    source_url: str


class ImmowebScraper:
    """Scraper for public Immoweb listing snippets embedded in accessible pages.

    Immoweb currently blocks direct search and classified detail pages from this
    environment with Datadome. The home page remains accessible and embeds
    complete JSON payloads for visible listing cards. This scraper extracts those
    payloads, then filters them to rentals by default.
    """

    def __init__(
        self,
        *,
        source_url: str = DEFAULT_SOURCE_URL,
        request_delay: float = 1.0,
        timeout: int = 25,
    ) -> None:
        self.source_url = source_url
        self.request_delay = request_delay
        self.timeout = timeout
        self._curl_session = curl_requests.Session(impersonate="chrome136")
        self._curl_session.headers.update(self._headers)
        self._cloudscraper = cloudscraper.create_scraper(
            browser={"browser": "chrome", "platform": "darwin", "mobile": False}
        )
        self._cloudscraper.headers.update(self._headers)

    @property
    def _headers(self) -> dict[str, str]:
        return {
            "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "accept-language": "en-US,en;q=0.9,fr;q=0.8",
            "cache-control": "no-cache",
            "referer": "https://www.google.com/",
            "user-agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/136.0.0.0 Safari/537.36"
            ),
        }

    def fetch_html(self, url: str | None = None) -> str:
        """Fetch a page with curl_cffi first, then cloudscraper as fallback."""
        target = url or self.source_url
        last_error: Exception | None = None
        for fetcher in (self._fetch_with_curl_cffi, self._fetch_with_cloudscraper):
            try:
                html = fetcher(target)
                if self._is_blocked(html):
                    raise ScrapingBlockedError(f"Immoweb blocked {target}")
                return html
            except Exception as exc:  # noqa: BLE001 - fallback must keep context.
                last_error = exc
                time.sleep(self.request_delay)
        if last_error:
            raise last_error
        raise RuntimeError(f"Unable to fetch {target}")

    def _fetch_with_curl_cffi(self, url: str) -> str:
        response = self._curl_session.get(url, timeout=self.timeout, allow_redirects=True)
        if response.status_code >= 400:
            raise ScrapingBlockedError(
                f"HTTP {response.status_code} while fetching {url} with curl_cffi"
            )
        return response.text

    def _fetch_with_cloudscraper(self, url: str) -> str:
        response = self._cloudscraper.get(url, timeout=self.timeout, allow_redirects=True)
        if response.status_code >= 400:
            raise ScrapingBlockedError(
                f"HTTP {response.status_code} while fetching {url} with cloudscraper"
            )
        return response.text

    @staticmethod
    def _is_blocked(html: str) -> bool:
        markers = (
            "captcha-delivery.com",
            "DataDome CAPTCHA",
            "Please enable JS and disable any ad blocker",
            "You have been blocked",
        )
        return any(marker in html for marker in markers)

    def scrape(
        self,
        *,
        transaction_type: str = "FOR_RENT",
        property_types: Iterable[str] = ("APARTMENT", "HOUSE"),
        limit: int | None = None,
    ) -> list[Listing]:
        html = self.fetch_html(self.source_url)
        raw_listings = self.parse_embedded_classifieds(html)
        allowed_types = {item.upper() for item in property_types}
        listings: list[Listing] = []

        for raw in raw_listings:
            listing = self.normalize_listing(raw)
            if transaction_type and listing.transaction_type != transaction_type:
                continue
            if allowed_types and (listing.property_type or "").upper() not in allowed_types:
                continue
            listings.append(listing)
            if limit and len(listings) >= limit:
                break

        return listings

    def scrape_search_pages(
        self,
        *,
        search_url: str = DEFAULT_SEARCH_URL,
        max_items: int = 300,
        max_pages: int = 20,
        wait_seconds: float = 10.0,
        browser_profile_dir: str | Path | None = None,
        proxy_server: str | None = None,
        manual_unblock_timeout: int = 0,
    ) -> list[Listing]:
        """Scrape paginated search results using a real browser.

        Immoweb protects search URLs from plain HTTP clients. This method uses
        nodriver to load the first page, follows the rendered "next" link, and
        parses the server-rendered listing cards.
        """
        return asyncio.run(
            self._scrape_search_pages_async(
                search_url=search_url,
                max_items=max_items,
                max_pages=max_pages,
                wait_seconds=wait_seconds,
                browser_profile_dir=browser_profile_dir,
                proxy_server=proxy_server,
                manual_unblock_timeout=manual_unblock_timeout,
            )
        )

    async def _scrape_search_pages_async(
        self,
        *,
        search_url: str,
        max_items: int,
        max_pages: int,
        wait_seconds: float,
        browser_profile_dir: str | Path | None,
        proxy_server: str | None,
        manual_unblock_timeout: int,
    ) -> list[Listing]:
        import nodriver as uc

        browser_args = [
            "--no-first-run",
            "--no-default-browser-check",
            "--window-size=1280,900",
        ]
        if proxy_server:
            browser_args.append(f"--proxy-server={proxy_server}")

        browser = await uc.start(
            headless=False,
            sandbox=False,
            lang="en-US",
            user_data_dir=Path(browser_profile_dir).resolve()
            if browser_profile_dir
            else None,
            browser_args=browser_args,
        )
        try:
            page = await self._open_search_from_home(
                browser=browser,
                search_url=search_url,
                wait_seconds=wait_seconds,
            )
            listings_by_id: dict[int, Listing] = {}
            current_page = 1

            while current_page <= max_pages and len(listings_by_id) < max_items:
                await page.sleep(wait_seconds)
                html = await page.get_content()
                if self._is_blocked(html):
                    if current_page == 1:
                        page = await self._open_search_from_home(
                            browser=browser,
                            search_url=search_url,
                            wait_seconds=wait_seconds * 1.5,
                        )
                        await page.sleep(wait_seconds)
                        html = await page.get_content()
                    if self._is_blocked(html):
                        if manual_unblock_timeout > 0:
                            html = await self._wait_for_manual_unblock(
                                page,
                                timeout_seconds=manual_unblock_timeout,
                            )
                    if self._is_blocked(html):
                        raise ScrapingBlockedError(
                            f"Immoweb blocked browser page {current_page}: {page.url}"
                        )

                for listing in self.parse_search_page(html, page.url):
                    listings_by_id.setdefault(listing.id, listing)
                    if len(listings_by_id) >= max_items:
                        break

                if len(listings_by_id) >= max_items:
                    break
                next_clicked = await page.evaluate(
                    """(() => {
                        const link = document.querySelector('a.pagination__link--next');
                        if (!link) return null;
                        link.click();
                        return link.href;
                    })()"""
                )
                if not next_clicked:
                    break
                current_page += 1

            return list(listings_by_id.values())[:max_items]
        finally:
            browser.stop()

    async def _open_search_from_home(
        self,
        *,
        browser: Any,
        search_url: str,
        wait_seconds: float,
    ) -> Any:
        page = await browser.get(DEFAULT_SOURCE_URL)
        await page.sleep(max(5.0, wait_seconds / 2))
        clicked_url = await page.evaluate(
            f"""(() => {{
                const target = {json.dumps(search_url)};
                const targetPath = new URL(target).pathname;
                const links = [...document.querySelectorAll('a[href]')];
                const link = links.find((item) => {{
                    try {{
                        return new URL(item.href).pathname === targetPath;
                    }} catch (_) {{
                        return false;
                    }}
                }});
                if (!link) return null;
                link.scrollIntoView({{block: 'center'}});
                link.click();
                return link.href;
            }})()"""
        )
        if not clicked_url:
            page = await browser.get(search_url)
        return page

    async def _wait_for_manual_unblock(self, page: Any, *, timeout_seconds: int) -> str:
        deadline = time.monotonic() + timeout_seconds
        html = await page.get_content()
        while self._is_blocked(html) and time.monotonic() < deadline:
            await page.sleep(5)
            html = await page.get_content()
        return html

    def parse_search_page(self, html: str, source_url: str) -> list[Listing]:
        raw_listings = self.parse_embedded_classifieds(html)
        if raw_listings:
            return [self.normalize_listing(raw) for raw in raw_listings]
        return self.parse_result_cards(html, source_url)

    def parse_embedded_classifieds(self, html: str) -> list[dict[str, Any]]:
        soup = BeautifulSoup(html, "lxml")
        classified_nodes = soup.find_all("iw-classified-item-bookmark")
        listings: list[dict[str, Any]] = []
        seen_ids: set[int] = set()

        for node in classified_nodes:
            raw_json = node.get(":classified")
            if not raw_json:
                continue
            try:
                payload = json.loads(raw_json)
            except json.JSONDecodeError:
                continue
            listing_id = payload.get("id")
            if not listing_id or listing_id in seen_ids:
                continue
            seen_ids.add(listing_id)
            payload["_url"] = self._find_card_url(node, listing_id)
            listings.append(payload)

        return listings

    def parse_result_cards(self, html: str, source_url: str) -> list[Listing]:
        soup = BeautifulSoup(html, "lxml")
        listings: list[Listing] = []
        seen: set[int] = set()

        for article in soup.find_all("article"):
            link = article.find("a", href=lambda value: value and "/classified/" in value)
            if not link:
                continue
            url = urljoin(BASE_URL, str(link["href"]))
            listing_id = self._listing_id_from_url(url)
            if listing_id is None or listing_id in seen:
                continue
            seen.add(listing_id)

            text = article.get_text(" ", strip=True)
            aria = str(link.get("aria-label") or "")
            price = self._extract_price(text) or self._extract_price(aria)
            surface = self._extract_surface(text)
            bedrooms = self._extract_bedrooms(text)
            locality, postal_code = self._extract_location_from_url(url)
            property_subtype = self._extract_subtype_from_url(url)

            listings.append(
                Listing(
                    id=listing_id,
                    url=url,
                    title=aria or self._title_from_url(url),
                    transaction_type="FOR_RENT" if "/for-rent/" in url else None,
                    property_type=self._property_type_from_subtype(property_subtype),
                    property_subtype=property_subtype,
                    price=price,
                    charges=None,
                    display_price=None,
                    surface_m2=surface,
                    bedrooms=bedrooms,
                    rooms=None,
                    locality=locality,
                    postal_code=postal_code,
                    province=None,
                    region=None,
                    street=None,
                    number=None,
                    latitude=None,
                    longitude=None,
                    construction_year=None,
                    epc_score=None,
                    publication_date=None,
                    last_modification_date=None,
                    customer_name=None,
                    image_url=self._extract_background_image(article),
                    source_url=source_url,
                )
            )

        return listings

    @staticmethod
    def _find_card_url(node: Any, listing_id: int) -> str | None:
        article = node.find_parent("article")
        if not article:
            return None
        link = article.find("a", href=True)
        if not link:
            return None
        href = str(link["href"])
        if str(listing_id) not in href:
            return None
        return urljoin(BASE_URL, href)

    @staticmethod
    def _listing_id_from_url(url: str) -> int | None:
        last_segment = urlparse(url).path.rstrip("/").split("/")[-1]
        return int(last_segment) if last_segment.isdigit() else None

    @staticmethod
    def _extract_price(text: str) -> int | None:
        match = re.search(r"€\s*([0-9][0-9., ]*)", text)
        if not match:
            return None
        value = re.sub(r"[^0-9]", "", match.group(1))
        return int(value) if value else None

    @staticmethod
    def _extract_surface(text: str) -> int | None:
        match = re.search(r"(\d{1,4})\s*m²", text)
        return int(match.group(1)) if match else None

    @staticmethod
    def _extract_bedrooms(text: str) -> int | None:
        match = re.search(r"(\d+)\s*(?:bedrooms?|bdr\.?)", text, re.IGNORECASE)
        return int(match.group(1)) if match else None

    @staticmethod
    def _extract_location_from_url(url: str) -> tuple[str | None, str | None]:
        parts = [part for part in url.split("/") if part]
        if len(parts) < 3:
            return None, None
        postal_code = parts[-2] if re.fullmatch(r"\d{4}", parts[-2]) else None
        locality = parts[-3].replace("-", " ").title() if postal_code else None
        return locality, postal_code

    @staticmethod
    def _extract_subtype_from_url(url: str) -> str | None:
        match = re.search(r"/classified/([^/]+)/", url)
        if not match:
            return None
        return match.group(1).replace("-", "_").upper()

    @staticmethod
    def _title_from_url(url: str) -> str | None:
        subtype = ImmowebScraper._extract_subtype_from_url(url)
        locality, _ = ImmowebScraper._extract_location_from_url(url)
        if subtype and locality:
            return f"{subtype.replace('_', ' ').title()} in {locality}"
        if subtype:
            return subtype.replace("_", " ").title()
        return None

    @staticmethod
    def _property_type_from_subtype(subtype: str | None) -> str | None:
        if not subtype:
            return None
        apartment_subtypes = {
            "APARTMENT",
            "DUPLEX",
            "FLAT_STUDIO",
            "GROUND_FLOOR",
            "KOT",
            "PENTHOUSE",
            "TRIPLEX",
        }
        house_subtypes = {
            "HOUSE",
            "MANSION",
            "MIXED_USE_BUILDING",
            "TOWN_HOUSE",
            "VILLA",
        }
        if subtype in apartment_subtypes:
            return "APARTMENT"
        if subtype in house_subtypes:
            return "HOUSE"
        return subtype

    @staticmethod
    def _extract_background_image(article: Any) -> str | None:
        style_nodes = article.find_all(style=True)
        for node in style_nodes:
            match = re.search(r"url\(([^)]+)\)", str(node.get("style")))
            if match:
                return match.group(1).strip("'\"")
        return None

    def normalize_listing(self, raw: dict[str, Any]) -> Listing:
        prop = raw.get("property") or {}
        price = raw.get("price") or {}
        transaction = raw.get("transaction") or {}
        rental = transaction.get("rental") or {}
        location = prop.get("location") or {}
        publication = raw.get("publication") or {}
        building = prop.get("building") or {}
        energy = prop.get("energy") or {}
        customers = raw.get("customers") or []
        pictures = ((raw.get("media") or {}).get("pictures") or [])

        return Listing(
            id=int(raw["id"]),
            url=raw.get("_url") or self._build_listing_url(raw),
            title=prop.get("title") or self._title_from_property(prop),
            transaction_type=transaction.get("type"),
            property_type=prop.get("type"),
            property_subtype=prop.get("subtype"),
            price=price.get("mainValue") or rental.get("monthlyRentalPrice"),
            charges=price.get("additionalValue") or prop.get("monthlyCosts"),
            display_price=price.get("mainDisplayPrice"),
            surface_m2=prop.get("netHabitableSurface"),
            bedrooms=prop.get("bedroomCount"),
            rooms=prop.get("roomCount"),
            locality=location.get("locality"),
            postal_code=location.get("postalCode"),
            province=location.get("province"),
            region=location.get("region"),
            street=location.get("street"),
            number=location.get("number"),
            latitude=location.get("latitude"),
            longitude=location.get("longitude"),
            construction_year=building.get("constructionYear"),
            epc_score=energy.get("epcScore") or self._certificate_value(
                transaction, "epcScore"
            ),
            publication_date=publication.get("creationDate"),
            last_modification_date=publication.get("lastModificationDate"),
            customer_name=self._first_customer_name(customers),
            image_url=self._first_image_url(pictures),
            source_url=self.source_url,
        )

    @staticmethod
    def _title_from_property(prop: dict[str, Any]) -> str | None:
        subtype = prop.get("subtype") or prop.get("type")
        locality = (prop.get("location") or {}).get("locality")
        if subtype and locality:
            return f"{subtype.replace('_', ' ').title()} in {locality}"
        if subtype:
            return subtype.replace("_", " ").title()
        return None

    @staticmethod
    def _certificate_value(transaction: dict[str, Any], key: str) -> Any:
        certificates = transaction.get("certificates") or {}
        return certificates.get(key)

    @staticmethod
    def _first_customer_name(customers: list[dict[str, Any]]) -> str | None:
        for customer in customers:
            name = customer.get("name")
            if name:
                return name
        return None

    @staticmethod
    def _first_image_url(pictures: list[dict[str, Any]]) -> str | None:
        for picture in pictures:
            for key in ("largeUrl", "mediumUrl", "smallUrl"):
                if picture.get(key):
                    return picture[key]
        return None

    @staticmethod
    def _build_listing_url(raw: dict[str, Any]) -> str | None:
        prop = raw.get("property") or {}
        location = prop.get("location") or {}
        transaction = raw.get("transaction") or {}
        subtype = (prop.get("subtype") or prop.get("type") or "property").lower()
        subtype = subtype.replace("_", "-")
        transaction_slug = "for-rent" if transaction.get("type") == "FOR_RENT" else "for-sale"
        locality = location.get("locality")
        postal_code = location.get("postalCode")
        if not locality or not postal_code:
            return None
        locality_slug = re.sub(r"[^a-z0-9]+", "-", locality.lower()).strip("-")
        return (
            f"{BASE_URL}/en/classified/{subtype}/{transaction_slug}/"
            f"{locality_slug}/{postal_code}/{raw['id']}"
        )


def save_listings_csv(listings: list[Listing], output_path: str | Path) -> Path:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [asdict(listing) for listing in listings]
    if not rows:
        path.write_text("", encoding="utf-8")
        return path
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    return path


def save_listings_json(listings: list[Listing], output_path: str | Path) -> Path:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps([asdict(listing) for listing in listings], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return path
