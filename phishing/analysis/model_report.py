"""Stage 2 report: comparison of model versions, threshold and feature importance.

It reads the version metadata kept in git (docs/tfi/reportes/versiones/*.json)
and, for one chosen version, loads its model from the local registry to study:
  - the decision threshold: precision, recall and errors on the test set for thresholds from 0.20 to 0.60 (the model decides with 0.50 by default);
  - which features weigh most in its decisions, to check that the model does not hang on a single "too obvious" variable.

The threshold table is descriptive: it is computed on the test set. Picking a production threshold from it would tune on test data, so that choice is left
to the retraining stage, with data the model has not been evaluated on.

Outputs: docs/tfi/reportes/02_modelo.md, 02_modelo.json and figs/02_*.png

Usage (from the phishing/ folder):
    python -m analysis.model_report                     # best F1 on the latest dataset
    python -m analysis.model_report --version v20261130_211552
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from analysis.explore import REPORTS_DIR
from analysis.report import BG, GRID, INK, MUTED, _n, _pct, _style
from core.controls import load_cases
from core.features import FEATURE_COLUMNS, extract_frame
from core.split import grouped_split
from training.registry import REGISTRY_DIR, VERSIONS_REPORT_DIR, load_model
from training.train import PROCESSED_DIR, metrics

# Categorical slots 1-3 of the validated palette, one per algorithm.
ALGO_COLORS = {"logreg": "#2a78d6", "random_forest": "#eb6834", "lightgbm": "#1baf7a"}
ALGO_NAMES = {"logreg": "Regresión Logística", "random_forest": "Random Forest",
              "lightgbm": "LightGBM"}
THRESHOLDS = [round(t, 2) for t in np.arange(0.20, 0.61, 0.05)]


def load_versions(folder: Path = VERSIONS_REPORT_DIR) -> list[dict]:
    return [json.loads(path.read_text()) for path in sorted(folder.glob("v*.json"))]


def latest_round(versions: list[dict]) -> list[dict]:
    """Versions trained on the same dataset as the newest version."""
    sha = versions[-1]["dataset"]["sha256"]
    return [version for version in versions if version["dataset"]["sha256"] == sha]


def threshold_table(version: dict, registry: Path) -> list[dict]:
    """Rebuilds the test set of a version and scores it at several thresholds."""
    model = load_model(version["version"], registry)
    dataframe = pd.read_csv(PROCESSED_DIR / version["dataset"]["file"], keep_default_na=False)
    dataframe = dataframe[~dataframe["hostname"].isin(set(load_cases()["hostname"]))].reset_index(drop=True)
    _, test_idx = grouped_split(dataframe, seed=version["results"]["seed"])
    X = extract_frame(dataframe.iloc[test_idx])[FEATURE_COLUMNS]
    y = dataframe["is_phishing"].to_numpy()[test_idx]
    proba = model.predict_proba(X)[:, 1]
    rows = []
    for t in THRESHOLDS:
        m = metrics(y, proba, threshold=t)
        rows.append({"threshold": t, "precision": m["precision"], "recall": m["recall"],
                     "f1": m["f1"], "false_alarms": m["confusion_matrix"]["fp"],
                     "missed_phishing": m["confusion_matrix"]["fn"]})
    return rows


def feature_importance(version: dict, registry: Path) -> dict[str, float]:
    """Share of importance per feature; the one-hot TLD columns are added up as "tld"."""
    model = load_model(version["version"], registry)
    names = model.named_steps["encode"].get_feature_names_out()
    clf = model.named_steps["classify"]
    if hasattr(clf, "booster_"):
        values = clf.booster_.feature_importance(importance_type="gain")
    elif hasattr(clf, "feature_importances_"):
        values = clf.feature_importances_
    else:  # logistic regression: size of the coefficient on scaled features
        values = np.abs(clf.coef_[0])
    totals: dict[str, float] = {}
    for name, value in zip(names, values):
        key = "tld" if name.startswith("tld__") else name.split("__", 1)[-1]
        totals[key] = totals.get(key, 0.0) + float(value)
    total = sum(totals.values()) or 1.0
    return dict(sorted(((k, round(100 * value / total, 2)) for k, value in totals.items()),
                       key=lambda kv: -kv[1]))


def _new_figure(size):
    fig, ax = plt.subplots(figsize=size, dpi=150)
    fig.patch.set_facecolor(BG)
    _style(ax)
    return fig, ax


def plot_versions(round_versions: list[dict], path: Path) -> None:
    metric_names = ["precision", "recall", "f1", "roc_auc"]
    labels = ["Precisión", "Recall", "F1", "ROC-AUC"]
    fig, ax = _new_figure((8, 4.2))
    n = len(round_versions)
    h = 0.8 / n
    y = np.arange(len(metric_names))

    for i, version in enumerate(round_versions):
        algo = version["results"]["algorithm"]
        values = [100 * version["results"]["test"][m] for m in metric_names]
        bars = ax.barh(y + (i - (n - 1) / 2) * h, values, h * 0.92,
                       color=ALGO_COLORS.get(algo, MUTED), label=ALGO_NAMES.get(algo, algo))
        for bar in bars:
            ax.text(bar.get_width() + 0.5, bar.get_y() + bar.get_height() / 2,
                    f"{bar.get_width():.1f}", va="center", fontsize=7, color=MUTED)
            
    ax.set_yticks(y, labels, fontsize=9, color=INK)
    ax.invert_yaxis()
    ax.set_xlim(40, 100)
    ax.set_xlabel("% en el conjunto de test", fontsize=9, color=MUTED)
    ax.legend(frameon=False, fontsize=9, loc="lower left", bbox_to_anchor=(0, 1.0),ncol=n, handlelength=1.2, borderaxespad=0.2)
    ax.set_title("Comparación de versiones sobre el mismo dataset", loc="left", fontsize=11, color=INK, pad=24)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def plot_threshold(rows: list[dict], path: Path) -> None:
    fig, ax = _new_figure((8, 4))
    ax.yaxis.grid(True, color=GRID, linewidth=0.8)
    t = [row["threshold"] for row in rows]
    for key, label, color in (("precision", "Precisión", "#2a78d6"),
                              ("recall", "Recall", "#eb6834"),
                              ("f1", "F1", "#1baf7a")):
        values = [100 * row[key] for row in rows]
        ax.plot(t, values, color=color, linewidth=2, marker="o", markersize=4, label=label)
        ax.text(t[-1] + 0.008, values[-1], label, va="center", fontsize=8, color=INK)

    ax.axvline(0.5, color=MUTED, linewidth=1, linestyle="--")
    ax.text(0.505, ax.get_ylim()[0] + 1, "umbral actual", fontsize=8, color=MUTED)
    ax.set_xlim(t[0] - 0.02, t[-1] + 0.07)
    ax.set_xlabel("Umbral de decisión (score a partir del cual se marca phishing)", fontsize=9, color=MUTED)
    ax.set_ylabel("% en test", fontsize=9, color=MUTED)
    ax.set_title("Cómo cambian precisión y recall según el umbral", loc="left", fontsize=11, color=INK)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def plot_importance(importance: dict[str, float], path: Path, top: int = 12) -> None:
    items = list(importance.items())[:top]
    fig, ax = _new_figure((8, 4.4))
    bars = ax.barh([key for key, _ in items], [value for _, value in items], 0.6, color="#1baf7a")
    for bar in bars:
        ax.text(bar.get_width() + 0.3, bar.get_y() + bar.get_height() / 2,
                f"{bar.get_width():.1f}%", va="center", fontsize=8, color=MUTED)
    ax.invert_yaxis()
    ax.tick_params(axis="y", labelsize=9, labelcolor=INK)
    ax.set_xlabel("% de la importancia total", fontsize=9, color=MUTED)
    ax.set_title("Qué features pesan más en las decisiones", loc="left", fontsize=11, color=INK)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def write_markdown(versions, round_versions, chosen, thresholds, importance, path: Path) -> None:
    def name(version):
        return ALGO_NAMES.get(version["results"]["algorithm"], version["results"]["algorithm"])

    lines = [
        "# Etapa 2 — Comparación de versiones del modelo",
        "",
        "> Generado por `phishing/analysis/model_report.py` a partir de "
        "`reportes/versiones/*.json`. No editar a mano: se regenera.",
        "",
        "## 1. Todas las versiones",
        "",
        "| Versión | Algoritmo | Dataset | F1 test | Recall test | Controles |",
        "|---|---|---|---:|---:|---|",
    ]
    for version in versions:
        result = version["results"]
        lines.append(f"| `{version['version']}` | {name(version)} | `{version['dataset']['file']}` | "
                     f"{_pct(result['test']['f1'])} | {_pct(result['test']['recall'])} | "
                     f"{'pasa' if result['controls']['passed'] else 'NO pasa'} |")
    lines += [
        "",
        "Solo son comparables las versiones entrenadas sobre el mismo dataset "
        "(mismo hash, misma división de test).",
        "",
        f"## 2. Versiones sobre el dataset actual (`{round_versions[-1]['dataset']['file']}`)",
        "",
        "| | " + " | ".join(name(version) for version in round_versions) + " |",
        "|---|" + "---:|" * len(round_versions),
    ]
    rows = [
        ("Versión", lambda v: f"`{v['version']}`"),
        ("Accuracy", lambda v: _pct(v["results"]["test"]["accuracy"])),
        ("Precisión", lambda v: _pct(v["results"]["test"]["precision"])),
        ("Recall", lambda v: _pct(v["results"]["test"]["recall"])),
        ("F1", lambda v: _pct(v["results"]["test"]["f1"])),
        ("ROC-AUC", lambda v: _n(v["results"]["test"]["roc_auc"], "{:.4f}")),
        ("F1 en train", lambda v: _pct(v["results"]["train"]["f1"])),
        ("Falsas alarmas (test)", lambda v: _n(v["results"]["test"]["confusion_matrix"]["fp"])),
        ("Phishing escapados (test)",
         lambda v: _n(v["results"]["test"]["confusion_matrix"]["fn"])),
        ("Controles correctos", lambda v: str(sum(
            g["correct"] for g in v["results"]["controls"]["groups"].values())) + "/" + str(sum(
            g["cases"] for g in v["results"]["controls"]["groups"].values()))),
        ("Tamaño del modelo", lambda v: _n(v["model_file"]["size_kb"], "{:,.1f}") + " KB"),
        ("Entrenamiento (s)", lambda v: _n(v["results"]["timings"]["train_seconds"], "{:.1f}")),
        ("Predicción (ms por hostname)",
         lambda v: _n(v["results"]["timings"]["predict_ms_per_hostname"], "{:.4f}")),
        ("Hiperparámetros", lambda v: f"`{v['results']['params']}`"),
    ]
    for label, fn in rows:
        lines.append(f"| {label} | " + " | ".join(fn(version) for version in round_versions) + " |")
    lines += ["", "![Comparación de versiones](figs/02_versiones.png)", ""]

    cv_versions = [version for version in round_versions if "cross_validation" in version["results"]]
    if cv_versions:
        lines += ["## 3. Validación cruzada (5 particiones agrupadas por dominio)", ""]
        for version in cv_versions:
            cv = version["results"]["cross_validation"]
            lines += [f"**{name(version)}** ({_n(cv['seconds'], '{:.0f}')} s):", "",
                      "| Hiperparámetros | F1 promedio | ± | Recall | Precisión |",
                      "|---|---:|---:|---:|---:|"]
            for row in sorted(cv["table"], key=lambda r: -r["mean_f1"]):
                best = " **(elegida)**" if row["params"] == cv["best_params"] else ""
                lines.append(f"| `{row['params']}`{best} | {_pct(row['mean_f1'])} | "
                             f"{_n(row['std_f1'], '{:.4f}')} | {_pct(row['mean_recall'])} | "
                             f"{_pct(row['mean_precision'])} |")
            lines.append("")

    lines += [
        f"## 4. Umbral de decisión ({name(chosen)}, `{chosen['version']}`)",
        "",
        "Descriptivo: calculado sobre el test. Elegir el umbral de producción con esta tabla "
        "sería ajustar con datos de test; esa elección queda para la etapa de reentrenamiento.",
        "",
        "| Umbral | Precisión | Recall | F1 | Falsas alarmas | Phishing escapados |",
        "|---:|---:|---:|---:|---:|---:|",
        *[f"| {_n(r['threshold'], '{:.2f}')}{' (actual)' if r['threshold'] == 0.5 else ''} | "
          f"{_pct(r['precision'])} | {_pct(r['recall'])} | {_pct(r['f1'])} | "
          f"{_n(r['false_alarms'])} | {_n(r['missed_phishing'])} |" for r in thresholds],
        "",
        "![Umbral](figs/02_umbral.png)",
        "",
        f"## 5. Importancia de las features ({name(chosen)})",
        "",
        "| Feature | % de la importancia |",
        "|---|---:|",
        *[f"| `{key}` | {_n(value, '{:.2f}')} % |" for key, value in importance.items()],
        "",
        "![Importancia](figs/02_importancia.png)",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--version", help="default: best test F1 on the latest dataset")
    parser.add_argument("--registry", type=Path, default=REGISTRY_DIR)
    parser.add_argument("--out-dir", type=Path, default=REPORTS_DIR)
    args = parser.parse_args()

    versions = load_versions()
    round_versions = latest_round(versions)
    if args.version:
        chosen = next(version for version in versions if version["version"] == args.version)
    else:
        chosen = max(round_versions, key=lambda v: v["results"]["test"]["f1"])
    print(f"Versions: {len(versions)} | on the latest dataset: {len(round_versions)}")
    print(f"Chosen for threshold and importance: {chosen['version']} "
          f"({chosen['results']['algorithm']})")

    thresholds = threshold_table(chosen, args.registry)
    importance = feature_importance(chosen, args.registry)

    figs = args.out_dir / "figs"
    figs.mkdir(parents=True, exist_ok=True)
    plot_versions(round_versions, figs / "02_versiones.png")
    plot_threshold(thresholds, figs / "02_umbral.png")
    plot_importance(importance, figs / "02_importancia.png")
    write_markdown(versions, round_versions, chosen, thresholds, importance, args.out_dir / "02_modelo.md")
    (args.out_dir / "02_modelo.json").write_text(json.dumps(
        {"chosen": chosen["version"], "thresholds": thresholds, "importance": importance},
        indent=2))

    print("\nThreshold  precision  recall  F1      false alarms  missed")
    for r in thresholds:
        print(f"  {r['threshold']:.2f}     {r['precision']:.4f}    {r['recall']:.4f}  "
              f"{r['f1']:.4f}  {r['false_alarms']:>12,}  {r['missed_phishing']:>6,}")
    print("\nTop features:", dict(list(importance.items())[:6]))
    print(f"Saved: {args.out_dir / '02_modelo.md'}")


if __name__ == "__main__":
    main()
