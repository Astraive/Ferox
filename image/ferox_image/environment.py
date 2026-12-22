"""The settings that a build may see: image/build-environment.json. Nothing else of the caller's environment gets in."""
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
import re

from .documents import Diagnostic, Refusal, parse_json, pointer, refuse
from .lock import Fields

SCOPES = ("host", "stage")  # scripts/build-iso.sh itself, and the programs in the build root


@dataclass(frozen=True)
class Scope:
    fixed: Mapping[str, str]
    passed: Mapping[str, str]  # taken from the caller when it is set there, each with the reason
    required: Mapping[str, str]  # named by the build for each run, each with its meaning


def decode(data: bytes) -> dict[str, Scope]:
    found: list[Diagnostic] = []
    top = Fields(found, parse_json(data), (), "schemaVersion kind host stage")
    if top.value.get("schemaVersion") != 1:
        top.wrong("unknown-version", "schemaVersion", "only version 1 is defined")
    scopes = {}
    for name in SCOPES:
        fields = Fields(found, top.value.get(name), (name,), "set pass require")
        parts = []
        for part in ("set", "pass", "require"):
            values = fields.value.get(part)
            if not isinstance(values, dict) or not all(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key)
                                                       and isinstance(value, str) and value for key, value in values.items()):
                found.append(Diagnostic("invalid-value", pointer(name, part), "must be an object of names with a text each"))
                values = {}
            parts.append(values)
        scopes[name] = Scope(*parts)
    if found:
        raise Refusal(found)
    return scopes


def effective(scope: Scope, inherited: Mapping[str, str], given: Mapping[str, str]) -> dict[str, str]:
    """The whole environment of a program. A setting that is missing or not declared is named, never its value."""
    found = [Diagnostic("missing-setting", pointer(name), f"has to be named for each run. {meaning}", subject=name)
             for name, meaning in scope.required.items() if not given.get(name)]
    found += [Diagnostic("undeclared-setting", pointer(name), "image/build-environment.json does not declare it",
                         subject=name) for name in given if name not in scope.required]
    if found:
        raise Refusal(found)
    return {**scope.fixed, **{name: inherited[name] for name in scope.passed if inherited.get(name)}, **given}


def source_date_epoch(inputs: object) -> str:
    """The one time source of a build: the date of the pinned snapshot. The clock of the computer is never asked."""
    snapshot = inputs.get("snapshot") if isinstance(inputs, dict) else None
    day = snapshot.get("date") if isinstance(snapshot, dict) else None
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day or ""):
            raise ValueError
        return str(int(datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()))
    except (TypeError, ValueError):
        raise refuse("missing-time-source", "/snapshot/date", "must be a date such as 2026-12-15; the builder's clock "
                     "does not take its place", subject="SOURCE_DATE_EPOCH") from None
