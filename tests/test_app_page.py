"""The page the window shows, and the bridge it talks through."""
import re
from pathlib import Path

from rippr import app

UI = Path(__file__).resolve().parent.parent / "rippr" / "ui"


def test_build_html_inlines_everything_and_drops_the_dev_mock():
    html = app.build_html({"version": "9.9.9", "settings": {}, "jobs": [], "selftest": False}, dark=False)
    assert '<html lang="en" data-theme="light">' in html
    assert "dev/mock.js" not in html and "data-dev" not in html
    assert 'href="styles.css"' not in html and 'src="app.js"' not in html
    assert "window.__RIPPR_BOOT__" in html
    assert html.count("<style>") == 1


def test_boot_data_cannot_close_the_script_tag():
    html = app.build_html({"version": "1", "settings": {}, "jobs": [{"title": "</script><b>x"}], "selftest": False}, dark=True)
    boot = html[html.index("window.__RIPPR_BOOT__"):]
    boot = boot[:boot.index("</script>")]
    assert "<\\/script>" in boot


def test_every_call_the_page_makes_exists_on_the_api():
    js = (UI / "app.js").read_text(encoding="utf-8")
    called = set(re.findall(r"\bcall\('([a-z_]+)'", js))
    exposed = {name for name in dir(app.Api) if not name.startswith("_") and callable(getattr(app.Api, name))}
    assert called, "found no bridge calls in app.js"
    assert called <= exposed, f"missing on Api: {sorted(called - exposed)}"


def test_api_holds_no_state():
    # pywebview resolves "window.pywebview.api.a.b" by walking attributes, so an
    # attribute on the Api would be reachable from the page.
    assert not vars(app.Api())


def test_navigation_guard():
    app.S.page_loaded = False
    assert app._allowed_navigation("data:text/html;charset=utf-8;base64,AAAA")
    assert app._allowed_navigation("about:blank")
    assert not app._allowed_navigation("https://example.com/")
    app.S.page_loaded = True
    try:
        assert not app._allowed_navigation("data:text/html;base64,AAAA")
        assert not app._allowed_navigation("about:blank")
    finally:
        app.S.page_loaded = False


def test_links_the_page_may_open_are_fixed():
    for name in ("repo", "issues", "releases"):
        assert app._LINKS[name].startswith("https://")
    assert "javascript" not in " ".join(app._LINKS.values())
