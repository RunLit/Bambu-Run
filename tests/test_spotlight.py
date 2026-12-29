"""The Spotlight page: the numbers and words of its charts, which options fit together, and changing the page."""

from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from itertools import count

import pytest
from django.urls import reverse

from bambu_run.models import (
    BambuCloudTask, Filament, FilamentColor, FilamentStock, Printer, PrintJob, SpotlightChart,
)
from bambu_run.spotlight import DEFAULT_CHARTS, build_panel, build_panels, clean_options
from bambu_run.spotlight_data import FilamentData

NOW = datetime(2026, 12, 29, 12, 0, tzinfo=dt_timezone.utc)
MATTE_BLACK = ("GFA01", "PLA", "000000FF")
ABS_WHITE = ("GFB00", "ABS", "FFFFFFFF")
_task_ids = count(1)


@pytest.fixture(autouse=True)
def catalogue(db):
    FilamentColor.objects.all().delete()
    for type, sub_type, name, code in [
        ("PLA", "PLA Matte", "Charcoal", "000000"), ("PLA", "PLA Basic", "Black", "000000"),
        ("ABS", "ABS", "White", "FFFFFF"),
    ]:
        FilamentColor.objects.create(
            filament_type=type, filament_sub_type=sub_type, color_name=name, color_code=code, brand="Bambu Lab")


def add_print(days_ago=1, status=2, hours=2.0, took_hours=None, title="Benchy", serial="", hour=12, **grams):
    """Record a print. ``grams`` is e.g. ``matte=100, abs=20``."""
    start = (NOW - timedelta(days=days_ago)).replace(hour=hour)
    materials = {"matte": MATTE_BLACK, "abs": ABS_WHITE, "unknown": ("", "PETG", "123456FF")}
    used = [dict(zip(("filamentId", "filamentType", "targetColor"), materials[name]), weight=weight)
            for name, weight in (grams or {"matte": 100}).items()]
    return BambuCloudTask.objects.create(
        task_id=next(_task_ids), design_title=title, cloud_status=status, device_serial=serial,
        weight_grams=Decimal(str(sum(part["weight"] for part in used))), cost_time_seconds=int(hours * 3600),
        ams_detail_mapping=used, cloud_start_time=start,
        cloud_end_time=start + timedelta(hours=hours if took_hours is None else took_hours))


def add_spool(sub_type="PLA Matte", color="Charcoal", hex="#000000", percent=50, type="PLA", **fields):
    return Filament.objects.create(
        type=type, sub_type=sub_type, brand="Bambu Lab", color=color, color_hex=hex, remaining_percent=percent,
        initial_weight_grams=1000, **fields)


def panel(**options):
    options = clean_options(options)
    return build_panel(options, FilamentData([options], NOW))


def values(panel, series=0):
    chart = panel["chart"]
    return dict(zip([label["name"] for label in chart["labels"]], chart["series"][series]["values"]))


def words(panel):
    return "".join(panel["title"])


# ---------- what is counted ----------

def test_adds_up_the_grams_of_every_color():
    add_print(matte=100, abs=20)
    add_print(matte=50)

    result = panel(measure="used", group_by="product", chart="bars", period="30d")

    assert values(result) == {"Charcoal PLA Matte": 150, "White ABS": 20}
    assert result["hero"]["value"] == 170
    assert result["hero"]["unit"] == "g"


def test_shows_bars_in_the_color_of_the_filament():
    add_print(abs=20)

    label = panel(measure="used", group_by="color", chart="bars", period="30d")["chart"]["labels"][0]

    assert (label["name"], label["hex"]) == ("White", "#FFFFFF")


def test_a_color_that_is_not_in_the_catalogue_goes_by_its_code():
    add_print(unknown=30)

    assert values(panel(measure="used", group_by="color", chart="bars", period="30d")) == {"#123456": 30}


def test_a_generic_filament_gets_the_name_of_the_matching_spool():
    add_spool(type="PETG", sub_type="Rapid PETG", color="Sea Blue", hex="#123456")
    add_print(unknown=30)

    assert values(panel(measure="used", group_by="product", chart="bars", period="30d")) == {"Sea Blue Rapid PETG": 30}


def test_a_failed_print_only_counts_for_the_part_that_was_printed():
    add_print(status=3, hours=4, took_hours=1, matte=100)

    assert panel(measure="used", period="30d")["hero"]["value"] == 25
    assert panel(measure="hours", period="30d")["hero"]["value"] == 1


def test_a_finished_print_counts_in_full_although_the_cloud_never_saw_it_end():
    add_print(status=4, hours=4, took_hours=0, matte=100)

    assert panel(measure="used", period="30d")["hero"]["value"] == 100


def test_grams_of_a_print_without_a_list_of_colors_are_not_lost():
    task = add_print(matte=80)
    BambuCloudTask.objects.filter(pk=task.pk).update(ams_detail_mapping=[])

    assert values(panel(measure="used", group_by="type", chart="bars", period="30d")) == {"Unknown": 80}


def test_uses_the_recorded_jobs_when_there_is_nothing_from_the_cloud():
    printer = Printer.objects.create(name="Garage")
    PrintJob.objects.create(device=printer, project_name="Hook", start_time=NOW - timedelta(days=2),
                            end_time=NOW - timedelta(days=2, hours=-3), duration_minutes=180, final_status="FAILED")

    assert values(panel(measure="hours", group_by="printer", chart="bars", period="30d")) == {"Garage": 3}
    assert panel(measure="fail_rate", period="30d")["hero"]["value"] == 100


def test_names_the_printer():
    Printer.objects.create(name="Garage", serial_number="SN1")
    add_print(serial="SN1")
    add_print(serial="SN2")

    assert values(panel(measure="prints", group_by="printer", chart="bars", period="30d")) == {"Garage": 1, "SN2": 1}


def test_only_one_type():
    add_print(matte=100, abs=20)
    add_print(abs=5)

    assert panel(measure="used", period="30d", only="PLA")["hero"]["value"] == 100
    assert panel(measure="prints", period="30d", only="PLA")["hero"]["value"] == 1


# ---------- periods ----------

def test_leaves_out_what_is_older_than_the_period():
    add_print(days_ago=1)
    add_print(days_ago=40)

    assert panel(measure="prints", period="30d")["hero"]["value"] == 1
    assert panel(measure="prints", period="90d")["hero"]["value"] == 2


def test_a_year_has_twelve_months_also_the_empty_ones():
    add_print(days_ago=45, matte=100)

    chart = panel(measure="used", group_by="month", chart="columns", period="12m")["chart"]

    assert [label["name"] for label in chart["labels"]] == [
        "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    assert chart["series"][0]["values"] == [0] * 10 + [100, 0]
    assert chart["best"] == 10


def test_compares_with_the_period_before_only_if_it_was_recorded():
    add_print(days_ago=5, matte=150)
    add_print(days_ago=40, matte=100)
    assert not any("before" in pill for pill in panel(measure="used", period="30d")["pills"])

    add_print(days_ago=200, matte=1)
    assert ["↑ 50%", "vs the 30 days before"] in panel(measure="used", period="30d")["pills"]


def test_days_follow_the_time_zone_of_the_settings(settings):
    settings.BAMBU_RUN_TIMEZONE = "Australia/Melbourne"
    add_print(hour=20)  # 7 am the next day in Melbourne

    chart = panel(measure="prints", group_by="hour", chart="columns", period="30d")["chart"]

    assert chart["labels"][chart["best"]]["name"] == "7 am"


# ---------- how long filament lasts ----------

def test_weeks_left_at_the_pace_of_the_period():
    add_print(days_ago=100, matte=1)  # so that the 90 days are complete
    add_print(days_ago=10, matte=900)
    add_spool(percent=50)

    result = panel(measure="weeks_left", group_by="product", period="90d")

    assert values(result)["Charcoal PLA Matte"] == pytest.approx(500 / (900 / (90 / 7)), rel=0.02)


def test_filament_that_is_used_up_comes_first_with_nothing_left():
    add_print(days_ago=10, matte=500, abs=10)
    add_spool(percent=0)
    add_spool(type="ABS", sub_type="ABS", color="White", hex="#FFFFFF", percent=100)

    result = panel(measure="weeks_left", group_by="product", period="90d")

    assert [label["name"] for label in result["chart"]["labels"]] == ["Charcoal PLA Matte", "White ABS"]
    assert result["chart"]["series"][0]["texts"][0] == "out"
    assert result["hero"]["value"] == 1
    assert words(result) == "What should you buy next?"


def test_filament_that_never_had_a_spool_is_not_said_to_be_out():
    add_print(days_ago=10, matte=500)

    assert panel(measure="weeks_left", group_by="product", period="90d")["chart"]["labels"] == []


def test_a_sealed_box_counts_for_the_weeks_left():
    add_print(days_ago=10, matte=500)
    FilamentStock.objects.create(filament_color=FilamentColor.objects.get(color_name="Charcoal"), sealed_count=2)

    result = panel(measure="weeks_left", group_by="product", period="90d")

    assert result["hero"]["value"] == 0
    assert result["chart"]["series"][0]["values"][0] > 4


def test_filament_with_an_unknown_amount_is_not_said_to_run_out():
    add_print(days_ago=10, matte=500)
    add_spool(percent=-1)  # no RFID tag, so the printer can't tell

    assert panel(measure="weeks_left", group_by="product", period="90d")["chart"]["labels"] == []


# ---------- what you own ----------

def test_filament_left_and_what_you_own():
    add_spool(percent=50)
    add_spool(percent=0)
    FilamentStock.objects.create(filament_color=FilamentColor.objects.get(color_name="White"), sealed_count=2)

    assert panel(measure="left", group_by="sub_type")["hero"]["value"] == 500
    owned = panel(measure="owned", group_by="sub_type", split_by="state", chart="bars")
    assert values(owned) == {"ABS": 2, "PLA Matte": 0}
    assert [series["name"] for series in owned["chart"]["series"]] == ["Sealed", "Opened"]


# ---------- words ----------

@pytest.mark.parametrize("options, title", [
    ({"measure": "used", "group_by": "month", "period": "12m"}, "December was your biggest month."),
    ({"measure": "used", "group_by": "type", "period": "30d"}, "Mostly PLA."),
    ({"measure": "used", "group_by": "color", "period": "30d"}, "Charcoal is your color."),
    ({"measure": "prints", "group_by": "hour", "period": "30d"}, "12 pm is your favorite hour."),
    ({"measure": "fail_rate", "group_by": "month", "period": "12m"}, "About 1 in 4 prints fails."),
])
def test_the_heading_says_what_the_chart_shows(options, title):
    for _ in range(3):
        add_print(matte=100)
    add_print(status=3, abs=10)

    assert words(panel(**options)) == title


def test_nothing_recorded_yet():
    for defaults in DEFAULT_CHARTS:
        result = panel(**defaults)
        assert result["is_empty"]
        assert words(result)


def test_the_long_tail_becomes_other():
    for number in range(12):
        add_print(title=f"Project {number:02}", matte=100 - number)

    result = values(panel(measure="used", group_by="project", chart="bars", period="30d"))

    assert len(result) == 9
    assert result["Other"] == 92 + 91 + 90 + 89


def test_split_in_one_chart():
    add_print(days_ago=1, matte=100, abs=20)

    chart = panel(measure="used", group_by="month", split_by="type", chart="columns", period="12m")["chart"]

    assert {series["name"]: series["values"][-1] for series in chart["series"]} == {"PLA": 100, "ABS": 20}


def test_two_measures_share_the_same_months():
    add_print(matte=100)

    result = panel(measure="used", group_by="month", also="hours", chart="columns", period="12m")

    assert result["also"]["series"][0]["values"][-1] == 2
    assert result["also"]["labels"] == result["chart"]["labels"]


# ---------- options that fit together ----------

@pytest.mark.parametrize("wish, wanted", [
    ({}, {"measure": "used", "group_by": "month", "chart": "columns", "period": "12m"}),
    ({"measure": "left", "group_by": "month"}, {"group_by": "type", "period": "", "chart": "bars"}),
    ({"measure": "used", "group_by": "day", "period": "12m"}, {"period": "30d"}),
    ({"measure": "prints", "group_by": "hour", "chart": "heatmap"}, {"split_by": "weekday"}),
    ({"measure": "used", "group_by": "type", "chart": "ring", "split_by": "printer"}, {"split_by": ""}),
    ({"measure": "fail_rate", "group_by": "month", "chart": "area"}, {"chart": "columns"}),
    ({"measure": "used", "split_by": "type", "also": "hours"}, {"split_by": "type", "also": ""}),
    ({"measure": "<script>", "chart": "pie"}, {"measure": "used", "chart": "columns"}),
])
def test_replaces_what_does_not_fit(wish, wanted):
    options = clean_options(wish)

    assert {name: options[name] for name in wanted} == wanted


def test_every_possible_chart_can_be_drawn():
    """Walk through every combination the dialog offers, with data for all of them."""
    from bambu_run.spotlight import get_choices
    add_print(days_ago=1, matte=100, abs=20)
    add_print(days_ago=3, status=3, unknown=10)
    add_spool()
    drawn = 0
    for measure in get_choices({})["measure"]:
        for group_by in get_choices({"measure": measure})["group_by"]:
            for chart in get_choices({"measure": measure, "group_by": group_by})["chart"]:
                wish = {"measure": measure, "group_by": group_by, "chart": chart}
                choices = get_choices(wish)
                for extra in [{"split_by": s} for s in choices["split_by"]] + [{"also": a} for a in choices["also"]]:
                    options = clean_options({**wish, **extra})
                    assert {name: options[name] for name in wish} == wish
                    result = build_panel(options, FilamentData([options], NOW))
                    size = len(result["chart"]["labels"])
                    assert size and all(len(s["values"]) == size for s in result["chart"]["series"])
                    drawn += 1
    assert drawn > 100


# ---------- the page ----------

@pytest.fixture
def user_client(client, django_user_model):
    client.force_login(django_user_model.objects.create_user(username="tester", password="pw"))
    return client


def url(name, *args):
    return reverse(f"bambu_run:{name}", args=args)


def test_starts_with_the_demo_charts(user_client):
    assert [chart.options for chart in SpotlightChart.objects.all()] == DEFAULT_CHARTS

    html = user_client.get(url("spotlight")).content.decode()

    assert html.count("data-spot=") == len(DEFAULT_CHARTS)


def test_add_a_chart_and_edit_it(user_client):
    user_client.post(url("spotlight_add"), {"title": "  My  PLA ", "measure": "used", "group_by": "type"})
    chart = SpotlightChart.objects.last()
    assert (chart.title, chart.options["group_by"], chart.options["chart"]) == ("My PLA", "type", "bars")

    response = user_client.post(url("spotlight_edit", chart.pk), {"measure": "prints", "group_by": "month"})

    chart.refresh_from_db()
    assert (chart.title, chart.options["measure"]) == ("", "prints")
    assert response.url.endswith(f"#spot-{chart.pk}")


def test_a_title_of_your_own_replaces_the_heading():
    chart = SpotlightChart.objects.create(title="Too much plastic", options=clean_options({}))

    assert list(build_panels([chart], NOW)[0]["title"]) == ["Too much ", "plastic", ""]


def test_a_too_long_title_is_refused(user_client):
    response = user_client.post(url("spotlight_add"), {"title": "x" * 200})

    assert response.status_code == 400
    assert SpotlightChart.objects.count() == len(DEFAULT_CHARTS)


def test_move_and_remove(user_client):
    first, second, *_ = SpotlightChart.objects.all()

    user_client.post(url("spotlight_move", first.pk), {"to": "down"})
    assert list(SpotlightChart.objects.all()[:2]) == [second, first]
    user_client.post(url("spotlight_move", second.pk), {"to": "up"})  # already on top
    assert SpotlightChart.objects.first() == second

    user_client.post(url("spotlight_remove", second.pk))
    assert SpotlightChart.objects.first() == first


def test_all_charts_can_be_removed(user_client):
    SpotlightChart.objects.all().delete()

    response = user_client.get(url("spotlight"))

    assert response.status_code == 200
    assert "Add Chart" in response.content.decode()


def test_preview_tells_what_can_be_chosen(user_client):
    data = user_client.get(url("spotlight_preview"), {"measure": "left"}).json()

    assert data["options"]["group_by"] == "type"
    assert "month" not in data["choices"]["group_by"]
    assert data["panel"]["is_empty"]


@pytest.mark.parametrize("name, method", [
    ("spotlight", "get"), ("spotlight_preview", "get"), ("spotlight_add", "post"), ("spotlight_edit", "post"),
    ("spotlight_move", "post"), ("spotlight_remove", "post"),
])
def test_needs_a_login(client, name, method):
    args = [SpotlightChart.objects.first().pk] if name.split("_")[-1] in ("edit", "move", "remove") else []

    assert getattr(client, method)(url(name, *args)).status_code == 302
    assert SpotlightChart.objects.count() == len(DEFAULT_CHARTS)


def test_read_only_users_get_no_controls(user_client, monkeypatch):
    from bambu_run.views import SpotlightView
    monkeypatch.setattr(SpotlightView, "can_edit_spotlight", lambda self: False)

    html = user_client.get(url("spotlight")).content.decode()

    assert "Add Chart" not in html
    assert "/remove/" not in html


def test_does_not_look_at_the_big_tables(user_client, django_assert_max_num_queries):
    for _ in range(30):
        add_print()
    with django_assert_max_num_queries(20) as queries:
        user_client.get(url("spotlight"))
    assert not any("metrics" in query["sql"] or "snapshot" in query["sql"] for query in queries)
    assert not any("raw_data" in query["sql"] for query in queries)
