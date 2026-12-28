# DSH 插件 × AI Live Stage（方案 2）实施与验证记录

- 日期：2026-12-28
- 基线计划：[dsh-plugin-plan.md](dsh-plugin-plan.md)（已更新为方案 2：AI Live Stage + 真 Virtuoso 只读围观 + 自动镜头跟随 + 一键接管 + 后台仿真唤醒）
- 目标 DSH：`0.4.0-rc.1`
- `vh` 运行时版本：`0.2.0.dev0`

## 已交付

### 1. `vh` Python 运行时扩展（M3 + M4 显示隧道 + Live Follow + 状态/作业/事件只读接口）

- [display.py](../src/virtuoso_harness/core/display.py)：私有 X11 + VNC 生命周期管理。优先使用单进程 `Xtigervnc`/`Xvnc`（支持 GLX + RandR 动态缩放 + `-rfbport -1` 禁 TCP 监听 + `0600` Unix Domain Socket `-rfbunixpath`），回退支持 `Xvfb + x11vnc`（`-rfbport 0 -unixsock`），按需启动轻量窗口管理器（`fluxbox` / `openbox`）和私有 `0600` `Xauthority`。
- [boot.il](../src/virtuoso_harness/driver/skill/boot.il) & [inspect_helpers.il](../src/virtuoso_harness/driver/skill/inspect_helpers.il)：
  - `vhControlMode` 感知的弹窗/表单拦截：`agent` 模式下继续拦 `hiDisplay*` 并自动取消意外表单；`human` 模式放行全部交互表单。
  - GUI Live Follow 与只读预览窗口协同：`vhFocusView` 维护受控只读预览窗口并高亮改动实例；`vhCloseReadOnly` + `vhAssertClosed` + `vhCounter` 区分“受控只读预览窗口”与“人类未保存编辑窗口”，避免 AI 改 Scratch 时被自己的预览窗触发 `E_LOCK`。
  - `vhEnterHuman` / `vhLeaveHuman`：接管时自动以可编辑模式打开当前 Scratch（不默认打开源库）；交还时先取消挂起表单并检查未保存改动（默认保护未保存修改不静默丢失，支持显式 `discard_unsaved`），再将窗口切回只读并恢复 Agent 保护。
- [daemon.py](../src/virtuoso_harness/core/daemon.py)、[job_queue.py](../src/virtuoso_harness/core/job_queue.py)、[sandbox.py](../src/virtuoso_harness/core/sandbox.py)、[bridge_adapter.py](../src/virtuoso_harness/driver/bridge_adapter.py)：
  - `daemon.start` 新增 `--display headless|gui`（CLI 默认仍为 `headless`）和 `--geometry WxH`；Virtuoso 运行期间锁定显示模式不中途重切。
  - 新增 `daemon.mode`（`agent | human`、单控制者 `controller` 互斥、`auto_follow` 开关）、`daemon.focus`、`daemon.display`（`status` / `ping` 观看者租约保活）、`daemon.jobs`、`daemon.events`（Live Stage 事件环）。
  - 人类模式下拒绝所有 Agent 写方法（`ws.fork/commit/rollback`、`edit.*`、`eval`），返回稳定 `E_LOCK`；人类模式或活跃观看租约期间不触发 idle 回收。
- [session.py](../src/virtuoso_harness/transport/session.py) & [runtime.py](../src/virtuoso_harness/cli/commands/runtime.py)：
  - 严格保留 7 组 CLI 命令；在 `daemon` 组下新增 `profiles`、`mode`、`display`（含 `tunnel`，直接复用既有 `ssh_tunnel` 转发 `0600` 远端 `vnc.sock` 并定时 `ping` 续租）、`focus`、`jobs`、`events`。

### 2. DSH 插件 Host + Client（M2 + M4 + M5）

- [ws-proxy.js](../dsh-plugin/ws-proxy.js)：零第三方依赖的 RFC 6455 WebSocket 服务端 + **RFB 3.8 协议级输入门控（`RfbInputGate`）**——`watch` 模式下在 Host 代理层硬丢弃 `KeyEvent(4)`、`PointerEvent(5)`、`ClientCutText(6)`、`QEMU ExtendedKeyEvent(255/0)`，切到 `human` 模式原地放行无需重连。
- [vh-client.js](../dsh-plugin/vh-client.js)：完全通用的 `vh` Host 桥（不含任何主机名/平台/站点依赖假设），管理每会话 profile 绑定、状态/作业/事件轮询、引用计数 `vh daemon display tunnel` 复用、跨会话隔离的本地 `.vh_cache/*.png` 产物索引，以及 M5 后台仿真完成监控（按 `run_id` 去重、人类模式抑制唤醒）。
- [index.js](../dsh-plugin/index.js) & [tools.js](../dsh-plugin/tools.js)：
  - 保留 3 个 runtime Skill，并同步了更新后的 [references/connection.md](../references/connection.md) 与协作/配置 Skill。
  - 注册鉴权 Connection RPC 通道（`/virtuoso`）和鉴权 WebSocket 升级路由（`/ws/virtuoso-events`、`/ws/virtuoso-vnc`，均走 DSH 原生 `auth: 'required'`）。
  - 为 `Virtuoso Engineer` preset 注册 3 个极薄工具（仅在 `Virtuoso Engineer` 预设内可见）：`virtuoso_bind_session`（绑定会话目标 profile/工作目录）、`virtuoso_track_sim`（M5 显式 `run_id ↔ session` 绑定）与 `virtuoso_stage_show`（将 `vh snap` PNG 推送到 Live Stage）。
  - 接入 `ctx.agents.get(sessionId)` 的 `followup()` / `inject()` 完成后台仿真唤醒和交还 diff 唤醒，并通过 `ctx.workingDirectory.get(agent.session)` 自动解析会话工作目录扫描 `.vh_cache/*.png`。
- [client-src/index.jsx](../dsh-plugin/client-src/index.jsx)、[client-src/styles.css](../dsh-plugin/client-src/styles.css)、[build_dsh_client.mjs](../scripts/build_dsh_client.mjs) → 产物 [client.js](../dsh-plugin/client.js)（223 KB，内嵌 `@novnc/novnc` 1.7.0，零运行时 `node_modules`）：
  - **第 3 个会话视图 `Live Stage`**（`conversation.view`，`id: 'virtuoso-live'`，`order: 20`，与顶部 `对话 | 轨迹` 并列）：全宽画布直接停靠在底部输入框上方，顶部状态条、`Auto | Virtuoso | Snaps` 切换、`Follow` 开关、原地 `Take Over / Hand Back`（含未保存编辑提示和交还通知开关）、`Split Side` 快捷按钮、真 Virtuoso noVNC 画布（支持 `NoVncSocketAdapter` 兼容 Web 与 Electron Desktop）、缩放产物查看器及底部历史帧时间轴。
  - **右侧栏 `Virtuoso Live` 分屏 tab**（`sidebar.right.pane.tab`）：与第 3 视图共享同一 `LiveStageCore` 组件，供需要边看长对话边盯画布时分屏使用。
  - Session panel `Virtuoso` section（通用状态、profile 切换、Quick Connect / Auto-Setup with AI、Scratch/控制态/焦点展示、`Side Stage` 与 `Take Over / Hand Back` 按钮）。
  - Session panel `virtuoso-sims` 原生仿真活动（`running` / `waiting` / `done` / `failed`）。

## 已验证

### 1. `Huawei-A100` 跨真实 SSH 网络实机验证（无 Mock）

从本地 Mac（`.venv/bin/vh`）经真实 OpenSSH ControlMaster 连接 `huawei-A100` 上运行在 `IC618-compat` + 用户态 `Xtigervnc` + `fluxbox` 中的真实 IC6.1.8-64b.83：

- `vh daemon start --display gui --geometry 1280x800` 延迟启动（`virtuoso_pid=None`）。
- 首次 OA 操作懒启动真实 GUI Virtuoso（`backend=xtigervnc`、`wm=fluxbox`）；核验 `display.log` 确认 **零 TCP VNC 端口监听**（仅 `0600` Unix Socket `vnc.sock`）。
- `vh ws fork IC618_Test` 触发 Auto-Follow，在真实 Virtuoso 窗口中自动聚焦 Scratch `rc_amp/schematic`（零 `GE-2067` 警告）。
- 在 GUI 预览窗口打开状态下执行 `vh edit set-param ... R0 r=2k`：无 `E_LOCK` 冲突，CDF 回调 + `schCheck` + 回读校验全部通过（`verified: true`、`r: 2K`），自动重新聚焦并高亮 `R0`。
- 本地 Mac 运行 `vh daemon display tunnel`，通过 SSH 转发远端 `vnc.sock` 到本地 `0600` Unix Socket 并完成完整 RFB 3.8 握手（`1280x800`）。
- `vh daemon mode human --controller dsh-sess-1` 切换至人类模式，`virtuoso_pid` 不变；Agent 写请求被硬拒绝（exit 3 / `E_LOCK`）；第二控制者 `dsh-sess-2` 抢占被拒绝（`E_LOCK`）。
- `vh daemon mode agent --controller dsh-sess-1` 交还 Agent，`virtuoso_pid` 仍不变；`vh ws diff` 与 `vh ws commit` 成功提交 1 份变更；`daemon.events` 完整记录 `['session', 'eval', 'fork', 'focus', 'edit', 'focus', 'mode', 'mode', 'commit']`。
- 临时目录与进程全部清理，未改动远端既有 `IC618` / `IC618-compat` 目录。

### 2. 本机离线与协议层验证

- Python 字节码编译、`src/virtuoso_harness/core/` 零 `print(` 检查、`vh --help` / `vh daemon --help` / `vh daemon profiles` 通过。
- `ws-proxy.js` 真实 HTTP WebSocket 升级 + Unix Socket 实测：`watch` 模式下发送 4 类 RFB 输入包（`KeyEvent`、`PointerEvent`、`ClientCutText`、`QEMU ExtendedKeyEvent`）全部被 Host 代理层硬丢弃（0 字节到达上游），仅放行握手与 `FramebufferUpdateRequest`；原地切换为 `control` 后无需重连即可立即转发鼠键输入。
- 本地 headless `vh` daemon 回归验证通过：`display_mode=headless` 默认不变、`daemon mode human` 在 headless 下返回 `E_SANDBOX`、`VirtuosoHostService` 刷新状态和跨会话 PNG 产物隔离验证通过。
- `dsh-plugin/client.js` 经 Node VM 模拟 `window.__ModuleLoader__` 加载验证：正确注册 `virtuoso-live(extension)` tab、`sidebar.right.pane.tab`、`sidebar.right.pane.tab.title`、`conversation.session.panel.section:virtuoso`、`virtuoso-sims` 活动及 8,955 字节样式表。
- `dsh-plugin/` 全量 JS 语法、JSON 解析、Skill 同步及“无站点/主机/显示包硬编码”扫描全部通过。

## 尚未实测 / 需人工在界面确认

1. **DeepSeek Harness Desktop 界面热重载/渲染实测**：当前桌面端进程早于本次更新启动；需在 DeepSeek Harness 中重新加载/重启插件后，在新会话（选择 **Virtuoso Engineer**）里人工确认：
   - Session panel 显示 **Virtuoso** section；
   - 点击 **Live Stage** 打开右侧栏 **Virtuoso Live** tab，样式与暗/亮主题适配正常；
   - 接入一个长期 `--display gui` 远端 daemon 后，确认 noVNC 画面、鼠标/键盘焦点、窗口自适应缩放（RandR）和一键 `Take Over / Hand Back` 在桌面端窗口中的端到端体验；
   - 触发一次真实 `vh sim run` + `virtuoso_track_sim` 确认 M5 后台完成自动 `agent.followup()` 唤醒。
2. **远端持久化工作目录与显示环境**：本次实机验证全部在 `Huawei-A100` 的临时 `/tmp` 目录中完成并已清理。若要长期供 DSH 使用，需确认远端正式 `work-dir`、将 `Xtigervnc` + `fluxbox` 放入用户态工具目录，并配置稳定的本地 `vh` profile（建议在 `~/.ssh/config` 为 `huawei-A100` 开启 `ControlMaster auto` 降低频繁查询延迟）。
