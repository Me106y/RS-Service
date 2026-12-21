# Changelog

RS-Service 的用户可见变化。版本规则见 [VERSIONING.md](https://github.com/Me106y/SIRIAgent/blob/main/docs/VERSIONING.md)。

## [2.8.0] - 2026-12-21

### Changed

- Task1 按固定周期统计每格覆盖，同周期只计一次，首次不计重访。报告逐周期绘图，保留实际最长空档复核。

## [2.7.1] - 2026-12-21

### Fixed

- Task3 报告按卫星过境分别绘图，保留重复覆盖的网格，显示满足重访条件的网格数。

## [2.7.0] - 2026-12-21

### Changed

- Task3 选星和报告仅将至少有两次独立访问且最长空档符合上限的网格计入达标面积。单次过境、重叠和相接时段均不能单独构成重访。

## [2.6.1] - 2026-12-21

### Fixed

- 区域重访 HTML 报告恢复“至少重访 1 次”一档，显示至少两次独立访问的累计面积占比。

## [2.6.0] - 2026-12-21

### Added

- 成图恢复六个任务（对外 `task1`..`task6`）：`task1` 区域重访（沿用 Q9 口径）；`task2` 最少星达到覆盖率；`task3` 最少星达到重访；`task4` 给定星数最大化覆盖面积；`task5` 给定星数最小化面积分位 MRT；`task6` 给定星数最小化 ART。`POST /plans` 接受 `operation=task1..task6`，`/plan-options` 返回每个任务的 required/advanced/defaults；引擎内部仍复用 `revisit`/`task1`..`task5` 的历史实现。
- 报告按 `reports/imaging-plan/<task1..task6>/<run_id>/` 落盘，`meta.json` 与历史列表使用对外编号和任务标签。

## [2.5.1] - 2026-12-20

### Fixed

- 区域重访报告和结果页的次数分布不再单列“至少重访 1 次”，保留“至少覆盖 1 次”并从“至少重访 2 次”起展示。

## [2.5.0] - 2026-12-20

### Added

- `plan.json.candidate_review`：`revisit` 结果逐颗解释候选卫星为什么入选 / 备选 / 未采用，闭环 `目录星数 = 入选 + 备选 + 未采用`。主原因唯一（数据不可用 / 轨迹未经过 / 仰角不足 / 仅夜间过境 / 视场未覆盖 / 云量剔除 / 增量未纳入 / 冗余 / 等价解 / 备选）+ 可核对依据；备选用覆盖并集重算（替换某颗入选星后仍达到推荐方案的可重访面积），不重跑 ILP，不改求解结果。
- 报告新增第 04 节「候选与排除」：按原因分组、默认折叠、PDF 只印分组计数与前 5 颗。

### Changed

- 区域重访报告和结果页不再显示可重访、至少一次覆盖两项 KPI，只保留重访次数分布；次数档位按评估窗口 W 与重访间隔 T 向下取整封顶，超出最高档的次数并入最高档。
- 云量取数按窗口起点补 `past_days`/`forecast_days`，含过去时段的窗口也能取到数据；过滤结果改为逐星三态计数（剔除 / 保留 / 无数据），写进 `cloud.per_sat`。

## [2.4.0] - 2026-12-20

### Changed

- 区域重访不设全区达标线。优先最大化最长空档 ≤ T 且有访问的面积，同面积尽量少选星。按全区裁剪面积显示重访、至少一次覆盖及累计各档重访占比（估算）。每格合并重叠或相接时段，首次后才计重访，档位不封顶。（2.5.0 起界面不再展示前两项 KPI，次数档位封顶。）

## [2.3.0] - 2026-11-16

### Added

- `PlanCreate.window_hours`（可选，48–336）：用户可覆盖默认的 `3T` 评估窗口；`window.window_rule="user"`。默认仍为 `min(3T, 336h)`。

## [2.2.1] - 2026-11-16

### Fixed

- 放开 vendored `analysis_horizon_h` 的 168h 上限到 336h；否则 T>56h 时 `W=3T` 会被 schema 拒绝，和新的 336h 策略不一致。

## [2.2.0] - 2026-11-16

### Changed

- 重访时间 T 改为可自由设定：整数 48–168h，默认 48；评估窗口 `W = min(3T, 336h)`（14 天上限），不再受 TLE 7 天限制。
- 取消 TLE 降级与 7 天拒绝策略：`degraded`/`stale` 恒为 false，TLE 年龄只作展示，不再阻塞求解。
- `PlanCreate.revisit_hours` 改为 `int` + 范围校验；`plan-options` 返回 `min_hours/max_hours/window_cap_hours`，不再返回固定档位。
- 报告窗口标注改为 `capped_by_horizon`，文案改为 336h 上限。

## [2.1.8] - 2026-11-16

### Tests

- 修正 `test_plan_api.py` 的 import 排序，ruff 恢复全绿。

## [2.1.7] - 2026-11-16

### Changed

- 「访问」改为按覆盖并集分组：一次访问可以由多颗卫星的过境拼成，直到覆盖全部网格；成功方案每次访问覆盖率都是 100%，不再出现 98.5%/3.2% 这种单星单次值。

## [2.1.6] - 2026-11-16

### Changed

- 推荐计划不再显示平均覆盖/峰值覆盖两列，改为「对目标区域覆盖率」（该次访问覆盖网格数 ÷ 全部网格数）；整体达标看所有访问的并集。

## [2.1.5] - 2026-11-16

### Changed

- 报告排版整体放大：正文 17px、表格 16.5px、辅助文字 ≥13.5px；KPI 数值 32px、标题 42px，行距与分区留白同步放大。
- 「覆盖与回放」更名为「访问覆盖」；推荐计划列名改为「单次平均覆盖 / 单次峰值覆盖」，并说明单次峰值覆盖不是重访达标率。

## [2.1.4] - 2026-11-16

### Changed

- 报告首屏不再显示「全目录上限」和「评估窗口」两个 KPI；未达标标题改为「最好方案覆盖 X%」。

## [2.1.3] - 2026-11-16

### Changed

- 报告有访问列表时不再显示总覆盖大图，只保留每次访问的小图，避免重复占用首屏。

## [2.1.2] - 2026-11-16

### Added

- 报告「覆盖与回放」为每次访问生成一张小地图，按卫星颜色标出该次覆盖的网格；访问明细表收进折叠区。

## [2.1.1] - 2026-11-16

### Changed

- 目录裁剪为 **203 颗 / 203 可规划**：删除 8 颗 >10m 光学（FY-3D/E/F/H、HY-1C/D、HY-3A、Luojia-1）与 4 颗高光谱（GF-5 01/02、ZY-1 02D、Zhuhai-1 OHS-02），使目录与可规划数一致。
- 报告「覆盖与回放」改为**访问列表**：共 N 次访问，每次列出时间、卫星、覆盖格数、时长；旧报告保留时间轴回放。
- `/satellites` 上限 200 → 500。

## [2.1.0] - 2026-11-16

### Added

- 目录从 65 颗扩到 **215 颗**（211 光学 + 4 高光谱，203 颗 ≤10m 光学可规划）：37 颗国产光学（吉林一号 03–09 / GF-3A / Kuanfu 01B / Kuanfu 02B 2–6、天绘、资源、环境、高分 11/14）+ 3 颗 Sentinel-2（10m/290km）+ 110 颗 PlanetScope Flock（3m/24km）。
- `scripts/expand_catalog.py`：可重复执行的扩星脚本，按型号写入 `confidence` 与 `source_url`；`scripts/import_active_tle.py`：CelesTrak 403/不可达时从 active JSON 离线导入 TLE。

### Changed

- 删除 12 颗不参与成图规划的星（FY-3D/E/F/H、HY-1C/D、HY-3A、Luojia-1 等 8 颗 >10m 光学 + 4 颗高光谱），目录与可规划数统一为 **203 颗**。
- revisit 默认 T 改为 **48h**，可选范围收窄为 **48 / 72h**（下限 48）；W 相应为 144h / 168h（72h 封顶）。
- 杭州实测（固定窗口、cloud off）：T=24h 从 9.662% 提到 **76.081%**（仍 fail）；T=48h 达到 **100%**（5 颗星，451s）。
- `docs/api.md`、`README.md` 的目录与可规划数量同步为 215 / 203。

## [2.0.0] - 2026-11-16

### Changed

- 成图规划 API 收敛为单场景 `revisit`：`POST /plans` 只接受 `operation="revisit"`、`revisit_hours`（24/48/72）、AOI、分辨率与云量开关；服务端固定 `W=min(3T,168h)`、面积目标 100%、`auto_expand=false`、`allow_area_fallback=false`。
- `GET /plans/{id}` 新增 `progress={stage,label,current,total,pct,elapsed_s,updated_at}`；机会阶段逐星计数，选星阶段 1/2、2/2；`job.progress` 在进程内更新，重启丢任务。
- 选星贪心新增 60s 墙钟上限（`greedy_time_limit_s`），到点返回最佳努力并标 `time_limited`；不可行时额外计算 `summary_cards.ceiling_area_pct`（全目录上限）并给结构化 `suggestion`。
- 报告：`revisit` 走单场景标签；KPI 改为最少卫星 / 达标面积（≤T）/ 全目录上限 / 评估窗口；地图与回放轴铺满主区，正文 15px；未达标时标题写“未达标，全目录上限 X%”，不再展示薄弱区。
- AOI 只允许市/区县/自定义 ≤20,000 km²；省级 AOI 返回 `aoi_too_large`；`sensor_types` 只接受 optical，`max_resolution_m` 上限 10。

### Known

- 目录扩容与杭州 72h / 24h / 100% 闸门未完成；当前 ≤10m 光学 53 颗实测全目录上限 9.7%，结果按“未达标 + 放宽分辨率建议”展示。

## [1.9.0] - 2026-11-13

### Changed

- 成图规划的指向只保留**星下点**：`pointing` 仅接受 `"nadir"`，传 `"targeted"` 直接 422。目标指向等于让每颗星都把视轴锁在 AOI 面积加权形心上，没有星座做得到，且会把覆盖率系统性放大（杭州 72 h 同一组参数：目标指向 96.6%、星下点 28.9%）。
- 沿轨视场不再固定 60° 扇形：按检测步长换算成「推扫糊」半长（`0.55 × 7.5 km/s × dt`，10 s → 41.2 km），覆盖靠卫星运动累积。旧口径下一次过境能扫出上千公里的扇形，17 km 幅宽的星也能"盖住"65% 的城市。

## [1.8.2] - 2026-11-13

### Fixed

- task5（给定星数最小化 ART）的报告不再写「达标面积 0.0%」：首屏 KPI 改为「面积加权 ART 20.6 h」，去掉时间覆盖率；薄弱区表保留「时间覆盖率 + ART」两列。task5 本来就没有面积目标，`qualified_area_pct` 为 `null` 被当成 0.0% 显示，和 task2 之前那个问题同源。

## [1.8.1] - 2026-11-13

### Fixed

- task2（最少星达到重访）报告的「达标面积」旁边补上重访目标：`达标面积（最长重访 ≤ 48 h · 面积 90%）`。之前只写「达标面积（目标 90%）」，24 分钟的目标让 42 颗星也只得到 0.0%，看起来像选星坏了。
- 达标面积 0.0% 时报告追加一条口径说明：单格最长重访间隔含夜间与窗口首尾空档，光学单格下限约 12–19 h，分钟级目标必然为 0；要么改小时级目标、要么换全天候载荷，不要调低面积目标。

## [1.8.0] - 2026-11-12

### Added

- 新增 `GET /api/v1/plans/history`：按任务类型列出历史报告（`?operation=task1&limit=200`），只读 `meta.json`，返回 `runs / total / by_task`，按生成时间倒序；供 SIRIAgent 抽屉的「历史结果」使用。
- `write_report` 额外写 `meta.json`（任务、区域、窗口、星数、KPI、生成时间），并支持自定义范围（`aoi_kind=custom`）。

### Changed

- 报告目录改按任务分层：`reports/imaging-plan/<task>/<run_id>/{plan.json,report.html,meta.json}`，根上 `latest` 软链指向 `<task>/<run_id>`；`GET /plans/{job_id}/report` 改为扫 `<task>/` 找 run，旧 slug 自动归一成 `task1`..`task5`。
- 报告标题与「任务」一栏同时认短 slug（`task1`..`task5`）与旧长 slug，都会显示中文任务名。
- 「覆盖与回放」的回放时钟只显示时间，去掉累计覆盖百分比（`#pct` 与 `cum[]` 一并删除）；推荐计划表的平均/最大覆盖、KPI 条与口径注释保持原样。
- 报告内的「购买本方案」在加载时问一次 SIRIAgent 的购买记录：已买过就显示「已购买」并链到对应购买单，避免同一份报告重复下单。

## [1.7.1] - 2026-11-12

### Fixed

- 单颗卫星 SGP4 传播失败（错误码 6 = 轨道已衰减，如 NORAD 53445 Jilin-1 GF-03D09）不再让整份 imaging-plan 以 `execution_error` 失败：复杂传感器路径按时刻 `valid` 掩码把传播失败时段判为不可覆盖；整颗星全部时刻失败时跳过该星并在 `assumptions` 写明「已从机会计算中跳过」。长窗口（7 天）规划不再被一颗衰减星拖垮。

## [1.7.0] - 2026-11-12

### Added

- 遥感解译新增**图像处理**三算子：灰度图 / Canny 边缘（soft 30/90、normal 50/150、sharp 80/200）/ 降噪（light 高斯 3×3、medium 中值 5×5、strong NL-Means），REST `POST /api/v1/interpret/process-image` 与 MCP 工具 `process_image`；返回结果图路径、算子/档位、尺寸、耗时与 `accuracy_note`。
- 结果落 `reports/interpret/<run_id>/`，文件名 `<原文件名>_<算子>[_<档位>].png`（对齐 SIRIGeo）。

## [1.6.0] - 2026-11-12

### Added

- 遥感解译新增**语义分割**：SparseMask + OpenEarthMap 8 类 ONNX（MIT 代码 / CC BY-NC-SA 权重，限所内），REST `POST /api/v1/interpret/semantic-segmentation` 与 MCP 工具 `segment_semantics`；返回 8 类专题图、半透明叠加图、各类像素与占比、`accuracy_note`。
- 新增依赖 `onnxruntime>=1.18`（CPU）。
- 权重按需拉取：`scripts/fetch_models.py sparsemask`（hf-mirror + SHA256 校验），类别表 `sparsemask_config.json` 入库。

### Changed

- `warmup_safe` 在权重存在时预热语义分割会话。

## [1.5.0] - 2026-11-12

### Added

- 遥感解译新增**目标检测**：YOLOX-S + COCO 80 类官方预训练（Apache-2.0），REST `POST /api/v1/interpret/object-detection` 与 MCP 工具 `detect_objects`；返回标注图、目标数/类别数/置信度统计、检测框列表与 `accuracy_note`。
- 解译路径根从 `workspace/` 扩到 `workspace/` + `demo/`；`/interpret/images` 与 `list_workspace_images` 增加 `kind=demo` 示例图。
- 权重按需拉取：`scripts/fetch_models.py yolox`（ghproxy 镜像 + SHA256 校验），权重不入库。

### Changed

- `warmup_safe` 在权重存在时预热目标检测模型。

## [1.4.2] - 2026-11-11

### Fixed

- 云量过滤不再用一个 AOI 质心点代表整个区域：按 AOI 内最多 4×4 个网格代表点取 Open-Meteo 云量，逐网格剔除 >70% 的访问。修复杭州这类跨 1° 以上区域“西部山区阴雨把东部晴空窗口一起判死”的问题；此前 task1 在 72h→168h 扩窗后出现选中 0 颗、达标面积 0.0%。

## [1.4.1] - 2026-11-10

### Fixed

- task1 自动扩窗不再停在 72h：按「请求窗口 → 72h → 168h」阶梯求解（最多 3 次，最大 7 天）。修复请求 72h 时 `auto_expand` 完全不生效、3 天不达标就判不可行的问题；168h 结果 1 颗 FENGYUN 3D 即可覆盖自定义范围 100%。

## [1.4.0] - 2026-11-10

### Changed

- task4 默认按“给定 N 颗”补满预算（`exact_budget=True`），不再只返回满足 90% 面积目标的最少星数；新增固定 N 的面积分位 MRT 贪心，结果是启发式。
- task4 报告改为自己的 KPI：标题与首屏显示「N% 面积分位 MRT」，并显示「星数预算 / 实际」；不再把达标面积/时间覆盖率当 task4 标题，也不展示时间覆盖率。
- task4 薄弱区只显示位置、面积与 MRT；报告口径说明“覆盖与回放是至少覆盖一次的联合面积，不是 MRT KPI”。

## [1.3.1] - 2026-11-10

### Changed

- 报告“推荐计划”给同一颗星的多段可见窗口加「第 i/n 段」标记，并说明中间空档不是重复选星。
- 报告“薄弱区”不再显示 `330100:-29:-2:0` 这类内部网格 ID，改为“杭州西南 + 经纬度”，并说明是近似方位。

## [1.3.0] - 2026-11-10

### Changed

- 覆盖引擎接入成像门限：非 SAR 最小仰角 ≥10°；光学/高光谱另要求目标地面太阳高度 ≥10°（`RS_OPTICAL_SUN_MIN_DEG`，默认 10）；SAR 不看太阳。夜间/低仰角过境不再计入覆盖，五个选星任务共用。
- task3 在太阳门限下重跑预算敏感性：n=2（ZIYUAN 3-03 + BEIJING-3B）已覆盖 100%；n=3 第三颗改为白天过境的 ZY-1 02E（90 km 幅宽，10:47，二次覆盖），不再选夜航 HJ-2B。

## [1.2.0] - 2026-11-10

### Changed

- task3 从“单格时间覆盖率 ≥ 目标的最大达标面积”改为“给定星数在时间窗内最大化覆盖面积”：不再要求 `temporal_coverage_target_pct`，内部固定 0.001% 的至少覆盖一次阈值，`summary_cards.covered_area_pct` 即覆盖面积，`targets.temporal_coverage_pct`/`area_pct` 为 `null`。
- task3 报告与结果卡改称“覆盖面积”，不再展示时间覆盖率、面积加权 MRT；薄弱区只保留网格与面积。
- 报告回放按“覆盖该网格总时长最多的卫星”着色，修复只显示最先覆盖卫星颜色、其余选中卫星颜色不出现的问题；回放终值与顶部覆盖面积一致。

## [1.1.2] - 2026-11-09

### Changed

- task3 达标面积 0.0% 时，报告隐藏时间覆盖率、面积加权 MRT 与薄弱区，改为说明目标单格覆盖率在窗口内不可达；task3 的判定口径不变。

## [1.1.1] - 2026-11-09

### Changed

- 机会窗口按“质心膨胀视场”做逐星时步预筛，只对可能命中的时步计算网格。task1（杭州 72h / 5km / 10s）机会窗口 150.4s → 2.9s，端到端 185s → 39s；摘要、选星与过境表逐字段一致。
- 新增 `RS_OPPORTUNITY_PRESCREEN=0` 回退开关。

### Fixed

- 机会缓存 key 不再包含每次求解都变的临时目录，同参数二次求解可命中缓存（机会窗口 0s，端到端约 36s）。

## [1.1.0] - 2026-11-09

### Added

- 成图报告在“推荐计划”末尾增加「购买本方案」按钮，链接到 SIRIAgent 的 `/purchase/<run_id>`；`render_report` 新增可选 `run_id` 参数，旧调用不受影响。
- 变化检测：vendor FlickCD（双输入 3 通道、256 滑窗、阈值 0.5），权重入库；GPU 优先 / CPU 回退，最大边 2048、55 秒主动超时，结果写 `reports/interpret/<run_id>/`。
- REST `/api/v1/interpret/images`、`/change-detection` 与 MCP `list_workspace_images`、`detect_change`；路径限定在 SIRIAgent 的 `workspace/`。

## [1.0.0] - 2026-11-07

### Added

- Phase 2 完成基线：65 颗卫星目录与 TLE 日同步、过境/覆盖计算、成图规划 5 任务与四节报告、REST / MCP / CLI。
- 发布自动化：合并到 `main` 后按 `VERSION` 自动打 tag，并双推 GitHub / Gitee。

## [0.1.0] - 2026-11-07

### Added

- 初始版本基线：65 颗卫星目录与 TLE 日同步、过境/覆盖计算、成图规划 5 任务、REST / MCP / CLI。
