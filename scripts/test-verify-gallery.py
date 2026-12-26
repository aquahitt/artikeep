"""End-to-end checks on synthetic revisions, with no external requests."""
import sys
import zipfile
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.test_link_lookup import OLD
from tests.test_server import ServerTest


def inspect_zip(page, selector, expected):
    page.locator(selector).click()
    expect(page.locator("#dlg [name=mode]")).to_have_value("share")
    with page.expect_download() as event:
        page.locator('#dlg [value="ok"]').click()
    with zipfile.ZipFile(event.value.path()) as z:
        assert b"PRIVATE_" not in b"".join(z.read(n) for n in z.namelist())
        assert z.read(next(n for n in z.namelist() if n.endswith("/plan.md"))) == expected


def check(browser, f, lang):
    ru = lang == "ru"
    page = browser.new_page(locale=lang)
    page.set_default_timeout(4000)
    page.route("https://**/*", lambda r: r.abort())
    with patch.object(f.store, "version_files", wraps=f.store.version_files) as scan:
        page.goto(f.B, wait_until="domcontentloaded")
        page.locator("#q").fill(OLD)
        page.locator(".card [data-open]").click()
        scan.assert_not_called()
    dlg = page.locator("#dlg")
    page.locator('[data-check="1"]').click()
    expect(dlg).to_contain_text("img/logo.png")
    expect(dlg).to_contain_text("plan.md")
    expect(dlg).to_contain_text("Отсутствуют" if ru else "Missing")
    expect(dlg.locator("[data-saved]")).to_have_count(0)
    dlg.locator('[data-neighbor="2"]').click()
    expect(dlg).to_contain_text("SHA-256")
    expect(dlg).to_contain_text("Проверено" if ru else "Verified")
    expect(dlg).to_contain_text("plan.md")
    inspect_zip(page, "#dlg [data-saved]", b"approved")
    if not dlg.is_visible():
        page.locator('[data-check="2"]').click()
    inspect_zip(page, "#dlg [data-working]", b"unsaved edit")
    page.locator('[data-act="export"]').click()
    dlg.locator("[name=format]").select_option("zip")
    expect(dlg).to_contain_text("С контекстом" if ru else "With context")
    dlg.locator("[name=version]").select_option("2")
    dlg.locator("[name=mode]").select_option("context")
    with page.expect_download() as event:
        dlg.locator('[value="ok"]').click()
    with zipfile.ZipFile(event.value.path()) as z:
        data = b"".join(z.read(n) for n in z.namelist())
        assert b"PRIVATE_REQUEST" in data and b"PRIVATE_PATH" in data and b"approved" in data
        assert OLD.encode() not in data
    page.close()
    print(lang, "OK")


if __name__ == "__main__":
    f = ServerTest()
    f.setUp()
    try:
        for body in (b"draft", b"approved"):
            e, _ = f.store.save_item("plan", {"plan.md": body, "img/logo.png": b"logo"}, agent="codex",
                                     main="plan.md", request="PRIVATE_REQUEST", origin="/PRIVATE_PATH", extra={"former_urls": [OLD]})
        item = f.store.item_dir(e)
        (item / "plan.md").write_bytes(b"unsaved edit")
        (item / e["versions"][0]["dir"] / "img/logo.png").unlink()
        def state():
            return f.store.manifest_path.read_bytes(), {p: p.read_bytes() for p in item.rglob("*") if p.is_file()}
        before = state()
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for lang in ("en", "ru"):
                check(browser, f, lang)
                assert before == state()
    finally:
        f.tearDown()
