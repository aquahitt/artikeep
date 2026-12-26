"""Local-only status checks. Requires Playwright with Chromium."""
import subprocess
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from artikeep import worker
from artikeep.adapters import codex_summary
from tests.test_server import ServerTest


def check_sync(browser, f, lang):
    page = browser.new_page(locale=lang)
    page.route("https://**/*", lambda r: r.abort())
    calls = []
    page.on("request", lambda req: calls.append(req.url))
    page.goto(f.B, wait_until="domcontentloaded")
    page.locator("#statusbtn").click()
    status = page.locator("[data-sync]")
    expect(status).to_contain_text("подтверждена" if lang == "ru" else "confirmed")
    assert not any("remote=1" in url for url in calls)
    with page.expect_response("**/sync?remote=1"):
        page.locator("[data-remote]").click()
    expect(status).to_contain_text("подтверждена" if lang == "ru" else "confirmed")
    assert str(f.tmp / "origin.git") not in page.locator("#dlg").text_content()
    select = page.locator("#summary-project")
    summary = page.locator("[data-summary]")
    expect(select).to_have_value("")
    assert not any("codex-summary" in url for url in calls)
    a, b = [str(f.work / d / "project") for d in ("a", "b")]
    select.select_option(a)
    expect(summary).to_contain_text("report<img>.md")
    expect(summary.locator("img")).to_have_count(0)
    expect(summary).to_contain_text("artikeep add")
    expect(summary).to_contain_text("Устаревшая" if lang == "ru" else "Stale")
    expect(summary).to_contain_text("Ошибка записи" if lang == "ru" else "Archive write failed")
    select.select_option(b)
    expect(summary).to_contain_text("Нет сводки" if lang == "ru" else "No summary")
    expect(summary).not_to_contain_text("report<img>")
    pending = []
    page.route("**/codex-summary?*", lambda route: pending.append(route) if "%2Fa%2F" in route.request.url else route.continue_())
    with page.expect_request("**/codex-summary?*"):
        select.select_option(a)
    select.select_option(b)
    expect(summary).to_contain_text("Нет сводки" if lang == "ru" else "No summary")
    pending.pop().continue_()
    page.wait_for_timeout(150)
    expect(summary).not_to_contain_text("report<img>")
    expect(page.locator("#toast")).to_be_hidden()
    page.close()


if __name__ == "__main__":
    fixture = ServerTest()
    fixture.setUp()
    try:
        def git(*args):
            subprocess.run(["git", "-C", str(fixture.home), *args], check=True)
        remote = fixture.tmp / "origin.git"
        git("init", "-q", "--bare", "-b", "main", str(remote))
        git("init", "-q", "-b", "main")
        git("config", "user.email", "t@example.com")
        git("config", "user.name", "test")
        git("remote", "add", "origin", str(remote))
        fixture.store.settings["git_push"] = True
        for name in ("a", "b"):
            project = fixture.work / name / "project"
            project.mkdir(parents=True)
            fixture.store.save_item(name + "-plan", {"plan.md": b"plan"}, agent="codex", project=str(project))
        src = fixture.write("report<img>.md", "report")
        codex_summary.record(fixture.store, str(fixture.work / "a/project"), "sid", 1000000000,
                             {str(src): "failed: archive write failed", "skip": "skipped: excluded folder", "ok": "saved"})
        worker.sync(fixture.store, True)
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for lang in ("en", "ru"):
                check_sync(browser, fixture, lang)
                print("sync", lang, "OK")
    finally:
        fixture.tearDown()
