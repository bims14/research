"""Optional chronological CatBoost benchmark. Requires CatBoost, NumPy and scikit-learn."""
import csv
import re
from pathlib import Path

import numpy as np
from catboost import CatBoostClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, log_loss

from prepare import OUT, read


def main():
    fit_source = Path(__file__).with_name("fit.cpp").read_text()
    feature_spec = re.search(r"bidFeatures\s*=\s*\{([^}]+)\}", fit_source)
    features = re.findall(r'"([^"]+)"', feature_spec.group(1))
    records = list(read("bid_features.csv"))
    x = np.asarray([[float(r[f]) for f in features] for r in records], dtype=np.float32)
    day = np.asarray([int(r["day"]) for r in records])
    win = np.asarray([int(r["win"]) for r in records])
    done = np.asarray([int(r["done"]) for r in records])
    configuration = dict(iterations=400, depth=6, learning_rate=.05, loss_function="Logloss",
                         random_seed=402, allow_writing_files=False, verbose=False, thread_count=4)
    with (OUT / "catboost_metrics.csv").open("w", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(["task", "model", "period", "n", "log_loss", "brier", "pr_auc", "ece", "base_rate"])
        for task, y, active in (("win", win, day >= 1), ("done", done, win == 1)):
            train = active & (day <= 14)
            calibration = active & (day >= 15) & (day <= 16)
            validation = active & (day == 17)
            diagnostic = active & (day >= 18)
            models = [("catboost", {})]
            if task == "win":
                models.append(("monotonic_catboost", {"monotone_constraints": {features.index("markup"): -1}}))
            for name, options in models:
                model = CatBoostClassifier(**configuration, **options)
                model.fit(x[train], y[train])
                raw = model.predict(x[calibration], prediction_type="RawFormulaVal").reshape(-1, 1)
                platt = LogisticRegression(max_iter=1000).fit(raw, y[calibration])
                for period, subset in (("validation", validation), ("diagnostic_test", diagnostic)):
                    observed = y[subset]
                    raw = model.predict(x[subset], prediction_type="RawFormulaVal").reshape(-1, 1)
                    p = platt.predict_proba(raw)[:, 1]
                    bins = np.minimum((p*10).astype(int), 9)
                    ece = sum(abs(np.sum(observed[bins == i]-p[bins == i])) for i in range(10))/len(p)
                    writer.writerow([task, name, period, len(p), log_loss(observed, p),
                                     brier_score_loss(observed, p), average_precision_score(observed, p),
                                     ece, np.mean(observed)])


if __name__ == "__main__":
    main()
