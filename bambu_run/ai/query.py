"""
Which data an AI can read, field by field, and the query it can build from that.

A field that isn't in ``TABLES`` can't be shown, filtered on, sorted by or added up. Serial numbers, IP addresses, RFID
ids, cloud ids and accounts are left out on purpose.
"""

import zoneinfo
from dataclasses import dataclass
from datetime import datetime, time
from typing import Any, Dict, List, Optional, Set, Type, Union

from django.core.exceptions import FieldError, ValidationError
from django.db.models import (
    Aggregate, Avg, Case, CharField, Count, DateTimeField, DecimalField, F, Field, Func, IntegerField, Max,
    Min, Model, Q, QuerySet, Sum, TextField, Value, When,
)
from django.db.models.expressions import BaseExpression
from django.db.models.functions import TruncDay, TruncHour, TruncMonth, TruncWeek
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime

from ..conf import app_settings
from ..models import (
    BambuCloudTask, Filament, FilamentColor, FilamentSnapshot, FilamentStock, FilamentType, FilamentUsage, Hotend,
    HotendSnapshot, Printer, PrinterMetrics, PrintJob, SpotlightChart, StockChange,
)
from . import ToolError

DEFAULT_ROWS = 50
MAX_ROWS = 500
LOOKUPS = ("exact", "not", "contains", "gt", "gte", "lt", "lte", "in", "isnull")
TOTALS = {"count": Count, "sum": Sum, "avg": Avg, "min": Min, "max": Max}
MINUTES = {"minute": 1, "5min": 5, "15min": 15, "30min": 30}
BUCKETS = {"hour": TruncHour, "day": TruncDay, "week": TruncWeek, "month": TruncMonth}
TIME_STEPS = (*MINUTES, *BUCKETS)
AVERAGE_DIGITS = 2
#: Names in the query start with these, so they never clash with a field of the model
_FIELD, _GROUP, _TOTAL = "field_", "group_", "total_"

#: What the app shows as left on a spool, see ``Filament.percent_left``
_PERCENT_LEFT = Case(
    When(Q(remaining_percent__lt=0) & (Q(tray_uuid__gt="") | Q(tag_uid__gt="")), then=Value(0)),
    When(remaining_percent__lt=0, then=Value(None)),
    default=F("remaining_percent"), output_field=IntegerField(null=True))


class CutToMinutes(Func):
    """
    The start of the step of some minutes that a time is in. Django itself only cuts to one minute or an hour.

    It counts in UTC, so the hour that comes twice when the clocks go back stays two.
    """

    template = "to_timestamp(floor(extract(epoch from %(expressions)s) / %(seconds)s) * %(seconds)s)"
    output_field = DateTimeField()

    def __init__(self, column: str, minutes: int) -> None:
        super().__init__(column, seconds=minutes * 60)

    def as_sqlite(self, compiler: Any, connection: Any, **context: Any) -> Any:
        seconds = "CAST(strftime('%%%%s', %(expressions)s) AS INTEGER)"
        return self.as_sql(
            compiler, connection, template=f"datetime({seconds} / %(seconds)s * %(seconds)s, 'unixepoch')", **context)


@dataclass(frozen=True)
class Table:
    """
    One table as the AI sees it.

    :param about: what a row is, and what to watch out for
    :param fields: the name of each field, and where it comes from
    :param printer: the way to the printer. The device table can hold other devices, whose rows must stay out.
    :param order: how rows come when nothing else was asked
    """

    model: Type[Model]
    about: str
    fields: Dict[str, Union[str, BaseExpression]]
    order: str
    printer: Optional[str] = None

    def get_rows(self) -> QuerySet:
        rows = self.model._base_manager.all()
        if self.printer is None:
            return rows
        path = f"{self.printer}__category" if self.printer else "category"
        return rows.filter(**{path: Printer.CATEGORY_3D_PRINTER})


def _same(*names: str) -> Dict[str, str]:
    """Fields that keep the name of the model."""
    return {name: name for name in names}


TABLES: Dict[str, Table] = {
    "printers": Table(
        Printer, "The printers.",
        {**_same("id", "name", "model", "manufacturer", "description", "is_active", "location", "first_seen")},
        order="name", printer=""),
    "print_jobs": Table(
        PrintJob,
        "One row per print. status is FINISH or FAILED, and empty while it prints. sliced_grams is the plan for the "
        "whole print, also if it failed: use the filament_usage tool to add up filament.",
        {**_same("id", "gcode_file", "total_layers"), "printer": "device__name", "name": "project_name",
         "title": "cloud_task__design_title", "started_at": "start_time", "ended_at": "end_time",
         "minutes": "duration_minutes", "status": "final_status", "percent_done": "completion_percent",
         "sliced_grams": "cloud_task__weight_grams", "bed_type": "cloud_task__bed_type"},
        order="-started_at", printer="device"),
    "print_job_filament": Table(
        FilamentUsage,
        "Which spool a print used. The grams are a rough estimate from the percentage the AMS reported.",
        {**_same("starting_percent", "ending_percent", "consumed_percent", "is_primary"), "job_id": "print_job_id",
         "job": "print_job__project_name", "job_status": "print_job__final_status",
         "started_at": "print_job__start_time", "spool_id": "filament_id", "type": "filament__type",
         "sub_type": "filament__sub_type", "color": "filament__color", "brand": "filament__brand",
         "ams_unit": "ams_unit_id", "ams_slot": "tray_id", "estimated_grams": "consumed_grams"},
        order="-started_at", printer="print_job__device"),
    "cloud_prints": Table(
        BambuCloudTask,
        "Prints as Bambu Cloud recorded them, with the planned grams and time. status is 2 when finished and 3 when "
        "failed.",
        {**_same("id", "design_title", "plate_title", "plate_index", "length_mm", "bed_type", "print_mode"),
         "grams": "weight_grams", "planned_seconds": "cost_time_seconds", "status": "cloud_status",
         "used_ams": "use_ams", "started_at": "cloud_start_time", "ended_at": "cloud_end_time"},
        order="-started_at"),
    "spools": Table(
        Filament,
        "Opened spools. percent_left is empty when nobody knows. A spool with emptied_at was marked as empty by the "
        "owner: leave it out when asked what is left.",
        {**_same("id", "type", "sub_type", "brand", "color", "color_hex", "is_transparent", "diameter",
                 "last_used", "purchase_date", "purchase_price", "supplier", "notes"),
         "percent_left": _PERCENT_LEFT, "grams_when_full": "initial_weight_grams", "in_ams": "is_loaded_in_ams",
         "ams_unit": "ams_unit_id", "ams_slot": "current_tray_id", "ams_type": "ams_type",
         "loaded_at": "last_loaded_date", "label": "tag_id", "added_by": "created_by", "added_at": "created_at",
         "emptied_at": "depleted_at"},
        order="type"),
    "sealed_stock": Table(
        FilamentStock, "Sealed boxes on the shelf, per product.",
        {"id": "id", "type": "filament_color__filament_type", "sub_type": "filament_color__filament_sub_type",
         "brand": "filament_color__brand", "color": "filament_color__color_name", "sealed": "sealed_count",
         "changed_at": "updated_at"},
        order="type"),
    "stock_changes": Table(
        StockChange, "Every change to the sealed boxes. Changes with status undone don't count.",
        {**_same("id", "reason", "status"), "boxes": "change", "at": "created_at",
         "type": "stock__filament_color__filament_type", "brand": "stock__filament_color__brand",
         "sub_type": "stock__filament_color__filament_sub_type", "color": "stock__filament_color__color_name",
         "spool_id": "filament_id"},
        order="-at"),
    "filament_types": Table(
        FilamentType, "The list of materials.",
        {**_same("id", "type", "sub_type", "brand"), "added_at": "created_at"}, order="type"),
    "filament_colors": Table(
        FilamentColor, "The list of colors that exist, not what the owner has.",
        {**_same("id", "color_name", "brand", "is_transparent"), "color_hex": "color_code", "type": "filament_type",
         "sub_type": "filament_sub_type", "added_at": "created_at"},
        order="color_name"),
    "spotlight_charts": Table(
        SpotlightChart, "The charts on the Spotlight page.", _same("id", "title", "options", "position"),
        order="position"),
    "readings": Table(
        PrinterMetrics,
        "What a printer reported, about every 30 seconds. That is a lot: filter on at, and use totals per at:hour or "
        "at:5min. For single readings, ask for a short time and only the fields you need.",
        {**_same(
            "id", "nozzle_temp", "nozzle_target_temp", "bed_temp", "bed_target_temp", "chamber_temp",
            "nozzle_diameter", "nozzle_type", "nozzle_temp_left", "nozzle_target_temp_left", "nozzle_diameter_left",
            "nozzle_type_left", "remaining_time_min", "layer_num", "total_layer_num", "gcode_file",
            "cooling_fan_speed", "heatbreak_fan_speed", "wifi_signal_dbm", "print_error", "has_errors",
            "chamber_light", "timelapse", "external_spool"),
         "printer": "device__name", "at": "timestamp", "state": "gcode_state", "percent_done": "print_percent",
         "job": "subtask_name", "aux_fan_speed": "big_fan1_speed", "chamber_fan_speed": "big_fan2_speed",
         "speed_level": "spd_lvl", "speed_percent": "spd_mag", "error_messages": "hms",
         "first_ams_humidity": "ams_humidity_raw", "first_ams_temp": "ams_temp"},
        order="-at", printer="device"),
    "spool_readings": Table(
        FilamentSnapshot, "What each AMS slot held at a reading. Filter on at.",
        {**_same("type", "sub_type", "brand", "temp", "humidity"), "at": "printer_metric__timestamp",
         "printer": "printer_metric__device__name", "spool_id": "filament_id", "color": "filament__color",
         "color_hex": "color", "ams_unit": "ams_unit_id", "ams_slot": "tray_id", "ams_type": "ams_type",
         "percent_left": "remain_percent"},
        order="-at", printer="printer_metric__device"),
    "nozzles": Table(
        Hotend, "Nozzles of a printer with a nozzle rack.",
        {**_same("id", "nozzle_type", "diameter", "wear_percent", "used_time_seconds", "last_color"),
         "printer": "printer__name", "rack_slot": "slot_number", "is_mounted": "is_toolhead",
         "last_seen": "last_seen_at", "first_seen": "created_at"},
        order="id", printer="printer"),
    "nozzle_readings": Table(
        HotendSnapshot, "The wear of each nozzle over time. Filter on at.",
        {**_same("used_time_seconds", "wear_percent"), "nozzle_id": "hotend_id", "at": "timestamp"},
        order="-at", printer="hotend__printer"),
}


def run_query(
    table: str, fields: Optional[List[str]] = None, filters: Optional[Dict[str, Any]] = None,
    group_by: Optional[List[str]] = None, totals: Optional[Dict[str, str]] = None,
    order_by: Optional[List[str]] = None, limit: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Read rows of one table, or totals per group. The names of the columns come once, which makes the answer shorter.

    :raises ToolError: when something isn't allowed or doesn't exist, with what does
    """
    source = _pick(TABLES, table, "table")
    if group_by and not totals:
        raise ToolError('group_by needs totals, such as {"jobs": "count"}')
    if fields and totals:
        raise ToolError("Use fields for rows, or totals for sums. Not both.")
    limit = DEFAULT_ROWS if limit is None else max(1, min(limit, MAX_ROWS))
    query = _Query(source)
    try:
        for key, value in (filters or {}).items():
            query.add_filter(key, value)
        if totals and not group_by:
            found = [query.get_total(totals)]
        else:
            rows = query.get_groups(group_by, totals) if totals else query.get_rows(fields or list(source.fields))
            found = list(_sort(rows, order_by, query.names, None if totals else source.order)[:limit + 1])
    except (FieldError, ValidationError, ValueError, TypeError, OverflowError):
        raise ToolError("One of the values doesn't fit its field. Times look like 2026-12-31T18:00.") from None
    return {
        "columns": list(query.names),
        "rows": [[query.read(row, column) for column in query.names.values()] for row in found[:limit]],
        "has_more": len(found) > limit,
    }


class _Query:
    """A query that only knows the allowed names. ``names`` maps what the AI asked for to the columns."""

    def __init__(self, table: Table) -> None:
        self.table = table
        self.rows = table.get_rows()
        self.names: Dict[str, str] = {}
        self.averages: Set[str] = set()

    def add_filter(self, key: str, value: Any) -> None:
        name, _, lookup = key.partition("__")
        column = self._use(name)
        lookup = lookup or "exact"
        if lookup not in LOOKUPS:
            raise ToolError(f"No filter '{lookup}'. Filters: {', '.join(LOOKUPS)}, such as {name}__gte")
        output = self._get_output(column)
        if isinstance(output, DateTimeField) and lookup != "isnull":
            value = [_read_time(item) for item in value] if isinstance(value, list) else _read_time(value)
        is_text = isinstance(output, (CharField, TextField))
        equals = "iexact" if is_text else "exact"
        if value is None and lookup in ("exact", "not"):
            lookup, value = "isnull", lookup == "exact"
        if lookup == "in":
            if not isinstance(value, list):
                raise ToolError(f"'{key}' needs a list.")
            wanted = Q(pk__in=[])
            for item in value:
                wanted |= Q(**{f"{column}__{equals}": item})
            self.rows = self.rows.filter(wanted)
        elif lookup == "not":
            self.rows = self.rows.filter(~Q(**{f"{column}__{equals}": value}) | Q(**{f"{column}__isnull": True}))
        else:
            django_lookup = {"exact": equals, "contains": "icontains"}.get(lookup, lookup)
            self.rows = self.rows.filter(**{f"{column}__{django_lookup}": value})

    def get_rows(self, fields: List[str]) -> QuerySet:
        self.names = {name: self._use(name) for name in fields}
        return self.rows.values(*self.names.values())

    def get_total(self, totals: Dict[str, str]) -> Dict[str, Any]:
        """Return the totals of all rows together."""
        sums = self._make_sums(totals)  # first, because it adds the fields to the rows
        return self.rows.aggregate(**sums)

    def get_groups(self, group_by: List[str], totals: Dict[str, str]) -> QuerySet:
        sums = self._make_sums(totals)
        groups = {f"{_GROUP}{index}": self._make_group(wanted) for index, wanted in enumerate(group_by)}
        self.names = {**dict(zip(group_by, groups)), **self.names}
        return self.rows.order_by().annotate(**groups).values(*groups).annotate(**sums)

    def read(self, row: Dict[str, Any], column: str) -> Any:
        value = row[column]
        return round(value, AVERAGE_DIGITS) if column in self.averages and value is not None else value

    def _make_sums(self, totals: Dict[str, str]) -> Dict[str, Aggregate]:
        sums = {}
        for index, (name, wanted) in enumerate(totals.items()):
            kind, _, field = str(wanted).partition(":")
            function = _pick(TOTALS, kind, "total")
            if kind != "count" and not field:
                raise ToolError(f"'{kind}' needs a field, such as {kind}:{list(self.table.fields)[-1]}")
            column = self._use(field) if field else "pk"
            if kind in ("sum", "avg") and not isinstance(self._get_output(column), (IntegerField, DecimalField)):
                raise ToolError(f"'{field}' isn't a number.")
            sums[f"{_TOTAL}{index}"] = function(column)
            self.names[name] = f"{_TOTAL}{index}"
            if kind == "avg":
                self.averages.add(f"{_TOTAL}{index}")
        return sums

    def _make_group(self, wanted: str) -> BaseExpression:
        """Return what to group by, e.g. ``type`` or ``at:5min``."""
        field, _, step = wanted.partition(":")
        column = self._use(field)
        if not step:
            return F(column)
        if step not in TIME_STEPS:
            raise ToolError(f"No time step '{step}'. Choose from: {', '.join(TIME_STEPS)}")
        if not isinstance(self._get_output(column), DateTimeField):
            raise ToolError(f"'{field}' isn't a time.")
        if step in MINUTES:
            return CutToMinutes(column, MINUTES[step])
        return BUCKETS[step](column, tzinfo=zoneinfo.ZoneInfo(app_settings.TIMEZONE))

    def _get_output(self, column: str) -> Field:
        return self.rows.query.annotations[column].output_field

    def _use(self, name: str) -> str:
        """Add an allowed field to the query and return its column."""
        column = f"{_FIELD}{name}"
        if column not in self.rows.query.annotations:
            source = _pick(self.table.fields, name, "field")
            self.rows = self.rows.annotate(**{column: F(source) if isinstance(source, str) else source})
        return column


def _sort(rows: QuerySet, order_by: Optional[List[str]], names: Dict[str, str], default: Optional[str]) -> QuerySet:
    wanted = order_by or ([default] if default and default.lstrip("-") in names else [])
    if not wanted:
        return rows
    columns = []
    for item in wanted:
        column = F(_pick(names, item.lstrip("-"), "field in the answer to sort by"))
        columns.append(column.desc(nulls_last=True) if item.startswith("-") else column.asc(nulls_last=True))
    return rows.order_by(*columns)


def _pick(options: Dict[str, Any], name: str, what: str) -> Any:
    if name not in options:
        raise ToolError(f"No {what} '{name}'. Choose from: {', '.join(options)}")
    return options[name]


def _read_time(value: Any) -> datetime:
    """Read a time, in the time zone of the settings if it doesn't say."""
    text = str(value)
    moment = parse_datetime(text)
    if not moment:
        day = parse_date(text)
        if not day:
            raise ToolError(f"'{text}' is not a time. Write it like 2026-12-31 or 2026-12-31T18:00.")
        moment = datetime.combine(day, time.min)
    if timezone.is_aware(moment):
        return moment
    return timezone.make_aware(moment, zoneinfo.ZoneInfo(app_settings.TIMEZONE))
