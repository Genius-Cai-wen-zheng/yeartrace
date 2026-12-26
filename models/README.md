# 离线识别组件

- 联网电脑打开 `Prepare-Models.cmd`。默认准备 Windows 版的语音、解码和图片组件，约 96.5 MB。
- 复制助手显示的整个 `YearTraceModels` 文件夹到目标电脑的 `%USERPROFILE%\Downloads`，无需解压。
- 在已安装相同版本年迹的目标电脑退出网页服务，打开 `Install-Models.cmd`，选择相同组件。只读本地缓存，不发起下载。
- 双击 `Check-Models.cmd`，仅用随包提供的合成语音和图片离线检查已安装的组件，无需授权读取工作文件。
- 上述双击助手使用 Windows 安装版内置的运行环境。源码版、离线校验、单独组件、GPU 和许可说明见[完整使用指南](../docs/media.md)。
