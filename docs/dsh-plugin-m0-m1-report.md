# DSH 插件 M0 / M1 实施记录

- 日期：2026-12-28
- 计划基线提交：`01d9e07`（Add DSH plugin implementation plan）
- 运行的 DSH 版本：`0.4.0-rc.1`
- 范围：M0 的本地可安装验证，以及 M1 的 Skill 套件、Agent preset 和 Setup Skill

## 已交付

### DSH bundle：`dsh-plugin/`

- Host-only DSH bundle，manifest 声明 `engines.dsh: "^0.4.0-rc.1"`，带 `locale/en.json`、`locale/zh.json`、原创建图标和 plugin README。
- `index.js` 在插件加载时从包内 `skills/` 注册三个 runtime Skill：`virtuoso-harness`、`virtuoso-setup`、`virtuoso-workflow`。
- `virtuoso-harness` 的正文与 `references/` 由仓库根目录同步而来，包含 `SKILL.md` 和 6 篇引用文档；运行时通过 `resourceBase` 暴露引用目录。
- `virtuoso-setup` 是通用环境就绪 Skill：先只读检查本地客户端、SSH、目标 daemon、项目目录和 Cadence 环境，再按当前机器和权限安装/修复，不写死主机或依赖清单。
- `virtuoso-workflow` 是协作约定：目标与证据、Scratch 安全、显式决策门、人工接管的 GUI 边界和禁止越权提交。
- `cordis.patch.yml` 注册 Host 插件，并插入 **Virtuoso Engineer** Agent preset（`virtuoso-engineer`）：自定义 persona，挂载 shell、文件、Skill、目标、待办、提问、present 和上下文压缩等 DSH 自带工具。
- `scripts/sync_dsh_skills.sh` 从根目录 `SKILL.md` 和 `references/` 重新生成插件内的技术 Skill 副本。

### 安装

- 通过 `plugin_manager.install_bundle` 将 `dsh-plugin/` 安装到当前 `desktop` profile 的链接依赖，返回 `application: applied`、`warnings: []`。
- profile 中的 bundle 条目显示 `enabled: true`、`installed: true`，并列出 Host 行和 preset 行。
- 安装后，当前 DSH Skill 目录立即出现 `virtuoso-harness`、`virtuoso-setup`、`virtuoso-workflow`。

## 已验证

- 三个 Skill 都通过 DSH `skill` 工具成功加载；加载结果给出正确的 base directory。
- 从 `virtuoso-harness` 的 base directory 读取 `references/connection.md` 成功，说明引用文件对模型可用。
- 禁用 Host 行后，三个 Skill 从当前目录消失；重新启用后再次出现。profile `cordis.patch.yml` 未留下临时覆盖，说明注册由插件生命周期管理。
- 用临时只读探测包读取 `agentPresets` 服务：`virtuoso-engineer`（显示名 **Virtuoso Engineer**）出现在 roster；其 composition 的所有适用行都处于 active，macOS 下不适用的一项 PowerShell 行按条件关闭，没有 broken 行。探测包已卸载，临时文件已清理。
- 再用临时探测包取得 `virtuoso-engineer` 的 scope 并调用 `skills.list({ scope })`：该 scope 能看到 `virtuoso-harness`、`virtuoso-setup`、`virtuoso-workflow` 三个 runtime Skill；探测包和临时文件再次清理。
- 同一个临时探测包通过 `tools.getAll(scope)` 验证该 preset 的实际工具集（19 个）：`apply_patch`、`ask_user_question`、`bash`、`create_goal`、`edit`、`get_goal`、`glob`、`grep`、`job_kill`、`job_list`、`job_output`、`load_workspace_dependencies`、`present`、`read`、`read_image`、`skill`、`todo_write`、`update_goal`、`write`。没有 Web、subagent 或 GUI 输入工具。
- `index.js` 通过 DSH 自带 Node 的语法检查；三个 JSON 文件解析通过；图标 SVG 解析通过；locale 的 title/description 存在；安装链接指向工作区 `dsh-plugin/`。
- 当前 DSH Runtime 版本为 `0.4.0-rc.1`。
- 通过运行中的 Client Slot 检查确认 `conversation.session.panel.section` 和 `sidebar.right.pane.tab` 存在，并取得其当前注册契约；实际面板注册仍未开始。

## Huawei-A100 探针记录

以下只读检查通过 `ssh huawei-A100` 完成；没有改动远端环境，没有启动 Cadence 进程，也没有安装软件。

- SSH 可非交互连接，登录用户为 `ma-user`；远端是 ModelArts worker。
- 远端存在解压的 Cadence IC618、IC618-compat 和 Spectre 安装（位于 `~/Downloads/123pan` 下）。`IC618-compat` 是一个 bwrap 隔离兼容环境（带 `box`/`check` 脚本），自带 Xvfb 及其 X11 运行时；直接调用 `IC618-compat/bin/Xvfb` 会因 `/runtime` 只在 bwrap 内可见而失败，需要通过该兼容环境的入口运行。
- 该兼容环境已有的 `last-check.log`（2026-12-26）记录了 PASS：Xvfb 1440×900 + GLX、IC6.1.8-64b.83 的 batch SKILL、License checkout、OpenAccess 读写、Virtuoso Schematic Editor 和 CIW 窗口可见。本次只读取了这份历史结果，没有重新运行 Cadence 或兼容环境检查；它证明 GUI Virtuoso 在这些节点上可行，但不是当前 `vh` 运行时的显示模式测试。
- Cadence 安装内含 `cdsXvnc`、`cdsVncserver` 和 `cdsXvncd`。`apt-cache` 显示 `x11vnc`、`openbox`、`fluxbox`、`xvfb` 有 Ubuntu jammy 候选包，但当前没有 `sudo`；这些包未安装或验证，Cadence 的 VNC 服务也未启动验证。
- 普通 shell 的 PATH 上找不到 `vh`、`Xvfb`、`x11vnc`、窗口管理器、`xdotool` 或 `wmctrl`；没有 `sudo` 命令。兼容环境 runtime 中有 `Xvfb`、`xwininfo`、`xdpyinfo`、`xlsfonts`，没有 `x11vnc`、`openbox`、`fluxbox`、`xdotool` 或 `wmctrl`。
- 远端默认环境没有选定的 vh profile 或项目 `cds.lib`。此前测试遗留的临时目录中有一个 local vh profile（指向一个 `chip` 测试目录，`vh daemon status` 显示未运行），但本次未修改或依赖它作为正式项目。
- 本地 Mac 的 `.venv/bin/vh` 可运行；`vh daemon status` 返回 `running: false`；当前没有可复用的本地 vh 连接 profile。

因此，M0 的显示可行性已有部分环境证据（兼容环境内 Xvfb + GUI Virtuoso 的历史 PASS 记录），但仍缺少当前 `vh` 运行时的 GUI 启动、弹窗保护切换、VNC 服务和 noVNC 链路的实测。当前 `vh` 运行时仍是 headless-only，尚未实现显示模式。

## 尚未验证 / 阻塞点

- **Computer Use 访问超时**：请求访问 DeepSeek Harness 窗口时等待用户确认超时。按工具约束未重试。因此无法截图验证插件详情页/图标，也无法通过界面新建一个 Virtuoso Engineer 会话。
- Host 层的 preset roster 和 composition 已验证；但 preset 在新会话里的实际首轮表现、模型是否能正确加载 Skill 并驱动真实 EDA 任务，尚未经过新会话/真实 Cadence 验证。
- DSH Web 根地址返回 401；没有绕过认证。noVNC 所需的认证 WebSocket/HTTP 路由没有实现或实测。
- M0 的远端显示依赖和 GUI/VNC 探针未完成：远端缺少 `x11vnc`、窗口管理器和可用的非交互显示；没有明确的测试工作目录/profile。
- M1 的完整端到端验收（从只有插件和 SSH 访问的环境出发，Agent 完成 vh 获取、连接、daemon 启动并跑一次真实任务）尚未执行。

## 建议的下一步

1. 允许 Computer Use 访问 DSH 窗口，或由用户在界面确认：插件在 **Plugins** 中显示正常，新的 **Virtuoso Engineer** preset 可选，并尝试新建会话；Host 层已确认 roster 和 composition。
2. 提供或确认 `Huawei-A100` 上的目标 work-dir、SSH 别名对应的 vh profile 名称；如要继续 M0 的显示探针，还需确认可否在用户级安装 `x11vnc` 和窗口管理器。
3. 在继续 M2 UI 前完成一次新会话 Agent 验收；否则 M0 的 GUI/VNC 部分仍按计划留在待验证状态。
