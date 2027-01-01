/**
 * Bilingual (zh / en) Cadence-designer-first localization & error translator.
 * Automatically follows the host document / browser language (defaults to zh when Chinese).
 */

export function detectLang() {
  try {
    const docLang =
      (typeof document !== 'undefined' && document.documentElement?.lang) || '';
    const navLang =
      (typeof navigator !== 'undefined' &&
        (navigator.language || (Array.isArray(navigator.languages) ? navigator.languages[0] : ''))) ||
      '';
    const raw = String(docLang || navLang || 'zh').toLowerCase();
    return raw.startsWith('en') ? 'en' : 'zh';
  } catch {
    return 'zh';
  }
}

const MESSAGES = {
  zh: {
    // Tabs & Panels
    convViewLabel: '实时画布',
    sidebarTabTitle: 'Cadence 实时画布',
    sidebarGuideTitle: 'Cadence 实时画布',
    sidebarGuideDesc: '实时同步查看 AI 在 Virtuoso 中绘制的原理图/版图、交互式波特图与波形，支持一键接管手工微调。',
    sessionPanelTitle: 'Cadence Virtuoso',
    simActivitiesTitle: '电路仿真与验证',

    // Status labels
    statusVhMissing: '未检测到本地连接组件',
    statusGuiReady: 'Virtuoso 界面已就绪',
    statusHeadless: '后台模式（无画面）',
    statusDisconnected: '未连接工程',
    badgeHuman: '人工编辑中',
    badgeAgent: 'AI 协作中',
    badgeLiveWatch: '只读浏览 · 可点选',
    badgeStageWave: '波形与切图',
    badgeHumanFull: '人工编辑 · 可直接修改',

    // Session panel rows & buttons
    labelProject: '当前工程',
    labelDraft: '草稿副本',
    labelCurrentView: '当前画面',
    labelActiveSims: '运行中仿真',
    draftProtected: '已开启保护（原库安全）',
    draftNone: '只读模式（未修改原库）',
    activeSimsCount: (n) => `${n} 个任务运行中`,
    btnSideStage: '分屏画布',
    btnSplitSide: '分屏并排',
    btnSwitchTarget: '切换工程',
    btnClose: '收起',
    btnTakeOver: '我来编辑',
    btnHandBack: '结束编辑 · 交还 AI',
    btnFit: '居中全显 (f)',
    btnFollowOn: '自动切屏：开',
    btnFollowOff: '自动切屏：关',
    btnLibs: '库浏览',
    btnDoctor: '环境体检',
    btnFullscreen: '全屏',
    btnExitFs: '退出全屏',
    btnReconnect: '重新连接',
    btnOpenGui: '开启 Virtuoso 图形界面',
    btnUpgradeAi: '让 AI 帮忙升级远端服务',

    // Mode switch segment
    segAuto: '智能跟随',
    segVirtuoso: '实时画布',
    segSnaps: '波形与切图',

    // Preset warning
    presetNotice: '提示：当前不在「Virtuoso Engineer」专家模式，AI 无法自动联动画布；请在左上角切换到 Virtuoso Engineer 预设。',

    // Environment Switcher & Lifecycle
    envDisconnected: '未连接环境',
    envMenuSaved: '已保存的环境',
    envMenuNoSaved: '暂无已保存环境',
    envMenuNewAi: '连接新环境（让 AI 一步步带我连好）',
    envMenuManual: '手动填写服务器/目录连接...',
    envMenuDetach: '断开当前连接',
    envMenuStopDaemon: '关闭远端 Virtuoso 服务（释放 License）',
    envDeleteBtn: '移除',
    envDeleteConfirm: (name) => `确认移除本机书签「${name}」？（不会删除远端任何电路文件）`,
    envStopConfirmTitle: '确认关闭远端 Virtuoso 服务？',
    envStopConfirmBody: '将关闭当前工程的 Virtuoso 进程并释放 Cadence 许可证（请确保没有未保存的电路修改）。下次需要时可重新连接拉起。',
    envStopConfirmBtn: '确认关闭并释放',
    envManualToggle: '我知道服务器地址和路径，手动填写连接',
    envSavedTitle: '或直接切换已保存的环境：',
    envOfflineNotice: (name) => `上次使用的环境「${name}」当前无法连通（可能服务器未开机、VPN 未连或服务未启动）。`,
    envRetryBtn: '重试连接',
    envDetachedBanner: '已断开当前环境，你可以切换到其他环境或连接一个新环境。',

    // Connect Wizard
    connectTitle: '连接你的 Cadence 环境',
    connectSubtitle: '支持本机 Linux、远端 SSH 服务器或本机虚拟机。不熟悉命令直接点上方蓝色按钮，AI 会用选择题一步步帮你排查并连好。',
    connectServerLabel: '选择服务器（不确定可留空，交给 AI 引导）',
    connectOptLocal: '本机电脑 (local)',
    connectOptManual: '手动输入服务器 / 虚拟机地址（或留空让 AI 引导）...',
    connectHostPlaceholder: '输入服务器名称或 user@IP（例如 eda-server 或虚拟机 IP）',
    connectDirLabel: 'Cadence 工程目录（包含 cds.lib，不清楚可留空）',
    connectDirPlaceholder: '例如 /home/你的用户名/project（留空让 AI 自动查找）',
    connectAskAi: '让 AI 一步步带我连好',
    connectDirect: '直接连接',
    connectSentChat: '已发送给 Virtuoso 助手，请在左侧「对话」中跟着 AI 的引导操作。',
    connectNeedChatTitle: '请先在下方对话输入框发送一条消息以启动本次会话',
    connectNeedChatHint: '点击下方按钮复制引导语，直接粘贴到下方输入框按回车即可：',
    connectCopyPrompt: '复制引导语',
    connectCopied: '已复制，请粘贴到下方输入框发送',
    connectHelpToggle: '我只有服务器/虚拟机密码，或者完全不懂 SSH 怎么办？',
    connectHelpBody: '不用自己折腾命令！直接点「让 AI 一步步带我连好」，AI 会问你用的是本机、远端服务器还是虚拟机，并在需要时给出只需复制一次的免密配置步骤，绝不会在聊天里索要你的密码。',

    // Headless / Disconnected states
    headlessTitle: '当前处于后台模式（尚未开启图形画面）',
    headlessHint: '后台模式仍可运行仿真与查看波形。如果你想实时观看 Virtuoso 原理图/版图并手工接管编辑，点击下方按钮一键开启图形界面即可。',
    noDaemonTitle: '尚未连接到 Cadence 工程',
    noDaemonHint: '请在下方选择服务器并连接，或在聊天框直接告诉 AI 你想连接的服务器与工程。',
    vncConnecting: '正在连接 Cadence Virtuoso 实时画面...',
    vncDisconnected: 'Virtuoso 实时画面已断开',
    vncReconnectBtn: '重新连接画面',
    watchOverlayHint: '只读浏览 · 可直接缩放或点击选中器件问 AI（需改图点右上角「我来编辑」）',
    watchClickToast: '当前是只读浏览模式，如需修改电路请点击右上角「我来编辑」：',
    watchTakeOverNow: '开始编辑',

    // Human Takeover banner & Cadence shortcuts toolbar
    humanBannerText: '已切换为人工编辑模式（AI 写入已自动暂停，放心在画布上操作）',
    humanNotifyCheck: '交还后让 AI 自动检查我的改动',
    cadenceCheckSave: '检查并保存',
    cadenceFit: '居中全显 (f)',
    cadenceUndo: '撤销 (u)',
    cadenceLibMgr: '库管理器',
    cadenceFsEscHint: '全屏提示：按 Esc 会退出全屏；取消 Cadence 命令请按 Ctrl+[ 或右键。',
    cadenceActionSaved: (n) => `已保存 ${n || 1} 个已修改的电路视图`,
    cadenceActionDone: '操作已执行',

    // Unsaved edits handback modal/banner
    unsavedTitle: '检测到 Virtuoso 中还有未保存的修改',
    unsavedHint: '建议直接点击「保存并交还给 AI」，系统会自动在 Cadence 中检查并保存你的修改后再交还控制权。',
    btnSaveAndHandBack: '保存并交还给 AI',
    btnDiscardAndHandBack: '放弃未保存修改并交还',

    // Draft (Scratch) management
    btnDraftDiff: '查看改动',
    btnDraftCommit: '保存回正式库',
    btnDraftDiscard: '放弃草稿',
    draftDiffTitle: '草稿副本改动对比',
    draftNoChanges: '当前草稿与正式库完全一致，暂无改动。',
    draftCommitConfirmTitle: '确认保存到正式库？',
    draftCommitConfirmBody: '将把当前草稿副本中验证过的修改正式写入原设计库。此操作会更新正式库文件。',
    draftDiscardConfirmTitle: '确认放弃本次草稿？',
    draftDiscardConfirmBody: '将删除当前草稿副本中的所有未提交修改，原设计库不会受到任何影响。',
    btnConfirmSave: '确认写入正式库',
    btnConfirmDiscard: '确认放弃草稿',
    btnCancel: '取消',
    draftSavedOk: '已成功保存回正式库！',
    draftDiscardedOk: '已放弃草稿副本，原设计库未改动。',
    diffParamsSection: '器件参数变动',
    diffViewsSection: '原理图 / 版图结构变动',
    snapSectionTitle: '拓扑探索快照（草稿内多版本随时回退）',
    snapLabelPlaceholder: '快照名（如 miller-comp，可留空自动编号）',
    snapNotePlaceholder: '备注指标（如 UGBW=120MHz, PM=62°）',
    snapSaveBtn: '存为快照',
    snapRestoreBtn: '恢复到此版本',
    snapRestoreConfirm: (name) => `确认把当前草稿恢复到快照「${name}」？（不会删除其他已存快照，未存盘的当前修改会被替换）`,
    snapActiveBadge: '当前版本',
    snapSavedOk: (name) => `已保存快照「${name}」`,
    snapRestoredOk: (name) => `已恢复到快照「${name}」，画布已同步更新`,
    snapEmpty: '暂无快照（点击上方可为当前拓扑打一个检查点）',
    snapUnsupported: '远端服务版本较旧，升级后即可启用草稿内多版本快照。',

    // Parallel Candidate Branches & Selective Commit (P2.2)
    branchSectionTitle: '并行方案分支（多拓扑独立探索）',
    branchNamePlaceholder: '新分支名（如 folded-v2）',
    branchNotePlaceholder: '备注方案特点（可选）',
    branchCreateBtn: '新建并切换',
    branchSwitchBtn: '切换',
    branchCompareBtn: '对比当前',
    branchActiveBadge: '当前分支',
    branchCreatedOk: (name) => `已创建分支「${name}」`,
    branchSwitchedOk: (name) => `已切换到分支「${name}」，画布已同步`,
    branchIdentical: '两个分支的电路与参数完全一致。',
    branchCompareTitle: (a, b) => `分支对比：${a} ↔ ${b}`,
    branchUnsupported: '远端服务版本较旧，升级后即可启用并行方案分支。',
    selectiveSelectAll: '全选',
    selectiveKeepScratch: '提交后保留草稿中的其余单元（--keep）',
    selectiveCommitBtn: (n) => `仅保存所选 (${n}) 到正式库`,
    selectiveSavedOk: (n) => `已选择性提交 ${n} 个视图回正式库，其余草稿保留。`,

    // Structured Review Cards (P1.3)
    cardBadge: '评审卡片',
    cardOpenVirtuoso: '在 Virtuoso 中打开',
    cardSpecTarget: '目标指标',
    cardSpecMeasured: '实测值',
    cardSpecMargin: '裕量',
    cardClickDeviceHint: '点击器件名可直接在 Virtuoso 画布中高亮定位',
    cardNotesTitle: '工程说明与风险提示',
    cardStatusPass: '通过',
    cardStatusWarn: '需关注',
    cardStatusFail: '未达标',
    cardStatusInfo: '信息',
    badgeSchematic: '原理图',

    // Multi-Project Named Workspaces (Scheme A)
    projMenuHeader: '当前环境内的独立项目工作区',
    projNone: '未选项目',
    projNewBtn: '+ 新建隔离项目工作区...',
    projLabel: '设计项目',
    projDraftTag: '草稿中',
    projIdleTag: '已提交',
    projModalTitle: '新建独立项目工作区',
    projModalHint: '在同一 Cadence 环境与工艺库下新建完全隔离的设计库、草稿库与项目文件夹，秒切不重启 Virtuoso。',
    projNameLabel: '项目名称（英文/数字，如 ota_65n、bandgap_v1）',
    projNamePlaceholder: '例如 ota_65n',
    projTechLabel: '绑定工艺库（PDK，可选）',
    projTechAuto: '暂不指定（或由 AI 选择）',
    projLibLabel: 'Cadence 正式库名（留空则自动与项目同名）',
    projLibPlaceholder: '例如 OTA_65N（可选）',
    projCreateConfirm: '创建并切换到此项目',
    projSwitchedToast: (name) => `已热切换到项目「${name}」（无需重启 Virtuoso）`,
    projCreatedToast: (name) => `已创建独立项目「${name}」并就绪`,

    // Library Manager drawer
    libBrowserTitle: '工程库与工艺库浏览（Library Manager）',
    libSearchPlaceholder: '搜索单元名称（如 amp、inv、nch）...',
    libGroupScratch: '当前草稿副本（正在编辑）',
    libGroupUser: '设计库（你的电路）',
    libGroupPdk: '已挂载工艺库（PDK）',
    libGroupBuiltin: 'Cadence 内置基础库',
    libEmptyCells: '该库中暂无单元',
    libPickPrompt: '请在左侧选择一个库以查看其中的电路单元与视图',
    libOpening: '正在在 Virtuoso 中打开...',
    libViewSchematic: '原理图',
    libViewLayout: '版图',
    libViewSymbol: '符号',

    // Doctor (Health Check) modal
    doctorTitle: 'Cadence 运行环境体检',
    doctorAllGood: '核心环境正常，可以正常进行电路设计、仿真与实时画布协作。',
    doctorHasWarn: '核心功能可用，以下带提示项可按需补齐：',
    doctorItemVirtuoso: 'Cadence Virtuoso 主程序',
    doctorItemSpectre: 'Spectre 电路仿真器',
    doctorItemStrmout: 'GDS 版图导出（strmout）',
    doctorItemDisplay: '实时图形显示服务（VNC）',
    doctorItemWm: '窗口最大化管理（Fluxbox）',
    doctorItemPillow: '波形图渲染引擎（Pillow）',
    doctorItemKlayout: '版图静态渲染（KLayout）',
    doctorItemDrc: '版图规则检查（DRC）',
    doctorItemLvs: '版图原理图一致性（LVS）',
    doctorItemPex: '寄生参数提取（PEX）',
    doctorOk: '就绪',
    doctorOptional: '未配置（可选）',
    doctorLocalFallback: '远端未装（将自动回退本机渲染）',
    doctorMissing: '未检测到',
    doctorRefresh: '重新体检',

    // Empty stage & starter cards
    emptyWaitingTitle: 'Cadence 画布已就绪，等待设计结果',
    emptyWaitingHint: '直接用自然语言告诉 AI 你想设计的电路、需要改的参数或想跑的仿真；原理图、版图与交互式波形都会自动出现在这里。',
    starterTitle: '试试直接对 AI 说：',
    starters: [
      {
        title: '查看当前工程与工艺库',
        prompt: '请帮我看看当前工程里有哪些已挂载的工艺库（PDK）和现有电路，用通俗的话列出并打开一张原理图给我看。',
      },
      {
        title: '设计一阶低通滤波器并看波特图',
        prompt: '请帮我搭一个截止频率 10 MHz 的 RC 低通滤波器原理图，跑交流频响仿真（100 kHz 到 1 GHz），把波特图推到画布上并告诉我 -3 dB 带宽和相位。',
      },
      {
        title: '搭建 CMOS 反相器全链路（原理图 + 仿真 + 版图）',
        prompt: '请用当前可用的 MOS 工艺库帮我设计一个 CMOS 反相器，先建原理图并跑直流传输特性与瞬态仿真，再画对应版图并在实时画布上展示给我看。',
      },
    ],

    // Timeline & Wave Viewer
    timelineLabel: '图表与切图：',
    timelineLive: 'Virtuoso 实时画面',
    waveLoading: '正在加载交互式波形数据...',
    waveUnavailable: '交互式波形暂不可用',
    waveViewPng: '查看静态图片',
    waveModeBode: '波特图',
    waveModeDb: '幅频 dB',
    waveModePhase: '相频',
    waveModeLin: '线性',
    waveLogX: '对数横轴',
    waveLinX: '线性横轴',
    waveLogY: '对数纵轴',
    waveLinY: '线性纵轴',
    waveLight: '浅色纸面',
    waveDark: '深色护眼',
    waveResetZoom: '重置缩放',
    waveClearCursors: '清除光标',
    waveExportPng: '保存 PNG',
    waveExportCsv: '导出 CSV',
    wavePngToggle: '原图',
    waveInteractiveToggle: '交互波形',
    waveHintBar: '悬停读数 · 单击放置 A/B 双光标测差值 · 拖拽框选缩放 · 双击复原',
    waveYMag: '增益幅值 (dB)',
    waveYPhase: '相位 (deg)',
    waveYVolt: '电压 (V)',
    waveYCurr: '电流 (A)',
    waveYPower: '功率 (W)',
    waveYAmp: '信号幅值',
    waveXFreq: '频率 (Hz)',
    waveXTime: '时间 (s)',
    versionOutdatedBanner: '远端 Cadence 连接服务版本较旧，部分实时画布/保存功能受限。',
    versionMismatchBanner: (c, d) => `本机插件 (${c}) 与远端服务 (${d}) 版本不一致，建议同步更新。`,
    simStateRunning: '仿真中',
    simStateQueued: '排队中',
    simStateDone: '已完成',
    simStateFailed: '失败',

    // Interactive Design Review
    btnAskSelection: '问选中',
    btnAskSelectionTitle: '读取 Virtuoso 当前选中的器件/连线，直接向 AI 提问',
    btnAskRegion: '框选问答',
    btnAskRegionActive: '退出框选',
    btnAskRegionTitle: '在版图、原理图或实时画布上拖拽框选局部区域向 AI 提问',
    btnClearHighlights: '清除高亮',
    btnAskWaveSlice: '问此区间',
    btnAskWaveSliceTitle: '截取当前光标 A-B 或缩放区间波形与精确数据，直接向 AI 提问',
    reviewModeSelection: '选中即问',
    reviewModeRegion: '区域问答',
    reviewModeVncRegion: '画布框选',
    reviewModeWaveform: '波形区间',
    reviewModeCrossprobe: '跨视图联动',
    reviewPlaceholder: '输入你想问 AI 的电路/版图/波形问题，按 Enter 发送...',
    reviewSend: '发送给 AI',
    reviewSending: '发送中...',
    reviewSentToast: '已附带结构化数据与局部高清切图发送给 AI，请查看对话回复',
    reviewNoSelection: '当前 Virtuoso 画面未选中对象（可先点击「我来操作」点选器件，或直接点「框选问答」拖框提问）',
    reviewRegionHint: '拖拽框选想要提问的局部区域（按 Esc 取消）',
    reviewQueryingRegion: '正在识别框选区域内的 OA 器件、网络与版图层...',
    reviewCrossProbeBtn: '跨视图联动',
    reviewJumpSchematic: '看原理图',
    reviewJumpLayout: '看版图',
    reviewHighlightCount: (n) => `${n} 处 AI 高亮`,
    reviewQuickSelection: [
      '分析选中器件的尺寸、连接与 DC 工作点',
      '检查匹配、对称性与寄生影响',
      '如何调整尺寸以提升裕量？',
    ],
    reviewQuickRegion: [
      '解释这个区域的版图结构与信号连接',
      '检查这里有无匹配/对称/DRC 隐患',
      '这里能压缩面积或降低寄生吗？',
    ],
    reviewQuickWaveform: [
      '分析这段区间的响应原因与主极点/过冲',
      '这段建立时间或相位表现如何改进？',
      '对比设计目标评估这段区间的裕量',
    ],
    reviewQuickCrossprobe: [
      '核查原理图与版图拆分单元的匹配一致性',
      '分析这个器件的寄生与工作点裕量',
    ],
    selPillPrefix: '已选中',
    selPillAskBtn: '问 AI',
    reviewHandBackLabel: '发送后自动交还控制权给 AI（允许 AI 直接修改电路）',
    reviewSaveHandBackSend: '保存修改并交还给 AI 发送',
    reviewUnsavedHandBackHint: '检测到 Virtuoso 有未保存的手工修改，保存后再交还给 AI 即可直接执行。',
  },

  en: {
    convViewLabel: 'Live Stage',
    sidebarTabTitle: 'Virtuoso Live',
    sidebarGuideTitle: 'Cadence Live Stage',
    sidebarGuideDesc: 'Watch AI edits live in Cadence Virtuoso, inspect interactive Bode/waveforms, or take over with one click.',
    sessionPanelTitle: 'Cadence Virtuoso',
    simActivitiesTitle: 'Circuit Simulations',

    statusVhMissing: 'Local connector unavailable',
    statusGuiReady: 'Virtuoso GUI Ready',
    statusHeadless: 'Background Mode (No GUI)',
    statusDisconnected: 'Not Connected',
    badgeHuman: 'Editing',
    badgeAgent: 'AI Active',
    badgeLiveWatch: 'Read-Only · Click to Ask',
    badgeStageWave: 'Wave & Layout',
    badgeHumanFull: 'Human Edit · Writable',

    labelProject: 'Project',
    labelDraft: 'Draft Copy',
    labelCurrentView: 'Active View',
    labelActiveSims: 'Active Sims',
    draftProtected: 'Protected (source safe)',
    draftNone: 'Read-only (no edits yet)',
    activeSimsCount: (n) => `${n} running`,
    btnSideStage: 'Split Canvas',
    btnSplitSide: 'Split Side',
    btnSwitchTarget: 'Switch Project',
    btnClose: 'Close',
    btnTakeOver: 'Edit in Virtuoso',
    btnHandBack: 'Finish Edit · Hand Back',
    btnFit: 'Fit (f)',
    btnFollowOn: 'Auto-Follow: On',
    btnFollowOff: 'Auto-Follow: Off',
    btnLibs: 'Libraries',
    btnDoctor: 'Health Check',
    btnFullscreen: 'Fullscreen',
    btnExitFs: 'Exit FS',
    btnReconnect: 'Reconnect',
    btnOpenGui: 'Enable Virtuoso GUI',
    btnUpgradeAi: 'Ask AI to Sync Remote Service',

    segAuto: 'Auto',
    segVirtuoso: 'Live Canvas',
    segSnaps: 'Waves & Views',

    presetNotice: 'Tip: You are not in the "Virtuoso Engineer" preset, so AI cannot sync with Live Stage. Switch preset at the top-left.',

    // Environment Switcher & Lifecycle
    envDisconnected: 'Not Connected',
    envMenuSaved: 'Saved Environments',
    envMenuNoSaved: 'No saved environments yet',
    envMenuNewAi: 'Connect New Environment (Guided by AI)',
    envMenuManual: 'Enter server / path manually...',
    envMenuDetach: 'Disconnect This Session',
    envMenuStopDaemon: 'Stop Remote Virtuoso (Release License)',
    envDeleteBtn: 'Remove',
    envDeleteConfirm: (name) => `Remove local bookmark "${name}"? (Remote design files are untouched.)`,
    envStopConfirmTitle: 'Stop Remote Virtuoso Service?',
    envStopConfirmBody: 'This will gracefully stop the remote Virtuoso session and release its Cadence license. Make sure edits are saved first.',
    envStopConfirmBtn: 'Confirm Stop & Release',
    envManualToggle: 'I know the server & directory — connect manually',
    envSavedTitle: 'Or switch to a saved environment:',
    envOfflineNotice: (name) => `Previous environment "${name}" is currently unreachable (server offline, VPN disconnected, or service stopped).`,
    envRetryBtn: 'Retry',
    envDetachedBanner: 'Disconnected from the previous environment. Pick another environment or set up a new one below.',

    connectTitle: 'Connect Your Cadence Environment',
    connectSubtitle: 'Works with local Linux, remote SSH servers, or local VMs. Click the primary button above and AI will walk you through with simple choices.',
    connectServerLabel: 'Server (leave blank if unsure — AI will guide you)',
    connectOptLocal: 'This Computer (local)',
    connectOptManual: 'Enter server / VM address manually (or leave blank)...',
    connectHostPlaceholder: 'Server alias or user@IP (e.g. eda-server or VM IP)',
    connectDirLabel: 'Cadence Project Directory (with cds.lib, optional)',
    connectDirPlaceholder: 'e.g. /home/user/project (leave blank for AI to find)',
    connectAskAi: 'Guided Setup with AI',
    connectDirect: 'Connect Directly',
    connectSentChat: 'Sent to Virtuoso Engineer — follow the guided setup in Chat.',
    connectNeedChatTitle: 'Send one message in Chat first to start this session',
    connectNeedChatHint: 'Copy the starter prompt below and paste it into the chat box:',
    connectCopyPrompt: 'Copy Prompt',
    connectCopied: 'Copied! Paste into the chat box below and press Enter.',
    connectHelpToggle: 'Only have a password or new to SSH / VMs?',
    connectHelpBody: 'No manual setup needed. Click "Guided Setup with AI" — AI will ask whether you use local Linux, a remote server, or a local VM and walk you through one-time key login without ever asking for your password in chat.',

    headlessTitle: 'Running in Background Mode (GUI Off)',
    headlessHint: 'Simulations and waveforms still work. Click below to start the interactive Cadence Virtuoso GUI canvas.',
    noDaemonTitle: 'Not Connected to a Cadence Project',
    noDaemonHint: 'Select a server below to connect, or ask AI in Chat to connect your project.',
    vncConnecting: 'Connecting to Cadence Virtuoso Live Canvas...',
    vncDisconnected: 'Virtuoso Live Canvas Disconnected',
    vncReconnectBtn: 'Reconnect Canvas',
    watchOverlayHint: 'Read-Only Browse · Zoom or click any device to ask AI (click "Edit in Virtuoso" to edit)',
    watchClickToast: 'Read-only browse mode. Click "Edit in Virtuoso" to modify the circuit:',
    watchTakeOverNow: 'Edit Now',

    humanBannerText: 'Human editing active (AI writes are safely paused)',
    humanNotifyCheck: 'Let AI review my edits on handback',
    cadenceCheckSave: 'Check & Save',
    cadenceFit: 'Fit (f)',
    cadenceUndo: 'Undo (u)',
    cadenceLibMgr: 'Library Manager',
    cadenceFsEscHint: 'Fullscreen tip: Esc exits browser fullscreen; press Ctrl+[ or right-click to cancel Cadence commands.',
    cadenceActionSaved: (n) => `Saved ${n || 1} modified view(s)`,
    cadenceActionDone: 'Action completed',

    unsavedTitle: 'Unsaved Edits Detected in Virtuoso',
    unsavedHint: 'Click "Save & Hand Back" to automatically run Check & Save in Virtuoso before returning control to AI.',
    btnSaveAndHandBack: 'Save & Hand Back to AI',
    btnDiscardAndHandBack: 'Discard Unsaved & Hand Back',

    btnDraftDiff: 'View Changes',
    btnDraftCommit: 'Save to Formal Lib',
    btnDraftDiscard: 'Discard Draft',
    draftDiffTitle: 'Draft Copy Changes',
    draftNoChanges: 'No differences between the draft copy and formal library.',
    draftCommitConfirmTitle: 'Save Changes to Formal Library?',
    draftCommitConfirmBody: 'Verified edits in your draft copy will be written to the original design library.',
    draftDiscardConfirmTitle: 'Discard Draft Copy?',
    draftDiscardConfirmBody: 'All uncommitted draft edits will be deleted. Your original design library stays untouched.',
    btnConfirmSave: 'Confirm Save',
    btnConfirmDiscard: 'Confirm Discard',
    btnCancel: 'Cancel',
    draftSavedOk: 'Saved back to formal library!',
    draftDiscardedOk: 'Draft discarded; original library untouched.',
    diffParamsSection: 'Parameter Changes',
    diffViewsSection: 'Schematic / Layout Structural Changes',
    snapSectionTitle: 'Topology Checkpoints (Multi-Step Restore in Draft)',
    snapLabelPlaceholder: 'Label (e.g. miller-comp, optional)',
    snapNotePlaceholder: 'Note / metrics (e.g. UGBW=120MHz, PM=62deg)',
    snapSaveBtn: 'Save Checkpoint',
    snapRestoreBtn: 'Restore',
    snapRestoreConfirm: (name) => `Restore active draft to checkpoint "${name}"? (Other checkpoints stay intact; unsaved changes since the last checkpoint will be replaced.)`,
    snapActiveBadge: 'Active',
    snapSavedOk: (name) => `Saved checkpoint "${name}"`,
    snapRestoredOk: (name) => `Restored checkpoint "${name}" — canvas synced`,
    snapEmpty: 'No checkpoints yet — save one above before trying a new topology.',
    snapUnsupported: 'Remote service is older; upgrade to enable multi-step Scratch checkpoints.',

    // Parallel Candidate Branches & Selective Commit (P2.2)
    branchSectionTitle: 'Candidate Branches (Parallel Topology Exploration)',
    branchNamePlaceholder: 'New branch name (e.g. folded-v2)',
    branchNotePlaceholder: 'Notes (optional)',
    branchCreateBtn: 'Branch & Switch',
    branchSwitchBtn: 'Switch',
    branchCompareBtn: 'Compare',
    branchActiveBadge: 'Active',
    branchCreatedOk: (name) => `Created branch "${name}"`,
    branchSwitchedOk: (name) => `Switched to branch "${name}" — canvas synced`,
    branchIdentical: 'Both branches have identical cells and parameters.',
    branchCompareTitle: (a, b) => `Branch Compare: ${a} vs ${b}`,
    branchUnsupported: 'Remote service is older; upgrade to enable parallel Scratch branches.',
    selectiveSelectAll: 'Select All',
    selectiveKeepScratch: 'Keep remaining cells in draft (--keep)',
    selectiveCommitBtn: (n) => `Commit Selected (${n}) to Source`,
    selectiveSavedOk: (n) => `Committed ${n} selected view(s) to source; remaining draft preserved.`,

    // Structured Review Cards (P1.3)
    cardBadge: 'Review Card',
    cardOpenVirtuoso: 'Open in Virtuoso',
    cardSpecTarget: 'Target',
    cardSpecMeasured: 'Measured',
    cardSpecMargin: 'Margin',
    cardClickDeviceHint: 'Click any device name to highlight it live in Virtuoso',
    cardNotesTitle: 'Engineering Notes & Disclosures',
    cardStatusPass: 'PASS',
    cardStatusWarn: 'MARGIN',
    cardStatusFail: 'FAIL',
    cardStatusInfo: 'INFO',
    badgeSchematic: 'Schematic',

    // Multi-Project Named Workspaces (Scheme A)
    projMenuHeader: 'Isolated Project Workspaces in This Environment',
    projNone: 'No Project',
    projNewBtn: '+ New Isolated Project Workspace...',
    projLabel: 'Design Project',
    projDraftTag: 'Draft',
    projIdleTag: 'Clean',
    projModalTitle: 'New Isolated Project Workspace',
    projModalHint: 'Creates a dedicated Cadence library, isolated Scratch copy, and projects/<name>/ directory in the same Virtuoso session with instant hot-switching.',
    projNameLabel: 'Project Name (alphanumeric, e.g. ota_65n, bandgap_v1)',
    projNamePlaceholder: 'e.g. ota_65n',
    projTechLabel: 'Technology / PDK Library (optional)',
    projTechAuto: 'None / decide later',
    projLibLabel: 'Formal OA Library Name (defaults to project name)',
    projLibPlaceholder: 'e.g. OTA_65N (optional)',
    projCreateConfirm: 'Create & Switch Project',
    projSwitchedToast: (name) => `Hot-switched to project "${name}" (no Virtuoso restart)`,
    projCreatedToast: (name) => `Created isolated project "${name}"`,

    libBrowserTitle: 'Library Manager Browser',
    libSearchPlaceholder: 'Search cell name (e.g. amp, inv, nch)...',
    libGroupScratch: 'Active Draft Copy',
    libGroupUser: 'Design Libraries',
    libGroupPdk: 'Technology / PDK Libraries',
    libGroupBuiltin: 'Cadence Built-in Libraries',
    libEmptyCells: 'No cells in this library',
    libPickPrompt: 'Pick a library on the left to browse its cells and views',
    libOpening: 'Opening in Virtuoso...',
    libViewSchematic: 'Schematic',
    libViewLayout: 'Layout',
    libViewSymbol: 'Symbol',

    doctorTitle: 'Cadence Environment Health Check',
    doctorAllGood: 'Core environment is healthy for schematic, layout, simulation, and live canvas.',
    doctorHasWarn: 'Core features work; optional items noted below:',
    doctorItemVirtuoso: 'Cadence Virtuoso',
    doctorItemSpectre: 'Spectre Simulator',
    doctorItemStrmout: 'GDS Export (strmout)',
    doctorItemDisplay: 'Live Display Server (VNC)',
    doctorItemWm: 'Fullscreen Window Manager',
    doctorItemPillow: 'Waveform Renderer (Pillow)',
    doctorItemKlayout: 'Layout Renderer (KLayout)',
    doctorItemDrc: 'Design Rule Check (DRC)',
    doctorItemLvs: 'Layout vs Schematic (LVS)',
    doctorItemPex: 'Parasitic Extraction (PEX)',
    doctorOk: 'Ready',
    doctorOptional: 'Not configured (optional)',
    doctorLocalFallback: 'Missing remotely (uses local fallback)',
    doctorMissing: 'Missing',
    doctorRefresh: 'Re-check',

    emptyWaitingTitle: 'Cadence Canvas Ready',
    emptyWaitingHint: 'Describe the circuit you want to design, tune, or simulate in Chat. Schematics, layouts, and interactive waveforms will appear here automatically.',
    starterTitle: 'Try asking AI:',
    starters: [
      {
        title: 'Inspect available PDKs & circuits',
        prompt: 'Check which PDK/technology libraries and design cells are available in this project, summarize them plainly, and open a schematic on Live Stage.',
      },
      {
        title: 'Design a 10 MHz RC low-pass filter',
        prompt: 'Build a 10 MHz RC low-pass filter schematic, run an AC sweep (100 kHz to 1 GHz), push the Bode plot to Live Stage, and report the -3 dB bandwidth and phase.',
      },
      {
        title: 'Build a CMOS inverter (Schematic + Sim + Layout)',
        prompt: 'Design a CMOS inverter using the available PDK: create the schematic, run DC/transient Spectre simulation, build the layout with PDK PCells, and show it on Live Stage.',
      },
    ],

    timelineLabel: 'Charts & Views:',
    timelineLive: 'Live Virtuoso',
    waveLoading: 'Loading interactive waveform...',
    waveUnavailable: 'Interactive waveform unavailable',
    waveViewPng: 'View PNG Snapshot',
    waveModeBode: 'Bode',
    waveModeDb: 'dB',
    waveModePhase: 'Phase',
    waveModeLin: 'Linear',
    waveLogX: 'Log X',
    waveLinX: 'Lin X',
    waveLogY: 'Log Y',
    waveLinY: 'Lin Y',
    waveLight: 'Light',
    waveDark: 'Dark',
    waveResetZoom: 'Reset Zoom',
    waveClearCursors: 'Clear A/B',
    waveExportPng: 'Save PNG',
    waveExportCsv: 'Export CSV',
    wavePngToggle: 'PNG',
    waveInteractiveToggle: 'Interactive',
    waveHintBar: 'Hover crosshair · Click A/B cursors · Drag zoom · Double-click reset',
    waveYMag: 'Magnitude (dB)',
    waveYPhase: 'Phase (deg)',
    waveYVolt: 'Voltage (V)',
    waveYCurr: 'Current (A)',
    waveYPower: 'Power (W)',
    waveYAmp: 'Amplitude',
    waveXFreq: 'Frequency (Hz)',
    waveXTime: 'Time (s)',
    versionOutdatedBanner: 'Remote Cadence service is outdated; some Live Stage / save features may be limited.',
    versionMismatchBanner: (c, d) => `Client (${c}) and remote service (${d}) versions differ; syncing is recommended.`,
    simStateRunning: 'Running',
    simStateQueued: 'Queued',
    simStateDone: 'Done',
    simStateFailed: 'Failed',

    // Interactive Design Review
    btnAskSelection: 'Ask Selection',
    btnAskSelectionTitle: 'Read currently selected objects in Virtuoso and ask AI',
    btnAskRegion: 'Ask Region',
    btnAskRegionActive: 'Exit Box',
    btnAskRegionTitle: 'Drag a box on a layout, schematic, or live canvas to ask AI',
    btnClearHighlights: 'Clear HL',
    btnAskWaveSlice: 'Ask Slice',
    btnAskWaveSliceTitle: 'Send active A-B cursor or zoomed waveform slice + stats to AI',
    reviewModeSelection: 'Ask Selection',
    reviewModeRegion: 'Ask Region',
    reviewModeVncRegion: 'Canvas Box',
    reviewModeWaveform: 'Wave Slice',
    reviewModeCrossprobe: 'Cross-Probe',
    reviewPlaceholder: 'Ask AI about the selected devices, region, or waveform (Enter to send)...',
    reviewSend: 'Ask AI',
    reviewSending: 'Sending...',
    reviewSentToast: 'Sent structured context & high-DPI crop to AI — check Chat for reply',
    reviewNoSelection: 'Nothing selected in Virtuoso yet (click Take Over to select a device, or use Ask Region to drag a box)',
    reviewRegionHint: 'Drag a box over the region you want to ask about (Esc to cancel)',
    reviewQueryingRegion: 'Querying OA instances, nets, and layers inside selected box...',
    reviewCrossProbeBtn: 'Cross-Probe',
    reviewJumpSchematic: 'Schematic',
    reviewJumpLayout: 'Layout',
    reviewHighlightCount: (n) => `${n} AI highlight(s)`,
    reviewQuickSelection: [
      'Explain sizing, nets, and DC OP of selected device(s)',
      'Check matching, symmetry, and parasitics',
      'How should I resize for better margin?',
    ],
    reviewQuickRegion: [
      'Explain the layout structure and routing in this region',
      'Check for matching, symmetry, or DRC concerns here',
      'Can this area be compacted or parasitics reduced?',
    ],
    reviewQuickWaveform: [
      'Explain the behavior, poles, or overshoot in this window',
      'How can I improve settling or phase margin here?',
      'Evaluate this slice against target specs',
    ],
    reviewQuickCrossprobe: [
      'Audit schematic-to-layout split matching for this device',
      'Check parasitics and saturation headroom',
    ],
    selPillPrefix: 'Selected',
    selPillAskBtn: 'Ask AI',
    reviewHandBackLabel: 'Hand control back to AI after sending (allows AI edits)',
    reviewSaveHandBackSend: 'Save, Hand Back & Send',
    reviewUnsavedHandBackHint: 'Unsaved manual edits detected in Virtuoso — save and hand back before sending.',
  },
};

export function getTranslator(lang = detectLang()) {
  const dict = MESSAGES[lang] || MESSAGES.zh;
  return { lang, t: dict };
}

/**
 * Translate opaque backend / SSH / Cadence errors into plain designer-friendly explanations.
 */
export function translateError(raw, lang = detectLang()) {
  const text = String(raw || '').trim();
  if (!text) return '';
  const low = text.toLowerCase();
  const zh = lang === 'zh';

  if (low.includes('run vh connect') || low.includes('run vh daemon start')) {
    return zh
      ? '尚未连接到 Cadence 工程，请先选择服务器并连接。'
      : 'Not connected to a Cadence project yet. Select a server to connect.';
  }
  if (low.includes('permission denied') || low.includes('publickey') || low.includes('authentication failed')) {
    return zh
      ? '服务器登录认证失败（未配置免密登录）。请确认本机已配置该服务器的 SSH 密钥登录，或让 AI 协助排查。'
      : 'SSH authentication failed. Ensure key-based SSH login is configured for this server.';
  }
  if (low.includes('could not resolve hostname') || low.includes('name or service not known')) {
    return zh
      ? '找不到该服务器地址，请检查服务器名称/IP 是否拼写正确，或网络/VPN 是否已连接。'
      : 'Cannot resolve server hostname. Check the server alias/IP and VPN/network.';
  }
  if (low.includes('connection refused') || low.includes('no route to host') || low.includes('operation timed out') || low.includes('timed out')) {
    return zh
      ? '连接服务器超时或被拒绝，请检查网络连接、VPN 或远端 Cadence 服务是否仍在运行。'
      : 'Connection timed out or refused. Check network/VPN and whether the remote service is running.';
  }
  if (low.includes('headless mode') || low.includes('--display gui')) {
    return zh
      ? '当前 Cadence 运行在后台模式（未开启图形画面），点击「开启 Virtuoso 图形界面」即可切换。'
      : 'Virtuoso is running in headless mode. Click "Enable Virtuoso GUI" to switch.';
  }
  if (low.includes('unsaved gui edits')) {
    return zh
      ? 'Virtuoso 中还有未保存的手工修改，请选择「保存并交还给 AI」或「放弃未保存修改」。'
      : 'Unsaved edits remain in Virtuoso. Choose "Save & Hand Back" or "Discard Unsaved".';
  }
  if (low.includes('human control mode') || low.includes('human mode is already held')) {
    return zh
      ? '当前正处于人工编辑模式，AI 写入已暂停；编辑完成后点击「交还给 AI」即可继续。'
      : 'Human control is active and AI writes are paused. Click "Hand Back" when finished.';
  }
  if (low.includes('virtuoso license slot in use') || low.includes('still holds the slot')) {
    return zh
      ? '当前账号已有一个 Virtuoso 实例正在占用许可证槽位，请先等待释放或关闭重复会话。'
      : 'Another Virtuoso session already holds the license slot for this account.';
  }
  if (low.includes('different project directory')) {
    return zh
      ? '远端工程路径与服务器当前运行的工程目录不一致，请检查所填工程路径。'
      : 'Remote server returned a different project directory than requested.';
  }
  if (low.includes('klayout') || low.includes('install the snap extra')) {
    return zh
      ? '当前缺少版图静态渲染组件（KLayout）。实时画布仍可正常查看版图；如需高清静态版图切图，可让 AI 帮忙补齐 KLayout。'
      : 'KLayout layout renderer is not installed. You can still view layouts live in Virtuoso GUI.';
  }
  if (low.includes('vh command not found') || low.includes('python 3.11+ not found')) {
    return zh
      ? '未检测到本地 Python 3.11+ 运行环境，无法启动连接桥接组件。'
      : 'Python 3.11+ was not found for the bundled Virtuoso connector.';
  }
  if (low.includes('close ') && low.includes('first')) {
    return zh
      ? '该电路视图正被打开占用，请先在 Virtuoso 中保存并关闭对应窗口后重试。'
      : 'This cellview is currently open/locked in Virtuoso. Save and close it first.';
  }
  if (low.includes('rfb security failure') || low.includes('connection lost') || low.includes('stream closed')) {
    return zh
      ? '实时画面连接已中断（可能因网络抖动或空闲超时），点击「重新连接画面」即可恢复。'
      : 'Live canvas stream disconnected. Click "Reconnect Canvas" to resume.';
  }
  return text;
}

/** Friendly display label for Spectre/OCEAN/DRC/LVS analysis names */
export function formatAnalysisLabel(analysis, lang = detectLang()) {
  const raw = String(analysis || '').trim();
  if (!raw) return '';
  const low = raw.toLowerCase();
  const zh = lang === 'zh';
  if (low.includes('stb')) return zh ? `环路稳定性分析 (${raw})` : `Stability (${raw})`;
  if (low.includes('.ac') || low.startsWith('ac')) return zh ? `交流频率响应 (${raw})` : `AC Response (${raw})`;
  if (low.includes('tran')) return zh ? `瞬态时域波形 (${raw})` : `Transient (${raw})`;
  if (low.includes('dcop') || low.includes('op')) return zh ? `直流工作点 (${raw})` : `DC Operating Point (${raw})`;
  if (low.includes('.dc') || low.startsWith('dc')) return zh ? `直流扫描 (${raw})` : `DC Sweep (${raw})`;
  if (low.includes('noise')) return zh ? `噪声分析 (${raw})` : `Noise (${raw})`;
  if (low.includes('sp')) return zh ? `S 参数分析 (${raw})` : `S-Parameter (${raw})`;
  return raw;
}

/** Friendly display label for simulation/verification activity rows */
export function formatJobTitle(job, lang = detectLang()) {
  const zh = lang === 'zh';
  const eng = String(job?.engine || 'spectre').toLowerCase();
  const rawName = String(job?.input_name || '').replace(/\.(scs|ocn|drc|lvs|pex|sh)$/i, '');
  const engLabel =
    eng === 'drc'
      ? zh ? 'DRC 规则检查' : 'DRC Check'
      : eng === 'lvs'
        ? zh ? 'LVS 一致性检查' : 'LVS Check'
        : eng === 'pex'
          ? zh ? '寄生参数提取' : 'PEX Extraction'
          : eng === 'ocean'
            ? zh ? 'OCEAN 仿真' : 'OCEAN Sim'
            : zh ? '电路仿真' : 'Spectre Sim';
  return rawName ? `${engLabel} · ${rawName}` : engLabel;
}

/** Friendly view label for Cadence views */
export function formatViewBadge(view, t) {
  const v = String(view || '').toLowerCase();
  if (v === 'schematic') return `${t.libViewSchematic} (schematic)`;
  if (v === 'layout') return `${t.libViewLayout} (layout)`;
  if (v === 'symbol') return `${t.libViewSymbol} (symbol)`;
  return view;
}

/** Infer physical unit & Y-axis label from signal names for linear/transient/DC curves */
export function inferLinearYAxis(traces, t) {
  const names = (traces || []).map((tr) => String(tr?.name || '').toLowerCase());
  if (names.length === 0) return { label: t.waveYAmp, unit: '' };
  const allCurr = names.every(
    (n) =>
      n.startsWith('i(') ||
      n.includes(':ids') ||
      n.includes(':id') ||
      n.includes(':is') ||
      n.includes(':in') ||
      n.endsWith(':p') ||
      n.endsWith(':m') ||
      /^i[_(:]/.test(n),
  );
  if (allCurr) return { label: t.waveYCurr, unit: 'A' };
  const allPow = names.every((n) => n.includes(':pwr') || n.startsWith('p(') || n.includes('power'));
  if (allPow) return { label: t.waveYPower, unit: 'W' };
  const anyCurr = names.some((n) => n.startsWith('i(') || n.includes(':ids') || n.endsWith(':p'));
  if (!anyCurr) return { label: t.waveYVolt, unit: 'V' };
  return { label: t.waveYAmp, unit: '' };
}
