from pathlib import Path
from gold.importers.html import HTMLFilter


def test_convert_html_to_text():
    html = """
<html>
  <head><title>Page title</title></head>
  <body>
    <h1>Header</h1>
    <!--Ignored-->
    <p>Body paragraph</p>
    <img src="image.png" alt="Alt text">
    <img src="noalt.png">
  </body>
  Should be ignored
</html>"""
    # html = (Path(__file__).parent / "ebay.html").read_text()
    text = HTMLFilter.convert_html_to_text(html)
    assert text == "Header\nBody paragraph\nAlt text"


def test_ignore_classes():
    html = """
<html>
  <head><title>Page title</title></head>
  <body>
    <p>Some content</p>
    <p class="ignore">Ignore <b>this</b></p>
    <p>More content</p>
  </body>
</html>"""
    text = HTMLFilter.convert_html_to_text(html, ignore_classes=["ignore"])
    assert text == "Some content\nMore content"


def test_ebay():
    parent = Path(__file__).parent
    html = (parent / "ebay.html").read_text()
    expected = (parent / "ebay.txt").read_text()
    text = HTMLFilter.convert_html_to_text(html, ignore_classes=["hide-in-mobile"])
    assert text == expected


def test_ebay2():
    parent = Path(__file__).parent
    html = (parent / "ebay2.html").read_text()
    expected = (parent / "ebay2.txt").read_text()
    text = HTMLFilter.convert_html_to_text(html, ignore_classes=["hide-in-mobile"])
    assert text == expected
