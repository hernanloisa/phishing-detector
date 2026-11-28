"""Train/test split grouped by registrable domain.

All the hostnames of one registrable domain (google.com, mail.google.com, maps.google.com) go to the same side. Otherwise the model would see a domain
while training and be "tested" on its sibling, and the test would overrate how well it handles domains it has never seen, which is the real use case
(new domains from Certificate Transparency).

The split is also stratified: both sides keep the share of phishing.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.model_selection import StratifiedGroupKFold

SEED = 42
TEST_SIZE = 0.2  # one fold out of five

def grouped_split(df: pd.DataFrame, seed: int = SEED) -> tuple[np.ndarray, np.ndarray]:
    """Returns the positional indices (train, test) of an 80/20 grouped, stratified split."""
    splitter = StratifiedGroupKFold(n_splits=round(1 / TEST_SIZE), shuffle=True, random_state=seed)

    train_idx, test_idx = next(
        splitter.split(df, df["is_phishing"], groups=df["registrable_domain"])
    )

    return train_idx, test_idx


def cv_splitter(seed: int = SEED, n_splits: int = 5) -> StratifiedGroupKFold:
    """Same grouping for cross-validation inside the training set."""
    
    return StratifiedGroupKFold(n_splits=n_splits, shuffle=True, random_state=seed)
