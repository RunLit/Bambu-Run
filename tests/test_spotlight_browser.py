"""
The Spotlight page and the sidebar in a real browser: drawing, making and removing charts, and folding the menu.

Skipped when Playwright is not installed, see ``test_stock_page_browser.py``.
"""
import os
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from bambu_run.models import BambuCloudTask, SpotlightChart

sync_api = pytest.importorskip("playwright.sync_api")
expect = sync_api.expect

os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"  # Playwright runs an event loop in this thread
TIMEOUT_MS = 10_000
CANVAS_CHARTS = ["columns", "line", "area"]
EVIL_NAME = "<img src=x onerror=alert(1)>"


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.environ.get("BROWSER_CHANNEL"))
        yield browser
        browser.close()


@pytest.fixture
def page(browser, live_server, client, django_user_model):
    """The Spotlight page with two prints, and only the chart of the filament used per month."""
    for number, (type, color) in enumerate([("PLA", "FF6A13FF"), ("ABS", "000000FF")], 1):
        BambuCloudTask.objects.create(
            task_id=number, design_title=EVIL_NAME, cloud_status=2, weight_grams=100 * number, cost_time_seconds=3600,
            cloud_start_time=timezone.now() - timedelta(hours=1), cloud_end_time=timezone.now(),
            ams_detail_mapping=[{"filamentId": "", "filamentType": type, "targetColor": color, "weight": 100 * number}])
    SpotlightChart.objects.all().delete()
    SpotlightChart.objects.create(options={"measure": "used", "group_by": "month"})

    client.force_login(django_user_model.objects.create_user(username="tester", password="pw"))
    context = browser.new_context(viewport={"width": 1400, "height": 900})
    context.add_cookies([{"name": "sessionid", "value": client.cookies["sessionid"].value, "url": live_server.url}])
    page = context.new_page()
    page.set_default_timeout(TIMEOUT_MS)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(live_server.url + reverse("bambu_run:spotlight"))
    yield page
    context.close()
    assert errors == []


def choose(page, **options):
    """Pick options in the dialog, waiting for the preview after each one."""
    for name, value in options.items():
        with page.expect_response(lambda response: "/preview/" in response.url):
            page.select_option(f"#spot-form [name={name}]", value)
        expect(page.locator("#spot-preview.spot-waiting")).to_have_count(0)


def open_dialog(page):
    page.get_by_role("button", name="Add Chart").click()
    expect(page.locator("#spot-save")).to_be_enabled()


def test_draws_the_chart_with_its_words(page):
    chart = page.locator("[data-spot]")

    expect(chart.locator("h2")).to_contain_text("was your biggest month.")
    expect(chart.locator(".spot-number")).to_have_text("300")
    expect(chart.locator("canvas")).to_be_visible()


def test_make_a_chart_and_find_it_on_the_page(page):
    open_dialog(page)
    choose(page, group_by="type", chart="ring")
    expect(page.locator("#spot-preview h2")).to_have_text("Mostly ABS.")
    page.fill("#spot-form [name=title]", "My plastic")
    expect(page.locator("#spot-preview h2")).to_have_text("My plastic")
    page.get_by_role("button", name="Add to page").click()

    added = page.locator("[data-spot]").nth(1)
    expect(added.locator("h2")).to_have_text("My plastic")
    added.scroll_into_view_if_needed()
    expect(added.locator(".spot-ring li")).to_have_count(2)


def test_edit_starts_from_the_chart_as_it_is(page):
    page.get_by_role("button", name="Edit chart").click()
    expect(page.locator("#spot-form [name=group_by]")).to_have_value("month")
    choose(page, measure="prints")
    page.get_by_role("button", name="Save").click()

    expect(page.locator("[data-spot] .spot-number")).to_have_text("2")


@pytest.mark.parametrize("group_by", ["month", "hour", "project"])
def test_every_chart_type_draws_something(page, group_by):
    open_dialog(page)
    choose(page, group_by=group_by)
    for chart in page.locator("#spot-form [name=chart] option").evaluate_all("all => all.map(one => one.value)"):
        choose(page, chart=chart)
        drawing = page.locator("#spot-preview .spot-chart")
        shape = "canvas" if chart in CANVAS_CHARTS else {
            "bars": ".spot-fill", "ring": ".spot-slice", "podium": ".spot-place", "heatmap": ".spot-cell"}[chart]
        expect(drawing.locator(shape).first).to_be_attached()
    assert page.locator("#spot-preview img").count() == 0  # the name of a print is text, never markup


def test_two_measures_get_a_chart_each(page):
    open_dialog(page)
    choose(page, also="hours")

    expect(page.locator("#spot-preview canvas")).to_have_count(2)


def test_removing_asks_first(page):
    page.get_by_role("button", name="Remove chart").click()
    page.get_by_role("button", name="Cancel").click()
    expect(page.locator("[data-spot]")).to_have_count(1)

    page.get_by_role("button", name="Remove chart").click()
    page.get_by_role("button", name="Yes, remove").click()

    expect(page.get_by_text("No charts here.")).to_be_visible()


def test_the_menu_folds_and_stays_folded(page):
    pages = page.locator("#filament-nav-pages")
    expect(pages.get_by_role("link")).to_have_text([" Spools", " Stock", " Spotlight"])

    page.locator(".filament-nav-fold").click()
    page.reload()
    expect(pages).to_be_hidden()

    page.locator(".filament-nav-fold").click()
    pages.get_by_role("link", name="Stock").click()
    expect(page).to_have_url(page.url.split("/filaments/")[0] + reverse("bambu_run:stock_list"))


def test_fits_on_a_phone(page):
    page.set_viewport_size({"width": 390, "height": 800})
    page.reload()
    expect(page.locator("[data-spot] canvas")).to_be_attached()

    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
