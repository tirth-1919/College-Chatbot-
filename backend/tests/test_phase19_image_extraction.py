from app.services.html_extractor import parse_and_clean_html


def test_extracts_lazy_images_and_srcset_candidates():
    content = parse_and_clean_html(
        """<html><head><title>College Events</title></head><body>
        <img data-src="/media/fest.jpg" alt="Annual festival" width="640" height="480">
        <img data-srcset="/media/lab-small.jpg 320w, /media/lab-large.jpg 900w" alt="Laboratory" width="900" height="600">
        </body></html>""",
        "https://aitindia.in/events/",
    )
    urls = {item["url"] for item in content.image_candidates}
    assert "https://aitindia.in/media/fest.jpg" in urls
    assert "https://aitindia.in/media/lab-small.jpg" in urls


def test_extracts_open_graph_images_but_does_not_treat_as_approved():
    content = parse_and_clean_html(
        """<html><head><title>Campus</title>
        <meta property="og:image" content="/media/campus.jpg">
        <meta name="twitter:image" content="https://media.aitindia.in/building.jpg">
        </head><body><p>Campus information</p></body></html>""",
        "https://aitindia.in/",
    )
    assert [candidate["url"] for candidate in content.image_candidates] == [
        "https://aitindia.in/media/campus.jpg",
        "https://media.aitindia.in/building.jpg",
    ]
