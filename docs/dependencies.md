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
| [NVIDIA cuBLAS 11.11.3.6](https://developer.download.nvidia.com/compute/cuda/redist/libcublas/windows-x86_64/libcublas-windows-x86_64-11.11.3.6-archive.zip) | 仅 `cuda` 选择此专有二进制依赖。按 [CUDA 11.8.0 官方物料清单](https://developer.download.nvidia.com/compute/cuda/redist/redistrib_11.8.0.json)固定 420,850,025 字节和 SHA-256 `67b0934a6359e4ee26fff823c356021589d392c4fd49ca12624f570edc08e2b9`。年迹不分发驱动、开发工具或这个压缩包 |
| [Tesseract](https://github.com/tesseract-ocr/tesseract)、[tessdata_fast](https://github.com/tesseract-ocr/tessdata_fast/tree/87416418657359cb625c412a48b6e1d6d41c29bd)、[tesserocr 2.13.0](https://pypi.org/project/tesserocr/2.13.0/) | 简中和英文快速 OCR。引擎和语言数据为 Apache-2.0，Python 封装为 MIT。原生 wheel 内附的图像与运行时库按其各自声明 |
| [Pillow 13.0.0](https://pypi.org/project/pillow/13.0.0/) | 图片读取与缩小。Python 项目标注 MIT-CMU，底层图像库分别适用原始许可 |
| [miniaudio 1.73](https://pypi.org/project/miniaudio/1.73/) 和 [CFFI 2.1.1](https://pypi.org/project/cffi/2.1.1/) | 音频解码及绑定。PyPI 项目分别标注 MIT 与 MIT-0 |
| [pysilk-mod 1.7.0](https://pypi.org/project/pysilk-mod/1.7.0/) | 支持可独立读取的 SILK 音频。上游元数据标注 see LICENSE，已核对 Windows cp314 wheel 的复合许可文件，包含 BSD 风格条款与 MIT 声明。不能将该文件概括为单一许可或推断额外专利授权 |

### 离线缓存与二次分发

本次检查了 Windows x64 CPython 3.14 安装 ZIP 和可选组件的上游归档。基础包中的原生程序、DLL 和 Python 扩展来自 `app/runtime`，未发现可选识别的 wheel、语言数据或引擎二进制。包内 `app/notices/sources.json` 的 30 项按需下载记录和四个平台的文件组合、解压目录摘要逐项与锁定清单一致。Windows 版 CPython 3.14 选齐全部引擎需 13 个不同上游文件，日常 `all` 组合只需其中 9 个。

**交付给其他人时使用基础包和下载助手。** 离线缓存用于本人已获许可的设备间转移。缓存保存上游原始压缩包，包含一些年迹不会安装和执行的程序。若计划提供内部镜像、转发缓存、预装或向客户销售带模型的版本，请先逐个核实许可范围、版权及免责声明、对应源码和更换库的要求、专利与供应商合同。以下实物核对以 Windows cp314 为准，其他平台或版本应单独复核。

| 归档 | 需要另行核对的内容 |
| --- | --- |
| Vosk | [上游代码许可](https://github.com/alphacep/vosk-api/blob/master/COPYING)为 Apache-2.0，但此 Windows wheel 在元数据中写的是 `License: UNKNOWN`，其中未找到独立的 LICENSE。小模型 ZIP 的 README 只有模型与测试说明，许可依据为上游模型目录的对应条目。除了 `libvosk.dll`，wheel 还带有 `libgcc_s_seh-1.dll`、`libstdc++-6.dll` 和 `libwinpthread-1.dll`。核查 [GCC 运行库条款](https://gcc.gnu.org/onlinedocs/libstdc++/manual/license.html)、[例外 3.1](https://github.com/gcc-mirror/gcc/blob/releases/gcc-10/COPYING.RUNTIME)及 [MinGW-w64 winpthreads](https://github.com/mingw-w64/mingw-w64/tree/v8.0.0/mingw-w64-libraries/winpthreads) 的 COPYING。二进制中可见 GCC 10、MinGW-w64 8.0.0 的构建痕迹，未确认所有构建补丁及对应源码 |
| 音频 | miniaudio wheel 的许可列出 Python 绑定、miniaudio 和 [stb_vorbis](https://github.com/nothings/stb)。CFFI 有独立的 MIT No Attribution 文件。pysilk-mod 的 LICENSE 含 [pybind11](https://github.com/pybind/pybind11)、[ploverlake/silk](https://github.com/ploverlake/silk) 和 [libSilkCodec](https://github.com/KonataDev/libSilkCodec) 等声明。另查 [1.7.0 源码归档](https://files.pythonhosted.org/packages/61/13/2080a4c7ab856a0c432053003a044907f2d2b6cf31d5b01b3cc1f2dda9b9/pysilk_mod-1.7.0.tar.gz)的 `third_party/SILKCodec/SILK_SDK_SRC_ARM/interface/SKP_Silk_SDK_API.h`。Skype Limited 条款要求二进制分发附版权、条件及免责声明，明确不授予专利许可。仅复制 wheel 的 LICENSE 无法覆盖此声明 |
| Pillow | wheel 含 8 个原生扩展。其 `dist-info/licenses/LICENSE` 还分别列出 Brotli 1.2.0、FreeType 2.14.3、HarfBuzz 14.5.0、Little CMS 2.19.1、libavif 1.4.2、libjpeg-turbo 3.2.0、libpng 1.6.58、libwebp 1.6.0、OpenJPEG 2.5.4、TIFF 4.7.2、XZ 5.8.4 和 zlib-ng 2.3.3。应保留完整文件并核查各自条款 |
| tesserocr | wheel 的 `tesserocr.libs` 含 28 个 DLL，另有 `dist-info/licenses/.wheel-licenses/`。包含 Tesseract 5.5.4、[Leptonica](https://github.com/DanBloomberg/leptonica) 1.87.0、图像和压缩库、ICU、libarchive、libcurl、libssh2、OpenSSL 等。其中 libiconv 附 `COPYING.LIB`（LGPL 2.1），需核对对应源码及替换库等要求。MSVC 库另受微软条款约束，应阅读 `vc14_runtime/LICENSE.RTF` 等原件。即使只调用本机 OCR，转发整个 wheel 也会传递这些库 |
| Whisper 和 CUDA | [whisper.cpp v1.9.2 许可](https://github.com/ggml-org/whisper.cpp/blob/v1.9.2/LICENSE)及[量化模型卡](https://huggingface.co/ggerganov/whisper.cpp/blob/5359861c739e955e79d9a303bcbc70fb988958b1/README.md)均标注 MIT。两个 Windows 发行 ZIP 含其他示例和服务程序，年迹仅提取 `whisper-cli.exe` 这一个 EXE。CPU 归档还会解压 GGML、Whisper、Parakeet、[SDL 2.28.5](https://github.com/libsdl-org/SDL/blob/SDL2/LICENSE.txt) 等 DLL，SDL 另按 zlib 条款。GPU 安装过滤了 SDL、Parakeet、32 位运行库和 `cuinj64_118.dll`，使用 CUDA 运行库、NVRTC 和另取的 cuBLAS 两个 DLL。cuBLAS 原始 LICENSE 复制为 `NVIDIA-CUDA-LICENSE.txt`。NVIDIA 的再分发清单和条件须逐文件核对，不能从部分运行库获准分发推定整份 ZIP 可转发 |

上述清单记录了可核对的版本和物料，部分间接依赖的精确提交、对应源码及商业分发权尚未独立确认。版本号或使用本地推理本身均不能证明软件或模型适合特定商业用途。

## 仅作开发、联调或资料参考

- [WorkBuddy 官方资料核对](workbuddy-research.md)记录技能、连接器与模型文档。[MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) 1.30.0 与 2.4.1 仅用于独立互操作测试，MIT 许可，未作为运行时依赖。年迹在标准库中实现 stdio 服务。
- [腾讯客服微信专区](https://kf.qq.com/product/weixin.html)、[Windows 微信版本核对](wechat-windows.md)与[导入说明](wechat.md)说明原始资料来源和边界。项目只读取用户授权提供的明文文件，不包含微信客户端、第三方数据库访问工具或微信密钥组件。[ChatLab v0.0.2](https://docs.chatlab.fun/cn/standard/chatlab-format)仅用作字段映射参考，未打包 ChatLab 客户端。
- 可选云识别通过 Python 标准库访问用户选择的服务，不打包厂商 SDK。服务商授权、计费和数据处理受各自合同约束。服务与计费依据可在 `yeartrace/providers.py` 所列官方文档及应用内查阅。
- Windows 桌面互操作参考 [Job Object 扩展限制信息](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_extended_limit_information)、[AssignProcessToJobObject](https://learn.microsoft.com/en-us/windows/win32/api/jobapi2/nf-jobapi2-assignprocesstojobobject)、[DPAPI](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata)、[IShellLinkW](https://learn.microsoft.com/en-us/windows/win32/api/shobjidl_core/nn-shobjidl_core-ishelllinkw) 与 [GetFileSecurityW](https://learn.microsoft.com/en-us/windows/win32/api/securitybaseapi/nf-securitybaseapi-getfilesecurityw)。操作系统实现不在基础包内。
- [Inkscape 1.4](https://inkscape.org/release/inkscape-1.4/)（GPL）和 [ImageMagick 7.1.1-43](https://imagemagick.org/script/license.php)（ImageMagick License）仅用于将项目自己的 `yeartrace/static/mark.svg` 转为安装版的多尺寸图标。
- 构建验证环境使用 [Debian Wine 10.0](https://packages.debian.org/trixie/wine64) 兼容层（LGPL 系列）、[PowerShell 7.7.1](https://github.com/PowerShell/PowerShell/releases/tag/v7.7.1)（MIT）、[actionlint 1.7.9](https://github.com/rhysd/actionlint/releases/tag/v1.7.9)（MIT）和 [Playwright for Python 1.66.1](https://pypi.org/project/playwright/1.66.1/)（Apache-2.0）。这些工具均不随应用分发。
- [actions/checkout](https://github.com/actions/checkout)、[actions/setup-python](https://github.com/actions/setup-python)、[actions/setup-go](https://github.com/actions/setup-go)、[actions/upload-artifact](https://github.com/actions/upload-artifact) 仅用于 CI。工作流锁定各自动作完整提交号，运行令牌仅读取仓库。可选 SDK 与浏览器联调使用独立的临时运行环境，其传递依赖不进入基础包。

- 源码中可选的私有草稿上传工作流仅使用 GitHub 托管的 Ubuntu 环境、标准库和 [GitHub CLI](https://github.com/cli/cli)（MIT，[许可](https://github.com/cli/cli/blob/trunk/LICENSE)）。CLI 和 Python 版本由运行器镜像提供，本次运行的实际版本见动作日志，均不进入安装包。接口依据见 [Actions 产物](https://docs.github.com/en/rest/actions/artifacts)、[运行作业](https://docs.github.com/en/rest/actions/workflow-jobs)与 [Release 附件](https://docs.github.com/en/rest/releases/assets)。
