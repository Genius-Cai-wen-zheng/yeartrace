# 本人微信资料导入与开源来源核对

## 能读到什么

年迹可导入用户有权使用的明文聊天记录及独立保存的普通附件。仅凭微信客户端版本号不能保证取得导出。客户端目录、加密数据库、迁移包、手机备份和图片缓存均不属于年迹的导入格式。没有自动安装第三方微信读取程序，不获取凭据或密钥，不读取客户端内存。[腾讯帮助中心逐项核验](wechat-windows.md)记录了 3.x 和 4.x 的变化。

### 先按手里已有的材料选择

| 情况 | 入口 | 范围与核对 |
| --- | --- | --- |
| 好记信已经整理过 | 「单份导出」选 [V3/V4 消息索引静态副本](portable.md)，可选同源 V2 识别静态副本 | 仅读本人明确选择的普通明文 SQLite 副本。清点后按需导入，核对消息和识别文字的来源，拒绝活动、加密、带日志或格式不符的库 |
| Windows 微信里能看到 | 「粘贴片段」展开[可见窗口摘录](visible.md) | 仅可见窗口内客户端实际提供的辅助功能文字。需先选窗口再单独许可本次读取，预览后再保存。未核实真实客户端可见性 |
| 有明文输出 | 单份或多份导入 | 查看下方格式，验收时核对会话总量、日期断档、错行和失败记录 |
| 只有普通附件 | 「文件与附件」另选目录 | 文件时间与哈希只作关联线索，可手工补充事实和证据 |

### 没有现成导出

1. 在本人的微信会话中找到可合法使用的消息，核对真实日期、发言者和上下文。若聊天界面只有相对日期，先查实再填。不要从邻近消息或文件时间推断。
2. 在「资料导入 → 粘贴片段」填会话名、群聊或私聊，在本机粘贴类似下方内容。先预览，确认分段后再入库。每次上限 200 条、24000 字符。程序不主动读取剪贴板。
3. 附件由本人在原会话核实后另存至独立目录，在「文件与附件」中单独授权。文件名、可用的 SHA-256、项目与上下文帮助发现关联。哈希相同表示字节相同，不能证明已发送、已读或已验收。

```text
林舟 2025-03-18 09:00
请核对清单。

我 2025-03-18 09:15
已核对，两项待确认。
```

完整日期头支持年、月、日或常见分隔符和时分，秒可选。也可以粘贴带完整日期的 `[2025年3月18日 9:00] 林舟: 内容` 或 `- **[2025-03-18 09:00] 林舟**: 内容` 消息行。Markdown 的汇总、分隔线和导出信息需自行移除。不同版本的剪贴板格式仍需核对。粘贴记录保留会话和行号，没有磁盘原件。若正文中也出现类似时间头，请在预览中检查是否误分。跨批同会话、发言者、秒和正文完全相同的片段可能判重。

### 已有导出

- 「单份导出」选择一个 UTF-8 文件，可有 BOM。「多份导出」只列指定目录本层，逐份勾选，最多 300 个文件。请选聊天导出，普通 JSON/CSV 也可能出现在候选列表。每份独立跟踪进度，支持准确会话名列表和排除项，排除优先。
- [聊天样例](../examples/messages.jsonl)与[附件样例](../examples/files/)使用合成数据。选择 2025 年查看聊天。样例文件的修改日期可能是解压日期，文件导入可勾选包含其他日期，再从聊天记录「查看原文与关联」跳转。
- JSON 支持顶层数组或含 messages 数组的对象，最大 32 MiB。大记录建议 UTF-8 JSONL，每行上限 2 MiB。CSV 首行为列名，包含换行、逗号或双引号的单元格需按 CSV 规则加引号。无法确定格式的行计入失败。JSONL 和 CSV 可从任务检查点续跑，恢复时可能重新顺序读到该位置。
- 一份导出只应对应一个账号。同名联系人或会话不一定是同一身份。多账号宜使用不同资料库。重复导出请尽量保留原路径和稳定 ID。更换路径会保留为不同来源，不能直接累加成果。

| 建议字段 | 其他可识别字段示例 | 说明 |
| --- | --- | --- |
| time | timestamp、createTime、时间、发送时间、消息时间 | 必需。ISO 日期时间、常见斜线日期、Unix 秒或毫秒。无时区按北京时间，有时区换算到 UTC+8 |
| chat | conversation、会话、群名、聊天对象 | 必需，也可来自 meta.name 或 session.displayName 等 |
| chat_type | 会话类型、meta.type | group、private、群聊、私聊 |
| id | platformMessageId、msg_id、消息ID、localId | 原平台 ID 优先，缺失时按记录位置定位。没有 ID 的文件重排后需重新核对 |
| sender、recipient | senderDisplayName、accountName、发送者、接收者、receiver | 未知字段保持缺失。群聊接收对象为群，不代表每位成员已读 |
| type、text | 类型、消息类型、content、内容、消息内容 | 支持 ChatLab 数值类型和中文类型。转发对象可保留为结构化文本，无法展开未提供的原始记录 |
| reply_to、quote、forwarded | replyToMessageId、引用内容、转发记录 | 引用匹配要求来自同一文件、会话名和会话 ID（若提供）。转发发言不能归为当前发送者完成的工作 |
| attachment、sha256 | filename、fileName、附件、文件名、附件SHA256 | 路径只取末级文件名，不根据消息下载。导出自报摘要仍应对照原件，不验证来源真实性 |
| project | 项目 | 导入时指定的项目标签优先，用于缩小检索范围 |

识别 [ChatLab v0.0.2 标准](https://github.com/ChatLab/ChatLab/blob/b61ea50aeafb384f4b45f3f93d262c55642504c8/docs/cn/standard/chatlab-format.md)的 header、member、message 和 JSON 元信息。优先使用消息发生时的群昵称或账号名称。若消息仅有发送者 ID，可从 JSON members 或同会话前置的 JSONL member 数据中查找显示名，在证据中保留待核对提示。仅在内存中处理最多一万个成员映射，姓名或编号超过 128 字、冲突或后置的条目不会用于补名。未发言成员、头像和角色不入库。方向字段与导出者身份矛盾时标出冲突。不同文件中的同内容、同身份、同时间记录会提示疑似重复导出，仍保留来源。WeFlow / EchoTrace 兼容限定为已有的 session + messages 结构，依据[字段说明](https://github.com/ChatLab/ChatLab/blob/b61ea50aeafb384f4b45f3f93d262c55642504c8/packages/parser/src/formats/weflow.ts)和[另一格式的声明](https://github.com/ChatLab/ChatLab/blob/b61ea50aeafb384f4b45f3f93d262c55642504c8/packages/parser/src/formats/ycccccccy-echotrace.ts)独立实现，未复制其解析器。没有做真实用户导出集的兼容性认证。

### Windows 合并转发窗口的明文交换

参照公开项目的[窗口导出说明](https://github.com/zhangzhangwudi2-creator/wechat-chat-exporter/tree/40c65458b59d61fdd33c6cfa832537465c82fb71)，年迹可单独接收带 `title`、`exported_at`、`message_count`、`messages` 的 JSON，以及每行一份此结构的合并 JSONL。消息使用 `sender`、`time`、`texts`。程序逐段展开文字，保留行号与段内位置。标题是线索，真实聊天对象、发言人和时区仍需在原会话核对。导出时间不能补充缺失的消息时间。记录标注数有差异时给出警告。

以下仅为合成输入。

```json
{"title":"合成工作组","exported_at":"2026-01-18 14:12:00","message_count":1,"messages":[{"time":"2025年4月7日 10:05","sender":"林舟","texts":["整理了交付清单","尚待验收"]}]}
```

## 公开项目筛选

以下为 2026-12-26 对公开仓库元数据、README、授权说明和格式资料的观察。最后推送不一定是稳定发布。仅研究可读交换格式、公开说明与本机可见控件的适用范围。没有将这些应用或其代码作为运行依赖。依赖和自动化安装来源见[来源清单](dependencies.md)。

| 项目 | 状态与授权观察 | 兼容、完整性与选型 |
| --- | --- | --- |
| [WeChat Chat Exporter](https://github.com/zhangzhangwudi2-creator/wechat-chat-exporter/tree/40c65458b59d61fdd33c6cfa832537465c82fb71) | MIT，核对提交 40c6545，最后推送 2026-11-26 | 项目面向 Windows 微信 4.x 的合并转发窗口，公开说明存在昵称和控件缺口。仅兼容可读输出，年迹的单窗口摘录独立实现。未引入第三方读取程序 |
| [ChatLab](https://github.com/ChatLab/ChatLab) | 核对提交 b61ea50，AGPL-3.0，仓库显示 2026-12-25 有更新 | 文档给出消息类型与 JSONL 结构，适合作为交换格式。字段为空和撤回的原文无法自动补齐 |
| [WeFlow](https://github.com/hicccc77/WeFlow) | 观察到 [v1.7.0](https://github.com/hicccc77/WeFlow/releases/tag/v1.7.0) 发布于 2026-12-20。[LICENSE](https://github.com/hicccc77/WeFlow/blob/main/LICENSE) 为 CC BY-NC-SA 4.0，有非商业和相同方式共享约束 | 有 Windows x64 说明，不据此保证支持当前 4.2 客户端。仅兼容上述已有明文结构，不内嵌或自动安装 |
| [EchoTrace](https://github.com/ycccccccy/echotrace) | MIT，README 明示停止维护，仓库最后推送 2026-03-20 | 仅历史导出字段适配。对新客户端可靠性无法保证 |
| [WechatExporter](https://github.com/BlueMatthew/WechatExporter) | GitHub 标注 GPL-2.0，仓库显示 2026-11-22 更新 | 导出备份类工具，未验证当前 Windows 微信原生库兼容性。未嵌入，不能据此保证多媒体完整 |
| [PyWxDump](https://github.com/xaoyaoo/PyWxDump)、[chatlog](https://github.com/sjzar/chatlog)、[WeChatMsg](https://github.com/LC044/WeChatMsg) | 当前主线仅见停止、说明或文档等，未确认现行可用的源码授权与维护链 | 不依赖历史二进制、不自动安装未知分支，不把旧版本支持承诺套用到 4.x |
| [WeChatFerry](https://github.com/lich0821/WeChatFerry) 与[同名另一仓库](https://github.com/wechatferry/wechatferry) | GitHub 均标 MIT，可见最后推送分别为 2026-07-10 与 2025-07-18 | 客户端自动化不是已有明文交换接口。未测试版本兼容，不纳入授权范围或安装链 |

按候选名查询的 ChatLab-dev/chatlab、LC044/MemoTrace、wjf0214/WeChatBakTool、ParanoiaHK/WeChatBakTool 在核对时未能从 GitHub 取得相应公开项目元数据，不作为可信下载源。受限、失效或名称改变均有可能。没有从未经核验的镜像补齐第三方代码。
