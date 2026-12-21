"""5 项选星任务的 HTTP 层。

求解是 CPU/网络混合工作（传播、覆盖网格、Open-Meteo、CBC），不能放在请求线程里：
``POST /plans`` 只负责校验与入队，单 worker 线程按顺序执行，前端用 ``GET /plans/{id}``
轮询。任务状态保存在进程内，重启即丢；报告文件由后续 PR 落盘，不依赖任务状态。
"""

from __future__ import annotations

import copy
import threading
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select

from .coverage_engine.adapter import (
    PlanError,
    PlanSpec,
    collect_candidates,
    run_plan,
    tle_age_hours,
)
from .db.models import Aoi, TleCurrent, TleRecord
from .db.session import session_scope
from .report import find_run_dir, list_reports, report_root, write_report

router = APIRouter(prefix="/api/v1", tags=["plans"])

# 六个任务对外统一编号 task1..task6；引擎内部仍用 revisit/task1..task5 的历史实现。
# ``operation`` 是对外键，``engine_operation`` 是 PlanSpec.operation。
TASKS: tuple[dict[str, Any], ...] = (
    {
        "operation": "task1",
        "engine_operation": "revisit",
        "supports_auto_expand": False,
        "label": "区域重访",
        "required": ["revisit_hours"],
        "advanced": ["window_hours"],
        "defaults": {"revisit_hours": 48},
        "description": "给定区域与重访时间 T（48–168h，默认 48），优先扩大可重访面积，再减少卫星数量。",
    },
    {
        "operation": "task2",
        "engine_operation": "task1",
        "supports_auto_expand": True,
        "label": "最少星达到覆盖率",
        "required": [],
        "advanced": ["area_target_pct", "fallback_area_target_pct", "hours", "auto_expand"],
        "defaults": {
            "area_target_pct": 90,
            "fallback_area_target_pct": 90,
            "hours": 72,
            "auto_expand": False,
        },
        "description": "给定面积覆盖目标（默认 90%），求最少需要几颗星；按“至少成像一次”判定，可自动扩窗。",
    },
    {
        "operation": "task3",
        "engine_operation": "task2",
        "supports_auto_expand": False,
        "label": "最少星达到重访",
        "required": ["mrt_target_minutes"],
        "advanced": ["hours"],
        "defaults": {"mrt_target_minutes": 2880, "hours": 72},
        "description": "每格至少独立访问两次，且最长空档不超过上限（默认 48 小时），求达到目标面积所需的最少卫星数。",
    },
    {
        "operation": "task4",
        "engine_operation": "task3",
        "supports_auto_expand": False,
        "label": "给定星数最大化覆盖面积",
        "required": ["n_budget"],
        "advanced": ["hours", "exact_budget"],
        "defaults": {"n_budget": 3, "hours": 72},
        "description": "星数固定，在时间窗内求至少覆盖一次的面积最大；不设时间覆盖率门槛。",
    },
    {
        "operation": "task5",
        "engine_operation": "task4",
        "supports_auto_expand": False,
        "label": "给定星数最小化面积分位 MRT",
        "required": ["n_budget"],
        "advanced": ["area_target_pct", "mrt_area_quantile_pct", "exact_budget", "hours"],
        "defaults": {
            "n_budget": 3,
            "area_target_pct": 90,
            "mrt_area_quantile_pct": 90,
            "exact_budget": True,
            "hours": 72,
        },
        "description": "星数固定，求面积加权的分位 MRT 最小。",
    },
    {
        "operation": "task6",
        "engine_operation": "task5",
        "supports_auto_expand": False,
        "label": "给定星数最小化 ART",
        "required": ["n_budget"],
        "advanced": ["hours"],
        "defaults": {"n_budget": 3, "hours": 72},
        "description": "星数固定，求面积加权平均重访时间最小。",
    },
)

ENGINE_OPERATIONS = {item["operation"]: item["engine_operation"] for item in TASKS}
TASK_LABELS = {item["operation"]: item["label"] for item in TASKS}

ADVANCED_FIELDS: tuple[dict[str, Any], ...] = (
    {"name": "hours", "label": "时间窗 h", "type": "number", "default": 72},
    {"name": "window_hours", "label": "窗口 h", "type": "number", "default": None},
    {"name": "area_target_pct", "label": "面积目标 %", "type": "number", "default": 90},
    {"name": "fallback_area_target_pct", "label": "面积回退 %", "type": "number", "default": 90},
    {"name": "mrt_target_minutes", "label": "最长重访 min", "type": "number", "default": 2880},
    {"name": "n_budget", "label": "星数预算", "type": "number", "default": 3},
    {"name": "mrt_area_quantile_pct", "label": "面积分位 %", "type": "number", "default": 90},
    {"name": "exact_budget", "label": "精确星数", "type": "boolean", "default": None},
    {"name": "auto_expand", "label": "自动扩窗", "type": "boolean", "default": False},
    {"name": "grid_size_km", "label": "网格大小 km", "type": "number", "default": 5},
    {"name": "detection_step_s", "label": "检测步长 s", "type": "number", "default": 10},
)

DEFAULT_SENSOR_TYPES = ["optical"]

_REQUIRED: dict[str, tuple[str, ...]] = {
    item["operation"]: tuple(item["required"]) for item in TASKS
}


class PlanCreate(BaseModel):
    """六个任务的统一入参；由 ``operation`` 分派到引擎的历史实现。"""

    operation: Literal["task1", "task2", "task3", "task4", "task5", "task6", "revisit"]
    aoi_code: str | None = None
    aoi_wkt: str | None = None
    start_utc: datetime | None = None
    revisit_hours: int = Field(default=48, ge=48, le=168)
    window_hours: int | None = Field(default=None, ge=48, le=336)
    hours: int = Field(default=72, ge=24, le=336)
    area_target_pct: float | None = Field(default=None, gt=0, le=100)
    fallback_area_target_pct: float | None = Field(default=None, gt=0, le=100)
    auto_expand: bool = False
    mrt_target_minutes: float | None = Field(default=None, gt=0)
    n_budget: int | None = Field(default=None, ge=1, le=20)
    mrt_area_quantile_pct: float = Field(default=90.0, gt=0, le=100)
    exact_budget: bool | None = None
    sensor_types: list[Literal["optical"]] = Field(default=DEFAULT_SENSOR_TYPES, min_length=1)
    max_resolution_m: float = Field(default=10.0, gt=0, le=10.0)
    cloud_filter: bool = False
    cloud_threshold_pct: float = Field(default=70.0, gt=0, le=100)
    max_windows: int = Field(default=10, ge=1, le=100)
    max_weak_areas: int = Field(default=10, ge=1, le=100)

    @model_validator(mode="after")
    def _check(self) -> PlanCreate:
        if bool(self.aoi_code) == bool(self.aoi_wkt):
            raise ValueError("aoi_code 与 aoi_wkt 必须二选一")
        if self.sensor_types != ["optical"]:
            raise ValueError("六个任务目前只支持光学载荷")
        return self

    @property
    def engine_operation(self) -> str:
        if self.operation == "revisit":
            # v2.0.0 旧前端仍发 revisit；后端兼容归一到 task1。
            return "revisit"
        return ENGINE_OPERATIONS[self.operation]

    def to_spec(self) -> PlanSpec:
        start = self.start_utc or datetime.now(UTC)
        if start.tzinfo is None:
            start = start.replace(tzinfo=UTC)
        engine = self.engine_operation
        common = dict(
            aoi_code=self.aoi_code,
            aoi_wkt=self.aoi_wkt,
            start_utc=start,
            sensor_types=tuple(self.sensor_types),
            max_resolution_m=self.max_resolution_m,
            pointing="nadir",
            grid_size_km=5.0,
            detection_step_s=10,
            decision_step_s=60,
            selection_time_limit_s=30,
            greedy_time_limit_s=60,
            max_windows=self.max_windows,
            max_weak_areas=self.max_weak_areas,
            cloud_filter=self.cloud_filter,
            cloud_threshold_pct=self.cloud_threshold_pct,
        )
        if engine == "revisit":
            horizon = (
                float(self.window_hours)
                if self.window_hours is not None
                else min(3.0 * float(self.revisit_hours), 336.0)
            )
            return PlanSpec(
                operation="revisit",
                horizon_h=horizon,
                auto_expand=False,
                window_user_set=self.window_hours is not None,
                temporal_coverage_target_pct=None,
                mrt_target_minutes=float(self.revisit_hours) * 60.0,
                n_budget=None,
                allow_area_fallback=False,
                exact_budget=None,
                **common,
            )
        # 旧五个任务：窗口由 hours 直接给，面积目标沿用旧默认 90%。
        area_target = float(self.area_target_pct) if self.area_target_pct is not None else 90.0
        fallback = (
            float(self.fallback_area_target_pct)
            if self.fallback_area_target_pct is not None
            else min(90.0, area_target)
        )
        exact_budget = self.exact_budget
        if engine == "task4" and exact_budget is None:
            # 任务⑤对外是“给定星数”，默认补满到 N。
            exact_budget = True
        return PlanSpec(
            operation=engine,
            horizon_h=float(self.hours),
            auto_expand=bool(self.auto_expand) if engine == "task1" else False,
            window_user_set=False,
            # 旧 task1/task3 按面积口径：至少成像一次即覆盖。
            temporal_coverage_target_pct=0.001 if engine in {"task1", "task3"} else None,
            mrt_target_minutes=(
                float(self.mrt_target_minutes) if self.mrt_target_minutes is not None else 2880.0
            )
            if engine == "task2"
            else None,
            n_budget=(self.n_budget or 3) if engine in {"task3", "task4", "task5"} else None,
            area_target_pct=area_target,
            fallback_area_target_pct=fallback,
            allow_area_fallback=True,
            exact_budget=exact_budget,
            mrt_area_quantile_pct=float(self.mrt_area_quantile_pct),
            **common,
        )


_STAGE_BASE = {
    "prepare": 0.0,
    "grid": 1.0,
    "opportunities": 2.0,
    "cloud": 67.0,
    "selection": 72.0,
    "metrics": 97.0,
    "playback": 99.0,
    "done": 100.0,
}
_STAGE_WIDTH = {"opportunities": 65.0, "selection": 25.0}


def _progress_pct(stage: str, current: int | None, total: int | None) -> float:
    """把阶段内的 current/total 折算成 0–100 的总进度。"""

    if stage == "done":
        return 100.0
    if stage == "failed":
        return 0.0
    base = _STAGE_BASE.get(stage, 0.0)
    width = _STAGE_WIDTH.get(stage)
    if width is not None and total:
        fraction = max(0.0, min(1.0, float(current or 0) / float(total)))
        return min(99.0, base + width * fraction)
    if stage == "cloud":
        return 67.0 if current is None else 72.0
    return base


class JobStore:
    """单进程内的任务表；只保留最近 ``max_jobs`` 条。"""

    def __init__(self, max_jobs: int = 50) -> None:
        self._jobs: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="plan")
        self._max_jobs = max_jobs

    def create(self, spec: PlanSpec, task: str = "task1", label: str = "") -> dict[str, Any]:
        job_id = uuid.uuid4().hex[:12]
        job = {
            "job_id": job_id,
            "task": task,
            "task_label": label,
            "status": "queued",
            "created_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "progress": {
                "stage": "queued",
                "label": "排队中",
                "current": None,
                "total": None,
                "pct": 0.0,
                "elapsed_s": 0.0,
                "updated_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            },
            "result": None,
            "error": None,
        }
        with self._lock:
            self._jobs[job_id] = job
            self._trim()
        self._executor.submit(self._run, job_id, spec)
        return copy.deepcopy(job)

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return copy.deepcopy(job) if job else None

    def _trim(self) -> None:
        if len(self._jobs) <= self._max_jobs:
            return
        for key in list(self._jobs)[: len(self._jobs) - self._max_jobs]:
            self._jobs.pop(key, None)

    def _set_progress(
        self,
        job_id: str,
        stage: str,
        label: str,
        current: int | None,
        total: int | None,
    ) -> None:
        now = datetime.now(UTC)
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            created = datetime.fromisoformat(job["created_at"].replace("Z", "+00:00"))
            elapsed = max(0.0, (now - created).total_seconds())
            previous = (job.get("progress") or {}).get("pct", 0.0)
            pct = float(previous) if stage == "failed" else _progress_pct(stage, current, total)
            job["progress"] = {
                "stage": stage,
                "label": label,
                "current": current,
                "total": total,
                "pct": round(min(100.0, max(0.0, pct)), 1),
                "elapsed_s": round(elapsed, 1),
                "updated_at": now.isoformat().replace("+00:00", "Z"),
            }

    def _run(self, job_id: str, spec: PlanSpec) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            job["status"] = "running"
        self._set_progress(job_id, "prepare", "读取卫星与 TLE", None, None)
        try:
            result = run_plan(
                spec,
                progress=lambda stage, label, current, total: self._set_progress(
                    job_id, stage, label, current, total
                ),
            )
            with self._lock:
                job = self._jobs.get(job_id)
                if job is None:
                    return
                result["task"] = job.get("task") or "task1"
                result["task_label"] = job.get("task_label") or TASK_LABELS.get(
                    result["task"], ""
                )
                result["engine_operation"] = result.get("operation")
                job["status"] = "completed"
                job["result"] = result
            self._set_progress(job_id, "done", "完成", None, None)
        except PlanError as exc:
            with self._lock:
                job = self._jobs.get(job_id)
                if job is not None:
                    job["status"] = "failed"
                    job["error"] = {"code": exc.code, "message": exc.message, **exc.details}
            self._set_progress(job_id, "failed", "失败", None, None)
        except Exception as exc:  # noqa: BLE001 - 任务线程必须把失败写回任务
            with self._lock:
                job = self._jobs.get(job_id)
                if job is not None:
                    job["status"] = "failed"
                    job["error"] = {"code": "execution_error", "message": str(exc)}
            self._set_progress(job_id, "failed", "失败", None, None)


JOBS = JobStore()


@router.get("/plan-options")
def plan_options() -> dict[str, Any]:
    """向导渲染所需的全部静态选项与当前数据能力。"""

    with session_scope() as session:
        aois = session.scalars(
            select(Aoi).where(Aoi.level.in_(("city", "district"))).order_by(Aoi.level, Aoi.code)
        ).all()
        candidates, blocked = collect_candidates(session, tuple(DEFAULT_SENSOR_TYPES), 10.0)
        latest_epoch = session.scalar(
            select(func.max(TleRecord.epoch_utc)).join(
                TleCurrent, TleCurrent.tle_id == TleRecord.id
            )
        )
        oldest_epoch = session.scalar(
            select(func.min(TleRecord.epoch_utc)).join(
                TleCurrent, TleCurrent.tle_id == TleRecord.id
            )
        )
    reasons = Counter(item["reason"] for item in blocked)
    age = tle_age_hours(oldest_epoch) if oldest_epoch else None
    tle = {
        "latest_epoch_utc": latest_epoch,
        "oldest_epoch_utc": oldest_epoch,
        "max_age_hours": round(age, 1) if age is not None else None,
        "degraded": False,
        "stale": False,
    }
    return {
        "ok": True,
        "tasks": list(TASKS),
        "advanced": list(ADVANCED_FIELDS),
        "revisit": {
            "min_hours": 48,
            "max_hours": 168,
            "default_hours": 48,
            "window_cap_hours": 336,
            "window_rule": "min(3T, 336)，可被 window_hours 覆盖",
            "window_user_settable": True,
            "area_target_pct": None,
            "cloud_filter_default": False,
        },
        "sensor_types": [
            {"value": "optical", "label": "光学"},
        ],
        "defaults": {
            "sensor_types": DEFAULT_SENSOR_TYPES,
            "max_resolution_m": 10,
            "grid_size_km": 5,
            "detection_step_s": 10,
            "max_windows": 10,
            "max_weak_areas": 10,
            "cloud_filter": False,
            "cloud_threshold_pct": 70,
        },
        "aoi": [
            {"code": item.code, "name": item.name, "level": item.level, "adcode": item.adcode}
            for item in aois
        ],
        "aoi_limits": {
            "max_area_km2": 20_000,
            "levels": ["city", "district", "custom"],
        },
        "capability": {
            "plannable": len(candidates),
            "blocked": len(blocked),
            "blocked_by_reason": dict(reasons),
        },
        "tle": tle,
    }


@router.post("/plans", status_code=status.HTTP_202_ACCEPTED)
def create_plan(payload: PlanCreate) -> dict[str, Any]:
    task = "task1" if payload.operation == "revisit" else payload.operation
    job = JOBS.create(
        payload.to_spec(),
        task=task,
        label=TASK_LABELS.get(task, ""),
    )
    return {
        "ok": True,
        "job_id": job["job_id"],
        "status": job["status"],
        "status_url": f"/api/v1/plans/{job['job_id']}",
    }


@router.get("/plans/history")
def plan_history(operation: str | None = None, limit: int = 200) -> dict[str, Any]:
    """历史报告列表。只读 ``meta.json``，按生成时间倒序。

    路径要在 ``/plans/{job_id}`` 之前声明，否则 ``history`` 会被当成 job_id。
    """

    return {
        "ok": True,
        "root": str(report_root()),
        **list_reports(report_root(), operation=operation, limit=limit),
    }


@router.get("/plans/{job_id}")
def get_plan(job_id: str) -> dict[str, Any]:
    job = JOBS.get(job_id)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "plan_not_found", "job_id": job_id},
        )
    return {"ok": True, **job}


@router.post("/plans/{job_id}/report")
def create_report(job_id: str) -> dict[str, Any]:
    job = JOBS.get(job_id)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "plan_not_found", "job_id": job_id},
        )
    if job["status"] != "completed" or not job.get("result"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "plan_not_completed", "job_id": job_id, "status": job["status"]},
        )
    info = write_report(job["result"], job_id, task=job.get("task"))
    return {"ok": True, **info, "report_url": f"/api/v1/plans/{job_id}/report"}


@router.get("/plans/{job_id}/report")
def get_report(job_id: str) -> FileResponse:
    run_dir = find_run_dir(report_root(), job_id)
    path = run_dir / "report.html" if run_dir else None
    if path is None or not path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "report_not_found", "job_id": job_id},
        )
    return FileResponse(path)


__all__ = ["JOBS", "PlanCreate", "router"]
