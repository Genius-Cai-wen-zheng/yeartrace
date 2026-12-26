# 年迹 YearTrace

**先把这一年的工作核对清楚，再决定写什么。** 年迹是面向 Windows 10/11 x64 的本地工作资料库，可接入 WorkBuddy、Codex、Claude Code、Kimi Code 和其他支持本机 stdio MCP 的工具。它整理你选定的聊天摘录、语音、截图和工作文件，把事项和证据放到一个可编辑的年度时间轴中。年迹不调用大语言模型，也不需要大模型 API Key。

**试用版 0.1.0**　[安装与卸载](docs/windows.md) · [第一次使用](docs/quickstart.md) · [WorkBuddy 教程](docs/workbuddy.md) · [其他 Agent](docs/agents.md) · [复制提示词](prompts/YearTrace-Agent.txt) · [验证结果与限制](docs/verification.md)

![合成演示库的年度回顾，含每月事项、工作时间轴、项目和待复核事项](docs/assets/review.png)

## 五分钟试用

1. 从可信发布者取得 `YearTrace-Setup-x64.exe` 并独立核对 SHA-256，双击按当前用户安装。也可完整解压 `YearTrace-Windows-x64.zip` 后运行 `Install.cmd`。两种安装方式均内置独立 Python、SQLite 和 PDF 解析器，无需自行安装 Python 或 Node.js。试用包尚无数字签名，不要关闭安全防护。
2. 在 Windows 开始菜单打开 **年迹演示**，也可运行 `%LOCALAPPDATA%\YearTrace\Demo.cmd`。选择 2025 年 6 月，查看冲突记录，再核对 7 月试点的证据。演示材料全部虚构，独立保存。
3. 打开正式库 **年迹 YearTrace**。在「资料导入」选择一份本人有权处理的明文导出、好记信消息索引静态副本，或在「粘贴片段」核对少量聊天文字。另选工作文件夹，限定时间、会话和排除项。在「任务中心」查看清点、速度、预计剩余时间和失败原因。
4. 在「证据库」检查原始时间和对应文件。按需选择「语音与图片」安装离线识别组件。先在本机试跑 5 件，速度不合适可缩小批次。云识别可选，费用与上传须单独确认。
5. 打开「会话筛选」。先在本机看有哪些工作群，填入重点项目、群名、老板或主管的备注。群名和称谓只是线索，按 C 编号核对同名会话。建议先选 1–5 个工作群或私聊，按月查资料。
6. 需要 Agent 协助时，默认安装已尝试为 WorkBuddy 配置技能和连接器。在其他客户端可通过「授权与隐私 → 选择客户端与安装技能」配置独立工作区，完成客户端信任与启用。可以先只授权会话目录，名称和每个会话最多 80 字的末条摘录均须另选。预览后再给指定会话授权证据。

> 使用年迹 Skill。先查连接状态并说明哪些内容可能交给所选模型。只看已授权目录，先推荐最值得核对的 3 个工作群，再看我指定的主管或重要协作人，给出 C 编号和理由。等我选定范围后，每月先读 3–5 条，围绕交付、验收和汇报查证据，必要时再单独核对文件。区分个人与团队贡献，按证据编号提交候选，标记缺口和冲突。等我核对时间轴后再问需要什么材料。

在网页核对每条事项，补充、合并、排除或确认。需要撰写时切换为「仅本人确认的事项」授权，再由所选 Agent 结合角色和场景生成年度总结、项目复盘、述职、汇报 PPT 或交接材料。也可以不授权模型，直接在本地导出已确认 JSON。

## 可以交给 WorkBuddy 的安装请求

> 我已提供年迹的 Windows x64 安装包和可信 SHA-256。请先比对摘要，使用本机普通用户权限运行安装器的 --quiet 模式，保留现有连接器，并运行 Diagnose.cmd --quiet。若工具权限、客户端策略或同名配置冲突，请告诉我具体原因。不要替我确认资料访问、下载可选模型、上传文件、开通服务或填写凭据。最后请引导我重启 WorkBuddy 并试用演示库。

官方资料支持自定义技能、连接器和本地命令配置。用户策略、账号与客户端版本会影响发现与授权。尚未在真实 WorkBuddy 客户端验证从私有链接到无人值守安装的全过程。源码仓库不等于已安装插件，详见[官方依据和兼容性矩阵](docs/workbuddy-research.md)。

**换用其他客户端**时，请看[通用安装和分阶段提示词](prompts/YearTrace-Agent.txt)。仅使用其他客户端时，安装 EXE 可带 `--quiet --skip-mcp --skip-skill`，然后在本地网页为实际客户端创建工作区。工作区不会替你安装第三方客户端。没有文件和命令权限的远程 Agent 无法自行连接你的电脑。不同客户端的配置路径、信任提示和 Skill 发现方式见[兼容性说明](docs/agents.md)。

## 范围与限制

| 能力 | 本版边界 |
| --- | --- |
| 微信资料 | 支持 UTF-8 JSON / JSONL / CSV、ChatLab 标准字段、部分 WeFlow 与 EchoTrace 明文结构、多份勾选和手工核对片段。支持好记信 V3/V4 静态明文消息索引和同源 V2 识别副本。Windows 还可试读本人选定窗口的可见文字。**不解析微信原始加密数据库或迁移备份，不能保证历史齐全**。聊天中提到的附件需另行授权普通文件目录 |
| 工作文件 | Word、Excel、PowerPoint 现代格式，ODF、PDF 文字层、TXT、Markdown、CSV、图片及常用音频。旧版 Office 等仅保留元数据。扫描 PDF 需自行导出图片再 OCR。文件时间只能提供线索 |
| 识别 | 默认在本地使用 Vosk 与 Tesseract，可选 whisper.cpp CPU 或 CUDA。额外模型按需下载并校验，支持预下载后离线安装。云端提供腾讯、阿里、百度及火山的指定产品，受账号资格、收费、地域和服务条款限制 |
| 长任务 | 使用持久任务、重启检查点、按内容缓存、暂停、继续、取消和手动重试。未得到有效速度样本时不虚构 ETA。云识别预留按每件向上取整至分，实际账单由云服务商确定 |
| 时间轴 | 年月日、项目、人员、关键词和状态过滤，项目进展、里程碑、工作成果、原文及原件定位、重复合并和人工确认。语音误字、遗漏、推测和冲突需回原件检查 |

**隐私提醒**　索引和识别结果默认保存在本机，SQLite 没有内置加密。WorkBuddy 等客户端可能把得到的片段和对话发送给所选模型服务。MCP 会话共用同一份临时授权，切换账号前请先撤销。可选云端识别的原始媒体上传独立于此授权。凭据仅在本机 Windows 页面输入，使用 DPAPI 保存。请先阅读[安全说明](docs/privacy.md)。

**版本与订阅**　当前试用包不收费，没有默认套餐、价格或扣费渠道。已预留商家端结算、续期、取消和权益凭证接口，详见[订阅说明](docs/subscription.md)与[商用准备](docs/commercial.md)。本机资料保护与订阅分开，详见[加密导出与恢复](docs/protection.md)。

## 从源码运行

需要 Python 3.12 及以上，建议使用 64 位 Python 3.12–3.14。可选原生识别器只在已锁定的平台组合上启用。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --require-hashes -r packaging/test-requirements.txt
.\.venv\Scripts\python.exe -m yeartrace doctor
.\.venv\Scripts\python.exe -m yeartrace web --demo
```

类 Unix 系统用 `.venv/bin/python`。基础包不需要应用服务器或数据库服务。以下命令从源码根目录执行，假设正在使用已安装依赖的解释器。下面的导入只使用随包合成示例。执行授权命令前务必核对路径。

```text
python -m yeartrace --home ./trial chat examples/messages.jsonl --start 2025-01-01 --end 2025-12-31 --authorized
python -m yeartrace --home ./trial files examples/files --start 2025-01-01 --end 2025-12-31 --all-dates --authorized
python -m yeartrace --home ./trial web
python -m yeartrace --home ./trial revoke
python -m yeartrace --home ./trial jobs
python -m yeartrace --home ./trial export --year 2025 --output ./confirmed-2025.json
```

网页运行时请在任务中心操作队列。操作结束点「退出服务」，随后再使用独占型 CLI。保持开发库与个人资料分离，不要把资料库、模型缓存、私有配置、云凭据或真实聊天提交到 Git。

## 测试与构建

```text
python -m unittest discover -s tests -v
python tests/benchmark.py --count 10000
python packaging/build_windows.py --sources
python packaging/build_windows.py
```

常规试用版的最后一步需 Go 工具链并访问固定的官方输入，也可用已核验缓存离线构建。产物在 dist。Windows CI 和浏览器 CI 分开运行，按需开启真实 CPU 识别与官方 MCP SDK 联调。详细复现条件见[验收记录](docs/verification.md)。

| 继续阅读 | 内容 |
| --- | --- |
| [导入说明](docs/wechat.md) · [微信版本核对](docs/wechat-windows.md) | 数据格式、常见缺口、官方迁移边界与公开项目选择 |
| [好记信静态副本](docs/portable.md) · [Windows 窗口摘录](docs/visible.md) | 只读导入、分段复核、辅助功能限制 |
| [本地识别](docs/media.md) · [离线助手](models/README.md) · [云服务](docs/cloud.md) | 硬件档位、下载、实测、国内服务开通、充值、价格与限额 |
| [技术架构](docs/architecture.md) · [隐私](docs/privacy.md) | 索引结构、授权快照、程序进程、恢复与清理 |
| [依赖与许可证](docs/dependencies.md) | 上游仓库、版本、哈希、许可与兼容限制。私有源码库另含 docs/reference.md 研究记录，安装包不含该文件 |

第三方软件、模型与合成测试素材分别遵守其原授权。项目所有者尚未指定年迹自身的对外开源许可。
