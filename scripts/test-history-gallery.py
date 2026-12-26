"""Optional browser test. Run with Playwright and its Chromium installed."""
import re
import sys
import zipfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.test_server import ServerTest


def check(browser, fixture, lang):
    page = browser.new_page(locale=lang)
    page.set_default_timeout(5000)
    page.route("https://**/*", lambda route: route.abort())
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(fixture.B, wait_until="domcontentloaded", timeout=20000)
    query = page.locator("#q")
    toggle = page.locator("[data-history]").first
    expect(toggle).to_have_text("Все версии" if lang == "ru" else "All versions")
    page.locator('[data-f="agents"][value="codex"] + .box').click()
    query.fill("delivery")
    expect(page.locator(".snip")).to_have_count(1)
    toggle.click()
    expect(page.locator(".history-match")).to_have_count(1)
    expect(page.locator("[data-version-compare]")).to_have_count(0)
    toggle.click()
    query.fill("pickup")
    page.locator(".empty [data-history]").click()
    expect(page.locator('[data-f="agents"][value="codex"]')).to_be_checked()
    expect(page.locator(".history-note")).to_contain_text("PDF")
    expect(page.locator(".card")).to_have_count(1)
    expect(page.locator(".history-match mark")).to_have_text("pickup")
    expect(page.locator(".history-match img")).to_have_count(0)
    with page.expect_popup() as opened:
        page.locator(".history-match a").click()
    expect(opened.value.locator("body")).to_contain_text("pickup")
    opened.value.close()
    page.locator("[data-version-copy]").click()
    expect(page.locator("#dlg")).to_contain_text("Для передачи" if lang == "ru" else "For sharing")
    with page.expect_download() as download:
        page.locator('#dlg [value="ok"]').click()
    with zipfile.ZipFile(download.value.path()) as z:
        assert b"purple" not in b"".join(z.read(n) for n in z.namelist())
        assert b"pickup" in z.read(next(f for f in z.namelist() if f.endswith("/index.html")))
    page.locator("[data-version-compare]").click()
    expect(page.locator("#cmp iframe").first).to_have_attribute("src", re.compile("versions/001-"))
    expect(page.locator("#cmp iframe").last).to_have_attribute("src", re.compile("versions/002-"))
    page.locator("[data-cmp-close]").click()
    page.locator('[data-restore="1"]').click()
    expect(page.locator("#dlg")).to_be_visible()
    page.keyboard.press("Escape")
    page.locator("#drawer [data-close]").click()
    query.fill("shared")
    expect(page.locator(".history-match")).to_have_count(2)
    expect(page.locator("[data-version-compare]")).to_have_count(1)
    page.locator('[data-view="list"]').click()
    query.fill("purple")
    expect(page.locator(".history-match")).to_contain_text("Запрос" if lang == "ru" else "Request")
    query.fill("absent")
    expect(page.locator(".empty p")).to_be_visible()
    query.fill("plan")
    expect(page.locator(".history-match")).to_contain_text("Заголовок" if lang == "ru" else "Title")
    expect(page.locator(".history-match button")).to_have_count(0)
    assert not errors, errors
    page.close()


if __name__ == "__main__":
    fixture = ServerTest()
    fixture.setUp()
    try:
        for text, request in (("pickup shared &lt;img src=x&gt;", "purple"), ("delivery shared", "blue")):
            fixture.store.save_item("plan", {"index.html": ("<p>" + text + "</p>").encode()},
                                    title="Plan", main="index.html", agent="codex", request=request)
        fixture.store.save_item("elsewhere", {"index.html": b"<p>pickup shared</p>"}, agent="import",
                                title="Elsewhere", main="index.html")
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for lang in ("en", "ru"):
                check(browser, fixture, lang)
                print(lang, "OK")
            browser.close()
        assert len(fixture.manifest()["items"]["plan"]["versions"]) == 2
    finally:
        fixture.tearDown()
