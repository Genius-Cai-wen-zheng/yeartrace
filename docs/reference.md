# 好记信源码研究与迁移决策

本次在用户已连接的 GitHub 安装中找到了与名称对应的[私有源码库](https://github.com/Genius-Cai-wen-zheng/haojixin)。只读检出并核对的提交为 `fac2d628427dceb6156b3d8c582ef84667096a90`。未运行其安装器、应用、真实用户回放或私人夹具测试，未修改、提交或推送该库。没有采用它的源代码或把私有工程打入 Windows 发行包。以下依据代码阅读，不能据此断定某一台 Mac 的运行结果。

## 架构与设计对应

| 阅读入口（相对参考仓库） | 观察到的设计 | 年迹的处理 |
| --- | --- | --- |
| README、docs/CURRENT_STATUS.md、docs/workflow.md、app/Zhengli/HaojixinKit/Sources | 主应用是 SwiftUI + Swift 引擎，保留的旧 Python 插件与当前主线有区别。应用、微信读取、本地索引和整理引擎分层 | 独立 Python 应用，安装时内置解释器。导出解析、SQLite、识别、任务、授权、服务和网页分开，模型决策留给 WorkBuddy |
| WeChatKit 的 Message、AppMessage、HistoryWindow、WeChatReadCheck，Engine/WeChatSource.swift | 会话解析、身份、引用、相邻消息、图片与语音来源是不同能力。完整原件和仅有缩略信息须区分 | 只处理授权导出和单独指定的普通附件。保留会话、发送者、原始消息 ID、引用关系、原文件和行序。缺失正文、接收者、声像附件时标示缺口。不会从附件名打开任意路径 |
| LocalStore/WeChatIngest.swift、IndexSchemaV4.swift | 读取进度依赖已完整写入的窗口，最大消息 ID 本身不能证明覆盖范围。解析失败和新字段有独立状态 | JSONL 分页提交，与任务位置同事务更新。中断时回到已提交记录。用内容和来源标识判重，标记解析失败。年迹没有原生微信分片完整性信息，永不承诺覆盖全部会话 |
| Engine/PermissionRecheck.swift、Permissions.swift、OnboardingTrial.swift | 将状态检查、引导和实际授权分离，支持部分可用和不可用状态 | 查看硬件不自动取数。选择目录、MCP 披露、模型下载、云服务凭据与每批上传分别确认。演示资料库与正式库隔离 |
| Engine/Voices.swift、VoiceIngest.swift、RecognitionBackup.swift | 语音采用系统本地识别，区分资源是否安装、输入缺失、不可读和置信不足。按批次缓存结果并允许下次处理 | Windows 默认轻量 Vosk，可选 whisper.cpp。以输入摘要和引擎指纹缓存，区分失败、跳过、部分识别。不同识别器的置信度不可直接套用，统一作为待复核文本 |
| Engine/VisionOCR.swift、OCRTiles.swift、OCRGate.swift | Apple Vision 识别文档与中英文文本，大图分块，单通道限制并发与取消开销 | 不照搬 Apple API。Windows 采用受限子进程和序列任务，资源不足时缩小或跳过，保留原件位置。未实现 Vision 的复杂表格结构重建 |
| Engine/MCPServer.swift、MCPConfirmation.swift、MCPTools.swift，plugins/haojixin 的 MCP 清单与 wechat-inbox 技能 | 原生服务提供逐行 JSON-RPC，技能协调按需检索、确认和错误恢复。工具声明和宿主能力以连接为准 | 采用通用 stdio，权限由本地数据库校验。MCP 只可查询和新增候选，不可修改已确认事实或执行任意命令。技能从年度事实、网页复核进入衍生内容，不写系统日历、通讯录或提醒事项 |

## 特意保留的边界

好记信有 macOS 特有的权限、资料来源与系统服务。Windows 版本不复用其钥匙串、Apple 语音资产、Vision、LaunchAgent 或数据库接入逻辑。客户端合法迁移不等于第三方可读取，用户只有微信备份时可以改用少量本人摘录、另存的附件和文件目录。查看[微信版本核验](wechat-windows.md)、[导入规范](wechat.md)和[架构](architecture.md)。


## 跨平台可读索引

对照参考仓库 `LocalStore/MessageIndex.swift`、索引 schema、消息标识和独立识别库定义，年迹编写了与原程序独立的 Python 导入器，使用本人选择的 V3 或 V4 消息静态副本，以及可选同源 V2 识别副本。未复制 macOS 客户端接入模块和原始用户数据，未在好记信仓库生成或修改文件。主键、只读打开、状态、重复记录、识别匹配与失败边界见[静态副本说明](portable.md)。测试仅由合成表和消息组成。应用重新签名本身只涉及代码身份和完整性，不能据此推断历史数据已经以何种形式保存或能够全量迁移。
