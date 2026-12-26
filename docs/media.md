# 本地识别与离线部署

默认由本机处理已授权、已建索引的文件。识别时不需要账号、麦克风、API Key 或网络，也不会在失败后尝试云端。只有明确选择下载组件才会访问下列上游。可选云端识别有独立的[开通、计费及授权说明](cloud.md)。通过 WorkBuddy 分享识别结果另受模型服务的隐私条款影响。

## 办公电脑快速开始

1. 在本地网页「语音与图片」的「离线组件」里安装所需的「中文语音」「中文 OCR」。普通 Windows x64 电脑也可在安装时选 `--models auto`。网络不便时用下一节的离线助手。
2. 在工作目录中选定经授权的语音、图片所在文件夹，先建立文件索引。只有消息里的附件文件名或一条“语音”占位记录，无法还原原件。请用受支持的导出或另存方式把原件保存到授权目录。
3. 新建本地语音或图片识别任务。先选一个项目、一个月和少量文件，普通电脑使用 CPU 自动档，其他程序响应慢时选择「低资源」轻量档。可在任务列表检查处理数、错误和跳过原因，暂停后继续。
4. 抽查姓名、金额、日期和否定词。转写或 OCR 都可能误读，先回到原件核对，再在时间轴确认事实。多帧、截短或识别失败的项目需要单独检查。

安装版在 `%LOCALAPPDATA%\YearTrace`。也可以退出网页服务，在命令提示符执行以下命令。源码环境把 `YearTrace.cmd` 换为 `python -m yeartrace`。下例年份请按实际范围调整。

```bat
cd /d "%LOCALAPPDATA%\YearTrace"
YearTrace.cmd models status
YearTrace.cmd models install --component auto
YearTrace.cmd recognize --kind asr --year 2026 --profile auto --device cpu --limit 20
YearTrace.cmd recognize --kind ocr --year 2026 --profile lite --limit 20
YearTrace.cmd jobs
```

`--limit` 对每类任务分别生效。默认只选择还没有识别文本的文件，重复哈希只需处理一次。缓存由内容 SHA-256 和引擎、档位、锁定版本等共同定位。`--repeat` 会把已有结果的文件也纳入候选，配置和内容没变时仍会命中缓存。切换引擎后成功的结果将更新当前展示文本，旧结果可按原配置从缓存复用。`resume 任务号` 继续暂停或中断的任务，`retry 任务号` 处理失败项。断点以文件为单位，当前文件可能重新开始。请检查任务详情中的跳过项，安装缺少的组件或调整范围后可再发起任务。

| 安装参数 `--component` | Windows 包首次下载约量 | 使用方式 |
|---|---:|---|
| `auto` | 0 至 96.5 MB | 依照可用内存选择，不自动安装 GPU 引擎 |
| `all` | 96.5 MB | 标准组合，含 `asr`、`audio`、`ocr` |
| `audio` | 0.66 MB | 音频解码与可选云端时长预检，单独安装无法本地转写 |
| `asr` | 58.6 MB | Vosk 简体中文小模型，含解码器，`--device cpu` |
| `ocr` | 37.9 MB | Tesseract 简体中文和英文，使用 CPU |
| `whisper` | 68.6 MB | 备用中文语音引擎 whisper.cpp，含解码器，`--device whisper` |
| `cuda` | 750.7 MB | whisper.cpp CUDA 11.8 版，含解码器和 NVIDIA cuBLAS，`--device cuda` |

下载量按 Windows CPython 3.14 x64、十进制 MB 计算。已缓存的同一文件会复用。标准组合在本次解压试验中约 196 MiB，另需下载缓存和临时解压空间，建议预留 500 MB 以上。CUDA 另需显卡驱动和更多空间。`models status` 报告硬件和文件校验状态，不能保证本机的指令集、显卡、驱动及运行库均可用。

可选的第二种 CPU 识别引擎适合对比少量听不清的录音。先安装 `whisper`，再对小批量语音执行 `YearTrace.cmd recognize --kind asr --device whisper --year 2026 --repeat --limit 3`。此模型仅执行本地语音识别，未接入任何语言模型 API。

**仅在有兼容 NVIDIA 显卡和驱动时考虑 CUDA。** 先查看 [CUDA 11.8 许可](https://docs.nvidia.com/cuda/archive/11.8.0/eula/index.html)并确认符合组织规定。只有明确选择 `cuda` 才会下载，`auto` 和 `all` 都不含 GPU 组件。安装命令为 `YearTrace.cmd models install --component cuda`。首次下载约 750.7 MB，解压后 GPU 目录约 1.29 GB，另需缓存和安装空间，建议预留 3 GB。已安装上一版的用户需重新准备缓存并安装新版组件。年迹不更改系统 PATH，不安装显卡驱动。

网页确认的 CUDA 下载任务只覆盖当前平台、固定许可链接和本次组件清单。旧版排队任务没有对应确认，或升级后地址、摘要、大小或许可链接有变化时，执行、恢复和重试都会停止。请到「语音与图片」核对新清单并重新创建任务。

先运行下一节的 `--component cuda` 合成样本自检，再选择 `--device cuda` 处理少量语音。硬件检测只检查 Windows 系统目录中的驱动文件，实际运行还要从识别器日志确认 CUDA 后端已启用。此项尚未完成独显实测，失败时可另装 `asr` 并改选 `--device cpu`。缺少 GPU 不影响常规 CPU 处理。

## 双击检查识别组件

安装模型后，可在文件资源管理器地址栏打开 `%LOCALAPPDATA%\YearTrace\app\models`，双击 `Check-Models.cmd`。它只核对已装组件和安装包自带的合成音频、图片。不会打开工作数据库、使用云端凭据、读取授权目录、联网下载或上传，也不要求已有索引。建议在没有其他识别任务运行时检查，避免内存竞争。

结果按组件显示通过、跳过或未通过及本次耗时。音频解码器检查 SILK 长度，语音和图片引擎检查合成样本里有无“工作”两字，未验证整句准确度。未安装或校验失败的项目不会启动。至少一项实际运行成功且已运行项目都通过时，默认自检返回成功。需要核查特定组件时，用下列形式指定，缺失也会报告失败。

```bat
cd /d "%LOCALAPPDATA%\YearTrace"
app\runtime\python.exe -I -B -X utf8 -m yeartrace.media.check --component asr --json
```

可选 `audio`、`asr`、`ocr`、`whisper`、`cuda`。源码仓库内可直接使用 `python -m yeartrace.media.check`。自检使用[三个固定样本](../tests/test_media_fixtures/README.md)，若样本变更请从可信安装包修复。

## 离线助手

基础安装包不携带模型和这些可选二进制文件。两台电脑使用同一版年迹，联网电脑无需接触工作资料。

1. 在联网的 Windows 电脑上打开 `%LOCALAPPDATA%\YearTrace\app\models`，双击 `Prepare-Models.cmd`，回车选推荐组件，或按需要输入序号。看到“预下载和校验完成”后再继续。
2. 将 `%USERPROFILE%\Downloads\YearTraceModels` **整个目录**通过可信介质复制到目标电脑对应位置。无需解压或执行其中的程序。需要其他可选引擎时可以逐项预下载到同一个缓存。
3. 目标电脑退出年迹，双击同版本安装中的 `app\models\Install-Models.cmd`，选择预下载过的组件。安装助手使用本地缓存重新校验，缺失、损坏或版本不符时停止，不主动联网。重新打开年迹查看状态。
4. 若电脑的“下载”重定向到其他位置，请以助手实际显示的路径为准。缓存可以在安装成功后自行删除，保留缓存可以断网修复。仅为自己的授权安装转移缓存，向他人再分发请先逐项核查下列许可和运行库条款。

跨平台预下载时，在同一版本源码树中使用 CPython 3.12 或更新的已支持解释器。下例第一、二行可在 Linux 运行，最后一行在目标机器用对应版本 Python 执行，`--cache-dir` 必须指向复制后的本地缓存。

```text
python models/offline.py prepare --target windows-cp314 --component all --cache-dir YearTraceModels
python models/offline.py check   --target windows-cp314 --component all --cache-dir YearTraceModels
python models/offline.py install --target windows-cp314 --component all --cache-dir YearTraceModels
```

也支持 `windows-cp312`、`windows-cp313` 和 `linux-cp312` 的普通 x64 CPython 环境。没有锁定 ARM、32 位或自由线程解释器的原生组件。下载使用固定 HTTPS 源，拒绝降级重定向。下载和解压产物分别校验 SHA-256，先在同卷暂存，再替换，已完成组件可复用。安装不执行 pip、setup.py 或第三方安装脚本。重复运行会修复损坏文件，在替换前把原目录隔离为 `.invalid-*`。模型在资料目录的 `models` 下，在线下载缓存位于其 `downloads` 子目录。升级保留旧版以便回退。清理前退出服务，只处理已确认为本应用所用的文件，勿误删资料目录。

## 资源控制及边界

| 项目 | 轻量 `lite` | 标准 `standard` |
|---|---|---|
| 自动选择 | 可用内存不足 3 GiB、总内存不足 6 GiB、可用逻辑处理器少于 4 个或内存数据未知 | 达到上述门槛 |
| 推理线程参数 | 1 | 按逻辑处理器数的一半，最多 3 |
| 图片 | 最大 16 MB、1600 万像素，缩至最长边 1600，简中单文字块 | 最大 32 MB、3200 万像素，缩至 3200，简中加英文，自动版面或宽图单块，空结果尝试稀疏文字 |
| 音频 | 文件最大 24 MB，最多识别开头 300 秒 | 文件最大 64 MB，最多识别开头 1200 秒 |
| Windows 每进程内存限制目标 | OCR 512 MiB、Vosk 768 MiB | OCR 896 MiB、Vosk 1280 MiB |

- 本地队列逐个文件处理。每个原生识别任务放在独立低优先级进程，输入通过管道传入，不把原文件名放入命令行。子进程只保留运行所需的少量环境变量，带超时限制。设置线程参数不保证原生库在初始化等阶段始终只有这些线程。进程隔离仅用于资源和错误控制，不是强安全沙箱。
- 低于 512 MiB 可用内存时主动跳过。自动档也在总内存不足 1 GiB 时跳过，只有 512–1023 MiB 可用时自动安装仅选解码和 OCR。手动 `skip` 可暂缓。Whisper 两版都至少要求 1 GiB 可用内存。Windows 尝试用 Job Object 限制单进程提交内存，解码 384 MiB、Whisper CPU 1400 MiB、CUDA 4096 MiB，不包含显存。受宿主或系统约束时可能无法设置硬限制，输入大小、运行时限和串行策略仍有效。
- 图片支持 PNG、JPEG、BMP、WebP、GIF、TIFF，最长边上限 32768 像素，多帧或多页只取首帧并标记。OCR 进行方向调整、透明背景处理和灰度化。适合清晰横排印刷体，表格结构、手写、印章、小字、倾斜和长截图均需核实。扫描 PDF 不会自动逐页渲染为图片。
- 语音支持 WAV、MP3、FLAC、Ogg Vorbis，另支持具有 `#!SILK_V3` 或带前导 `0x02` 标头的可读 SILK、SLK。SILK 最多 6000 个包、每包不超过 1250 字节。只做标准媒体解码，不处理加密文件、微信数据库或来源不明的 DAT。M4A、AAC、AMR、Ogg Opus 等请先用可信工具另存为 PCM WAV。音频转为 16 kHz 单声道 16 位 PCM，Vosk 按约 250 ms 分块推理，SILK 解码和 Whisper 需要额外的内存缓冲。
- 本地音频截短、多帧图片、超过 64000 字都会标为部分结果。格式损坏、内存不足、超限、模型缺失和没有可用文字会给出提示。低配硬件可先关闭其他应用，使用轻量模式、减小单个文件或分批处理。不要通过重复重命名扩展名绕过检查。
- DLL 加载失败请检查系统架构、安全软件记录和 [Microsoft Visual C++ x64 运行库](https://learn.microsoft.com/zh-cn/cpp/windows/latest-supported-vc-redist)。请让管理员通过官方渠道修复，勿在下载站搜索散装 DLL。旧版 Windows、旧指令集、缺失运行库或网络限制会影响可选组件，基础文字索引可独立使用。

## 模型、工具链及许可

[锁定清单](../yeartrace/media/_lock.py) 的 `ASSETS` 记录每个 Windows/Linux 文件的完整上游下载 URL、字节数和 SHA-256，`GROUPS` 固定平台、组件与解压后目录摘要。摘要锁定本次核验的字节，不代替上游签名或许可证。可选运行库按需从原项目或 PyPI 获取，解压保留上游 wheel 附带的许可证和声明。

| 项目与原仓库 | 本次版本及许可证 | 用途与注意事项 |
|---|---|---|
| [Vosk API](https://github.com/alphacep/vosk-api) 和 [Vosk 模型目录](https://alphacephei.com/vosk/models) | 0.3.45、small-cn 0.22，Apache-2.0 | 只调用本地 C API，Linux/Windows x64。Windows wheel 含 GNU 运行库，二次分发须另核对相应条款 |
| [pyminiaudio](https://github.com/irmen/pyminiaudio) 和 [miniaudio](https://github.com/mackron/miniaudio) | 1.73 MIT、原生库 0.11.26 公有领域或 MIT No Attribution | 音频解码和重采样，格式见上 |
| [cffi](https://github.com/python-cffi/cffi) | 2.1.1 MIT-0 | 使用预编译扩展加载音频绑定，需与解释器 ABI 一致 |
| [pysilk-mod](https://github.com/DCZYewen/Python-Silk-Module) | 1.7.0，见 wheel 的 LICENSE 复合条款，包括 BSD 风格和 MIT 许可 | SILK 编解码，涉及 Skype SILK SDK 及子项目的独立版权声明，不承诺其他封装都可解码 |
| [Pillow](https://github.com/python-pillow/Pillow) | 13.0.0 MIT-CMU | 图片读取、灰度化和缩放，内含各图像库，格式支持受构建选项影响 |
| [tesserocr](https://github.com/sirfz/tesserocr) | 2.13.0 MIT | Python 绑定，Windows wheel 附带 `.wheel-licenses`，含 VC 运行库等单独条款 |
| [Tesseract](https://github.com/tesseract-ocr/tesseract)、[Leptonica](https://github.com/DanBloomberg/leptonica) | 5.5.4 Apache-2.0、1.87.0 BSD-2-Clause | 上述 wheel 实际报告的原生版本。直接传灰度像素，避免依赖系统命令 |
| [tessdata_fast](https://github.com/tesseract-ocr/tessdata_fast/tree/87416418657359cb625c412a48b6e1d6d41c29bd) | `87416418657359cb625c412a48b6e1d6d41c29bd`，Apache-2.0 | 轻量简体中文和英文模型 |
| [whisper.cpp](https://github.com/ggml-org/whisper.cpp/releases/tag/v1.9.2)、[Whisper](https://github.com/openai/whisper) | v1.9.2 MIT、[base Q5_1 权重说明](https://huggingface.co/ggerganov/whisper.cpp/blob/5359861c739e955e79d9a303bcbc70fb988958b1/README.md)所对应版本 `5359861c739e955e79d9a303bcbc70fb988958b1`，MIT | 只运行本地 CLI，Windows CPU 和 CUDA 使用不同发行压缩包 |
| [NVIDIA CUDA Toolkit 11.8](https://developer.nvidia.com/cuda-11-8-0-download-archive)、[cuBLAS 11.11.3.6](https://developer.download.nvidia.com/compute/cuda/redist/libcublas/windows-x86_64/libcublas-windows-x86_64-11.11.3.6-archive.zip) | 厂商专有许可，见 [11.8 EULA](https://docs.nvidia.com/cuda/archive/11.8.0/eula/index.html)及安装后组件目录的 `NVIDIA-CUDA-LICENSE.txt` | 仅用于 Windows CUDA 版。在 [NVIDIA 官方清单](https://developer.download.nvidia.com/compute/cuda/redist/redistrib_11.8.0.json)核对下载大小及摘要 |

上游 Windows GPU 发行包的 `ggml-cuda.dll` 依赖 `cublas64_11.dll`，后者还需 `cublasLt64_11.dll`。两者在 NVIDIA 单独提供的归档中。年迹仅从该归档提取两个 DLL 及许可，运行库与 `whisper-cli.exe` 同目录，使用前校验整个目录。原始下载缓存可能包含未安装的程序和不同条款的文件，不能仅依据主项目许可证对外打包。详见[可选原生组件分发核对](dependencies.md#离线缓存与二次分发)。

模型直链和原生程序来自以下上游。国内网络可能无法直接访问部分站点，可在合规的联网环境预下载后按上述离线流程复制。不要自行替换同名模型或禁用 TLS 校验。

- [vosk-model-small-cn-0.22.zip](https://alphacephei.com/vosk/models/vosk-model-small-cn-0.22.zip)
- [chi_sim.traineddata](https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/87416418657359cb625c412a48b6e1d6d41c29bd/chi_sim.traineddata) 和 [eng.traineddata](https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/87416418657359cb625c412a48b6e1d6d41c29bd/eng.traineddata)
- [ggml-base-q5_1.bin](https://huggingface.co/ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1/ggml-base-q5_1.bin)，[Windows CPU](https://github.com/ggml-org/whisper.cpp/releases/download/v1.9.2/whisper-bin-x64.zip)、[Windows CUDA](https://github.com/ggml-org/whisper.cpp/releases/download/v1.9.2/whisper-cublas-11.8.0-bin-x64.zip)、[Linux CPU](https://github.com/ggml-org/whisper.cpp/releases/download/v1.9.2/whisper-bin-ubuntu-x64.tar.gz)

### 其他方案调研

[Windows.Media.Ocr](https://learn.microsoft.com/en-us/uwp/api/windows.media.ocr?view=winrt-26100) 的桌面应用支持要求包标识，此安装方式未使用 MSIX。[Windows 语音识别](https://learn.microsoft.com/en-us/windows/apps/design/input/speech-recognition) 的预定义听写语法依赖远程服务，不满足离线文件批处理目标。另评估过 [RapidOCR](https://github.com/RapidAI/RapidOCR) 3.10.1（Apache-2.0）、[ONNX Runtime](https://github.com/microsoft/onnxruntime) 1.32.0（MIT）、[sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) 2.0.4（Apache-2.0）、[pywhispercpp](https://github.com/absadiki/pywhispercpp)、[pilk](https://github.com/foyoux/pilk)、[PyAV](https://github.com/PyAV-Org/PyAV)、[imageio-ffmpeg](https://github.com/imageio/imageio-ffmpeg)。综合中文模型准备、可用二进制包、发行体积与依赖数量，首版使用上表的组合。以上备选项目没有成为产品运行依赖。

## 验证范围

**Windows Server 2025 原生 CPU 测试已通过。** [GitHub Actions 首轮识别任务](https://github.com/Genius-Cai-wen-zheng/yeartrace/actions/runs/51924790292/job/160540181911)使用 Windows x64、CPython 3.14，下载安装 `all` 和 `whisper` 后，在源码环境中通过了 7 项测试。覆盖 Tesseract 轻量与标准档、Vosk 识别 WAV 与微信风格 SILK、SILK 时长和费用离线预检、工作进程退出后的文件校验、Whisper CPU 识别。测试使用合成文件，未调用付费服务。此结果仅对应该次识别任务，安装器和其他工作流任务单独验收。

已在 Linux x64 CPython 3.12 及 Wine 10 中的 Windows x64 CPython 3.12.10、3.13.17、3.14.11 运行原生 CPU 推理，含中文 OCR 两档、合成 WAV、微信风格 SILK、Whisper CPU、离线预下载与安装。用例见[合成材料说明](../tests/test_media_fixtures/README.md)。Tesseract 和 Vosk 在这组样本上识别出“工作报告”，Whisper 量化小模型出现过“年度”误字，另一个 Vosk 样本将“今天”听成“明天”。样本少且环境安静，不能作为识别率或速度承诺。

实际验证还覆盖了 Wine 中的 Windows 安装版双击自检、含中文和空格的模型目录，以及两种环境中的任务入队、重复文件去重、缓存命中和本地报价停在待确认状态。

另在 Wine 10 用 Windows CPython 3.14.11 基础包和已校验的完整上游缓存，断网安装 `cuda`、`all`、`whisper`。解压及目录摘要一致，四项 CPU 自检通过，CUDA 自检在未检出驱动时跳过。这个结果验证了离线安装和缺少驱动时的行为，未验证 GPU 推理、速度或显存。

源码中的 `tests/test_media_pipeline.py` 在临时资料库导入合成的 WAV、同内容副本、SILK 和 PNG。三次原生识别完成后，本地按“工作报告”可检索四份文件。识别前已授权给 MCP 的记录随内容更新从四条降至一条、再降至零条，重新授权后才能检索到新增文字。重复执行时直接命中三条缓存。测试只把模型查找位置指向已安装的目录，不下载模型、不加载凭据、不使用个人资料。

Linux 单独限制至 1 个逻辑处理器、每进程 768 MiB 虚拟地址空间时，自动采用轻量档。此次约 1.92 秒合成短语音在 Vosk 下耗时约 2.1 秒，Whisper CPU 约 4.2 秒，1080 × 180 的合成图片约 0.7 秒。时间包括引擎启动与文件校验。把上限降至 512 MiB 时，个别 WAV 和 Whisper 样本被跳过，OCR 和 SILK 样本仍可继续。这个实验限制了单进程虚拟地址空间，不能直接换算为 Windows 工作集、系统物理内存需求或真实资料吞吐量。

低内存分支、缺失驱动、超时、损坏文件、截短和云端费用另有模拟测试。仍需在 Windows 10/11 办公电脑验证安全软件、中文长路径、不同运行库、低端 CPU 和 8 GB 以下内存、NVIDIA CUDA 实际加速、真实导出的语音和复杂办公截图。Windows Server 测试和 Wine 结果都无法覆盖这些情况。

本地回归先安装 `all` 和可选 `whisper`，给测试指定模型目录。未指定目录时，原生测试自动跳过，测试套件自身不下载模型。

```bat
set "YEARTRACE_TEST_MODELS=%LOCALAPPDATA%\YearTrace\data\models"
set "YEARTRACE_TEST_WHISPER=1"
python -m unittest discover -s tests -p "test_media*.py" -v
```
