# 真实端到端测试问题记录、源码探索与全栈演进计划（含模拟前后端闭环）

- 日期：2026-12-28
- 基线版本：`vh 0.2.0.dev0` + `dsh-plugin 0.2.0`（DSH `0.4.0-rc.1`）
- 验证背景：在 DeepSeek Harness（**Virtuoso Engineer** preset）中从零完成 `demo_rc_lpf` 原理图搭建、参数调优、Spectre AC 仿真与 Live Stage 展示后的实测复盘。

---

## 1. 实测暴露问题完整记录

### 1.1 三大核心体验问题

1. **Virtuoso 在 Live Stage 中未全屏**：VNC 画布内出现 fluxbox 底部任务栏、小尺寸 Virtuoso 子窗和大量桌面空边，未随容器自适应铺满。
2. **`vh snap` 绘图质量与可读性不足**：`vh snap wave` 当前仅输出线性频率 + 线性幅值的简陋 Pillow 折线图（无 Bode dB/相位双图、无对数 X 轴、无游标/指标标注、无前后仿真叠加对比），`vh snap layout` 也缺少自动 ROI、半透明图层样式与原生 DRC 报告联动。
3. **模拟后端尚未形成闭环**：当前闭环集中在模拟前端（原理图 + 前仿），版图仍停留在只读 `snap layout` 和手动 `Take Over`，尚未打通结构化版图编辑、DRC/LVS/PEX 异步任务与前/后仿对比。

### 1.2 实测过程 12 项问题清单（按发生顺序）

| # | 问题 | 原因与表现 | 当次处理结果 |
|---|---|---|---|
| 1 | 本机 `vh connect` 写入失败 | 沙箱不允许改写工作区外的 `~/.local/state/vh` 临时文件，报 `E_CONN: Operation not permitted` | 已有 `default` profile 可正常握手，随后重新绑定成功 |
| 2 | GUI 首次启动失败：VNC Socket 路径过长 | daemon 状态目录嵌套过深，`Xtigervnc` 报 `vncExtInit: socket path is too long (File name too long)` | 改为运行在短状态目录下（`~/.vh7state/vh/.../vnc.sock`） |
| 3 | 短路径 alias 引入二次故障 | 最初用符号链接缩短路径，`vh` 的 `unlock()` 将解析后的路径与链接路径比较，误报 `E_LOCK: Select a directory inside project`，并掩盖原始启动错误、导致 daemon 退出及显示进程残留 | 改为真实短目录并迁移状态；手动清理遗留的 `Xtigervnc`/`fluxbox` 进程 |
| 4 | 原 daemon 找不到 Virtuoso | `PATH` 中只有 Spectre，没有 IC618 可执行入口 | 新建项目专用 `vh-virtuoso` 启动器，用 `bwrap` 挂载现有只读 `IC618-compat` 运行时 |
| 5 | Virtuoso 启动后 RAMIC Bridge 失败 | 兼容命名空间缺少 coreutils 的 `libstdbuf.so`，日志报 `stdbuf: failed to find 'libstdbuf.so'`，导致 `vh eval` 超时 | 补上 `/usr/libexec` 和 Python 所在的 `/cache` 只读绑定 |
| 6 | 项目没有“现有可写 OA 库” | 远端项目只有 netlist 和 Cadence 默认只读库，没有 `cds.lib`、没有用户 OA cell | 在项目内初始化 `VH_DEMO`、`analogLib` 映射和空白基线后再 fork Scratch |
| 7 | `vh edit` 曾报 `E_LOCK: Close ... first` | 通过 `vh eval` 创建实例时以 append 模式打开了 Scratch view，未及时 `dbClose`，`vh` 判定视图仍被占用 | 关闭已保存的 Scratch view 后重试成功 |
| 8 | `vh daemon focus` 未真正弹出预览窗 | `vhFocusView` 调用 `deOpenCellView` 时第 4 个参数传了 `nil`，且使用了 IC618 不存在的 `hiIsWindow`；虽记录了 focus 状态，实际没有窗口 | 改用 `vh eval` 调用 `geOpen(... "r")` 打开、置顶并缩放只读预览 |
| 9 | `vh api search` 不可用 | 报 `Set CADENCE_DOC_ROOT or CDSHOME to search local documentation` | 改用已安装的 Bridge 源码、SKILL 实验和 OA 回读确定 API |
| 10 | `R0` 数值未显示在符号旁 | `r=1K` 恰好等于 `analogLib` 默认值，CDF 不保留显式属性，画布只显示 `R0`；`C0` 非默认值显示 `c=15.9p` | 属显示层现象；CDF 回读和导出网表均确认 `R0=1K` |
| 11 | `vh snap wave` 图不够像 Bode 图 | 输出线性幅值—线性频率，100 kHz–1 GHz 拐点挤在左侧，且不支持 dB / log 选项 | -3 dB 频率和滚降改用 PSF 复数数据插值计算 |
| 12 | `vh ws diff` 信息噪声大且只比较参数 | 新实例带入大量空默认 CDF 字段（56 行）；diff 不展示导线/引脚拓扑 | 用 CDF 回读、`vh inspect cell --geo`、网表和 Spectre 结果补足证明 |

---

## 2. 源码深度探索与根因定位

逐一核查 `src/virtuoso_harness/`、`dsh-plugin/` 与仓库内已自带的 `site-packages/virtuoso_bridge/`，核心根因如下：

### 2.1 GUI 显示、全屏与聚焦链路

1. **Virtuoso 未全屏（三层未打通）**
   - [display.py](../src/virtuoso_harness/core/display.py#L216-L220)：裸启动 `[wm_bin]`（`fluxbox`），未提供私有 `init` / `apps` 配置，导致底部任务栏占高、新开窗口默认小框且不随 RandR 分辨率自动最大化。
   - [inspect_helpers.il](../src/virtuoso_harness/driver/skill/inspect_helpers.il#L345-L374)：打开窗口后未做最大化 / 铺满根屏尺寸，仅做 `hiZoomAbsoluteScale(win 0.9)`。
   - [index.jsx](../dsh-plugin/client-src/index.jsx#L622-L626)：noVNC 开启了 `resizeSession = true`，但缺少窗口自适应铺满协同和浏览器级全屏/一键 Fit 控件。
2. **`vhFocusView` 假成功（#8）**
   - [inspect_helpers.il](../src/virtuoso_harness/driver/skill/inspect_helpers.il#L356-L361) 使用了 IC6.1.8 不存在的 `hiIsWindow(win)`（正确谓词为 `windowp(win)` / `member(win hiGetWindowList())`），并传 `nil` 给 `deOpenCellView` 第 4 参数 `viewType`；两处均被 `errset(... nil)` 静默吞掉。
   - [daemon.py](../src/virtuoso_harness/core/daemon.py#L288-L295) 未校验 `vhFocusView` 返回值，照常写入 `self.focus` 并上报成功。
3. **VNC Socket 路径超长 + `unlock()` 符号链接 bug + 进程残留（#2, #3）**
   - [display.py](../src/virtuoso_harness/core/display.py#L72) 与 [daemon.py](../src/virtuoso_harness/core/daemon.py#L137) 将 `vnc.sock` 放在 `$XDG_STATE_HOME/vh/servers/vh-<16hex>/session-<8char>/vnc.sock`，极易超过 Linux `AF_UNIX` 107 字节上限；而 [protocol.py](../src/virtuoso_harness/core/protocol.py#L37-L42) 的 `default_socket()` 已使用短目录 `runtime_dir`（`/tmp/vh-<uid>`）。
   - [daemon.py](../src/virtuoso_harness/core/daemon.py#L50-L51) `unlock(root)` 只对 `target` 调用 `.resolve()`，未对 `root` 调用 `.resolve()`，遇到符号链接目录必抛 `E_LOCK`。
   - [daemon.py](../src/virtuoso_harness/core/daemon.py#L207-L218) `stop_session()` 在 `self.display.stop()` 之前执行 `unlock(run)`，异常直接中止清理流程，既覆盖了原始启动错误，又泄露了 `Xtigervnc`/`fluxbox` 进程与 `vh-virtuoso.lock` 槽位。

### 2.2 波形与版图可视化链路（#11 + 画质）

1. **AC 相位信息被提前丢弃**：[psf_query.py](../src/virtuoso_harness/oob/psf_query.py#L254-L262) 在传给 `wave_snap.render()` 前就用 `_magnitudes()` 把复数拍扁为线性 `abs(v)`，导致 `wave_snap` 根本无法画 Bode 图（dB20 + Phase°）。
2. **`wave_snap.py` 渲染简陋**：[wave_snap.py](../src/virtuoso_harness/oob/wave_snap.py#L91-L182) 强制线性横轴、硬编码 2× Pillow 折线、无次网格/对数刻度、无工程单位格式化（`100k / 10M / 1G`）、无多曲线同图叠加（overlay）、无 `-3 dB` / `UGBW` / `PM` 标注，且 Live Stage 只能看静态图，无法 hover 读数或测 ΔX/ΔY。
3. **`layout_snap.py` 后端可用性不足**：[layout_snap.py](../src/virtuoso_harness/oob/layout_snap.py#L100-L175) 强制要求手动传 `--roi`、无半透明/斜线区分重叠金属层、无引脚与器件标注、DRC 框只能手动传坐标字符串，不能直接读 DRC 报告文件。

### 2.3 环境、沙箱与 OA 工程链路（#1, #4, #5, #6, #7, #9, #10, #12）

1. **沙箱写 `~/.local/state/vh` 失败（#1）**：[session.py](../src/virtuoso_harness/transport/session.py#L25) 仅写 `XDG_STATE_HOME`，DSH Agent shell 沙箱拦截工作区外写入；而 DSH Host 侧 [vh-client.js](../dsh-plugin/vh-client.js) 并不受 Agent 沙箱限制，且 `virtuoso_bind_session` 尚未支持直接完成 connect + profile 落盘。
2. **环境预检缺失（#4, #5, #9）**：缺少统一 `doctor` 诊断（一次查清 `virtuoso`/`spectre`/`strmout`/`Xtigervnc`/`fluxbox`/`stdbuf`/`libstdbuf.so`/`CDSHOME`/`cds.lib`），且 [skill_api.py](../src/virtuoso_harness/driver/skill_api.py#L27-L40) 未自动从已启动 Virtuoso 或 `virtuoso_bridge` 回退解析文档/API 签名。
3. **空白项目初始化 & `eval` 后遗留锁（#6, #7）**：[inspect_helpers.il](../src/virtuoso_harness/driver/skill/inspect_helpers.il#L122-L160) 的 `vhFork` 要求源库必须已有 `.oa` cellview；`vhAssertClosed` 对 `agent` 模式下已保存（未修改）但未 `dbClose` 的视图直接报 `E_LOCK`。
4. **`ws diff` 噪声与缺拓扑（#12）**：[oa_edit.py](../src/virtuoso_harness/driver/oa_edit.py#L38-L62) 与 `vhReadParams` 全量对比每个实例所有 CDF 参数（含空字符串和默认值），且完全没有实例增删、网络连线、端口和版图汇总对比。

### 2.4 现有仓库已具备的模拟后端“资产”

探索发现 [site-packages/virtuoso_bridge/virtuoso/](../site-packages/virtuoso_bridge/virtuoso/) 中**已有可直接复用的成熟模块**，后端不必从零造轮子：
- **Layout 读写与编辑原语**（`virtuoso/layout/ops.py`、`editor.py`、`reader.py`、`groups.py`、`bbox.py`）：已具备 `layout_create_param_inst`、`layout_create_simple_mosaic`、`layout_create_rect`、`layout_create_path`、`layout_create_via_by_name`、`layout_create_polygon`、`layout_create_label`、`layout_read_summary`、`layout_read_geometry`、`layout_highlight_net`、`layout_show_only_layers`、`layout_clear_routing`。
- **Schematic 建图与筛选**（`virtuoso/schematic/ops.py`、`cdf_param_filters.yaml`、`netlist.py`）：已有建器件/连线/Pin 原语及高信噪比 CDF 参数过滤表。
- **Symbol / Maestro**（`virtuoso/symbol/`、`virtuoso/maestro/`）：已有 Symbol 自动生成和 ADE Maestro/Corner/MC 接口，后续可直接接入。

---

## 3. 分阶段演进计划（覆盖前后端闭环）

严格保持 `vh` **7 组 CLI 命令不膨胀**、**Scratch 安全边界留在服务端**、**插件通用无站点硬编码**、**Agent 绝不直接模拟鼠键点 GUI**。

### Phase 1 — 稳定性止血 & Virtuoso 真全屏（P0，优先落地）

目标：彻底消灭实测中所有阻塞/假成功/残留问题，让 Live Stage 里的 Virtuoso 画面干净铺满。

| 任务 | 改动位置 | 具体实现与验收标准 |
|---|---|---|
| **1.1 修复 `vhFocusView` 与 `vhEnterHuman`** | `inspect_helpers.il`, `daemon.py` | 将全部 `hiIsWindow` 替换为 `windowp(w) && member(w hiGetWindowList())`；用 `geOpen(?lib ... ?cell ... ?view ... ?mode ...)` 替代非法 4 参 `nil` 的 `deOpenCellView`；`daemon._focus_view` 必须校验返回非 `nil`，失败在 `strict=True` 时报错而非假成功。 |
| **1.2 Virtuoso 全屏铺满 Live Stage** | `display.py`, `inspect_helpers.il`, `client-src/index.jsx`, `styles.css` | ① `display.py` 生成私有 `fluxbox` 配置（关闭 toolbar/slit，`apps` 规则令 Virtuoso Schematic/Layout 编辑器窗口默认 `[Maximized] {yes}`、`[Deco] {NONE}`，CIW 置于底层/最小化）；② `vhFocusView` 适配 `schematic`/`layout` 分别调用 fit zoom + resize 铺满根屏；③ Live Stage 增加 **Fit / 浏览器全屏 / 重新聚焦** 按钮。 |
| **1.3 修复 VNC Socket 超长、`unlock()` 符号链接与清理泄露** | `display.py`, `daemon.py`, `server.py` | ① `vnc.sock` 迁至短路径 `runtime_dir`（如 `/tmp/vh-<uid>/vnc-<project_hash>.sock`，并前置断言 `< 100` 字节）；② `unlock(root)` 双方 `.resolve()`；③ `stop_session()` 用独立 `try/finally` 确保 `display.stop()`、`slot.close()` 永远执行且 `unlock` 失败绝不覆盖原始异常。 |
| **1.4 修复沙箱内 `vh connect` 与 `virtuoso_bind_session`** | `dsh-plugin/tools.js`, `dsh-plugin/vh-client.js`, `transport/session.py` | `virtuoso_bind_session` 支持直接传 `host` + `work_dir` 由 Host 侧（沙箱外）完成 `vh connect` 与 profile 落盘；`session.py` 支持 `VH_STATE_DIR` 覆盖，并给出清晰沙箱权限提示。 |
| **1.5 修复 `vh eval` 后未关已保存视图误报 `E_LOCK`** | `inspect_helpers.il` | 在 `control_mode == "agent"` 且 `!dbIsCellViewModified(cv)` 时，`vhAssertClosed` 自动关闭（或降级关闭）未修改的遗留打开句柄；若确有未保存修改仍严格报 `E_LOCK` 并附带 `mode/modified` 诊断。 |

---

### Phase 2 — 专业级波形/Bode 图 & Live Stage 交互示波器（P0/P1）

目标：彻底解决“曲线图太丑、不像 Bode 图”的问题，同时提供**高颜值静态 PNG（用于对话/报告）**与**Live Stage 交互波形查看器**。

| 任务 | 改动位置 | 具体实现与验收标准 |
|---|---|---|
| **2.1 保留 AC 复数并支持原生 Bode 绘图** | `psf_query.py`, `wave_snap.py`, `cli/commands/runtime.py` | `snap.wave` 新增参数：`--mode auto\|bode\|mag\|phase\|linear`（AC 默认 `bode`：对数频率轴 + 上图幅值 dB20 + 下图展开相位 Phase°）、`--xlog`/`--xlin`、`--db`、`--overlay`（多信号或多 run 同图叠加，方便前/后仿或迭代前后对比）、`--markers`（自动标注 `-3 dB`、`0 dB / UGBW`、`Phase Margin` 或自定义水平/垂直参考线）。 |
| **2.2 静态 PNG 视觉重构** | `wave_snap.py` | 采用现代 EDA/实验室深色主题与高对比色板、3× 超采样抗锯齿曲线、主/次对数网格、工程单位刻度（`100 kHz / 10 MHz / 1 GHz`、`mV`、`μA`）、清晰顶部指标胶囊（DC Gain / `-3 dB` / UGBW / PM / Vpp / RMS）与规范图例卡片；自动适配单图/双联图纵横比。 |
| **2.3 Live Stage 原生交互波形视图** | `daemon.py`, `dsh-plugin/vh-client.js`, `dsh-plugin/client-src/` | 新增轻量波形数据端点（沿用 `envelope` 下采样 JSON，单帧 < 80 KB）；在 Live Stage 内提供交互式 Canvas/SVG 曲线视图：鼠标悬停十字游标实时读出 `(f, dB, deg)` 或 `(t, V)`、拖拽框选局部放大、双游标 ΔX/ΔY 读数、一键切换 dB/线性/Log X 与勾选叠加历史帧。 |

---

### Phase 3 — 工程可用性、可观测性与诊断体系（P1）

目标：消除环境搭桥摩擦、消除 diff 噪声、补齐前端建图与 API 检索。

| 任务 | 改动位置 | 具体实现与验收标准 |
|---|---|---|
| **3.1 `vh daemon display doctor` / 启动前自检** | `daemon.py`, `display.py`, `bridge_adapter.py`, `cli/commands/runtime.py` | 在 `daemon` 组内新增只读环境预检：一次检查 `virtuoso`、`spectre`、`strmout`、`Xtigervnc`/`Xvfb`/`x11vnc`、`fluxbox`、`stdbuf`/`libstdbuf.so`、`CDSHOME`/`CADENCE_DOC_ROOT`、`cds.lib` 及 Unix socket 路径长度；`bridge_adapter` 检测 `stdbuf` 异常时快速失败并报根因，不再干等超时。 |
| **3.2 高信噪比结构化 `vh ws diff`** | `inspect_helpers.il`, `oa_edit.py` | ① 过滤新增实例上的空值与默认 CDF 参数（保留 `--all` 展开全量），参考 `cdf_param_filters.yaml` 优先输出核心电学参数；② 增加 **拓扑 Diff**（新增/删除实例、master 变化、net/terminal 连接差异、pin 增删）；③ 对 `layout` 视图增加图层数量/via/bbox 汇总 Diff。 |
| **3.3 空白项目初始化 & `vh api search` 回退** | `sandbox.py`, `inspect_helpers.il`, `skill_api.py` | ① 支持空白库/新项目受控创建工作库（如 `ws fork --create-lib <name> --tech <tech>`，不改只读参考库）；② `api.search` 缺失 `CDSHOME` 时自动从运行中 Virtuoso 的 `cds_root` 探测文档路径，并回退索引 `virtuoso_bridge` 内置 SKILL API 清单；③ 在 `virtuoso-workflow` Skill 说明 `analogLib` 默认值隐藏规则（#10）。 |
| **3.4 前端结构化建图（复用 `virtuoso_bridge.schematic.ops`）** | `oa_edit.py`, `sandbox.py`, `inspect_helpers.il` | 扩展 `vh edit patch` 支持原理图结构操作（`add_inst` / `add_pin` / `add_wire` / `delete_inst` + 自动 `schCheck`），让 AI 搭简单电路无需手写脆弱的原始 SKILL `vh eval`。 |

---

### Phase 4 — 模拟后端全闭环（Layout + DRC / LVS / PEX + 后仿对比）（P1/P2）

目标：把**版图编辑、高清可视化、物理验证（DRC/LVS）、寄生提取（PEX）与前后仿对比**纳入与前端一致的“AI 代码驱动 + Live Stage 实时出画 + 随时人工接管”闭环。

| 模块 | 能力设计 | 复用基座与安全约束 |
|---|---|---|
| **4.1 版图检查与高清渲染升级** | ① `vh inspect cell <lib> <cell> layout --geo` 返回图层 LPP 统计、Pcell 参数、pin/label 位置、via 计数、PR boundary 与总 bbox；② `vh snap layout` 支持**自动 ROI**（整 cell / 指定 inst / 指定 net / DRC marker 周围自动加边距）、半透明与斜线填充、比例尺、pin 标注，并支持直接传入 DRC 报告文件（Calibre RVE / PVS / KLayout `.lyrdb`）自动标红违规点。 | 复用 `virtuoso_bridge.virtuoso.layout.reader` + `oob/layout_snap.py` + `oob/streamout.py`；保持只读隔离。 |
| **4.2 Scratch 内结构化版图编辑** | 在现有 `vh edit patch` 下扩展 `layout` 原子批量操作：实例化 Pcell/阵列（`place_inst` / `place_mosaic`，支持共质心/交叉指型摆放）、创建金属矩形/走线/Via/Pin/Label（`rect` / `path` / `via` / `pin` / `label`）、按层清理走线（`clear_routing`）；每次保存自动触发 Live Stage `vhFocusView` 刷新并支持 `ws diff` / `rollback`。 | 复用 `virtuoso_bridge.virtuoso.layout.ops`；强约束仅作用于 Scratch，受 `agent`/`human` 模式锁保护；复杂手工绕线可一键 `Take Over` 由人完成再 `Hand Back`。 |
| **4.3 异步物理验证与提取（DRC / LVS / PEX）** | 扩展现有 `sim` 异步任务引擎（`JobQueue` + DSH `virtuoso-sims` 活动条 + M5 完成自动 `agent.followup()` 唤醒），通过可插拔站点命令适配器（环境变量/项目配置指定 Calibre / PVS / Assura / Quantus / KLayout，插件零硬编码）：<br>• **DRC**：异步运行 → 输出按规则聚合的违规摘要 + Top-N 坐标 bbox → 一键喂给 `vh snap layout` 在 Live Stage 高亮出图；<br>• **LVS**：异步运行 → 输出高信噪比对比摘要（器件/网络/参数/悬空端口失配清单）；<br>• **PEX**：提取生成 `.pex.netlist` / `.dspf` / Extracted View，直接交给 `vh sim run` 跑后仿。 | 保持 7 组 CLI 边界（例如 `vh sim run --engine spectre\|ocean\|drc\|lvs\|pex` 或统一验证子命令）；避免把数十万行原始验证日志塞入模型上下文。 |
| **4.4 前后仿联动与全流程 Skill** | ① `vh snap wave --overlay` 与 Live Stage 交互波形支持将 **前仿 vs 后仿（Pre-layout vs Post-layout）** 曲线同图叠加并自动给出关键指标退化（ΔGain / ΔBW / ΔPM）；② 更新 `virtuoso-workflow` 与新增 `references/layout-and-verify.md`，规范“前端收敛 → 版图骨架与匹配 → 关键路径布线 / 人工接管精调 → DRC/LVS 清零 → PEX 后仿验收 → `ws diff` 审计 → 审批 commit”闭环。 | 与现有 DSH Session Panel 活动、审批卡、Live Stage 时间轴完全复用，不另建传统多标签 EDA 工作台。 |

---

## 4. 建议推进节奏与里程碑

1. **里程碑 A（已完成代码实现与本机验证；待同步远端 + DSH 重载后实机验收）**：已完成 **Phase 1（全屏 Virtuoso + 修复全部 5 个 P0 稳定性/聚焦/沙箱 bug）** + **Phase 2.1~2.2（专业 Bode 图 & 高颜值 `vh snap wave`）**。
2. **里程碑 B（已完成代码实现与本机验证；待同步远端 + DSH 重载后实机验收）**：已完成 **Phase 2.3（Live Stage 交互波形游标/缩放/模式切换）** + **Phase 3（`vh daemon doctor` 预检、干净拓扑+版图 `vh ws diff`、`ws fork --create-lib` 空白库初始化、`api search` 自动回退、结构化原理图 `edit patch`）**。
3. **里程碑 C（已完成代码实现与本机验证；待同步远端 + DSH 重载后实机验收）**：已完成 **Phase 4（Layout `inspect`/结构化 `edit patch`/Auto-ROI+Hatch+DRC 报告 `snap layout` → 可插拔异步 `sim run --engine drc|lvs|pex` + 结果解析与 M5 唤醒 → 前/后仿 `--compare` Overlay 对比与后端 Skill）**。
