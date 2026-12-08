"""Send a TripPilot CSV to Google My Maps by driving YOUR Chrome on THIS Mac.

Runs locally only. It never sees your Google password: you sign in yourself, once,
in the browser window `login` opens, and the session is kept in ~/.trippilot/chrome-profile.

    python automation/mymaps_sync.py login
    python automation/mymaps_sync.py check
    python automation/mymaps_sync.py import trippilot_mymaps.csv --title "Kyoto 2 days"

My Maps has no public API, so this clicks through the web UI. Google can change that UI;
every step saves a screenshot to ~/.trippilot/logs/<time>/ so a broken step is easy to see.
"""

import argparse
import contextlib
import csv
import json
import re
import sys
import time
from pathlib import Path

HOME = Path.home() / ".trippilot"
PROFILE = HOME / "chrome-profile"
import os

MYMAPS = os.getenv("TRIPPILOT_MYMAPS_URL", "https://www.google.com/maps/d/?hl=en")  # English UI keeps texts stable


# English first; Japanese as a fallback in case Google ignores hl=en on a page.
T = {
    "create": r"create a new map|新しい地図を作成",
    "untitled": r"untitled map|無題の地図",
    "untitled_layer": r"untitled layer|無題のレイヤ",
    "untitled_exact": r"^(untitled map|無題の地図)$",
    "save": r"^(save|保存)$",
    "import": r"^(import|インポート)$",
    "browse": r"^\s*(browse|select a file from your device|select files from your device|参照|デバイスのファイルを選択)\s*$",
    "upload_tab": r"^(upload|アップロード)$",
    "columns": r"choose columns to position|placemarks|マーカーを配置|位置情報を示す列",
    "continue": r"^(continue|続行)$",
    "title_col": r"choose a column to title|title your markers|マーカーのタイトル|タイトルとして使用",
    "finish": r"^(finish|完了)$",
    "not_shown": r"\d+ ?(rows?|行).{0,20}(couldn.t|could not|表示できません)",
    "uniform": r"^(uniform style|均一スタイル)$",
    "group_by": r"group places by|グループ化",
}


GOOGLE = "google.com/maps/d" in MYMAPS
CREATE_URL = os.getenv("TRIPPILOT_MYMAPS_CREATE_URL", "https://www.google.com/maps/d/create?hl=en" if GOOGLE else "")


def _en(url: str) -> str:
    """Same URL with the UI forced to English."""
    if "hl=en" in url:
        return url
    return url + ("&" if "?" in url else "?") + "hl=en"


class NotLoggedIn(RuntimeError):
    pass


class StepFailed(RuntimeError):
    pass


def _browser(p, headless: bool):
    PROFILE.mkdir(parents=True, exist_ok=True)
    opts = dict(
        user_data_dir=str(PROFILE), headless=headless, locale="en-US",
        viewport={"width": 1400, "height": 900},
        args=["--disable-blink-features=AutomationControlled"],
        ignore_default_args=["--enable-automation"],
    )
    try:  # real Google Chrome: Google accepts sign-ins there more readily than in test Chromium
        return p.chromium.launch_persistent_context(channel="chrome", **opts)
    except Exception:
        return p.chromium.launch_persistent_context(**opts)


def _logged_in(page) -> bool:
    page.goto(MYMAPS, wait_until="domcontentloaded")
    page.wait_for_timeout(2500)
    if "accounts.google.com" in page.url:
        return False
    return page.get_by_text(re.compile(T["create"], re.I)).count() > 0


class Run:
    """Numbered steps with a screenshot after each one."""

    def __init__(self, page):
        self.page = page
        self.dir = HOME / "logs" / time.strftime("%Y%m%d-%H%M%S")
        self.dir.mkdir(parents=True, exist_ok=True)
        self.n = 0
        self.warnings: list[str] = []

    @contextlib.contextmanager
    def step(self, name: str, required: bool = True):
        self.n += 1
        shot = self.dir / f"{self.n:02d}-{re.sub(r'[^a-z0-9]+', '-', name.lower())}.png"
        try:
            yield
            self.page.screenshot(path=str(shot))
        except Exception as e:
            with contextlib.suppress(Exception):
                self.page.screenshot(path=str(shot))
            if required:
                raise StepFailed(f"Step {self.n} '{name}' failed: {e}. Screenshot: {shot}") from e
            self.warnings.append(f"'{name}' was skipped ({type(e).__name__}); do it by hand. Screenshot: {shot}")


def _click_text(scope, pattern: str, timeout: int = 15000):
    scope.get_by_text(re.compile(pattern, re.I)).first.click(timeout=timeout)


def _click_visible(page, pattern: str, id_suffix: str | None = None, timeout: int = 20000) -> None:
    """Click the first VISIBLE match. Google pages keep hidden copies of many controls, so `.first`
    can land on one that never becomes clickable. Never clicks hidden controls."""
    deadline = time.time() + timeout / 1000
    while time.time() < deadline:
        locs = ([page.locator(f"[id$='{id_suffix}']")] if id_suffix else []) + [page.get_by_text(re.compile(pattern, re.I))]
        for loc in locs:
            for i in range(loc.count()):
                el = loc.nth(i)
                targets = [el] + [el.locator("*").nth(j) for j in range(min(el.locator("*").count(), 5))]
                for t in targets:
                    if t.is_visible():
                        t.click(timeout=5000)
                        return
        page.wait_for_timeout(500)
    raise TimeoutError(f"No visible element matching {pattern!r}")


def _any_visible(loc) -> bool:
    return any(loc.nth(i).is_visible() for i in range(loc.count()))


def _settle(page) -> None:
    """Wait for a (new) tab to load and force the editor into English."""
    page.wait_for_load_state("domcontentloaded")
    for _ in range(20):  # a new tab starts at about:blank
        if page.url.startswith("http"):
            break
        page.wait_for_timeout(500)
    if GOOGLE and "/maps/d/" in page.url and "hl=en" not in page.url:
        page.goto(_en(page.url), wait_until="domcontentloaded")


def _is_new_map(page) -> bool:
    """A brand-new map: editor URL, an empty 'Untitled layer' and a visible Import link.
    An existing map with data hides its Import link, so this never matches one of your maps."""
    if GOOGLE and "/edit" not in page.url:
        return False
    return (_any_visible(page.get_by_text(re.compile(T["untitled_layer"], re.I)))
            and (_any_visible(page.locator("[id$='layerview-import-link']"))
                 or _any_visible(page.get_by_text(re.compile(T["import"], re.I)))))


NOTES: list[str] = []


def _describe(page) -> str:
    layer = _any_visible(page.get_by_text(re.compile(T["untitled_layer"], re.I)))
    imp_id = _any_visible(page.locator("[id$='layerview-import-link']"))
    imp_txt = _any_visible(page.get_by_text(re.compile(T["import"], re.I)))
    return f"url={page.url[:90]} layer={layer} import_id={imp_id} import_text={imp_txt}"


def _wait_new_map(page, seconds: int = 25) -> bool:
    for _ in range(seconds * 2):
        if _is_new_map(page):
            return True
        page.wait_for_timeout(500)
    return False


def _open_new_map(ctx, page):
    """Open a brand-new, empty map. Raises if it can't prove the map is new, so existing maps are never touched."""
    if CREATE_URL:
        page.goto(CREATE_URL, wait_until="domcontentloaded")
        _settle(page)
        if _wait_new_map(page):
            return page
        NOTES.append("create-url: " + _describe(page))
    page.goto(MYMAPS, wait_until="domcontentloaded")
    page.wait_for_timeout(2000)
    pattern = re.compile(T["create"], re.I)
    tried = 0
    for kind in ("button", "link", "text"):
        loc = page.get_by_text(pattern) if kind == "text" else page.get_by_role(kind, name=pattern)
        for i in range(loc.count()):
            el = loc.nth(i)
            if not el.is_visible():
                continue
            tried += 1
            target = page
            try:
                with ctx.expect_page(timeout=8000) as new_tab:
                    el.click(timeout=5000)
                target = new_tab.value
            except Exception:
                pass  # opened in the same tab, or the click did nothing
            _settle(target)
            if _wait_new_map(target, seconds=25):
                return target
            NOTES.append(f"click {kind}: " + _describe(target))
            if target is not page:
                target.close()
            page.goto(MYMAPS, wait_until="domcontentloaded")  # back home, try the next candidate
            page.wait_for_timeout(1500)
    raise RuntimeError(f"Could not open a new empty map ({tried} 'Create a new map' candidates tried). "
                       "Stopped without changing anything. Seen: " + " | ".join(NOTES))


def _upload_in_picker(page, path: str, timeout_s: int = 60) -> None:
    """Google's file picker is an iframe that usually opens on a Drive tab: switch to Upload,
    then either fill its file input or click Browse and answer the file chooser."""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        for f in [f for f in page.frames if "picker" in (f.url or "")]:
            try:
                inp = f.locator("input[type=file]")
                if inp.count():
                    inp.first.set_input_files(path, timeout=10000)
                    return
                for loc in (f.get_by_role("button", name=re.compile(T["browse"], re.I)),
                            f.get_by_text(re.compile(T["browse"], re.I))):
                    for i in range(loc.count()):
                        if loc.nth(i).is_visible():
                            try:
                                with page.expect_file_chooser(timeout=6000) as fc:
                                    loc.nth(i).click()
                                fc.value.set_files(path)
                                return
                            except Exception:
                                continue  # not the real Browse button; keep looking
                nav = f.get_by_text(re.compile(T["upload_tab"], re.I))  # left-menu item, not a tab
                for i in range(nav.count()):
                    if nav.nth(i).is_visible():
                        nav.nth(i).click(timeout=3000)
                        page.wait_for_timeout(1500)
                        break
            except Exception:
                pass  # the picker is still loading or re-rendering; try again
        page.wait_for_timeout(1000)
    raise TimeoutError("Could not find the Upload tab / Browse button in Google's file picker")


def _read_csv(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def login(timeout_s: int = 300) -> dict:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        ctx = _browser(p, headless=False)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        if _logged_in(page):
            ctx.close()
            return {"ok": True, "message": "Already signed in."}
        print("Sign in to Google in the window that opened. Waiting up to", timeout_s, "seconds…", file=sys.stderr)
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            page.wait_for_timeout(3000)
            if "accounts.google.com" not in page.url and page.get_by_text(re.compile(T["create"], re.I)).count():
                ctx.close()
                return {"ok": True, "message": "Signed in. The session is saved for next time."}
            if "accounts.google.com" not in page.url and "google.com/maps/d" not in page.url:
                page.goto(MYMAPS)
        ctx.close()
        return {"ok": False, "message": "Timed out waiting for sign-in."}


def check(headless: bool = True) -> dict:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        ctx = _browser(p, headless=headless)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        ok = _logged_in(page)
        ctx.close()
    return {"ok": ok, "message": "Signed in." if ok else "Not signed in. Run: python automation/mymaps_sync.py login"}


def import_csv(csv_path: str, title: str, headless: bool = False, group_by: str = "Category") -> dict:
    from playwright.sync_api import TimeoutError as PWTimeout
    from playwright.sync_api import sync_playwright

    path = Path(csv_path).expanduser().resolve()
    rows = _read_csv(path)
    names = [r["Name"] for r in rows if r.get("Name")]
    if not names:
        raise ValueError(f"No rows with a Name in {path}")

    with sync_playwright() as p:
        ctx = _browser(p, headless=headless)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        if not _logged_in(page):
            ctx.close()
            raise NotLoggedIn("Not signed in to Google. Run: python automation/mymaps_sync.py login")
        run = Run(page)
        try:
            with run.step("create new map"):
                page = run.page = _open_new_map(ctx, page)

            with run.step("set map title", required=False):
                _click_visible(page, T["untitled_exact"], timeout=8000)
                dialog = page.get_by_role("dialog")
                dialog.locator("input").first.fill(title, timeout=8000)
                dialog.get_by_role("button", name=re.compile(T["save"], re.I)).click(timeout=8000)

            with run.step("open import"):
                page.keyboard.press("Escape")  # close the title dialog if it is still open
                page.wait_for_timeout(1000)
                _click_visible(page, T["import"], id_suffix="layerview-import-link")
                page.wait_for_timeout(1500)

            with run.step("upload csv"):
                _upload_in_picker(page, str(path))

            with run.step("choose location column (Address)"):
                page.get_by_text(re.compile(T["columns"], re.I)).first.wait_for(timeout=60000)
                page.get_by_role("checkbox", name=re.compile(r"^address$", re.I)).first.check(timeout=10000)
                page.get_by_role("button", name=re.compile(T["continue"], re.I)).first.click(timeout=10000)

            with run.step("choose title column (Name)"):
                page.get_by_text(re.compile(T["title_col"], re.I)).first.wait_for(timeout=30000)
                page.get_by_role("radio", name=re.compile(r"^name$", re.I)).first.check(timeout=10000)
                page.get_by_role("button", name=re.compile(T["finish"], re.I)).first.click(timeout=10000)

            with run.step("wait for import"):
                page.get_by_text(names[0], exact=True).first.wait_for(timeout=90000)
                page.wait_for_timeout(2000)

            not_shown = 0
            m = page.get_by_text(re.compile(T["not_shown"], re.I))
            if m.count():
                not_shown = int(re.search(r"\d+", m.first.inner_text()).group())

            with run.step(f"style by {group_by}", required=False):
                _click_visible(page, T["uniform"], timeout=10000)
                page.wait_for_timeout(800)
                popup = page.get_by_text(re.compile(T["group_by"], re.I)).first
                popup.wait_for(timeout=8000)
                # the dropdown inside the popup shows the same label as the link; it is the later one
                page.get_by_text(re.compile(T["uniform"], re.I)).last.click(timeout=8000)
                page.get_by_text(group_by, exact=True).last.click(timeout=8000)
                page.wait_for_timeout(800)
                page.keyboard.press("Escape")

            with run.step("verify places"):
                panel_text = page.inner_text("body")
                placed = [n for n in names if n in panel_text]
                missing = [n for n in names if n not in panel_text]

            map_url = page.url
            with run.step("verify map is saved", required=False):
                home = ctx.new_page()
                home.goto(MYMAPS, wait_until="domcontentloaded")
                home.get_by_text(title, exact=False).first.wait_for(timeout=20000)
                home.close()

            return {
                "ok": True, "map_url": map_url, "title": title,
                "rows": len(names), "placed": len(placed), "not_shown_reported": not_shown,
                "missing": missing, "warnings": run.warnings, "screenshots": str(run.dir),
                "next": "Open the Google Maps app with the same account → Saved (or You) → Maps.",
            }
        finally:
            with contextlib.suppress(Exception):
                ctx.close()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("login", help="Open Chrome and sign in to Google once")
    c = sub.add_parser("check", help="Check whether the saved session is signed in")
    c.add_argument("--show", action="store_true", help="Show the browser window")
    i = sub.add_parser("import", help="Create a My Map from a TripPilot CSV")
    i.add_argument("csv")
    i.add_argument("--title", default="TripPilot trip")
    i.add_argument("--headless", action="store_true", help="Hide the browser window")
    i.add_argument("--group-by", default="Category")
    ap.add_argument("--json", action="store_true", help="Print the result as JSON (for the app / MCP server)")
    args = ap.parse_args()

    try:
        if args.cmd == "login":
            result = login()
        elif args.cmd == "check":
            result = check(headless=not args.show)
        else:
            result = import_csv(args.csv, args.title, headless=args.headless, group_by=args.group_by)
    except (NotLoggedIn, StepFailed, ValueError, FileNotFoundError) as e:
        result = {"ok": False, "message": str(e)}
    except ImportError:
        result = {"ok": False, "message": "Playwright is not installed. Run: pip install -r requirements-local.txt "
                                          "&& playwright install chromium"}
    except Exception as e:  # browser crashed, no network, etc.
        result = {"ok": False, "message": f"{type(e).__name__}: {e}"}
    print(json.dumps(result, ensure_ascii=False, indent=None if args.json else 2))
    sys.exit(0 if result.get("ok") else 1)


if __name__ == "__main__":
    main()
