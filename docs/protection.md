# 保护已确认事项与本地资料

在办公室电脑上保存整理结果时，可以另存一份 **Windows 当前用户加密导出**。这是可选功能。原有 JSON 导出仍是明文，现有文件不会自动加密、删除或改名。

## 哪些内容受到保护

| 范围 | 实际效果 |
| --- | --- |
| 新生成的 `.dpapi` 文件 | Windows DPAPI 加密本年度本人已确认、未合并掉的工作事项。内容与常规 `yeartrace/1` JSON 导出一致，包括事项中的人员、项目、成果和证据摘要。文件名、路径、大小与文件系统时间仍然可见。 |
| 证据 | 包含本机证据编号、标题、时间、文件摘要值、状态与缺失提示。没有打包原聊天、附件或识别结果全文。手动写进事实的原文会随事项导出。编号只能在对应资料库中定位。 |
| 本机索引、识别缓存和原始材料 | 年迹不会自动加密 SQLite、日志文件、授权导入的微信导出文件、语音、图片或工作文档。请单独保护保存这些文件的位置。|
| 云服务凭据和设备令牌 | 使用独立的 DPAPI 用途标记，与事实导出分开保存。它们不会进入事实导出。 |
| WorkBuddy 与云识别 | 本操作不调用模型、不申请服务凭据、不上传文件。导出不会撤销已给出的资料共享许可。将明文交给模型或外部服务前仍需独立审核。 |

应用只使用 Windows 的用户范围保护，不自设密码，不生成通用解密密钥。通常只有原机同一 Windows 用户才能打开。已登录的同一用户启动的其他程序可能具备相同权限。托管域的漫游配置、恢复策略和管理员权限也会影响实际边界。加密文件不能用来证明撰写者身份或事实真实性。

## 保存与恢复

1. 先在本地时间轴核实年份、项目、人员和证据，确认需要导出的事项。加密导出不会带上待确认、推测、冲突或已排除的事项。
2. 选择本机、仅本人有权访问的目标文件夹。不要放入网络共享、同步盘、自动备份到个人云盘的桌面或共用电脑的公共目录。文件系统看似本机不代表不会被第三方程序同步。
3. 在本地网页进入「授权与隐私」，点击「检查保护状态与导出」并确认年份，再点「加密导出已确认事项」。也可以用下面的命令另存。网页生成的加密文件位于资料目录的 `protected` 子目录，默认是 `%LOCALAPPDATA%\YearTrace\data\protected`。如更改了资料目录，以网页返回的实际路径为准。不要将文件名或路径中的私密信息发给其他人。
4. 需要读取内容时，在原 Windows 用户下执行恢复命令，手动指定一个**不存在的本机 JSON 文件**。恢复只另存明文，不导入资料库，不恢复原始证据。用完后按组织的数据留存要求处置明文。

以下 PowerShell 示例假设 `C:\年迹个人归档` 已存在且访问权限符合要求。替换年份、路径和文件名。若要恢复网页生成的文件，请将第二条命令中的输入换成网页实际返回的路径。恢复操作不依赖当前资料库。

```powershell
$YearTrace = Join-Path $env:LOCALAPPDATA 'YearTrace\YearTrace.cmd'
& $YearTrace export --year 2025 --protected --output 'C:\年迹个人归档\2025年已确认.dpapi'
& $YearTrace restore-export 'C:\年迹个人归档\2025年已确认.dpapi' --output 'C:\年迹个人归档\2025年已确认-恢复.json'
```

支持单份不超过 16 MiB 的 UTF-8 JSON。先在内存中生成并加密，未成功加密时不会改写为普通 JSON。恢复时先解密并检查导出格式、年份和确认状态，再独占创建新文件。已有同名文件、网络路径、链接、Windows 设备名、备用数据流和不匹配的扩展名均会被拒绝。不创建明文临时文件。遇到可捕获的写入错误，按原文件句柄截断并请求删除。若断电、系统崩溃或存储介质损坏，请检查指定的恢复位置。应用无法保证清除内存、分页文件、系统快照、磁盘缓存或备份中的所有副本。

## 读懂 Windows 保护状态

- **卷支持 EFS** 表示文件系统报告支持加密。实际是否可用还取决于 Windows 版本、账户、证书和组织策略。
- **资料目录与索引文件的 EFS 属性** 分开读取。目录标记为加密不保证已有的 `yeartrace.sqlite3`、写前日志、临时文件或备份均受保护。索引属性显示未加密只说明没有读到 EFS 加密标记，整卷仍可能受 BitLocker 保护。
- **未知** 表示文件尚未创建、权限不足、位置不受支持或查询失败。年迹不查询 BitLocker 解锁状态、密钥或恢复密码，不更改磁盘设置。DPAPI 可用仅表示系统提供相应接口，具体账户仍可能无法加密或恢复。

企业设备请先联系 IT，遵守组织指定的 BitLocker、设备加密或 EFS 策略。BitLocker 保护卷离线时的数据，不能防止已解锁会话中的授权程序读取文件。EFS 依赖证书、私钥和恢复代理配置，默认并非所有 Windows 版本都能使用。不要自行更改组织策略，不要把恢复密码、证书私钥或用户配置上传给 AI。

## 更换设备、备份和删除

- 不要把 `.dpapi` 作为唯一备份。重装系统、删除旧用户配置、强制重置凭据、离开域或切换账户后可能永久无法恢复。文件复制成功、同一用户名或相同密码都不能保证跨设备可读。
- 在换机或注销旧账户前，先按单位流程在原账户试恢复一份合成样例，确认备份可用。需要迁移真实资料时，只在获准的加密存储内恢复并按 IT 规定转移。保留可追溯证据时，还要独立备份原始材料、对应资料库，以及组织要求的 BitLocker 恢复资料或 EFS 证书与私钥。
- “清除本地索引”不会清除已经导出的文件。完整卸载时若明确选择删除默认资料目录，目录内的 `protected` 文件也会一同删除。保留在其他位置的普通 JSON、恢复文件和加密文件要分别管理。
- 若恢复失败，请先保留原 `.dpapi` 和备份，不要覆盖唯一副本。确认使用原 Windows 用户、文件未截断、输出名未占用、父目录可写，再联系组织 IT。年迹没有绕过系统保护的恢复渠道。

## 复核依据

Windows 系统组件通过标准库 `ctypes` 调用，无新增第三方加密依赖。

- Microsoft [CryptProtectData](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata) 与 [CryptUnprotectData](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptunprotectdata)。
- [驱动器类型](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-getdrivetypew)、[卷能力](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-getvolumeinformationw)、[文件属性](https://learn.microsoft.com/en-us/windows/win32/fileio/file-attribute-constants)、[EFS](https://learn.microsoft.com/en-us/windows/win32/fileio/file-encryption) 和 [证书备份说明](https://learn.microsoft.com/en-us/windows-server/administration/windows-commands/cipher)。
- [BitLocker 概述](https://learn.microsoft.com/en-us/windows/security/operating-system-security/data-protection/bitlocker/) 和 [恢复指南](https://learn.microsoft.com/en-us/windows/security/operating-system-security/data-protection/bitlocker/recovery-overview)。
- [独占新建文件](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-createfilew)、[检查文件句柄的最终路径](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-getfinalpathnamebyhandlew) 和 [按句柄删除](https://learn.microsoft.com/en-us/windows/win32/api/winbase/ns-winbase-file_disposition_info)。

源码中的 `tests/test_protection.py` 使用临时目录和合成事实。Linux 运行模拟测试，Windows 另测系统 DPAPI、真实文件写入和错误回滚。仍需在企业管理的 Windows 10/11 上测试实际 EFS、域策略、BitLocker 恢复流程和换机备份。
