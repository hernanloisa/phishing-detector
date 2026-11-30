"""Fixed control cases that every model version must be checked against.

The test set says how a model does on average; the control cases say whether it makes the specific mistakes this work cares about (docs/tfi/01-datos-y-sesgo.md):

  legit_subdomain   subdomains of well-known legitimate domains (mail.google.com, auth.afip.gob.ar). The structure bias
                    would flag them. MANDATORY: a version is not promoted if it flags half or more of them.

  legit_bare        real legitimate bare domains, the easy case.

  phishing_pattern  invented hostnames that follow known phishing patterns (brand in the subdomain, combosquatting, random names).
                    They are examples of patterns, not real sites.

The cases live in control_cases.csv, next to this module and versioned with the code, so every model version records which cases it passed.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

import pandas as pd

from core.features import extract_one

CASES_FILE = Path(__file__).with_name("control_cases.csv")
MANDATORY_GROUP = "legit_subdomain"
MAX_FLAGGED_MANDATORY = 0.5  # flagging half or more of them blocks promotion


def load_cases(path: Path = CASES_FILE) -> pd.DataFrame:
    return pd.read_csv(path, keep_default_na=False)


def evaluate(score: Callable[[pd.DataFrame], list], threshold: float = 0.5,
             cases: pd.DataFrame | None = None) -> dict:
    """Runs the control cases through a model.

    score: takes a features DataFrame (core.features columns) and returns the
    probability of phishing for each row, e.g. lambda X: model.predict_proba(X)[:, 1].
    """
    cases = load_cases() if cases is None else cases
    features = pd.DataFrame([extract_one(h) for h in cases["hostname"]])
    result = cases.assign(score=[round(float(s), 4) for s in score(features)])
    result["flagged"] = (result["score"] >= threshold).astype(int)
    result["correct"] = result["flagged"] == result["expected"]

    groups = {}
    for name, group in result.groupby("group", sort=False):
        groups[name] = {
            "cases": int(len(group)),
            "correct": int(group["correct"].sum()),
            "pct_flagged": round(100 * float(group["flagged"].mean()), 2),
            "mistakes": group.loc[~group["correct"], ["hostname", "score"]].to_dict("records"),
        }
    flagged_mandatory = result.loc[result["group"] == MANDATORY_GROUP, "flagged"].mean()
    return {
        "threshold": threshold,
        "groups": groups,
        "mandatory_group": MANDATORY_GROUP,
        "passed": bool(flagged_mandatory < MAX_FLAGGED_MANDATORY),
    }
