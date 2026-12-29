"""
The Stock page in a real browser: editing counts, Apply and Cancel, the unsaved changes warning, sorting.

Skipped when Playwright is not installed. To run it::

    pip install playwright && playwright install chromium
    pytest tests/test_stock_page_browser.py
"""
import os
from datetime import datetime, timedelta, timezone

import pytest
from django.urls import reverse

from bambu_run.models import (
    Filament, FilamentColor, FilamentSnapshot, FilamentStock, Printer, PrinterMetrics,
)

sync_api = pytest.importorskip("playwright.sync_api")
expect = sync_api.expect

os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"  # Playwright runs an event loop in this thread
TIMEOUT_MS = 10_000


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.environ.get("BROWSER_CHANNEL"))
        yield browser
        browser.close()


@pytest.fixture
def page(browser, live_server, client, django_user_model):
    """The Stock page with Black (3 sealed, 0 opened) and White (0 sealed, 2 opened)."""
    black = FilamentColor.objects.create(
        color_name="Black", color_code="000000", filament_type="PLA", filament_sub_type="PLA Basic")
    FilamentStock.objects.create(filament_color=black, sealed_count=3)
    for _ in range(2):
        Filament.objects.create(type="ABS", brand="Bambu Lab", color="White", color_hex="#FFFFFF", remaining_percent=50)

    client.force_login(django_user_model.objects.create_user(username="tester", password="pw"))
    context = browser.new_context()
    context.add_cookies([{"name": "sessionid", "value": client.cookies["sessionid"].value, "url": live_server.url}])
    page = context.new_page()
    page.set_default_timeout(TIMEOUT_MS)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(live_server.url + reverse("bambu_run:stock_list"))
    yield page
    context.close()
    assert errors == []


def row(page, name):
    return page.locator("[data-stock-row]", has_text=name)


def step(page, name, label, times=1):
    for _ in range(times):
        row(page, name).get_by_role("button", name=label).click()


def sealed(page, name) -> str:
    return row(page, name).locator("[data-stock-sealed]").inner_text()


def names(page) -> list:
    return page.locator("[data-stock-row] .stock-name").all_inner_texts()


def saved_boxes() -> dict:
    return dict(FilamentStock.objects.values_list("filament_color__color_name", "sealed_count"))


def test_nothing_is_saved_until_the_changes_are_confirmed(page):
    apply, dialog = page.locator("#stock-apply-open"), page.locator("#stock-apply")
    expect(apply).to_be_disabled()
    expect(page.locator("#stock-cancel")).to_be_hidden()

    step(page, "Black", "One less")
    step(page, "White", "One more", times=2)
    expect(apply).to_be_enabled()
    assert saved_boxes() == {"Black": 3}

    apply.click()
    expect(dialog.locator("li")).to_have_count(2)
    expect(dialog).to_contain_text("3 → 2")
    expect(dialog).to_contain_text("0 → 2")
    dialog.get_by_role("button", name="Go back").click()
    expect(dialog).to_be_hidden()
    assert (sealed(page, "Black"), saved_boxes()) == ("2", {"Black": 3})

    apply.click()
    dialog.get_by_role("button", name="Apply").click()
    expect(dialog).to_be_hidden()
    expect(apply).to_be_disabled()
    assert (sealed(page, "Black"), sealed(page, "White")) == ("2", "2")
    assert saved_boxes() == {"Black": 2, "White": 2}


def test_cancel_takes_back_every_change(page):
    step(page, "Black", "One less", times=3)
    expect(row(page, "Black").get_by_role("button", name="One less")).to_be_disabled()
    step(page, "White", "One more")
    page.locator("#stock-cancel").click()
    assert (sealed(page, "Black"), sealed(page, "White")) == ("3", "0")
    expect(page.locator("#stock-apply-open")).to_be_disabled()


def test_going_back_to_the_saved_count_is_not_a_change(page):
    step(page, "Black", "One more")
    step(page, "Black", "One less")
    expect(page.locator("#stock-apply-open")).to_be_disabled()


def test_refused_changes_show_why_and_the_new_count(page):
    step(page, "Black", "One less", times=3)
    FilamentStock.objects.update(sealed_count=1)  # the AMS took two off in the meantime
    page.locator("#stock-apply-open").click()
    page.locator("#stock-apply").get_by_role("button", name="Apply").click()
    expect(page.locator("#stock-error")).to_contain_text("Black PLA Basic")
    assert saved_boxes() == {"Black": 1}
    expect(row(page, "Black").locator("[data-stock-sealed]")).to_have_text("0")


def test_leaving_warns_only_when_there_are_unsaved_changes(page):
    dialogs = []

    def stay(dialog):
        dialogs.append(dialog.type)
        dialog.dismiss()

    page.on("dialog", stay)
    step(page, "Black", "One less")
    page.locator(".nav-tabs").get_by_role("link", name="Spools").click()
    page.wait_for_timeout(500)
    assert dialogs == ["beforeunload"]
    assert page.url.endswith(reverse("bambu_run:stock_list"))

    page.locator("#stock-cancel").click()
    page.locator(".nav-tabs").get_by_role("link", name="Spools").click()
    page.wait_for_url("**" + reverse("bambu_run:filament_list"))
    assert dialogs == ["beforeunload"]


def fold(page, material):
    return page.locator("[data-stock-group]", has_text=material).get_by_role("button")


def test_spools_start_expanded(page):
    spools = page.locator(".stock-spools a")
    expect(spools.first).to_be_visible()
    page.get_by_role("button", name="Collapse all").click()
    expect(spools.first).to_be_hidden()
    page.get_by_role("button", name="Expand all").click()
    expect(spools.first).to_be_visible()
    row(page, "White").locator("[data-stock-toggle]").click()
    expect(spools.first).to_be_hidden()
    expect(row(page, "White")).to_be_visible()


def test_a_product_type_folds_away_and_keeps_its_totals(page):
    expect(fold(page, "ABS")).to_have_attribute("aria-expanded", "true")
    step(page, "White", "One more")
    fold(page, "ABS").click()
    expect(fold(page, "ABS")).to_have_attribute("aria-expanded", "false")
    expect(row(page, "White")).to_be_hidden()
    expect(page.locator(".stock-spools a").first).to_be_hidden()
    expect(row(page, "Black")).to_be_visible()
    assert headings(page)[0] == ["ABS", "1", "2", "3"]
    expect(page.locator("#stock-apply-open")).to_have_text("Apply (1)")
    fold(page, "ABS").click()
    expect(page.locator(".stock-spools a").first).to_be_visible()


def test_collapse_all_leaves_only_the_product_types(page):
    page.get_by_role("button", name="Collapse all").click()
    expect(page.locator("[data-stock-row]:visible")).to_have_count(0)
    assert headings(page) == [["ABS", "0", "2", "2"], ["PLA Basic", "3", "0", "3"]]
    fold(page, "ABS").click()
    expect(row(page, "White")).to_be_visible()
    expect(page.locator(".stock-spools a").first).to_be_hidden()


def test_search_finds_products_in_a_folded_type(page):
    page.get_by_role("button", name="Collapse all").click()
    page.locator("#stock-search").fill("white")
    expect(row(page, "White")).to_be_visible()
    fold(page, "ABS").click()
    expect(row(page, "White")).to_be_hidden()
    page.locator("#stock-search").fill("")
    expect(page.locator("[data-stock-row]:visible")).to_have_count(0)


def test_each_level_is_indented_further(page):
    left = [page.locator(selector).first.bounding_box()["x"] for selector in (
        "[data-stock-group] .stock-fold-name", "[data-stock-row] .stock-swatch", ".stock-spools a")]
    assert left[0] < left[1] < left[2]


def headings(page) -> list:
    return page.locator("[data-stock-group]:visible").evaluate_all(
        "rows => rows.map(row => [...row.children].map(cell => cell.innerText.trim()))")


def test_materials_are_headings_with_their_totals(page):
    assert headings(page) == [["ABS", "0", "2", "2"], ["PLA Basic", "3", "0", "3"]]
    step(page, "White", "One more")
    assert headings(page)[0] == ["ABS", "1", "2", "3"]
    page.locator("#stock-cancel").click()
    page.locator("#stock-search").fill("black")
    assert headings(page) == [["PLA Basic", "3", "0", "3"]]


@pytest.mark.parametrize("column,ascending", [
    # ABS: Red 0 sealed + 1 opened, White 0 + 2. PLA Basic: Black 4 + 0.
    ("Product", ["Red", "White", "Black"]), ("Sealed", ["Red", "White", "Black"]),
    ("Opened", ["Black", "Red", "White"]), ("Total", ["Red", "White", "Black"]),
])
def test_sorting_orders_the_headings_and_the_colors_inside_them(page, column, ascending):
    Filament.objects.create(type="ABS", brand="Bambu Lab", color="Red", color_hex="#FF0000", remaining_percent=50)
    FilamentStock.objects.update(sealed_count=4)
    page.reload()
    header = page.locator("th", has_text=column)
    if header.get_attribute("aria-sort") != "ascending":
        header.get_by_role("button").click()
    assert names(page) == ascending
    header.get_by_role("button").click()
    assert header.get_attribute("aria-sort") == "descending"
    # Equal counts stay in alphabetical order
    assert names(page) == (["Black", "Red", "White"] if column == "Sealed" else ascending[::-1])

    order = page.locator("#stock-rows tr").evaluate_all(
        "rows => rows.map(row => row.dataset.stockGroup || row.dataset.name || 'spools')")
    white = order.index("White ABS")
    assert order[white + 1] == "spools"
    assert order.index("abs") < white
    assert ("pla basic" in order[order.index("abs"):white]) is False


def test_a_low_percentage_is_never_cut_off(page, live_server):
    Filament.objects.update(remaining_percent=3)
    page.goto(live_server.url + reverse("bambu_run:filament_list"))
    text = page.locator(".percent-text").first
    expect(text).to_have_text("3%")
    text_box, bar_box = text.bounding_box(), page.locator(".percent-bar").first.bounding_box()
    assert text_box["x"] >= bar_box["x"] + bar_box["width"]
    assert text.evaluate("element => element.scrollWidth <= element.clientWidth")
    page.set_viewport_size({"width": 1500, "height": 900})
    assert page.locator(".table-responsive").evaluate("box => box.scrollWidth <= box.clientWidth")


def test_the_usage_chart_keeps_time_to_scale(page, live_server):
    """Few points are sent, so the x axis has to place them by time and not one after another."""
    spool = Filament.objects.first()
    printer = Printer.objects.create(name="P", model="H2C")
    start = datetime(2026, 3, 1, tzinfo=timezone.utc)
    for day, percent in ((0, 90), (1, 80), (9, 70), (10, 70)):
        metric = PrinterMetrics.objects.create(device=printer, timestamp=start + timedelta(days=day))
        FilamentSnapshot.objects.create(printer_metric=metric, filament=spool, tray_id=0, remain_percent=percent)
    page.goto(live_server.url + reverse("bambu_run:filament_detail", args=[spool.pk]))
    page.locator("#filamentStartDate").fill("2026-03-01")
    page.locator("#filamentEndDate").fill("2026-03-31")
    page.locator("#refreshFilamentChart").click()
    expect(page.locator("#filamentDateRange")).to_have_text("(2026-03-01 to 2026-03-31)")
    x = page.evaluate("usageChart.update('none'), usageChart.getDatasetMeta(0).data.map(point => point.x)")
    assert len(x) == 4
    assert (x[2] - x[1]) / (x[1] - x[0]) == pytest.approx(8, rel=0.05)


def test_the_running_out_card_shows_only_those_products(page):
    Filament.objects.filter(pk=Filament.objects.last().pk).delete()
    Filament.objects.update(remaining_percent=5)
    page.reload()
    assert sorted(names(page)) == ["Black", "White"]
    card = page.locator("[data-stock-running-out]")
    expect(card).to_contain_text("1")
    card.click()
    expect(card).to_have_attribute("aria-pressed", "true")
    expect(row(page, "White")).to_be_visible()
    expect(row(page, "Black")).to_be_hidden()
    card.click()
    expect(row(page, "Black")).to_be_visible()
