from __future__ import annotations

import asyncio
import csv
import json
import random
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

import cloudscraper
from bs4 import BeautifulSoup
from curl_cffi import requests as curl_requests

try:
    from fake_useragent import UserAgent
except ImportError:  # pragma: no cover - optional dependency fallback.
    UserAgent = None


BASE_URL = "https://www.immoweb.be"
DEFAULT_SOURCE_URL = f"{BASE_URL}/en"
DEFAULT_SEARCH_URL = f"{BASE_URL}/en/search/apartment/for-rent"
SUPPORTED_CHROME_IMPERSONATIONS = ("chrome136", "chrome135", "chrome134", "chrome133")
WINDOW_CLASSIFIED_RE = re.compile(r"window\.classified\s*=\s*(\{.*?\});", re.DOTALL)


class ScrapingBlockedError(RuntimeError):
    """Raised when Immoweb returns an anti-bot or captcha page."""


@dataclass(slots=True)
class RequestProfile:
    impersonate: str
    user_agent: str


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
    description: str | None = None
    agency_email: str | None = None
    agency_phone: str | None = None
    agency_website: str | None = None
    photo_count: int | None = None
    photo_urls: list[str] | None = None
    bathroom_count: int | None = None
    toilet_count: int | None = None
    parking_count_indoor: int | None = None
    parking_count_outdoor: int | None = None
    parking_count_closed_box: int | None = None
    has_garden: bool | None = None
    garden_surface: int | float | None = None
    has_terrace: bool | None = None
    terrace_surface: int | float | None = None
    has_lift: bool | None = None
    has_balcony: bool | None = None
    has_double_glazing: bool | None = None
    has_air_conditioning: bool | None = None
    heating_type: str | None = None
    kitchen_type: str | None = None


class ProxyPool:
    """Simple rotating proxy iterator backed by a string or newline-delimited file."""

    def __init__(self, proxies: Iterable[str] | None = None) -> None:
        unique_proxies: list[str] = []
        for proxy in proxies or ():
            value = proxy.strip()
            if value and value not in unique_proxies:
                unique_proxies.append(value)
        self._proxies = unique_proxies
        self._index = 0

    @classmethod
    def from_sources(
        cls,
        *,
        primary_proxy: str | None = None,
        proxy_list_file: str | Path | None = None,
    ) -> ProxyPool:
        proxies: list[str] = []
        if primary_proxy:
            proxies.append(primary_proxy)
        if proxy_list_file:
            for line in Path(proxy_list_file).read_text(encoding="utf-8").splitlines():
                value = line.strip()
                if value and not value.startswith("#"):
                    proxies.append(value)
        return cls(proxies)

    def next_proxy(self) -> str | None:
        if not self._proxies:
            return None
        proxy = self._proxies[self._index % len(self._proxies)]
        self._index += 1
        return proxy

    def has_multiple(self) -> bool:
        return len(self._proxies) > 1

    def __len__(self) -> int:
        return len(self._proxies)


class ImmowebScraper:
    """Scraper for Immoweb search cards and classified detail pages."""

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
        self.request_profile = self._build_request_profile()
        self._curl_session = curl_requests.Session(
            impersonate=self.request_profile.impersonate
        )
        self._curl_session.headers.update(self._headers)
        self._cloudscraper = cloudscraper.create_scraper(
            browser={
                "browser": "chrome",
                "platform": self._platform_for_cloudscraper(self.request_profile.user_agent),
                "mobile": False,
            }
        )
        self._cloudscraper.headers.update(self._headers)

    @property
    def _headers(self) -> dict[str, str]:
        return {
            "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "accept-language": "en-US,en;q=0.9,fr;q=0.8",
            "cache-control": "no-cache",
            "referer": "https://www.google.com/",
            "user-agent": self.request_profile.user_agent,
        }

    @staticmethod
    def _platform_for_cloudscraper(user_agent: str) -> str:
        if "Windows" in user_agent:
            return "windows"
        if "Linux" in user_agent:
            return "linux"
        return "darwin"

    @classmethod
    def _build_request_profile(cls) -> RequestProfile:
        supported_majors = {
            int(value.removeprefix("chrome")): value
            for value in SUPPORTED_CHROME_IMPERSONATIONS
        }
        candidates = cls._candidate_user_agents()
        for candidate in candidates:
            major = cls._extract_chrome_major(candidate)
            if major in supported_majors:
                return RequestProfile(
                    impersonate=supported_majors[major],
                    user_agent=candidate,
                )

        impersonate = random.choice(SUPPORTED_CHROME_IMPERSONATIONS)
        major = int(impersonate.removeprefix("chrome"))
        if candidates:
            user_agent = cls._rewrite_chrome_major(candidates[0], major)
        else:
            user_agent = cls._fallback_user_agent(major)
        return RequestProfile(impersonate=impersonate, user_agent=user_agent)

    @staticmethod
    def _candidate_user_agents() -> list[str]:
        if UserAgent is None:
            return []
        try:
            generator = UserAgent(browsers=["Chrome"], platforms="desktop")
        except TypeError:
            generator = UserAgent()
        except Exception:
            return []

        seen: set[str] = set()
        candidates: list[str] = []
        for _ in range(6):
            try:
                value = generator.random
            except Exception:
                break
            if isinstance(value, str) and "Chrome/" in value and value not in seen:
                seen.add(value)
                candidates.append(value)

        try:
            chrome_value = generator.chrome
        except Exception:
            chrome_value = None
        if (
            isinstance(chrome_value, str)
            and "Chrome/" in chrome_value
            and chrome_value not in seen
        ):
            candidates.append(chrome_value)

        return candidates

    @staticmethod
    def _extract_chrome_major(user_agent: str) -> int | None:
        match = re.search(r"Chrome/(\d+)\.", user_agent)
        return int(match.group(1)) if match else None

    @staticmethod
    def _rewrite_chrome_major(user_agent: str, major: int) -> str:
        return re.sub(r"Chrome/\d+\.", f"Chrome/{major}.", user_agent, count=1)

    @staticmethod
    def _fallback_user_agent(major: int) -> str:
        fallback_templates = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            f"Chrome/{major}.0.0.0 Safari/537.36",
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            f"Chrome/{major}.0.0.0 Safari/537.36",
        )
        return random.choice(fallback_templates)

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
        raw_listings = self.parse_embedded_classifieds(html, self.source_url)
        allowed_types = {item.upper() for item in property_types}
        listings: list[Listing] = []

        for raw in raw_listings:
            listing = self.normalize_listing(raw)
            if not self._listing_matches(
                listing,
                transaction_type=transaction_type,
                property_types=allowed_types,
            ):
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
        proxy_list_file: str | Path | None = None,
        manual_unblock_timeout: int = 0,
        property_types: Iterable[str] = ("APARTMENT", "HOUSE"),
        scrape_details: bool = False,
        detail_concurrency: int = 2,
        detail_wait_seconds: float | None = None,
        checkpoint_csv_path: str | Path | None = None,
        checkpoint_json_path: str | Path | None = None,
        rotate_proxy_every_pages: int = 0,
    ) -> list[Listing]:
        """Scrape paginated search results using a real browser."""
        return asyncio.run(
            self._scrape_search_pages_async(
                search_url=search_url,
                max_items=max_items,
                max_pages=max_pages,
                wait_seconds=wait_seconds,
                browser_profile_dir=browser_profile_dir,
                proxy_server=proxy_server,
                proxy_list_file=proxy_list_file,
                manual_unblock_timeout=manual_unblock_timeout,
                property_types=property_types,
                scrape_details=scrape_details,
                detail_concurrency=detail_concurrency,
                detail_wait_seconds=detail_wait_seconds,
                checkpoint_csv_path=checkpoint_csv_path,
                checkpoint_json_path=checkpoint_json_path,
                rotate_proxy_every_pages=rotate_proxy_every_pages,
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
        proxy_list_file: str | Path | None,
        manual_unblock_timeout: int,
        property_types: Iterable[str],
        scrape_details: bool,
        detail_concurrency: int,
        detail_wait_seconds: float | None,
        checkpoint_csv_path: str | Path | None,
        checkpoint_json_path: str | Path | None,
        rotate_proxy_every_pages: int,
    ) -> list[Listing]:
        import nodriver as uc

        proxy_pool = ProxyPool.from_sources(
            primary_proxy=proxy_server,
            proxy_list_file=proxy_list_file,
        )
        browser = await self._start_browser(
            uc,
            browser_profile_dir=browser_profile_dir,
            proxy_server=proxy_pool.next_proxy(),
        )
        listings_by_id: dict[int, Listing] = {}
        allowed_types = {item.upper() for item in property_types}
        current_page = 1

        try:
            while current_page <= max_pages and len(listings_by_id) < max_items:
                target_url = self._build_search_page_url(search_url, current_page)
                page = await self._open_search_page(
                    browser=browser,
                    search_url=search_url,
                    target_url=target_url,
                    page_number=current_page,
                    wait_seconds=wait_seconds,
                )
                await page.sleep(wait_seconds)
                html = await page.get_content()

                if self._is_blocked(html):
                    if manual_unblock_timeout > 0:
                        html = await self._wait_for_manual_unblock(
                            page,
                            timeout_seconds=manual_unblock_timeout,
                        )
                    if self._is_blocked(html) and len(proxy_pool) > 0:
                        browser.stop()
                        browser = await self._start_browser(
                            uc,
                            browser_profile_dir=browser_profile_dir,
                            proxy_server=proxy_pool.next_proxy(),
                        )
                        page = await self._open_search_page(
                            browser=browser,
                            search_url=search_url,
                            target_url=target_url,
                            page_number=current_page,
                            wait_seconds=wait_seconds,
                        )
                        await page.sleep(wait_seconds)
                        html = await page.get_content()
                    if self._is_blocked(html):
                        raise ScrapingBlockedError(
                            f"Immoweb blocked browser page {current_page}: {page.url}"
                        )

                for listing in self.parse_search_page(html, page.url):
                    if not self._listing_matches(
                        listing,
                        transaction_type="FOR_RENT",
                        property_types=allowed_types,
                    ):
                        continue
                    listings_by_id.setdefault(listing.id, listing)
                    if len(listings_by_id) >= max_items:
                        break

                self._save_checkpoint(
                    listings_by_id,
                    max_items=max_items,
                    csv_path=checkpoint_csv_path,
                    json_path=checkpoint_json_path,
                )

                if len(listings_by_id) >= max_items:
                    break

                if (
                    rotate_proxy_every_pages > 0
                    and proxy_pool.has_multiple()
                    and current_page % rotate_proxy_every_pages == 0
                ):
                    browser.stop()
                    browser = await self._start_browser(
                        uc,
                        browser_profile_dir=browser_profile_dir,
                        proxy_server=proxy_pool.next_proxy(),
                    )

                current_page += 1

            if scrape_details and listings_by_id:
                enriched = await self._scrape_listing_details_async(
                    browser=browser,
                    urls=[
                        listing.url
                        for listing in list(listings_by_id.values())[:max_items]
                        if listing.url
                    ],
                    wait_seconds=detail_wait_seconds or max(6.0, wait_seconds / 2),
                    concurrency=detail_concurrency,
                    manual_unblock_timeout=manual_unblock_timeout,
                )
                for listing in enriched:
                    listings_by_id[listing.id] = listing
                self._save_checkpoint(
                    listings_by_id,
                    max_items=max_items,
                    csv_path=checkpoint_csv_path,
                    json_path=checkpoint_json_path,
                )

            return list(listings_by_id.values())[:max_items]
        finally:
            browser.stop()

    def scrape_listing_details(
        self,
        urls: Iterable[str],
        *,
        wait_seconds: float = 6.0,
        concurrency: int = 2,
        browser_profile_dir: str | Path | None = None,
        proxy_server: str | None = None,
        proxy_list_file: str | Path | None = None,
        manual_unblock_timeout: int = 0,
    ) -> list[Listing]:
        """Visit classified pages and extract their full window.classified payload."""
        return asyncio.run(
            self._scrape_listing_details_entry_async(
                urls=urls,
                wait_seconds=wait_seconds,
                concurrency=concurrency,
                browser_profile_dir=browser_profile_dir,
                proxy_server=proxy_server,
                proxy_list_file=proxy_list_file,
                manual_unblock_timeout=manual_unblock_timeout,
            )
        )

    async def _scrape_listing_details_entry_async(
        self,
        *,
        urls: Iterable[str],
        wait_seconds: float,
        concurrency: int,
        browser_profile_dir: str | Path | None,
        proxy_server: str | None,
        proxy_list_file: str | Path | None,
        manual_unblock_timeout: int,
    ) -> list[Listing]:
        import nodriver as uc

        proxy_pool = ProxyPool.from_sources(
            primary_proxy=proxy_server,
            proxy_list_file=proxy_list_file,
        )
        browser = await self._start_browser(
            uc,
            browser_profile_dir=browser_profile_dir,
            proxy_server=proxy_pool.next_proxy(),
        )
        try:
            return await self._scrape_listing_details_async(
                browser=browser,
                urls=urls,
                wait_seconds=wait_seconds,
                concurrency=concurrency,
                manual_unblock_timeout=manual_unblock_timeout,
            )
        finally:
            browser.stop()

    async def _scrape_listing_details_async(
        self,
        *,
        browser: Any,
        urls: Iterable[str],
        wait_seconds: float,
        concurrency: int,
        manual_unblock_timeout: int,
    ) -> list[Listing]:
        unique_urls = [url for url in dict.fromkeys(urls) if url]
        semaphore = asyncio.Semaphore(max(1, concurrency))
        detailed_by_id: dict[int, Listing] = {}

        async def fetch_detail(url: str) -> None:
            async with semaphore:
                page = await browser.get(url, new_tab=True)
                try:
                    await page.sleep(wait_seconds)
                    html = await page.get_content()
                    if self._is_blocked(html) and manual_unblock_timeout > 0:
                        html = await self._wait_for_manual_unblock(
                            page,
                            timeout_seconds=manual_unblock_timeout,
                        )
                    if self._is_blocked(html):
                        return
                    listing = self.parse_detail_page(html, url)
                    if listing:
                        detailed_by_id[listing.id] = listing
                finally:
                    try:
                        await page.close()
                    except Exception:  # noqa: BLE001 - cleanup must stay best effort.
                        pass

        await asyncio.gather(*(fetch_detail(url) for url in unique_urls))
        return list(detailed_by_id.values())

    async def _start_browser(
        self,
        uc_module: Any,
        *,
        browser_profile_dir: str | Path | None,
        proxy_server: str | None,
    ) -> Any:
        browser_args = [
            "--no-first-run",
            "--no-default-browser-check",
            "--window-size=1280,900",
        ]
        if proxy_server:
            browser_args.append(f"--proxy-server={proxy_server}")
        profile_candidates = []
        if browser_profile_dir:
            profile_candidates.append(Path(browser_profile_dir).resolve())
        profile_candidates.append(None)
        last_error: Exception | None = None

        for profile in profile_candidates:
            try:
                return await uc_module.start(
                    headless=False,
                    sandbox=False,
                    lang="en-US",
                    user_data_dir=profile,
                    browser_args=browser_args,
                )
            except Exception as exc:  # noqa: BLE001 - nodriver startup is flaky.
                last_error = exc
                await asyncio.sleep(2)

        if last_error:
            raise last_error
        raise RuntimeError("Unable to start browser")

    async def _open_search_page(
        self,
        *,
        browser: Any,
        search_url: str,
        target_url: str,
        page_number: int,
        wait_seconds: float,
    ) -> Any:
        if page_number == 1:
            return await self._open_search_from_home(
                browser=browser,
                search_url=search_url,
                wait_seconds=wait_seconds,
            )
        return await browser.get(target_url)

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

    @staticmethod
    def _build_search_page_url(search_url: str, page_number: int) -> str:
        parts = urlparse(search_url)
        query_pairs = dict(parse_qsl(parts.query, keep_blank_values=True))
        if page_number <= 1:
            query_pairs.pop("page", None)
        else:
            query_pairs["page"] = str(page_number)
        return urlunparse(parts._replace(query=urlencode(query_pairs, doseq=True)))

    @staticmethod
    def _listing_matches(
        listing: Listing,
        *,
        transaction_type: str | None,
        property_types: set[str] | None,
    ) -> bool:
        if transaction_type and listing.transaction_type != transaction_type:
            return False
        if property_types and (listing.property_type or "").upper() not in property_types:
            return False
        return True

    def _save_checkpoint(
        self,
        listings_by_id: dict[int, Listing],
        *,
        max_items: int,
        csv_path: str | Path | None,
        json_path: str | Path | None,
    ) -> None:
        if not csv_path and not json_path:
            return
        snapshot = list(listings_by_id.values())[:max_items]
        if csv_path:
            save_listings_csv(snapshot, csv_path)
        if json_path:
            save_listings_json(snapshot, json_path)

    def parse_search_page(self, html: str, source_url: str) -> list[Listing]:
        raw_listings = self.parse_embedded_classifieds(html, source_url)
        if raw_listings:
            return [self.normalize_listing(raw) for raw in raw_listings]
        return self.parse_result_cards(html, source_url)

    def parse_detail_page(self, html: str, source_url: str) -> Listing | None:
        payload = self.parse_window_classified(html)
        if not payload:
            return None
        payload["_url"] = payload.get("_url") or source_url
        payload["_source_url"] = source_url
        return self.normalize_listing(payload)

    @staticmethod
    def parse_window_classified(html: str) -> dict[str, Any] | None:
        match = WINDOW_CLASSIFIED_RE.search(html)
        if not match:
            return None
        try:
            return json.loads(match.group(1))
        except json.JSONDecodeError:
            return None

    def parse_embedded_classifieds(
        self,
        html: str,
        source_url: str | None = None,
    ) -> list[dict[str, Any]]:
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
            payload["_source_url"] = source_url or self.source_url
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
        normalized = subtype.upper()
        apartment_subtypes = {
            "APARTMENT",
            "ASSISTED_LIVING",
            "DUPLEX",
            "FLAT_STUDIO",
            "GROUND_FLOOR",
            "KOT",
            "LOFT",
            "NEW_REAL_ESTATE_PROJECT_APARTMENTS",
            "PENTHOUSE",
            "SERVICE_FLAT",
            "STUDIO",
            "TRIPLEX",
        }
        house_subtypes = {
            "BUNGALOW",
            "CASTLE",
            "CHALET",
            "COUNTRY_COTTAGE",
            "EXCEPTIONAL_PROPERTY",
            "FARMHOUSE",
            "HOUSE",
            "MANSION",
            "MIXED_USE_BUILDING",
            "NEW_REAL_ESTATE_PROJECT_HOUSES",
            "TOWN_HOUSE",
            "VILLA",
        }
        if normalized in apartment_subtypes or "APARTMENT" in normalized:
            return "APARTMENT"
        if normalized in house_subtypes or normalized.endswith("HOUSE"):
            return "HOUSE"
        return normalized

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
        first_customer = customers[0] if customers else {}
        pictures = ((raw.get("media") or {}).get("pictures") or [])
        kitchen = prop.get("kitchen") or {}

        return Listing(
            id=int(raw["id"]),
            url=raw.get("_url") or self._build_listing_url(raw),
            title=prop.get("title") or self._title_from_property(prop),
            transaction_type=transaction.get("type"),
            property_type=prop.get("type") or self._property_type_from_subtype(prop.get("subtype")),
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
            source_url=raw.get("_source_url") or raw.get("_url") or self.source_url,
            description=self._listing_description(prop),
            agency_email=first_customer.get("email"),
            agency_phone=first_customer.get("phoneNumber") or first_customer.get("mobileNumber"),
            agency_website=first_customer.get("website"),
            photo_count=len(pictures) or None,
            photo_urls=self._picture_urls(pictures),
            bathroom_count=prop.get("bathroomCount"),
            toilet_count=prop.get("toiletCount"),
            parking_count_indoor=prop.get("parkingCountIndoor"),
            parking_count_outdoor=prop.get("parkingCountOutdoor"),
            parking_count_closed_box=prop.get("parkingCountClosedBox"),
            has_garden=prop.get("hasGarden"),
            garden_surface=prop.get("gardenSurface"),
            has_terrace=prop.get("hasTerrace"),
            terrace_surface=prop.get("terraceSurface"),
            has_lift=prop.get("hasLift"),
            has_balcony=prop.get("hasBalcony"),
            has_double_glazing=energy.get("hasDoubleGlazing"),
            has_air_conditioning=prop.get("hasAirConditioning"),
            heating_type=energy.get("heatingType"),
            kitchen_type=kitchen.get("type"),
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
    def _listing_description(prop: dict[str, Any]) -> str | None:
        description = prop.get("description")
        if isinstance(description, str) and description.strip():
            return description.strip()
        if isinstance(description, dict):
            for language in ("en", "fr", "nl"):
                value = description.get(language)
                if isinstance(value, str) and value.strip():
                    return value.strip()
        alternatives = prop.get("alternativeDescriptions") or {}
        if isinstance(alternatives, dict):
            for language in ("en", "fr", "nl"):
                value = alternatives.get(language)
                if isinstance(value, str) and value.strip():
                    return value.strip()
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
            for key in ("extralargeUrl", "largeUrl", "mediumUrl", "smallUrl"):
                if picture.get(key):
                    return picture[key]
        return None

    @staticmethod
    def _picture_urls(pictures: list[dict[str, Any]]) -> list[str] | None:
        urls: list[str] = []
        for picture in pictures:
            for key in ("extralargeUrl", "largeUrl", "mediumUrl", "smallUrl"):
                value = picture.get(key)
                if value and value not in urls:
                    urls.append(value)
                    break
        return urls or None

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
    rows = [_csv_ready_row(asdict(listing)) for listing in listings]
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


def _csv_ready_row(row: dict[str, Any]) -> dict[str, Any]:
    serialized: dict[str, Any] = {}
    for key, value in row.items():
        if isinstance(value, (list, dict)):
            serialized[key] = json.dumps(value, ensure_ascii=False)
        else:
            serialized[key] = value
    return serialized
