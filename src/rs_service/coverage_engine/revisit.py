"""先保留全部可按期访问的网格，再用集合覆盖减少卫星数。"""

from collections import Counter, defaultdict
from dataclasses import replace
from datetime import timedelta
from shutil import which
from time import monotonic

import pulp
from regional_metrics import RegionalMetricsResult, compute_regional_metrics
from regional_opportunities import OpportunityStore
from siriagent_skill.facade import TaskOutcome


def periods(store: OpportunityStore, selected_indices, seconds: float) -> list[dict[int, int]]:
    """以窗口起点为锚点，每个周期按网格保留首次访问的卫星。"""
    step = timedelta(seconds=seconds)
    if step <= timedelta(0):
        raise ValueError("重访间隔必须为正")
    n, tail = divmod(store.end_utc - store.start_utc, step)
    buckets = [{} for _ in range(max(1, n + bool(tail)))]
    selected = set(selected_indices)
    by_cell = defaultdict(list)
    for (sat, cell), windows in store.windows.items():
        if sat in selected:
            for w in windows:
                start = max(w.start_utc, store.start_utc)
                end = min(w.end_utc, store.end_utc)
                if start < end:
                    by_cell[cell].append((start, sat, end))
    for cell, windows in by_cell.items():
        previous_end = None
        for start, sat, end in sorted(windows):
            # 跨界的连续访问只归入开始周期，相接或重叠的多星时段不重复计数。
            if previous_end is None or start > previous_end:
                buckets[(start - store.start_utc) // step].setdefault(cell, sat)
            previous_end = max(previous_end, end) if previous_end else end
    return buckets


def coverage(metrics: RegionalMetricsResult, buckets: list[dict[int, int]]) -> dict:
    """累计分布取决于网格出现过的周期数，最长空档独立复核。"""
    counts = Counter(cell for bucket in buckets for cell in bucket)
    areas = Counter()
    for cell in metrics.grid_metrics:
        areas[counts[cell.grid_index]] += cell.area_m2

    def percent(area):
        return min(100.0, round(100 * area / metrics.city.total_area_m2, 6))

    levels = [percent(sum(area for k, area in areas.items() if k >= n))
              for n in range(1, len(buckets) + 1)]
    return dict(
        qualified_area_pct=metrics.city.qualified_area_pct,
        covered_area_pct=levels[0],
        coverage_by_visit_pct=levels,
        period_coverage_pct=[
            percent(sum(metrics.grid_metrics[i].area_m2 for i in bucket)) for bucket in buckets
        ],
    )


def _requirements(store, limit):
    # 每个可达网格必须有访问。若存在超长空档，它必从窗口起点或
    # 某次访问结束开始。逐一要求后续 T 内有覆盖，恰好间隔 T 也允许。
    by_cell = defaultdict(list)
    for w in store.iter_windows():
        start, end = max(store.start_utc, w.start_utc), min(store.end_utc, w.end_utc)
        if start < end:
            by_cell[w.grid_index].append((start, end, w.sat_index))
    required = set()
    once = set()
    for windows in by_cell.values():
        visible = frozenset(i for _, _, i in windows)
        once.add(visible)
        constraints = {visible}
        for t in {store.start_utc, *(end for _, end, _ in windows)}:
            if t + limit >= store.end_utc:
                continue
            choices = frozenset(i for start, end, i in windows if end > t and start <= t + limit)
            if not choices:
                break
            constraints.add(choices)
        else:
            required.update(constraints)
    # 没有任何网格能按期重访时，仍给出可覆盖一次的方案。
    return required or once


def _minimize(required, greedy_seconds, ilp_seconds):
    pending = set(required)
    chosen = set()
    deadline = monotonic() + greedy_seconds
    while pending:
        if monotonic() >= deadline:
            chosen.update(min(row) for row in pending)
            break
        scores = Counter(i for row in pending for i in row)
        best = min(scores, key=lambda i: (-scores[i], i))
        chosen.add(best)
        pending = {row for row in pending if best not in row}
    forced = {next(iter(row)) for row in required if len(row) == 1}
    if all(row & forced for row in required):
        return tuple(sorted(forced)), "proven_optimal"
    model = pulp.LpProblem("revisit", pulp.LpMinimize)
    variables = {
        i: pulp.LpVariable(f"sat_{i}", cat="Binary") for i in sorted(set().union(*required))
    }
    model += pulp.lpSum(variables.values())
    for row in sorted(map(sorted, required)):
        model += pulp.lpSum(variables[i] for i in row) >= 1
    for i, variable in variables.items():
        variable.setInitialValue(int(i in chosen))
    try:
        solver = pulp.COIN_CMD if which("cbc") else pulp.PULP_CBC_CMD
        model.solve(solver(msg=False, timeLimit=ilp_seconds, warmStart=True, threads=1))
    except (pulp.PulpSolverError, OSError):
        return tuple(sorted(chosen)), "feasible_heuristic"
    trial = {i for i, x in variables.items() if (x.value() or 0) > 0.5}
    if len(trial) <= len(chosen) and all(trial & row for row in required):
        chosen = trial
        if model.sol_status == pulp.LpSolutionOptimal:
            return tuple(sorted(chosen)), "proven_optimal"
    return tuple(sorted(chosen)), "time_limited"


def select(store: OpportunityStore, seconds: float, greedy_seconds: float, ilp_seconds: float):
    required = _requirements(store, timedelta(seconds=seconds))
    indices, status = _minimize(required, greedy_seconds, ilp_seconds)
    metrics = compute_regional_metrics(store, indices, mrt_target_s=seconds)
    cells = tuple(
        replace(c, qualified=bool(c.qualified and c.merged_coverage_window_count))
        for c in metrics.grid_metrics
    )
    qualified_area = sum(c.area_m2 for c in cells if c.qualified)
    qualified_pct = min(100.0, round(100 * qualified_area / metrics.city.total_area_m2, 6))
    city = replace(
        metrics.city,
        qualified_area_pct=qualified_pct,
        qualified_grid_count=sum(c.qualified for c in cells),
    )
    metrics = replace(metrics, city=city, grid_metrics=cells)
    recommended = dict(
        selected_sat_indices=list(indices),
        status=status,
        feasible=True,
        selected_sat_ids=[int(store.satellites[i].norad_id) for i in indices],
        satellite_count=len(indices),
        mrt_target_s=seconds,
        achieved_area_pct=qualified_pct,
    )
    return TaskOutcome(
        dict(objective="revisit", recommended_result=recommended),
        metrics,
        indices,
        True,
        status,
        None,
    )
