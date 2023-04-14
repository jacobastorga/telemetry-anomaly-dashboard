"""Parser for PostgreSQL stderr logs.

Expects log_line_prefix = '%m [%p] %u@%d ' and log_min_duration_statement >= 0
(or log_duration together with log_statement). Lines that do not start with the
prefix are continuations of the previous entry, as PostgreSQL writes them.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

_PREFIX = re.compile(
    r"^(?P<ts>\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(?:\.\d{1,6})?) (?P<tz>[A-Z]{2,5}|[+-]\d\d(?::?\d\d)?) "
    r"\[(?P<pid>\d+)\] (?P<user>[^@\s]*)@(?P<db>\S*) "
    r"(?P<level>[A-Z0-9]+):\s+(?P<message>.*)$"
)
_DURATION = re.compile(
    r"^duration: (?P<ms>\d+(?:\.\d+)?) ms(?:\s+(?P<kind>statement|parse|bind|execute|plan)"
    r"(?:\s+[^:]*)?:\s*(?P<sql>.*))?$",
    re.DOTALL,
)

_ERROR_LEVELS = {"ERROR", "FATAL", "PANIC"}

# Comments and strings are matched by one pattern, leftmost first. Doing them in
# separate passes breaks on an apostrophe in a comment or a -- inside a string.
_COMMENT_OR_STRING = re.compile(
    r"(?P<comment>/\*.*?\*/|--[^\n]*)"
    r"|\$(?P<tag>\w*)\$.*?\$(?P=tag)\$"
    r"|[eE]?'(?:[^'\\]|\\.|'')*'",
    re.DOTALL,
)
_NUMBER = re.compile(r"(?<![\w$])-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b")
_PARAM = re.compile(r"\$\d+")
_LIST = re.compile(r"\(\s*\?(?:\s*,\s*\?)+\s*\)")
_ROWS = re.compile(r"\(\?\+?\)(?:\s*,\s*\(\?\+?\))+")


@dataclass
class _Entry:
    ts_ms: int
    pid: int
    database: str
    level: str
    lines: list[str] = field(default_factory=list)

    @property
    def message(self) -> str:
        return "\n".join(self.lines)


@dataclass(frozen=True)
class Statement:
    ts_ms: int
    database: str
    fingerprint: str
    duration_ms: float | None
    is_error: bool


def fingerprint(sql: str) -> str:
    """Collapse literals so that calls with different arguments group together."""
    text = _COMMENT_OR_STRING.sub(lambda m: " " if m["comment"] else "?", sql)
    text = _PARAM.sub("?", text)
    text = _NUMBER.sub("?", text)
    text = re.sub(r"\s+", " ", text).strip().rstrip(";").strip()
    text = _LIST.sub("(?+)", text)
    text = _ROWS.sub("(?+)", text)
    return text.lower()[:500]


def _offset(tz: str) -> timezone:
    if tz in ("UTC", "GMT"):
        return timezone.utc
    match = re.fullmatch(r"([+-])(\d\d):?(\d\d)?", tz)
    if match is None:
        # Names such as CST are ambiguous. Guessing would shift every sample.
        raise ValueError(f"unsupported time zone {tz!r}; set log_timezone = 'UTC'")
    sign = -1 if match[1] == "-" else 1
    return timezone(sign * timedelta(hours=int(match[2]), minutes=int(match[3] or 0)))


def _entries(lines: Iterable[str]) -> Iterator[_Entry]:
    current: _Entry | None = None
    for raw in lines:
        line = raw.rstrip("\r\n")
        match = _PREFIX.match(line)
        if match is None:
            if current is not None:
                current.lines.append(line.lstrip("\t"))
            continue
        if current is not None:
            yield current
        fmt = "%Y-%m-%d %H:%M:%S.%f" if "." in match["ts"] else "%Y-%m-%d %H:%M:%S"
        moment = datetime.strptime(match["ts"], fmt).replace(tzinfo=_offset(match["tz"]))
        current = _Entry(
            ts_ms=round(moment.timestamp() * 1000),
            pid=int(match["pid"]),
            database=match["db"] or "unknown",
            level=match["level"],
            lines=[match["message"]],
        )
    if current is not None:
        yield current


def parse_log(lines: Iterable[str]) -> Iterator[Statement]:
    """Yield one Statement per completed or failed query.

    Error entries carry the SQL in a following STATEMENT entry from the same
    backend, so an error is held back until that line, or anything else from the
    same process, shows up.
    """
    pending: dict[int, _Entry] = {}

    def flush(entry: _Entry, sql: str | None) -> Statement:
        label = fingerprint(sql) if sql else f"error: {entry.lines[0]}"[:500]
        return Statement(entry.ts_ms, entry.database, label, None, True)

    for entry in _entries(lines):
        held = pending.get(entry.pid)
        if entry.level == "STATEMENT":
            if held is not None:
                del pending[entry.pid]
                yield flush(held, entry.message)
            continue
        if entry.level in {"DETAIL", "HINT", "CONTEXT", "QUERY", "LOCATION"}:
            continue
        if held is not None:
            del pending[entry.pid]
            yield flush(held, None)
        if entry.level in _ERROR_LEVELS:
            pending[entry.pid] = entry
            continue
        if entry.level != "LOG":
            continue
        match = _DURATION.match(entry.message)
        # parse and bind are phases of one extended-protocol call. Counting them
        # would triple the throughput of clients that use prepared statements.
        # auto_explain plans repeat a duration that is also logged on its own.
        if match is None or match["kind"] in ("parse", "bind", "plan"):
            continue
        yield Statement(
            ts_ms=entry.ts_ms,
            database=entry.database,
            fingerprint=fingerprint(match["sql"]) if match["sql"] else "unknown",
            duration_ms=float(match["ms"]),
            is_error=False,
        )
    for entry in pending.values():
        yield flush(entry, None)
