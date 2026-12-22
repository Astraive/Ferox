"""Strict JSON reading, canonical bytes and typed diagnostics, shared by every Ferox record."""
from collections.abc import Iterable
from dataclasses import dataclass
import hashlib
import json


@dataclass(frozen=True)
class Diagnostic:
    """One refused field. The code is stable; the message is for people and may change."""
    code: str
    path: str  # JSON Pointer; "/" is the whole document
    message: str
    subject: str | None = None  # the affected input, by its key
    related: tuple[str, ...] = ()  # other records or inputs that belong to the same finding

    def __str__(self) -> str:
        subject = f" ({self.subject})" if self.subject else ""
        related = f" [{', '.join(self.related)}]" if self.related else ""
        return f"{self.path}: {self.code}: {self.message}{subject}{related}"


class Refusal(Exception):
    """An input that must not be used, with every reason found."""

    def __init__(self, diagnostics: Iterable[Diagnostic]):
        self.diagnostics = tuple(diagnostics)
        super().__init__("\n".join(map(str, self.diagnostics)))


def refuse(code: str, path: str, message: str, **details) -> Refusal:
    return Refusal([Diagnostic(code, path, message, **details)])


def pointer(*parts: str | int) -> str:
    return "/" + "/".join(str(part).replace("~", "~0").replace("/", "~1") for part in parts)


def parse_json(data: bytes) -> object:
    """Read UTF-8 JSON. Repeated keys, NaN and endless numbers are refused; readers would silently pick a value."""
    def unique(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise refuse("duplicate-key", "/", f"the object key {key!r} is repeated")
            value[key] = item
        return value

    def constant(name):
        raise refuse("invalid-json", "/", f"{name} is not JSON")

    try:
        value = json.loads(data.decode("utf-8"), object_pairs_hook=unique, parse_constant=constant)
        canonical_bytes(value)  # half of a surrogate pair can be escaped in JSON, but not written as UTF-8
        return value
    except (ValueError, RecursionError) as error:  # also bad UTF-8, 1e999 and numbers of thousands of digits
        raise refuse("invalid-json", "/", str(error)) from error


def canonical_bytes(value: object) -> bytes:
    """One spelling per value: sorted keys, no blanks, UTF-8. Lists keep their order."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def sha256(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()
