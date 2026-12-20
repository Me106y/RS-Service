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


def max_revisits(window_seconds: float, revisit_seconds: float) -> int:
    """评估窗口内最多可展示的重访次数：floor(W/T)。"""

    if revisit_seconds <= 0:
        return 0
    return max(0, int(window_seconds // revisit_seconds))


def coverage(
    metrics: RegionalMetricsResult, max_revisit_count: int | None = None
) -> dict:
    """数组第 i 项为至少覆盖 i+1 次（重访 i 次）的全区面积百分比。

    ``max_revisit_count`` 为展示档位上限（通常 floor(W/T)）；超出最高档的
    访问次数并入最高档，不改变可重访面积本身。
    """

    areas = Counter()
    qualified = 0.0
    for cell in metrics.grid_metrics:
        count = cell.merged_coverage_window_count
        areas[count] += cell.area_m2
        if count and cell.qualified:
            qualified += cell.area_m2
    total = metrics.city.total_area_m2

    def percent(area):
        return min(100.0, round(100 * area / total, 6)) if total else 0.0

    limit = max(areas, default=0)
    if max_revisit_count is not None:
        limit = min(limit, max_revisit_count + 1)
    limit = max(1, limit)
    levels = [0.0] * limit
    for n in range(limit, 0, -1):
        levels[n - 1] = percent(sum(area for count, area in areas.items() if count >= n))
    return dict(
        qualified_area_pct=percent(qualified),
        covered_area_pct=levels[0],
        coverage_by_visit_pct=levels,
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
    window_seconds = (store.end_utc - store.start_utc).total_seconds()
    cards = coverage(metrics, max_revisits(window_seconds, seconds))
    city = replace(
        metrics.city,
        qualified_area_pct=cards["qualified_area_pct"],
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
        achieved_area_pct=cards["qualified_area_pct"],
    )
    return TaskOutcome(
        dict(objective="revisit", recommended_result=recommended),
        metrics,
        indices,
        True,
        status,
        None,
    )
