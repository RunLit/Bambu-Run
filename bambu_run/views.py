from datetime import timedelta, datetime
from django.views.generic import TemplateView, View, ListView, CreateView, UpdateView, DetailView, DeleteView
from django.contrib.auth.mixins import LoginRequiredMixin
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseBadRequest, JsonResponse
from django.urls import reverse, reverse_lazy
from django.utils.http import url_has_allowed_host_and_scheme
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Case, F, OrderBy, ProtectedError, Q, QuerySet, Sum, Value, When, Window
from django.db.models.functions import Lag, Lower, NullIf
from typing import Any, Dict, List, Optional, Tuple
import json
import zoneinfo

from . import spotlight, stock
from .conf import app_settings
from .models import Printer, PrinterMetrics, Filament, FilamentColor, FilamentType, FilamentSnapshot, PrintJob, FilamentUsage, Hotend, FilamentStock, SpotlightChart, StockChange
from .forms import (
    FilamentForm, FilamentColorForm, FilamentTypeForm, SpotlightChartForm, StockAddForm, apply_stock_changes,
)
from .spotlight_data import FilamentData

# Every field the chart serializers read must be listed here. A field that is
# accessed but missing triggers a deferred-field load — one extra SELECT per row,
# which turns a single-query page into thousands.
_METRICS_API_FIELDS = [
    'id', 'device_id', 'timestamp',
    'nozzle_temp', 'nozzle_target_temp',
    'nozzle_temp_left', 'nozzle_target_temp_left',
    'bed_temp', 'bed_target_temp',
    'print_percent', 'cooling_fan_speed', 'heatbreak_fan_speed',
    'wifi_signal_dbm', 'ams_humidity_raw', 'ams_temp',
    'layer_num', 'total_layer_num',
    'gcode_state', 'print_type', 'subtask_name',
    'external_spool',
]
# 24h at the collector's 30s cadence is ~2800 readings, and every one of them
# also drags in ~9 FilamentSnapshot rows — that snapshot fetch, not the metrics
# query, is what dominated the dashboard's load time (measured: 2.09s of context
# building and a 410 KB payload at 3000). 1440 caps the series at roughly one
# point per minute over a day, which is finer than any chart can resolve on
# screen, and cuts both the server time and the payload by ~4x.
_MAX_CHART_POINTS = 1440
# Fallback window for requests that don't specify a full date range. Without it a
# bare API call scans the entire metrics table.
_DEFAULT_WINDOW = timedelta(hours=24)
# Stands for "no earlier reading" where a percentage is compared to the one before it
_NO_READING = -1000
PERCENT = 100
GRAMS_PER_KILOGRAM = 1000


def resolve_printer_from_request(pk):
    """Resolve which Printer a dashboard/API view should show.

    `pk` given (URL kwarg) -> that exact printer, 404 if missing/inactive.
    `pk` omitted -> first active printer (today's single-printer default behavior).

    Both paths go through `Printer.objects`, which is category-scoped, so a
    non-printer row sharing `infrastructure_device` (a NAS, a router) can never be
    resolved as "the printer" — even when no active printer exists.
    """
    if pk is not None:
        return get_object_or_404(Printer, pk=pk, is_active=True)
    return Printer.objects.filter(is_active=True).first()


def sample_metrics(metrics_list, max_points=None):
    """Evenly thin a metrics list to at most `max_points`, always keeping the last
    reading — the stat cards are built from it."""
    max_points = max_points or _MAX_CHART_POINTS
    total = len(metrics_list)
    if total <= max_points:
        return metrics_list
    step = (total // max_points) + 1
    sampled = metrics_list[::step]
    if sampled[-1] is not metrics_list[-1]:
        sampled.append(metrics_list[-1])
    return sampled


def fetch_snapshots_by_metric(metrics_list):
    """Load filament snapshots for exactly the metrics we're serializing.

    Beats `prefetch_related` on the unsampled queryset, which pulls a snapshot row
    for every metric in the window (~25k rows for 24h) including the ones sampling
    just discarded.
    """
    if not metrics_list:
        return {}
    snapshots_by_metric = {}
    for snap in FilamentSnapshot.objects.filter(
        printer_metric_id__in=[m.id for m in metrics_list]
    ):
        snapshots_by_metric.setdefault(snap.printer_metric_id, []).append(snap)
    return snapshots_by_metric


class PrinterDashboardView(LoginRequiredMixin, TemplateView):
    template_name = "bambu_run/printer_dashboard.html"

    def _get_date_range(self, request):
        """Return (start_dt, end_dt) for the dashboard query. Override for custom date logic."""
        time_24h_ago = timezone.now() - timedelta(hours=24)
        return time_24h_ago, None  # None means "now"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['bambu_run_base_template'] = app_settings.BASE_TEMPLATE

        all_printers = Printer.objects.filter(is_active=True)
        context["all_printers"] = all_printers
        # Shown even with a single printer — hints that multi-printer support exists.
        context["show_printer_switcher"] = all_printers.exists()

        try:
            printer_device = resolve_printer_from_request(self.kwargs.get("pk"))
            if not printer_device:
                context["error"] = (
                    "No 3D printer device found. Please run bambu_collector first."
                )
                return context
        except Http404:
            raise
        except Exception as e:
            context["error"] = f"Error loading printer device: {str(e)}"
            return context

        tz = zoneinfo.ZoneInfo(app_settings.TIMEZONE)

        # Get date range (overridable by subclasses)
        start_dt, end_dt = self._get_date_range(self.request)
        query = PrinterMetrics.objects.filter(
            device=printer_device, timestamp__gte=start_dt
        )
        if end_dt:
            query = query.filter(timestamp__lte=end_dt)

        # Chart series only need the columns the serializer below reads, and only
        # as many points as a chart can render. Fetching every column (including
        # the large JSON blobs) for every row is what made this page slow.
        metrics = sample_metrics(
            list(query.only(*_METRICS_API_FIELDS).order_by("timestamp"))
        )
        snapshots_by_metric = fetch_snapshots_by_metric(metrics)

        # The stat cards read far more fields than the charts do, so the latest
        # reading is fetched separately as a full instance rather than deferring
        # (a deferred field on a sampled row costs an extra query per access).
        latest_metric = (
            query.prefetch_related('filament_snapshots__filament')
            .order_by("-timestamp")
            .first()
        )

        printer_data_json = {
            "timestamps": [
                m.timestamp.astimezone(tz).strftime("%H:%M") for m in metrics
            ],
            "dates": [
                m.timestamp.astimezone(tz).strftime("%Y-%m-%d") for m in metrics
            ],
            "nozzle_temp": [
                float(m.nozzle_temp) if m.nozzle_temp else None for m in metrics
            ],
            "nozzle_target_temp": [
                float(m.nozzle_target_temp) if m.nozzle_target_temp else None
                for m in metrics
            ],
            "nozzle_temp_left": [
                float(m.nozzle_temp_left) if m.nozzle_temp_left is not None else None
                for m in metrics
            ],
            "nozzle_target_temp_left": [
                float(m.nozzle_target_temp_left) if m.nozzle_target_temp_left is not None else None
                for m in metrics
            ],
            "bed_temp": [float(m.bed_temp) if m.bed_temp else None for m in metrics],
            "bed_target_temp": [
                float(m.bed_target_temp) if m.bed_target_temp else None for m in metrics
            ],
            "print_percent": [
                m.print_percent if m.print_percent else 0 for m in metrics
            ],
            "print_type": [m.print_type for m in metrics],
            "gcode_state": [m.gcode_state for m in metrics],
            "cooling_fan_speed": [
                m.cooling_fan_speed if m.cooling_fan_speed else 0 for m in metrics
            ],
            "heatbreak_fan_speed": [
                m.heatbreak_fan_speed if m.heatbreak_fan_speed else 0 for m in metrics
            ],
            "wifi_signal_dbm": [
                m.wifi_signal_dbm if m.wifi_signal_dbm else None for m in metrics
            ],
            "ams_humidity_raw": [
                m.ams_humidity_raw if m.ams_humidity_raw else None for m in metrics
            ],
            "ams_temp": [
                float(m.ams_temp) if m.ams_temp else None for m in metrics
            ],
            "layer_num": [
                m.layer_num if m.layer_num else 0 for m in metrics
            ],
            "total_layer_num": [
                m.total_layer_num if m.total_layer_num else 0 for m in metrics
            ],
            "filament_timeline": self._prepare_filament_timeline(
                metrics, snapshots_by_metric
            ),
        }

        stats = {}
        if latest_metric:
            filaments_list = []
            try:
                # `.all()` (not `.select_related()`) so the prefetch cache is used
                filament_snapshots = latest_metric.filament_snapshots.all()
                for snapshot in filament_snapshots:
                    filament_dict = {
                        'tray_id': snapshot.tray_id,
                        'type': snapshot.type or 'Unknown',
                        'brand': snapshot.sub_type or 'Unknown',
                        'color': snapshot.color or 'FFFFFFFF',
                        'remain_percent': snapshot.remain_percent or 0,
                        'ams_unit_id': snapshot.ams_unit_id,
                        'ams_type': snapshot.ams_type or '',
                    }
                    if snapshot.filament:
                        filament_dict['color_name'] = snapshot.filament.color
                        filament_dict['filament_pk'] = snapshot.filament.pk
                        filament_dict['is_transparent'] = snapshot.filament.is_transparent
                    filaments_list.append(filament_dict)
            except Exception:
                filaments_list = []

            # Build a lookup from unit_id → AMS unit metadata (humidity, temp, info code)
            # first so we can enrich blank ams_type values derived from old snapshots.
            units_meta = {
                u.get('unit_id'): u for u in (latest_metric.ams_units or [])
            }

            # Distinct AMS units in this snapshot. ams_type stored on FilamentSnapshot
            # may be blank for rows written before the multi-AMS deploy — fall back to
            # re-deriving from the unit's info code so labels always show correctly.
            from .models import ams_type_from_info as _ams_type_from_info
            seen_units = {}
            for f in filaments_list:
                uid = f.get('ams_unit_id')
                if uid is not None and uid not in seen_units:
                    label = f.get('ams_type') or ''
                    if not label:
                        unit_meta = units_meta.get(str(uid), {})
                        label = _ams_type_from_info(unit_meta.get('info', ''))
                    seen_units[uid] = label
            ams_units_list = [
                {'ams_unit_id': uid, 'ams_type': label}
                for uid, label in sorted(seen_units.items())
            ]

            ams_groups = []
            ungrouped = [f for f in filaments_list if f.get('ams_unit_id') is None]
            if ungrouped:
                ams_groups.append({
                    'unit_id': None,
                    'ams_type': '',
                    'label': 'AMS',
                    'humidity': None,
                    'temp': None,
                    'filaments': ungrouped,
                })
            for uid, label in sorted(seen_units.items()):
                unit_meta = units_meta.get(str(uid), {})
                ams_groups.append({
                    'unit_id': uid,
                    'ams_type': label,
                    'label': f"{label or 'AMS'} (Unit {uid})",
                    'humidity': unit_meta.get('humidity'),
                    'temp': unit_meta.get('temp'),
                    'filaments': [f for f in filaments_list if f.get('ams_unit_id') == uid],
                })

            subtask_name = latest_metric.subtask_name or "No active print"
            # Look up active PrintJob for a better display name (cloud design_title)
            job_display_name = subtask_name
            if latest_metric.subtask_name:
                active_job = (
                    PrintJob.objects.filter(
                        device=printer_device,
                        project_name=latest_metric.subtask_name,
                        end_time__isnull=True,
                    ).select_related('cloud_task').first()
                    or PrintJob.objects.filter(
                        device=printer_device,
                        project_name=latest_metric.subtask_name,
                    ).select_related('cloud_task').order_by('-start_time').first()
                )
                if active_job:
                    job_display_name = active_job.display_name

            stats = {
                "nozzle_temp": float(latest_metric.nozzle_temp) if latest_metric.nozzle_temp else 0,
                "nozzle_target_temp": float(latest_metric.nozzle_target_temp) if latest_metric.nozzle_target_temp else 0,
                "nozzle_diameter": float(latest_metric.nozzle_diameter) if latest_metric.nozzle_diameter else None,
                "nozzle_type": latest_metric.nozzle_type or "",
                "nozzle_temp_left": float(latest_metric.nozzle_temp_left) if latest_metric.nozzle_temp_left is not None else None,
                "nozzle_target_temp_left": float(latest_metric.nozzle_target_temp_left) if latest_metric.nozzle_target_temp_left is not None else None,
                "nozzle_diameter_left": float(latest_metric.nozzle_diameter_left) if latest_metric.nozzle_diameter_left is not None else None,
                "nozzle_type_left": latest_metric.nozzle_type_left or "",
                "is_dual_nozzle": latest_metric.nozzle_temp_left is not None,
                "bed_temp": float(latest_metric.bed_temp) if latest_metric.bed_temp else 0,
                "chamber_temp": float(latest_metric.chamber_temp) if latest_metric.chamber_temp else 0,
                "print_percent": latest_metric.print_percent or 0,
                "gcode_state": latest_metric.gcode_state or "Unknown",
                "print_type": latest_metric.print_type or "idle",
                "subtask_name": subtask_name,
                "job_display_name": job_display_name,
                "chamber_light": latest_metric.chamber_light or "unknown",
                "ams_temp": float(latest_metric.ams_temp) if latest_metric.ams_temp else None,
                "ams_humidity": latest_metric.ams_humidity,
                "filaments": filaments_list,
                "ams_units": ams_units_list,
                "ams_groups": ams_groups,
                "hotends": list(
                    Hotend.objects.filter(printer=printer_device)
                    .order_by('-is_toolhead', 'slot_number', 'serial_number')
                ),
                # Nozzle positions with no induction chip (no stable serial number to
                # key a Hotend registry row on, e.g. H2C's fixed left nozzle) — shown
                # read-only from the latest poll, not persisted/historical. Entries with
                # no readable type/diameter at all (i.e. genuinely nothing there) are
                # dropped rather than shown as an empty placeholder.
                "nozzle_positions": [
                    h for h in (latest_metric.nozzle_info or [])
                    if h.get('is_empty') and (h.get('nozzle_type') or h.get('diameter'))
                ],
                "external_spool": latest_metric.external_spool or {},
                "timestamp": latest_metric.timestamp.astimezone(tz).strftime("%Y-%m-%d %H:%M:%S"),
            }

        project_markers = self._calculate_project_markers(metrics, tz, printer_device)
        printer_data_json["project_markers"] = project_markers

        context["printer_device"] = printer_device
        context["device_name"] = printer_device.name
        context["stats"] = stats
        context["metrics_count"] = len(metrics)
        context["printer_data_json"] = json.dumps(printer_data_json)

        return context

    def _calculate_project_markers(self, metrics, timezone_info, device):
        """Calculate where print jobs start and end, using cloud design_title when available."""
        if not metrics:
            return []

        # Build a lookup: subtask_name -> display_name from PrintJobs in this time window
        window_start = metrics[0].timestamp
        window_end = metrics[-1].timestamp
        jobs_qs = PrintJob.objects.filter(
            device=device,
            start_time__gte=window_start - timedelta(minutes=5),
            start_time__lte=window_end + timedelta(minutes=5),
        ).select_related('cloud_task')
        # Map project_name (= subtask_name) -> best display name
        subtask_to_display = {}
        for job in jobs_qs:
            subtask_to_display[job.project_name] = job.display_name

        markers = []
        current_job = None
        last_state = None

        for idx, metric in enumerate(metrics):
            subtask = metric.subtask_name
            gcode_state = metric.gcode_state

            is_printing = gcode_state not in ['FINISH', 'IDLE', None, '']

            if subtask and subtask != current_job and is_printing:
                display = subtask_to_display.get(subtask, subtask)
                markers.append({
                    'type': 'start',
                    'index': idx,
                    'timestamp': metric.timestamp.astimezone(timezone_info).isoformat(),
                    'project_name': display,
                })
                current_job = subtask
                last_state = gcode_state

            elif current_job and last_state and last_state not in ['FINISH', 'IDLE'] and gcode_state in ['FINISH', 'IDLE']:
                display = subtask_to_display.get(current_job, current_job)
                markers.append({
                    'type': 'end',
                    'index': idx,
                    'timestamp': metric.timestamp.astimezone(timezone_info).isoformat(),
                    'project_name': display,
                })
                current_job = None

            last_state = gcode_state

        return markers

    def _prepare_filament_timeline(self, metrics, snapshots_by_metric):
        """Prepare filament data organized by unique filament configurations.

        Snapshots are passed in pre-grouped by metric id; reading them off each
        metric instance instead would issue one query per point.
        """
        filament_data = {}
        total_points = len(metrics)

        for idx, metric in enumerate(metrics):
            for snapshot in snapshots_by_metric.get(metric.id, []):
                tray_id = snapshot.tray_id
                ams_unit_id = snapshot.ams_unit_id
                ams_type = snapshot.ams_type or ''
                fil_type = snapshot.type or 'Unknown'
                fil_sub_type = snapshot.sub_type or 'Unknown'
                fil_color = snapshot.color or 'FFFFFFFF'

                unique_key = f"{ams_unit_id}_{tray_id}_{fil_type}_{fil_sub_type}_{fil_color}"

                if unique_key not in filament_data:
                    filament_data[unique_key] = {
                        'tray_id': tray_id,
                        'ams_unit_id': ams_unit_id,
                        'ams_type': ams_type,
                        'type': fil_type,
                        'brand': fil_sub_type,
                        'color': fil_color,
                        'remain_data': [None] * total_points,
                        'start_idx': idx,
                    }

                remain_percent = snapshot.remain_percent or 0
                filament_data[unique_key]['remain_data'][idx] = remain_percent

        for idx, metric in enumerate(metrics):
            external = metric.external_spool or {}
            if external.get('type'):
                fil_type = external.get('type', 'Unknown')
                fil_color = external.get('color', '161616FF')
                unique_key = f"External_{fil_type}_{fil_color}"

                if unique_key not in filament_data:
                    filament_data[unique_key] = {
                        'tray_id': 'External',
                        'type': fil_type,
                        'brand': 'External',
                        'color': fil_color,
                        'remain_data': [None] * total_points,
                        'start_idx': idx,
                    }

                remain_percent = external.get('remain', 0)
                filament_data[unique_key]['remain_data'][idx] = remain_percent

        return filament_data


class PrinterDataAPIView(LoginRequiredMixin, View):
    """API endpoint for dynamic printer chart updates"""

    def get(self, request, pk=None):
        start_date = request.GET.get("start_date")
        end_date = request.GET.get("end_date")
        start_time = request.GET.get("start_time", "00:00")
        end_time = request.GET.get("end_time", "23:59")

        try:
            if pk is not None:
                printer_device = Printer.objects.filter(pk=pk, is_active=True).first()
                if not printer_device:
                    return JsonResponse({"error": "Printer not found"}, status=404)
            else:
                printer_device = Printer.objects.filter(is_active=True).first()
                if not printer_device:
                    return JsonResponse({"error": "No printer device found"}, status=404)

            tz = zoneinfo.ZoneInfo(app_settings.TIMEZONE)

            # Stage A: only() + step calculation
            query = (
                PrinterMetrics.objects
                .filter(device=printer_device)
                .only(*_METRICS_API_FIELDS)
            )

            # Both bounds are always applied. A missing bound falls back to a 24h
            # window rather than being left open — an unbounded range would scan
            # every metric ever recorded.
            def _parse(date_str, time_str):
                return datetime.strptime(
                    f"{date_str} {time_str}", "%Y-%m-%d %H:%M"
                ).replace(tzinfo=tz)

            end_dt = _parse(end_date, end_time) if end_date else timezone.now()
            start_dt = _parse(start_date, start_time) if start_date else end_dt - _DEFAULT_WINDOW
            query = query.filter(timestamp__gte=start_dt, timestamp__lte=end_dt)

            # Stage B: single DB round-trip, downsample in Python
            metrics_list = sample_metrics(list(query.order_by("timestamp")))

            total_points = len(metrics_list)

            # Stage C: targeted snapshot fetch (only sampled IDs)
            snapshots_by_metric = fetch_snapshots_by_metric(metrics_list)

            # Stage D: single-pass serialization
            timestamps = []
            timestamps_iso = []
            dates = []
            nozzle_temp = []
            nozzle_target_temp = []
            nozzle_temp_left = []
            nozzle_target_temp_left = []
            bed_temp = []
            bed_target_temp = []
            print_percent = []
            cooling_fan_speed = []
            heatbreak_fan_speed = []
            wifi_signal_dbm = []
            ams_humidity_raw = []
            ams_temp = []
            layer_num = []
            total_layer_num = []
            gcode_state = []
            print_type = []
            subtask_name = []

            project_markers = []
            current_job = None
            last_state = None

            filament_data = {}

            for idx, m in enumerate(metrics_list):
                ts = m.timestamp.astimezone(tz)
                timestamps.append(ts.strftime('%H:%M'))
                timestamps_iso.append(ts.isoformat())
                dates.append(ts.strftime('%Y-%m-%d'))
                nozzle_temp.append(float(m.nozzle_temp) if m.nozzle_temp else None)
                nozzle_target_temp.append(float(m.nozzle_target_temp) if m.nozzle_target_temp else None)
                nozzle_temp_left.append(float(m.nozzle_temp_left) if m.nozzle_temp_left is not None else None)
                nozzle_target_temp_left.append(float(m.nozzle_target_temp_left) if m.nozzle_target_temp_left is not None else None)
                bed_temp.append(float(m.bed_temp) if m.bed_temp else None)
                bed_target_temp.append(float(m.bed_target_temp) if m.bed_target_temp else None)
                print_percent.append(m.print_percent if m.print_percent else 0)
                cooling_fan_speed.append(m.cooling_fan_speed if m.cooling_fan_speed else 0)
                heatbreak_fan_speed.append(m.heatbreak_fan_speed if m.heatbreak_fan_speed else 0)
                wifi_signal_dbm.append(m.wifi_signal_dbm if m.wifi_signal_dbm else None)
                ams_humidity_raw.append(m.ams_humidity_raw if m.ams_humidity_raw else None)
                ams_temp.append(float(m.ams_temp) if m.ams_temp else None)
                layer_num.append(m.layer_num if m.layer_num else 0)
                total_layer_num.append(m.total_layer_num if m.total_layer_num else 0)
                gcode_state.append(m.gcode_state)
                print_type.append(m.print_type)
                subtask_name.append(m.subtask_name)

                # Project marker detection (inline)
                subtask = m.subtask_name
                gs = m.gcode_state
                is_printing = gs not in ['FINISH', 'IDLE', None, '']
                if subtask and subtask != current_job and is_printing:
                    project_markers.append({
                        'type': 'start',
                        'index': idx,
                        'timestamp': ts.isoformat(),
                        'project_name': subtask,
                    })
                    current_job = subtask
                    last_state = gs
                elif current_job and last_state and last_state not in ['FINISH', 'IDLE'] and gs in ['FINISH', 'IDLE']:
                    project_markers.append({
                        'type': 'end',
                        'index': idx,
                        'timestamp': ts.isoformat(),
                        'project_name': current_job,
                    })
                    current_job = None
                last_state = gs

                # Filament timeline (inline)
                for snap in snapshots_by_metric.get(m.id, []):
                    tray_id = snap.tray_id
                    fil_type = snap.type or 'Unknown'
                    fil_sub_type = snap.sub_type or 'Unknown'
                    fil_color = snap.color or 'FFFFFFFF'
                    unique_key = f"{tray_id}_{fil_type}_{fil_sub_type}_{fil_color}"
                    if unique_key not in filament_data:
                        filament_data[unique_key] = {
                            'tray_id': tray_id,
                            'type': fil_type,
                            'brand': fil_sub_type,
                            'color': fil_color,
                            'remain_data': [None] * total_points,
                            'start_idx': idx,
                        }
                    filament_data[unique_key]['remain_data'][idx] = snap.remain_percent or 0

                external = m.external_spool or {}
                if external.get('type'):
                    fil_type = external.get('type', 'Unknown')
                    fil_color = external.get('color', '161616FF')
                    unique_key = f"External_{fil_type}_{fil_color}"
                    if unique_key not in filament_data:
                        filament_data[unique_key] = {
                            'tray_id': 'External',
                            'type': fil_type,
                            'brand': 'External',
                            'color': fil_color,
                            'remain_data': [None] * total_points,
                            'start_idx': idx,
                        }
                    filament_data[unique_key]['remain_data'][idx] = external.get('remain', 0)

            data = {
                "timestamps": timestamps,
                "timestamps_iso": timestamps_iso,
                "dates": dates,
                "nozzle_temp": nozzle_temp,
                "nozzle_target_temp": nozzle_target_temp,
                "nozzle_temp_left": nozzle_temp_left,
                "nozzle_target_temp_left": nozzle_target_temp_left,
                "bed_temp": bed_temp,
                "bed_target_temp": bed_target_temp,
                "print_percent": print_percent,
                "cooling_fan_speed": cooling_fan_speed,
                "heatbreak_fan_speed": heatbreak_fan_speed,
                "wifi_signal_dbm": wifi_signal_dbm,
                "ams_humidity_raw": ams_humidity_raw,
                "ams_temp": ams_temp,
                "layer_num": layer_num,
                "total_layer_num": total_layer_num,
                "gcode_state": gcode_state,
                "print_type": print_type,
                "subtask_name": subtask_name,
                "project_markers": project_markers,
                "filament_timeline": filament_data,
            }

            return JsonResponse(data)

        except Exception as e:
            import traceback
            traceback.print_exc()
            return JsonResponse({"error": str(e)}, status=500)


class FilamentUsageDataAPIView(LoginRequiredMixin, View):
    """
    What was left on a spool over time, for its usage chart.

    A spool is read every 30 seconds but rarely changes, so only the changes are sent, plus the last reading. Readings
    are stored in time order, so their period is a range of ids: that needs no look at the big metrics table.
    """

    def get(self, request: HttpRequest, pk: int) -> JsonResponse:
        filament = Filament.objects.filter(pk=pk).first()
        if filament is None:
            return JsonResponse({"error": "Filament not found"}, status=404)
        try:
            start, end = self._get_period()
        except ValueError:
            return JsonResponse({"error": "Dates must look like 2026-12-31, and times like 23:59"}, status=400)

        readings = filament.usage_snapshots.filter(remain_percent__isnull=False).order_by('printer_metric_id')
        is_fallback = False
        if start is None and end is None:
            start = timezone.now() - _DEFAULT_WINDOW
            last = readings.values_list('printer_metric_id', 'printer_metric__timestamp').last()
            is_fallback = last is not None and last[1] < start
            if is_fallback:
                start = last[1] - _DEFAULT_WINDOW

        points = self._get_changes(self._filter_period(readings, start, end))
        tz = zoneinfo.ZoneInfo(app_settings.TIMEZONE)
        times = dict(PrinterMetrics.objects.filter(pk__in=[pk for pk, _ in points]).values_list('pk', 'timestamp'))
        return JsonResponse({
            "timestamps": [times[pk].astimezone(tz).strftime('%Y-%m-%d %H:%M') for pk, _ in points],
            "remaining": [max(percent, 0) for _, percent in points],
            "fallback_used": is_fallback,
        })

    def _get_period(self) -> Tuple[Optional[datetime], Optional[datetime]]:
        """Return the start and end asked for. Raise ``ValueError`` if one is not a date and time."""
        tz = zoneinfo.ZoneInfo(app_settings.TIMEZONE)

        def parse(name: str, default_time: str) -> Optional[datetime]:
            day = self.request.GET.get(f'{name}_date')
            clock = self.request.GET.get(f'{name}_time') or default_time
            return datetime.strptime(f'{day} {clock}', '%Y-%m-%d %H:%M').replace(tzinfo=tz) if day else None

        return parse('start', '00:00'), parse('end', '23:59')

    @staticmethod
    def _filter_period(readings: QuerySet, start: Optional[datetime], end: Optional[datetime]) -> QuerySet:
        metrics = PrinterMetrics.objects.order_by('timestamp', 'pk')
        if start:
            first = metrics.filter(timestamp__gte=start).values_list('pk', flat=True).first()
            readings = readings.filter(printer_metric_id__gte=first) if first else readings.none()
        if end:
            last = metrics.filter(timestamp__lte=end).values_list('pk', flat=True).last()
            readings = readings.filter(printer_metric_id__lte=last) if last else readings.none()
        return readings

    @staticmethod
    def _get_changes(readings: QuerySet) -> List[Tuple[int, int]]:
        """Return (metric id, percent) where the percentage changed, and for the last reading."""
        previous = Window(Lag('remain_percent', default=_NO_READING), order_by=F('printer_metric_id').asc())
        fields = ('printer_metric_id', 'remain_percent')
        changes = readings.annotate(previous=previous).exclude(previous=F('remain_percent'))
        points = sample_metrics(list(changes.values_list(*fields)))
        last = readings.values_list(*fields).last()
        return points + [last] if last and points[-1] != last else points


# ==================== Filament CRUD Views ====================

class FilamentListView(LoginRequiredMixin, ListView):
    model = Filament
    template_name = 'bambu_run/filament_list.html'
    context_object_name = 'filaments'
    paginate_by = 20
    PAGE_SIZES = {'20': 20, '50': 50, '100': 100, 'all': None}
    #: Column header, sort name, and the fields to sort by
    COLUMNS = [
        ('SN', 'sn', ['tray_uuid']),
        ('Color', 'color', [Lower('color')]),
        ('Brand', 'brand', [Lower('brand')]),
        ('Type', 'type', [Lower('type')]),
        ('Sub Type', 'sub_type', [Lower(NullIf('sub_type', Value('')))]),
        ('Remaining', 'remaining', ['remaining_percent']),
        ('Location', 'location', [
            Case(When(is_loaded_in_ams=True, then=F('ams_unit_id'))),
            Case(When(is_loaded_in_ams=True, then=F('current_tray_id'))),
        ]),
        ('Added', 'created_by', ['created_by']),
        ('Last Used', 'last_used', ['last_used', 'last_loaded_date']),
    ]
    DEFAULT_SORT = ('last_used', True)
    PAGE_SIZE_COOKIE = 'bambu_run_spools_per_page'
    PAGE_SIZE_COOKIE_AGE = 365 * 24 * 60 * 60

    def get(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        """Show the list, and remember a newly chosen page size in the browser."""
        response = super().get(request, *args, **kwargs)
        chosen = request.GET.get('per_page')
        if chosen in self.PAGE_SIZES:
            response.set_cookie(
                self.PAGE_SIZE_COOKIE, chosen, max_age=self.PAGE_SIZE_COOKIE_AGE, samesite='Lax', httponly=True)
        return response

    def _get_page_size(self) -> str:
        """Return the size chosen now, else the remembered one, else the default."""
        choices = (self.request.GET.get('per_page'), self.request.COOKIES.get(self.PAGE_SIZE_COOKIE))
        return next((choice for choice in choices if choice in self.PAGE_SIZES), str(self.paginate_by))

    def get_paginate_by(self, queryset: QuerySet) -> Optional[int]:
        return self.PAGE_SIZES.get(self._get_page_size(), self.paginate_by)

    def _get_filter_query(self, *without: str) -> str:
        """Return the active filters as "type=PLA&", to put in front of another parameter."""
        query = self.request.GET.copy()
        for name in ('page', 'per_page', *without):
            query.pop(name, None)
        return f'{query.urlencode()}&' if query else ''

    def _get_sort(self) -> Tuple[str, bool]:
        """Return the chosen column and whether it is descending."""
        chosen = self.request.GET.get('sort', '')
        is_descending = chosen.startswith('-')
        name = chosen[1:] if is_descending else chosen
        return (name, is_descending) if name in [sort for _, sort, _ in self.COLUMNS] else self.DEFAULT_SORT

    def _get_columns(self) -> List[Dict[str, Any]]:
        """Describe the column headers: clicking one sorts by it, clicking it again flips the order."""
        sorted_by, is_descending = self._get_sort()
        query = self._get_filter_query('sort')
        return [
            {
                'label': label,
                'is_sorted': name == sorted_by,
                'is_descending': is_descending,
                'query': f"{query}sort={'-' if name == sorted_by and not is_descending else ''}{name}",
            }
            for label, name, _ in self.COLUMNS
        ]

    def get_ordering(self) -> List[OrderBy]:
        """Sort by the chosen column. Spools without a value always come last."""
        sorted_by, is_descending = self._get_sort()
        fields = next(fields for _, name, fields in self.COLUMNS if name == sorted_by)
        expressions = [F(field) if isinstance(field, str) else field for field in fields]
        return [OrderBy(field, descending=is_descending, nulls_last=True) for field in expressions] + [F('pk').asc()]

    def get_queryset(self):
        queryset = Filament.objects.order_by(*self.get_ordering())

        filament_type = self.request.GET.get('type')
        if filament_type:
            queryset = queryset.filter(type=filament_type)

        loaded = self.request.GET.get('loaded')
        if loaded == 'yes':
            queryset = queryset.filter(is_loaded_in_ams=True)
        elif loaded == 'no':
            queryset = queryset.filter(is_loaded_in_ams=False)
        elif loaded == 'depleted':
            queryset = queryset.filter(depleted_at__isnull=False)
        elif loaded == 'low':
            queryset = queryset.filter(Filament.IS_LOW)
        elif loaded == 'empty':
            queryset = queryset.filter(Filament.IS_EMPTY)

        ams_type = self.request.GET.get('ams_type')
        if ams_type:
            queryset = queryset.filter(ams_type=ams_type)

        search = self.request.GET.get('search')
        if search:
            queryset = queryset.filter(
                Q(brand__icontains=search) |
                Q(color__icontains=search) |
                Q(type__icontains=search)
            )

        return queryset

    @staticmethod
    def _get_kilograms_left() -> float:
        """Add up what is left on all spools in use. A spool without a known weight or percentage adds nothing."""
        spools = Filament.objects.filter(depleted_at=None, remaining_percent__gt=0)
        percent_grams = spools.aggregate(total=Sum(F('initial_weight_grams') * F('remaining_percent')))['total'] or 0
        return percent_grams / PERCENT / GRAMS_PER_KILOGRAM

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['bambu_run_base_template'] = app_settings.BASE_TEMPLATE
        context['page_sizes'] = list(self.PAGE_SIZES)
        context['page_size'] = self._get_page_size()
        context['columns'] = self._get_columns()
        context['sort'] = self.request.GET.get('sort', '')
        context['filter_query'] = self._get_filter_query()
        context['total_spools'] = Filament.objects.count()
        context['loaded_spools'] = Filament.objects.filter(is_loaded_in_ams=True).count()
        context['low_filaments'] = Filament.objects.filter(Filament.IS_LOW).count()
        context['empty_spools'] = Filament.objects.filter(Filament.IS_EMPTY).count()
        context['kilograms_left'] = self._get_kilograms_left()
        context['filament_types'] = sorted(
            set(Filament.objects.exclude(type__isnull=True).exclude(type='').values_list('type', flat=True))
        )
        context['ams_type_choices'] = sorted(
            set(
                Filament.objects.exclude(ams_type='').values_list('ams_type', flat=True)
            )
        )
        return context


def _filament_type_map():
    """Return a JSON-serialisable dict mapping FilamentType pk → {type, sub_type, brand}."""
    return {
        str(ft.pk): {'type': ft.type, 'sub_type': ft.sub_type or '', 'brand': ft.brand}
        for ft in FilamentType.objects.all()
    }


class FilamentCreateView(LoginRequiredMixin, CreateView):
    model = Filament
    form_class = FilamentForm
    template_name = 'bambu_run/filament_form.html'
    success_url = reverse_lazy('bambu_run:filament_list')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['bambu_run_base_template'] = app_settings.BASE_TEMPLATE
        context['filament_type_map'] = json.dumps(_filament_type_map())
        return context

    def form_valid(self, form):
        messages.success(self.request, f'Filament spool "{form.instance}" added successfully!')
        return super().form_valid(form)


class FilamentUpdateView(LoginRequiredMixin, UpdateView):
    model = Filament
    form_class = FilamentForm
    template_name = 'bambu_run/filament_form.html'
    success_url = reverse_lazy('bambu_run:filament_list')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['bambu_run_base_template'] = app_settings.BASE_TEMPLATE
        context['filament_type_map'] = json.dumps(_filament_type_map())
        return context

    def form_valid(self, form):
        messages.success(self.request, f'Filament spool "{form.instance}" updated successfully!')
        return super().form_valid(form)


class FilamentDeleteView(LoginRequiredMixin, DeleteView):
    model = Filament
    template_name = 'bambu_run/filament_confirm_delete.html'
    success_url = reverse_lazy('bambu_run:filament_list')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['bambu_run_base_template'] = app_settings.BASE_TEMPLATE
        return context

    def delete(self, request, *args, **kwargs):
        filament = self.get_object()
        messages.success(self.request, f'Filament spool "{filament}" has been deleted.')
        return super().delete(request, *args, **kwargs)


class FilamentDepleteView(LoginRequiredMixin, View):
    """Mark a spool as empty, or take the mark off again. The amount the printer reports stays as it is."""

    http_method_names = ['post']

    def post(self, request: HttpRequest, pk: int) -> HttpResponse:
        depleted = request.POST.get('depleted')
        if depleted not in ('0', '1'):
            return HttpResponseBadRequest('depleted must be 0 or 1')
        spool = get_object_or_404(Filament, pk=pk)
        if spool.is_depleted != (depleted == '1'):
            # update() leaves the other fields alone, because the collector may be saving this spool right now
            Filament.objects.filter(pk=pk).update(depleted_at=timezone.now() if depleted == '1' else None)
        return redirect(f'{self._get_return_url()}#spool-{pk}')

    def _get_return_url(self) -> str:
        """Return the page the button was pressed on, as long as it is on this site."""
        page = self.request.POST.get('next', '')
        if url_has_allowed_host_and_scheme(page, {self.request.get_host()}, self.request.is_secure()):
            return page
        return reverse('bambu_run:filament_list')


class FilamentDetailView(LoginRequiredMixin, DetailView):
    model = Filament
    template_name = 'bambu_run/filament_detail.html'
    context_object_name = 'filament'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['bambu_run_base_template'] = app_settings.BASE_TEMPLATE
        filament = self.object

        context['print_usages'] = filament.print_usages.select_related('print_job__cloud_task').order_by('-print_job__start_time')[:20]

        total_consumed = filament.print_usages.aggregate(
            total=Sum('consumed_percent')
        )['total'] or 0
        context['total_consumed_percent'] = total_consumed

        return context


# ==================== Stock Views ====================

class StockListView(LoginRequiredMixin, TemplateView):
    """Every product the user owns: sealed boxes next to opened spools"""

    template_name = 'bambu_run/stock_list.html'
    RECENT_CHANGES = 10
    #: Sort name and header. The page sorts by itself, so unsaved changes survive it.
    COLUMNS = [
        ('product', 'Product'), ('sealed', 'Sealed'), ('opened', 'Opened'), ('total', 'Total'),
    ]

    def can_edit_stock(self) -> bool:
        """Whether to show the controls. Override it in projects that have read-only users."""
        return True

    def get_context_data(self, **kwargs: Any) -> Dict[str, Any]:
        context = super().get_context_data(**kwargs)
        products = stock.list_products()
        can_edit = self.can_edit_stock()
        context.update({
            'bambu_run_base_template': app_settings.BASE_TEMPLATE,
            'can_edit_stock': can_edit,
            'default_brand': app_settings.AUTO_CREATE_BRAND,
            'products': products,
            'columns': self.COLUMNS,
            'total_sealed': sum(product.sealed for product in products),
            'total_opened': sum(product.opened for product in products),
            'total_running_out': sum(product.is_running_out for product in products),
            'filament_types': sorted({product.type for product in products}),
            'changes': self._get_changes(),
            'questions': self._get_questions(),
            'product_options': stock.product_options() if can_edit else [],
            'existing_types': FilamentType.objects.values_list('type', flat=True).distinct().order_by('type'),
            'existing_brands': FilamentType.objects.values_list('brand', flat=True).distinct().order_by('brand'),
        })
        return context

    def _get_changes(self) -> List[StockChange]:
        shown = [StockChange.Status.APPLIED, StockChange.Status.UNDONE]
        changes = list(
            StockChange.objects.filter(status__in=shown, stock__isnull=False)
            .select_related('stock__filament_color', 'filament')[:self.RECENT_CHANGES]
        )
        for change in changes:
            change.name = stock.color_product_name(change.stock.filament_color)
        return changes

    def _get_questions(self) -> List[StockChange]:
        questions = list(
            StockChange.objects.filter(status=StockChange.Status.PENDING, filament__isnull=False)
            .select_related('filament')
        )
        for question in questions:
            question.options = stock.similar_stock(question.filament)
            for option in question.options:
                option.name = stock.color_product_name(option.filament_color)
        return [question for question in questions if question.options]


class StockAddView(LoginRequiredMixin, View):
    http_method_names = ['post']

    def post(self, request: HttpRequest) -> HttpResponse:
        form = StockAddForm(request.POST)
        if not form.is_valid():
            return JsonResponse({'errors': form.errors}, status=400)
        form.save()
        return redirect('bambu_run:stock_list')


class StockApplyView(LoginRequiredMixin, View):
    """Save the changed counts of the Stock page together. Every field is a product key with its change."""

    http_method_names = ['post']

    def post(self, request: HttpRequest) -> HttpResponse:
        changes = {name: value for name, value in request.POST.items() if name != 'csrfmiddlewaretoken'}
        try:
            apply_stock_changes(changes)
        except ValidationError as error:
            return JsonResponse({'errors': {'changes': error.messages}}, status=400)
        return redirect('bambu_run:stock_list')


class StockOpenView(LoginRequiredMixin, View):
    http_method_names = ['post']

    def post(self, request: HttpRequest, pk: int) -> HttpResponse:
        get_object_or_404(FilamentStock, pk=pk)
        stock.open_box(pk)
        return redirect('bambu_run:stock_list')


class StockUndoView(LoginRequiredMixin, View):
    http_method_names = ['post']

    def post(self, request: HttpRequest, pk: int) -> HttpResponse:
        stock.undo_change(pk)
        return redirect('bambu_run:stock_list')


class StockAnswerView(LoginRequiredMixin, View):
    http_method_names = ['post']

    def post(self, request: HttpRequest, pk: int) -> HttpResponse:
        answer = request.POST.get('stock', '')
        stock.answer_question(pk, int(answer) if answer.isdecimal() else None)
        return redirect('bambu_run:stock_list')


# ==================== Spotlight Views ====================

class SpotlightView(LoginRequiredMixin, TemplateView):
    """What the prints and spools tell, one chart at a time. The user picks the charts."""

    template_name = 'bambu_run/spotlight.html'

    def can_edit_spotlight(self) -> bool:
        """Whether to show the controls. Override it in projects that have read-only users."""
        return True

    def get_context_data(self, **kwargs: Any) -> Dict[str, Any]:
        context = super().get_context_data(**kwargs)
        charts = list(SpotlightChart.objects.all())
        context.update({
            'bambu_run_base_template': app_settings.BASE_TEMPLATE,
            'can_edit_spotlight': self.can_edit_spotlight(),
            'charts': charts,
            'panels': spotlight.build_panels(charts, timezone.now()),
            'starters': spotlight.DEFAULT_CHARTS,
        })
        return context


class SpotlightPreviewView(LoginRequiredMixin, View):
    """Draw a chart that isn't saved, and tell what else can be chosen."""

    http_method_names = ['get']

    def get(self, request: HttpRequest) -> JsonResponse:
        options = spotlight.clean_options(request.GET)
        title = request.GET.get('title', '').strip()
        return JsonResponse({
            'options': options,
            'choices': spotlight.get_choices(options),
            'panel': spotlight.build_panel(options, FilamentData([options], timezone.now()), title),
        })


class SpotlightSaveView(LoginRequiredMixin, View):
    """Add a chart, or change one if there is a ``pk``."""

    http_method_names = ['post']

    def post(self, request: HttpRequest, pk: Optional[int] = None) -> HttpResponse:
        chart = get_object_or_404(SpotlightChart, pk=pk) if pk else None
        form = SpotlightChartForm(request.POST, instance=chart)
        if not form.is_valid():
            return JsonResponse({'errors': form.errors}, status=400)
        return redirect(f"{reverse('bambu_run:spotlight')}#spot-{form.save().pk}")


class SpotlightMoveView(LoginRequiredMixin, View):
    """Move a chart one place up or down."""

    http_method_names = ['post']

    @transaction.atomic
    def post(self, request: HttpRequest, pk: int) -> HttpResponse:
        chart = get_object_or_404(SpotlightChart, pk=pk)
        charts = list(SpotlightChart.objects.select_for_update())
        place = charts.index(chart)
        charts.insert(max(place + (1 if request.POST.get('to') == 'down' else -1), 0), charts.pop(place))
        for position, moved in enumerate(charts):
            moved.position = position
        SpotlightChart.objects.bulk_update(charts, ['position'])
        return redirect(f"{reverse('bambu_run:spotlight')}#spot-{pk}")


class SpotlightRemoveView(LoginRequiredMixin, View):
    http_method_names = ['post']

    def post(self, request: HttpRequest, pk: int) -> HttpResponse:
        get_object_or_404(SpotlightChart, pk=pk).delete()
        return redirect('bambu_run:spotlight')


# ==================== FilamentColor Views ====================

class FilamentColorListView(LoginRequiredMixin, ListView):
    model = FilamentColor
    template_name = 'bambu_run/filament_color_list.html'
    context_object_name = 'colors'
    paginate_by = 50

    def get_queryset(self):
        return FilamentColor.objects.all().order_by('filament_type', 'filament_sub_type', 'color_name')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['bambu_run_base_template'] = app_settings.BASE_TEMPLATE
        context['total_colors'] = FilamentColor.objects.count()
        return context


class FilamentColorCreateView(LoginRequiredMixin, CreateView):
    model = FilamentColor
    form_class = FilamentColorForm
    template_name = 'bambu_run/filament_color_form.html'
    success_url = reverse_lazy('bambu_run:filament_color_list')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['bambu_run_base_template'] = app_settings.BASE_TEMPLATE
        return context

    def form_valid(self, form):
        response = super().form_valid(form)
        self._update_matching_filaments(self.object)
        return response

    def _update_matching_filaments(self, filament_color):
        from .utils import match_and_update_filament_color
        updated_count = match_and_update_filament_color(filament_color)
        if updated_count > 0:
            messages.success(
                self.request,
                f"Color '{filament_color.color_name}' created! "
                f"Updated {updated_count} matching filament spool(s)."
            )


class FilamentColorUpdateView(LoginRequiredMixin, UpdateView):
    model = FilamentColor
    form_class = FilamentColorForm
    template_name = 'bambu_run/filament_color_form.html'
    success_url = reverse_lazy('bambu_run:filament_color_list')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['bambu_run_base_template'] = app_settings.BASE_TEMPLATE
        return context

    def form_valid(self, form):
        response = super().form_valid(form)
        self._update_matching_filaments(self.object)
        return response

    def _update_matching_filaments(self, filament_color):
        from .utils import match_and_update_filament_color
        updated_count = match_and_update_filament_color(filament_color)
        if updated_count > 0:
            messages.success(
                self.request,
                f"Color '{filament_color.color_name}' updated! "
                f"Updated {updated_count} matching filament spool(s)."
            )


class FilamentColorDeleteView(LoginRequiredMixin, DeleteView):
    model = FilamentColor
    template_name = 'bambu_run/filament_color_confirm_delete.html'
    success_url = reverse_lazy('bambu_run:filament_color_list')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['bambu_run_base_template'] = app_settings.BASE_TEMPLATE
        return context

    def delete(self, request, *args, **kwargs):
        messages.success(request, f"Color '{self.get_object().color_name}' deleted successfully!")
        return super().delete(request, *args, **kwargs)

    def form_valid(self, form):
        try:
            return super().form_valid(form)
        except ProtectedError:
            return self.render_to_response(self.get_context_data(form=form, has_stock=True))


# ==================== FilamentType Views ====================

class FilamentTypeListView(LoginRequiredMixin, ListView):
    model = FilamentType
    template_name = 'bambu_run/filament_type_list.html'
    context_object_name = 'types'
    paginate_by = 50

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['bambu_run_base_template'] = app_settings.BASE_TEMPLATE
        context['total_types'] = FilamentType.objects.count()
        return context


class FilamentTypeCreateView(LoginRequiredMixin, CreateView):
    model = FilamentType
    form_class = FilamentTypeForm
    template_name = 'bambu_run/filament_type_form.html'
    success_url = reverse_lazy('bambu_run:filament_type_list')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['bambu_run_base_template'] = app_settings.BASE_TEMPLATE
        context['existing_types'] = list(
            FilamentType.objects.values_list('type', flat=True).distinct().order_by('type')
        )
        context['existing_sub_types'] = list(
            FilamentType.objects.exclude(sub_type__isnull=True).exclude(sub_type='')
            .values_list('sub_type', flat=True).distinct().order_by('sub_type')
        )
        context['existing_brands'] = list(
            FilamentType.objects.values_list('brand', flat=True).distinct().order_by('brand')
        )
        context['preset_types'] = FilamentTypeForm.PRESET_TYPES
        context['preset_sub_types'] = FilamentTypeForm.PRESET_SUB_TYPES
        context['preset_brands'] = FilamentTypeForm.PRESET_BRANDS
        return context

    def form_valid(self, form):
        messages.success(self.request, f'Filament type "{form.instance}" added successfully!')
        return super().form_valid(form)


class FilamentTypeUpdateView(LoginRequiredMixin, UpdateView):
    model = FilamentType
    form_class = FilamentTypeForm
    template_name = 'bambu_run/filament_type_form.html'
    success_url = reverse_lazy('bambu_run:filament_type_list')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['bambu_run_base_template'] = app_settings.BASE_TEMPLATE
        context['existing_types'] = list(
            FilamentType.objects.values_list('type', flat=True).distinct().order_by('type')
        )
        context['existing_sub_types'] = list(
            FilamentType.objects.exclude(sub_type__isnull=True).exclude(sub_type='')
            .values_list('sub_type', flat=True).distinct().order_by('sub_type')
        )
        context['existing_brands'] = list(
            FilamentType.objects.values_list('brand', flat=True).distinct().order_by('brand')
        )
        context['preset_types'] = FilamentTypeForm.PRESET_TYPES
        context['preset_sub_types'] = FilamentTypeForm.PRESET_SUB_TYPES
        context['preset_brands'] = FilamentTypeForm.PRESET_BRANDS
        return context

    def form_valid(self, form):
        messages.success(self.request, f'Filament type "{form.instance}" updated successfully!')
        return super().form_valid(form)


class FilamentTypeDeleteView(LoginRequiredMixin, DeleteView):
    model = FilamentType
    template_name = 'bambu_run/filament_type_confirm_delete.html'
    success_url = reverse_lazy('bambu_run:filament_type_list')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['bambu_run_base_template'] = app_settings.BASE_TEMPLATE
        return context

    def delete(self, request, *args, **kwargs):
        messages.success(request, f"Filament type '{self.get_object()}' deleted successfully!")
        return super().delete(request, *args, **kwargs)
