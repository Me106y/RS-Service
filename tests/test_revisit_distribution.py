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
