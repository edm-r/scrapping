from immoweb_scraper import ImmowebScraper


def test_live_homepage_scraping_returns_rentals() -> None:
    scraper = ImmowebScraper(request_delay=0.2)
    listings = scraper.scrape(limit=5)

    assert listings
    assert all(item.transaction_type == "FOR_RENT" for item in listings)
    assert all(item.property_type in {"APARTMENT", "HOUSE"} for item in listings)
    assert all(item.id for item in listings)
    assert any(item.price for item in listings)
    assert any(item.locality for item in listings)
