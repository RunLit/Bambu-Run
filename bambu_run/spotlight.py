"""
The charts of the Spotlight page: what can be chosen, and the words and numbers of one chart.

Every chart is a set of options, e.g. ``{"measure": "used", "group_by": "month", "chart": "columns", "period": "12m"}``.
The demo charts are no different from the ones a user makes. This module decides which options fit together, so the page
can only offer charts that make sense.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Callable, Dict, Iterable, List, Mapping, NamedTuple, Optional, Tuple

from .models import Filament, SpotlightChart
from .spotlight_data import Fact, FilamentData, Period, get_period

MAX_BARS = 8
MAX_ROWS = 10
MAX_SERIES = 5
#: Filament that lasts less than this is worth buying
SOON_WEEKS = 4
WEEKS_PER_YEAR = 52
GRAMS_PER_KILOGRAM = 1000
HALF = 0.5
OTHER = "Other"
NOON = 12
MAX_TYPE_LENGTH = 50


# ---------- what can be chosen ----------

@dataclass(frozen=True)
class Measure:
    """Something to show. A ratio (like a percentage) can't be added up."""

    label: str
    unit: str
    accent: str
    dimensions: Tuple[str, ...]
    note: str
    is_ratio: bool = False
    has_period: bool = True


@dataclass(frozen=True)
class Dimension:
    """Something to group by. ``kind`` is ``time``, ``clock`` (comes round again) or ``name``."""

    label: str
    kind: str
    get_key: Callable[[Fact], Any]


_TIME = ("month", "week", "day")
_CLOCK = ("weekday", "hour")
_PRODUCT = ("type", "sub_type", "color", "product")

MEASURES: Dict[str, Measure] = {
    "used": Measure(
        "Filament used", "g", "orange", _TIME + _PRODUCT + _CLOCK + ("printer", "project", "result"),
        "Grams from Bambu Cloud. A failed print only counts for the part that was printed."),
    "prints": Measure(
        "Prints", "", "blue", _TIME + _CLOCK + ("printer", "project", "result"), "Counted by when they started."),
    "hours": Measure(
        "Print hours", "h", "violet", _TIME + _CLOCK + ("printer", "project", "result"),
        "Counted by when the print started. A failed print counts until it stopped."),
    "fail_rate": Measure(
        "Failed prints", "%", "coral", _TIME + _CLOCK + ("printer",), "Prints you stopped yourself count as failed.",
        is_ratio=True),
    "weeks_left": Measure(
        "How long filament lasts", "weeks", "teal", ("product", "color", "sub_type", "type"),
        "What is left, divided by what you use per week. A sealed box counts as 1 kg. "
        "Only filament from your inventory that you used in this period.", is_ratio=True),
    "left": Measure(
        "Filament left", "g", "amber", _PRODUCT + ("brand",), "What is left on opened spools.", has_period=False),
    "owned": Measure(
        "Spools and boxes", "", "amber", _PRODUCT + ("brand", "state"),
        "Opened spools and sealed boxes. Empty spools are left out.", has_period=False),
}

DIMENSIONS: Dict[str, Dimension] = {
    "day": Dimension("Day", "time", lambda fact: fact.job.start.date()),
    "week": Dimension("Week", "time", lambda fact: _get_monday(fact.job.start.date())),
    "month": Dimension("Month", "time", lambda fact: fact.job.start.date().replace(day=1)),
    "weekday": Dimension("Weekday", "clock", lambda fact: fact.job.start.weekday()),
    "hour": Dimension("Hour", "clock", lambda fact: fact.job.start.hour),
    "type": Dimension("Type", "name", lambda fact: fact.product.type),
    "sub_type": Dimension("Sub Type", "name", lambda fact: fact.product.material),
    "color": Dimension("Color", "name", lambda fact: fact.product.color_name),
    "product": Dimension("Product", "name", lambda fact: fact.product.name),
    "brand": Dimension("Brand", "name", lambda fact: fact.product.brand),
    "printer": Dimension("Printer", "name", lambda fact: fact.job.printer),
    "project": Dimension("Project", "name", lambda fact: fact.job.project),
    "result": Dimension("Finished or failed", "name", lambda fact: "Failed" if fact.job.is_failed else "Finished"),
    "state": Dimension("Sealed or opened", "name", lambda fact: fact.state),
}

CHARTS = {
    "columns": "Columns", "line": "Line", "area": "Area", "bars": "Bars", "ring": "Ring", "podium": "Podium",
    "heatmap": "Heatmap",
}
PERIODS = {
    "30d": "Last 30 days", "90d": "Last 90 days", "12m": "Last 12 months", "year": "This year", "all": "All time",
}
#: More points than this are too thin to see
_PERIODS_FOR = {"day": ("30d", "90d"), "week": ("12m", "90d", "30d", "year")}
#: Names that always come in this order, so they keep their color in every chart
_FIXED_ORDER = {"state": ("Sealed", "Opened"), "result": ("Finished", "Failed")}

#: What the page starts with, and what "Start from" offers
DEFAULT_CHARTS: List[Dict[str, str]] = [
    {"measure": "weeks_left", "group_by": "product", "period": "90d", "chart": "bars", "split_by": "", "also": "",
     "only": ""},
    {"measure": "used", "group_by": "month", "period": "12m", "chart": "columns", "split_by": "", "also": "",
     "only": ""},
    {"measure": "used", "group_by": "color", "period": "12m", "chart": "bars", "split_by": "", "also": "", "only": ""},
    {"measure": "prints", "group_by": "hour", "period": "12m", "chart": "heatmap", "split_by": "weekday", "also": "",
     "only": ""},
    {"measure": "fail_rate", "group_by": "month", "period": "12m", "chart": "columns", "split_by": "", "also": "",
     "only": ""},
]


def get_choices(wish: Mapping[str, str]) -> Dict[str, Dict[str, str]]:
    """Return what can be chosen for each option, next to the other options."""
    options, choices = _settle(wish)
    types = set(Filament.objects.values_list("type", flat=True)) | {options["only"]}
    return {**choices, "only": {"": "All types", **{type: type for type in sorted(types) if type}}}


def clean_options(wish: Mapping[str, str]) -> Dict[str, str]:
    """Return a chart that can be drawn: options that are missing, unknown or don't fit the others are replaced."""
    return _settle(wish)[0]


def _settle(wish: Mapping[str, str]) -> Tuple[Dict[str, str], Dict[str, Dict[str, str]]]:
    options: Dict[str, str] = {}
    choices: Dict[str, Dict[str, str]] = {}

    def settle(name: str, possible: Dict[str, str], default: str = "") -> str:
        """Keep what was asked for if it is possible, or else take the default, or else the first."""
        wanted = [value for value in (str(wish.get(name, "")), default) if value in possible]
        choices[name] = possible
        options[name] = (wanted or list(possible) or [""])[0]
        return options[name]

    measure = MEASURES[settle("measure", {name: measure.label for name, measure in MEASURES.items()})]
    group_by = settle("group_by", _get_labels(measure.dimensions))
    kind = DIMENSIONS[group_by].kind

    periods = _PERIODS_FOR.get(group_by, tuple(PERIODS)) if measure.has_period else ()
    settle("period", {name: PERIODS[name] for name in periods}, "90d" if measure is MEASURES["weeks_left"] else "12m")

    chart = settle("chart", {name: CHARTS[name] for name in _get_charts(measure, group_by, kind)})

    names = [name for name in measure.dimensions if name != group_by and DIMENSIONS[name].kind == "name"]
    clocks = [name for name in _CLOCK if name in measure.dimensions and name != group_by]
    if chart == "heatmap":
        settle("split_by", _get_labels(clocks + names if kind == "clock" else names + clocks))
    else:
        can_split = chart == "line" or chart in ("columns", "area", "bars") and not measure.is_ratio
        settle("split_by", {"": "Nothing", **_get_labels(names if can_split else [])})

    can_add = chart in ("columns", "line", "area") and kind != "name" and not options["split_by"]
    others = [name for name, other in MEASURES.items() if name != options["measure"] and group_by in other.dimensions]
    settle("also", {"": "Nothing", **{name: MEASURES[name].label for name in others if can_add}})

    options["only"] = str(wish.get("only", ""))[:MAX_TYPE_LENGTH]
    return options, choices


def _get_labels(dimensions: Iterable[str]) -> Dict[str, str]:
    return {name: DIMENSIONS[name].label for name in dimensions}


def _get_charts(measure: Measure, group_by: str, kind: str) -> List[str]:
    if kind == "name":
        charts = ["bars", "columns"] + ([] if measure.is_ratio else ["ring", "podium"])
        can_heat = len([name for name in measure.dimensions if name != group_by]) > 0 and not measure.is_ratio
        return charts + (["heatmap"] if can_heat else [])
    charts = ["columns", "line"] + ([] if measure.is_ratio else ["area"])
    return charts + (["heatmap"] if group_by in ("month",) + _CLOCK else [])


# ---------- one chart ----------

class Title(NamedTuple):
    """A heading with one phrase that stands out"""

    before: str
    mark: str
    after: str


class Label(NamedTuple):
    """A group on the chart: its short name, its name in a sentence, and the filament's color"""

    name: str
    full: str
    hex: Optional[str] = None
    is_clear: bool = False
    is_rest: bool = False


REST = Label(OTHER, OTHER, is_rest=True)


class _Sum:
    """Adds up facts, or takes their ratio"""

    def __init__(self) -> None:
        self.amount = 0.0
        self.base = 0.0

    def add(self, fact: Fact) -> None:
        self.amount += fact.amount
        self.base += fact.base

    def get(self, is_ratio: bool) -> Optional[float]:
        if not is_ratio:
            return self.amount
        return self.amount / self.base if self.base else None


def build_panels(charts: Iterable[SpotlightChart], now: datetime) -> List[Dict[str, Any]]:
    """Return everything the page needs to draw these charts, reading the records only once."""
    all_options = [clean_options(chart.options) for chart in charts]
    data = FilamentData(all_options, now)
    return [
        {**build_panel(options, data, chart.title), "id": chart.pk} for chart, options in zip(charts, all_options)
    ]


def build_panel(options: Dict[str, str], data: FilamentData, title: str = "") -> Dict[str, Any]:
    """
    Return the words and numbers of one chart.

    :param options: from :func:`clean_options`
    :param data: the records, read for at least these options
    :param title: the user's own heading, instead of what the numbers say
    """
    measure = MEASURES[options["measure"]]
    period = get_period(options["period"], data.now)
    table = _Table(options, data, period)
    after = [table.get_note(), measure.note]
    also = _Table({**options, "measure": options["also"], "also": ""}, data, period) if options["also"] else None
    own_title = title.rpartition(" ")
    return {
        "options": options,
        "accent": measure.accent,
        "kicker": _get_kicker(options),
        "title": Title(f"{own_title[0]} " if own_title[0] else "", own_title[2], "") if title else table.get_title(),
        "hero": table.get_hero(),
        "pills": table.get_pills(),
        "note": " ".join(filter(None, after)),
        "is_empty": not table.facts,
        "chart": table.get_chart(),
        "also": also and {**also.get_chart(), "title": MEASURES[options["also"]].label,
                          "accent": MEASURES[options["also"]].accent},
    }


def get_numbers(options: Dict[str, str], data: FilamentData) -> Dict[str, Any]:
    """
    Return the numbers behind one chart as plain rows, with every group: a chart puts the small ones together.

    A day, week or month is named by its first day, e.g. ``2026-12-01``.

    :param options: from :func:`clean_options`
    :param data: the records, read for at least these options
    """
    measure = MEASURES[options["measure"]]
    table = _Table(options, data, get_period(options["period"], data.now))
    names = [str(key) if table.kind == "time" else label.full for key, label in zip(table.keys, table.labels)]
    split_by = options["split_by"]
    series = [(None, table.values)]
    if split_by:
        series = table.get_split(split_by, table.keys, [], len(table.facts))
    return {
        "measure": measure.label, "unit": measure.unit, "note": measure.note, "total": _round(table.total),
        "rows": [
            {options["group_by"]: name, **({split_by: part.full} if part else {}), "value": _round(value)}
            for part, values in series for name, value in zip(names, values)
        ],
    }


def _round(value: Optional[float]) -> Optional[float]:
    return None if value is None else round(value, 1)


def _get_kicker(options: Dict[str, str]) -> str:
    """Return e.g. "Filament used by month · PLA"."""
    words = f"{MEASURES[options['measure']].label} by {DIMENSIONS[options['group_by']].label.lower()}"
    if options["split_by"]:
        words += f" and {DIMENSIONS[options['split_by']].label.lower()}"
    return f"{words} · {options['only']}" if options["only"] else words


class _Table:
    """The numbers of one measure: groups across, and series if the chart is split"""

    def __init__(self, options: Dict[str, str], data: FilamentData, period: Period) -> None:
        self.options = options
        self.data = data
        self.period = period
        self.measure = MEASURES[options["measure"]]
        self.kind = DIMENSIONS[options["group_by"]].kind
        self.facts = data.get_facts(options["measure"], period.start, data.now, options["only"])
        self.total = self._sum(self.facts)
        self.sums = self._sum_by(options["group_by"], self.facts)
        self.keys = self._get_keys()
        self.labels = [self._get_label(options["group_by"], key) for key in self.keys]
        self.values = [self._get_value(self.sums.get(key)) for key in self.keys]

    # ---------- adding up ----------

    def _sum(self, facts: Iterable[Fact]) -> Optional[float]:
        total = _Sum()
        for fact in facts:
            total.add(fact)
        return total.get(self.measure.is_ratio)

    @staticmethod
    def _sum_by(dimension: str, facts: Iterable[Fact]) -> Dict[Any, _Sum]:
        get_key = DIMENSIONS[dimension].get_key
        sums: Dict[Any, _Sum] = {}
        for fact in facts:
            sums.setdefault(get_key(fact), _Sum()).add(fact)
        return sums

    def _get_value(self, total: Optional[_Sum]) -> Optional[float]:
        return total.get(self.measure.is_ratio) if total else None if self.measure.is_ratio else 0

    def _get_keys(self) -> List[Any]:
        """Return the groups in the order of the chart: time goes on, names go from big to small."""
        group_by = self.options["group_by"]
        if self.kind == "clock":
            return list(range(7 if group_by == "weekday" else 24))
        if self.kind == "time":
            return self._get_dates(group_by)
        is_least_first = self.options["measure"] == "weeks_left"
        keys = sorted(self.sums, key=lambda key: (
            (self._get_value(self.sums[key]) or 0) * (1 if is_least_first else -1), str(key).lower()))
        return keys

    def _get_dates(self, group_by: str) -> List[date]:
        """Return every day, week or month of the period, also those without prints."""
        first = self.period.start or self.data.first_print
        if not first:
            return []
        today = self.data.now.date()
        day = first.date()
        dates = []
        if group_by == "month":
            day = day.replace(day=1)
            while day <= today:
                dates.append(day)
                day = (day + timedelta(days=31)).replace(day=1)
            return dates
        step = timedelta(days=1)
        if group_by == "week":
            day, step = _get_monday(day), timedelta(weeks=1)
        while day <= today:
            dates.append(day)
            day += step
        return dates

    def _get_label(self, dimension: str, key: Any) -> Label:
        if dimension == "month":
            is_this_year = key.year == self.data.now.year
            return Label(f"{key:%b}" if self._is_within_a_year else f"{key:%b %y}",
                         f"{key:%B}" if is_this_year or self._is_within_a_year else f"{key:%B %Y}")
        if dimension in _TIME:
            full = f"{key.day} {key:%B}"
            return Label(f"{key.day} {key:%b}", f"The week of {full}" if dimension == "week" else full)
        if dimension == "weekday":
            day = date(2024, 1, 1) + timedelta(days=key)  # a Monday
            return Label(f"{day:%a}", f"{day:%A}")
        if dimension == "hour":
            name = f"{key % NOON or NOON} {'am' if key < NOON else 'pm'}"
            return Label(name, name)
        if dimension in ("color", "product"):
            product = next(fact.product for fact in self.facts if DIMENSIONS[dimension].get_key(fact) == key)
            return Label(key, key, product.hex, product.is_transparent)
        return Label(key, key)

    @property
    def _is_within_a_year(self) -> bool:
        return self.options["period"] != "all"

    # ---------- the chart ----------

    def get_chart(self) -> Dict[str, Any]:
        """Return the numbers to draw: labels across, and one or more series."""
        chart, split_by = self.options["chart"], self.options["split_by"]
        shown = self.keys
        if self.kind == "name":
            shown = self.keys[:MAX_SERIES if chart == "ring" else MAX_BARS]
        rest = [] if self.measure.is_ratio else self.keys[len(shown):]
        labels = self.labels[:len(shown)] + ([REST] if rest else [])

        if split_by:
            series = self.get_split(split_by, shown, rest, MAX_ROWS if chart == "heatmap" else MAX_SERIES)
        else:
            other = [sum(self._get_value(self.sums[key]) for key in rest)] if rest else []
            series = [(Label("", ""), self.values[:len(shown)] + other)]
        best = self._get_best()
        return {
            "type": chart,
            "labels": [label._asdict() for label in labels],
            "series": [
                {**label._asdict(), "values": values, "texts": [self.format(value) for value in values]}
                for label, values in series
            ],
            "best": best,
            "soon": SOON_WEEKS if self.options["measure"] == "weeks_left" else None,
            "unit": self.measure.unit,
        }

    def get_split(self, split_by: str, shown: List[Any], rest: List[Any], limit: int) -> List[Tuple[Label, List]]:
        get_key = DIMENSIONS[split_by].get_key
        parts: Dict[Any, List[Fact]] = {}
        for fact in self.facts:
            parts.setdefault(get_key(fact), []).append(fact)
        if split_by == "weekday":
            names = list(range(7))
        elif split_by == "hour":
            names = list(range(24))
        elif split_by in _FIXED_ORDER:
            names = [name for name in _FIXED_ORDER[split_by] if name in parts]
        else:
            names = sorted(parts, key=lambda name: (-sum(fact.amount for fact in parts[name]), str(name).lower()))
            if len(names) > limit and not self.measure.is_ratio:
                parts[OTHER] = [fact for name in names[limit:] for fact in parts[name]]
                names = names[:limit] + [OTHER]
            names = names[:limit + 1]

        series = []
        for name in names:
            sums = self._sum_by(self.options["group_by"], parts.get(name, []))
            values = [self._get_value(sums.get(key)) for key in shown]
            if rest:
                values.append(sum(self._get_value(sums.get(key)) for key in rest))
            series.append((REST if name == OTHER else self._get_label(split_by, name), values))
        return series

    def _get_best(self) -> Optional[int]:
        """Return which group is the highest."""
        known = [(value, -index) for index, value in enumerate(self.values) if value]
        return -max(known)[1] if known else None

    # ---------- the words ----------

    def format(self, value: Optional[float]) -> str:
        """Write a value with its unit, e.g. "1.2 kg"."""
        if value is None:
            return "–"
        unit = self.measure.unit
        if unit == "weeks":
            return _format_weeks(value)
        if unit == "g":
            if value >= GRAMS_PER_KILOGRAM:
                return f"{value / GRAMS_PER_KILOGRAM:.1f} kg"
            return "<1 g" if 0 < value < 1 else f"{value:.0f} g"
        if unit == "h":
            return f"{value:.1f} h" if 0 < value < 10 else f"{value:,.0f} h"
        return f"{value:,.0f}{unit}"

    def get_hero(self) -> Dict[str, Any]:
        """Return the one big number, with its unit and the dates it is about."""
        value, unit, decimals = self.total or 0, self.measure.unit, 0
        if self.options["measure"] == "weeks_left":
            value, unit = self._count_soon(), f"gone within {SOON_WEEKS} weeks"
        elif unit == "g" and value >= GRAMS_PER_KILOGRAM:
            value, unit, decimals = value / GRAMS_PER_KILOGRAM, "kg", 1
        elif unit == "%":
            unit = "% of prints failed"
        elif unit == "h":
            unit = "hours"
        elif not unit:
            unit = "prints" if self.measure.has_period else "in total"
        return {"value": round(value, decimals), "decimals": decimals, "unit": unit, "dates": self._get_dates_text()}

    def _get_dates_text(self) -> str:
        if not self.measure.has_period:
            return "right now"
        first = self.period.start or self.data.first_print
        if not first:
            return ""
        if self.options["measure"] == "weeks_left":
            return f"at your pace since {first.day} {first:%b}"
        now = self.data.now
        year = "" if first.year == now.year else f" {first.year}"
        return f"{first.day} {first:%b}{year} – {now.day} {now:%b %Y}"

    def get_title(self) -> Title:
        """Say in one line what the chart shows."""
        measure, group_by = self.options["measure"], self.options["group_by"]
        best = self._get_best()
        if measure == "weeks_left":
            return Title("What should you ", "buy next?", "")
        if not self.facts or (best is None and measure != "fail_rate"):
            return Title("Nothing to show ", "yet.", "")
        if measure == "fail_rate":
            return Title("About ", f"1 in {max(round(100 / self.total), 1)}", " prints fails.") if self.total else Title(
                "Not one print ", "failed.", "")

        name = self.labels[best].full
        if self.kind == "time":
            word = "biggest" if measure == "used" else "busiest"
            return Title("", name, f" was your {word} {group_by}.")
        if group_by == "weekday":
            return Title("", name, " is your printing day.")
        if group_by == "hour":
            return Title("", name, " is your favorite hour.")
        if group_by == "color" and measure == "used":
            return Title("", name, " is your color.")
        if self.values[best] >= self.total * HALF:
            return Title("Mostly ", f"{name}.", "")
        return Title("", name, " is on top.")

    def get_pills(self) -> List[List[str]]:
        """Return a few small facts, each as [bold, normal]. The first one matters most."""
        if not self.facts:
            return []
        measure, best = self.options["measure"], self._get_best()
        if measure == "weeks_left":
            pace = sum(fact.base for fact in self.facts)
            return [[f"{pace:.0f} g", "a week is your pace"]]
        if measure == "fail_rate":
            failed = sum(1 for fact in self.facts if fact.amount)
            pills = [[f"{failed}", f"of {len(self.facts)} prints"]]
            if best is not None:
                pills.append([self.labels[best].full, f"{self.format(self.values[best])}, the highest"])
            return pills

        pills = []
        if best is not None:
            share = f" · {self.values[best] / self.total:.0%}" if self.kind != "time" else ""
            pills.append([self.labels[best].full, f"{self.format(self.values[best])}{share}"])
        if self.kind == "time" and len(self.values) > 1:
            average = self.format(self.total / len(self.values))
            pills.append([average, f"a {self.options['group_by']} on average"])
        return pills + self._get_change()

    def _get_change(self) -> List[List[str]]:
        """Compare with the same stretch of time before, if that was recorded from its start."""
        first, start = self.data.first_print, self.period.before_start
        if not start or not first or first > start:
            return []
        before = self._sum(self.data.get_facts(
            self.options["measure"], start, self.period.before_end, self.options["only"]))
        if not before:
            return []
        change = self.total / before - 1
        than = {"30d": "the 30 days before", "90d": "the 90 days before"}.get(self.period.name, "a year earlier")
        return [[f"{'↑' if change >= 0 else '↓'} {abs(change):.0%}", f"vs {than}"]]

    def get_note(self) -> str:
        """Say what makes the last column look low."""
        if self.kind != "time" or not self.keys or self.options["group_by"] == "day":
            return ""
        name = self.labels[-1].full if self.options["group_by"] == "month" else "This week"
        return f"{name} isn't over yet."

    def _count_soon(self) -> int:
        return sum(1 for value in self.values if value is not None and value < SOON_WEEKS)


def _format_weeks(weeks: float) -> str:
    if weeks <= 0:
        return "out"
    if weeks < 1:
        return "days"
    if weeks >= WEEKS_PER_YEAR:
        return "over a year"
    return "1 week" if round(weeks) == 1 else f"{weeks:.0f} weeks"


def _get_monday(day: date) -> date:
    return day - timedelta(days=day.weekday())
