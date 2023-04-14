import numpy as np
import pytest

from telemetry.detectors import SEQUENCE, Ensemble, TailModel, harmful, sequences
from telemetry.evaluation import evaluate, run
from telemetry.simulate import Fault, make_faults


@pytest.fixture(scope="module")
def model():
    normal = np.random.default_rng(0).normal(size=(400, 5))
    return Ensemble(seed=1).fit(normal, epochs=30)


def test_tail_model_is_calibrated_on_its_own_distribution():
    rng = np.random.default_rng(3)
    tail = TailModel.fit(rng.exponential(size=5000))
    fresh = tail.surprise(rng.exponential(size=50_000))
    assert (fresh >= 1).mean() == pytest.approx(0.1, rel=0.15)
    assert (fresh >= 2).mean() == pytest.approx(0.01, rel=0.35)


def test_tail_model_is_monotonic_and_extrapolates():
    tail = TailModel.fit(np.random.default_rng(4).exponential(size=1000))
    values = tail.surprise(np.linspace(0, 30, 500))
    assert (np.diff(values) >= -1e-9).all()
    # The empirical CDF alone could never exceed log10(1001).
    assert values[-1] > 4


def test_tail_model_handles_constant_scores():
    tail = TailModel.fit(np.ones(100))
    assert np.isfinite(tail.surprise(np.array([0.0, 1.0, 2.0]))).all()


def test_harmful_ignores_improvements():
    row = np.array([[-9.0, -9.0, -9.0, -9.0, 0.0]])
    assert harmful(row).max() == 0
    assert harmful(np.array([[0, 0, 0, 0, -5.0]])).max() == 5


def test_sequences_put_the_newest_step_last():
    residual = np.arange(20.0).reshape(4, 5)
    blocks = sequences(residual)
    assert blocks.shape == (4, SEQUENCE * 5)
    np.testing.assert_array_equal(blocks[3, -5:], residual[3])
    np.testing.assert_array_equal(blocks[0, :-5], 0)


def test_score_flags_faults_and_names_the_driver(model):
    rows = np.zeros((3, 5))
    rows[1, 3] = 10.0
    rows[2, :3] = -10.0
    score, driver = model.score(rows)
    assert score[1] > 3 and driver[1] == "errors"
    assert score[0] < 1.5
    assert score[2] <= 1.0


def test_fit_is_reproducible():
    data = np.random.default_rng(5).normal(size=(120, 5))
    a, _ = Ensemble(seed=7).fit(data, epochs=5).score(data)
    b, _ = Ensemble(seed=7).fit(data, epochs=5).score(data)
    np.testing.assert_allclose(a, b, rtol=1e-5)


def test_guards():
    with pytest.raises(ValueError):
        Ensemble().fit(np.zeros((10, 5)))
    with pytest.raises(RuntimeError):
        Ensemble().score(np.zeros((1, 5)))


def test_faults_do_not_overlap():
    faults = make_faults(np.random.default_rng(0), 1000, 12, 100)
    for a, b in zip(faults, faults[1:]):
        assert a.start + a.length <= b.start


def test_evaluate_counts_delay_and_false_alarms():
    labels = np.zeros(20, bool)
    labels[5:9] = True
    score = np.zeros(20)
    score[[7, 8, 15]] = 5
    report = evaluate(score, labels, [Fault("drop", 5, 4, 1.0)], 0, 3.0)
    assert report.mean_delay == 2
    assert report.incident_recall == 1
    assert report.precision == pytest.approx(2 / 3)


def test_detection_quality_on_simulated_faults():
    report = run(seed=1)
    assert report.roc_auc > 0.95
    assert report.precision > 0.8
    assert report.incident_recall >= 0.8
