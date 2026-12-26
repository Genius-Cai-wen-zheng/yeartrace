# Windows 安装、诊断和卸载

年迹面向 Windows 10 和 Windows 11 的 x64 电脑。建议使用仍获安全更新的系统，预留至少 250 MB 安装与升级空间。资料库、识别模型和个人材料另计。未提供 Windows 7、32 位系统或 ARM64 原生版本。IT 管理策略禁止未签名程序时，交给管理员复核源码与构建结果，不要关闭防护。

## 离线图解

如果发布者提供 `YearTrace-Start.html`，核对来源和图解自身的摘要后，可在本机浏览器打开。图解内置合成演示画面、可按年份逐段复制的提示词、安装包本地校验器。选择 EXE 后，浏览器只在本机读取文件并比较 SHA-256，不会运行安装包。图解不能给自身背书，仍需与独立可信渠道核对。若浏览器策略限制本地 HTML、剪贴板或摘要计算，使用下方手动方法，提示词可用记事本打开 `YearTrace-Agent.txt`。

## 首次安装

1. 只从你信任的分发者取得同一版本的安装包和 SHA-256。应从独立可信渠道核对摘要。目前的试用构建没有 Authenticode 签名。ZIP 内的文件清单只用于发现损坏。
2. 关闭正在运行的年迹和 WorkBuddy。使用自己的普通 Windows 账户，以下两种方式任选其一。
   - 双击 `YearTrace-Setup-x64.exe`。程序会解到临时目录、检查应用、按用户安装并清理临时目录。
   - 完整解压 `YearTrace-Windows-x64.zip` 到本机短路径，例如下载目录内的 `YearTrace`。双击 `Install.cmd`。不要直接在压缩包预览里启动。
3. 成功后按回车进入本地网页，或输入 N 稍后打开。在开始菜单搜索「年迹 YearTrace」，或双击 `%LOCALAPPDATA%\YearTrace\YearTrace.cmd` 再次启动。保留控制台，结束时优先在网页点「退出服务」以撤销授权。关闭浏览器标签页不会停止后台服务。安装只为合并连接器而读取和备份本机已有的 MCP 配置，不扫描微信或工作材料，不代用户作数据授权。
4. 使用 WorkBuddy 时，完全退出并重开 WorkBuddy。确认技能列表和 MCP 连接器有 `yeartrace`，按客户端提示启用。输入「用年迹帮我先理清这一年做过的事，先说明数据范围」。客户端按钮和权限要求可能随版本或组织设置而变化。
5. 在本地网页选择本人有权处理的导出记录和文件夹，单独决定是否安装识别组件、是否将最小必要内容提供给 WorkBuddy。WorkBuddy 所选模型可能由云端服务提供。年迹不会直接调用大语言模型。可在阅读授权提示前先运行下方合成演示。

使用 Codex、Claude Code、Kimi Code 时，可先通过 `--skip-mcp --skip-skill` 省略默认的 WorkBuddy 配置。打开「授权与隐私 → 选择客户端与安装技能」，为自己选择的客户端建立独立工作区并自检。已有其他客户端配置不会自动搬入。请先看[多客户端说明](agents.md)和[中文提示词](../prompts/YearTrace-Agent.txt)。试用包未连接商户，没有预设价格或自动续费。

下列 PowerShell 命令均在安装包所在目录运行。企业用户可以在自行审核后交由 WorkBuddy 执行。使用 EXE 或解压后的 CMD 任一入口即可。

```powershell
Get-FileHash -Algorithm SHA256 -LiteralPath .\YearTrace-Setup-x64.exe
.\YearTrace-Setup-x64.exe --quiet
# ZIP 方式，已切换至完整解压目录
.\Install.cmd --quiet
```

安装成功不代表客户端已经启用工具。返回码 0 表示所选安装步骤成功，1 表示失败，2 表示存在需核对的集成问题、可选组件未完成或命令参数无效。自动化流程应读取控制台提示，不要忽略非零退出码。交互方式默认启动本地网页，`--quiet` 保留诊断输出、关闭交互提示和自动打开浏览器。

## 交给 WorkBuddy 的示例指令

> 请从我提供、已经核对可信摘要的 Windows 年迹安装包按当前用户安装。先确认系统是 Windows x64。使用 --quiet 参数，不要申请管理员权限、修改执行策略、关闭安全防护或自行下载其他安装器。保留已有连接器。出现同名配置冲突时停止修改该项并向我说明。运行 Diagnose.cmd --quiet 并报告安装状态。先不要下载模型、扫描文件、导入聊天、配置外部服务或开启资料共享。请提示我重启 WorkBuddy 后，在年迹本地网页完成首次选择。

这段指令需由具备本机命令执行权限的 WorkBuddy 会话使用。客户端是否允许下载安装、执行命令、重载技能和自动批准连接器取决于客户端版本、管理员策略与用户授权。若无此权限，请双击上面的本地安装入口。

### 从发布链接自动取得 EXE

可选 `Install-YearTrace.ps1` 引导器支持 Windows PowerShell 5.1 及以上。先审核脚本本身或通过可信渠道核对脚本摘要，再给它**独立取得的 EXE 摘要**。下面的变量由发布者或组织管理员提供，项目没有预设公开下载地址。

```powershell
# 发布者提供可信 URL 和独立的 64 位十六进制 SHA-256 时
.\Install-YearTrace.ps1 -PackageUrl $TrustedHttpsUrl -Sha256 $TrustedExeSha256
# 已有本地包时，先只核对摘要与文件格式
.\Install-YearTrace.ps1 -PackagePath .\YearTrace-Setup-x64.exe -Sha256 $TrustedExeSha256 -VerifyOnly
```

去掉 `-VerifyOnly` 即在当前用户下安装并运行诊断。远端下载仅接受 HTTPS，最多跟随 5 次 HTTPS 跳转，文件上限为 64 MiB。下载的临时文件带 Internet 区域标记，完成或失败后会清理。脚本不会通过同一 URL 猜测校验值，不使用在线脚本执行、提权或执行策略绕过。可选参数有 `-SkipMcp`、`-SkipSkill`、`-SkipShortcuts` 和 `-Models`，与以下 EXE 选项对应。设备不允许运行脚本时，按 IT 流程核实 EXE 或 ZIP。

## 自动配置范围

| 内容 | 位置与行为 |
| --- | --- |
| 应用、安装记录 | `%LOCALAPPDATA%\YearTrace\app` 和父目录内的 `yeartrace-install.json`。包含隔离的官方 CPython x64 和 PDF 依赖，无需修改 PATH 或安装系统 Python、Node.js |
| 真实资料库 | `%LOCALAPPDATA%\YearTrace\data`。仅为当前用户默认位置。设置 `YEARTRACE_HOME` 可更换资料根目录，需在网页、CLI 和 WorkBuddy 的启动环境保持一致 |
| 合成演示及本地模型 | 资料根目录内的 `demo` 和 `models`。重新安装应用保留两者 |
| 用户级 MCP | `%USERPROFILE%\.workbuddy\mcp.json`。仅在文档为标准 UTF-8 JSON、原记录无冲突时添加 `mcpServers.yeartrace`，使用绝对路径直启嵌入式 Python 的 stdio 服务 |
| 连接器备份 | 首次修改已有配置时先在原文件旁保存 `mcp.json.yeartrace.bak`。已有同名备份会另取随机后缀，保留旧文件。备份可能包含其他连接器的密钥，禁止发送给模型、上传工单或加入版本库 |
| 用户级 Skill | `%USERPROFILE%\.workbuddy\skills\yeartrace`。发现本地修改和冲突时保留原状 |
| 开始菜单 | 当前用户「年迹 YearTrace」目录包含启动、演示、诊断和卸载四个快捷方式。若受策略限制，可直接使用安装目录中的 `YearTrace.cmd`、`Demo.cmd`、`Diagnose.cmd` 和 `Uninstall.cmd` |
| 备用手动配置 | 安装根目录的 `mcp.json` 只含年迹条目。必要时在客户端合并该条目，保留已有服务器。可在技能页上传同目录的 `YearTrace-Skill.zip`，与独立发布的同一构建技能包逐字节相同 |

安装器拒绝符号链接、目录联接、部分云端占位文件及 UNC 网络路径。合并已有配置前，会先把原文件的 Windows 访问控制列表复制到相邻临时文件，再写入内容。无法复制权限、文件超过 4 MiB、有硬链接、标记为脱机或 EFS 加密、含注释或重复键、同名连接器冲突时，保留原配置并提示手动核对。跳过某一步只影响本次安装，不会删除已经安装的配置。

如组织要求手动安装技能，请在核对同一版 `SHA256SUMS.txt` 后，进入 WorkBuddy「技能 → 添加技能 → 上传技能」，直接选择独立的 `YearTrace-Skill.zip`。它只包含 `yeartrace/SKILL.md` 和 `yeartrace/manifest.yaml`，不含运行时、用户资料或模型。技能本身不能启动本地索引，需要在相应电脑另行安装年迹程序并启用 MCP 连接器。已经自动安装且能正常使用时，无需重复上传。

```powershell
# 只安装本地应用，保留备用配置和 Skill ZIP
.\Install.cmd --quiet --skip-mcp --skip-skill --skip-shortcuts
# 仅当你明确需要项目级集成时，指定本机项目的配置绝对路径
.\Install.cmd --quiet --mcp-config 'D:\工作回顾\.workbuddy\mcp.json'
# 明确同意联网下载、校验并安装适合当前硬件的可选组件
.\Install.cmd --quiet --models auto
```

`--models` 支持 `auto`、`all`、`asr`、`ocr`、`audio`、`cuda`、`whisper`。`all` 指常用 CPU 组件，额外的 Whisper CPU 选项使用 `--models whisper`，CUDA 另选。模型不在基础包内。可选下载失败可以稍后重试。部分原生组件如 SILK 解码或 GPU 扩展可能依赖微软 VC++ x64 运行库。请先核对诊断信息和[微软官方页面](https://learn.microsoft.com/zh-cn/cpp/windows/latest-supported-vc-redist)，不要从 DLL 下载站复制零散文件。详见[识别组件说明](media.md)。

仅在确认采用 NVIDIA 设备方案时手动选择 `--models cuda`。先阅读[NVIDIA 软件许可](https://docs.nvidia.com/cuda/archive/11.8.0/eula/index.html)，确认兼容的显卡和驱动。完整初次下载约 751 MB，建议至少预留 3 GB 可用空间。包括上游 CUDA 版识别器所需的独立 NVIDIA cuBLAS 组件。没有做真实 GPU 推理验证。无独显、低配或受管设备优先选 CPU，`auto` 和 `all` 都不会下载 CUDA 组件。

## 试运行和诊断

可直接在开始菜单的「年迹 YearTrace」目录中打开「年迹演示」或「诊断年迹」。下面给出可供 Agent 使用的等效命令。

```powershell
$Root = Join-Path $env:LOCALAPPDATA 'YearTrace'
& "$Root\Diagnose.cmd" --quiet
& "$Root\YearTrace.cmd" web --demo
# 结束演示控制台后再启动真实资料库
& "$Root\YearTrace.cmd" web
```

诊断会校验安装目录的文件清单、已登记的启动项、Skill 和 MCP 配置，在临时空目录测试 PDF 依赖、SQLite FTS5、MCP 初始化、列出工具和状态查询，并对当前资料库执行本机 `doctor`。诊断不会向语言模型发送资料。尚未使用过时，`doctor` 可能创建空资料库。分享排障输出前，先遮盖私人路径和账户名。也可运行安装 EXE 加 `--diagnose --quiet`。

验证识别组件时，在资源管理器中打开 `%LOCALAPPDATA%\YearTrace\app\models`，运行 `Check-Models.cmd`。它检查已安装的本地引擎和随包合成样本，不联网、不读取工作库。未装模型时会提示跳过。需要断网部署可在联网电脑同目录用 `Prepare-Models.cmd` 预下载，再在目标电脑用 `Install-Models.cmd` 加载已校验的缓存，步骤见[本地识别说明](media.md)。

- **无法打开页面**。保留控制台，检查报错和浏览器是否允许本机回环地址。仅在自己的电脑打开本地地址，不分享包含授权令牌的网址。
- **看不到技能或 MCP 工具**。先完全退出客户端再重开。核对是否为同一个 Windows 账户、用户级与项目级配置有无冲突，以及组织是否禁用本地连接器。检查备用配置和 Skill ZIP。
- **安装被占用或文件损坏**。退出 WorkBuddy 和年迹后，再运行同一可信安装包。先核验安装包及暂存程序，核心自检通过才替换旧程序。中断的暂存目录会在复跑时清理。应用目录出现未登记的个人文件时，先将这些文件移出再重试。
- **运行缓慢**。保留可用磁盘空间，先小范围索引，按批处理或跳过识别。无独显可用 CPU。旧版系统、过长路径、缺少原生库或缺少安全补丁时，先阅读具体提示，不要直接降低安全设置。

## 升级和卸载

升级前退出相关程序，备份自己的资料目录和已导出的成果，核对新版摘要后重新运行安装。新版本单独暂存和自检，应用与数据分目录。用户修改过的同名技能、启动文件或连接器不会被强制覆盖。

如用专属工作区接入其他客户端，先在「授权与隐私」撤销授权，然后在每个创建过的工作区对应的客户端向导中选择移除配置。正式与演示分别操作，个人文件保留。卸载器不会遍历个人项目删除配置。普通卸载会保留当前资料库、可选识别组件与本机凭证，明确彻底删除前先做好备份。卸载不替代第三方渠道的订阅管理。

在开始菜单打开「卸载年迹」，或双击安装目录或原压缩包解压目录中的 `Uninstall.cmd`，输入 Y 确认。也可使用 EXE 的 `--uninstall --quiet`，或在 PowerShell 中执行以下命令。普通卸载会移除托管应用、未修改的技能、快捷方式和连接器，默认保留资料库、模型、演示库和本地凭据。若连接器配置从未修改，会恢复原文件或删除本程序新建的空配置。其他条目有变更时仅移除本程序条目，原备份会保留，需用户自行妥善管理。

```powershell
& "$env:LOCALAPPDATA\YearTrace\Uninstall.cmd" --quiet
```

如需一次清除默认资料目录，请在卸载前确认已备份要保留的内容，改用下方命令。删除后无法通过本工具恢复。此操作不会删除自定义 `YEARTRACE_HOME`、源文件、原始微信导出、外部服务记录、WorkBuddy 会话或已另存的成果。已普通卸载后可重新安装再执行该命令。

```powershell
& "$env:LOCALAPPDATA\YearTrace\Uninstall.cmd" --quiet --purge-data --confirm-purge
```

## 从源码构建

使用 Python 3.12 以上和 Go 1.27.5，在干净工作树中执行。下载仅发生在构建机，来源、版本、许可证与校验见[第三方依赖](dependencies.md)和 `packaging/build_windows.py`。

```powershell
python packaging/build_windows.py
# 不需要 EXE 时可省去 Go
python packaging/build_windows.py --zip-only --out dist-zip
# 已有全部校验过的缓存后离线重建
python packaging/build_windows.py --offline
```

输出位于 `dist/`。完整构建含 `YearTrace-Windows-x64.zip`、`YearTrace-Setup-x64.exe`、`YearTrace-Skill.zip`、`Install-YearTrace.ps1`、`YearTrace-Agent.txt` 和记录这五个文件摘要的 `SHA256SUMS.txt`。使用 `--zip-only` 时构建两个 ZIP、提示词和相应摘要清单。不同构建类型和不同版本请分别使用独立输出目录，不要把源码归档或其他文件混入 dist。带签名凭证验证的特殊构建必须显式指定其他目录和商户公钥，见[订阅说明](subscription.md)。应用 ZIP 包含程序、选定文档、示例和固定依赖。技能 ZIP 生成一次，同一份字节用于独立发布和应用内安装。构建脚本只接收已核对摘要的合成聊天、文档、图片和音频，不分发私有项目研究笔记。请勿在分发目录放入私人材料。发布前检查摘要清单以及实际打包内容。

技能 ZIP 固定文件顺序与时间戳，按原文存储，避免不同压缩库产生不同的技能摘要。应用 ZIP 与内嵌该 ZIP 的 EXE 会受构建机压缩库和工具链影响。核对文件时请使用对应构建的摘要，不要混用 CI 产物与本地重建包的校验清单。

GitHub Actions 工作流的默认任务在 Windows 上运行单元测试和模拟数据集成测试，生成两种安装包，在临时用户目录验证 PowerShell 引导、直接安装、重复安装、修复、诊断、演示、MCP、快捷方式和卸载。另验收安装后的四个独立客户端工作区、临时签发与离线权益、原生 DPAPI 和本机 UI Automation 加载。Linux 任务额外限制进程地址空间为 256 MiB，检查 10,000 条合成聊天的索引、重复导入和检索。手动触发时可勾选 `models`，在安装包自带的 Windows 解释器里下载固定 CPU 模型并执行真实离线识别，或勾选 `sdk` 验证两代官方 MCP SDK。单独的 `browser.yml` 负责 Chromium 本地网页与模拟云服务确认流程。工作流配置与 Wine 模拟均不能代替真实 Windows 客户端、企业设备策略、中文输入法及普通用户实际体验验证。

在完整试用包构建后，可以用下面的命令复验。Windows CI 也在上传构建产物前执行相同检查。测试要求目录仅有本次构建的六个文件，且保留默认构建缓存。在相同源码、构建工具与缓存下重新离线构建，逐个比较摘要，同时核对内嵌应用、Skill、提示词、合成材料、清单与包内文档链接。该检查用于确认构建一致性，无法证明分发者身份。

```powershell
$env:YEARTRACE_AUDIT_DIST = (Resolve-Path .\dist).Path
python tests/test_release.py -v
Remove-Item Env:YEARTRACE_AUDIT_DIST
```
