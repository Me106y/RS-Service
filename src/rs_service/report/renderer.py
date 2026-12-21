"""Render a self-contained HTML report from a completed plan result."""

from __future__ import annotations

import json
import math
import os
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

BJ = timezone(timedelta(hours=8))
TEMPLATES = Path(__file__).resolve().parent
ACCURACY_NOTE = "TLE/SGP4; along-track ~1 km/day; not for sub-meter planning"

TASK_LABELS = {
    "task1": "最少星达到覆盖率",
    "task2": "最少星达到重访",
    "task3": "给定星数最大化覆盖面积",
    "task4": "给定星数最小化面积分位 MRT",
    "task5": "给定星数最小化 ART",
    "revisit": "区域重访",
}

# 旧客户端与老报告用长 slug；目录、历史分组与报告标题都只认 task1..task5。
LEGACY_TASK_KEYS = {
    "task_1_min_satellites_temporal": "task1",
    "task_2_min_satellites_mrt": "task2",
    "task_3_max_qualified_area": "task3",
    "task_4_min_area_quantile_mrt": "task4",
    "task_5_min_area_weighted_art": "task5",
}

OPERATION_LABELS = {
    **TASK_LABELS,
    **{legacy: TASK_LABELS[key] for legacy, key in LEGACY_TASK_KEYS.items()},
}


def task_key(operation: str | None) -> str:
    """把长短两种 operation 归一成任务键；v2 只有 revisit，旧报告仍是 task1..task5。"""

    value = str(operation or "")
    if value in TASK_LABELS:
        return value
    return LEGACY_TASK_KEYS.get(value, "other")


def _bj(value: str | None, fmt: str = "%Y-%m-%d %H:%M") -> str:
    if not value:
        return "—"
    moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return moment.astimezone(BJ).strftime(fmt)


def _outline_center(report_data: dict[str, Any]) -> tuple[float, float] | None:
    """AOI 轮廓的简单平均中心，用于给薄弱区一个“西南/东北”这类方位。"""

    outline = report_data.get("aoi_outline") or []
    points = [(float(item[1]), float(item[0])) for item in outline if len(item) >= 2]
    if not points:
        return None
    return (
        sum(item[0] for item in points) / len(points),
        sum(item[1] for item in points) / len(points),
    )


def _compass_label(
    lat: float, lon: float, center: tuple[float, float] | None
) -> str:
    if center is None:
        return ""
    center_lat, center_lon = center
    dlat = lat - center_lat
    dlon = (lon - center_lon) * math.cos(math.radians(center_lat))
    if abs(dlat) < 0.01 and abs(dlon) < 0.01:
        return "中部"
    bearing = math.degrees(math.atan2(dlon, dlat)) % 360.0
    labels = ["北", "东北", "东", "东南", "南", "西南", "西", "西北"]
    return labels[int((bearing + 22.5) // 45.0) % len(labels)]


def _decorate_weak_areas(
    weak: list[dict[str, Any]],
    city: dict[str, Any],
    report_data: dict[str, Any],
) -> None:
    """把 ``330100:-29:-2:0`` 换成用户能读懂的“西南 · 经纬度”。"""

    center = _outline_center(report_data)
    city_name = str(city.get("name") or "").rstrip("市")
    for item in weak:
        lat = item.get("representative_lat")
        lon = item.get("representative_lon")
        if lat is None or lon is None:
            item["location_label"] = str(item.get("grid_id") or "—")
            item["coord_label"] = ""
            continue
        direction = _compass_label(float(lat), float(lon), center)
        item["location_label"] = f"{city_name}{direction}" if city_name else direction
        item["coord_label"] = f"{float(lat):.3f}°N, {float(lon):.3f}°E"


def report_root() -> Path:
    configured = os.environ.get("RS_REPORT_DIR")
    if configured:
        return Path(configured).expanduser()
    # RS-Service 与 SIRIAgent 是相邻仓库；报告由 SIRIAGent 的 /api/files 提供。
    return Path(__file__).resolve().parents[3].parent / "SIRIAgent" / "reports" / "imaging-plan"


def _map_json(report_data: dict[str, Any]) -> str:
    playback = report_data.get("playback") or {}
    outline = report_data.get("aoi_outline") or []
    lons = [point[0] for point in outline] or [118.0, 121.0]
    lats = [point[1] for point in outline] or [29.0, 31.0]
    payload = {
        "bbox": [min(lons), min(lats), max(lons), max(lats)],
        "outline": outline,
        "uncovered": playback.get("uncovered") or [],
        "events": playback.get("events") or [],
        "colors": playback.get("colors") or {},
        "colors_light": playback.get("colors_light") or {},
        "total": max(1, int(playback.get("total") or 0)),
        "start_label": playback.get("start_label") or "—",
        "accesses": playback.get("accesses") or [],
    }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _notes(result: dict[str, Any]) -> list[str]:
    notes: list[str] = []
    notes.extend(str(item) for item in result.get("assumptions") or [])
    notes.extend(str(item) for item in result.get("warnings") or [])
    cloud = result.get("cloud") or {}
    if cloud.get("filtered"):
        sample = cloud.get("sample_points")
        sample_note = f"，采样点 {sample} 个" if sample else ""
        notes.append(
            "云量过滤：按 AOI 内网格代表点的 Open-Meteo 逐小时 cloud_cover "
            f">{cloud.get('threshold_pct')}% 逐网格剔除访问"
            f"（丢弃窗口 {cloud.get('dropped_windows')} 个{sample_note}）。"
        )
    else:
        notes.append(f"云量未过滤：{cloud.get('reason') or '未启用'}。")
    blocked = result.get("blocked_satellites") or []
    if blocked:
        where = "第 04 节「候选与排除」" if result.get("candidate_review") else "任务结果"
        notes.append(f"未参与选星 {len(blocked)} 颗，原因见{where}。")
    targets = result.get("targets") or {}
    operation = result.get("operation")
    if operation in {"task1", "task_1_min_satellites_temporal"}:
        notes.append(
            "达标判定：至少成像一次的面积占比目标 "
            f"{targets.get('area_pct', 90):g}%；不设时间门槛。"
        )
        area_pct = float((result.get("summary_cards") or {}).get("qualified_area_pct") or 0.0)
        area_target = targets.get("area_pct")
        if area_target is not None and area_pct < float(area_target) - 1e-9:
            notes.append(f"未达标面积 {100.0 - area_pct:.1f}%。")
    elif operation in {"task3", "task_3_max_qualified_area"}:
        notes.append(
            "覆盖面积：时间窗内至少被选中卫星覆盖一次的网格面积占比；"
            "面积按覆盖网格累加，不设额外时间门槛。"
        )
    elif operation in {"task5", "task_5_min_area_weighted_art"}:
        notes.append(
            "面积加权 ART：按网格面积加权的平均重访间隔（相邻两次覆盖之间的平均空档）；"
            "task5 不设面积目标，报告不展示面积达标率。"
        )
    elif operation == "revisit" and (result.get("summary_cards") or {}).get("period_coverage_pct"):
        notes.append(
            "周期从评估窗口起点划分，最后不足一个周期的时段按实际长度保留。"
            "重叠或相接的时段合并后按开始时间归入周期，边界时刻归入下一周期。"
            "最长空档按实际观测时间计算，含夜间和窗口首尾。"
        )
    elif operation == "revisit":
        notes.append(
            "重访次数分布：首次覆盖后每次独立访问计一次重访，各档为全区裁剪面积加权的累计占比，"
            "不能相加；档位按评估窗口 W ÷ 重访间隔 T 向下取整封顶，超出最高档的次数并入最高档。"
        )
    elif operation in {"task2", "task_2_min_satellites_mrt"}:
        minutes = _task2_mrt_target_min(result)
        cards = result.get("summary_cards") or {}
        achieved = float(cards.get("qualified_area_pct") or 0.0)
        visits = targets.get("min_visits")
        condition = f"独立访问至少 {visits} 次且" if visits else ""
        notes.append(
            f"达标面积按裁剪面积加权统计。达标网格{condition}最长空档不超过 "
            f"{_duration_label(minutes)}，空档包括夜间和窗口首尾。"
        )
        if achieved == 0.0:
            notes.append(
                "达标面积 0.0% 先看目标是不是低于物理下限：光学只覆盖白天，单格最长间隔至少是"
                "夜间空档（约 12–19 h），分钟级目标（如 24 分）必然为 0.0%。把「最长重访上限」"
                "改到小时级再求解，或改用全天候载荷；不要为此调低面积目标。"
            )
    elif operation in {"task4", "task_4_min_area_quantile_mrt"}:
        task4 = (result.get("selection") or {}).get("result") or {}
        mrt_s = float(task4.get("area_quantile_mrt_s") or 0.0)
        target = float(task4.get("area_target_pct") or targets.get("area_pct") or 90.0)
        total = int((result.get("report_data") or {}).get("playback", {}).get("total") or 0)
        uncovered = len(
            (result.get("report_data") or {}).get("playback", {}).get("uncovered") or []
        )
        playback_pct = (100.0 * (total - uncovered) / total) if total else 0.0
        notes.append(
            f"任务④的 KPI 是 {target:g}% 面积分位 MRT（{mrt_s / 3600.0:.1f} h）；"
            f"覆盖与回放显示至少覆盖一次的联合面积（{playback_pct:.1f}%），"
            "两者不是同一个指标。"
        )
    elif targets.get("temporal_coverage_pct") is not None and targets.get("area_pct") is not None:
        notes.append(
            "达标判定：单格时间覆盖率 ≥ "
            f"{targets['temporal_coverage_pct']:g}%，达到该阈值的面积占比目标 "
            f"{targets['area_pct']:g}%。"
        )
    if operation != "revisit" and result.get("city_pass_window_table"):
        notes.append(
            "对目标区域覆盖率 = 这次访问覆盖的网格数 ÷ 目标区域全部裁剪网格数；"
            "整体是否达标看所有访问的并集（首屏的面积数字），不是单次访问的覆盖率。"
        )
    cards = result.get("summary_cards") or {}
    if (
        operation in {"task3", "task_3_max_qualified_area"}
        and float(cards.get("covered_area_pct", cards.get("qualified_area_pct")) or 0.0) == 0.0
    ):
        notes.append("覆盖面积 0.0%：当前窗口内选中卫星没有覆盖目标区域；可延长窗口或换星。")
    tle = result.get("tle") or {}
    if tle.get("max_age_hours") is not None:
        notes.append(f"TLE 最大年龄 {tle['max_age_hours']:g} 小时。")
    notes.append("TLE 每日同步；SGP4 在 LEO 约 1 km/天，结果只用于可行性初判。")
    return list(dict.fromkeys(notes))


def _coverage_label(value: float | None) -> str:
    if value is None:
        return "—"
    if 99.94 < value < 100:
        return ">99.99" if value > 99.99 else f"{value:.2f}"
    if 0 < value < 0.05:
        return "<0.01" if value < 0.01 else f"{value:.2f}"
    return f"{value:.1f}"


def render_report(result: dict[str, Any], run_id: str | None = None) -> str:
    cards = result.get("summary_cards") or {}
    report_data = result.get("report_data") or {}
    playback = report_data.get("playback") or {}
    colors = playback.get("colors") or {}
    colors_light = playback.get("colors_light") or {}

    sats = []
    for item in report_data.get("sats") or []:
        key = str(item.get("sat_id"))
        sats.append(
            {
                **item,
                "color": colors.get(key, "#48c7d9"),
                "color_light": colors_light.get(key, "#0e7490"),
            }
        )

    passes = []
    for item in result.get("city_pass_window_table") or []:
        passes.append(
            {
                **item,
                "start_label": _bj(item.get("start_utc")),
                "end_label": _bj(item.get("end_utc")),
            }
        )

    segment_counts = Counter(
        item.get("norad_id") or item.get("satellite") for item in passes
    )
    segment_seen: defaultdict[Any, int] = defaultdict(int)
    for item in passes:
        key = item.get("norad_id") or item.get("satellite")
        segment_seen[key] += 1
        item["segment_index"] = segment_seen[key]
        item["segment_count"] = segment_counts[key]
    has_multi_segment = any(item["segment_count"] > 1 for item in passes)

    weak = list(result.get("weak_areas") or [])[:10]
    city = result.get("city") or {}
    _decorate_weak_areas(weak, city, report_data)
    start = (result.get("input_summary") or {}).get("start_utc")
    end = (result.get("input_summary") or {}).get("end_utc")
    window = result.get("window") or {}
    hours = window.get("used_horizon_h") or (result.get("input_summary") or {}).get(
        "analysis_horizon_h"
    )
    window_note = (
        f"请求 {window.get('requested_horizon_h'):g}h，自动扩窗到 {hours:g}h"
        if window.get("expanded") and window.get("requested_horizon_h") is not None
        else ""
    )
    targets = result.get("targets") or {}
    operation = result.get("operation")
    is_task1 = operation in {"task1", "task_1_min_satellites_temporal"}
    is_task3 = operation in {"task3", "task_3_max_qualified_area"}
    is_task4 = operation in {"task4", "task_4_min_area_quantile_mrt"}
    is_task2 = operation in {"task2", "task_2_min_satellites_mrt", "revisit"}
    is_task5 = operation in {"task5", "task_5_min_area_weighted_art"}
    is_revisit = operation == "revisit"
    # task3/task4 是各自口径，不再展示通用“时间覆盖率”；revisit 也不展示。
    show_temporal = (
        not is_task1 and not is_task3 and not is_task4 and not is_task5 and not is_revisit
    )
    area_target = targets.get("area_pct")
    label = OPERATION_LABELS.get(result.get("operation", ""), result.get("operation", "成图规划"))
    count = int(cards.get("satellite_count") or len(sats))
    area_pct = float(
        cards.get("covered_area_pct", cards.get("qualified_area_pct")) or 0.0
    )
    task4 = (result.get("selection") or {}).get("result") or {}
    mrt_s = float(task4.get("area_quantile_mrt_s") or 0.0)
    mrt_h = mrt_s / 3600.0
    n_budget = task4.get("n_budget")
    task2_target_min = _task2_mrt_target_min(result) if is_task2 else None
    if is_task4:
        mrt_target = float(task4.get("area_target_pct") or area_target or 90.0)
        target_label = f"{mrt_target:g}% 面积分位 MRT"
        target_value = f"{mrt_h:.1f}"
        target_unit = "h"
        budget_label = "星数预算 / 实际"
        budget_value = f"{n_budget or '—'} / {count} 颗"
    elif is_task3:
        target_label = "覆盖面积"
        target_value = f"{area_pct:.1f}"
        target_unit = "%"
        budget_label = ""
        budget_value = ""
    elif is_task5:
        # task5 没有“达标面积”这回事：它的 KPI 就是面积加权 ART。
        target_label = "面积加权 ART"
        target_value = f"{float(cards.get('area_weighted_art_minutes') or 0.0) / 60.0:.1f}"
        target_unit = "h"
        budget_label = ""
        budget_value = ""
    elif is_revisit:
        target_label = f"{_duration_label(task2_target_min)} 内可重访"
        target_value = _coverage_label(cards.get("qualified_area_pct"))
        target_unit = "%" if target_value != "—" else ""
        budget_label = "至少覆盖一次"
        budget_value = _coverage_label(cards.get("covered_area_pct"))
        if budget_value != "—":
            budget_value += "%"
    elif is_task2:
        # task2 的“达标”同时受面积目标与最长重访目标约束：只写目标面积会让人以为
        # 0.0% 是算法坏了，其实多半是重访目标低于物理下限（光学夜间无过境）。
        area_word = "目标" if is_revisit else "面积"
        target_label = (
            f"达标面积（最长重访 ≤ {_duration_label(task2_target_min)} · {area_word} {area_target:g}%）"
            if task2_target_min is not None and area_target is not None
            else f"达标面积（最长重访 ≤ {_duration_label(task2_target_min)}）"
            if task2_target_min is not None
            else f"达标面积（目标 {area_target:g}%）"
        )
        target_value = f"{area_pct:.1f}"
        target_unit = "%"
        budget_label = ""
        budget_value = ""
    elif area_target is not None:
        target_label = f"达标面积（目标 {area_target:g}%）"
        target_value = f"{area_pct:.1f}"
        target_unit = "%"
        budget_label = ""
        budget_value = ""
    else:
        target_label = "达标面积"
        target_value = f"{area_pct:.1f}"
        target_unit = "%"
        budget_label = ""
        budget_value = ""
    area_met = area_target is not None and area_pct >= float(area_target) - 1e-9
    show_weak = bool(weak) and not is_task1 and not is_revisit and (is_task4 or not area_met)
    weak_metric_mode = (
        "none" if is_task3 else "mrt" if is_task4 else "art" if is_task5 else "all"
    )
    if is_task4:
        headline = (
            f"{label}：选中 <em>{count}</em> 颗，"
            f"{float(task4.get('area_target_pct') or area_target or 90.0):g}% 面积分位 MRT "
            f"<em>{mrt_h:.1f} h</em>"
        )
    elif is_task3:
        headline = f"{label}：选中 <em>{count}</em> 颗，覆盖面积 <em>{area_pct:.1f}%</em>"
    elif is_task5:
        headline = (
            f"{label}：选中 <em>{count}</em> 颗，面积加权 ART "
            f"<em>{float(cards.get('area_weighted_art_minutes') or 0.0) / 60.0:.1f} h</em>"
        )
    elif is_revisit:
        headline = f"区域重访 · 选中 <em>{count}</em> 颗卫星"
    else:
        headline = f"{label}：选中 <em>{count}</em> 颗，达标面积 <em>{area_pct:.1f}%</em>"

    events_count = len(playback.get("events") or [])
    accesses = playback.get("accesses") or []
    tick_ms = max(900, min(2500, 12000 // max(1, events_count)))

    revisit_cap = None
    if is_revisit and hours and task2_target_min:
        revisit_cap = max(0, int(float(hours) // (float(task2_target_min) / 60.0)))
    environment = Environment(
        loader=FileSystemLoader(str(TEMPLATES)),
        autoescape=select_autoescape(["html"]),
    )
    return environment.get_template("report.html.j2").render(
        title=f"成图编成 · {city.get('name', '')}",
        generated_at=datetime.now(BJ).strftime("%Y-%m-%d %H:%M"),
        headline=headline,
        coverage_label=_coverage_label,
        min_visits=targets.get("min_visits"),
        qualified_grids=(
            ((result.get("selection") or {}).get("recommended_result") or {}).get("metrics") or {}
        ).get("qualified_grid_count"),
        total_grids=playback.get("total"),
        operation_label=label,
        city_name=city.get("name") or "—",
        city_area=float(city.get("area_km2") or 0.0),
        window_start=_bj(start),
        window_end=_bj(end),
        window_hours=hours,
        window_note=window_note or (
            "达到 336h 评估窗口上限（14 天）"
            if window.get("capped_by_horizon")
            else ""
        ),
        ceiling_value=(
            round(float(cards.get("ceiling_area_pct")), 1)
            if cards.get("ceiling_area_pct") is not None
            else None
        ),
        target_label=target_label,
        target_value=target_value,
        target_unit=target_unit,
        budget_label=budget_label,
        budget_value=budget_value,
        show_temporal=show_temporal,
        show_weak=show_weak,
        is_revisit=is_revisit,
        weak_metric_mode=weak_metric_mode,
        feasible=bool(result.get("feasible")),
        optimality={
            "proven_optimal": "已验证星数最少",
            "time_limited": "已达到求解时限，星数可能继续减少",
            "feasible_heuristic": "整数求解器不可用，已采用贪心选星方案",
        }.get(result.get("optimality"), "已完成") if is_revisit else result.get("optimality") or "—",
        sat_count=count,
        cards=cards,
        sats=sats,
        passes=passes,
        has_multi_segment=has_multi_segment,
        weak=weak,
        notes=_notes(result),
        map_json=_map_json(report_data),
        events_count=events_count,
        accesses=accesses,
        access_count=len(accesses),
        sat_colors={str(item["sat_id"]): item["color"] for item in sats},
        tick_ms=tick_ms,
        speed_label=f"{tick_ms / 1000:.1f} 秒/步",
        accuracy_note=result.get("accuracy_note") or ACCURACY_NOTE,
        algo_label="coverage-engine 0.1.0-rc.1 · RS-Service",
        purchase_run_id=run_id,
        review=_review_view(result),
        revisit_cap=revisit_cap,
        periodic=is_revisit and bool(cards.get("period_coverage_pct")),
        period_hours=_duration_label(task2_target_min) if is_revisit else None,
    )


def _review_view(result: dict[str, Any]) -> dict[str, Any] | None:
    """把 ``candidate_review`` 整理成模板可直接渲染的分组视图。

    报告只读 plan.json 里的这一份，不再做任何卫星级计算（同源断言要求
    报告里的颗数等于 rows 长度）。
    """

    review = result.get("candidate_review")
    if not isinstance(review, dict) or not review:
        return None
    # 拷贝后再补展示字段：渲染不能污染 plan.json 里的同一份 dict。
    rows = [dict(row) for row in (review.get("rows") or [])]
    summary = review.get("summary") or {}
    targets = review.get("targets") or {}
    verdict_labels = {"selected": "入选", "candidate": "备选", "excluded": "未采用"}
    for row in rows:
        row["verdict_label"] = verdict_labels.get(str(row.get("verdict")), str(row.get("verdict")))
    groups = []
    for item in summary.get("groups") or []:
        code = item.get("code")
        members = [row for row in rows if row.get("reason") == code]
        groups.append(
            {
                "code": code,
                "label": item.get("label") or code,
                "count": int(item.get("count") or len(members)),
                "rows": members,
                "top": members[:5],
            }
        )
    return {
        "degraded": bool(review.get("degraded")),
        "total": int(review.get("catalog_total") or len(rows)),
        "selected": int(summary.get("selected") or 0),
        "candidate": int(summary.get("candidate") or 0),
        "excluded": int(summary.get("excluded") or 0),
        "groups": groups,
        "ties": review.get("ties") or {},
        "cloud": review.get("cloud") or {},
        "notes": review.get("method_notes") or [],
        "targets": targets,
    }


def _duration_label(minutes: float | None) -> str:
    """目标时长用小时/分钟里更顺口的那个；task2 的目标常常是小时级。"""

    if minutes is None:
        return "—"
    if minutes >= 120:
        return f"{minutes / 60.0:g} h"
    return f"{minutes:g} 分"


def _task2_mrt_target_min(result: dict[str, Any]) -> float | None:
    """task2 的目标是「单格最长重访间隔上限」，单位分钟。"""

    selection = result.get("selection") or {}
    for key in ("recommended_result", "strict_result"):
        node = selection.get(key) or {}
        seconds = node.get("mrt_target_s")
        if seconds is not None:
            return float(seconds) / 60.0
    if (result.get("targets") or {}).get("revisit_hours") is not None:
        return float(result["targets"]["revisit_hours"]) * 60
    mrt_minutes = (result.get("targets") or {}).get("mrt_minutes")
    return float(mrt_minutes) if mrt_minutes is not None else None


def _round(value: Any, digits: int = 1) -> float | None:
    try:
        if value is None:
            return None
        return round(float(value), digits)
    except (TypeError, ValueError):
        return None


def build_kpi(key: str, result: dict[str, Any]) -> dict[str, Any]:
    """一份报告只对外暴露一个 KPI，口径随任务走。"""

    cards = result.get("summary_cards") or {}
    targets = result.get("targets") or {}
    selection = (result.get("selection") or {}).get("result") or {}
    if key == "task3":
        pct = cards.get("covered_area_pct", cards.get("qualified_area_pct"))
        return {
            "key": "covered_area_pct",
            "label": "覆盖面积",
            "value": _round(pct),
            "unit": "%",
        }
    if key == "task4":
        seconds = selection.get("area_quantile_mrt_s")
        target = selection.get("area_target_pct") or targets.get("area_pct") or 90.0
        hours = float(seconds) / 3600.0 if seconds is not None else None
        return {
            "key": "area_quantile_mrt_s",
            "label": f"{float(target):g}% 面积分位 MRT",
            "value": _round(hours),
            "unit": "h",
        }
    if key == "revisit":
        return {
            "key": "qualified_area_pct",
            "label": "可重访面积",
            "value": cards.get("qualified_area_pct"),
            "unit": "%",
        }
    if key == "task2":
        target = targets.get("revisit_hours")
        label = (
            f"达标面积（最长重访 ≤ {float(target):g} h）"
            if target is not None
            else "达标面积（最长重访 ≤ T）"
        )
        if targets.get("min_visits"):
            label = label.replace("（", f"（访问 ≥ {targets['min_visits']} 次，", 1)
        return {
            "key": "qualified_area_pct",
            "label": label,
            "value": _round(cards.get("qualified_area_pct")),
            "unit": "%",
        }
    if key == "task5":
        art = selection.get("area_weighted_art_s")
        if art is not None:
            return {
                "key": "area_weighted_art_s",
                "label": "面积加权 ART",
                "value": _round(float(art) / 3600.0),
                "unit": "h",
            }
        return {
            "key": "area_weighted_art_minutes",
            "label": "面积加权 ART",
            "value": _round(cards.get("area_weighted_art_minutes")),
            "unit": "分",
        }
    if key == "task1":
        target = targets.get("area_pct") or 90.0
        return {
            "key": "qualified_area_pct",
            "label": f"达标面积（目标 {float(target):g}%）",
            "value": _round(cards.get("qualified_area_pct")),
            "unit": "%",
        }
    return {
        "key": "qualified_area_pct",
        "label": "达标面积",
        "value": _round(cards.get("qualified_area_pct")),
        "unit": "%",
    }


# 对外六个任务的编号与标签；引擎内部仍是 revisit/task1..task5。
CANONICAL_LABELS = {
    "task1": "区域重访",
    "task2": "最少星达到覆盖率",
    "task3": "最少星达到重访",
    "task4": "给定星数最大化覆盖面积",
    "task5": "给定星数最小化面积分位 MRT",
    "task6": "给定星数最小化 ART",
}
CANONICAL_TO_ENGINE = {
    "task1": "revisit",
    "task2": "task1",
    "task3": "task2",
    "task4": "task3",
    "task5": "task4",
    "task6": "task5",
}
ENGINE_TO_CANONICAL = {value: key for key, value in CANONICAL_TO_ENGINE.items()}


def engine_to_canonical(operation: str | None) -> str:
    """结果里的 ``operation`` 是引擎键（revisit/task1..task5），转成对外编号。"""

    value = str(operation or "")
    return ENGINE_TO_CANONICAL.get(value, canonical_key(value))


def canonical_key(operation: str | None) -> str:
    """把新旧任何标识归一成对外 task1..task6。"""

    value = str(operation or "")
    if value in CANONICAL_LABELS:
        return value
    if value in ENGINE_TO_CANONICAL:
        return ENGINE_TO_CANONICAL[value]
    legacy = LEGACY_TASK_KEYS.get(value)
    if legacy:
        return ENGINE_TO_CANONICAL.get(legacy, legacy)
    return task_key(value)


def build_meta(
    result: dict[str, Any],
    run_id: str,
    *,
    created_at: str | None = None,
    task: str | None = None,
) -> dict[str, Any]:
    """历史列表要用的精简元数据：plan.json 动辄几百 KB，列表不能每份都全读。"""

    cards = result.get("summary_cards") or {}
    city = result.get("city") or {}
    window = result.get("input_summary") or {}
    key = task or engine_to_canonical(result.get("operation"))
    label = CANONICAL_LABELS.get(key) or TASK_LABELS.get(key, "其他任务")
    area_name = str(city.get("name") or "—")
    adcode = str(city.get("adcode") or "")
    return {
        "run_id": run_id,
        "task": key,
        "task_label": label,
        "aoi_kind": (
            "custom" if adcode.startswith("custom_") or area_name == "自定义范围" else "city"
        ),
        "area_name": area_name,
        "window_start": window.get("start_utc"),
        "window_end": window.get("end_utc"),
        "sat_count": int(cards.get("satellite_count") or 0),
        "kpi": build_kpi(CANONICAL_TO_ENGINE.get(key, key), result),
        "feasible": bool(result.get("feasible")),
        "created_at": created_at or datetime.now(UTC).isoformat(timespec="seconds"),
    }


def write_report(
    result: dict[str, Any],
    run_id: str,
    *,
    root: Path | None = None,
    task: str | None = None,
) -> dict[str, Any]:
    """落盘一份报告：``<root>/<task>/<run_id>/``，并挪动根上的 latest 软链。"""

    target_root = Path(root) if root else report_root()
    key = task or engine_to_canonical(result.get("operation"))
    target = target_root / key / run_id
    target.mkdir(parents=True, exist_ok=True)

    plan_path = target / "plan.json"
    plan_path.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    report_path = target / "report.html"
    report_path.write_text(render_report(result, run_id), encoding="utf-8")
    meta = build_meta(result, run_id, task=key)
    meta_path = target / "meta.json"
    meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")

    latest = target_root / "latest"
    link = Path(key) / run_id
    try:
        if latest.is_symlink() or latest.exists():
            latest.unlink()
        latest.symlink_to(link, target_is_directory=True)
    except OSError:
        (target_root / "latest.txt").write_text(link.as_posix(), encoding="utf-8")

    siriagent_root = target_root.parents[1]
    try:
        relative = report_path.relative_to(siriagent_root).as_posix()
        relative_plan = plan_path.relative_to(siriagent_root).as_posix()
        relative_meta = meta_path.relative_to(siriagent_root).as_posix()
    except ValueError:
        relative = str(report_path)
        relative_plan = str(plan_path)
        relative_meta = str(meta_path)
    return {
        "run_id": run_id,
        "task": key,
        "dir": str(target),
        "report_path": str(report_path),
        "plan_path": str(plan_path),
        "meta_path": str(meta_path),
        "relative_report": relative,
        "relative_plan": relative_plan,
        "relative_meta": relative_meta,
        "meta": meta,
        "latest": str(latest),
    }


__all__ = [
    "ACCURACY_NOTE",
    "build_meta",
    "render_report",
    "report_root",
    "task_key",
    "write_report",
]
