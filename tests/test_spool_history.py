"""The usage chart of a spool: only the readings where the percentage changed, however long the period."""
from datetime import datetime, timedelta, timezone as dt_timezone
from typing import Dict, List, Optional

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from bambu_run import views
from bambu_run.models import Filament, FilamentSnapshot, Printer, PrinterMetrics

pytestmark = pytest.mark.django_db
START = datetime(2026, 3, 1, tzinfo=dt_timezone.utc)
FULL_RANGE = {"start_date": "2026-03-01", "end_date": "2026-03-31"}


@pytest.fixture(autouse=True)
def logged_in(client, django_user_model) -> None:
    client.force_login(django_user_model.objects.create_user(username="tester", password="pw"))


@pytest.fixture
def spool() -> Filament:
    return Filament.objects.create(type="PLA", brand="Bambu Lab", color="Black", tray_uuid="A1", remaining_percent=50)


def record(spool: Filament, percents: List[Optional[int]], start: datetime = START) -> None:
    """Store one reading a minute."""
    printer, _ = Printer.objects.get_or_create(name="P", model="H2C")
    metrics = PrinterMetrics.objects.bulk_create(
        PrinterMetrics(device=printer, timestamp=start + timedelta(minutes=i)) for i in range(len(percents)))
    FilamentSnapshot.objects.bulk_create(
        FilamentSnapshot(printer_metric=metric, filament=spool, tray_id=0, remain_percent=percent)
        for metric, percent in zip(metrics, percents))


def history(client, spool: Filament, params: Optional[Dict[str, str]] = None) -> dict:
    response = client.get(reverse("bambu_run:filament_usage_api", args=[spool.pk]), params or {})
    assert response.status_code == 200
    return response.json()


def test_only_changes_and_the_last_reading_are_sent(client, spool):
    record(spool, [80] * 50 + [79] * 30 + [78] * 20)
    data = history(client, spool, FULL_RANGE)
    assert data["remaining"] == [80, 79, 78, 78]
    assert data["timestamps"] == ["2026-03-01 00:00", "2026-03-01 00:50", "2026-03-01 01:20", "2026-03-01 01:39"]


def test_a_refilled_spool_shows_the_jump_back_up(client, spool):
    record(spool, [5, 5, 100, 100, 5])
    assert history(client, spool, FULL_RANGE)["remaining"] == [5, 100, 5]


def test_readings_outside_the_range_or_of_other_spools_are_left_out(client, spool):
    other = Filament.objects.create(type="PLA", brand="Bambu Lab", color="Red", remaining_percent=9)
    record(spool, [90, 90])
    record(other, [9, 9], START + timedelta(days=1))
    record(spool, [70, 60], START + timedelta(days=2))
    params = {"start_date": "2026-03-02", "end_date": "2026-03-03", "end_time": "00:00"}
    assert history(client, spool, params)["remaining"] == [70]


def test_missing_readings_are_skipped_and_below_empty_is_zero(client, spool):
    record(spool, [2, None, 1, 0, -1, -4])
    assert history(client, spool, FULL_RANGE)["remaining"] == [2, 1, 0, 0, 0]


def test_without_dates_it_shows_the_last_day(client, spool):
    record(spool, [90, 80])
    record(spool, [70, 60], timezone.now() - timedelta(hours=1))
    data = history(client, spool)
    assert (data["remaining"], data["fallback_used"]) == ([70, 60], False)


def test_without_recent_readings_it_shows_the_last_day_that_has_some(client, spool):
    record(spool, [90])
    record(spool, [70, 60], START + timedelta(days=5))
    data = history(client, spool)
    assert (data["remaining"], data["fallback_used"]) == ([70, 60], True)


def test_a_spool_without_readings_has_an_empty_chart(client, spool):
    assert history(client, spool) == {"timestamps": [], "remaining": [], "fallback_used": False}
    assert history(client, spool, FULL_RANGE)["remaining"] == []


def test_the_number_of_points_has_a_limit(client, spool, monkeypatch):
    monkeypatch.setattr(views, "_MAX_CHART_POINTS", 50)
    record(spool, [20, 0] * 200)  # two spools mistaken for each other
    assert len(history(client, spool, FULL_RANGE)["remaining"]) <= 52


def test_a_longer_period_takes_no_more_queries_and_never_loads_whole_records(client, spool):
    def queries() -> List[str]:
        with CaptureQueriesContext(connection) as captured:
            history(client, spool, FULL_RANGE)
        return [query["sql"] for query in captured]

    record(spool, [80, 79])
    few = queries()
    record(spool, [78] * 300 + [77] * 300, START + timedelta(days=1))
    many = queries()
    assert len(few) == len(many)
    assert not any("nozzle_temp" in sql for sql in many)


@pytest.mark.parametrize("tray_uuid,percent,shown", [("A1", 40, 40), ("A1", 0, 0), ("A1", -6, 0), (None, -1, None)])
def test_percent_left(tray_uuid, percent, shown):
    """Below zero means used up, unless there is no RFID tag to read it from."""
    assert Filament(tray_uuid=tray_uuid, remaining_percent=percent).percent_left == shown


def test_the_pages_never_show_a_negative_percentage(client, spool):
    Filament.objects.filter(pk=spool.pk).update(remaining_percent=-6)
    for url in (reverse("bambu_run:filament_list"), reverse("bambu_run:filament_detail", args=[spool.pk])):
        html = client.get(url).content.decode()
        assert "-6%" not in html
        assert '<span class="percent-text">0%</span>' in html


def test_a_spool_used_past_empty_is_not_an_opened_spool_in_stock(client, spool):
    Filament.objects.filter(pk=spool.pk).update(remaining_percent=-6)
    unknown = Filament.objects.create(type="PLA", brand="Other", color="Pink", remaining_percent=-1)
    products = client.get(reverse("bambu_run:stock_list")).context["products"]
    assert [spool.pk for product in products for spool in product.spools] == [unknown.pk]
