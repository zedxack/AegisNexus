"""PNG charts for the report (matplotlib, headless). Two hues only (blue = obvious faults,
orange = subtle faults); identity is also carried by text labels, never by color alone."""

from datetime import timedelta
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.axes import Axes  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncEngine  # noqa: E402

from app.experiments import matching as m  # noqa: E402
from app.experiments.report import Report, ScenarioStats  # noqa: E402

BLUE, ORANGE, INK, GRID = "#2a6fdb", "#d9730d", "#24292f", "#d8dee4"

# kind -> (metric, label) shown in the timeline
METRIC_FOR = {
    "cpu": ("cpu.percent", ""),
    "cpu-sustained": ("cpu.percent", ""),
    "mem": ("mem.percent", ""),
    "mem-leak": ("mem.percent", ""),
    "disk": ("disk.used_percent", "/data"),
    "disk-trend": ("disk.used_percent", "/data"),
    "cpu-mem": ("cpu.percent", ""),
    "mem-sawtooth": ("mem.percent", ""),
    "disk-io": ("disk.write_bps", ""),
    "net-burst": ("net.tx_bps", "eth0"),
}
SERVICE_LABEL = {"web-01": "nginx", "db-01": "postgres", "file-01": "httpd"}


def _style(ax: Axes) -> None:
    ax.grid(axis="y", color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    ax.tick_params(colors=INK, labelsize=8)


def _color(s: ScenarioStats) -> str:
    return ORANGE if s.subtle else BLUE


def chart_detection_rate(rep: Report, path: Path) -> None:
    sc = [s for s in rep.scenarios if not s.negative]
    fig, ax = plt.subplots(figsize=(8, max(2.5, 0.45 * len(sc) + 1.2)))
    ys = list(range(len(sc)))
    for y, s in zip(ys, sc, strict=True):
        r = s.detected / s.n
        ax.barh(y, 100 * r, color=_color(s), height=0.5)
        if s.recall_ci:
            ax.errorbar(100 * r, y, xerr=[[100 * (r - s.recall_ci[0])], [100 * (s.recall_ci[1] - r)]],
                        color=INK, capsize=3, linewidth=1)  # fmt: skip
        ax.text(103, y, f"{s.detected}/{s.n}", va="center", fontsize=8, color=INK)
    ax.set_yticks(ys, [f"{s.key} ({'nozik' if s.subtle else 'aniq'})" for s in sc], fontsize=8)
    ax.invert_yaxis()
    ax.set_xlim(0, 112)
    ax.set_xlabel("Aniqlash ulushi (recall), % — chiziq: Wilson 95%", fontsize=8)
    ax.set_title(f"Stsenariylar bo'yicha aniqlash — {rep.data.name} / {rep.data.mode}", fontsize=10)
    _style(ax)
    ax.grid(axis="x", color=GRID, linewidth=0.6)
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


def chart_mttd(rep: Report, path: Path) -> None:
    by: dict[str, list[float]] = {}
    for r in rep.outcome.results:
        if r.mttd is not None:
            by.setdefault(r.injection.scenario_key, []).append(r.mttd)
    sc = [s for s in rep.scenarios if not s.negative]
    fig, ax = plt.subplots(figsize=(8, max(2.5, 0.45 * len(sc) + 1.2)))
    for y, s in enumerate(sc):
        vals = by.get(s.key, [])
        if vals:
            bp = ax.boxplot([vals], positions=[y], orientation="horizontal", widths=0.5, showfliers=False,
                            patch_artist=True, manage_ticks=False)  # fmt: skip
            for b in bp["boxes"]:
                b.set(facecolor="none", edgecolor=_color(s))
            for k in ("whiskers", "caps", "medians"):
                for ln in bp[k]:
                    ln.set(color=_color(s))
            ax.scatter(vals, [y] * len(vals), s=18, color=_color(s), zorder=3)
        else:
            ax.text(2, y, "aniqlanmadi", va="center", fontsize=8, color=INK)
    ax.set_yticks(
        range(len(sc)), [f"{s.key} ({'nozik' if s.subtle else 'aniq'})" for s in sc], fontsize=8
    )
    ax.invert_yaxis()
    ax.set_xlabel("MTTD, soniya (nuqta = bitta injeksiya)", fontsize=8)
    ax.set_title(f"MTTD taqsimoti — {rep.data.name} / {rep.data.mode}", fontsize=10)
    ax.set_xlim(left=0)
    _style(ax)
    ax.grid(axis="x", color=GRID, linewidth=0.6)
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


async def chart_timeline(engine: AsyncEngine, rep: Report, path: Path) -> bool:
    """Two panels: one detected injection and (if any) one missed subtle injection."""
    res = [r for r in rep.outcome.results if not r.injection.negative]
    picks: list[m.InjectionResult] = []
    det = next((r for r in res if r.detected and not r.injection.subtle), None) or next(
        (r for r in res if r.detected), None
    )
    if det:
        picks.append(det)
    miss = next((r for r in res if not r.detected and r.injection.subtle), None)
    if miss:
        picks.append(miss)
    if not picks:
        return False
    fig, axes = plt.subplots(len(picks), 1, figsize=(8, 3.0 * len(picks)), squeeze=False)
    for ax, r in zip(axes[:, 0], picks, strict=True):
        i = r.injection
        metric, label = METRIC_FOR.get(i.kind, ("service.up", SERVICE_LABEL[i.node]))
        lo, hi = i.injected_at - timedelta(seconds=90), i.cleared_at + timedelta(seconds=180)
        async with engine.connect() as conn:
            rows = (
                await conn.execute(
                    text(
                        "SELECT ts, value FROM metric_samples ms JOIN servers s ON s.id = ms.server_id "
                        "WHERE s.hostname = :h AND ms.metric = :m AND ms.label = :l "
                        "AND ts BETWEEN :a AND :b ORDER BY ts"
                    ),
                    {"h": i.node, "m": metric, "l": label, "a": lo, "b": hi},
                )
            ).all()
        t0 = i.injected_at
        ax.plot(
            [(x.ts - t0).total_seconds() for x in rows],
            [x.value for x in rows],
            color=INK,
            linewidth=1.4,
        )
        ax.axvspan(
            0, (i.cleared_at - t0).total_seconds(), color=ORANGE if i.subtle else BLUE, alpha=0.12
        )
        for a in r.matched:
            ax.axvline((a.started_at - t0).total_seconds(), color=BLUE, linestyle="--", linewidth=1)
        ttl = f"{i.scenario_key} #{i.repetition} ({i.node}): " + (
            f"aniqlandi, MTTD {r.mttd:.0f} s" if r.detected else "ANIQLANMADI"
        )
        ax.set_title(ttl, fontsize=9, loc="left")
        ax.set_ylabel(metric + (f" {label}" if label else ""), fontsize=8)
        ax.set_xlabel(
            "injeksiyadan keyin, soniya (soya = nosozlik faol; uzuq chiziq = alert)", fontsize=8
        )
        _style(ax)
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)
    return True


async def render_all(engine: AsyncEngine, rep: Report, outdir: Path) -> list[str]:
    outdir.mkdir(parents=True, exist_ok=True)
    made: list[str] = []
    if any(not s.negative for s in rep.scenarios):
        chart_detection_rate(rep, outdir / "detection_rate.png")
        chart_mttd(rep, outdir / "mttd_distribution.png")
        made += ["detection_rate.png", "mttd_distribution.png"]
        if await chart_timeline(engine, rep, outdir / "timeline_example.png"):
            made.append("timeline_example.png")
    return made
