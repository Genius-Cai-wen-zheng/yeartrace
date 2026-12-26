# WorkBuddy 集成依据与协议验证

核对日期为 2026-12-26。以下内容来自中文官方网站的正文和发布记录。官网[更新日志](https://www.workbuddy.cn/docs/workbuddy/Changelog)当时列出 5.14.1 灰度版，实际可用功能取决于客户端、账号、地区与管理员策略。本文区分官网描述、年迹实施方式和实际测试。普通用户请先读[使用教程](workbuddy.md)。

## 有哪些官方依据

| 核对项 | 官方原文入口与判断 | 年迹策略 |
| --- | --- | --- |
| Windows 与任务环境 | [Windows 安装指南](https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Installation-Win-Guide)写明 Windows 10 及以上、x64，不支持 7/8/8.1。[新建任务栏](https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Task-Bar)介绍本机任务的默认 Agent、仅问答及目标模式 | 使用 Windows 10/11 x64 本机 Agent 任务，独立工作目录。远程云桌面或手机无法据此保证能运行本机程序 |
| 个人技能的创建和分发 | [创建技能](https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Practice-Cases/Practice-Eight)描述意图和触发条件。[技能页](https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Skills-Market)说明自然语言安装仅搜索市场技能，自己准备的包走「添加技能 → 上传技能」。[FAQ 的数据迁移说明](https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/FAQ)指出本机 `~/.workbuddy/skills/` 的单个技能目录可压成 ZIP 迁移，且本机账号共用自定义技能 | 安装器复制 `skills/yeartrace/`，另生成 `YearTrace-Skill.zip`。直接复制为本项目的安装策略，实际客户端是否立即发现需要联调。官方上传路径作为备用 |
| 技能内容 | [项目配置](https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Project)描述开发项目下 `.codebuddy/skills/` 的每个独立目录包含 `SKILL.md`。[更新日志](https://www.workbuddy.cn/docs/workbuddy/Changelog) 4.24.2 记载优先采用 SKILL.md frontmatter 中的描述。[官方企业管理规范](https://www.workbuddy.cn/docs/enterprise/adminguide/Skill%E7%AE%A1%E7%90%86)的上传结构要求 `SKILL.md` 和 `manifest.yaml` | 技能包内含两者，名称均为 `yeartrace`。frontmatter 采用简短的 `name` 和 `description`，同时参考 [Agent Skills 格式](https://agentskills.io/specification)。企业后台可能另需审核、分类和可见性配置，未实际发布 |
| 安装连接器和 MCP 配置 | [WorkBuddy MCP 指南](https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/MCP-Guide)直接给出用户级 `~/.workbuddy/mcp.json`、项目级 `<项目目录>/.workbuddy/mcp.json`、`mcpServers` 及命令、参数、环境变量示例。该页源文档更新时间较早，为 2026-03-25。[更新日志](https://www.workbuddy.cn/docs/workbuddy/Changelog) 5.6.0 恢复编辑整份 mcp.json，5.12.0 记载整合插件入口。[连接器](https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Connector)介绍连接器页右上角「自定义连接器」和任务按需启用 | 默认合并上述用户配置，项目级可在安装时显式指定 `--mcp-config`。仅写入 `command`、`args`，保留其他服务。原文件旁可能产生含其他凭据的备份，不能转发。无需注册远端地址 |
| 可用传输 | WorkBuddy MCP 指南展示本地进程形式。[安全沙箱](https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Permission-Modes)列出 HTTP 类 MCP 的 http、remote 和 SSE。[企业连接器管理](https://www.workbuddy.cn/docs/enterprise/adminguide/Connector%E7%AE%A1%E7%90%86)以 `streamable_http` 展示企业网关。[连接器页引用的 WorkBuddy Code IDE MCP 说明](https://www.codebuddy.cn/docs/ide/User-guide/MCP)明确列出 `stdio`、`streamableHttp`、`sse`，同时限定其文档适用于 IDE 5.0+ | 年迹仅实现 stdio。办公客户端每个版本对远程类型字符串、回退策略、路径变量、工具查找及 JSON 字段的处理未独立验证。不要把 IDE 的 `~/.codebuddy/mcp.json` 直接当作办公端默认配置 |
| 命令行和运行环境 | [更新日志](https://www.workbuddy.cn/docs/workbuddy/Changelog) 4.6.3 提到 Python 和 Node.js 检测、一键安装，4.22.4 提到 CLI 连接器按需托管 Node.js，5.3.11 提到 Python 类连接器运行时支持。[默认权限说明](https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Permission-Modes)说明脚本、命令、程序、网络等受策略与确认约束 | 年迹提供已固定依赖的隔离 Python 和本机命令入口。未找到可供任意个人 Skill 调用的通用包管理 API，或从任意仓库链接静默安装、授信、授权并重新加载整套插件的公开保证。未注册市场或 URI 安装协议 |
| 工具调用和本人授权 | [连接器](https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Connector)支持对话管理、任务添加和按需授权提示。[安全沙箱](https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Permission-Modes)说明自定义 MCP 统一开关、逐工具控制及权限确认 | 可以用自然语言请求安装或调用。客户端能否执行由当次环境决定。年迹的本地资料授权、候选复核与可选云识别同意均由用户在网页完成。没有实现官方连接器 OAuth 授权卡片，也没有向模型开放授权工具 |
| 模型与隐私 | [模型配置](https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Model)列出实际型号与选择器，提醒以内置界面为准。[FAQ](https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/FAQ)的「数据处理方式」说明默认模型输入输出上传云端。自定义模型会收到转发的数据。[更新日志](https://www.workbuddy.cn/docs/workbuddy/Changelog) 4.8.0 只提到 MCP HTTP 场景透传模型 ID | 不能据 HTTP 更新推断 stdio、Skill 或 CLI 能读出当前选择。年迹不探测模型、不读取模型配置或 API Key。用户根据当前可选列表切换，年迹对工具结果做限量和脱敏 |
| 多阶段流程 | [任务对话](https://www.workbuddy.cn/docs/workbuddy/Conversation)支持上下文内追问。[新建任务栏](https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Task-Bar)说明 `/goal` 仅在本机 Agent 任务可用，可暂停或恢复，也可能触发循环确认 | 通过技能中的阶段、工具返回值与用户复核推进。在每一批结束时保留非敏感进度说明，候选与证据关系保存在本机。未假设任意会话会永久运行，未自动创建定时任务 |

### 内置模型与推荐

[模型配置页](https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Model)在本次核对时的源文档更新时间为 2026-12-24。其「内置模型」表列出下列名称。版本可能被替换或受管理员限制。

| 系列 | 官方表中的名称 |
| --- | --- |
| MiniMax | MiniMax-M4、MiniMax-M4-Highspeed、MiniMax-M3.1-Flash |
| Kimi | Kimi-K3.2-Flash、Kimi-K3.1-Pro、Kimi-K3、Kimi-K2.8-Preview |
| GLM | GLM-5.4、GLM-5.3、GLM-5.3-Flash、GLM-5.2 |
| DeepSeek | Deepseek-V4.1-Flash、Deepseek-V4-Pro |
| 其他 | Hy4、Hy4.1 flash、Qwen4-Max、Space-Bunny、Step-5、Xiaomi MiMo-V2.6-Pro |

基于官方场景描述，年度多源核对优先建议「极致」模式，或实际可选的 MiniMax-M4、Kimi-K3.1-Pro。这里没有对模型做独立质量排行。若用户没有这些选项，按项目分批、每页三至五条、逐项带编号核对，先归纳再生成，无法确认的结论留待本人处理。更大的上下文会增加所发送的内容和积分消耗，不能凭此判断结论正确。

## 年迹工具接口

通过 `python -m yeartrace --home 资料目录 mcp` 启动。省略 `--home 资料目录` 将使用默认资料目录。演示模式在 `mcp` 后附加 `--demo`，与网页的 `web --demo` 配套。安装版配置见[教程](workbuddy.md)。

| 工具 | 输入与范围 | 结果与限制 |
| --- | --- | --- |
| `yeartrace_status` | 无参数 | 仅 `authorized`、`year`、`scope`、`expires_at`、`demo`，不会返回网页令牌、完整权限规则或路径 |
| `yeartrace_open` | 无参数，仅在用户要求时使用 | 固定命令请求本机网页，15 秒内限制重复启动。打开与否以本人浏览器为准，不授予资料权限 |
| `yeartrace_conversations` | 必填 `year`，可选 `kind`（`group`、`private`、`unknown` 或全部）、`limit`、`offset` | 仅会话目录授权 `catalog`。返回 `total`、`remaining`、`offset` 和目录快照。每行有 `code`、`kind`、`messages`、`months`、`warnings`、`attachment_mentions`、`signals`。默认不含会话名 `name` 与末条脱敏短摘录 `sample`（最多 80 字）。仅用于推荐优先复核的 C 编号，不可查聊天证据或写事项 |
| `yeartrace_search` | 必填 `year`，可选 `month`、`day`、`kind`、`project`、`person`、`query`、`conversation`、`limit`、`offset` | 证据授权允许 chat/file 或省略类型。已确认授权需显式使用 fact。按日查询还须指定月份。返回 `results`、`total`、`offset`、`remaining` 和资料警示。证据的 `links` 至多指向 8 条本次授权内已返回的证据，只含 `id` 与 `reasons`，关联本身不能证明交付 |
| `yeartrace_propose` | 必填 `date`、`title` 和 `evidence`。可填 `category`、`project`、`people`、`detail`、`outcome`、`uncertainty` | 仅证据授权。1 至 20 个已在本次授权内检索的不同证据 ID。只能生成待确认、推测、冲突。完全重复提交会返回 `duplicate`。不能确认、排除、合并或改写已有事项 |
| `yeartrace_confirmed` | 必填 `year`，可选 `project`、`limit`、`offset` | 仅已确认事项授权。输出所选范围内的已确认事项与证据编号，不能凭编号读取原件 |

一次只有一种授权。目录 `catalog` 可先以 `limit=1` 获取范围内总数和第一条，再优先按工作群、主管或本人指定的私聊分页筛选。用户在本机核对后，建议每次仅选 1 至 5 个 C 编号切到证据 `evidence`。只有此时选中的编号才能作为 `yeartrace_search` 的 `conversation` 值，例如 `"C123"`。授权中未选择编号时省略此参数。已明确所需资料者可直接授予证据范围或已确认事项 `confirmed`，不必先给目录权限。

资料条数预算按本次授权下不同记录计算。重复检索同一条可能因关键词显示不同片段，不能用条数预算代替内容范围选择。重新识别或修改使旧授权失效时，不会返还已消费的条数。

年份为 1900 至 2100。每页默认 10、最多 20，偏移从 0 开始。工具服务按进程限制为每分钟 90 次工具调用。单帧最多 64 KiB，嵌套最多 32 层。服务端使用固定工具名和严格参数白名单，未实现文件系统浏览、直接 SQL、云识别付款、授权、自动确认、MCP 资源或提示词接口。在本地单向复核工作流中，MCP 操作由本机同一 Windows 用户启动，授权针对资料库，共用一份条数预算及有效期。它不验证 WorkBuddy 账户身份，也不能约束另一个已经拥有 Windows 文件访问权的程序。建议仅启用当前任务所需的连接器和工具。

### stdio 实现和复现

- [2026-07-28 版本协商](https://modelcontextprotocol.io/specification/2026-07-28/basic/versioning)、[发现](https://modelcontextprotocol.io/specification/2026-07-28/server/discover)、[stdio](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/stdio)和[工具](https://modelcontextprotocol.io/specification/2026-07-28/server/tools)支持无握手请求。年迹处理 `server/discover`、每次请求的版本与能力元数据、`resultType` 和只用于发现及工具列表的私有缓存提示。
- 同时按 [2025-11-25 初始化](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle)和[工具定义](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)处理握手、`notifications/initialized`、`ping`、`tools/list`、`tools/call`。兼容协商 2025-06-18、2025-03-26、2024-11-05。仅在 [2025-03-26](https://modelcontextprotocol.io/specification/2025-03-26/basic/index) 模式接收批量帧，每批最多 16 项。
- 每行一条 UTF-8 JSON-RPC 消息。顺序处理，支持对单次在途调用的取消通知，已提交的候选不会被自动回滚。普通运行无需 MCP SDK。其他宿主可沿用 stdio 启动命令和工具定义，其技能及授权交互由对应宿主决定。
- 凭据保存在 Windows 当前用户的 DPAPI 保护下。参考 Microsoft 的 [CryptProtectData](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata)、[CryptUnprotectData](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptunprotectdata)、[DATA_BLOB](https://learn.microsoft.com/en-us/windows/win32/api/wincrypt/ns-wincrypt-crypt_integer_blob) 与 [LocalFree](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-localfree)。只保存密文，按服务区分上下文，不启用计算机范围模式，不支持时拒绝保存。相同用户权限的进程和漫游配置仍有安全边界，DPAPI 不保护整个 SQLite 索引，也不承诺清除 Python 和系统缓存中的全部内存副本。

在已按项目安装依赖的源码目录可复现基础协议测试。另两个 SDK 测试分别在独立虚拟环境执行，不会向模型发送任何资料。

```powershell
python -m unittest discover -s tests -p "test_mcp.py" -v
python -m unittest discover -s tests -p "test_vault.py" -v
python -m unittest discover -s tests -p "test_boundary.py" -v
python -m unittest discover -s tests -p "test_workbuddy_privacy.py" -v
foreach ($v in '1.30.0','2.4.1') {
    python -m venv ".venv-mcp-$v"
    $py = ".\.venv-mcp-$v\Scripts\python.exe"
    & $py -m pip install -r requirements.txt "mcp==$v"
    & $py tests/test_mcp_sdk.py
}
```

### 浏览器测试与固定版本

独立工作流 `.github/workflows/browser.yml` 在推送、拉取请求和手动运行时使用 Ubuntu 24.04 与 Windows Server 2025 x64，分别以 1366、390 像素宽度运行七个脚本。检出与 Python 配置沿用 Windows 主工作流的固定版本 `actions/checkout` 7.0.1 和 `actions/setup-python` 7.1.0，按完整提交 SHA 引用，只读仓库内容。工作流不需要 WorkBuddy 登录、服务凭据、真实资料或生产模型，也不上传网页、日志包和数据库。

| 测试输入 | 来源与锁定方式 |
| --- | --- |
| Python 3.12 x64 | GitHub 托管运行器的 Python 工具缓存，或由 setup-python 获取。脚本要求同一小版本系列，具体补丁随运行器更新 |
| 测试库 | PyPI 的 [Playwright 1.66.1](https://pypi.org/project/playwright/1.66.1/) 和 [greenlet 3.5.6](https://pypi.org/project/greenlet/3.5.6/)。`tests/browser-requirements.txt` 同时列出 Windows 和 Linux x86-64 wheel 的 SHA-256，并引用 `packaging/test-requirements.txt` 中已锁定的 pypdf 6.21.4 |
| 无界面浏览器 | 按 [Playwright 浏览器文档](https://playwright.dev/python/docs/browsers) 和 [CI 指南](https://playwright.dev/python/docs/ci)，从 Playwright 的官方分发源安装。1.66.1 的浏览器清单指定 Chrome Headless Shell 161.0.8219.4，修订号 1260，附带 FFmpeg 工具修订号 1013。浏览器版本由该包清单确定，不沿用 Python wheel 哈希，也不打入年迹安装包 |
| 两个 MCP SDK | Windows 工作流中单独的可选任务使用 PyPI 的 [mcp 1.30.0](https://pypi.org/project/mcp/1.30.0/) 和 [mcp 2.4.1](https://pypi.org/project/mcp/2.4.1/)。只固定 SDK 主包具体版本，间接依赖随解析结果变化，均不作为运行时依赖 |

七个脚本使用独立临时资料库和合成材料。工作区向导测试将客户端根目录固定到临时目录，仅启用网页上的 Windows 功能入口，不触碰真实用户配置。可见窗口摘录测试以模拟标题和文本替代 Windows 窗口列表与读取接口，没有接触实际微信。浏览器仅访问测试服务器，云识别脚本在传输边界截获请求，禁止外部连接。Windows 以外用内存替身模拟 DPAPI。仅准备环境时需要联网。可在 Windows x64 的 Python 3.12 虚拟环境从源码根目录复现。

```powershell
python -m pip install --require-hashes --only-binary=:all: -r tests/browser-requirements.txt
python -m playwright install --only-shell chromium
foreach ($width in 1366,390) {
    python tests/browser_flow.py --chromium bundled --width $width
    python tests/browser_intake.py --chromium bundled --width $width
    python tests/browser_cloud.py --chromium bundled --width $width
    python tests/browser_review.py --chromium bundled --width $width
    python tests/browser_channels.py --chromium bundled --width $width
    python tests/browser_visible.py --chromium bundled --width $width
    python tests/browser_agents.py --chromium bundled --width $width
}
```

Linux 主机首次安装浏览器可能需要加 `--with-deps` 获取系统依赖。已有兼容的本机 Chromium 时可以省略浏览器安装步骤并将 `bundled` 改为可执行文件路径。云识别测试只验证用户界面、处理队列、凭据交互、定价与缓存控制，不衡量真实服务的网络延迟、识别质量或账单。

### 安装与已有授权的边界

构建脚本把 `SKILL.md` 与 `manifest.yaml` 制成独立的 `YearTrace-Skill.zip`，同一份压缩包随程序安装。安装器默认也将这两个静态文件复制到用户技能目录。安装自检把 `YEARTRACE_HOME` 临时指向独立库，检查运行环境、索引和 MCP 连接，仅执行协议初始化、工具发现和授权状态查询。诊断还会对正式资料库执行本机 `doctor`，输出版本、索引状态与硬件信息。安装和诊断的控制台可能显示账号路径，`--quiet` 只关闭交互提示。即使回复中不复述路径，若由 Agent 执行，工具输出也可能已经提供给模型。敏感环境建议由本人在本机执行。

安装不会给新资料库自动授权。已有授权保存在该资料库中，受有效期、条数和记录版本限制。更换 WorkBuddy 账号、启动新 MCP 进程、重新安装或保留数据卸载，不会由此自动隔离旧授权。状态工具没有客户端身份字段。新任务如遇有效旧授权，Skill 要求先核对这次用途和范围。该要求依赖模型遵循，不能代替撤销或 Windows 账号隔离。网页预览不会改变旧授权。需停止共享时，请本人在原库点「立即撤销」，或在网页点「退出服务」。

合成库测试核对了修复、保留数据卸载、重装及新旧两个 MCP 会话。重装后原有授权到期时间、范围和已用额度不变，撤销对两个会话同时生效。在 Wine 中另用模拟高版本库作为继承的 `YEARTRACE_HOME`，安装自检通过且该库内容未变。这项检查只针对安装自检，不能推断单独运行诊断会跳过正式库。

## 验证状态

以下 GitHub Actions 记录按提交区分，前三项对应 `e030517`。其他提交和手工生成的分发包需检查各自的验收记录。

| 运行 | 可复核的结果 |
| --- | --- |
| [浏览器回归 51924748222](https://github.com/Genius-Cai-wen-zheng/yeartrace/actions/runs/51924748222) | Windows Server 2025 和 Ubuntu 24.04 两个作业均通过。每个平台运行四个合成数据脚本、两种宽度，含真实网页交互和模拟收费请求。Windows 凭据环节使用当前测试用户的 DPAPI，没有向服务商发出请求 |
| [Windows 验证 51924790292](https://github.com/Genius-Cai-wen-zheng/yeartrace/actions/runs/51924790292) | Windows Server 2025 上两个可选 SDK 作业分别使用 mcp 1.30.0 和 2.4.1，均通过当时版本正式 stdio 子进程的五工具发现、全新库未授权状态和拒绝读取。当时尚无第六个会话目录工具。两版客户端均使用源码入口，不依赖 WorkBuddy 登录 |
| [同轮安装作业 160540493932](https://github.com/Genius-Cai-wen-zheng/yeartrace/actions/runs/51924790292/job/160540493932) | 构建与 PowerShell 5.1 引导校验通过。原生安装、文档处理、MCP、恢复和移除的组合验收步骤失败，上传产物步骤跳过。这一轮整体失败，不能据其中的 SDK 成功判断安装通过 |
| `6c333a6` [安装作业 160544094348](https://github.com/Genius-Cai-wen-zheng/yeartrace/actions/runs/51925920077/job/160544094348) | EXE、ZIP 原生安装回归和上传通过。此版本早于新增会话目录和多客户端工作区 |
| `1d42632` [浏览器回归 51927311587](https://github.com/Genius-Cai-wen-zheng/yeartrace/actions/runs/51927311587) | Windows Server 2025 与 Ubuntu 24.04 均通过六个脚本、两种宽度，增加会话筛选和模拟可见窗口摘录。此轮尚无客户端配置向导脚本 |
| `1d42632` [Windows 验证 51927311511](https://github.com/Genius-Cai-wen-zheng/yeartrace/actions/runs/51927311511) | 两个 Windows 作业和一个 Ubuntu 作业通过离线测试。安装综合验收步骤失败，未上传产物。两项可选验证跳过 |

后续 `b54b074` 的[Windows 安装后工作区](https://github.com/Genius-Cai-wen-zheng/yeartrace/actions/runs/51928006304)和 `0c2d432` 的[原生全套检查](https://github.com/Genius-Cai-wen-zheng/yeartrace/actions/runs/51928465581)、[浏览器多客户端向导](https://github.com/Genius-Cai-wen-zheng/yeartrace/actions/runs/51928465785)均已通过。安装器、临时库 MCP 和模拟向导验证没有登录用户的 WorkBuddy 桌面端。后续发布的同版本证据请看[验收记录](verification.md)。

| 层次 | 本次结果 |
| --- | --- |
| 实际运行 | Linux、Python 3.12 的正式 CLI 子进程已通过 [MCP Python SDK 1.30.0](https://pypi.org/project/mcp/1.30.0/) 与 [2.4.1](https://pypi.org/project/mcp/2.4.1/) 的工具发现、空库状态和未授权拒绝测试。技能 YAML 经解析，工具输入定义经 JSON Schema 2020-12 检查。Linux 的独立 Python 3.12.14 环境按上述哈希安装，使用 Chrome Headless Shell 161.0.8219.4 在 1366 和 390 像素宽度跑完全部 14 次测试。覆盖客户端工作区向导、选择导入、粘贴复核、模拟窗口摘录、匿名会话目录、按编号限选会话、临时授权、提交候选、编辑确认、按日与项目筛选、项目里程碑、合并证据、排除与恢复、导出、撤销及退出。Windows 浏览器的运行结果见上方托管 CI 记录 |
| 模拟与兼容层 | 合成 SQLite 样本验证时间和范围、授权撤销、重复证据预算、候选到本人确认、取消通知及畸形消息恢复。Wine 10 下 Windows 嵌入式 Python 3.13.17 与 3.14.11 执行协议和 DPAPI 用例。以测试时源码另建离线 ZIP 在独立 Wine 目录执行安装，使用生成的 `.workbuddy/mcp.json` 中的命令与参数，两个版本的官方 SDK 均通过发现、状态和未授权拒绝。已在 Wine 使用安装后的 `YearTrace.cmd web --demo --no-browser` 核对服务启动、重复启动复用和退出清理。在 Linux 用合成浏览器接收年迹的打开请求，确认网页令牌未进入 MCP 回复。合成图片模拟报价、预算拒绝、批准、缓存、取消和删除凭据，未接触服务商。Wine 未实际创建测试符号链接，相关真实链接检查在 Linux 通过，Windows 重解析属性另用模拟测试 |
| 已实现、待真机 | Windows 10/11 上 WorkBuddy 读取配置、首次信任、技能 ZIP 导入、真实启动与退出、企业沙箱限制、跨账号隔离操作、所选模型的阶段遵守度、Office 交付质量。须在普通 Windows 10/11 用户配置下再检查 DPAPI、凭据迁移与账号切换。没有据兼容层或 SDK 成功推断这些场景已通过 |
| 未实现或缺乏依据 | 从任意 Git 链接全自动无人值守安装、自动选择或探测当前模型、其它宿主的专用插件、年迹自身的远程 MCP 传输、由年迹直接调用大模型或代替用户授权。没有发布至官方技能市场 |

建议真机先在全新的本机测试账户使用合成演示库，记录系统、WorkBuddy 版本和账号策略。依次测试无授权拒绝、仅一月聊天范围、本人提交候选复核、切换已确认范围、撤销后原会话拒绝、重新启动和卸载保留其他连接器。检查过程中不要向工单粘贴配置、凭据或含令牌网址。确认所有边界符合预期后，再逐步接入本人真实资料。
