import json

from app.main import app
from scripts.export_docs import render


def embedded_spec(page):
    start = page.index("var spec = ") + len("var spec = ")
    return json.JSONDecoder().raw_decode(page[start:])[0]


def test_render_embeds_the_spec():
    spec = app.openapi()
    page = render(spec)
    assert embedded_spec(page) == spec
    assert f"<title>{spec['info']['title']} - ReDoc</title>" in page


def test_render_escapes_markup():
    spec = {"info": {"title": "A & B", "description": "</script><b>"}}
    page = render(spec)
    assert "<title>A &amp; B - ReDoc</title>" in page
    assert "</script><b>" not in page
    assert embedded_spec(page) == spec
