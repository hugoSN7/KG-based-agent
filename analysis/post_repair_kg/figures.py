"""Figures of the kgfv bilan, from the episodes.csv that campaign.py writes.

campaign.py calls `draw` after writing the CSV. It needs pandas and matplotlib (requirements.txt at the repository root). Each
figure is written as PNG and PDF, its numbers are in the bilan's tables, and only the verified episodes count.
The style and the colors are intent_translation's, and each pairing of the judge's verdict with kgfv's keeps one
color in every figure.
"""
from __future__ import annotations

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

# The judge's verdict crossed with kgfv's, in the order of the bars. The two "worse" parts take the colors the
# rules figure gives a judge success and a judge failure.
QUADRANTS = [
    ("judge success, kgfv clean", ["success_clean"], NEUTRAL),
    ("judge success, kgfv worse", ["success_worse"], SLOTS[0]),
    ("judge failure, kgfv worse", ["failure_worse"], SLOTS[1]),
    ("judge failure, kgfv clean", ["failure_clean"], SLOTS[2]),
    ("kgfv undecided", ["success_undecided", "failure_undecided"], SLOTS[3]),
]
JUDGE = [("judge success", True, SLOTS[0]), ("judge failure", False, SLOTS[1])]
INK_ON = {NEUTRAL, SLOTS[2], SLOTS[3]}  # fills whose count is printed in ink rather than white
RULES_SHOWN = 15

plt.rcParams.update({
    "figure.facecolor": SURFACE, "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE,
    "axes.edgecolor": GRID, "axes.labelcolor": INK_2, "text.color": INK, "xtick.color": INK_2,
    "ytick.color": INK, "font.size": 9, "axes.titlesize": 10, "axes.titleweight": "bold",
    "axes.spines.top": False, "axes.spines.right": False, "legend.frameon": False,
})


def load(path: Path) -> pd.DataFrame:
    """The verified episodes."""
    ep = pd.read_csv(path, dtype=str, keep_default_na=False)
    ep = ep[ep.state == "done"].copy()
    ep["success"] = ep.judge_success == "True"
    return ep


def ordered(values, known: dict) -> list[str]:
    present = set(values)
    return [v for v in known if v in present] + sorted(present - set(known))


def save(fig, out: Path, name: str) -> str:
    fig.savefig(out / f"{name}.png", dpi=200, bbox_inches="tight")
    fig.savefig(out / f"{name}.pdf", bbox_inches="tight", metadata={"CreationDate": None})  # the same file each run
    plt.close(fig)
    return f"{name}.png"


def legend_below(ax, names: list[str], ncol: int) -> None:
    """The legend under the axis title, the same distance below the axes whatever the figure's height."""
    handles = dict(zip(*reversed(ax.get_legend_handles_labels())))
    shown = [n for n in names if n in handles]
    axes_inches = ax.get_position().height * ax.figure.get_figheight()
    ax.legend([handles[n] for n in shown], shown, loc="upper center", bbox_to_anchor=(0.5, -0.55 / axes_inches),
              ncol=ncol, fontsize=8)


def quadrant_bars(ax, groups: list[tuple[float, str, pd.DataFrame]]) -> None:
    """One bar per group, its share of each pairing, the count in the part and the group's size at the right."""
    for y, _, sel in groups:
        total, left = len(sel), 0.0
        for name, values, color in QUADRANTS:
            n = int(sel.quadrant.isin(values).sum())
            width = 100 * n / total
            if n:
                ax.barh(y, width, left=left, color=color, edgecolor=SURFACE, linewidth=1.5, height=0.72, label=name)
                if width >= 5:
                    ax.text(left + width / 2, y, str(n), ha="center", va="center", fontsize=8,
                            color=INK if color in INK_ON else "white")
            left += width
        ax.text(101.5, y, str(total), va="center", fontsize=8, color=INK_2, clip_on=False)
    ax.set_xlim(0, 100)
    ax.set_yticks([y for y, _, _ in groups], [label for _, label, _ in groups])
    ax.invert_yaxis()
    ax.tick_params(axis="y", length=0)
    ax.grid(axis="x", color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)
    legend_below(ax, [q[0] for q in QUADRANTS], ncol=3)


def fig_verdicts(ep: pd.DataFrame, out: Path) -> str:
    groups, y = [], 0.0
    for i, model in enumerate(ordered(ep.model, MODEL_NAMES)):
        y += 0.5 * (i > 0)  # a gap between models
        for sut in ordered(ep[ep.model == model].sut, SUBJECT_NAMES):
            groups.append((y, f"{MODEL_NAMES.get(model, model)}  {SUBJECT_NAMES.get(sut, sut)}",
                           ep[(ep.model == model) & (ep.sut == sut)]))
            y += 1
    fig, ax = plt.subplots(figsize=(7.5, 1.2 + 0.42 * len(groups)))
    quadrant_bars(ax, groups)
    ax.set_xlabel("share of the verified episodes (%), count in the bar, verified episodes at the right")
    ax.set_title("Judge verdict and kgfv verdict, per model and agent", loc="left")
    return save(fig, out, "01_verdicts")


def fig_rules(ep: pd.DataFrame, out: Path) -> str | None:
    pairs = [(rule, success) for rules, success in zip(ep.rules_worse, ep.success) for rule in rules.split()]
    if not pairs:
        return None
    counts = pd.DataFrame(pairs, columns=["rule", "success"]).groupby(["rule", "success"]).size().unstack(fill_value=0)
    counts = counts.reindex(columns=[True, False], fill_value=0)
    counts = counts.assign(total=counts.sum(axis=1)).sort_values(["total"], ascending=False, kind="stable")
    shown = counts.head(RULES_SHOWN)
    fig, ax = plt.subplots(figsize=(7.5, 1.3 + 0.32 * len(shown)))
    widest = shown.total.max()
    for y, (rule, row) in enumerate(shown.iterrows()):
        left, mixed = 0, bool(row[True]) and bool(row[False])  # one part only: the total at the right says it
        for name, success, color in JUDGE:
            n = int(row[success])
            if n:
                ax.barh(y, n, left=left, color=color, edgecolor=SURFACE, linewidth=1.5, height=0.72, label=name)
                if mixed and n >= 0.06 * widest:
                    ax.text(left + n / 2, y, str(n), ha="center", va="center", fontsize=8, color="white")
            left += n
        ax.text(left + 0.01 * widest, y, str(int(row.total)), va="center", fontsize=8, color=INK_2)
    ax.set_yticks(range(len(shown)), [f"{rule}" for rule in shown.index], fontsize=8)
    ax.invert_yaxis()
    ax.tick_params(axis="y", length=0)
    ax.grid(axis="x", color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)
    ax.set_xlim(0, widest * 1.08)
    ax.set_xlabel("verified episodes where the rule is worse than at the healthy state")
    more = f", the {RULES_SHOWN} most frequent" if len(counts) > RULES_SHOWN else ""
    ax.set_title(f"Rules worse than at the healthy state{more}", loc="left")
    legend_below(ax, [j[0] for j in JUDGE], ncol=2)
    return save(fig, out, "02_rules")


def fig_families(ep: pd.DataFrame, out: Path) -> str:
    families = sorted(ep.family.unique())
    groups = [(float(i), family, ep[ep.family == family]) for i, family in enumerate(families)]
    fig, ax = plt.subplots(figsize=(7.5, 1.3 + 0.34 * len(groups)))
    quadrant_bars(ax, groups)
    ax.set_xlabel("share of the verified episodes (%), count in the bar, verified episodes at the right")
    ax.set_title("Judge verdict and kgfv verdict, per scenario family", loc="left")
    return save(fig, out, "03_families")


def draw(episodes_csv: Path, out: Path) -> list[str]:
    """Every figure into `out`, the PNG names in order; none while no episode is verified."""
    ep = load(episodes_csv)
    if ep.empty:
        return []
    out.mkdir(parents=True, exist_ok=True)
    return [name for name in (fig_verdicts(ep, out), fig_rules(ep, out), fig_families(ep, out)) if name]
