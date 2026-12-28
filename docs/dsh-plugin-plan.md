# Virtuoso Harness × DeepSeek Harness 插件实施计划

- 状态：草案，待评审
- 编写日期：2026-12-27
- 代码基线：`cb6eb36`
- 目标 DSH：`0.4.0-rc.1`（实现时以初始安装的 Runtime 版本为准，并在 manifest 中锁定兼容范围）
- 交付物：DSH bundle（Host + Client + Skill + Agent preset）与 `vh` Python 运行时扩展
- 部署拓扑：本地 Mac（DSH Host + 插件 + `vh` 客户端）→ SSH → `Huawei-A100`（`vh` daemon + Cadence/Spectre/KLayout + Xvfb/x11vnc）

## 0. 一句话

**把 Harness 里的 Virtuoso 做成一个能持续做设计的 AI 工程师，并配一块实时呈现其工作画面的 AI Live Stage，而不是一个嵌进浏览器的传统 EDA 工作台。**  
对话是主界面；Chip Design 的知识在 Skill 和工具里；AI 通过 `vh` 代码改动电路或运行仿真时，右侧栏的 **Live Stage** 实时呈现画面（真实 Virtuoso 只读直播 + 镜头跟随，或自动推流最新波形/版图/指标帧）；人只在关键点做决定，随时可在同一块画布上一键接管真实 Virtuoso GUI。

## 1. 目标与非目标

### 1.1 目标

- 在 DSH 中安装一个插件，即可发现并使用完整的 `virtuoso-harness` Skill 套件。
- **环境自举由 Agent 负责，插件保持通用。** 通过 Setup Skill 和现有 shell/`vh` 工具完成环境检查与能自动完成的配置；插件不硬编码具体主机、平台或依赖清单。工程师只提供目标、访问和必要批准。
- Agent 通过现有 `vh`/daemon 能力完成检查、修改 Scratch、仿真、PSF 测量、版图/波形切图和提交。
- DSH 用户能用自然语言下达设计目标，Agent 自己维护计划、执行实验、给出结论和证据、在关键点请求决定。
- **AI Live Stage（实时联动舞台）**：AI 在后台写代码/调 `vh` 改 OA 或跑仿真时，右侧栏实时将结果变成画面——修改 OA 时展示真实 Virtuoso 只读直播并自动切图/重绘/聚焦；跑独立 Spectre 或切图时自动推流最新波形、KLayout 高清版图（含 DRC 框）和关键指标，并支持时间轴回看最近帧。
- 人工可以在同一块画布上随时一键从“只读围观”切换到“人工接管”操作真实 GUI Virtuoso；接管及交还都不需要重启 Virtuoso。
- 前端采用 Harness 原生交互：会话、Session panel、右侧栏 Live Stage、action card、审批。**不新建一套以设计数据为中心的固定多标签工作台。**

### 1.2 非目标

- 不让 Agent 看 GUI 截图后再点鼠标；不注册 computer-use provider，不建设 Agent GUI 操作路径。
- 不做浏览器版 Virtuoso：原理图编辑、版图编辑、PDK 对话框仍由 Cadence GUI 承担。
- 不默认做 Overview / Results / Layout / Changes 这样的芯片设计驾驶舱。
- 不先做 MCP，不把七组 CLI 命令逐个包装成工具。
- 不引入 vh 之外的电路语义判断、拓扑识别、硬编码指标或优化策略。
- 不追求人机同时写同一个设计；v1 同一项目同一时间只有一个控制者。
- 不新增 DSH Session 事件类型；不让插件内存成为任务状态的真相来源。

## 2. 已确定的架构决策

| 编号 | 决策 |
|---|---|
| D1 | **AI-first + Live Stage。** 会话是主界面，右侧栏提供单一自适应的 **Live Stage** 跟随 AI 动作实时出画（真实 Virtuoso 围观 / 最新波形 / 版图 / 指标），Session panel 只呈现 Agent 状态、决定和接管入口；领域工作流写在 Skill 中，不建固定芯片设计多标签导航。 |
| D2 | **Agent 只用 `vh` API/SKILL。** 不暴露 GUI 输入工具，也不需要 Agent 看画面。 |
| D3 | **DSH 交互项目只有一个 GUI-backed Virtuoso 会话。** 它启动时就带 GUI（Xvfb/VNC 上）；Agent 模式与人工模式只是这个进程的两个控制态，切换不重启 Virtuoso。独立 Spectre 仿真仍可不启动 Virtuoso。 |
| D4 | **两控制态 + 三观看态（服务端硬隔离）。** 控制权只有 `agent`（仅 `vh` 可写）和 `human`（仅人可写）两态；VNC 画面支持 `off` / `watch`（Agent 模式下只读围观，DSH Host WS 代理层硬丢弃所有鼠标/键盘 RFB 包，前端同时设 `viewOnly`） / `control`（仅人工模式允许鼠键输入）。所有流量仅经 DSH 同源鉴权通道，不暴露裸 VNC 端口，Agent 始终无操作屏幕入口。 |
| D5 | **CLI 仍可默认 headless。** `-nograph` 作为 CLI/批处理优化保留；DSH 交互项目在启动时选择 GUI 启动方式。启动方式在会话生命周期内固定，不承诺把 `-nograph` 进程中途变成 GUI。 |
| D6 | **领域能力放在 Skill 中。** 已有 `SKILL.md` 与 `references/` 是技术事实来源；插件只补齐 Agent 协作约定、模式说明和证据规则。 |
| D7 | **复用 DSH 原生机制。** Skill registry、Agent preset、goal/plan/todo、action card、用户提问、审批、Session panel、右侧栏 tab、后台会话活动；插件不另建任务系统。 |
| D8 | **Session log 是模型所见事实的来源。** vh daemon 是外部系统状态；前端状态由两者派生，插件内存只能作缓存。 |
| D9 | **最小工具面。** 默认通过 DSH shell 调用 `vh`。只有在 Shell 无法提供所需能力时，才增加薄工具（例如返回内联图像、注册后台作业）；不做 per-command 包装。 |
| D10 | **安全边界留在 vh 服务端。** Scratch、CDF 回读、commit 规则、License 槽位和模式互斥不能被插件绕过；DSH 的审批和 UI 只是呈现层。 |
| D11 | **版本对齐。** DSH bundle 声明 `engines.dsh`；插件内 Skill 与所用 `vh` 版本保持一致；本地 `vh` 客户端与 `Huawei-A100` 上的 daemon 使用同一版本升级；Python 运行时和 DSH 插件作为两个明确的交付物发布。 |
| D12 | **远端 EDA，本地 DSH。** v1 中 DSH Host、插件和 `vh` 客户端都在本地 Mac；daemon、Virtuoso、Xvfb、x11vnc 和所有 EDA 工具在 `Huawei-A100`。插件只调用本地 `vh`，远程连接复用 `vh` 的 profile 与 `~/.ssh/config`；VNC 显示通道也经由 `vh` 的 SSH 链路转发，不在插件里另写一套 SSH。 |
| D13 | **环境自举属于 Skill/Agent，不属于插件。** 插件只提供通用接口和界面，不硬编码主机、平台、Python/uv、显示包或站点 Cadence 环境。环境诊断与修复由 Agent 按 Setup Skill 执行；凭据、权限、项目选择和 License 相关决定仍由人负责或批准。当前 Mac → `Huawei-A100` 只是部署配置。 |

## 3. 目标体验

### 3.1 主流程

1. **首次使用**：用户新建会话并选择 `Virtuoso Engineer` preset（名称暂定），给出 SSH 目标/现有 profile 和设计 work-dir。Agent 运行环境诊断，说明缺什么；需要系统权限时请求一次批准，然后自动完成安装、连接和 smoke test。
2. 用户用自然语言给出设计目标和约束。
3. Agent 通过现有 Skill 了解能力，必要时提问；用 DSH 原生 goal/todo/plan 维持任务。
4. Agent 通过 `vh` 做 OA 检查/编辑、仿真或切图；关键结论和证据回到对话，同时右侧栏的 **Live Stage** 自动跟进出画：
   - 编辑 OA（`vh ws fork` / `vh edit` / `vh eval`）时，Live Stage 以只读围观模式（`watch`）直播真实 Virtuoso 画面，自动打开/重绘/聚焦当前 Scratch CellView，并在顶部状态条叠加当前动作摘要；
   - 运行独立 Spectre 仿真或生成 `vh snap` 波形/版图产物时，Live Stage 自动推送最新帧（波形图、KLayout 高清 ROI + DRC 框、关键指标对比），并支持时间轴回看最近几步的变化。
5. 需要授权或选择时，Agent 提出决定：使用 DSH 的提问、action card 或审批。用户看到建议、风险和证据。
6. 如果用户想亲自看/改，直接在 Live Stage 顶部或 Session panel 点 **接管（Take Over）**，同一块画布原地从“只读围观”切换到“人工控制”，直接操作当前 Scratch 对应的 GUI Virtuoso。
7. 点 **交还（Hand Back）** 切回 Agent 后，画布恢复只读围观（或按需关闭流），Agent 先做 `ws diff`/inspect 确认人工改动，再继续。整个过程不重启 Virtuoso。
8. （M5）后台仿真完成后，插件通知并唤醒 Agent；Agent 自己回来分析、汇报和决定下一步。

### 3.2 界面落点

优先使用当前 DSH 已有且合适的界面位置：

- **对话**：不替换 Chat。Agent 文本、工具调用、内联图片和普通结果卡是主要呈现。
- **Session panel**：增加一个 `Virtuoso` section，只显示 vh 相关事实：连接/profile、当前 Scratch、控制模式、模式持有者、后台仿真概要、Live Stage / 人工接管入口、需要人工处理的提示。不重复 DSH 已经提供的 goal/plan。
- **连接状态**：session section 只显示插件能确定的通用状态（vh/daemon 是否可用、当前 profile/target）；详细环境诊断由 Agent 在对话里给出，不把站点依赖清单写进插件。
- **Session island / 活动**：把正在跑的 vh 仿真注册成会话活动，使用 running/attention/done/failed 等状态；不新建独立任务列表。
- **Live Stage 双入口（会话第 3 视图 + 可选右侧栏分屏）**：
  - **会话第 3 视图（`conversation.view: virtuoso-live`）**：与顶部 `对话 | 轨迹` 并列显示为 `Live Stage`，提供全宽实时舞台并直接保留底部对话输入框，适合观看完整原理图/版图、高频切换波形以及人工接管操作；
  - **右侧栏分屏（`Virtuoso Live` tab）**：共享同一 `LiveStageCore`，当用户希望一边滚读长对话记录一边实时围观 Virtuoso 变化时可随时分屏打开。两种形态都遵循单一自适应舞台设计（OA 阶段为真实 Virtuoso `watch` 实时直播 + 状态浮层；仿真/切图阶段为自动推送的波形/KLayout 版图/指标帧 + 时间轴回放 + 原地一键 `Take Over / Hand Back`），不做固定多标签芯片设计工作台。
- **决定与审批**：优先使用 DSH 的 `ask_user_question`、审批和 action card。只有内置形式不够时才注册新的 card kind。
- **不新增全局主面板**；不把芯片设计导航做成固定标签页。

原则：**插件增加的每个像素都应服务于“实时看懂 Agent 正在画什么/算什么、做决定、随时接管”，而不是替代用户手动分析芯片。**

## 4. 系统设计

### 4.1 组件边界

```text
本地 Mac（DSH Host）
  DSH Web Client
    ├─ 原生 Chat / 提问 / 审批 / goal / plan
    ├─ Virtuoso Session panel section 与仿真活动
    └─ 右侧栏 Live Stage：Virtuoso 实时围观/接管 + 自动推流波形/版图/指标时间轴
                │ DSH 同源鉴权通道
  DSH Host plugin
    ├─ Skill / Agent preset / 少量薄工具
    ├─ 只读 vh 数据接口、Live Stage 实时事件流与产物图片路由
    ├─ 浏览器侧 VNC WebSocket 代理（watch 模式硬丢弃输入，control 模式放行）
    └─ vh 作业完成观察与 Agent follow-up
  vh 客户端（本地）
    └─ profile / ~/.ssh/config / 现有 SSH 隧道
                │
                │ SSH：daemon socket 与显示通道
                ▼
Huawei-A100（EDA 主机）
  vh daemon
    ├─ GUI-backed Virtuoso（Xvfb/cdsXvnc + 窗口管理器）
    ├─ Agent/Human 控制态、所有权、弹窗保护切换与 GUI Auto-Follow 预览协同
    ├─ VNC 服务端（cdsXvnc 或 x11vnc，仅本机回环或 Unix Socket）
    ├─ 既有 Scratch / CDF / 录制 / job queue
    └─ 既有 headless CLI 路径（不受 DSH 交互路径影响）
```

### 4.1.1 v1 拓扑约定

- DSH Host、DSH 插件、本地 `vh` 客户端和 Agent 的 shell 都在 Mac 上；Agent 执行 `vh ...` 时由本地客户端通过现有 SSH 连接 `Huawei-A100`，插件不直接拨号或操作远端文件系统。
- `Huawei-A100` 上运行 daemon、GUI-backed Virtuoso、Xvfb/窗口管理器、x11vnc 和 EDA 工具。PSF、GDS 和作业目录默认留在 A100；`vh snap` 按现有协议把 PNG 回传到 Mac 的 `.vh_cache`/工作区，Host 插件在本地读取和代理这些产物。
- VNC 只在 A100 本机回环/Unix Socket 上监听；`vh` 通过既有 SSH profile 把显示端点转发到 Mac；DSH Host 插件只负责 Mac 本机到浏览器的鉴权 WebSocket 代理。浏览器永远不直接连接 A100。
- A100 需要额外的 `x11vnc`、Xvfb、窗口管理器；noVNC 客户端资源和浏览器侧代理放在 Mac 的 DSH 插件中，避免在远端部署前端资产。
- DSH 会话与 `vh` profile/work-dir 的对应关系必须显式配置；Host 查询和 Agent 命令要使用同一个 profile，不能依赖“默认 profile”猜测。
- 显示通道和模式切换是新的 vh 协议能力，Mac 客户端和 A100 daemon 必须一起升级。

### 4.2 DSH bundle

目标结构（暂定目录名 `dsh-plugin/`）：

```text
dsh-plugin/
  package.json          # dsh.bundle.patch、engines.dsh、client 入口与资源 exports
  cordis.patch.yml      # Host / Client 插件行与 Agent preset
  index.js              # Skill 注册、Host 服务、路由和 watcher
  client.js             # 或构建后的 Client 模块
  locale/{en,zh}.json   # Plugin Manager / Settings 文案
  icon.svg
  skills/               # 由根目录 SKILL.md + references 构建同步
  README.md
```

插件需要提供有意义的本地化标题、描述和原创建图标；细节图可选。安装仍走 DSH 的 bundle 安装流程，不在仓库里手写 profile 配置。

插件不得假设激活时环境已经完整，也不承担站点环境检查或 vh 安装。vh 的获取、安装和修复属于 Agent + Setup Skill 或团队预装职责；插件只在配置的 vh 命令可用时提供增强界面。

### 4.3 vh 运行时增量

全部通过现有协议和 `vh` 客户端边界完成，不把桥接、SSH 和 PSF 解析搬到 JavaScript：

- 明确的 GUI 启动方式，以及 Xvfb/cdsXvnc、窗口管理器、VNC 服务的生命周期管理。
- 显示通道由 `vh` 现有的 SSH 隧道能力扩展，复用 profile、跳板机、认证和进程生命周期；不在 DSH 插件里复制 SSH 管理。
- Server 侧控制态：`agent | human`、唯一控制者（建议包含 DSH session 标识）、切换接口与状态查询。
- **GUI Live Follow（实时镜头跟随）与只读预览窗口协同**：在 GUI 模式下允许 `vh` 维护一个受控的只读预览窗口；调整 `inspect_helpers.il` 的 `vhAssertClosed` 逻辑，区分“`vh` 受控只读预览窗口”与“人类未保存编辑窗口”，使 Agent 写入 Scratch 并保存后能原地刷新/重绘（`geOpen` / `dbReopen(..., "r")` + `hiRedraw()` + 可选 `hiZoomAbsoluteScale` 聚焦目标器件/区域），而不会因预览窗口开启触发 `E_LOCK`。
- `boot.il` 的弹窗拦截和 `hiDisplay*` 限制随控制态切换；人工操作时允许表单，Agent 状态下继续防阻塞。
- 闲置回收：人工模式或活跃的显示连接（含 `watch` 围观连接）不能按现有 API 活跃度被误回收。
- 只读项目状态与 Live Stage 事件源：daemon 状态/模式/Scratch/当前聚焦视图、跨作业列表、产物索引与最近状态变更；UI 不直接读 daemon 内部文件或解析 `journal.jsonl`。
- 如 vh 自身需要提供诊断能力，应按通用能力（连接、版本、daemon、profile、显示状态）设计，不写死主机名、Python/uv 或包清单；DSH 插件只消费结果，不复制一套站点检查。
- 人工保存后的 Scratch 变更可被现有 sandbox 检测；不可检测时补齐 OA counter 检查。
- 可选的后台作业完成事件/可轮询状态，供 DSH 插件唤醒 Agent。
- 可选的机器可读版本信息（client/daemon），供插件做兼容性检查。

### 4.4 模式、所有权与交接

- 一个项目/daemon 在同一时间只有一个控制者；其他 DSH 会话只读或得到明确的模式错误。
- **Agent 模式下的 Watch（围观）态**：允许打开右侧栏 Live Stage 观看真实 Virtuoso 画面，但 DSH Host WS 代理层硬丢弃浏览器发来的 RFB 鼠标/键盘输入包（前端同时设 `viewOnly`）；Agent 写入 OA 时画布通过 Auto-Follow 实时刷新。
- **Agent → Human（原地接管）**：完成当前请求后切换控制态；Agent 的写入请求随后被拒绝；同一块 Live Stage 画布原地解除输入拦截进入 `control` 态（若尚未连接则自动建立 VNC 流）。`virtuoso_pid` 不变。
- **Human → Agent（原地交还）**：Host 代理层立即恢复输入拦截（切回 `watch` 只读围观，或按用户选择断开显示流），恢复 Agent 弹窗保护；Agent 先做 `ws diff`/inspect 确认人工改动。是否保留人工打开的表单、如何清理挂起表单，作为 M3 的明确验收项。
- 人工接管以当前 Scratch 为写入目标；不要把源库作为默认操作对象。
- 异步协作成立的前提是“同一时间一个写入者”，而不是两个进程各写一份。

### 4.5 安全与许可

- VNC 只在 `Huawei-A100` 本机回环/Unix Socket 上绑定，并由现有 `vh` SSH 隧道承载到 Mac；DSH Host 再做浏览器侧代理，使用 DSH 自身鉴权，不暴露裸端口。
- VNC 输入只能来自人在 `human` 控制态下在 DSH 界面的操作；在 `agent` 模式下，DSH Host WS 代理层硬丢弃所有 RFB 客户端输入帧（PointerEvent / KeyEvent / ClientCutText），Agent 没有任何操作屏幕的工具。
- Xvfb 每个项目/会话独立，使用自己的 Xauthority；空闲、交还或断开后清理显示资源。
- GUI 与 bridge 在同一个 Virtuoso 进程中，沿用现有 License 互斥锁；不额外启动第二个 GUI Virtuoso。
- `vh eval`、`sim eval`、`ws commit` 等高风险操作仍以 vh 的边界为准。若后续要把 commit 做成 DSH action card，必须在服务端复用同一校验和授权，不能只在 UI 上禁用。

### 4.6 环境自举：Skill 负责知识，Agent 负责执行，插件保持通用

环境准备是体验目标，但**不能做成 DSH 插件里的站点检查器**。插件不应认识“Mac”“Huawei-A100”“Python/uv”“Xvfb”“x11vnc”这些词；这些是 `vh`、运行环境和具体站点的领域知识。

**职责划分**

- **DSH 插件**：只依赖通用接口——可配置的 `vh` 命令、目标 profile 和产物/显示端点；环境不完整时也能安装和加载。它不检查 Python/uv、Cadence 环境、显示包或站点路径，也不安装 vh。
- **Setup Skill**：在 Skill 套件里提供环境进入和修复的知识。模型按当前主机、权限和工具选择检查项与安装方式；操作原则、验证方式和需要人批准的地方写清楚。站点差异可以写成 Skill 配置/文档，不能写进插件代码。
- **Agent**：读 Setup Skill，用通用 shell/工具做只读检查，能自动处理的处理，不能越权的请求批准；失败时只报告阻塞点和最小人工动作。模型不即兴发明安装步骤。
- **vh**：若提供 doctor/setup，它属于 vh 自身，按能力设计并保持通用；不把具体站点检查复制到 DSH 插件。
- **人**：安装插件、提供 SSH 信任和凭据、选择项目/work-dir、批准系统级修改/接管/提交，以及处理站点管理的 Cadence/License 环境。

当前 Mac → `Huawei-A100` 的拓扑是部署配置，不是插件的代码假设。插件应能面对任何可用 `vh` 的 host/profile。

**约束**

- 安装/修复使用固定版本和受控来源；不采用来路不明的 `curl | sh`，优先用户级安装，系统级安装必须获得批准。
- 不把密码、私钥或 License 凭据放进对话、日志或插件配置；Agent 复用现有 SSH/平台凭据。
- Agent 不修改站点 Cadence 安装；不知道的站点环境就询问用户或站点文档。

## 5. 里程碑

### M0：技术验证与最小可安装插件（规模 S，限时）

目的：在投入完整 UI 前验证四件决定性的事，并尽早安装一个能工作的最小 bundle。

- [ ] 创建最小 DSH bundle，注册一个测试 runtime Skill；完成显示元数据、locale、图标；通过 DSH 安装流程安装，在新会话确认 `/` 能发现并加载它。
- [ ] 确认仅注册 Skill 的 Host-only 插件能正常参与当前 DSH 会话，并确认插件卸载后注册消失。
- [ ] 探测 Session panel section、`sessionPanelActivities` 和右侧栏 tab 的当前 API，能注册一个空壳并从页面打开。
- [ ] 验证 DSH Web 侧能否用现有鉴权注册 HTTP/WebSocket 路由承载 noVNC 流量；比较嵌入式 RFB canvas 与 iframe 的可行性和键盘焦点表现。
- [ ] 从 Mac 用现有 `vh` profile 连接 `Huawei-A100`，确认 daemon、work-dir 和 SSH 认证可用；确认 A100 上 Xvfb、窗口管理器和 `x11vnc` 可用（或可安装）。
- [ ] 验证插件在环境未完全就绪时仍可安装/加载，并把通用错误交给 Agent；验证 Agent 通过 shell 与 Setup Skill 路径做环境检查的可行性，不把站点检查写进插件。
- [ ] 在 `Huawei-A100` 上用 Xvfb + 窗口管理器启动 GUI Virtuoso，挂上现有 bridge；确认基本 inspect/`eval` 可用，验证弹窗保护可以按状态切换。
- [ ] 用最小 VNC 链路验证 Mac → SSH → A100 x11vnc 的延迟、分辨率和断线恢复，确认不新增 A100 公网监听。
- [ ] 记录当前 DSH Runtime 版本并决定 `engines.dsh` 范围。

**退出条件**：最小插件已安装可用；GUI 模式、VNC 通道、Skill 资源读取没有未解决的否决项。GUI 模式若失败，继续做无显示的 Agent 核心，但 M3/M4 另做方案决策。

### M1：Agent 可用与 Setup Skill（规模 M）

交付“能用的 Virtuoso Agent”和第一版 Setup Skill，不依赖 VNC。

- [ ] 把根目录 `SKILL.md` 和 `references/` 以单一事实源打包进插件，注册完整 Skill 套件；验证模型能读取 references，以及 `/virtuoso-harness` 引用和预览路径正确。
- [ ] 增加 Agent preset（名称暂定 `Virtuoso Engineer`）：Virtuoso 角色说明、完整 Skill 访问、必要的基础工具；权限和安全规则沿用 DSH。
- [ ] 在 Skill/协作约定中写明：目标与验收标准、先规划再行动、证据引用、何时请求决定、Agent 不操作 GUI、人工接管语义、不得未经授权提交。
- [ ] 新增通用 Setup Skill：环境检查、vh 获取/安装、profile 与连接、daemon 启动、显示依赖、权限与失败处理的原则；由 Agent 根据当前环境执行，不写死主机、平台或依赖清单。
- [ ] Agent 能在用户给出 SSH 目标/现有 profile 和 work-dir 后，按 Setup Skill 请求必要批准、创建 profile、启动 daemon 并跑 smoke test；环境未就绪时给出明确阻塞点。
- [ ] 验证 Agent 在通用 shell 中能完成 vh 的安装/升级（在允许的网络和权限下）；不能完成时，给出最小人工动作，不要求 DSH 插件代做。
- [ ] 插件不显示站点依赖清单、不检查 Python/uv/Xvfb 等；Session panel 最多显示 vh/daemon 可用的通用连接状态。
- [ ] 约束安装安全：使用现有 SSH key/agent，不在对话中收集密码/私钥；优先用户级安装；系统级安装须明确批准；安装产物和版本固定。
- [ ] 明确 DSH 会话与 `vh` profile/work-dir 的配置和注入方式，使 Host 查询和 Agent 命令都使用同一目标；在 Skill/persona 中说明当前 profile。
- [ ] 提供插件安装说明、版本对齐说明和最小验证步骤。

**验收**：在只安装了 DSH 插件、已有 SSH 访问的环境里，用户给出 host/work-dir 并批准必要权限后，Agent 能按 Setup Skill 完成 vh 获取/安装、profile、daemon 启动和 smoke test，并用完整 Skill 完成一次真实的无 VNC 任务；需要人工的地方仅限凭据/权限/项目选择和站点环境确认。插件代码中不出现站点或依赖清单。结果、错误和截断都按 vh 契约呈现。

### M2：AI 协作界面与 Live Stage 骨架（规模 M）

实现 AI-first 实时联动交互，不新增固定芯片设计工作台。

- [ ] Session panel 的 `Virtuoso` section：连接/profile、Scratch、当前控制态/观看态、模式持有者、运行中的仿真概要、打开 Live Stage / 人工接管入口、需人工处理的提示；数据来自 Host 的只读接口。
- [ ] 为 vh 作业注册会话活动（`sessionPanelActivities`），使用统一的 running/attention/done/failed 状态；会话 island 无需新增一套任务 UI。
- [ ] 内联证据：验证 DSH 图片工具结果足以呈现 `snap` 结果；必要时为 `snap` 增加一个薄的图像返回工具，不包装其他命令。
- [ ] 决定流程：使用原生提问/审批/action card；不自定义相互独立的 UI 执行逻辑；UI 与 Agent 操作共用 Host 方法。
- [ ] 右侧栏 **Live Stage**（`Virtuoso Live` tab）：先落地实时产物自动推流层——当 Agent 产生新 `vh snap` 波形/KLayout 版图（含 DRC 框）或仿真结果时，Host 经实时事件自动推送最新视觉帧到舞台，支持顶部状态条（当前动作/Scratch/模式）与时间轴回放最近帧，并预留 Virtuoso 直播画布槽位与一键 `Take Over / Hand Back` 控件（M3/M4 接上真实 VNC 流）。

**验收**：用户不必打开独立仪表盘，就能在对话和右侧栏 Live Stage 里实时看到 Agent 的工作画面（最新波形/版图/指标帧、动作状态、时间轴回放）以及异常、证据和待决定事项；Agent 的一次真实任务具备可审阅的证据链。

### M3：单 GUI 会话、两控制态与实时镜头跟随（规模 M-L）

- [ ] 为 daemon 增加明确的 GUI 启动方式；DSH 交互项目使用它，未设置时 CLI 仍保持现有 headless 默认。
- [ ] 管理 Xvfb/cdsXvnc 和窗口管理器；与 Xauthority 和现有 SSH 会话集成；保留懒启动以控制内存占用（独立 Spectre 仍不启动 Virtuoso）。
- [ ] 实现模式（`agent | human`）、控制者和服务端所有权；写请求在人类模式下得到稳定错误；只读查询按需放行。
- [ ] 实现 **GUI Live Follow（实时镜头跟随）与只读预览窗口协同**：在 GUI 模式下允许 `vh` 维护受控只读预览窗口；调整 `inspect_helpers.il` 的 `vhAssertClosed` 以区分受控只读预览与人类未保存编辑；每次 `ws fork` / `edit` / 显式聚焦后自动刷新/重绘（`geOpen` / `dbReopen` + `hiRedraw()` + 可选缩放到改动实例）并上报当前焦点视图给 Host。
- [ ] 让 `boot.il` 的保护随模式切换；验证表单、`hiDisplay*`、CIW 启动和常见 PDK 首次使用对话框。
- [ ] 人工模式或活跃的显示观看连接（`watch` / `control`）保持会话存活（查看器 keepalive 或模式化 idle 策略）；交还后 agent 先验证 diff。
- [ ] 验证人工在 GUI 中保存后，现有 Scratch diff/commit 能检测到；补上缺口。
- [ ] 增加只读 daemon 状态（模式、控制者、显示状态、当前聚焦视图）及插件需要的作业/产物查询。
- [ ] 验收必须跨真实网络执行：从 Mac 经 SSH 操作 A100 上的 daemon，不能只在 A100 本机用 Unix Socket 验证。

**验收**：在同一真实 Cadence 会话里，Agent 编辑 Scratch 时真实 Virtuoso GUI 窗口自动刷新可见，随后完成 Agent → Human → Agent 的控制切换且 `virtuoso_pid` 不变；Agent 在人类模式不能写入；人类保存的改动可被发现；只有一个 License 会话；CLI headless 回归通过。

### M4：Live Stage 真 Virtuoso 实时围观与一键接管（规模 M-L）

- [ ] 实现 `Huawei-A100` → Mac 的显示链路：A100 上的 VNC 服务（`cdsXvnc` 或 `x11vnc`，仅回环/Unix Socket）、`vh` 的 SSH 显示隧道、Mac 上 DSH Host 的已鉴权 WebSocket/HTTP 代理、Client 的 Live Stage 画布。插件不另开 SSH。
- [ ] **Watch Mode（实时围观）+ 原地 Take Over（一键接管）**：在 `agent` 模式下允许通过 Live Stage 只读观看实时 Virtuoso 画面，DSH Host WS 代理层硬丢弃浏览器发来的 RFB 鼠标/键盘/剪贴板输入包（前端同步设 `viewOnly`）；用户点“接管”原地切换为 `human` 控制态并放行输入；点“交还”立即恢复代理层输入拦截（切回 `watch` 只读围观或按需断开）；处理断线重连、空闲清理和结束会话。
- [ ] Live Stage 随 Agent 活动在“真实 Virtuoso 直播画面”与“最新自动推流的波形/版图/指标帧”之间平滑联动，同时允许用户随时锁定在其中一种视图。
- [ ] 验证浏览器键盘焦点、分辨率、剪贴板策略（如暂不支持要写明）、全屏和移动端/窄窗口行为。
- [ ] 做安全验证：A100 不新增公网监听、不把 VNC 凭据写进前端或日志、不同会话互不可见、`watch` 态下伪造 RFB 输入帧被 Host 代理层彻底丢弃；SSH 中断后显示与模式状态能正确清理和恢复。

**验收**：用户在 DSH 右侧栏 Live Stage 能实时观看 AI 用代码改电路时的真实 Cadence 画面和自动推流的波形/版图帧，一键接管即可直接操作同一 Cadence GUI，交还后无缝切回只读围观且无需重启或重连 daemon；所有视频入口都经过 DSH 鉴权。

### M5：自主推进与发布收口（规模 M）

- [ ] 后台仿真与 Agent 唤醒：Agent 提交的作业完成时，通过 DSH 的 `agent.followup()` 回到同一会话；需要明确的作业-会话绑定方式。
- [ ] 为上述绑定添加最小工具（例如提交仿真时登记 run/session），不要通过解析终端文字猜测 run_id。
- [ ] 人类模式期间不唤醒 Agent；重复事件只唤醒一次；会话关闭/卸载后清理观察器。
- [ ] 交还 Agent 后可选自动给它一条“人工已交还，先检查 diff”的上下文/唤醒消息。
- [ ] 版本与发布收口：`engines.dsh`、client/daemon 版本检查、插件文档、安装说明、失败诊断、locale/icon 校验。
- [ ] 仅在确有必要时增加深度证据查看器（波形/版图放大），不把它变成固定仪表盘。

**验收**：长仿真结束后 Agent 能主动回来汇报，用户可以不轮询；人工接管期间 Agent 不会被错误唤醒；插件卸载后无 watcher、tab、slot 或活动残留。

## 6. 依赖与推进方式

- M0 先做，时间和范围都要收紧；它的结论决定 M3/M4 的技术路线。
- M1 可以立即开始，且不被 GUI/VNC 阻塞。
- M2 与 M3 在 M1/M0 之后可并行：前者是 DSH Client/Host，后者是 vh 运行时和 `Huawei-A100` 上的真实 Cadence 验证。
- M4 依赖 M0 的通道验证和 M3 的模式接口。
- M5 依赖 M1 的 Agent 流程和 M3 的模式语义；其中后台唤醒可独立于 VNC。
- **先交付 AI 核心，再交付显示接管。** 如果排期紧张，优先保住 M1/M2，而不是先堆出漂亮的远程桌面。

## 7. 验收与测试

### 7.1 离线与 DSH 内检查

- bundle manifest、`engines.dsh`、JS 语法、locale/icon 资源和安装结果。
- 新会话发现完整 Skill；references 可被模型读取；插件卸载后注册被清理。
- Session panel、活动、右侧栏 tab 的注册和释放；不新增 Session 事件类型。
- UI/工具共用 Host 方法，授权类动作保持用户专属。
- 插件在环境未就绪时能安装/加载；Setup Skill 引导 Agent 用通用工具检查和修复；不出现站点或依赖清单硬编码；不收集密码/私钥。

### 7.2 `Huawei-A100` 实机检查

- GUI 启动方式、Xvfb/窗口管理器、基本 OA 检查、CDF/保存、`schCheck`、仿真提交和 PSF 查询。
- 模式切换不重启 Virtuoso；PID 不变；人工保存后的改动可被 sandbox 检测。
- Agent 模式防弹窗；人类模式允许表单；切换时不留下阻塞的模态窗口。
- VNC 查看/输入、鉴权、断线、空闲和交还；不出现裸 VNC 监听。
- 从本地 Mac 经现有 `vh` profile/SSH 完成上述检查；A100 上不出现新的公网端口。
- License 并发和 headless CLI 默认路径回归。
- 当前 DSH 版本与 profile 中的实际 UI 验证；开发侧不能只凭安装成功宣称 UI 完成。

测试沿用本仓库既定纪律：不写 Mock/Fake/Stub，不把未经实机验证的项目写成已验证。M3/M4/M5 的 GUI/VNC 验收在 `Huawei-A100` 上完成。

## 8. 主要风险与预案

| 风险 | 预案 |
|---|---|
| GUI 模式的弹窗/启动行为与现有 headless 假设冲突 | M0 先在真实 Cadence 上验证；保护机制改为模式感知；必要时把启动方式拆成两种（切换需重启），但 AI 核心不被阻塞。 |
| Xvfb 下 GLX、字体、窗口管理或性能问题 | M0 验证波形/版图相关窗口；使用轻量窗口管理器；深度图形渲染仍走 vh 的 KLayout/Pillow 切图。 |
| DSH Web 路由/认证/CSP 不适合 iframe 形式的 noVNC | 优先使用嵌入的 RFB canvas；仅在必要时使用同源 iframe；M0 定案。 |
| 人工 GUI 改动无法被现有 Scratch diff 检测 | 将 OA counter/显式记录纳入验收；检测不到就不允许把该模式作为可提交工作流。 |
| 多 DSH 会话同时控制同一项目 | 服务端控制者/所有权，单写入者；其他会话只读或明确拒绝。 |
| 人工查看期间被 idle 回收 | 模式感知的 idle 策略和显示连接 keepalive；交还后恢复普通策略。 |
| DSH 为 prerelease，插件 API 变化 | 锁定 `engines.dsh`；尽量只用文档化的原生服务；每次 DSH 升级先过最小集成测试。 |
| SSH 连接 Huawei-A100 的中断、跳板机或非交互认证问题 | 复用并测试现有 `vh` profile/隧道；插件显示明确连接状态和错误；不把交互式密码提示带进 UI；断线可恢复且不会遗留显示/作业状态。 |
| 当前部署的显示/运行依赖缺失，且受权限、网络或站点策略限制 | Setup Skill 指导 Agent 做通用诊断；请求最小人工批准；不把这些检查写进插件；显示不可用时 AI 核心仍可独立工作。 |
| 本地或远端缺少 vh 所需运行时，Agent 无法自动补齐 | Agent 使用 Setup Skill 的通用步骤；插件不内置安装逻辑；不能完成时明确给出一次性人工步骤。 |
| Agent 自动修改环境越权或触碰供应链 | 明确批准、优先用户级安装、固定版本与受控来源；Skill 约束模型不随意修改环境，不收集凭据。 |
| 插件 Skill 与 Python 运行时版本漂移 | 构建时从根目录同步 Skill；插件检查 `vh` 版本；发布时同版本发布。 |
| 范围滑向芯片设计仪表盘 | 以本计划的非目标和“每个像素服务于 Agent 理解/决定/接管”为评审门槛。 |

## 9. 待确认事项

1. **DSH 交互项目采用哪些启动方式**：建议 DSH 一律使用 GUI-backed 单会话，CLI 保留 headless 默认；确认不在 DSH 中承诺“headless 进程中途切 GUI”。
2. **`vh` 目标配置**：DSH 会话使用的 profile 名称、`Huawei-A100` 上的 work-dir，以及相应的 SSH 别名；需要同时提供给 Host 查询和 Agent 命令。
3. **`Huawei-A100` 的显示依赖**：是否已安装 Xvfb、窗口管理器和 x11vnc，或允许在 M0 安装并做最小验证。
4. **Live 查看器的嵌入方式**：M0 之后根据 DSH 认证/CSP/键盘焦点结果选择 RFB canvas 或同源 iframe。
5. **M5 是否进入 1.0**：后台完成唤醒、自动交还 follow-up、深度证据查看器分别是“应有”还是“以后”。
6. **Agent preset 名称和基准**：是新建一个精简 preset，还是在某个 shipped preset 的能力集上定制。
7. **VNC 首版的能力范围**：键盘/鼠标之外是否需要剪贴板、全屏、多显示器和移动端；建议先只保证查看、鼠标、键盘。
8. **Setup 的自动修改边界**：允许 Agent 自动处理哪些环境修复，哪些必须由站点管理员完成；是否有内网包源或离线要求。实现上这些知识放 Setup Skill/运行时诊断，不写进 DSH 插件。

## 10. Definition of Done

一个用户安装 DSH bundle、确认 SSH 访问并给出目标 work-dir 后，能够：

1. 在普通 DSH 会话中通过 preset 或 Skill 让 Agent 接管一个 Virtuoso 设计项目，无需打开独立的芯片设计应用界面。
2. 看到 Agent 维护的目标、计划、执行结果和可追溯证据；右侧栏 **Live Stage** 随 Agent 动作实时呈现画面（OA 编辑时为真实 Virtuoso 只读直播 + 自动镜头跟随，仿真/切图时自动推送波形、KLayout 版图与指标帧并支持时间轴回看）。
3. 在需要时收到清晰的决定请求，并通过 DSH 原生提问/审批/action card 作答。
4. 在 Live Stage 上一键接管即可直接操作同一块画布里的真实 Cadence GUI；交还后无缝恢复只读围观、Agent 自动发现变化并继续，全程不重启 Virtuoso。
5. 长仿真完成后能被 Agent 主动接续（M5 目标），不需要人类轮询。
6. 不绕过 vh 的 Scratch/CDF/License/模式边界；无裸 VNC 端口，无 Agent GUI 输入通道，无新增 Session 事件类型。
7. 现有 headless CLI 路径不回归；插件、Skill 和运行时版本可对齐并可在 DSH 版本变化时被识别。
8. 所有远程操作都从本地 Mac 经 `vh` 的 profile/SSH 链路完成，`Huawei-A100` 不新增公网服务入口。
9. 首次使用时，Agent 通过 Setup Skill 和通用 shell 完成环境检查与可自动化的准备；插件不硬编码站点或依赖清单；不能自动完成的部分清晰归属为人工动作。
