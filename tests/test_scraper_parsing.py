from immoweb_scraper import ImmowebScraper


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
