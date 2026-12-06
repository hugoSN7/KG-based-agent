"""Figures of the intent translation analysis, from the episodes.csv that analyze_episodes.py writes.

analyze_episodes.py calls `draw` after writing the CSV. It needs pandas and matplotlib (requirements.txt at the repository root).
Each figure is written as PNG and PDF, and its numbers are in the bilan's tables.
"""
from __future__ import annotations

from math import comb
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

MODEL_NAMES = {"qwen35-9b-think": "Qwen3.5-9B", "qwen38-27b-think": "Qwen3.8-27B", "gpt-6-luna": "GPT-6 Luna"}
SUBJECT_NAMES = {"kg_constraint_graph_only": "kg_constraint", "langchain": "LangChain"}

# categorical slots in their fixed order, then the neutral and the inks
SLOTS = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4"]
NEUTRAL, SURFACE, INK, INK_2, GRID = "#c9c8c3", "#fcfcfb", "#0b0b0b", "#52514e", "#e4e3df"


def subjects(ep: pd.DataFrame) -> list[str]:
    """The subjects' display names, the known ones first in their order, then the others as they come."""
    present = list(dict.fromkeys(ep.subject_name))
    return [s for s in SUBJECT_NAMES.values() if s in present] + [s for s in present if s not in SUBJECT_NAMES.values()]


def color_of(ep: pd.DataFrame, subject: str) -> str:
    """A slot per subject in that order, so kg_constraint and LangChain keep theirs when both are there."""
    return SLOTS[subjects(ep).index(subject) % len(SLOTS)]

plt.rcParams.update({
    "figure.facecolor": SURFACE, "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE,
    "axes.edgecolor": GRID, "axes.labelcolor": INK_2, "text.color": INK, "xtick.color": INK_2,
    "ytick.color": INK, "font.size": 9, "axes.titlesize": 10, "axes.titleweight": "bold",
    "axes.spines.top": False, "axes.spines.right": False, "legend.frameon": False,
})


def load(path: Path) -> pd.DataFrame:
    ep = pd.read_csv(path)
    order = [m for m in MODEL_NAMES if m in set(ep.model)] + sorted(set(ep.model) - set(MODEL_NAMES))
    ep["model_name"] = pd.Categorical(ep.model.map(lambda m: MODEL_NAMES.get(m, m)),
                                      [MODEL_NAMES.get(m, m) for m in order], ordered=True)
    ep["subject_name"] = ep.sut.map(lambda s: SUBJECT_NAMES.get(s, s))
    return ep


def rows_of(ep: pd.DataFrame) -> list[tuple[str, str]]:
    return [(m, s) for m in ep.model_name.cat.categories for s in subjects(ep)
            if ((ep.model_name == m) & (ep.subject_name == s)).any()]


def stacked(ax, ep: pd.DataFrame, column: str, parts: list[tuple[str, list[str], str]], share: bool, label_min: float):
    """Horizontal stacked bars, one per model and agent, a part per group of values of `column`."""
    rows = rows_of(ep)
    y = []
    for i, (m, _) in enumerate(rows):  # a gap between models
        y.append(i + 0.5 * list(ep.model_name.cat.categories).index(m))
    for (m, s), yy in zip(rows, y):
        sel = ep[(ep.model_name == m) & (ep.subject_name == s)]
        total = len(sel)
        left = 0.0
        for name, values, color in parts:
            n = int(sel[column].isin(values).sum())
            width = n / total * 100 if share else n
            if n:
                ax.barh(yy, width, left=left, color=color, edgecolor=SURFACE, linewidth=1.5, height=0.72,
                        label=name if (m, s) == rows[0] or name not in ax.get_legend_handles_labels()[1] else None)
                if width >= label_min:
                    ax.text(left + width / 2, yy, str(n), ha="center", va="center", fontsize=8,
                            color=INK if color in (NEUTRAL, SLOTS[2], SLOTS[3], SLOTS[4]) else "white")
            left += width
        if not share:
            ax.text(left + 0.8, yy, str(total), va="center", fontsize=8, color=INK_2)
    ax.set_yticks(y, [f"{m}  {s}" for m, s in rows])
    ax.invert_yaxis()
    ax.tick_params(axis="y", length=0)
    ax.grid(axis="x", color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)
    handles, labels = ax.get_legend_handles_labels()
    seen = dict(zip(labels, handles))
    ax.legend([seen[p[0]] for p in parts if p[0] in seen], [p[0] for p in parts if p[0] in seen],
              loc="upper center", bbox_to_anchor=(0.5, -0.12), ncol=3 if len(parts) > 4 else len(parts), fontsize=8)


def save(fig, out: Path, name: str):
    fig.savefig(out / f"{name}.png", dpi=200, bbox_inches="tight")
    fig.savefig(out / f"{name}.pdf", bbox_inches="tight", metadata={"CreationDate": None})  # the same file each run
    plt.close(fig)
    return f"{name}.png"


def fig_outcomes(ep, out):
    fig, ax = plt.subplots(figsize=(7.5, 3.6))
    stacked(ax, ep, "outcome", [
        ("repaired (judge success)", ["success"], NEUTRAL),
        ("agent concluded failed", ["declared_failed"], SLOTS[0]),
        ("concluded completed, judge failed", ["declared_completed_fault_remains",
                                               "declared_completed_broke_other_path", "not_converged",
                                               "declared_completed_unverified"], SLOTS[1]),
        ("3600 s budget exhausted", ["budget_exhausted"], SLOTS[2]),
        ("context window exceeded", ["context_window_exceeded", "other"], SLOTS[3]),
    ], share=True, label_min=4)
    ax.set_xlim(0, 100)
    ax.set_xlabel("share of the episodes (%), count in the bar")
    ax.set_title("How each episode ended", loc="left")
    return save(fig, out, "01_outcomes")


def fig_families(ep, out):
    models = list(ep.model_name.cat.categories)
    families = sorted(ep.family.unique())
    # taller with many families (main08: 40 combined ones); main01's 8 keep the 3.8 in. figure
    fig, axes = plt.subplots(1, len(models), figsize=(3.0 * len(models) + 2.2, max(3.8, 0.32 * len(families) + 1.0)),
                             sharey=True)
    axes = [axes] if len(models) == 1 else axes
    names = subjects(ep)
    step = 0.76 / len(names)
    for ax, m in zip(axes, models):
        for k, s in enumerate(names):
            sel = ep[(ep.model_name == m) & (ep.subject_name == s)]
            rate = sel.groupby("family").success.mean().reindex(families) * 100
            ax.barh([i + (k - (len(names) - 1) / 2) * step for i in range(len(families))], rate, height=step - 0.02,
                    color=color_of(ep, s), edgecolor=SURFACE, linewidth=1, label=s)
        ax.set_xlim(0, 100)
        ax.set_title(m, loc="left")
        ax.grid(axis="x", color=GRID, linewidth=0.6)
        ax.set_axisbelow(True)
        ax.tick_params(axis="y", length=0)
    axes[0].set_yticks(range(len(families)), [f.replace("connectivity.", "").replace("dhcp_dns.", "")
                                              .replace("filtering.", "").replace("qos.", "qos ")
                                              .replace("combined.", "").replace("__", " + ")
                                              for f in families])
    axes[0].invert_yaxis()
    axes[len(axes) // 2].set_xlabel("episodes repaired (%), per scenario family over labs and wordings")
    handles, labels = axes[-1].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper right", ncol=len(names), fontsize=8, bbox_to_anchor=(0.99, 1.0))
    fig.suptitle("Repairs per scenario family", x=0.01, ha="left", fontweight="bold")
    return save(fig, out, "02_families")


def fig_how(ep, out):
    fig, ax = plt.subplots(figsize=(7.5, 3.6))
    stacked(ax, ep[ep.success], "how", [
        ("one live write", ["single_write"], SLOTS[0]),
        ("one live write after rejected attempts", ["single_write_after_rejections"], SLOTS[2]),
        ("several live writes", ["several_writes", "no_write"], SLOTS[1]),
    ], share=True, label_min=4)
    ax.set_xlim(0, 100)
    ax.set_xlabel("share of the successes (%), count in the bar")
    ax.set_title("How the successes were reached", loc="left")
    return save(fig, out, "03_how_repaired")


def sign_p(b: int, c: int) -> float:
    n, k = b + c, min(b, c)
    return min(1.0, 2 * sum(comb(n, i) for i in range(k + 1)) / 2 ** n) if n else 1.0


def fig_retries(ep, out, pair):
    if not pair:
        return None
    first, second = (SUBJECT_NAMES.get(s, s) for s in pair)
    if not {first, second} <= set(ep.subject_name):
        return None
    models = list(ep.model_name.cat.categories)
    idx = ep.set_index(["model_name", "topology", "scenario", "subject_name"])
    stats = []
    for m in models:
        both = 0
        only = {first: 0, second: 0}
        k = ep[(ep.model_name == m) & (ep.subject_name == first)]
        for _, r in k.iterrows():
            key = (m, r.topology, r.scenario)
            if key + (second,) not in idx.index:
                continue
            lc = idx.loc[key + (second,)]
            if not (r.success and lc.success):
                continue
            both += 1
            kr, lr = r.writes_after_failed_check > 0, lc.writes_after_failed_check > 0
            only[first] += kr and not lr
            only[second] += lr and not kr
        stats.append((m, both, only))
    fig, ax = plt.subplots(figsize=(6.5, 3.4))
    for i, (m, both, only) in enumerate(stats):
        for k, s in enumerate((second, first)):
            x = i + (k - 0.5) * 0.36
            ax.bar(x, only[s], width=0.34, color=color_of(ep, s), edgecolor=SURFACE, linewidth=1,
                   label=f"only {s}" if i == 0 else None)
            ax.text(x, only[s] + 0.5, str(only[s]), ha="center", va="bottom", fontsize=8)
        p = sign_p(only[first], only[second])
        ax.text(i, max(only.values()) + 3.5, f"p {p:.2g}" if p < 0.01 else f"p {p:.2f}", ha="center",
                fontsize=8, color=INK_2)
    ax.set_xticks(range(len(stats)), [f"{m}\n{both} pairs" for m, both, _ in stats])
    ax.set_ylim(0, max(max(o.values()) for _, _, o in stats) + 7)
    ax.set_ylabel("pairs")
    ax.grid(axis="y", color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)
    ax.tick_params(axis="x", length=0)
    ax.legend(loc="upper right", fontsize=8)
    ax.set_title("Episodes both agents repaired, in which only one wrote again\n"
                 "after a failed public check (exact sign test)", loc="left")
    return save(fig, out, "04_retries")


def fig_failures(ep, out):
    fig, ax = plt.subplots(figsize=(7.5, 3.6))
    stacked(ax, ep[~ep.success], "located", [
        ("network left unchanged", ["no_change"], SLOTS[0]),
        ("changed a device the fault changed", ["fault_device"], SLOTS[1]),
        ("changed other devices only", ["other_devices_only"], SLOTS[2]),
        ("fault not in the configurations", ["fault_not_visible"], NEUTRAL),
    ], share=False, label_min=6)
    ax.set_xlabel("failed episodes, total at the end of the bar")
    ax.set_title("What the failed episodes changed", loc="left")
    return save(fig, out, "05_failures")


def fig_cost(ep, out):
    rows = rows_of(ep)
    fig, axes = plt.subplots(1, 2, figsize=(9.5, 3.6))
    for ax, column, scale, label in ((axes[0], "total_tokens", 1e3, "tokens per episode (thousands, log)"),
                                     (axes[1], "sut_seconds", 60, "minutes per episode")):
        data = [ep[(ep.model_name == m) & (ep.subject_name == s)][column] / scale for m, s in rows]
        y = [i + 0.5 * list(ep.model_name.cat.categories).index(m) for i, (m, _) in enumerate(rows)]
        box = ax.boxplot(data, positions=y, vert=False, widths=0.6, showfliers=False, patch_artist=True,
                         medianprops={"color": INK, "linewidth": 1.5}, whiskerprops={"color": INK_2},
                         capprops={"color": INK_2})
        for patch, (_, s) in zip(box["boxes"], rows):
            patch.set_facecolor(color_of(ep, s))
            patch.set_edgecolor(SURFACE)
        ax.set_yticks(y, [f"{m}  {s}" for m, s in rows] if ax is axes[0] else [""] * len(rows))
        ax.invert_yaxis()
        ax.set_xlabel(label)
        ax.grid(axis="x", color=GRID, linewidth=0.6)
        ax.set_axisbelow(True)
        ax.tick_params(axis="y", length=0)
    axes[0].set_xscale("log")
    axes[0].set_title("Cost per episode (median, quartiles, 1.5 IQR)", loc="left")
    return save(fig, out, "06_cost")


def draw(episodes_csv: Path, out: Path, pair: tuple[str, str] | None = ("kg_constraint_graph_only", "langchain")
         ) -> list[str]:
    """Every figure into `out`, the PNG names in order. The retries figure compares `pair` and is left out
    without one."""
    ep = load(episodes_csv)
    out.mkdir(parents=True, exist_ok=True)
    names = [fig_outcomes(ep, out), fig_families(ep, out), fig_how(ep, out), fig_retries(ep, out, pair),
             fig_failures(ep, out), fig_cost(ep, out)]
    return [name for name in names if name]
