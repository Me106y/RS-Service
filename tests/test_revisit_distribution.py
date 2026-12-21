from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from rs_service.coverage_engine import revisit


def sample():
    from regional_opportunities import AccessWindow, OpportunityStore

    start = datetime(2026, 1, 1, tzinfo=UTC)
    cells = [SimpleNamespace(grid_id=str(i), area_m2=a) for i, a in enumerate([65, 25, 10])]
    store = OpportunityStore(
        tuple(SimpleNamespace(norad_id=i) for i in range(3)),
        SimpleNamespace(cells=cells),
        start,
        start + timedelta(hours=144),
        10,
        10,
    )
    for sat, cell, hours in [(0, 0, [10, 11, 40, 70, 100, 130]), (0, 1, [20]), (1, 0, [10])]:
        store.windows[sat, cell] = tuple(
            AccessWindow(
                sat,
                sat,
                str(sat),
                cell,
                str(cell),
                start + timedelta(hours=h),
                start + timedelta(hours=h + 1),
                3600,
            )
            for h in hours
        )
    return store


def test_partial_area_and_capped_revisits():
    store = sample()
    result = revisit.select(store, 48 * 3600, 60, 30)
    assert result.selected_sat_indices == (0,)
    assert result.feasible
    cap = revisit.max_revisits(144 * 3600, 48 * 3600)
    assert cap == 3
    cards = revisit.coverage(result.metrics, cap)
    assert cards["qualified_area_pct"] == 65
    assert cards["covered_area_pct"] == 90
    # 同格 5 次访问（重访 4 次）在 144h/48h 下封顶到 3 次重访，超出并入最高档。
    assert cards["coverage_by_visit_pct"] == [90, 65, 65, 65]


def test_cap_is_floor_of_window_over_interval():
    assert revisit.max_revisits(144 * 3600, 48 * 3600) == 3
    assert revisit.max_revisits(48 * 3600, 48 * 3600) == 1
    assert revisit.max_revisits(48 * 3600, 168 * 3600) == 0
    assert revisit.max_revisits(336 * 3600, 48 * 3600) == 7
    assert revisit.max_revisits(144 * 3600, 0) == 0


def test_short_window_and_no_visits():
    store = sample()
    store.end_utc = store.start_utc + timedelta(hours=48)
    assert (
        revisit.coverage(
            revisit.select(store, 48 * 3600, 60, 30).metrics,
            revisit.max_revisits(48 * 3600, 48 * 3600),
        )["qualified_area_pct"]
        == 90
    )
    store.windows.clear()
    assert revisit.coverage(
        revisit.select(store, 48 * 3600, 60, 30).metrics,
        revisit.max_revisits(48 * 3600, 48 * 3600),
    )["coverage_by_visit_pct"] == [0]


def test_no_periodic_area_still_returns_once_coverage():
    result = revisit.select(sample(), 60, 60, 30)
    cards = revisit.coverage(result.metrics)
    assert cards["qualified_area_pct"] == 0
    assert cards["covered_area_pct"] == 90


def test_missing_solver_keeps_greedy_solution(monkeypatch):
    def unavailable(*args, **kwargs):
        raise OSError("CBC unavailable")

    monkeypatch.setattr(revisit.pulp.LpProblem, "solve", unavailable)
    assert revisit._minimize({frozenset({0, 1})}, 60, 30) == ((0,), "feasible_heuristic")


def test_task3_requires_two_distinct_visits_and_bounded_gaps():
    from dataclasses import replace

    import regional_selection as selection

    store = sample()
    store.end_utc = store.start_utc + timedelta(hours=72)
    window = store.windows[0, 0][0]

    def visit(hour, sat=0):
        start = store.start_utc + timedelta(hours=hour)
        return replace(window, sat_index=sat, start_utc=start, end_utc=start + timedelta(hours=1))

    store.windows = {(0, 0): (visit(30),)}
    # 其他任务仍可按单纯的最长空档评估。
    assert selection._evaluate(store, [0], 48 * 3600).city.qualified_area_pct == 65
    store.require_revisit = True
    for visits in [(), (visit(30),), (visit(30), visit(30.5)), (visit(30), visit(31)),
                   (visit(1), visit(60)), (visit(50), visit(65)), (visit(1), visit(10))]:
        store.windows = {(0, 0): visits}
        assert selection._evaluate(store, [0], 48 * 3600).city.qualified_area_pct == 0
    store.windows = {(0, 0): (visit(10), visit(59))}
    assert selection._evaluate(store, [0], 48 * 3600).city.qualified_area_pct == 65


def test_task3_solvers_need_separate_passes_not_separate_satellites(monkeypatch):
    import shutil
    from dataclasses import replace

    import pulp
    import regional_selection as selection

    if shutil.which("cbc"):
        monkeypatch.setattr(pulp.PULP_CBC_CMD, "pulp_cbc_path", shutil.which("cbc"))
    store = sample()
    store.require_revisit = True
    store.decision_step_s = 3600
    store.end_utc = store.start_utc + timedelta(hours=72)
    first = store.windows[0, 0][0]
    second = replace(first, start_utc=first.start_utc + timedelta(hours=30),
                     end_utc=first.end_utc + timedelta(hours=30))
    for solve in (selection.greedy_select_mrt, selection.ilp_select_mrt):
        params = dict(mrt_target_s=48 * 3600, area_target_pct=65)
        store.windows = {(0, 0): (second,), (1, 0): (replace(second, sat_index=1),)}
        assert not solve(store, **params).feasible
        store.windows[1, 0] = (replace(first, sat_index=1),)
        result = solve(store, **params)
        assert result.feasible and len(result.selected_sat_indices) == 2
        store.windows = {(0, 0): (first, second)}
        result = solve(store, **params)
        assert result.feasible and result.selected_sat_indices == (0,)


def test_task3_maps_keep_repeat_passes_even_without_full_coverage():
    from dataclasses import replace

    from rs_service.coverage_engine.adapter import _accesses

    store = sample()
    store.require_revisit = True
    for sat in store.satellites:
        sat.name = str(sat.norad_id)
    for i, cell in enumerate(store.grid.cells):
        cell.representative_lon, cell.representative_lat = i, 0
    first, adjacent, later = store.windows[0, 0][:3]
    store.windows = {
        (0, 0): (first, adjacent, later),
        (1, 0): (replace(first, sat_index=1),),
        (0, 1): (replace(first, grid_index=1),),
    }
    maps = _accesses(store, [0, 1], store.grid.cells)
    assert [item["cells"] for item in maps] == [2, 1, 1]
    assert [item["duration_minutes"] for item in maps] == [120, 60, 60]
    assert maps[0]["points"][0] == maps[2]["points"][0]
