"""Run with Playwright and Chromium. All Git operations use a temporary archive."""
import subprocess
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from artikeep import collections
from tests.test_server import ServerTest


def snapshot(home):
    return {p.relative_to(home): (p.read_bytes(), p.stat().st_mtime_ns)
            for p in home.rglob("*") if p.is_file()
            and p.relative_to(home).parts[0] not in (".git", ".hooklog", ".cache")}


def check(browser, fixture, lang, broken=False):
    page = browser.new_page(locale=lang)
    page.set_default_timeout(5000)
    page.route("https://**/*", lambda route: route.abort())
    page.goto(fixture.B, wait_until="domcontentloaded")
    page.locator(".card [data-open]").first.click()
    before = snapshot(fixture.home)
    if broken:
        page.locator('[data-restore="1"]').click()
        page.locator('#dlg [value="ok"]').click()
        expect(page.locator("#dlg .msg")).to_contain_text(
            "Версия неполна" if lang == "ru" else "incomplete or unreadable")
    else:
        page.locator('[data-act="delete"]').click()
        phrases = (["текущие файлы", "все версии", "подборок", "может не быть", "коммит", "источника"]
                   if lang == "ru" else
                   ["current files", "all versions", "collections", "no recoverable copy", "commit", "source"])
        warning = page.locator("#dlg").inner_text().lower()
        for phrase in phrases:
            assert phrase in warning, warning
    page.keyboard.press("Escape")
    expect(page.locator("#dlg")).not_to_be_visible()
    assert before == snapshot(fixture.home)
    page.close()


def run(browser, fixture):
    def git(*args):
        subprocess.run(["git", "-C", str(fixture.home), "-c", "core.hooksPath=/dev/null",
                        "-c", "user.name=Test", "-c", "user.email=test@example.org", *args], check=True)

    collections.add(fixture.store, "Plans", [fixture.e1["dir"]])
    for state in ("no git", "uncommitted", "committed", "later edits"):
        if state == "uncommitted":
            git("init", "-q")
        elif state == "committed":
            git("add", "-A")
            git("commit", "--no-gpg-sign", "-qm", "seed")
        elif state == "later edits":
            fixture.store.save_item("a", {"index.html": b"later"}, agent="codex", main="index.html")
        for lang in ("ru", "en"):
            check(browser, fixture, lang)
        print(state, "RU/EN OK")
    first = fixture.manifest()["items"]["a"]["versions"][0]
    (fixture.store.item_dir(fixture.e1) / first["dir"] / "index.html").unlink()
    for lang in ("ru", "en"):
        check(browser, fixture, lang, broken=True)
    print("incomplete restore RU/EN OK")


if __name__ == "__main__":
    fixture = ServerTest()
    fixture.setUp()
    try:
        with sync_playwright() as playwright:
            run(playwright.chromium.launch(), fixture)
    finally:
        fixture.tearDown()
