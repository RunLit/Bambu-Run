"""
What the Spotlight charts count: prints with the filament they used, and the filament the user owns.

Prints come from Bambu Cloud, because it knows the grams of every color. Without cloud records (LAN only), the jobs the
collector recorded are used: those have a duration, but no reliable grams.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple
import zoneinfo

from django.db.models import Min
from django.utils.functional import cached_property

from . import stock
from .conf import app_settings
from .filament_ids import FILAMENT_SUB_TYPES
from .models import BambuCloudTask, Filament, FilamentColor, Printer, PrintJob
from .stock import Product
from .utils import is_mqtt_color_transparent, strip_color_padding

CLOUD_FAILED = 3
JOB_FAILED = ("FAILED", "CANCELLED")
SECONDS_PER_HOUR = 3600
MINUTES_PER_HOUR = 60
PERCENT = 100
DECEMBER = 12
#: Bambu Lab's standard spool, for a box or a spool that doesn't say
DEFAULT_GRAMS = 1000
UNKNOWN = "Unknown"

#: Period name -> how many days it has, counting today. The others follow the calendar.
_DAYS = {"30d": 30, "90d": 90}


@dataclass(frozen=True)
class Period:
    """From ``start`` (``None`` for everything) until now, with the same stretch of time before it"""

    name: str
    now: datetime
    start: Optional[datetime]
    before_start: Optional[datetime] = None
    before_end: Optional[datetime] = None


def get_period(name: str, now: datetime) -> Period:
    """
    Work out the dates of a period.

    :param name: ``30d``, ``90d``, ``12m``, ``year`` or ``all``
    :param now: the current time, in the time zone of the settings
    """
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if name in _DAYS:
        length = timedelta(days=_DAYS[name])
        start = today - length + timedelta(days=1)
        return Period(name, now, start, start - length, now - length)
    if name not in ("12m", "year"):
        return Period(name, now, None)

    if name == "year" or now.month == DECEMBER:
        start = today.replace(month=1, day=1)
    else:
        start = today.replace(year=now.year - 1, month=now.month + 1, day=1)
    is_leap_day = (now.month, now.day) == (2, 29)
    return Period(
        name, now, start, start.replace(year=start.year - 1),
        now.replace(year=now.year - 1, day=28 if is_leap_day else now.day))


@dataclass
class Print:
    """One print, and the grams it took of each product"""

    start: datetime
    hours: float
    is_failed: bool
    printer: str
    project: str
    used: List[Tuple[Product, float]] = field(default_factory=list)


@dataclass
class Fact:
    """One thing to count. ``base`` is what the amount is divided by, for measures like a percentage."""

    amount: float
    base: float = 1
    job: Optional[Print] = None
    product: Optional[Product] = None
    state: str = ""


class _ProductFinder:
    """Tells which product a color of a print is. It goes by the catalogue first, then by the user's spools."""

    def __init__(self) -> None:
        self._colors: Dict[Any, FilamentColor] = {}
        self._similar_colors: Dict[Any, FilamentColor] = {}
        for color in FilamentColor.objects.order_by("pk"):
            self._colors.setdefault(stock.color_key(color), color)
            code = (color.filament_type, color.color_code.upper(), color.is_transparent)
            self._similar_colors.setdefault(code, color)
        self._spools: Dict[Any, Filament] = {}
        self._similar_spools: Dict[Any, Filament] = {}
        for spool in Filament.objects.order_by("-pk"):
            self._spools.setdefault(stock.spool_key(spool), spool)
            code = (spool.type, (spool.color_hex or "").lstrip("#").upper(), spool.is_transparent)
            self._similar_spools.setdefault(code, spool)
        self._found: Dict[Tuple[str, str, str], Product] = {}

    def find(self, filament_id: str, type: str, mqtt_color: str) -> Product:
        """
        Name the product of one color of a print.

        :param filament_id: e.g. ``GFA01``, or empty for a generic filament
        :param type: e.g. ``PLA``
        :param mqtt_color: e.g. ``FF6A13FF``
        """
        wanted = (filament_id, type, mqtt_color)
        if wanted not in self._found:
            self._found[wanted] = self._find(*wanted)
        return self._found[wanted]

    def _find(self, filament_id: str, type: str, mqtt_color: str) -> Product:
        brand = app_settings.AUTO_CREATE_BRAND
        sub_type = FILAMENT_SUB_TYPES.get(filament_id)
        code = strip_color_padding(mqtt_color) or ""
        is_clear = is_mqtt_color_transparent(mqtt_color)
        if sub_type:
            key = stock.product_key(brand, type, sub_type, code, is_clear)
            color, spool = self._colors.get(key), self._spools.get(key)
        else:
            color, spool = None, self._similar_spools.get((type, code, is_clear))
        if color:
            return stock.product_of_color(color)
        if spool:
            return stock.product_of_spool(spool, self._colors.get(stock.spool_key(spool)))

        similar = self._similar_colors.get((type, code, is_clear))
        name = similar.color_name if similar and not sub_type else f"#{code}" if code else UNKNOWN
        return Product(brand, type or UNKNOWN, sub_type, name, f"#{code}" if code else None, is_clear)


class FilamentData:
    """
    Reads the records behind a number of charts once, and counts them for each.

    :param all_options: the options of every chart that will be drawn, to know how far back to read
    :param now: the current time
    """

    def __init__(self, all_options: Iterable[Dict[str, str]], now: datetime) -> None:
        self.now = now.astimezone(zoneinfo.ZoneInfo(app_settings.TIMEZONE))
        periods = [get_period(options["period"], self.now) for options in all_options if options["period"]]
        starts = [period.before_start for period in periods]
        self._since = None if None in starts else min(starts, default=self.now)

    # ---------- records ----------

    @cached_property
    def is_from_cloud(self) -> bool:
        return BambuCloudTask.objects.filter(cloud_start_time__isnull=False).exists()

    @cached_property
    def first_print(self) -> Optional[datetime]:
        """When the first print on record started, however long ago."""
        if self.is_from_cloud:
            first = BambuCloudTask.objects.aggregate(first=Min("cloud_start_time"))["first"]
        else:
            first = PrintJob.objects.filter(end_time__isnull=False).aggregate(first=Min("start_time"))["first"]
        return first and first.astimezone(self.now.tzinfo)

    @cached_property
    def products(self) -> List[Product]:
        return stock.list_products()

    @cached_property
    def prints(self) -> List[Print]:
        return self._read_cloud_tasks() if self.is_from_cloud else self._read_jobs()

    def _read_cloud_tasks(self) -> List[Print]:
        tasks = BambuCloudTask.objects.filter(cloud_start_time__isnull=False)
        if self._since:
            tasks = tasks.filter(cloud_start_time__gte=self._since)
        printers = dict(Printer.objects.exclude(serial_number=None).values_list("serial_number", "name"))
        finder = _ProductFinder()
        prints = []
        for start, end, planned, status, serial, design, plate, grams, colors in tasks.order_by(
            "cloud_start_time"
        ).values_list(
            "cloud_start_time", "cloud_end_time", "cost_time_seconds", "cloud_status", "device_serial",
            "design_title", "plate_title", "weight_grams", "ams_detail_mapping",
        ):
            is_failed = status == CLOUD_FAILED
            planned = planned or 0
            # The cloud gives the planned time and grams, also for a print that failed halfway
            took = min(max((end - start).total_seconds(), 0), planned) if is_failed and end else planned
            part = took / planned if planned else 1
            used = [
                (finder.find(color.get("filamentId") or "", color.get("filamentType") or "",
                             color.get("targetColor") or color.get("sourceColor") or ""),
                 float(color.get("weight") or 0) * part)
                for color in colors or []
            ]
            if not used and grams:
                used = [(Product("", UNKNOWN, None, UNKNOWN, None, False), float(grams) * part)]
            prints.append(Print(
                start.astimezone(self.now.tzinfo), took / SECONDS_PER_HOUR, is_failed,
                printers.get(serial) or serial or UNKNOWN, design or plate or UNKNOWN, used))
        return prints

    def _read_jobs(self) -> List[Print]:
        jobs = PrintJob.objects.filter(end_time__isnull=False)
        if self._since:
            jobs = jobs.filter(start_time__gte=self._since)
        fields = ("start_time", "duration_minutes", "final_status", "device__name", "project_name")
        return [
            Print(start.astimezone(self.now.tzinfo), (minutes or 0) / MINUTES_PER_HOUR, status in JOB_FAILED,
                  printer or UNKNOWN, project or UNKNOWN)
            for start, minutes, status, printer, project in jobs.order_by("start_time").values_list(*fields)
        ]

    # ---------- counting ----------

    def get_facts(self, measure: str, start: Optional[datetime], end: datetime, only_type: str = "") -> List[Fact]:
        """
        Return the things to add up for a measure.

        :param measure: a key of ``spotlight.MEASURES``
        :param start: leave out prints before this
        :param end: leave out prints after this
        :param only_type: count only this type of filament, e.g. ``PLA``
        """
        def is_wanted(product: Product) -> bool:
            return not only_type or product.type == only_type

        products = [product for product in self.products if is_wanted(product)] if measure in (
            "left", "owned", "weeks_left") else []
        if measure == "left":
            return [Fact(_grams_left(spool) or 0, product=product)
                    for product in products for spool in product.spools]
        if measure == "owned":
            return [
                Fact(amount, product=product, state=state) for product in products
                for amount, state in ((product.sealed, "Sealed"), (product.opened, "Opened")) if amount
            ]

        jobs = [
            job for job in self.prints
            if (start is None or job.start >= start) and job.start <= end
            and (not only_type or any(is_wanted(product) for product, _ in job.used))
        ]
        if measure == "prints":
            return [Fact(1, job=job) for job in jobs]
        if measure == "hours":
            return [Fact(job.hours, job=job) for job in jobs]
        if measure == "fail_rate":
            return [Fact(PERCENT if job.is_failed else 0, job=job) for job in jobs]

        used = [Fact(grams, job=job, product=product)
                for job in jobs for product, grams in job.used if is_wanted(product)]
        return used if measure == "used" else self._get_weeks_left(products, used, start)

    def _get_weeks_left(self, products: List[Product], used: List[Fact], start: Optional[datetime]) -> List[Fact]:
        """
        Divide what is left of each product by the grams used per week.

        Products that weren't used are left out, and so is filament that never had a spool in the inventory (one on the
        external holder, for example): nobody knows how much of that is left.
        """
        first = max(filter(None, [start, self.first_print]), default=self.now)
        weeks = max((self.now - first).total_seconds() / timedelta(weeks=1).total_seconds(), 1)
        pace: Dict[str, float] = {}
        names: Dict[str, Product] = {}
        for fact in used:
            pace[fact.product.key] = pace.get(fact.product.key, 0) + fact.amount / weeks
            names.setdefault(fact.product.key, fact.product)

        owned = {product.key: product for product in products}
        known = self._get_keys_of_all_spools() | set(owned)
        facts = []
        for key, grams_per_week in pace.items():
            product = owned.get(key, names[key])
            left = [_grams_left(spool) for spool in product.spools]
            if grams_per_week and key in known and None not in left:
                facts.append(Fact(sum(left) + product.sealed * DEFAULT_GRAMS, grams_per_week, product=product))
        return facts

    @staticmethod
    def _get_keys_of_all_spools() -> Set[str]:
        """Return the products of every spool there ever was, also the empty and depleted ones."""
        colors = {stock.color_key(color): color for color in FilamentColor.objects.all()}
        return {
            stock.product_of_spool(spool, colors.get(stock.spool_key(spool))).key for spool in Filament.objects.all()
        }


def _grams_left(spool: Filament) -> Optional[float]:
    """Return what is left on a spool, or ``None`` if nobody knows."""
    if spool.percent_left is None:
        return None
    return (spool.initial_weight_grams or DEFAULT_GRAMS) * spool.percent_left / PERCENT
