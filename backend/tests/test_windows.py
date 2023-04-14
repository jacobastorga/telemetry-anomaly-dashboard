import numpy as np
import pytest

from telemetry.windows import WindowStats, aggregate, residuals, signals


def stats(count=100, errors=0, p50=10.0, p95=20.0, p99=30.0, start=0):
    return WindowStats(start, count, errors, p50, p95, p99)


def test_aggregate_keeps_empty_windows_and_ignores_out_of_range():
    ts = np.array([5, 10, 210, 999], dtype=np.int64)
    out = aggregate(ts, np.array([1.0, 3.0, 9.0, 50.0]), np.array([0, 1, 0, 1], bool), 0, 200, 100)
    assert [w.count for w in out] == [2, 0, 1]
    assert out[0].p50 == 2.0 and out[0].errors == 1
    assert out[1].p50 is None
    assert out[2].start == 200


def test_aggregate_is_independent_of_sample_order():
    rng = np.random.default_rng(0)
    ts = rng.integers(0, 1000, 300)
    latency = rng.exponential(10, 300)
    bad = rng.random(300) < 0.1
    shuffled = rng.permutation(300)
    a = aggregate(ts, latency, bad, 0, 900, 100)
    b = aggregate(ts[shuffled], latency[shuffled], bad[shuffled], 0, 900, 100)
    assert a == b


def test_window_with_only_failed_statements_has_no_latency():
    (w,) = aggregate(np.array([1, 2]), np.array([np.nan, np.nan]), np.array([True, True]), 0, 0, 100)
    assert (w.count, w.errors, w.p50) == (2, 2, None)


def test_outage_changes_traffic_only():
    rows = signals([stats(), stats(count=0, p50=None, p95=None, p99=None)])
    np.testing.assert_allclose(rows[0, :4], rows[1, :4])
    assert rows[1, 4] == 0.0


def test_signals_are_finite_when_nothing_has_latency():
    empty = stats(count=0, p50=None, p95=None, p99=None)
    assert np.isfinite(signals([empty, empty])).all()


def test_residuals_do_not_look_ahead():
    values = np.random.default_rng(1).normal(size=(60, 5))
    full = residuals(values, 20)
    truncated = residuals(values[:40], 20)
    np.testing.assert_array_equal(full[:40], truncated)


def test_residuals_survive_contaminated_baseline():
    values = np.random.default_rng(2).normal(size=(80, 5))
    values[30:40] += 50
    out = residuals(values, 40)
    assert np.abs(out[45:60]).max() < 8
    assert out[30].min() > 10


def test_constant_signal_does_not_divide_by_zero():
    values = np.zeros((30, 5))
    values[-1] = 0.01
    assert residuals(values, 20)[-1].max() == pytest.approx(0.01 / 0.03)


def test_error_burst_stands_out_from_occasional_single_errors():
    rng = np.random.default_rng(6)
    windows = [stats(count=80, errors=int(e)) for e in rng.binomial(1, 0.4, 100)]
    windows.append(stats(count=80, errors=16))
    assert residuals(signals(windows), 60)[-1, 3] > 4
