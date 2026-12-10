"""Stage 10: the champion/challenger promotion rule."""
import numpy as np

from training import challenge


def _m(ap, recall, rows=100):
    return {"average_precision": ap, "recall": recall, "rows": rows}


def _scores(base_recall, ct_ap, fresh_recall, fresh_rows=50):
    return {"base": _m(0.9, base_recall), "ct": _m(ct_ap, 0.9), "fresh": _m(None, fresh_recall, fresh_rows)}


def test_promotes_when_ct_improves_and_nothing_else_drops():
    assert challenge.decide(_scores(0.80, 0.50, 0.60), _scores(0.79, 0.70, 0.62), True) == (True, [])


def test_rejects_a_small_ct_gain():
    promote, reasons = challenge.decide(_scores(0.80, 0.50, 0.60), _scores(0.80, 0.505, 0.60), True)
    assert not promote and "CT average precision gain" in reasons[0]


def test_rejects_a_real_loss_on_the_base_population():
    promote, reasons = challenge.decide(_scores(0.80, 0.50, 0.60), _scores(0.70, 0.70, 0.60), True)
    assert not promote and "base recall drop" in reasons[0]


def test_fresh_counts_only_with_enough_rows():
    champion, challenger = _scores(0.80, 0.50, 0.90, fresh_rows=5), _scores(0.80, 0.70, 0.10, fresh_rows=5)
    assert challenge.decide(champion, challenger, True)[0]
    champion["fresh"]["rows"] = challenger["fresh"]["rows"] = 50
    promote, reasons = challenge.decide(champion, challenger, True)
    assert not promote and "fresh recall drop" in reasons[0]


def test_control_cases_are_mandatory():
    promote, reasons = challenge.decide(_scores(0.80, 0.50, 0.60), _scores(0.80, 0.70, 0.60), False)
    assert not promote and reasons == ["control cases failed"]


def test_evaluate_reports_average_precision_and_flagged_share():
    out = challenge.evaluate(np.array([0, 0, 1, 1]), np.array([0.1, 0.6, 0.4, 0.9]))
    assert out["rows"] == 4
    assert out["flagged_share"] == 0.5
    assert out["average_precision"] == 0.8333
