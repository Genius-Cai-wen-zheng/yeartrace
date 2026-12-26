# 第三方来源、许可证和构建核验

核对日期为 2026-12-26。年迹基础包内含 Windows x64 Python 运行时、一个纯 Python PDF 解析库和本项目程序。可选识别组件仅在本人选择下载或离线导入后使用。下文区分随包再分发、按需安装、开发测试和仅供参考的来源。许可概括供工程核对，具体权利与义务遵循各原始许可证和合同。

## 随 Windows 基础包分发

| 软件与来源 | 固定版本与用途 | 许可和处理 |
| --- | --- | --- |
| [CPython](https://www.python.org/downloads/release/python-31411/) · [Windows 嵌入发行版](https://docs.python.org/3.14/using/windows.html#the-embeddable-package) | 3.14.11 x64 标准 GIL 构建，含标准库、SQLite 3.50.4、OpenSSL 3.5.10 等。适用于本包的 Windows 10/11 x64 目标 | Python 软件基金会许可 PSF-2.0 及随附历史与第三方条款。保留原始 `app/runtime/LICENSE.txt`。仅修改 `python314._pth`，增加本应用与专用库目录。解释器程序、DLL 和原生扩展使用上游二进制 |
| [SQLite](https://www.sqlite.org/copyright.html) · [FTS5](https://www.sqlite.org/fts5.html) | 使用 CPython 内置 SQLite，索引使用 FTS5 trigram，安装时检查可用性 | SQLite 核心为公有领域。未另外下载或再分发 SQLite 服务器 |
| [OpenSSL 3](https://openssl-library.org/source/license/) | 由 Python 自带，支持可选 HTTPS 下载和服务连接 | Apache-2.0，保留上游随附许可 |
| [pypdf](https://pypi.org/project/pypdf/6.21.4/) · [源码](https://github.com/py-pdf/pypdf) | 6.21.4，纯 Python wheel，处理可读文字层。未引入解密扩展 | BSD-3-Clause，原始许可位于 `app/lib/pypdf-6.21.4.dist-info/licenses/LICENSE` |
| [Go](https://go.dev/dl/) · [许可](https://go.dev/LICENSE) | 本次 EXE 采用 Go 1.27.5 的标准库与编译器，目标 windows/amd64，禁用 cgo、在线模块解析和工具链自动切换。ZIP 独立运行，无需 Go | BSD-3-Clause。保留 `app/notices/go-LICENSE.txt` 与 `go-PATENTS.txt`。安装器源代码位于 `packaging/windows_setup.go` |
| [合成识别样本](../tests/test_media_fixtures/README.md) | 使用 [Noto Sans CJK SC 2.004](https://github.com/notofonts/noto-cjk)、[MeloTTS 中文模型](https://huggingface.co/myshell-ai/MeloTTS-Chinese)和 [sherpa-onnx 2.0.4](https://github.com/k2-fsa/sherpa-onnx) 制作，附带自编短句的 PNG、WAV 和 SILK | 字体为 SIL OFL 1.1，MeloTTS 为 MIT，sherpa-onnx 为 Apache-2.0。保留 `MeloTTS-LICENSE.txt`，未分发字体、合成模型或合成引擎 |

CPython 的官方 [SPDX 物料清单](https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip.spdx.json) 原样保存在 `app/notices/`。它列出上游构建相关代码及来源，不能据此认定每个列名都作为独立模块安装。部分组件许可标为 NOASSERTION，应结合 CPython 原始许可和对应上游条款核对。

**Microsoft 可再发行代码的附加条款。** 使用和再分发本安装包时须遵守 `app/runtime/LICENSE.txt` 中的 “Additional Conditions for this Windows binary build”。保留微软版权、商标及专利标识，不得暗示微软背书，不得将该可再发行代码分发到微软条款不允许的平台，不得用于恶意、欺骗或违法程序。再分发者须按原文要求对下游分发和最终使用设置相应保护条件。非随包提供的可选运行库仅从[微软官方 VC++ Redistributable 说明](https://learn.microsoft.com/zh-cn/cpp/windows/latest-supported-vc-redist)获取。

## 构建输入和可复核的来源清单

`python packaging/build_windows.py --sources` 离线输出 JSON。安装后同一份清单位于 `app/notices/sources.json`，包含基础依赖下载 URL、SHA-256、演示样本摘要、按需组件的文件长度、平台选择和解压目录摘要。不需要执行可选工具就能复查这些记录。

| 构建输入 | SHA-256 |
| --- | --- |
| [CPython 3.14.11 amd64 嵌入 ZIP](https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip) | `52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964` |
| [该发行版的官方 SPDX](https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip.spdx.json) | `7183fc1df472e219e802993ea8d0bd71349e9abda58e4af4cee200f8d4c5b40a` |
| [pypdf 6.21.4 的 PyPI 发布元数据](https://pypi.org/pypi/pypdf/6.21.4/json)中的 py3-none-any wheel | `33e4fb41ca352810eb4e9838aa0d82d6888a5f8bf682f43e99cce5faa666255c` |
| [本次跨平台构建的 Go 1.27.5 Linux amd64 工具链](https://go.dev/dl/go1.27.5.linux-amd64.tar.gz) | `174b28eaedab04ef98bf14ee72d24122d14f66fcde618c76028b61d9f88fff91` |

构建器验证三项固定下载输入，缓存命中也会复核。首轮跨平台构建另对照 Go 官方下载页的工具链摘要。GitHub Actions 使用固定版本的 setup-go 安装工具链。包内清单检测应用文件损坏，外部 `SHA256SUMS.txt` 面向最终分发文件，两者均不能单独证明发布者身份。本次试用版未对安装程序作 Authenticode 签名，也没有完成面向所有上游的独立签名审计。请通过可信的独立渠道核对发行摘要。

升级上游版本时，同时更新源码中的固定 URL、哈希、平台选择、依赖列表和许可证。重新运行单元测试、安装与卸载、MCP、真实合成 PDF、识别组件和低内存测试，确认无意外依赖后再分发。

## 可选离线识别组件

版本来自 `yeartrace/media/_lock.py`。当前基础安装包不含下列二进制和模型。对外提供二次打包的离线缓存前，须另行核对所有原生库和模型的再分发条件，尤其是 CUDA 和所用编解码器。详见[本地识别说明](media.md)。

| 按需组件 | 作用和许可核对 |
| --- | --- |
| [Vosk API 0.3.45](https://pypi.org/project/vosk/0.3.45/) 和 [vosk-model-small-cn-0.22](https://alphacephei.com/vosk/models) | CPU 中文语音识别。Vosk 与该中文小模型的上游标注为 Apache-2.0。不同语言、大小的其他模型许可可能不同 |
| [whisper.cpp 1.9.2](https://github.com/ggml-org/whisper.cpp/releases/tag/v1.9.2) 和 [ggml-base-q5_1](https://huggingface.co/ggerganov/whisper.cpp) | 可选第二套 CPU 或 GPU 推理。whisper.cpp、[Whisper 模型](https://github.com/openai/whisper#license)采用 MIT，模型在本地运行，无需模型服务账户。[NVIDIA CUDA 11.8](https://docs.nvidia.com/cuda/archive/11.8.0/eula/index.html)单独适用供应商条款 |
| [Tesseract](https://github.com/tesseract-ocr/tesseract)、[tessdata_fast](https://github.com/tesseract-ocr/tessdata_fast/tree/87416418657359cb625c412a48b6e1d6d41c29bd)、[tesserocr 2.13.0](https://pypi.org/project/tesserocr/2.13.0/) | 简中和英文快速 OCR。引擎和语言数据为 Apache-2.0，Python 封装为 MIT。原生 wheel 内附的图像与运行时库按其各自声明 |
| [Pillow 13.0.0](https://pypi.org/project/pillow/13.0.0/) | 图片读取与缩小。Python 项目标注 MIT-CMU，底层图像库分别适用原始许可 |
| [miniaudio 1.73](https://pypi.org/project/miniaudio/1.73/) 和 [CFFI 2.1.1](https://pypi.org/project/cffi/2.1.1/) | 音频解码及绑定。PyPI 项目分别标注 MIT 与 MIT-0 |
| [pysilk-mod 1.7.0](https://pypi.org/project/pysilk-mod/1.7.0/) | 支持可独立读取的 SILK 音频。上游元数据标注 see LICENSE，已核对 Windows cp314 wheel 的复合许可文件，包含 BSD 风格条款与 MIT 声明。不能将该文件概括为单一许可或推断额外专利授权 |

## 仅作开发、联调或资料参考

- [WorkBuddy 官方资料核对](workbuddy-research.md)记录技能、连接器与模型文档。[MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) 1.30.0 与 2.4.1 仅用于独立互操作测试，MIT 许可，未作为运行时依赖。年迹在标准库中实现 stdio 服务。
- [腾讯客服微信专区](https://kf.qq.com/product/weixin.html)、[Windows 微信版本核对](wechat-windows.md)与[导入说明](wechat.md)说明原始资料来源和边界。项目只读取用户授权提供的明文文件，不包含微信客户端、第三方数据库访问工具或微信密钥组件。[ChatLab v0.0.2](https://docs.chatlab.fun/cn/standard/chatlab-format)仅用作字段映射参考，未打包 ChatLab 客户端。
- 可选云识别通过 Python 标准库访问用户选择的服务，不打包厂商 SDK。服务商授权、计费和数据处理受各自合同约束。服务与计费依据可在 `yeartrace/providers.py` 所列官方文档及应用内查阅。
- Windows 桌面互操作参考 [Job Object 扩展限制信息](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_extended_limit_information)、[AssignProcessToJobObject](https://learn.microsoft.com/en-us/windows/win32/api/jobapi2/nf-jobapi2-assignprocesstojobobject)、[DPAPI](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata)、[IShellLinkW](https://learn.microsoft.com/en-us/windows/win32/api/shobjidl_core/nn-shobjidl_core-ishelllinkw) 与 [GetFileSecurityW](https://learn.microsoft.com/en-us/windows/win32/api/securitybaseapi/nf-securitybaseapi-getfilesecurityw)。操作系统实现不在基础包内。
- [Inkscape 1.4](https://inkscape.org/release/inkscape-1.4/)（GPL）和 [ImageMagick 7.1.1-43](https://imagemagick.org/script/license.php)（ImageMagick License）仅用于将项目自己的 `yeartrace/static/mark.svg` 转为安装版的多尺寸图标。
- 构建验证环境使用 [Debian Wine 10.0](https://packages.debian.org/trixie/wine64) 兼容层（LGPL 系列）、[PowerShell 7.7.1](https://github.com/PowerShell/PowerShell/releases/tag/v7.7.1)（MIT）、[actionlint 1.7.9](https://github.com/rhysd/actionlint/releases/tag/v1.7.9)（MIT）和 [Playwright for Python 1.66.1](https://pypi.org/project/playwright/1.66.1/)（Apache-2.0）。这些工具均不随应用分发。
- [actions/checkout](https://github.com/actions/checkout)、[actions/setup-python](https://github.com/actions/setup-python)、[actions/setup-go](https://github.com/actions/setup-go)、[actions/upload-artifact](https://github.com/actions/upload-artifact) 仅用于 CI。工作流锁定各自动作完整提交号，运行令牌仅读取仓库。可选 SDK 与浏览器联调使用独立的临时运行环境，其传递依赖不进入基础包。
