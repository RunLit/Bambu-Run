"""
The tools an AI can use: plain functions of the modules in ``BAMBU_RUN_AI_TOOLS``.

A module has a ``PREFIX`` for the names, a ``READ`` list, and an ``ADD`` list for functions that save something::

    PREFIX = "weather"

    def outside_now() -> dict:
        \"\"\"Temperature and humidity outside right now.\"\"\"

    READ = [outside_now]
"""

import importlib
import inspect
import json
import logging
import re
import typing
import zoneinfo
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from functools import lru_cache
from typing import Any, Callable, Dict, List, NamedTuple, Tuple

from django.core import checks
from django.db import transaction
from django.utils import timezone

from ..conf import app_settings
from . import ToolError

logger = logging.getLogger(__name__)

UNEXPECTED = "Something went wrong on the server. The details are in its log."
#: What every AI service accepts as the name of a tool
_NAME = re.compile(r"[a-zA-Z][a-zA-Z0-9_]{0,63}")
_JSON_TYPES = {str: "string", int: "integer", float: "number", bool: "boolean", dict: "object", list: "array"}
_ACCEPTED = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "object": dict, "array": list}


class ToolResult(NamedTuple):
    text: str
    is_error: bool = False


@dataclass(frozen=True)
class Tool:
    """One function an AI can call"""

    name: str
    function: Callable[..., Any]
    is_add: bool
    description: str
    schema: Dict[str, Any]

    def run(self, arguments: Any) -> ToolResult:
        """Call the function. A problem comes back as text for the AI, and nothing of the call is saved."""
        try:
            self._check(arguments)
            with transaction.atomic():
                return ToolResult(to_json(self.function(**arguments)))
        except ToolError as error:
            return ToolResult(str(error), is_error=True)
        except Exception:
            logger.exception("The AI tool %s failed", self.name)
            return ToolResult(UNEXPECTED, is_error=True)

    def _check(self, arguments: Any) -> None:
        if not isinstance(arguments, dict):
            raise ToolError("The arguments have to be a JSON object.")
        known = self.schema["properties"]
        unknown = [name for name in arguments if name not in known]
        if unknown:
            raise ToolError(f"No argument '{unknown[0]}'. Arguments: {', '.join(known) or 'none'}")
        missing = [name for name in self.schema["required"] if name not in arguments]
        if missing:
            raise ToolError(f"Missing: {', '.join(missing)}")
        for name, value in arguments.items():
            expected = known[name]["type"]
            is_bool_as_number = isinstance(value, bool) and expected != "boolean"
            if value is None and name not in self.schema["required"]:
                continue
            if is_bool_as_number or not isinstance(value, _ACCEPTED[expected]):
                raise ToolError(f"'{name}' has to be of type {expected}.")


def get_tools(can_add: bool) -> Dict[str, Tool]:
    """
    Return the tools by name, always in the same order.

    :param can_add: also the ones that save something
    """
    return {name: tool for name, tool in _load(tuple(app_settings.AI_TOOLS)).items() if can_add or not tool.is_add}


def add_about(instructions: str) -> str:
    """Complete what an AI is told with what the project says about its own tools."""
    return f"{instructions} {app_settings.AI_ABOUT}".strip()


@lru_cache(maxsize=None)
def _load(paths: Tuple[str, ...]) -> Dict[str, Tool]:
    tools: Dict[str, Tool] = {}
    for path in paths:
        module = importlib.import_module(path)
        for is_add, functions in ((False, getattr(module, "READ", [])), (True, getattr(module, "ADD", []))):
            for function in functions:
                tool = _make_tool(f"{module.PREFIX}_{function.__name__}", function, is_add)
                if tool.name in tools:
                    raise ValueError(f"Two AI tools are called {tool.name}")
                tools[tool.name] = tool
    return dict(sorted(tools.items()))


def _make_tool(name: str, function: Callable[..., Any], is_add: bool) -> Tool:
    if not _NAME.fullmatch(name):
        raise ValueError(f"'{name}' can't be the name of an AI tool")
    description, about = _read_docstring(function)
    hints = typing.get_type_hints(function)
    properties, required = {}, []
    for argument, parameter in inspect.signature(function).parameters.items():
        properties[argument] = _get_schema(hints[argument])
        if argument in about:
            properties[argument]["description"] = about[argument]
        if parameter.default is inspect.Parameter.empty:
            required.append(argument)
    schema = {"type": "object", "properties": properties, "required": required, "additionalProperties": False}
    return Tool(name, function, is_add, description, schema)


def _read_docstring(function: Callable[..., Any]) -> Tuple[str, Dict[str, str]]:
    """Split a reST docstring into the text and what it says about each argument."""
    text, *fields = re.split(r"^:param ", inspect.getdoc(function) or "", flags=re.MULTILINE)
    about = {}
    for field in fields:
        name, _, meaning = field.partition(":")
        about[name.strip()] = " ".join(meaning.split())
    return text.strip(), about


def _get_schema(hint: Any) -> Dict[str, Any]:
    """Translate a type hint, e.g. ``Optional[List[str]]``."""
    if typing.get_origin(hint) is typing.Union:
        hint = next(option for option in typing.get_args(hint) if option is not type(None))
    kind = typing.get_origin(hint) or hint
    schema: Dict[str, Any] = {"type": _JSON_TYPES[kind]}
    if kind is list:
        schema["items"] = _get_schema((typing.get_args(hint) or (str,))[0])
    return schema


def to_json(data: Any) -> str:
    """Write a tool's answer. Times are in the time zone of the settings."""
    zone = zoneinfo.ZoneInfo(app_settings.TIMEZONE)

    def convert(value: Any) -> Any:
        if isinstance(value, datetime):
            # Readings come twice a minute. A whole minute, such as the start of a day, stays short.
            precision = "seconds" if value.second else "minutes"
            return (value.astimezone(zone) if timezone.is_aware(value) else value).isoformat(timespec=precision)
        if isinstance(value, date):
            return value.isoformat()
        if isinstance(value, Decimal):
            return float(value)
        raise TypeError(f"{type(value).__name__} can't be written as JSON")

    return json.dumps(data, default=convert, ensure_ascii=False)


def check_tools(**kwargs: Any) -> List[checks.CheckMessage]:
    """Django system check: every module in ``BAMBU_RUN_AI_TOOLS`` can be used."""
    try:
        get_tools(can_add=True)
    except Exception as error:
        return [checks.Error(f"BAMBU_RUN_AI_TOOLS can't be used: {error}", id="bambu_run.E001")]
    return []
