"""Builds the readable stage 1 report from the exploration and bias results.

It does not recompute anything: it reads the two JSON files written by analysis.explore and analysis.bias_test, draws two charts and 
writes a Markdown report.

Inputs:  docs/tfi/reportes/01_exploracion.json, docs/tfi/reportes/01_sesgo.json
Outputs: docs/tfi/reportes/01_exploracion.md
         docs/tfi/reportes/figs/01_formato_por_clase.png
         docs/tfi/reportes/figs/01_invariancia.png

Usage (from the phishing/ folder):
    python -m analysis.report
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # no screen needed: draw straight to PNG files
import matplotlib.pyplot as plt

from analysis.explore import REPORTS_DIR

# Colors validated for color-blind readers (categorical slots 1 and 2).
LEGIT = "#2a78d6"
PHISH = "#eb6834"
INK, MUTED, GRID, BG = "#0b0b0b", "#52514e", "#e4e3df", "#fcfcfb"

VARIANT_LABELS = {
    "original (https://www.host)": "https://www.sitio (como en el dataset)",
    "without www": "https://sitio (sin www)",
    "http without www": "http://sitio (http, sin www)",
    "inner page": "https://www.sitio/ayuda/contacto",
    "with query": "https://www.sitio/buscar?q=...",
    "original (host)": "sitio (como en el dataset)",
    "mail.host": "mail.sitio",
    "ayuda.host": "ayuda.sitio",
    "campus.host": "campus.sitio",
}


def _style(ax) -> None:
    ax.set_facecolor(BG)
    ax.xaxis.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)

    ax.spines["bottom"].set_color(GRID)
    ax.tick_params(colors=MUTED, labelsize=8, length=0)


def _label_bars(ax, bars) -> None:
    for bar in bars:
        ax.text(bar.get_width() + 1, bar.get_y() + bar.get_height() / 2, f"{bar.get_width():.0f}%", va="center", fontsize=8, color=MUTED)


def plot_format_by_class(by_class: dict, path: Path) -> None:
    """Grouped horizontal bars: how URLs are written, legitimate vs phishing."""
    items = [
        ("pct_https", "HTTPS"),
        ("pct_www", "Empieza con www"),
        ("pct_path", "Tiene path"),
        ("pct_query", "Tiene query"),
        ("pct_https_www_only", "Exactamente https://www.dominio"),
    ]
    labels = [label for _, label in items]
    legit = [by_class["legitimate"][key] for key, _ in items]
    phish = [by_class["phishing"][key] for key, _ in items]

    fig, ax = plt.subplots(figsize=(8, 4.2), dpi=150)
    fig.patch.set_facecolor(BG)
    _style(ax)
    y = range(len(labels))
    h = 0.36
    _label_bars(ax, ax.barh([i - h / 2 - 0.01 for i in y], legit, h, color=LEGIT, label="Legítimas"))
    _label_bars(ax, ax.barh([i + h / 2 + 0.01 for i in y], phish, h, color=PHISH, label="Phishing"))

    ax.set_yticks(list(y), labels, fontsize=9, color=INK)
    ax.invert_yaxis()
    ax.set_xlim(0, 110)
    ax.set_xlabel("% de URLs de la clase", fontsize=9, color=MUTED)
    ax.legend(frameon=False, fontsize=9, loc="lower left", bbox_to_anchor=(0, 1.0), ncol=2, handlelength=1.2, borderaxespad=0.2)
    ax.set_title("Cómo están escritas las URLs en PhiUSIIL, por clase",loc="left", fontsize=11, color=INK, pad=24)

    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def plot_invariance(bias: dict, path: Path) -> None:
    """One panel per shortcut: % of legitimate hosts flagged after rewriting."""
    panels = [
        ("format_shortcut", "Atajo de formato (solo ve cómo se escribe la URL)"),
        ("structure_shortcut", "Atajo de estructura (solo ve los subdominios)"),
    ]
    fig, axes = plt.subplots(2, 1, figsize=(8, 5.6), dpi=150,
                             gridspec_kw={"height_ratios": [5, 4]})
    fig.patch.set_facecolor(BG)

    for ax, (key, title) in zip(axes, panels):
        data = bias[key]["pct_legitimate_flagged_as_phishing"]
        _style(ax)
        labels = [VARIANT_LABELS.get(k, k) for k in data]
        bars = ax.barh(labels, list(data.values()), 0.55, color=PHISH)
        _label_bars(ax, bars)
        ax.invert_yaxis()
        ax.set_xlim(0, 110)
        ax.tick_params(axis="y", labelsize=9, labelcolor=INK)
        ax.set_title(title, loc="left", fontsize=10, color=INK)

    axes[-1].set_xlabel("% de sitios legítimos del test marcados como phishing", fontsize=9, color=MUTED)
    fig.suptitle("Prueba de invariancia: el mismo sitio legítimo, escrito de otra forma", x=0.02, ha="left", fontsize=11, color=INK)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def _es(text: str) -> str:
    """Spanish number style: 235.795 and 99,50 (swaps "," and ".")."""
    return text.translate(str.maketrans({",": ".", ".": ","}))


def _n(x: float, fmt: str = "{:,}") -> str:
    return _es(fmt.format(x))


def _pct(x: float) -> str:
    """A 0-1 ratio as a Spanish percentage, e.g. 0.995 -> "99,50 %"."""
    return _es(f"{100 * x:.2f}") + " %"


def _metrics_lines(dictionary: dict) -> list[str]:
    result = dictionary["test"]
    confusion_matrix = result["confusion_matrix"]
    flagged = dictionary["pct_legitimate_flagged_as_phishing"]
    return [
        f"- Features: `{', '.join(dictionary['features'])}`",
        f"- Accuracy: **{_pct(result['accuracy'])}** (referencia, responder siempre \"legítima\": "
        f"{_pct(dictionary['majority_class_baseline'])})",
        f"- Precisión phishing: {_pct(result['precision_phishing'])} · "
        f"Recall phishing: {_pct(result['recall_phishing'])} · F1: {_pct(result['f1_phishing'])}",
        "",
        "| | Predijo legítima | Predijo phishing |",
        "|---|---:|---:|",
        f"| **Era legítima** | {_n(confusion_matrix['legitimate_ok (TN)'])} | {_n(confusion_matrix['false_alarms (FP)'])} |",
        f"| **Era phishing** | {_n(confusion_matrix['missed_phishing (FN)'])} | {_n(confusion_matrix['phishing_detected (TP)'])} |",
        "",
        f"Invariancia sobre {_n(dictionary['legitimate_test_hosts'])} sitios legítimos del test:",
        "",
        "| El mismo sitio legítimo, escrito como… | % marcado como phishing |",
        "|---|---:|",
        *[f"| `{VARIANT_LABELS.get(variant, variant)}` | {_n(pct, '{:.2f}')} % |" for variant, pct in flagged.items()],
    ]


def write_markdown(explore: dict, bias: dict, path: Path) -> None:
    legitimate = explore["by_class"]["legitimate"]
    phishing = explore["by_class"]["phishing"]
    domains = explore["domains"]
    result = bias["normalization_check"]

    def row(label: str, key: str, fmt: str = "{:,}") -> str:
        return f"| {label} | {_n(legitimate[key], fmt)} | {_n(phishing[key], fmt)} |"

    lines = [
        "# Etapa 1 — Exploración de PhiUSIIL y medición del sesgo",
        "",
        "> Reporte generado por `phishing/analysis/report.py` a partir de "
        "`01_exploracion.json` y `01_sesgo.json`. No editar a mano: se regenera.",
        "",
        f"Archivo de origen: `{explore['source_file']}` · Filas: {_n(explore['rows'])} · "
        f"Exploración: {explore['generated_at']} · Sesgo: {bias['generated_at']}",
        "",
        "## 1. Composición por clase",
        "",
        "| | Legítimas | Phishing |",
        "|---|---:|---:|",
        row("Filas", "rows"),
        row("Hostnames únicos", "unique_hostnames"),
        row("Dominios registrables únicos", "unique_registrable_domains"),
        row("Largo de URL (mediana)", "url_length_median", "{:.0f}"),
        row("Largo de URL (percentil 95)", "url_length_p95", "{:.0f}"),
        row("% HTTPS", "pct_https", "{:.2f} %"),
        row("% empieza con www", "pct_www", "{:.2f} %"),
        row("% tiene path", "pct_path", "{:.2f} %"),
        row("% tiene query", "pct_query", "{:.2f} %"),
        row("% IP como host", "pct_ip_host", "{:.2f} %"),
        f"| **% exactamente https://www.dominio** | **{_n(legitimate['pct_https_www_only'], '{:.2f}')} %** | "
        f"**{_n(phishing['pct_https_www_only'], '{:.2f}')} %** |",
        row("Subdominios (promedio)", "mean_subdomains", "{:.3f}"),
        row("URLs que no se pudieron normalizar", "unparseable_urls"),
        "",
        "![Formato por clase](figs/01_formato_por_clase.png)",
        "",
        "## 2. Modelo atajo de formato",
        "",
        "Regresión Logística que solo ve cómo está escrita la URL, sin ninguna "
        "información del dominio. División 80/20 estratificada, semilla "
        f"{bias['split']['seed']}.",
        "",
        *_metrics_lines(bias["format_shortcut"]),
        "",
        "## 3. Modelo atajo de estructura",
        "",
        "Regresión Logística que solo ve cuántos subdominios tiene el hostname "
        "normalizado. Misma división.",
        "",
        *_metrics_lines(bias["structure_shortcut"]),
        "",
        "![Prueba de invariancia](figs/01_invariancia.png)",
        "",
        "## 4. Verificación de la normalización",
        "",
        f"{_n(result['identical'])} de {_n(result['checked'])} variantes de escritura de sitios legítimos "
        f"({_n(result['pct_identical'], '{:.2f}')} %) se normalizan al mismo hostname con "
        "`phishing/core/urls.py`.",
        "",
        "## 5. Dominios",
        "",
        f"- Hostnames únicos: {_n(domains['unique_hostnames'])}",
        f"- Filas con hostname repetido: {_n(domains['rows_with_repeated_hostname'])}",
        f"- Hostnames en ambas clases: {_n(domains['hostnames_in_both_classes'])}",
        f"- Dominios registrables en ambas clases: {_n(domains['registrable_domains_in_both_classes'])}",
        f"- Ejemplos: {', '.join(f'`{x}`' for x in domains['examples_registrable_in_both_classes'])}",
        "",
        "## 6. Sufijos más frecuentes",
        "",
        "| Legítimas | | Phishing | |",
        "|---|---:|---|---:|",
    ]
    top_l, top_p = list(legitimate["top_suffixes"].items()), list(phishing["top_suffixes"].items())

    def cells(pairs: list, i: int) -> str:
        return f"`{pairs[i][0]}` | {_n(pairs[i][1])}" if i < len(pairs) else " | "

    for i in range(max(len(top_l), len(top_p))):
        lines.append(f"| {cells(top_l, i)} | {cells(top_p, i)} |")
    lines += [
        "",
        "## 7. Muestras (desactivadas: `hxxp` y `[.]`)",
        "",
        *[f"**{'Legítimas' if category == 'legitimate' else 'Phishing'}:** "
          + " · ".join(f"`{url}`" for url in urls)
          + "\n" for category, urls in explore["samples"].items()],
    ]
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--dir", type=Path, default=REPORTS_DIR)
    args = parser.parse_args()

    explore = json.loads((args.dir / "01_exploracion.json").read_text())
    bias = json.loads((args.dir / "01_sesgo.json").read_text())

    figs = args.dir / "figs"
    figs.mkdir(parents=True, exist_ok=True)
    plot_format_by_class(explore["by_class"], figs / "01_formato_por_clase.png")
    plot_invariance(bias, figs / "01_invariancia.png")
    write_markdown(explore, bias, args.dir / "01_exploracion.md")

    print(f"Saved: {args.dir / '01_exploracion.md'}")
    print(f"Saved: {figs / '01_formato_por_clase.png'}")
    print(f"Saved: {figs / '01_invariancia.png'}")


if __name__ == "__main__":
    main()
