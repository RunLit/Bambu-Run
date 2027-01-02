"""Bambu-Run's own AI tools: what the printers do, what filament there is, and adding to the inventory."""

import re
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from django import forms
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from .. import spotlight, stock
from ..conf import app_settings
from ..forms import FilamentColorForm, FilamentForm, FilamentTypeForm, SpotlightChartForm, StockAddForm
from ..models import FilamentColor, FilamentSnapshot, FilamentType, Printer, PrinterMetrics, PrintJob
from ..spotlight_data import FilamentData, grams_left
from ..utils import match_and_update_filament_color, material_key, strip_color_padding
from . import ToolError
from .query import LOOKUPS, MAX_ROWS, TABLES, TIME_STEPS, TOTALS, run_query

PREFIX = "bambu"

#: The collector writes every 30 seconds. Older than this means it stopped, or the printer is off.
STALE_AFTER = timedelta(minutes=5)
RECENT_ERRORS = timedelta(hours=24)
NOT_PRINTING = ("", "IDLE", "FINISH", "FAILED")
FULL_SPOOL_GRAMS = 1000
_COLOR_CODE = re.compile(r"#?[0-9A-Fa-f]{6}")


# ---------- read ----------

def describe_data() -> dict:
    """The tables and fields that query_data can read, and the current time. Call this before query_data."""
    return {
        "now": timezone.now(),
        "time_zone": app_settings.TIMEZONE,
        "filters": LOOKUPS,
        "totals": list(TOTALS),
        "time_steps": TIME_STEPS,
        "most_rows": MAX_ROWS,
        "tables": {name: {"about": table.about, "fields": list(table.fields)} for name, table in TABLES.items()},
    }


def query_data(
    table: str, fields: Optional[List[str]] = None, filters: Optional[dict] = None,
    group_by: Optional[List[str]] = None, totals: Optional[dict] = None, order_by: Optional[List[str]] = None,
    limit: Optional[int] = None,
) -> dict:
    """
    Read rows of one table, or totals per group. For filament used, print hours or failures over time, the statistics
    tool is easier and gives the same numbers as the Spotlight page.

    :param table: a table of describe_data
    :param fields: which fields to return, all of them if left out
    :param filters: e.g. {"type": "PLA", "percent_left__lt": 20, "started_at__gte": "2026-12-01"}
    :param group_by: e.g. ["type"]. A time takes a step: ["started_at:month"], or ["at:5min"] for readings
    :param totals: a name of your choice for each total, e.g. {"jobs": "count", "warmest": "max:nozzle_temp"}
    :param order_by: names in the answer, with a - for high to low, e.g. ["-jobs"]
    :param limit: the most rows to return, 50 if left out and 500 at most. For the rest when has_more is true, ask again
        with a filter from the last row on.
    """
    return run_query(table, fields, filters, group_by, totals, order_by, limit)


def printer_status(printer: str = "") -> dict:
    """
    What each printer is doing now: progress, temperatures, errors, and the filament loaded in every AMS slot.

    is_stale means the numbers are old: the printer is off, or the collector stopped. errors are codes of Bambu Lab
    that the printer reports now, recent_errors those of the last 24 hours. Many are small notices.

    :param printer: only this printer, by its name
    """
    printers = Printer.objects.filter(is_active=True)
    if printer:
        printers = printers.filter(name__iexact=printer)
        if not printers:
            names = Printer.objects.filter(is_active=True).values_list("name", flat=True)
            raise ToolError(f"No printer '{printer}'. Printers: {', '.join(names) or 'none'}")
    return {"printers": [_describe_printer(found) for found in printers]}


def statistics(
    measure: str = "used", group_by: str = "month", period: str = "", split_by: str = "", only: str = "",
) -> dict:
    """
    Totals over time or per group, the same numbers as the Spotlight page.

    :param measure: used (grams of filament), prints, hours, fail_rate, weeks_left (how long filament lasts),
        left (grams on opened spools) or owned (spools and sealed boxes)
    :param group_by: day, week, month, weekday, hour, type, sub_type, color, product, brand, printer, project, result
        or state. Not every measure has them all.
    :param period: 30d, 90d, 12m, year or all
    :param split_by: a second group, such as printer
    :param only: count one type of filament only, such as PLA
    """
    wish = {"measure": measure, "group_by": group_by, "period": period, "split_by": split_by, "only": only}
    options = _fit_options({**wish, "chart": _find_chart(wish) if split_by else ""})
    return {**spotlight.get_numbers(options, FilamentData([options], timezone.now())), "period": options["period"]}


def filament_stock(search: str = "") -> dict:
    """
    The filament the owner has now, per product: sealed boxes, opened spools and the grams left on those.

    Empty spools are left out. grams_left is empty when nobody knows. is_running_out means that no box is left and the
    opened spools are low.

    :param search: words that have to be in the name, e.g. "black pla" or "polymaker"
    """
    words = search.lower().split()
    products = [
        product for product in stock.list_products()
        if all(word in f"{product.name} {product.type} {product.brand}".lower() for word in words)
    ]
    found = []
    for product in products:
        left = [grams_left(spool) for spool in product.spools]
        found.append({
            "name": product.name, "type": product.type, "sub_type": product.sub_type, "brand": product.brand,
            "color": product.color_name, "color_hex": product.hex, "sealed": product.sealed, "opened": product.opened,
            "grams_left": None if None in left else round(sum(left)), "is_running_out": product.is_running_out,
            "spool_ids": [spool.pk for spool in product.spools],
        })
    return {"products": found}


# ---------- add ----------

def add_filament_type(type: str, sub_type: str = "", brand: str = "Bambu Lab") -> dict:
    """
    Add a material to the list of filament types.

    :param type: the base material, e.g. PLA
    :param sub_type: e.g. PLA Matte
    :param brand: the manufacturer
    """
    existing = _find_type(type, sub_type, brand)
    if existing:
        raise ToolError(f"{existing} is already in the list.")
    saved = _save(FilamentTypeForm({"type": type, "sub_type": sub_type, "brand": brand}))
    return {"added": str(saved), "id": saved.pk, "page": _get_page("filament_type_list")}


def add_filament_color(
    color_name: str, color_hex: str, type: str, sub_type: str = "", brand: str = "Bambu Lab",
    is_transparent: bool = False,
) -> dict:
    """
    Add a color to the list of colors. Spools the owner has in this exact color get its name.

    :param color_name: e.g. Jade White
    :param color_hex: e.g. #F4F1E8
    :param type: the base material, e.g. PLA. It has to be in the list of filament types.
    :param sub_type: e.g. PLA Matte
    :param brand: the manufacturer
    :param is_transparent: whether you can see through it
    """
    _check_color_code(color_hex)
    filament_type = _get_type(type, sub_type, brand)
    color = _save(FilamentColorForm(
        {"color_name": color_name, "color_hex_input": color_hex, "filament_type_fk": filament_type.pk},
        instance=FilamentColor(is_transparent=is_transparent)))
    return {
        "added": str(color), "id": color.pk, "spools_renamed": match_and_update_filament_color(color),
        "page": _get_page("filament_color_list"),
    }


def add_filament(
    type: str, color_name: str, sub_type: str = "", brand: str = "Bambu Lab", color_hex: str = "",
    percent_left: int = 100, grams_when_full: int = FULL_SPOOL_GRAMS, notes: str = "", supplier: str = "",
    purchase_date: str = "", purchase_price: Optional[float] = None, has_no_rfid_tag: bool = False,
) -> dict:
    """
    Add one opened spool to the inventory. For sealed boxes use add_stock. Every call adds another spool.

    :param type: the base material, e.g. PLA. It has to be in the list of filament types.
    :param color_name: e.g. Black
    :param sub_type: e.g. PLA Matte
    :param brand: the manufacturer
    :param color_hex: e.g. #000000. Only needed for a color that isn't in the list of colors.
    :param percent_left: from 0 to 100
    :param grams_when_full: the filament on a new spool, without the spool itself
    :param purchase_date: e.g. 2026-12-31
    :param has_no_rfid_tag: the printer adds spools with an RFID tag by itself. Say true if the owner confirms that
        this one has none.
    """
    if stock.is_automatic(brand) and not has_no_rfid_tag:
        raise ToolError(
            f"The printer adds {brand} spools by itself once they are in the AMS, so this could make a double. Ask the "
            "owner if this spool has no RFID tag. If so, call again with has_no_rfid_tag true.")
    if not 0 <= percent_left <= stock.FULL_PERCENT:
        raise ToolError("percent_left goes from 0 to 100.")
    if grams_when_full < 1:
        raise ToolError("grams_when_full has to be more than 0.")
    filament_type = _get_type(type, sub_type, brand)
    color = _find_color(filament_type, color_name)
    if not color and not color_hex:
        raise ToolError(f"The color '{color_name}' isn't in the list for {filament_type}. Give its color_hex.")
    if color_hex:
        _check_color_code(color_hex)
    code = color_hex.lstrip("#").upper() if color_hex else color.color_code
    spool = _save(FilamentForm({
        "filament_type": filament_type.pk, "color": color.color_name if color else color_name,
        "color_hex": f"#{code}", "is_transparent": bool(color and color.is_transparent), "diameter": "1.75",
        "remaining_percent": percent_left, "initial_weight_grams": grams_when_full,
        "remaining_weight_grams": grams_when_full * percent_left // stock.FULL_PERCENT,
        "notes": notes, "supplier": supplier, "purchase_date": purchase_date, "purchase_price": purchase_price,
        "created_by": "Manual",
    }))
    name = stock.product_name(spool.color, spool.type, spool.sub_type, spool.brand)
    return {"added": name, "id": spool.pk, "page": _get_page("filament_detail", spool.pk)}


def add_stock(
    boxes: int, type: str, color_name: str, sub_type: str = "", brand: str = "Bambu Lab", color_hex: str = "",
) -> dict:
    """
    Put sealed boxes on the shelf. Every call adds more boxes.

    :param boxes: how many boxes to add
    :param type: the base material, e.g. PLA
    :param color_name: e.g. Black
    :param sub_type: e.g. PLA Matte
    :param brand: the manufacturer
    :param color_hex: e.g. #000000. Only needed for a color that isn't in the list of colors.
    """
    filament_type = _find_type(type, sub_type, brand)
    color = _find_color(filament_type, color_name) if filament_type else None
    if color:
        form = StockAddForm({"filament_color": color.pk, "boxes": boxes})
    elif not color_hex:
        raise ToolError(f"The color '{color_name}' isn't in the list for this filament. Give its color_hex to add it.")
    else:
        _check_color_code(color_hex)
        material = filament_type or FilamentType(type=type, sub_type=sub_type, brand=brand)
        form = StockAddForm({
            "brand": material.brand, "type": material.type, "sub_type": material.sub_type or "",
            "color_name": color_name, "color_hex": f"#{color_hex.lstrip('#')}", "boxes": boxes})
    _check(form)
    is_new = not form.cleaned_data["filament_color"]
    form.save()
    name = stock.product_name(color_name, type, sub_type, brand).lower()
    product = next(found for found in stock.list_products() if found.name.lower() == name)
    return {
        "added": f"{boxes} x {product.name}", "is_new_product": is_new, "sealed_now": product.sealed,
        "page": _get_page("stock_list"),
    }


def add_chart(
    measure: str, group_by: str, period: str = "", chart: str = "", split_by: str = "", also: str = "",
    only: str = "", title: str = "",
) -> dict:
    """
    Add a chart to the Spotlight page. See the statistics tool for the measures and groups.

    :param period: 30d, 90d, 12m, year or all
    :param chart: columns, line, area, bars, ring, podium or heatmap. Not every chart fits every measure.
    :param split_by: a second group, such as printer
    :param also: a second measure in the same chart
    :param only: count one type of filament only, such as PLA
    :param title: a heading of your own, instead of what the numbers say
    """
    options = _fit_options({
        "measure": measure, "group_by": group_by, "period": period, "chart": chart, "split_by": split_by,
        "also": also, "only": only})
    saved = _save(SpotlightChartForm({**options, "title": title}))
    page = _get_page("spotlight")
    return {"added": options, "id": saved.pk, "page": page and f"{page}#spot-{saved.pk}"}


READ = [describe_data, query_data, printer_status, statistics, filament_stock]
ADD = [add_filament_type, add_filament_color, add_filament, add_stock, add_chart]


# ---------- a printer ----------

def _describe_printer(printer: Printer) -> Dict[str, Any]:
    about = {"name": printer.name, "model": printer.model, "location": printer.location}
    readings = PrinterMetrics.objects.filter(device=printer).order_by("-timestamp")
    now = readings.first()
    if not now:
        return {**about, "state": "No data yet"}
    return {
        **about,
        "state": now.gcode_state,
        "measured_at": now.timestamp,
        "is_stale": timezone.now() - now.timestamp > STALE_AFTER,
        "print": _describe_print(printer, now),
        "temperatures": {
            "nozzle": now.nozzle_temp, "nozzle_target": now.nozzle_target_temp, "nozzle_left": now.nozzle_temp_left,
            "nozzle_left_target": now.nozzle_target_temp_left, "bed": now.bed_temp, "bed_target": now.bed_target_temp,
            "chamber": now.chamber_temp,
        },
        "errors": _get_error_codes(now),
        "recent_errors": _get_recent_errors(readings),
        "ams": _describe_ams(now),
        "external_spool": _describe_external_spool(now),
        "chamber_light": now.chamber_light,
    }


def _describe_print(printer: Printer, now: PrinterMetrics) -> Optional[Dict[str, Any]]:
    """Return the print that is going on, also while it is paused or heating up."""
    if (now.gcode_state or "").upper() in NOT_PRINTING:
        return None
    job = PrintJob.objects.filter(device=printer, end_time=None, project_name=now.subtask_name).select_related(
        "cloud_task").order_by("-start_time").first()
    minutes = now.remaining_time_min
    return {
        "name": job.display_name if job else now.subtask_name,
        "started_at": job.start_time if job else None,
        "percent_done": now.print_percent,
        "layer": now.layer_num,
        "layers": now.total_layer_num,
        "minutes_left": minutes,
        "ready_at": None if minutes is None else now.timestamp + timedelta(minutes=minutes),
    }


def _get_error_codes(reading: PrinterMetrics) -> List[str]:
    """Return error codes the way Bambu Lab writes them, e.g. ``HMS_0300-0D00-0001-0003``."""
    codes = [_format_hms(message) for message in reading.hms or []]
    if reading.print_error:
        codes.append("-".join(_split_hex(reading.print_error)))
    return codes


def _get_recent_errors(readings: Any) -> List[Dict[str, Any]]:
    last_seen: Dict[str, datetime] = {}
    recent = readings.filter(timestamp__gte=timezone.now() - RECENT_ERRORS).exclude(hms=[], print_error=0)
    for reading in recent.only("timestamp", "hms", "print_error"):
        for code in _get_error_codes(reading):
            last_seen.setdefault(code, reading.timestamp)
    return [{"code": code, "last_seen": seen} for code, seen in last_seen.items()]


def _format_hms(message: Dict[str, Any]) -> str:
    return "HMS_" + "-".join(_split_hex(message.get("attr") or 0) + _split_hex(message.get("code") or 0))


def _split_hex(number: Any) -> List[str]:
    digits = f"{int(number):08X}"
    return [digits[:4], digits[4:]]


def _describe_ams(now: PrinterMetrics) -> List[Dict[str, Any]]:
    slots: Dict[Any, List[FilamentSnapshot]] = {}
    for slot in now.filament_snapshots.select_related("filament").order_by("ams_unit_id", "tray_id"):
        slots.setdefault(slot.ams_unit_id, []).append(slot)
    climate = {str(unit.get("unit_id")): unit for unit in now.ams_units or []}
    return [
        {
            "unit": unit_id, "type": filled[0].ams_type,
            "humidity_percent": climate.get(str(unit_id), {}).get("humidity_raw"),
            "temperature": climate.get(str(unit_id), {}).get("temp"),
            "slots": [_describe_slot(slot) for slot in filled],
        }
        for unit_id, filled in slots.items()
    ]


def _describe_slot(slot: FilamentSnapshot) -> Dict[str, Any]:
    spool = slot.filament
    left = slot.remain_percent
    if spool:
        left = spool.percent_left
    elif left is not None and left < 0:
        left = None
    code = strip_color_padding(slot.color)
    return {
        "slot": slot.tray_id, "spool_id": spool and spool.pk, "type": slot.type, "sub_type": slot.sub_type,
        "color": spool.color if spool else code and f"#{code}", "percent_left": left,
    }


def _describe_external_spool(now: PrinterMetrics) -> Optional[Dict[str, Any]]:
    spool = now.external_spool or {}
    if not spool.get("type"):
        return None
    code = strip_color_padding(spool.get("color"))
    return {"type": spool["type"], "color_hex": code and f"#{code}"}


# ---------- helpers ----------

def _fit_options(wish: Dict[str, str]) -> Dict[str, str]:
    """Complete the options of a chart. One that doesn't fit is refused, with the ones that do."""
    options = spotlight.clean_options(wish)
    choices = spotlight.get_choices(wish)
    for name, wanted in wish.items():
        if wanted and options[name] != wanted:
            possible = ", ".join(value for value in choices[name] if value)
            raise ToolError(f"{name} can't be '{wanted}' here. Choose from: {possible or 'nothing, leave it out'}")
    return options


def _find_chart(wish: Dict[str, str]) -> str:
    """Return a chart that can be split this way, because each allows other splits."""
    for chart in spotlight.CHARTS:
        options = spotlight.clean_options({**wish, "chart": chart})
        if options["chart"] == chart and options["split_by"] == wish["split_by"]:
            return chart
    return ""


def _find_type(type: str, sub_type: str, brand: str) -> Optional[FilamentType]:
    """Find a filament type, however it was written."""
    material = material_key(type, sub_type)
    same_brand = FilamentType.objects.filter(brand__iexact=brand.strip())
    return next((found for found in same_brand if material_key(found.type, found.sub_type) == material), None)


def _get_type(type: str, sub_type: str, brand: str) -> FilamentType:
    found = _find_type(type, sub_type, brand)
    if found:
        return found
    names = [str(option) for option in FilamentType.objects.filter(brand__iexact=brand.strip())]
    raise ToolError(
        f"{brand} {sub_type or type} isn't in the list of filament types. Add it with add_filament_type first, or use "
        f"one of: {', '.join(names) or 'none of this brand yet'}")


def _find_color(filament_type: FilamentType, color_name: str) -> Optional[FilamentColor]:
    material = material_key(filament_type.type, filament_type.sub_type)
    same_name = FilamentColor.objects.filter(brand__iexact=filament_type.brand, color_name__iexact=color_name.strip())
    return next(
        (color for color in same_name if material_key(color.filament_type, color.filament_sub_type) == material), None)


def _check_color_code(code: str) -> None:
    if not _COLOR_CODE.fullmatch(code):
        raise ToolError(f"'{code}' is not a color code. Write it like #7B3FA0.")


def _check(form: forms.BaseForm) -> None:
    if not form.is_valid():
        problems = [f"{name}: {' '.join(errors)}" for name, errors in form.errors.items()]
        raise ToolError("Not saved. " + " ".join(problems).replace("__all__: ", ""))


def _save(form: forms.ModelForm) -> Any:
    _check(form)
    return form.save()


def _get_page(name: str, *args: Any) -> Optional[str]:
    """Return the address of a page, or ``None`` if the project doesn't have it."""
    try:
        return reverse(f"bambu_run:{name}", args=args)
    except NoReverseMatch:
        return None
