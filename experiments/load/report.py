"""Render the measured plateaus from stage-*.json; works on a stopped ramp too."""

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
from app.experiments.stats import percentile
from matplotlib import pyplot as plt


def fmt(value, digits=1):
    return "—" if value is None else f"{value:.{digits}f}"


def render(folder):
    stages = sorted(
        (json.loads(p.read_text()) for p in folder.glob("stage-*.json")),
        key=lambda row: row["total"],
    )
    if not stages:
        raise ValueError("no measured stages")
    lines = [
        "# L1 yuklama sinovi",
        "",
        (
            "Har bir satr bitta bosqichni bildiradi. Vaqtlar UTC. "
            "Qabul kechikishi HTTPS orqali so'rov yuborishdan yaroqli tasdiqqacha o'lchandi."
        ),
        "",
        "| Server | Vaqt (s) | So'rov | Xato (%) | Qabul p50 / p95 / p99 (ms) | Yig'ilgan nuqta | Yo'qolgan | PostgreSQL o'sishi (MiB) |",
        "|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for s in stages:
        ingest = s["ingest"]
        q = " / ".join(fmt(ingest["ms"][k]) for k in ("p50", "p95", "p99"))
        total = s["real_points"] + s["virtual_points"]
        errors = 100 * ingest["errors"] / ingest["n"] if ingest["n"] else None
        lines.append(
            f"| {s['total']} | {s['elapsed_s']:.1f} | {ingest['n']} | {fmt(errors, 2)} | "
            f"{q} | {total} | {s['real_missing'] + s['virtual_missing']} | {s['pg_growth_bytes'] / 2**20:.2f} |"
        )
    lines.extend(
        [
            "",
            "| Server | Analyzer sikli p50 / p95 (ms) | Sikl soni | Dashboard p50 / p95 (ms) | API so'rov / xato | CPU nosozligi MTTD (s) | Min. bo'sh RAM (MiB) |",
            "|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for s in stages:
        c = s["cycle_ms"]
        d = s["dashboard"]
        lines.append(
            f"| {s['total']} | {fmt(c['p50'])} / {fmt(c['p95'])} | {s['cycles']} | "
            f"{fmt(d['ms']['p50'])} / {fmt(d['ms']['p95'])} | {d['n']} / {d['errors']} | "
            f"{fmt(s['mttd_s'])} | {s['min_available_mib']:.0f} |"
        )
    lines.extend(
        [
            "",
            "| Server | Xizmat | CPU p95 / maksimum (% bitta yadro) | RAM p95 / maksimum (MiB) |",
            "|---:|---|---:|---:|",
        ]
    )
    services = ("backend", "analyzer", "db")
    x = [s["total"] for s in stages]
    colors = ("#15589c", "#aa4c12", "#25745c")

    def chart(ax, y, label, color):
        ax.plot(x, y, "o-", label=label, color=color, linewidth=2, markersize=5)
        ax.set_xticks(x)
        ax.set_xlabel("Serverlar soni")
        ax.grid(axis="y", alpha=0.25)

    def save(fig, name):
        fig.tight_layout()
        fig.savefig(folder / name, dpi=150, bbox_inches="tight")
        plt.close(fig)

    fig, (cpu, ram) = plt.subplots(1, 2, figsize=(9, 3.5))
    for svc, col in zip(services, colors, strict=True):
        cpu95, ram95 = [], []
        for s in stages:
            readings = [r["services"][svc] for r in s["resources"]]
            cv = [r["cpu_pct"] for r in readings]
            rv = [r["ram_mib"] for r in readings]
            cp = percentile(cv, 0.95) if cv else None
            rp = percentile(rv, 0.95) if rv else None
            cpu95.append(cp)
            ram95.append(rp)
            lines.append(
                f"| {s['total']} | {svc} | {fmt(cp)} / {fmt(max(cv, default=None))} | "
                f"{fmt(rp)} / {fmt(max(rv, default=None))} |"
            )
        chart(cpu, cpu95, svc, col)
        chart(ram, ram95, svc, col)
    cpu.set_ylabel("CPU p95 (% bitta yadro)")
    ram.set_ylabel("RAM p95 (MiB)")
    cpu.legend()
    save(fig, "resurslar.png")
    fig, axes = plt.subplots(2, 2, figsize=(9, 6))
    for q, col in zip(("p50", "p95", "p99"), colors, strict=True):
        chart(axes[0, 0], [s["ingest"]["ms"][q] for s in stages], q, col)
    axes[0, 0].legend()
    plots = [
        (
            axes[0, 1],
            [s["dashboard"]["ms"]["p95"] for s in stages],
            "Dashboard API p95 (ms)",
        ),
        (axes[1, 0], [s["cycle_ms"]["p95"] for s in stages], "Analyzer sikli p95 (ms)"),
        (axes[1, 1], [s["mttd_s"] for s in stages], "CPU nosozligi MTTD (s)"),
    ]
    axes[0, 0].set_ylabel("Qabul kechikishi (ms)")
    for ax, values, label in plots:
        chart(ax, values, label, colors[0])
        ax.set_ylabel(label)
    save(fig, "kechikish.png")
    for s in stages:
        if s["boundary"]:
            lines.extend(
                [
                    "",
                    f"**Chegara** — {s['total']} server, {s['elapsed_s']:.1f} s. {s['boundary']}.",
                ]
            )
    for s in stages:
        for issue in s.get("quality_issues", []):
            lines.append(
                f"**To'liq o'lchanmagan bosqich** — {s['total']} server, {issue}."
            )
    lines.extend(
        [
            "",
            "![Kechikish va MTTD](kechikish.png)",
            "",
            "![Xizmatlar resurslari](resurslar.png)",
            "",
        ]
    )
    (folder / "README.md").write_text("\n".join(lines))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    render(parser.parse_args().folder)
