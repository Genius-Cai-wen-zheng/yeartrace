# 年迹 0.1.0 验收记录与试用清单

核验于 2026 年 12 月 26 日。年迹是供小范围试用的 Windows x64 版本。测试均使用临时资料库、虚构消息、合成音频、图片和文件。没有上传用户材料、使用真实云服务凭据、购买资源包或连接个人微信。下列数字用于复现，不代表用户电脑上的吞吐、识别率或外部服务费用。

## 可以依据哪些结果

| 验证级别 | 覆盖范围 | 仍需注意 |
| --- | --- | --- |
| 实际运行 | GitHub 托管的 Windows Server 2022 / Python 3.12、Windows Server 2025 / 3.14、Ubuntu / 3.12 运行离线套件。Windows 使用合成凭据调用当前用户 DPAPI，单独检查 Office 与 PDF 解析、连接器、安装状态和错误返回 | 自动跳过条件不满足的测试。分发包、浏览器、模型和官方 SDK 另有专门任务 |
| 实际运行 | Windows Server 2025 的 Vosk WAV、可读 SILK、轻量和标准中文 OCR、Whisper CPU、音频时长预检及子进程校验共 7 项。Linux 与 Wine 下还验证了离线模型预取和缓存 | 只确认选定样本能解码和提取预期关键词，仍有误字。不同口音、噪声、截图和资料质量需重新测 |
| 实际运行 | 两代官方 MCP Python SDK 1.30.0、2.4.1 作为独立客户端调用 stdio。Windows 和 Ubuntu 的 Chromium 以 1366 与 390 像素宽度执行本机网页流程 | 浏览器测试覆盖导入、摘录预览、会话排序、限额、凭据轮换、授权撤销、候选复核、项目进度、合并、导出、客户端向导、费用提示和退出。窄窗口只检验响应式排版 |
| 实际运行 | Windows Server 2025 已安装的 EXE / ZIP、PowerShell 5.1、普通和重复安装、修复、卸载和四种专属工作区。Windows Server 2022 与 2025 原生加载 PowerShell UI Automation，空窗口枚举通过 | 新增独立的合成窗口测试，验证拒绝未获允许的进程，并单测可见标签、隐藏标签、输入框、密码框和按钮的筛选。无交互桌面、窗口被遮挡等情况明确跳过。CI 不安装微信，不读取私人窗口。已安装工作区验证实际内置命令和 stdio 握手，未登录第三方客户端 |
| 实际运行 | 在 Linux 隔离目录使用官方 Codex CLI 0.180.0 发现技能和 6 个 MCP 工具，验证演示模式、未授权拒读。Claude Code 2.1.358 可看到项目配置并待批准。Kimi Code CLI 2.11.0 初始化后打开会话要求登录 | 无实际模型调用。不能作为 Windows 上 WorkBuddy、Codex、Claude Code、Kimi Code 全链路兼容性认证，见[各客户端证据](agents.md) |
| 实际运行与模拟交易 | Windows 测试包用临时密钥、真实签发与本机验签、原生 DPAPI 激活、错误安装码拒绝、损坏后导出和修复。Go 模拟商家结算、续期、取消、过期、退款、重复通知及金额和身份不符 | 不包含真实商户、定价、收款、自动续费、签名网关、生产存储或远程撤销。常规试用包不产生安装码，不收款。详见[接口说明](subscription.md) |
| 模拟验证 | 微信私聊与群聊的明文导出、好记信 V3/V4 派生库与 V2 识别副本、窗口可见文字的二次确认、合并转发导出、筛选、重复导入、引用、转发、缺失附件和文件关联。合成 DOCX、XLSX、PPTX、ODF、PDF 及文本和媒体 | 没有测试真实微信客户端、账号历史、迁移文件或私人导出 |
| 模拟验证 | 腾讯、阿里、百度和火山指定产品的六条路由，模拟报价、权限、响应、超时和计费不明。浏览器测试阻止对外连接。任务中断、断点、低内存和失败恢复也有合成测试 | 没有真实厂商调用和付款。服务端资格、实际价格、配额扣减、境内网络延迟和质量均待测 |
| 已实现，需真人确认 | Windows 10/11 日常账户权限、真实 WorkBuddy 识别 Skill 和连接器、不同账号与所选模型行为、Agent 代安装提示、NVIDIA 加速 | 不提供已获 WorkBuddy 认证、支持每个模型或自动完成系统授权的承诺 |
| 本版未实现 | 原生读取加密微信库或备份、补回撤回和过期消息、全量通讯录、自动读取当前 WorkBuddy 模型、直接生成 PPT、云账户自动充值与账单同步、自动渲染扫描 PDF | 导入本人授权的明文资料。事实复核后由 WorkBuddy 制作衍生材料。费用按本地预留和厂商账单分别核实 |

### 如何核对构建记录

[Windows 工作流](https://github.com/Genius-Cai-wen-zheng/yeartrace/actions/workflows/windows.yml)和[网页工作流](https://github.com/Genius-Cai-wen-zheng/yeartrace/actions/workflows/browser.yml)需有此私有仓库访问权限。打开与发布说明**同一提交**的运行，逐项核对状态。普通推送跳过可选识别和 SDK，手动运行时可勾选两项。Windows 发布包任务只会在安装回归全部通过后上传产物，保留 14 天。发布文件和校验值应从同一版本取得。

首轮提交 `e030517` 的[原生识别](https://github.com/Genius-Cai-wen-zheng/yeartrace/actions/runs/51924790292/job/160540181911)、[SDK 1.x](https://github.com/Genius-Cai-wen-zheng/yeartrace/actions/runs/51924790292/job/160540181557)、[SDK 2.x](https://github.com/Genius-Cai-wen-zheng/yeartrace/actions/runs/51924790292/job/160540181856)和[桌面与窄屏网页](https://github.com/Genius-Cai-wen-zheng/yeartrace/actions/runs/51924748222)通过。该轮整个 Windows 工作流失败，原因为从安装目录启动卸载后，CMD 尝试切回已移除的目录并给出非零返回码。后续批处理改用稳定的工作目录，保留原有失败断言。首次失败的构建不用于分发。

随后 `6c333a6` 的[原生安装与卸载](https://github.com/Genius-Cai-wen-zheng/yeartrace/actions/runs/51925920077/job/160544094348)通过。`1d42632` 暴露了连续覆盖安装时 Windows 对暂存目录的短暂占用。`b54b074` 对目录切换做有界重试并重新检查路径，加入安装后四个客户端独立目录、文件锁回滚和 NTFS 联接点测试，[Windows 回归](https://github.com/Genius-Cai-wen-zheng/yeartrace/actions/runs/51928006304/job/160550900843)通过。

`0c2d432` 的[Windows 全部 7 个作业](https://github.com/Genius-Cai-wen-zheng/yeartrace/actions/runs/51928465581)和[Windows / Ubuntu 浏览器](https://github.com/Genius-Cai-wen-zheng/yeartrace/actions/runs/51928465785)均通过，含原生模型推理、处理队列与缓存、SDK、试用版安装及隔离的临时订阅测试。该轮浏览器为每个平台七组脚本、每组两种宽度。后来又加了 `browser_options.py`，覆盖模拟的续期、取消、拒绝旧凭证、撤销、GPU 许可与取消下载。以上是分阶段记录。最终发布版本请核对 Release 页上的提交号和同一提交运行链接，不能把某次历史结果代替新版本验证。

`a2ea3ef` 的[原生构建、安装、商用凭证验证、SDK 和 CPU 识别](https://github.com/Genius-Cai-wen-zheng/yeartrace/actions/runs/51929502082)通过。包含 Windows 2022 和 2025 上的合成窗口标签测试、目录联接拒绝，以及第二次离线重建的 6 个文件逐项比对。[独立浏览器测试](https://github.com/Genius-Cai-wen-zheng/yeartrace/actions/runs/51929502275)中 Ubuntu 通过，Windows 未出现模拟申请码，未把这版作为交付版。后续为 Windows 短目录名和已打开文件的核对增加测试，核验失败仍拒绝写入。

## 低资源和规模

Linux x64、CPython 3.12 单次合成基准在进程虚拟地址空间上限 256 MiB 下，按 23 组会话写入 100,000 条 JSONL。首轮导入 27.439 秒，同路径重复导入 3.996 秒，年度总览 0.964 秒。查询「年度验收通过」得到 125 条，耗时 0.008 秒。按来源汇总出 23 个会话用时 0.357 秒，建立无正文目录快照 0.339 秒，只为一个 C 编号的 4,348 条证据生成授权快照 0.496 秒。建立无会话限制的授权快照 0.221 秒，MCP 第一页 0.261 秒，按关键词检索 0.330 秒。进程峰值 RSS 32,864 KiB，SQLite 主文件约 131 MiB。数据生成、磁盘缓存、语音图片推理和客户端展示未计入导入耗时。实际数据的文本长度、媒体数量、索引位置与存储介质会改变结果。

另在单核和每进程 768 MiB 虚拟地址空间限制下实测小样本 CPU 识别，降至 512 MiB 后部分语音任务跳过，其他测试仍可运行。见[本地识别的验证范围](media.md#验证范围)。操作系统和其他办公软件仍需内存，不可据此推算 Windows 整机最低要求。

### 扩展压力与中断检查

在 `b719984` 上，Linux x64、CPython 3.12，限制为一个逻辑 CPU 和 128 MiB 进程虚拟地址空间，执行 `python tests/benchmark.py --count 365000 --memory-mib 128`。单次合成结果如下。仅限文本和索引，不包含识别推理、图形界面或真实个人数据，测试主机的单核性能不代表旧办公电脑。

| 检查 | 本次观测 |
| --- | --- |
| 36.5 万条，23 个会话 | 初次索引 103.596 秒，再导入时全部跳过 15.113 秒 |
| 年度总览、仅本机会话清单 | 分别 3.785 秒、1.947 秒 |
| 本机关键词检索 457 条 | 0.032 秒 |
| 生成目录授权、只选一组 15,870 条、全年不限会话快照 | 分别 1.596 秒、2.672 秒、1.311 秒 |
| MCP 首页、按关键词取首页 | 分别 1.412 秒、0.321 秒，仅取单页 |
| 进程内报告的常驻内存峰值、SQLite 主文件 | 32,816 KiB、503,402,496 字节 |

在隔离的临时库中还测试了两个常驻 MCP 客户端并发消耗最后一条额度、两个同名会话以不同编号授权、未选的家庭私聊、预览和空范围替换。本人确认替换失败后，两端的旧授权都失效。混合识别队列用真实本机推理和模拟云请求测试了取消后立即强退、预留前后中断和恢复旧任务，未自动重发费用不明项。网络禁止访问，不能据此推断云服务商已正确扣费。

## 从干净源码复现

1. 使用单独的 64 位 Python 环境。仅安装锁定的 PDF 依赖后执行以下命令。原生组件、Windows 分发安装、SDK 和浏览器测试有单独入口。阅读测试结尾列出的实际跳过项。

```text
python -m pip install --require-hashes --only-binary=:all: -r packaging/test-requirements.txt
python -m unittest discover -s tests -v
python tests/benchmark.py --count 10000
python packaging/build_windows.py --sources
```

2. 在 Linux 使用 `python tests/benchmark.py --count 100000 --memory-mib 256` 复核规模。不要在含真实数据的目录中生成测试资料。测试会自行新建和清理临时目录。
3. 在有 Go 1.27.5 的机器上按[构建说明](windows.md#从源码构建)生成 ZIP、EXE 与校验清单。Windows PowerShell 下可在项目根目录执行以下命令。原生用例通过临时用户路径测试两种安装方式、配置冲突、旧配置恢复、保留资料、显式清除、故障修复与 PowerShell 引导器。受组织策略限制时保留安全策略，记录具体失败。

```powershell
$env:YEARTRACE_TEST_DIST = (Resolve-Path .\dist).Path
$env:YEARTRACE_TEST_BOOTSTRAP = '1'
python tests/test_install_windows.py -v
python tests/test_installed_agents.py -v
go -C licensing test -count=1 ./...
go -C licensing vet ./...
```

4. 离线识别可在安装后按[自检说明](media.md)运行 Check-Models.cmd，或使用 Windows 工作流的 models。协议验证选择 sdk。二者均不需要模型服务的 API Key。
5. 在单独的浏览器测试环境中运行以下脚本。Playwright 首次需要联网下载 Chromium，Linux 可能还需系统浏览器依赖。测试自身不操作用户的工作资料库。

```text
python -m pip install --require-hashes --only-binary=:all: -r tests/browser-requirements.txt
python -m playwright install --only-shell chromium
python tests/browser_flow.py --chromium bundled --width 1366
python tests/browser_intake.py --chromium bundled --width 1366
python tests/browser_cloud.py --chromium bundled --width 1366
python tests/browser_review.py --chromium bundled --width 1366
python tests/browser_channels.py --chromium bundled --width 1366
python tests/browser_visible.py --chromium bundled --width 1366
python tests/browser_agents.py --chromium bundled --width 1366
python tests/browser_options.py --chromium bundled --width 1366
```

## 真实环境试用记录

按设备逐项填写。没有条件的项目保留「未测」。向开发者反馈时提供系统和客户端版本、错误类别、合成样本和最短复现过程，移除本机用户名、令牌、凭据和所有工作材料。

- [ ] 在 Windows 10 与 11 x64 受支持版本各选一台，记录系统版本、CPU、物理内存、可用内存和剩余空间。核对安装包 SHA-256、实际防护提示、普通用户安装、开始菜单、诊断、中文路径、重复安装和卸载。测试包没有 Authenticode 签名。
- [ ] 先操作[合成演示](quickstart.md)，复核六月冲突与七月试点，检查导出的已确认 JSON。测试网页原生目录选择器、文件定位、输入法和缩放。
- [ ] 记录 WorkBuddy 桌面版本、账号权限和可选模型。先只调用状态，再授权 5 条合成记录。验证未授权时不能搜索、只可提交候选、本人撤销立即生效。切换账号或模型前撤销。用三条已确认事实试做一页汇报，检查引用、未决事项及贡献归属。
- [ ] 在所选本机 Coding Agent 中验证项目发现、技能调用、首次信任、只读状态、自行选择范围、提交候选及移除。切换账号、演示库与正式库时核对旧授权撤销。测试同名会话、跨年、主管称谓、错误归类和隐藏词。
- [ ] 经授权后按[微信实机核对](wechat-windows.md#后续实机核对)选择少量私聊与群聊，核对原始消息、时间、附件、引用和转发，记录导出工具与版本。重要月份逐月抽查，缺失数据保留缺口。
- [ ] 在无独显、8 GB 或更少内存的办公机上用短语音和截图试跑，核对 CPU、内存、等待时间及误识别率。暂停、重启、继续、重复导入，复查已完成数和缓存。GPU 另测驱动、显存和失败后 CPU 方案。
- [ ] 如确有必要使用云端，经组织与本人批准后才进行。检查[供应商条款和预算](cloud.md)，只选自制非敏感媒体，先取消报价确认零调用。对单件设限，再由本人决定是否实付验证，核对耗时、原文结果、账单和余额。此项可完全跳过。
- [ ] 撤销资料授权及测试凭据，核对保留数据卸载、重装和单独清理操作。确认原始工作文件、旧的连接器及其他技能不受影响。

- [ ] 真实 Windows 微信用本人创建的测试会话验证可见文字、遮挡、输入框、同名窗口、缩放、改选、标题变化和拒绝授权。核对[窗口使用边界](visible.md)与[静态索引限制](portable.md)。
- [ ] 实际准备售卖前核对[商户上线清单](commercial.md)，先在正式渠道的测试环境确认结算、查询、凭证重发、停用续费、退款与换机。测试版不得接收真实付款。
