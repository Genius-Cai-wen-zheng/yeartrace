# 私有试用包的交付与复验

仓库根目录的 `dist/` 是 Windows CI 构建的六个文件。附加的 `YearTrace-Start.html` 从同一安装包摘要、本次提交号、仓库提示词和六幅合成示例画面生成，放在独立目录。它在浏览器本机比对 EXE，不发起网络请求或安装。示例截图截自本项目 2025 年演示库，重新制作时使用合成材料并逐张检查。不要添加私人截图、支付账号、生产凭证或客户数据。

## 构建和校验

1. 以私有仓库默认分支的目标提交为准。运行 `windows.yml`，同时勾选 `models` 和 `sdk`，并运行或等待该提交的 `browser.yml`。需要 Windows 完整的 7 个作业、两个平台的浏览器作业均成功。使用新运行的 ID。不要把 PR、分支名、旧包或某次局部重跑的旧附件作为依据。
2. 在目标提交的干净工作树下载该轮 Windows 构建的 `YearTrace-Windows-x64`，核对 Actions 记录的摘要并解压到空目录。不要混入本地重建的 ZIP 或 EXE。执行下列命令生成图解。源码归档没有 Git 元数据时要另外传入 `--commit` 和完整的 40 位提交号。
3. 创建仅限当前私有仓库的预发布草稿，目标必须是同一完整提交号，标题和标签要与版本一致，标签格式如 `v0.1.0`。把 EXE 与离线图解的 SHA-256 小写值、目标提交、完整测试链接、使用限制和签名状态写入说明。记录草稿的数字 ID。不要在仓库设置或脚本里放个人令牌。

```powershell
python packaging/guide/build.py dist delivery/YearTrace-Start.html
(Get-FileHash dist/YearTrace-Setup-x64.exe -Algorithm SHA256).Hash.ToLowerInvariant()
(Get-FileHash delivery/YearTrace-Start.html -Algorithm SHA256).Hash.ToLowerInvariant()
```

## 可选的手动附件上传

在 GitHub Actions 选择 `Verify and attach a private Windows draft`，选择默认分支，在 `release_id`、`build_run` 和 `browser_run` 中分别填入草稿、完整 Windows 运行、浏览器运行的数字 ID。只在需要准备附件时手动调用。该流程不会创建仓库、标签、草稿或发布版本。

- 第一个作业只有读取仓库和 Actions 的权限。核实私有仓库、默认分支当前提交、CI 工作流与原始仓库、完整作业集、产物摘要、文件清单与体积，生成图解。交接产物仅留存一天。
- 第二个作业用本次运行内的短期令牌。同一草稿串行执行。只接受第一个作业传回的产物 ID 与摘要，不执行下载的任何脚本或安装包。每项上传前确认最新提交、数字草稿 ID、预发布状态、标签、目标和说明中的摘要。只向 GitHub 官方上传主机提交列出的文件。已有同名同摘要附件会复用，内容不同则中止。
- 遇到失败先核实权限、标签和草稿状态。若有上传中断或同名冲突，保留现场核查。过期时重新执行整个流程。只有在审核完整附件、摘要和测试链接后，仓库负责人再决定是否发布。发布后再核对标签指向和七个附件的摘要。对外商业分发还需要签名、许可和隐私审核。
