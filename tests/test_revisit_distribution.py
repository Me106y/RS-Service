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


def summarize(store, hours=48):
    result = revisit.select(store, hours * 3600, 60, 30)
    periods = revisit.periods(store, result.selected_sat_indices, hours * 3600)
    return revisit.coverage(result.metrics, periods)


def test_periods_deduplicate_before_area_weighting():
    store = sample()
    cards = summarize(store)
    assert cards["qualified_area_pct"] == 65
    assert cards["covered_area_pct"] == 90
    assert cards["coverage_by_visit_pct"] == [90, 65, 65]
    assert cards["period_coverage_pct"] == [90, 65, 65]


def test_period_boundaries_same_period_and_crossing():
    from dataclasses import replace

    store = sample()
    window = store.windows[0, 0][0]

    def visits(*hours, sat=0):
        return tuple(replace(window, sat_index=sat,
                             start_utc=store.start_utc + timedelta(hours=h),
                             end_utc=store.start_utc + timedelta(hours=h + 1)) for h in hours)

    store.windows = {(0, 0): visits(10, 50, 90, 130), (1, 0): visits(55, sat=1)}
    assert summarize(store)["coverage_by_visit_pct"] == [65, 65, 65]
    assert [len(p) for p in revisit.periods(store, [0, 1], 48 * 3600)] == [1, 1, 1]
    store.windows = {(0, 0): visits(50, 90)}
    assert summarize(store)["coverage_by_visit_pct"] == [65, 0, 0]
    store.windows = {(0, 0): visits(48, 96, 144)}
    assert summarize(store)["period_coverage_pct"] == [0, 65, 65]
    store.windows = {(0, 0): visits(47.5, 48.5, 97)}
    assert summarize(store)["period_coverage_pct"] == [65, 0, 65]
    store.end_utc = store.start_utc + timedelta(hours=100)
    assert summarize(store)["period_coverage_pct"] == [65, 0, 65]


def test_short_window_and_no_visits():
    store = sample()
    store.end_utc = store.start_utc + timedelta(hours=48)
    assert summarize(store)["coverage_by_visit_pct"] == [90]
    assert summarize(store, 72)["coverage_by_visit_pct"] == [90]
    store.windows.clear()
    assert summarize(store)["coverage_by_visit_pct"] == [0]


def test_period_counts_do_not_replace_gap_checks():
    store = sample()
    store.windows = {(0, 0): tuple(store.windows[0, 0][i] for i in (0, 3, 5))}
    cards = summarize(store)
    assert cards["qualified_area_pct"] == 0
    assert cards["coverage_by_visit_pct"] == [65, 65, 65]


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
