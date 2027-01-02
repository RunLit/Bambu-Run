"""The AI tools: what they can read, that nothing else gets out, and what they add."""
import json
from datetime import datetime, timedelta, timezone as fixed_timezone

import pytest
from django.apps import apps
from django.test import override_settings
from django.utils import timezone

from bambu_run import spotlight
from bambu_run.ai import ToolError
from bambu_run.ai.query import TABLES, run_query
from bambu_run.ai.registry import UNEXPECTED, check_tools, get_tools
from bambu_run.models import (
    BambuCloudTask, Filament, FilamentColor, FilamentSnapshot, FilamentStock, FilamentType, Hotend, Printer,
    PrinterMetrics, PrintJob, SpotlightChart,
)
from bambu_run.spotlight_data import FilamentData

SECRET = "SECRET-VALUE"
UTC = fixed_timezone.utc
#: Fields that no AI may read, or that it has no use for. A new field goes here, or in ``bambu_run.ai.query``.
HIDDEN = {
    "Printer": {"category", "serial_number", "ip_address", "last_updated"},
    "PrinterMetrics": {
        "device", "print_type", "print_line_number", "ipcam_record", "stg_cur", "sdcard", "gcode_file_prepare_percent",
        "lifecycle", "ams_unit_count", "ams_status", "ams_rfid_status", "ams_humidity", "ams_version",
        "tray_is_bbl_bits", "tray_read_done_bits", "filaments", "ams_units", "lights_report", "vortek_raw",
        "nozzle_info"},
    "FilamentType": {"updated_at"},
    "FilamentColor": {"filament_type_fk", "updated_at"},
    "Filament": {"tray_uuid", "tag_uid", "filament_type", "remaining_percent", "remaining_weight_grams", "updated_at"},
    "FilamentStock": {"filament_color", "created_at"},
    "StockChange": {"stock"},
    "SpotlightChart": {"created_at", "updated_at"},
    "FilamentSnapshot": {
        "id", "printer_metric", "slot_name", "k_value", "tag_uid", "tray_uuid", "state", "auto_matched",
        "match_method"},
    "BambuCloudTask": {
        "task_id", "design_id", "model_id", "profile_id", "device_serial", "cover_url", "ams_detail_mapping",
        "raw_data", "synced_at"},
    "PrintJob": {
        "device", "cloud_task", "cloud_task_id_raw", "start_metric", "end_metric", "created_at", "updated_at"},
    "FilamentUsage": {"id"},
    "Hotend": {"printer", "serial_number", "raw_id", "last_filament_profile_id"},
    "HotendSnapshot": {"id", "printer_metric", "raw_id", "stat"},
}


@pytest.fixture
def printer(db):
    return Printer.objects.create(name="Left", model="P1S", serial_number=SECRET, ip_address="10.9.8.7")


@pytest.fixture
def filament(db):
    material = FilamentType.objects.create(type="PLA", sub_type="PLA Basic", brand="Polymaker")
    FilamentType.objects.create(type="ABS", brand="Polymaker")
    FilamentColor.objects.create(
        color_name="Black", color_code="000000", filament_type_fk=material, filament_type="PLA",
        filament_sub_type="PLA Basic", brand="Polymaker")


def run(name, **arguments):
    result = get_tools(can_add=True)[f"bambu_{name}"].run(arguments)
    assert not result.is_error, result.text
    return json.loads(result.text)


def query(table, **arguments):
    """Return the rows of query_data, each with the names of its columns."""
    answer = run("query_data", table=table, **arguments)
    return [dict(zip(answer["columns"], row)) for row in answer["rows"]]


def refuse(name, **arguments):
    result = get_tools(can_add=True)[f"bambu_{name}"].run(arguments)
    assert result.is_error, result.text
    return result.text


# ---------- what can be read ----------

def test_every_field_is_either_allowed_or_hidden():
    allowed = {}
    for table in TABLES.values():
        sources = {source for source in table.fields.values() if isinstance(source, str)}
        allowed.setdefault(table.model.__name__, set()).update(sources)
    for model in apps.get_app_config("bambu_run").get_models():
        if model.__name__ in ("AISettings", "AccessKey", "AIService", "Chat", "ChatMessage"):
            continue
        shown, hidden = allowed[model.__name__], HIDDEN[model.__name__]
        for field in model._meta.fields:
            is_shown = field.name in shown or field.attname in shown
            assert is_shown != (field.name in hidden), f"{model.__name__}.{field.name}"


def test_no_table_leads_to_a_hidden_field():
    for name, table in TABLES.items():
        for source in table.fields.values():
            if not isinstance(source, str):
                continue
            model, parts = table.model, source.split("__")
            for part in parts:
                field = model._meta.get_field(part)
                model = field.related_model or model
            if field.attname != parts[-1]:
                assert field.name not in HIDDEN[field.model.__name__], f"{name}: {source}"


@pytest.mark.parametrize("arguments", [
    {"fields": ["serial_number"]},
    {"filters": {"serial_number": SECRET}},
    {"filters": {"serial_number__contains": "S"}},
    {"filters": {"name__regex": "."}},
    {"filters": {"name__serial_number": SECRET}},
    {"filters": {"printer_metrics__id": 1}},
    {"group_by": ["ip_address"], "totals": {"n": "count"}},
    {"totals": {"n": "max:serial_number"}},
    {"totals": {"n": "count:printer_metrics"}},
    {"fields": ["name"], "order_by": ["serial_number"]},
    {"fields": ["name"], "order_by": ["field_name__serial_number"]},
    {"fields": ["field_name"]},
])
def test_hidden_fields_are_refused_in_every_argument(printer, arguments):
    assert SECRET not in refuse("query_data", table="printers", **arguments)


def test_other_devices_never_show(printer):
    other = Printer.all_objects.create(name="Router", model="X", category="network")
    PrinterMetrics.objects.create(device=other, gcode_state="IDLE")
    assert [row["name"] for row in query("printers")] == ["Left"]
    assert query("readings") == []
    assert query("readings", totals={"n": "count"}) == [{"n": 0}]


def test_every_table_can_be_read_in_full(printer, filament):
    PrinterMetrics.objects.create(device=printer, ams_units=[{"chip_id": SECRET}], nozzle_info=[{"sn": SECRET}])
    Hotend.objects.create(printer=printer, serial_number=SECRET, raw_id=1)
    Filament.objects.create(type="PLA", brand="Polymaker", color="Black", tray_uuid=SECRET, tag_uid=SECRET)
    BambuCloudTask.objects.create(
        task_id=1, device_serial=SECRET, cover_url=f"https://example.com/{SECRET}", raw_data={"a": SECRET})
    described = run("describe_data")["tables"]
    for name in TABLES:
        answer = run("query_data", table=name)
        assert SECRET not in json.dumps(answer)
        assert answer["columns"] == described[name]["fields"]
        assert all(len(row) == len(answer["columns"]) for row in answer["rows"])


# ---------- queries ----------

def test_filters_groups_and_totals(printer):
    now = timezone.now()
    for name, status, days in (("a", "FINISH", 1), ("b", "FINISH", 2), ("c", "FAILED", 3), ("d", None, 0)):
        PrintJob.objects.create(
            device=printer, project_name=name, final_status=status, start_time=now - timedelta(days=days),
            duration_minutes=10)
    by_status = query(
        "print_jobs", group_by=["status"], totals={"jobs": "count", "time": "sum:minutes"}, order_by=["-jobs"])
    assert by_status[0] == {"status": "FINISH", "jobs": 2, "time": 20}

    def names(**filters):
        return [row["name"] for row in query("print_jobs", fields=["name"], filters=filters)]

    assert names(status="finish") == ["a", "b"]
    assert names(status__not="FINISH") == ["d", "c"]
    assert names(status=None) == ["d"]
    assert names(status__in=["failed", "finish"]) == ["a", "b", "c"]
    assert names(name__contains="A") == ["a"]
    assert names(started_at__gte=(now - timedelta(days=1.5)).isoformat()) == ["d", "a"]
    first = run("query_data", table="print_jobs", fields=["name"], limit=2)
    assert first["has_more"] and len(first["rows"]) == 2


@override_settings(BAMBU_RUN_TIMEZONE="Australia/Sydney")
def test_days_and_times_are_in_the_time_zone_of_the_settings(printer):
    late_utc = timezone.datetime(2026, 1, 1, 20, tzinfo=timezone.timezone.utc)  # already the 2nd in Sydney
    PrintJob.objects.create(device=printer, project_name="a", start_time=late_utc)
    rows = query("print_jobs", group_by=["started_at:day"], totals={"n": "count"})
    assert rows == [{"started_at:day": "2026-01-02T00:00+11:00", "n": 1}]
    assert query("print_jobs", filters={"started_at__gte": "2026-01-02"})
    assert not query("print_jobs", filters={"started_at__gte": "2026-01-03"})


def test_two_readings_in_one_minute_can_be_told_apart(printer):
    for second in (4, 34):
        PrinterMetrics.objects.create(
            device=printer, nozzle_temp=200 + second, timestamp=datetime(2026, 1, 1, 10, 0, second, tzinfo=UTC))
    rows = query("readings", fields=["at", "nozzle_temp"], order_by=["at"])
    assert [row["at"] for row in rows] == ["2026-01-01T10:00:04+00:00", "2026-01-01T10:00:34+00:00"]
    later = query("readings", fields=["nozzle_temp"], filters={"at__gt": rows[0]["at"]})
    assert later == [{"nozzle_temp": 234}]


@pytest.mark.parametrize("step, expected", [
    ("minute", [("10:04", 10, 1), ("10:05", 25, 2), ("10:29", 61, 1), ("10:30", 80, 1)]),
    ("5min", [("10:00", 10, 1), ("10:05", 25, 2), ("10:25", 61, 1), ("10:30", 80, 1)]),
    ("15min", [("10:00", 20, 3), ("10:15", 61, 1), ("10:30", 80, 1)]),
    ("30min", [("10:00", 30.25, 4), ("10:30", 80, 1)]),
    ("hour", [("10:00", 40.2, 5)]),
])
@override_settings(BAMBU_RUN_TIMEZONE="Australia/Sydney")
def test_readings_in_steps_of_minutes(printer, step, expected):
    for minute, second, temp in ((4, 59, 10), (5, 0, 20), (5, 30, 30), (29, 59, 61), (30, 0, 80)):
        PrinterMetrics.objects.create(
            device=printer, bed_temp=temp, timestamp=datetime(2025, 12, 31, 23, minute, second, tzinfo=UTC))
    rows = query("readings", group_by=[f"at:{step}"], totals={"bed": "avg:bed_temp", "n": "count"},
                 order_by=[f"at:{step}"])
    assert [tuple(row.values()) for row in rows] == [
        (f"2026-01-01T{time}+11:00", bed, count) for time, bed, count in expected]


def test_averages_are_rounded(printer):
    for temp in (20, 20, 25):
        PrinterMetrics.objects.create(device=printer, bed_temp=temp)
    assert query("readings", totals={"bed": "avg:bed_temp", "none": "avg:chamber_temp"}) == [
        {"bed": 21.67, "none": None}]


@pytest.mark.parametrize("arguments, words", [
    ({"table": "spool"}, "spools"),
    ({"table": "spools", "fields": ["colour"]}, "color"),
    ({"table": "spools", "filters": {"id": "x"}}, "doesn't fit"),
    ({"table": "spools", "filters": {"added_at__gte": "soon"}}, "2026-12-31"),
    ({"table": "spools", "group_by": ["type"]}, "totals"),
    ({"table": "spools", "totals": {"a": "avg:type"}}, "number"),
    ({"table": "spools", "totals": {"a": "avg"}}, "needs a field"),
    ({"table": "spools", "group_by": ["type:5min"], "totals": {"a": "count"}}, "'type' isn't a time"),
    ({"table": "spools", "group_by": ["purchase_date:month"], "totals": {"a": "count"}}, "isn't a time"),
    ({"table": "readings", "group_by": ["at:10min"], "totals": {"a": "count"}}, "minute, 5min, 15min, 30min, hour"),
    ({"table": "spools", "limit": "many"}, "integer"),
    ({"table": "spools", "filter": {}}, "filters"),
    ({}, "Missing: table"),
])
def test_a_wrong_question_says_what_is_right(db, arguments, words):
    assert words in refuse("query_data", **arguments)


def test_what_is_left_is_what_the_pages_show(db):
    for percent, tag in ((40, None), (-5, "A" * 32), (-1, None)):
        Filament.objects.create(type="PLA", brand="X", color="Red", remaining_percent=percent, tray_uuid=tag)
    rows = query("spools", fields=["id", "percent_left"])
    assert {row["id"]: row["percent_left"] for row in rows} == {
        spool.pk: spool.percent_left for spool in Filament.objects.all()}


# ---------- printers, statistics and stock ----------

def test_a_paused_printer_shows_its_print_errors_and_filament(printer):
    task = BambuCloudTask.objects.create(task_id=1, design_title="Dragon")
    PrintJob.objects.create(
        device=printer, project_name="plate_1", cloud_task=task, start_time=timezone.now() - timedelta(hours=1))
    PrinterMetrics.objects.create(
        device=printer, print_error=0x03008014, hms=[], timestamp=timezone.now() - timedelta(hours=1))
    reading = PrinterMetrics.objects.create(
        device=printer, gcode_state="PAUSE", subtask_name="plate_1", print_percent=42, remaining_time_min=30,
        hms=[{"attr": 0x03000D00, "code": 0x00010003}], ams_units=[{"unit_id": "0", "humidity_raw": 21, "temp": 24}])
    spool = Filament.objects.create(type="PLA", brand="Bambu Lab", color="Black", remaining_percent=60)
    FilamentSnapshot.objects.create(
        printer_metric=reading, filament=spool, tray_id=0, ams_unit_id=0, ams_type="AMS", type="PLA",
        color="000000FF", remain_percent=60)
    FilamentSnapshot.objects.create(
        printer_metric=reading, tray_id=1, ams_unit_id=0, color="FF0000FF", remain_percent=-1)

    status, = run("printer_status", printer="left")["printers"]
    assert (status["state"], status["is_stale"]) == ("PAUSE", False)
    assert (status["print"]["name"], status["print"]["percent_done"]) == ("Dragon", 42)
    assert status["errors"] == ["HMS_0300-0D00-0001-0003"]
    assert [error["code"] for error in status["recent_errors"]] == ["HMS_0300-0D00-0001-0003", "0300-8014"]
    unit, = status["ams"]
    assert (unit["humidity_percent"], unit["temperature"]) == (21, 24)
    assert [(slot["color"], slot["percent_left"]) for slot in unit["slots"]] == [("Black", 60), ("#FF0000", None)]
    assert SECRET not in json.dumps(status)


def test_a_silent_printer_is_stale(printer):
    PrinterMetrics.objects.create(
        device=printer, gcode_state="RUNNING", timestamp=timezone.now() - timedelta(hours=2))
    assert run("printer_status")["printers"][0]["is_stale"]
    assert "Left" in refuse("printer_status", printer="Right")


def make_cloud_prints():
    for index in range(20):
        BambuCloudTask.objects.create(
            task_id=index, design_title=f"Project {index}", device_serial=SECRET, cost_time_seconds=3600,
            cloud_status=3 if index % 5 == 0 else 2, weight_grams=10 + index,
            cloud_start_time=timezone.now() - timedelta(days=index), cloud_end_time=timezone.now(),
            ams_detail_mapping=[{
                "filamentId": "", "filamentType": "PLA" if index % 2 else "ABS", "targetColor": "000000FF",
                "weight": 10 + index}])


@pytest.mark.parametrize("measure", list(spotlight.MEASURES))
def test_statistics_say_the_same_as_the_spotlight_page(printer, measure):
    make_cloud_prints()
    Filament.objects.create(type="PLA", brand="Bambu Lab", color="Black", color_hex="#000000", remaining_percent=50)
    for group_by in spotlight.MEASURES[measure].dimensions:
        options = spotlight.clean_options({"measure": measure, "group_by": group_by})
        panel = spotlight.build_panel(options, FilamentData([options], timezone.now()))
        answer = run("statistics", measure=measure, group_by=group_by)
        shown = [label["full"] for label in panel["chart"]["labels"] if not label["is_rest"]]
        if group_by not in ("day", "week", "month"):  # those are dates here, words on the page
            assert [row[group_by] for row in answer["rows"]][:len(shown)] == shown
        values = panel["chart"]["series"][0]["values"][:len(shown)]
        assert [row["value"] for row in answer["rows"]][:len(shown)] == [
            None if value is None else round(value, 1) for value in values]


def test_statistics_say_which_year(printer):
    make_cloud_prints()
    months = [row["month"] for row in run("statistics", measure="prints", group_by="month", period="12m")["rows"]]
    assert len(months) == 12 and months[-1] == timezone.now().strftime("%Y-%m-01")


def test_statistics_list_every_group_and_can_be_split(printer):
    make_cloud_prints()
    assert len(run("statistics", measure="prints", group_by="project")["rows"]) == 20
    split = run("statistics", measure="used", group_by="month", split_by="type")
    assert {row["type"] for row in split["rows"]} == {"PLA", "ABS"}
    assert split["total"] == pytest.approx(sum(row["value"] for row in split["rows"]), abs=1)
    for group_by in ("week", "hour", "printer"):
        assert run("statistics", measure="prints", group_by=group_by, split_by="result")["rows"]
    assert "group_by can't be 'brand'" in refuse("statistics", measure="prints", group_by="brand")
    assert "split_by" in refuse("statistics", measure="fail_rate", group_by="month", split_by="moon")


def test_stock_counts_boxes_and_spools(filament):
    FilamentStock.objects.create(filament_color=FilamentColor.objects.get(), sealed_count=2)
    Filament.objects.create(
        type="PLA", sub_type="PLA Basic", brand="Polymaker", color="Black", color_hex="#000000", remaining_percent=30)
    product, = run("filament_stock", search="polymaker black")["products"]
    assert (product["sealed"], product["opened"], product["grams_left"]) == (2, 1, 300)
    assert run("filament_stock", search="green")["products"] == []


# ---------- adding ----------

def test_a_type_is_added_once_also_without_a_sub_type(filament):
    assert run("add_filament_type", type="PETG", brand="eSUN")["added"] == "PETG (eSUN)"
    assert "already" in refuse("add_filament_type", type="petg", brand="esun")
    assert "type" in refuse("add_filament_type", type="", brand="eSUN")


def test_a_color_names_the_spools_that_have_it(filament):
    spool = Filament.objects.create(
        type="PLA", sub_type="PLA Basic", brand="Polymaker", color="#112233", color_hex="#112233")
    material = {"type": "PLA", "sub_type": "PLA Basic", "brand": "Polymaker"}
    assert run("add_filament_color", color_name="Navy", color_hex="#112233", **material)["spools_renamed"] == 1
    spool.refresh_from_db()
    assert spool.color == "Navy"
    assert "Not saved" in refuse("add_filament_color", color_name="Navy 2", color_hex="112233", **material)
    assert run("add_filament_color", color_name="Clear", color_hex="#112233", is_transparent=True, **material)
    assert "color code" in refuse("add_filament_color", color_name="Red", color_hex="red", **material)
    assert "PLA PLA Basic (Polymaker)" in refuse(
        "add_filament_color", color_name="Red", color_hex="#FF0000", type="PC", brand="Polymaker")


def test_a_spool_is_added_from_the_lists(filament):
    added = run(
        "add_filament", type="pla", sub_type="pla basic", brand="polymaker", color_name="black", percent_left=50,
        purchase_price=19.5, purchase_date="2026-12-01")
    spool = Filament.objects.get(pk=added["id"])
    assert (spool.brand, spool.color, spool.color_hex, spool.remaining_weight_grams) == (
        "Polymaker", "Black", "#000000", 500)
    assert spool.filament_type and not spool.tray_uuid and added["page"] == f"/filaments/{spool.pk}/"
    assert "color_hex" in refuse("add_filament", type="ABS", brand="Polymaker", color_name="Lime")
    assert "0 to 100" in refuse("add_filament", type="ABS", brand="Polymaker", color_name="Lime", percent_left=400)
    assert "purchase_date" in refuse(
        "add_filament", type="ABS", brand="Polymaker", color_name="Lime", color_hex="#00FF00", purchase_date="soon")
    assert Filament.objects.count() == 1


def test_a_spool_the_printer_adds_itself_needs_a_reason(filament):
    FilamentType.objects.create(type="PLA", sub_type="PLA Basic", brand="Bambu Lab")
    wish = {"type": "PLA", "sub_type": "PLA Basic", "color_name": "Red", "color_hex": "#FF0000"}
    assert "RFID" in refuse("add_filament", **wish)
    assert run("add_filament", has_no_rfid_tag=True, **wish)["added"] == "Red PLA Basic"


def test_boxes_are_added_to_a_known_or_a_new_product(filament):
    material = {"type": "PLA", "sub_type": "PLA Basic", "brand": "Polymaker"}
    first = run("add_stock", boxes=2, color_name="black", **material)
    assert (first["added"], first["is_new_product"], first["sealed_now"]) == (
        "2 x Black PLA Basic (Polymaker)", False, 2)
    assert run("add_stock", boxes=1, color_name="Black", **material)["sealed_now"] == 3
    assert "color_hex" in refuse("add_stock", boxes=1, color_name="Lime", **material)
    lime = run("add_stock", boxes=1, color_name="Lime", color_hex="#00FF00", **material)
    assert (lime["is_new_product"], lime["sealed_now"]) == (True, 1)
    assert run("add_stock", boxes=1, type="PC", color_name="Grey", color_hex="#888888", brand="New")["sealed_now"] == 1
    assert "boxes" in refuse("add_stock", boxes=0, color_name="Black", **material)


def test_a_chart_is_added_as_asked_or_not_at_all(db):
    added = run("add_chart", measure="used", group_by="month", chart="line", title="My  chart")
    assert added["page"] == f"/filaments/spotlight/#spot-{added['id']}"
    chart = SpotlightChart.objects.get(pk=added["id"])
    assert (chart.title, chart.options["chart"], chart.options["period"]) == ("My chart", "line", "12m")
    count = SpotlightChart.objects.count()
    assert "columns" in refuse("add_chart", measure="used", group_by="month", chart="ring")
    assert SpotlightChart.objects.count() == count


# ---------- the list of tools ----------

def test_add_tools_are_only_there_for_who_may_add():
    readers, adders = get_tools(can_add=False), get_tools(can_add=True)
    assert set(readers) < set(adders)
    assert not any(tool.is_add for tool in readers.values())
    assert {name for name in adders if name.startswith("bambu_add")} == set(adders) - set(readers)


def test_every_argument_is_described_or_obvious():
    schema = get_tools(can_add=True)["bambu_add_filament"].schema
    assert schema["required"] == ["type", "color_name"]
    assert schema["properties"]["purchase_price"] == {"type": "number"}
    assert "RFID" in schema["properties"]["has_no_rfid_tag"]["description"]
    assert ":param" not in get_tools(can_add=True)["bambu_add_filament"].description


@override_settings(BAMBU_RUN_AI_TOOLS=["bambu_run.ai.tools", "tests.other_app_tools"])
def test_another_app_adds_its_own_tools(db):
    assert json.loads(get_tools(can_add=False)["weather_outside_now"].run({}).text) == {"temperature": 21.5}
    broken = get_tools(can_add=False)["weather_broken"].run({})
    assert (broken.text, broken.is_error) == (UNEXPECTED, True)
    assert check_tools() == []


@pytest.mark.parametrize("modules", [["no.such.module"], ["tests.other_app_tools", "tests.other_app_tools"]])
def test_tools_that_cannot_be_used_stop_the_start(modules):
    with override_settings(BAMBU_RUN_AI_TOOLS=modules):
        assert [message.id for message in check_tools()] == ["bambu_run.E001"]


def test_a_failed_add_saves_nothing(filament, monkeypatch):
    monkeypatch.setattr("bambu_run.ai.tools.match_and_update_filament_color", lambda color: 1 / 0)
    assert refuse(
        "add_filament_color", color_name="Navy", color_hex="#112233", type="ABS", brand="Polymaker") == UNEXPECTED
    assert not FilamentColor.objects.filter(color_name="Navy").exists()


def test_run_query_raises_for_python_callers(db):
    with pytest.raises(ToolError):
        run_query("nothing")
