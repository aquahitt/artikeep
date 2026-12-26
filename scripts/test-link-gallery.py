"""Check exact URL lookup in Chromium, offline and via artikeep serve."""
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from artikeep import gallery
from tests.test_link_lookup import OLD, NEW, ORIGIN
from tests.test_server import ServerTest


def check(browser, url, lang):
    page = browser.new_page(locale=lang)
    page.route("https://**/*", lambda route: route.abort())
    requests = []
    page.on("request", lambda request: requests.append(request.url))
    page.goto(url)
    q = page.locator("#q")
    q.fill("KitchenPlan")
    expect(page.locator(".card")).to_have_count(1)
    requests.clear()
    for value in (NEW, ORIGIN, OLD):
        q.fill(value)
        expect(page.locator(".card")).to_have_count(2 if value == OLD else 1)
        label = page.locator(".link-match").first
        expect(label).to_contain_text(value)
        expect(label).to_contain_text("Ссылка" if lang == "ru" else "Link")
        expect(label.locator("test")).to_have_count(0)
    page.locator('[data-f="agents"][value="codex"] + .box').click()
    expect(page.locator(".card")).to_have_count(1)
    page.locator('[data-view="list"]').click()
    expect(page.locator(".link-match")).to_have_count(1)
    q.fill(NEW + "-unknown")
    expect(page.locator(".empty")).to_contain_text("Ссылка" if lang == "ru" else "Link")
    expect(page.locator('[data-f="agents"][value="codex"]')).to_be_checked()
    page.wait_for_timeout(350)
    assert not any("example.org" in r or "/api/search?q=https" in r for r in requests), requests
    assert page.url.split("#")[0] == url
    q.fill("KitchenPlan")
    expect(page.locator(".lrow:not(.head)")).to_have_count(1)
    page.close()


if __name__ == "__main__":
    f = ServerTest()
    f.setUp()
    try:
        f.store.save_item(NEW, {"index.html": b"<p>plan</p>"}, main="index.html", title="KitchenPlan",
                          agent="codex", url=NEW, origin=ORIGIN, extra={"former_urls": [OLD, OLD]})
        f.store.save_item("other", {"index.html": b"<p>copy</p>"}, main="index.html", title="Copy",
                          agent="import", origin=OLD)
        gallery.build(f.store, f.store.load())
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for url in ((f.home / "index.html").as_uri(), f.B + "/"):
                for lang in ("en", "ru"):
                    check(browser, url, lang)
                    print(url.split(":")[0], lang, "OK")
            browser.close()
    finally:
        f.tearDown()
