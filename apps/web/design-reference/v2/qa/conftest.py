"""Offline prototype browser harness; never calls production APIs."""
import os, shutil, json
from pathlib import Path
import pytest
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
PROTOTYPES = ROOT / "prototypes"

@pytest.fixture(scope="session")
def browser():
    with sync_playwright() as pw:
        path = os.getenv("CHROMIUM_EXECUTABLE") or shutil.which("chromium") or shutil.which("chromium-browser")
        options = {"executable_path": path} if path else {}
        instance = pw.chromium.launch(headless=True, **options)
        yield instance
        instance.close()

@pytest.fixture
def load(browser):
    context = browser.new_context(viewport={"width": 1580, "height": 980}, device_scale_factor=1)
    # The specimens are self-contained; block all network requests.
    context.route("**/*", lambda route: route.abort())
    errors = []
    def open_page(workspace, *, query="", storage=None, width=1580, height=980):
        page = context.new_page(); page.set_viewport_size({"width":width,"height":height})
        page.set_default_timeout(4500)
        page.on("pageerror", lambda error: errors.append(str(error)))
        source = (PROTOTYPES / f"powerforge-{workspace}-prototype.html").read_text(encoding="utf-8")
        # about:blank has no localStorage or query. Emulate only these browser inputs.
        seed = json.dumps(storage or {}).replace("<", "\\u003c")
        shim = "<script>window.__testStorage=" + seed + ";Object.defineProperty(window,'localStorage',{value:{getItem:k=>window.__testStorage[k]??null,setItem:(k,v)=>window.__testStorage[k]=String(v),removeItem:k=>delete window.__testStorage[k]}});</script>"
        source = source.replace("<head>", "<head>"+shim, 1)
        if query:
            source = source.replace("new URLSearchParams(location.search)", "new URLSearchParams("+json.dumps(query)+")")
        page.set_content(source, wait_until="load")
        return page
    yield open_page
    context.close()
    assert not errors, errors

def choose(page, selector, value):
    """Operate the visible custom select, not the hidden native input."""
    native = page.locator(selector)
    label = native.locator(f'option[value="{value}"]').inner_text() if native.locator(f'option[value="{value}"]').count() else value
    combo = native.locator("xpath=..").get_by_role("combobox")
    combo.scroll_into_view_if_needed()
    # Some scrollable drawers close the portalled popup on auto-scroll.
    # Use keyboard selection through the real combobox in that case as well.
    combo.click()
    page.wait_for_timeout(200)  # Let the drawer/popup scroll transition settle.
    if combo.get_attribute("aria-expanded") != "true":
        combo.press("Space")
        page.wait_for_timeout(200)
    option = page.get_by_role("option", name=label, exact=True)
    option.wait_for(state="visible")
    index = native.locator("option").evaluate_all("(options, label) => options.findIndex(o => o.textContent.trim() === label.trim())", label)
    combo.press("Home")
    for _ in range(index):
        combo.press("ArrowDown")
    combo.press("Enter")
    assert native.input_value() == value or native.locator("option:checked").inner_text() == label
