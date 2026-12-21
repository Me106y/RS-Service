# RS-Service API / MCP

只绑 `127.0.0.1`。浏览器经 `SIRIAgent` 反代访问 REST；DSH Agent 通过 MCP 调用。

## REST `/api/v1`

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/health` | 卫星数、最近同步、同步状态 |
| GET | `/satellites?category=&orbit=&payload_public=&limit=&offset=` | 卫星列表，默认 50 条 |
| GET | `/aoi` | AOI 列表（浙江省级 / 市级 / 区县） |
| GET | `/aoi/hangzhou` | 杭州 WGS84 市界 GeoJSON（Amap 转换，6406 点） |
| GET | `/positions?at=ISO` | 203 颗星下点；`at` 省略为当前，支持时间轴 |
| GET | `/satellites/{norad}` | 卫星 + 传感器 + 当前 TLE |
| GET | `/satellites/{norad}/passes?hours=24&lat=30.27&lon=120.16&min_elev=5&step=30` | 过境窗口；5° 可见，10°+太阳>10° 标 `optical_imaging_ok` |
| GET | `/satellites/{norad}/track?hours=2&step=60&at=ISO` | 星下点轨迹；`at` 支持时间轴 |
| GET | `/satellites/{norad}/position` | 当前星下点 |
| GET | `/sync/status` | 最近同步尝试、重试状态、TLE 最大年龄 |

所有响应带：

```json
{
  "accuracy_note": "TLE/SGP4; along-track ~1 km/day; not for sub-meter planning"
}
```

当前 203 颗均为 `payload_public=true`；接口仍保留 `payload_public=false` 的脱敏分支，只返回 `sensor_type/confidence`，不返回 `raw_spec`、分辨率、幅宽。

示例：

```bash
curl -s http://127.0.0.1:8766/api/v1/health
curl -s 'http://127.0.0.1:8766/api/v1/satellites?category=commercial&limit=5'
curl -s http://127.0.0.1:8766/api/v1/satellites/40118
```

## 成图规划 `/api/v1/plans`

六个任务共用同一套目录、AOI 与窗口：`task1` 区域重访（原 `revisit`），`task2`..`task6` 是恢复的历史五任务。对外统一编号 task1..task6，引擎内部仍复用 `revisit`/`task1`..`task5` 的历史实现（映射见 `plan_api.py` 的 `ENGINE_OPERATIONS`）。旧报告仍可读。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/plan-options` | 六个任务的 label/required/advanced/defaults、AOI（市/区县）、可规划数量、TLE 状态 |
| POST | `/plans` | `{operation:"task1".."task6", aoi_code|aoi_wkt, start_utc?, max_resolution_m?, cloud_filter?, ...任务字段}`；返回 202 + `job_id` |
| GET | `/plans/{job_id}` | `queued` / `running` / `completed` / `failed` + `progress` + 结果或错误 |
| POST | `/plans/{job_id}/report` | 用已完成结果渲染报告，落 `reports/imaging-plan/<task1..task6>/<job_id>/` |
| GET | `/plans/{job_id}/report` | 报告 HTML 本体（按 `run_id` 扫任务子目录） |
| GET | `/plans/history` | 历史报告扁平列表（只读 `meta.json`）；新 run `task="task1".."task6"`，旧 run 保留 |

任务表（`required` 为必填，其余为 advanced；`hours` 是 24–336h 的评估窗口）：

| operation | 名称 | 必填 | 可选 | 首屏 KPI |
| --- | --- | --- | --- | --- |
| task1 | 区域重访 | `revisit_hours` | `window_hours` | 重访次数分布（不展示旧两项 KPI） |
| task2 | 最少星达到覆盖率 | — | `area_target_pct`、`fallback_area_target_pct`、`hours`、`auto_expand` | 达标面积（目标 X%） |
| task3 | 最少星达到重访 | `mrt_target_minutes` | `hours` | 达标面积（独立访问 ≥ 2 次且最长空档 ≤ T） |
| task4 | 给定星数最大化覆盖面积 | `n_budget` | `hours`、`exact_budget` | 覆盖面积 |
| task5 | 给定星数最小化面积分位 MRT | `n_budget` | `area_target_pct`、`mrt_area_quantile_pct`、`exact_budget`、`hours` | X% 面积分位 MRT |
| task6 | 给定星数最小化 ART | `n_budget` | `hours` | 面积加权 ART |

- 兼容：v2.0.0 旧前端仍可提交 `operation="revisit"`，后端归一到 `task1` 并落 `task1` 目录；新调用只使用 `task1`..`task6`。
- `task1` 口径：默认 `W = min(3T, 336h)`；T 为整数，范围 48–168，默认 48。可选 `window_hours`（48–336）覆盖默认窗口，此时 `window.window_rule="user"`。无全区达标线，`allow_area_fallback=false`；`auto_expand=false`。未指定 `window_hours` 且 T>112h 时 W 达到 336h 上限（14 天），结果 `window.capped_by_horizon=true` 并标注。
- 同一组选中卫星按全区裁剪面积加权。每个 5 km 网格合并重叠及相接的有效时段。至少有一次访问且最长空档（含夜间与窗口首尾）≤ T 计入可重访面积。若全目录没有可按期访问的网格，优先覆盖能访问一次的区域。
- `task1` 的 `targets.revisit_hours` 为 T，`targets.area_pct` 和 `targets.temporal_coverage_pct` 为 null。完成计算的方案 `feasible=true`，即使部分覆盖。星数最优性用 `optimality` 表示，已证明最优为 `proven_optimal`，超时为 `time_limited`，求解器不可用时保留贪心方案并标记 `feasible_heuristic`。
- `task3` 逐格合并重叠或相接的覆盖时段，至少两次独立访问且含首尾及夜间的最长空档不超过 T 才计入达标面积。按裁剪面积加权，默认目标 90%。新结果的 `targets.min_visits=2`。新报告网格属性 `visit_count` 记录合并后的访问次数。Task3 的 `report_data.playback.accesses` 按单星连续过境分图，跨图保留重复覆盖的网格。图数与单格独立访问次数分别统计。
- `task1` 的 `summary_cards` 中 `estimate=true`，`qualified_area_pct` 为满足最长空档要求的可重访面积占比，`covered_area_pct` 为至少一次覆盖占比。两项供选星与历史记录使用。
- 新结果从窗口起点按 T 分为左闭右开周期，末段保留实际长度。逐格合并相接或重叠时段，按开始时间归入周期。一个周期最多计一次，首次覆盖不计重访。`period_coverage_pct[i]` 为第 i+1 个周期的覆盖面积占比，`coverage_by_visit_pct[i]` 为至少覆盖 i+1 个周期的累计面积占比。均按裁剪面积加权，空档位为 0。W=144h、T=48h 最多重访两次。网格属性 `covered_periods` 列出有覆盖的周期编号（从 1 开始），`visit_count` 仍为实际独立访问次数。新报告 `report_data.playback.accesses` 每个周期一张图，单星连续时段裁剪到周期后累加成像时长。旧结果没有 `period_coverage_pct`，保留原独立访问口径。
- 进度：`GET /plans/{job_id}` 的 `progress={stage,label,current,total,pct,elapsed_s,updated_at}`；阶段 `prepare/grid/opportunities/cloud/selection/metrics/playback/done`。机会阶段 `current/total` 是已传播卫星数；选星阶段 1/2、2/2。前端 1.2s 轮询，不提供 ETA。
- AOI：只支持市/区县 adcode 或浙江省内 `POLYGON` WKT；自定义面积 >20,000 km² 返回 `aoi_too_large`，省级 AOI 也返回 `aoi_too_large`。
- 载荷：只对光学开放；`sensor_types` 固定 `["optical"]`；`max_resolution_m` 只接受 1/2/5/10。目录 203 颗（全部 ≤10m 光学，含 3 颗 Sentinel-2、110 颗 PlanetScope Flock），可规划 203 颗；新增星按 `official/vendor/approx` 标 `confidence` 并保存 `source_url`，报告与目录可追溯。高光谱保留在星历，不参与成图选星。
- 云量：默认**不过滤**；`cloud_filter=true` 时按 AOI 内网格代表点取 Open-Meteo 逐小时 `cloud_cover`，逐网格剔除 >70% 的访问；取不到时不过滤并在 assumptions 说明。请求按窗口起点带 `past_days`（≤92 天）/ `forecast_days`（≤16 天），窗口超出数据范围的小时按"无云量数据"处理，不剔除但标明。过滤结果 `cloud.per_sat={sat_index:{dropped,clear,no_data}}` 逐星三态计数。
- 成像门限：非 SAR 最小仰角 ≥10°；光学另要求目标地面太阳高度 ≥10°（`RS_OPTICAL_SUN_MIN_DEG`，默认 10）；夜间/低仰角窗口不进入覆盖与选星。
- 选星限时：贪心 ≤60s（`greedy_time_limit_s`），ILP ≤30s（`selection_time_limit_s`）；到点返回当前最好集合，`optimality=time_limited`。
- TLE 年龄按 `tle_record.epoch_utc` 实时计算并展示 `max_age_hours`；不再按 72h/7 天做降级或拒绝求解（`degraded`/`stale` 恒为 false）。
- 任务状态在进程内；重启丢任务，报告文件保留；前端用 localStorage 的 job_id 恢复，404 时提示“任务已失效”。
- 报告落盘：`reports/imaging-plan/<task1..task6>/<run_id>/{plan.json,report.html,meta.json}`；旧 task1~task5 目录保留；根上 `latest` 软链指向最近一份。
- `task1` 报告显示选中星数，并逐档展示重访次数分布；不再显示可重访、至少一次覆盖两项 KPI。结果含 `candidate_review` 时增加第 04 节「候选与排除」：目录计数只允许出现在该节；按原因分组、默认折叠，PDF 只印分组计数与前 5 颗。
- `candidate_review`：`{generated_by, degraded, catalog_total, summary:{selected,candidate,excluded,groups[]}, targets:{area_pct,qualified_area_pct,total_cells}, ties:{greedy_only,ilp_only,shared_count}, cloud:{filtered,dropped_windows,no_data_pct}, method_notes[], rows[]}`。`targets.area_pct` 是推荐方案的可重访面积，用作替换比较基准（不是硬目标）。闭环 `catalog_total = selected + candidate + excluded`；每行 `{sat_id,name,sensor_class,resolution_m,swath_km,covered_cells,covered_pct,access_count,standalone_qualified_pct,marginal_cells,cloud{...},verdict,reason,reason_label,evidence,replaces[]}`。`verdict ∈ selected|candidate|excluded`；主原因唯一，优先级 `data_unavailable > no_track > elevation_below_threshold > night_only > geometry_miss > cloud_dropped > insufficient > redundant > equivalent_tie > alternate > selected`。备选用覆盖并集重算（替换某颗入选星后仍达到推荐方案的可重访面积），不重跑 ILP；解释段不改 `selected_sat_ids/feasible/optimality`，300 s 防呆、超时置 `degraded=true` 并降级为 `not_evaluated`。
- `GET /plans/history` 返回 `{ok, root, runs[], total, by_task}`；`runs` 按 `created_at` 倒序，字段沿用 `run_id/task/task_label/aoi_kind/area_name/window_start/window_end/sat_count/kpi/feasible/created_at/relative_report/relative_plan/has_report`；`task1` 的 KPI 是「可重访面积」，`task2`..`task6` 按上表。

## 遥感解译 `/api/v1/interpret`

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/interpret/images` | 购买 / 上传 / 示例图清单（kind/group/name/path/宽高） |
| POST | `/interpret/change-detection` | 变化检测（FlickCD，双图）；`{before_path, after_path}` |
| POST | `/interpret/object-detection` | 目标检测（YOLOX-S COCO 80 类，单图）；`{image_path}` |
| POST | `/interpret/semantic-segmentation` | 语义分割（SparseMask OpenEarthMap 8 类，单图）；`{image_path}` |
| POST | `/interpret/process-image` | 图像处理（灰度 / Canny / 降噪）；`{image_path, operator, level?}` |

- 路径只允许 `workspace/` 或 `demo/` 下；越界 403、文件不存在 422、变化检测超时 504。
- 结果写 `SIRIAgent/reports/interpret/<run_id>/`（`mask.png` / `object_annotated.png` / `semantic_seg_map.png` + `semantic_seg_overlay.png` / `result.json`）。
- 每个响应带 `accuracy_note`；目标检测 `accuracy_note` 为「YOLOX-S 估计（阈值 0.25 / NMS 0.45），结果需人工复核；输入限制最大边 2048」。
- 目标检测权重 `data/models/object_detection/yolox_s.pth`（Megvii 官方 COCO 预训练，Apache-2.0，约 68.7MB）不入库，用 `.venv/bin/python scripts/fetch_models.py yolox` 拉取（ghproxy 镜像 + SHA256 校验）。
- 语义分割权重 `data/models/semantic_segmentation/sparsemask_openearthmap.onnx`（MIT 代码 / OpenEarthMap 权重 CC BY-NC-SA，限所内非商用，11.9MB）不入库，用 `scripts/fetch_models.py sparsemask` 拉取；类别表随权重目录 `sparsemask_config.json`（8 类 + 调色板，入库）。
- 图像处理档位：`canny` ∈ soft/normal/sharp（默认 normal）、`denoise` ∈ light/medium/strong（默认 light）；灰度忽略档位。
- 语义分割 `accuracy_note`：「SparseMask（OpenEarthMap 8 类预训练）估计，逐像素类别需人工复核；输入等比缩到长边 1024 后推理，再最近邻上采样回原尺寸」。

## MCP（Streamable HTTP）

启动：`rs-service serve-mcp --port 8765`，端点为 `http://127.0.0.1:8765/mcp`。
DSH 侧工具名带前缀：`mcp__rs-service__<tool>`。

| 工具 | 入参 | 出参 |
| --- | --- | --- |
| `list_satellites` | `category?`, `orbit?` | 203 颗摘要（norad/name/category/orbit/payload_public） |
| `get_satellite` | `sat_id` | 目录 + 传感器摘要 + TLE 年龄 |
| `next_passes` | `sat_id`, `hours?`, `lat?`, `lon?`, `min_elev?` | 过境窗口（AOS/LOS/TCA/最大仰角/太阳高度/光学可用） |
| `ground_track` | `sat_id`, `hours?`, `step_s?` | 星下点轨迹 |
| `list_positions` | — | 203 颗当前星下点（批量） |
| `current_position` | `sat_id` | 当前星下点 |
| `sync_status` | — | 最近同步、重试状态、TLE 最大年龄 |
| `list_aoi` | `level?`, `query?` | 浙江省级 / 市级 / 区县 AOI（adcode、名称、bbox、面积） |
| `list_workspace_images` | — | 购买 / 上传 / 示例图清单 |
| `detect_change` | `before_path`, `after_path` | 掩膜路径、变化像素/占比、连通域、耗时、`accuracy_note` |
| `detect_objects` | `image_path` | 标注图路径、目标数/类别数、检测框列表、耗时、`accuracy_note` |
| `segment_semantics` | `image_path` | 分类专题图/叠加图路径、各类面积占比、类别数、耗时、`accuracy_note` |
| `process_image` | `image_path`, `operator`(`grayscale`\|`canny`\|`denoise`), `level?` | 结果图路径、算子/档位、尺寸、耗时、`accuracy_note` |

后续工具（`get_tle`、`propagate`、`run_command`）按需求文档 §5.2 逐步补齐；每个工具同时更新本文件与 `COMMANDS.md`。

## 错误约定

- 卫星不存在：`{"ok": false, "error": "not_found", "sat_id": ...}`。
- 同步失败：`sync_status.last_run.status` 为 `retrying` / `abandoned`，并带 `error_code`。
- TLE 年龄只作信息展示，不阻塞求解；过期数据仍由同步任务更新。
