import csv
import json

from immoweb_scraper import ImmowebScraper
from immoweb_scraper.scraper import ProxyPool, save_listings_csv


def test_parse_result_cards_extracts_search_result_rows() -> None:
    html = """
    <article class="card card--result">
      <a href="https://www.immoweb.be/en/classified/apartment/for-rent/brussels/1000/21500001"
         aria-label="Apartment to rent, Brussels (1200 €)">Apartment</a>
      <p>€1,200 per month · 2 bedrooms · 85 m²</p>
      <div style="background-image: url(https://example.test/image.jpg)"></div>
    </article>
    """
    scraper = ImmowebScraper()

    listings = scraper.parse_result_cards(
        html,
        "https://www.immoweb.be/en/search/apartment/for-rent",
    )

    assert len(listings) == 1
    assert listings[0].id == 21500001
    assert listings[0].transaction_type == "FOR_RENT"
    assert listings[0].property_type == "APARTMENT"
    assert listings[0].price == 1200
    assert listings[0].surface_m2 == 85
    assert listings[0].bedrooms == 2
    assert listings[0].locality == "Brussels"


def test_parse_detail_page_extracts_enriched_fields() -> None:
    payload = {
        "id": 21539833,
        "customers": [
            {
                "name": "ABITA IMMO",
                "email": "hello@example.test",
                "phoneNumber": "+3200000000",
                "website": "https://agency.example.test",
            }
        ],
        "media": {
            "pictures": [
                {
                    "smallUrl": "https://img.example.test/1-small.jpg",
                    "largeUrl": "https://img.example.test/1-large.jpg",
                    "extralargeUrl": "https://img.example.test/1-xl.jpg",
                },
                {
                    "smallUrl": "https://img.example.test/2-small.jpg",
                    "largeUrl": "https://img.example.test/2-large.jpg",
                },
            ]
        },
        "price": {"mainValue": 1025, "mainDisplayPrice": "€1,025"},
        "publication": {
            "creationDate": "2026-05-01T10:00:00",
            "lastModificationDate": "2026-05-02T08:00:00",
        },
        "transaction": {
            "type": "FOR_RENT",
            "rental": {"monthlyRentalPrice": 1025},
            "certificates": {"epcScore": "D"},
        },
        "property": {
            "type": "APARTMENT",
            "subtype": "GROUND_FLOOR",
            "title": "Ground floor in Woluwe-Saint-Lambert",
            "description": "Spacious renovated apartment with terrace.",
            "netHabitableSurface": 70,
            "bedroomCount": 1,
            "roomCount": 4,
            "bathroomCount": 1,
            "toiletCount": 1,
            "parkingCountIndoor": 1,
            "parkingCountOutdoor": 2,
            "hasGarden": True,
            "gardenSurface": 30,
            "hasTerrace": True,
            "terraceSurface": 8,
            "hasLift": True,
            "hasBalcony": False,
            "hasAirConditioning": False,
            "location": {
                "locality": "Woluwe-Saint-Lambert",
                "postalCode": "1200",
                "province": "Brussels",
                "region": "Brussels",
                "street": "Avenue des Cerisiers",
                "number": "95",
                "latitude": 50.84,
                "longitude": 4.40,
            },
            "building": {"constructionYear": 1997},
            "energy": {"heatingType": "GAS", "hasDoubleGlazing": True},
            "kitchen": {"type": "HYPER_EQUIPPED"},
        },
    }
    html = f"<html><script>window.classified = {json.dumps(payload)};</script></html>"
    scraper = ImmowebScraper()

    listing = scraper.parse_detail_page(
        html,
        "https://www.immoweb.be/en/classified/ground-floor/for-rent/wsl/1200/21539833",
    )

    assert listing is not None
    assert listing.id == 21539833
    assert listing.description == "Spacious renovated apartment with terrace."
    assert listing.customer_name == "ABITA IMMO"
    assert listing.agency_email == "hello@example.test"
    assert listing.agency_phone == "+3200000000"
    assert listing.agency_website == "https://agency.example.test"
    assert listing.photo_count == 2
    assert listing.photo_urls == [
        "https://img.example.test/1-xl.jpg",
        "https://img.example.test/2-large.jpg",
    ]
    assert listing.has_garden is True
    assert listing.garden_surface == 30
    assert listing.has_lift is True
    assert listing.has_double_glazing is True
    assert listing.heating_type == "GAS"
    assert listing.kitchen_type == "HYPER_EQUIPPED"


def test_save_listings_csv_serializes_lists(tmp_path) -> None:
    scraper = ImmowebScraper()
    listing = scraper.parse_detail_page(
        "<html><script>window.classified = "
        + json.dumps(
            {
                "id": 1,
                "customers": [{"name": "Agency"}],
                "media": {
                    "pictures": [
                        {"largeUrl": "https://img.example.test/1.jpg"},
                        {"largeUrl": "https://img.example.test/2.jpg"},
                    ]
                },
                "transaction": {"type": "FOR_RENT"},
                "property": {
                    "type": "APARTMENT",
                    "subtype": "LOFT",
                    "location": {"locality": "Brussels", "postalCode": "1000"},
                },
            }
        )
        + ";</script></html>",
        "https://www.immoweb.be/en/classified/loft/for-rent/brussels/1000/1",
    )
    assert listing is not None

    output_path = tmp_path / "listings.csv"
    save_listings_csv([listing], output_path)

    with output_path.open(newline="", encoding="utf-8") as handle:
        row = next(csv.DictReader(handle))

    assert row["photo_urls"] == json.dumps(
        [
            "https://img.example.test/1.jpg",
            "https://img.example.test/2.jpg",
        ],
        ensure_ascii=False,
    )


def test_proxy_pool_rotates_and_filters_comments(tmp_path) -> None:
    proxy_file = tmp_path / "proxies.txt"
    proxy_file.write_text(
        "# first proxy\nhttp://proxy-1.example:8000\n\nhttp://proxy-2.example:8000\n",
        encoding="utf-8",
    )

    pool = ProxyPool.from_sources(
        primary_proxy="http://proxy-0.example:8000",
        proxy_list_file=proxy_file,
    )

    assert len(pool) == 3
    assert pool.next_proxy() == "http://proxy-0.example:8000"
    assert pool.next_proxy() == "http://proxy-1.example:8000"
    assert pool.next_proxy() == "http://proxy-2.example:8000"
    assert pool.next_proxy() == "http://proxy-0.example:8000"


def test_property_type_mapping_handles_project_subtypes() -> None:
    scraper = ImmowebScraper()

    assert scraper._property_type_from_subtype("LOFT") == "APARTMENT"
    assert (
        scraper._property_type_from_subtype("NEW_REAL_ESTATE_PROJECT_APARTMENTS")
        == "APARTMENT"
    )
