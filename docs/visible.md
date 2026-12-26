# 从已打开的微信窗口摘录文字

**Windows 试验功能。** 适合手边有一段本人可查看且有权使用的聊天，却没有现成明文导出的情形。一次只尝试读取一个窗口当前显示的文字。没有经过真实 Windows 微信客户端验证，不能保证某个版本、账号、窗口或控件能提供文字。

## 先用一条非私人消息试试

1. 在本人当前 Windows 账户的微信里，单独打开一段自编测试消息。建议使用独立聊天窗口或合并转发记录窗口。把微信与年迹网页并排放置，让整条文字露出，收起侧栏、通知和其他无关内容。读取期间不要切换会话或移动窗口。
2. 在「资料导入 → 粘贴片段」展开「从已打开的微信窗口摘录（Windows 试验功能）」。确认允许显示窗口标题，点「列出微信窗口」。标题也可能包含姓名和群名，检查周围是否适合展示。
3. 从列表选择目标窗口。若存在多个同名窗口，先自行关闭无关窗口，再重新列出。选择后还需单独勾选本次摘录授权，点「读取所选窗口可见文字」。选择有效期 90 秒，只使用一次。下方已有文字时应先完成或清空原摘录。
4. 检查文字。标题、昵称、侧栏、时间标签和界面提示可能混入正文。一条消息也可能被拆成多个片段。请删除无关内容，回到原消息核实发言人、年月日和时分。相对时间、疑似错序或缺少身份的信息不要自行猜补。
5. 按下方格式整理，填写会话名等字段，先预览再逐条检查。**只有在本人进一步确认导入后，摘录才进入资料库。** 页面不会因读取成功就把内容提供给 Agent。对外披露需要另外授权，详见[隐私说明](privacy.md)。

```text
林舟 2025-03-18 09:00
请核对春季发布清单。

我 2025-03-18 09:15
已发送第二版。验收时间待确认。
```

读取结果中的“段”是控件文字数。分段顺序由客户端的无障碍控件树决定，不能当作实际时间顺序。保留重复文字以供本人判断。若需处理下一屏，请自行切换，重新列出并授权，核对两次摘录的重叠内容。无障碍接口无法补回折叠、过期或已删除的消息，也不能从「[语音]」恢复录音。图片、语音和附件请由本人另存后按[文件与明文导入说明](wechat.md)单独授权。

## 找不到窗口或读不到文字

- 先核对是否为普通桌面版微信、当前账户、当前 Windows 登录会话，且目标窗口没有最小化、被其他窗口遮住或移到其他虚拟桌面。桌面缩放、跨屏、会话切换、窗口改名或超时都可能导致本次失败。
- 客户端未公开无障碍文字、签名无法在本机核验、发行主体或程序名称变化、Windows PowerShell 5.1 或 .NET 组件不可用时，可能返回空列表或无法读取。受组织策略约束时，保留原策略和权限，不用管理员身份重试，不安装辅助驱动。
- 仍不成功就直接复制有权使用的片段并粘贴到年迹。工具不会主动读取剪贴板。内容不完整时保留疑问，切勿把空列表、零条或未截断的结果解释为历史聊天已全部覆盖。

## 具体访问范围

| 步骤 | 实现与限制 |
| --- | --- |
| 两次授权 | 本地网页先申请列出标题，后申请读取所选窗口。程序只接受明确布尔值。首次响应只有随机选择标识和窗口标题。标识绑定进程、启动时刻、线程、窗口句柄及标题摘要。重新列出后旧标识作废，过期或读取失败后须重新操作。进程详情、路径、原生错误和令牌不写入聊天资料 |
| 识别窗口 | 仅筛选名为 `Weixin`、`WeChat` 的进程，检查会话、Windows 用户 SID、本机固定磁盘、可执行文件名、签名发布者和版本资源。按匹配进程的线程查找非子窗口，不以桌面为查找根。仅申请有限进程信息和查询用户令牌的权限，不读进程内存 |
| 读取控件 | 再次检查窗口归属和标题，从选定的窗口句柄开始。跳过不同进程、离屏、密码、编辑、工具栏、子窗口等不适宜的控件。只收集可见、位于父区域内的文字或列表项叶节点。优先使用控件公开的可见文本范围，未提供该模式时尝试符合条件的叶节点的无障碍名称。不会读输入框内容 |
| 可见性边界 | 结合窗口状态、控件矩形、祖先裁剪及矩形四角和中心的窗口命中检查。只比较命中窗口归属，不读其他应用内容。无障碍名称由客户端提供，可能与屏幕文字不一致。局部遮挡、动画、消息刷新和同标题会话切换无法完全排除，请务必人工核对 |
| 限制与清理 | 每次列出最多 20 个窗口。读取时遍历上限为 1,200 个节点、深度 16，最多 200 段、每段 2,048 字符、合计最多 16,000 字符。过长片段跳过并标记截断。遍历时间预算 3.5 秒，辅助进程整体超时 14 秒。辅助进程结束即退出，无后台监听、滚动、自动点击、屏幕截图、密钥访问或云端调用 |
| 运行条件 | 仅在本人触发时调用系统 Windows PowerShell 5.1，使用微软 UI Automation 和 Win32 接口。脚本含需要本机编译的 C# 辅助代码，可能受执行策略、应用控制或受限语言模式约束。不请求提权，不修改执行策略、微信设置或系统配置。此入口不向 MCP 暴露窗口枚举或文字采集工具 |

采集阶段只返回本机临时编辑区。未写入年迹资料库的文字仍可能被本机浏览器、操作系统或组织审计策略保留。仅在有权处理该窗口全部可见内容时使用。手工整理的摘录缺少微信原始消息 ID 和完整上下文，重要结论仍应在原客户端或其他材料中核对。

## 技术依据和验证边界

2026 年 12 月 26 日核对以下原始资料。

- 微软 [UI Automation 概述](https://learn.microsoft.com/en-us/dotnet/framework/ui-automation/ui-automation-overview)、[AutomationElement.FromHandle](https://learn.microsoft.com/en-us/dotnet/api/system.windows.automation.automationelement.fromhandle?view=windowsdesktop-9.0)、[GetVisibleRanges](https://learn.microsoft.com/en-us/dotnet/api/system.windows.automation.textpattern.getvisibleranges?view=windowsdesktop-9.0) 及[无障碍名称](https://learn.microsoft.com/en-us/dotnet/api/system.windows.automation.automationelement.automationelementinformation.name?view=windowsdesktop-9.0)说明按窗口获取控件和可见范围的条件。微软特别说明 [IsOffscreen](https://learn.microsoft.com/en-us/dotnet/api/system.windows.automation.automationelement.automationelementinformation.isoffscreen?view=windowsdesktop-9.0) 不反映其他窗口遮挡情况。
- 微软 [EnumThreadWindows](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-enumthreadwindows)、[GetWindowThreadProcessId](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-getwindowthreadprocessid)、[WindowFromPoint](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-windowfrompoint) 和[进程权限](https://learn.microsoft.com/en-us/windows/win32/procthread/process-security-and-access-rights)为窗口筛选和归属核对依据。[WinVerifyTrust](https://learn.microsoft.com/en-us/windows/win32/api/wintrust/nf-wintrust-winverifytrust) 使用[仅本机缓存标记](https://learn.microsoft.com/en-us/windows/win32/api/wintrust/ns-wintrust-wintrust_data)，不为签名核验联网。离线结果不代表证书具有实时吊销状态。
- [WeChat Chat Exporter](https://github.com/zhangzhangwudi2-creator/wechat-chat-exporter/blob/40c65458b59d61fdd33c6cfa832537465c82fb71/README.md) 的 v1.0.0 公开说明提到微信 4.x 合并转发窗口、UIA 正文和发言者缺失。仓库标注 MIT，最后推送日期为 2026-11-26。参考公开说明和明文输出字段，未引入其代码、二进制或自动翻页能力。其宣称的兼容性和识别效果没有独立实测。
- 使用微软 [.NET Framework 4.8 引用程序集](https://www.nuget.org/packages/Microsoft.NETFramework.ReferenceAssemblies.net48/1.0.3)检查了内置 C# 源码的编译兼容性。引用程序集没有随包分发。`tests/test_visible.py` 使用模拟窗口验证二次授权、选择过期、错误脱敏、超时和长度限制。Windows Server 2022 和 2025 的[原生测试](https://github.com/Genius-Cai-wen-zheng/yeartrace/actions/runs/51928006304)实际加载了 PowerShell 和 UIA，未安装微信时空枚举通过。CI 如出现微信进程，会在读取标题前中止。

仍需在本人授权的 Windows 10/11 和实际微信版本上，用合成测试会话分别核对独立窗口、合并转发、缩放、局部遮挡、切换会话、缺失发言人和拒绝权限的表现。原生接口能加载不代表微信已向该接口开放消息。
