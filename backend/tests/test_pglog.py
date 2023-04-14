import pytest

from telemetry.pglog import fingerprint, parse_log

# Captured from PostgreSQL 16 with log_min_duration_statement = 0.
LOG = """\
2026-03-02 13:35:21.939 UTC [90] @ LOG:  starting PostgreSQL 16.4 on x86_64-pc-linux-gnu, 64-bit
2026-03-02 13:35:22.125 UTC [91] app@shop LOG:  duration: 0.494 ms  statement: select *
\tfrom t where id in (1,2,3) and n = 'x' -- note
2026-03-02 13:35:22.126 UTC [91] app@shop ERROR:  duplicate key value violates unique constraint "t_pkey"
2026-03-02 13:35:22.126 UTC [91] app@shop DETAIL:  Key (id)=(1) already exists.
2026-03-02 13:35:22.127 UTC [92] app@other LOG:  duration: 7.000 ms  statement: select 1
2026-03-02 13:35:22.126 UTC [91] app@shop STATEMENT:  insert into t values (1,'dup')
"""


def test_statement_with_continuation_line():
    first = next(parse_log(LOG.splitlines()))
    assert first.database == "shop"
    assert first.duration_ms == pytest.approx(0.494)
    assert first.fingerprint == "select * from t where id in (?+) and n = ?"
    assert first.ts_ms % 1000 == 125


def test_error_is_joined_to_its_statement_across_other_backends():
    failed = [s for s in parse_log(LOG.splitlines()) if s.is_error]
    assert len(failed) == 1
    assert failed[0].duration_ms is None
    assert failed[0].database == "shop"
    assert failed[0].fingerprint == "insert into t values (?+)"


def test_error_without_statement_is_still_reported():
    line = "2026-03-02 13:35:22 UTC [7] app@shop FATAL:  terminating connection"
    (only,) = parse_log([line])
    assert only.is_error and only.fingerprint == "error: terminating connection"


def test_extended_protocol_counts_only_execute():
    head = "2026-03-02 13:35:22.126 UTC [7] app@shop LOG:  duration: "
    lines = [
        head + "0.100 ms  parse <unnamed>: select $1",
        head + "0.200 ms  bind <unnamed>: select $1",
        head + "0.300 ms  execute <unnamed>: select $1",
    ]
    assert [s.duration_ms for s in parse_log(lines)] == [0.3]


def test_numeric_offset_and_ambiguous_zone():
    tail = " [7] app@shop LOG:  duration: 1.0 ms  statement: select 1"
    utc = next(parse_log(["2026-03-02 12:00:00.000 UTC" + tail]))
    offset = next(parse_log(["2026-03-02 06:00:00.000 -06" + tail]))
    assert utc.ts_ms == offset.ts_ms
    with pytest.raises(ValueError, match="log_timezone"):
        list(parse_log(["2026-03-02 06:00:00.000 CST" + tail]))


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("SELECT * FROM t WHERE a = 1.5e3 AND b='it''s';", "select * from t where a = ? and b=?"),
        ("INSERT INTO t VALUES (1,'a'),(2,'b'),(3,'c')", "insert into t values (?+)"),
        ("select $1, $2", "select ?, ?"),
        ("select col1 from table2", "select col1 from table2"),
        ("select $tag$ body 'x' $tag$", "select ?"),
        ("select 1 -- don't count this\nfrom t where n = 'x'", "select ? from t where n = ?"),
        ("select '--not a comment', 2", "select ?, ?"),
        ("/* it's */ select a from t", "select a from t"),
    ],
)
def test_fingerprint(sql, expected):
    assert fingerprint(sql) == expected
