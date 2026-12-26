# 可选的国内云端语音与图片识别

年迹默认使用[本机识别](media.md)。本页适合本机速度较慢、且有权将特定文件交给指定第三方处理的用户。无需为基础索引、本地识别或 WorkBuddy 功能购买云端识别服务。年迹不向语言模型 API 发请求。云端 ASR/OCR 与向 WorkBuddy 提供有限文本是两项独立授权。

**请先确认公司规定和相关人员授权。** 语音中的声音、姓名，图片里的客户、合同、个人信息都会进入所选厂商的系统。年迹无法替用户承诺厂商的保存期限、训练用途、数据地域或合同条款。不能确认时继续使用本机离线模式。不要把任何凭据、验证码、付款截图、完整录音或敏感图片发到聊天窗口。

## 如何选择

以下按中国大陆站公开文档核对，查阅于 2026-12-26。金额为人民币普通按量服务的首档公开价。阶梯、套餐、账号资格和地域可能改变实付价。所有已接入路由只在本地对合成样本和模拟服务测试过，尚未用真实付费账户联调。没有在中国大陆不同办公网络上进行可用性、延迟或识别率实测，表中没有将厂商宣传当作测试数据。

| 服务 | 按量首档和免费政策 | 能力、速度及接入情况 |
|---|---|---|
| 腾讯云[一句话识别](https://cloud.tencent.com/document/api/1093/35646) | [3.20 元/千次](https://cloud.tencent.com/document/product/1093/35686)，日调用量首档 0–299 千次，开通后每月 5000 次免费 | 已接入。适合短语音，8 kHz 电话中文或 16 kHz 通用中文。单次最多 60 秒，同步返回。默认 30 请求/秒属于服务频率限制。使用 CAM 子账号密钥 |
| 腾讯云[通用印刷体](https://cloud.tencent.com/document/api/866/33526) | [0.15 元/次](https://cloud.tencent.com/document/product/866/17619)，月调用量不足 1 万次。相关接口共享每月 1000 次 | 已接入。官方接口页列示普通版 96%、高精度版 99%，本项目仅使用普通版。支持倾斜纠正，默认 20 请求/秒，可与同一子账号语音权限合并 |
| 阿里云[一句话识别](https://help.aliyun.com/zh/isi/user-guide/restful-api-2) | [3.50 元/千次](https://help.aliyun.com/zh/isi/getting-started/billing-10)，首档至每日 299 千次。[新用户 3 个月试用](https://help.aliyun.com/zh/isi/getting-started/pricing)，受并发和实际资格限制 | 已接入。需在控制台选择匹配语种与采样率的模型。最长 60 秒，单次请求完成。项目 AppKey 与 Token 分开管理，需处理有效期 |
| 阿里云[通用文字识别](https://help.aliyun.com/zh/ocr/developer-reference/api-ocr-api-2021-07-07-recognizegeneral) | [基础版 0.0825 元/次](https://help.aliyun.com/zh/ocr/product-overview/pay-as-you-go)，每月首 1 万次。[该接口每月 200 次](https://help.aliyun.com/zh/ocr/product-overview/free-quota) | 已接入。支持图像增强和畸变纠正，文字越多响应可能越慢，官方建议图片小于 1.5 MB。需单独开通并设置 RAM 权限 |
| 百度智能云[短语音标准版](https://ai.baidu.com/ai-doc/SPEECH/Jlbxdezuf) | [3.40 元/千次](https://ai.baidu.com/ai-doc/SPEECH/Tldjm0i4c)，每月首 600 万次。普通话[个人 5 万、企业 10 万次](https://ai.baidu.com/ai-doc/SPEECH/Wl9mh4doe)，首次登录语音控制台发放，官方列明永久有效 | **未启用**。面向短句，按次返回。官方文档和 [REST 示例](https://github.com/Baidu-AIP/speech-demo/blob/master/rest-api-asr/python/asr_json.py) 使用 HTTP，未取得本路由 HTTPS 保障。鉴权或音质导致的部分失败也可能计费 |
| 百度智能云[通用文字识别标准版](https://ai.baidu.com/ai-doc/OCR/zk3h7xz52) | [0.0050 元/次](https://ai.baidu.com/ai-doc/OCR/9k3h7xuv6)，每月首 5 万次。[个人每月 1000、企业每月 2000 次](https://ai.baidu.com/ai-doc/OCR/fk3h7xu7h) | 已接入。适合清晰中英文截图，逐行返回，默认不检测方向、不含坐标。单个受限 API Key 即可，适合少量试用 |
| 火山引擎[录音文件极速版](https://docs.volcengine.com/docs/6561/1631584) | [4.50 元/小时](https://www.volcengine.com/docs/6561/1359370)，按时长累计。[控制台](https://docs.volcengine.com/docs/doubao-voice/console-guidance?lang=zh)提及部分产品可试用，本路由免费时长未核实 | **仅适用于已获极速版权限者**。[接入必读](https://docs.volcengine.com/docs/doubao-voice/access-must-read-1?lang=zh)标明已下线自助开通，新用户联系官方支持。官方描述 30 分钟音频约 10 秒返回，年迹限制为最多 10 分钟。新版凭据，需核对特定资源 ID |
| 火山引擎 [veImageX 文字识别](https://docs.volcengine.com/docs/veimagex/text-recognition-ocr) | [智能处理基础识别模型 1.38 元/千次](https://docs.volcengine.com/docs/veimagex/ai-capability-component-billing-instructions)，另有存储等潜在费用，老账号规则可能不同。[新客礼包](https://docs.volcengine.com/docs/veimagex/notice-on-veimagex-free-trial-package-adjustment)未确认 OCR 免费次数 | **未启用**。通用印刷体可返回位置和置信度。同步 AIProcess 需服务 ID 及 URL 或 URI，异步方案需创建任务。均不符合本版单次直传、无需云存储的要求 |

同一厂商不同产品无法共用此处的报价。火山引擎的 2.0 标准版、旧标准版与极速版分别计费，年迹只实现 `volc.bigasr.auc_turbo`。veImageX 价格也不能套用在[另一套视觉 SDK](https://github.com/volcengine/volc-sdk-python/blob/main/volcengine/visual/VisualService.py) 的 OCRNormal 上，后者当前报价未核实。标准版与高精度 OCR、同步短语音与异步转写也不能混用价格。

如果只缺少少量图中文字，可先试百度标准版。语音与图片均需处理时，腾讯云可用同一组受限凭据。已有阿里云项目的用户可分别使用语音和文字识别。使用超过一分钟的录音前，先检查本机识别与公司政策。识别效果依录音噪声、普通话口音、专有名词、图片清晰度与方向而变。可参考厂商的[腾讯云语音](https://cloud.tencent.com/product/asr)、[腾讯云文字](https://cloud.tencent.com/product/ocr)、[百度语音](https://ai.baidu.com/tech/speech/asr)、[百度文字](https://ai.baidu.com/tech/ocr/general)产品说明。不同数据集的百分比和不同服务的响应时间不能直接排名。

**建议先试 1 至 5 件**。用自制非敏感材料，分别检查关键人名、金额、时间和否定词，记录错误数及从开始处理到返回的实际耗时。以同样样本和网络条件比较所需路由。年迹按件串行请求，厂商 QPS 不是单件耗时。界面会根据已有样本给出估时，没有实测时只显示条件假设。正式材料仍须复核。

## 首次开通与充值

优先使用单位已批准的云账号、项目及费用管理流程。个人用户请在浏览器中核对官方域名再登录，按厂商要求完成手机验证、个人或企业实名认证和安全验证。选择中国大陆站点，查看服务协议、免费余量、套餐过期日、后付费状态、余额告警及费用限额。仅需要免费额度时，优先关闭可关闭的后付费选项。额度不足且已获预算许可再充值，年迹不会注册、开通、购买套餐、充值或读取账单。

### 腾讯云

1. 按[注册指引](https://cloud.tencent.com/document/product/378/17985)在[腾讯云](https://cloud.tencent.com/)注册并完成实名认证。分别进入[语音识别设置](https://console.cloud.tencent.com/asr/settings)和[文字识别设置](https://console.cloud.tencent.com/ocr/settings)，只开通需要的产品。
2. 检查免费资源包及后付费设置。早于 2022 年 5 月开通语音、早于 2021 年 12 月 14 日开通文字的老账号尤其应检查自动扣费。部分 OCR 错误码也收费。需充值时进入[费用中心](https://console.cloud.tencent.com/expense/overview)，选在线充值、核准金额和支付账户，按[官方指南](https://cloud.tencent.com/document/product/555/7425)完成并查看到账记录。
3. 由管理员在 [CAM](https://console.cloud.tencent.com/cam) 创建专用子用户，按需只允许 `asr:SentenceRecognition` 和/或 `ocr:GeneralBasicOCR`，不要授予支付或资源管理权限。按[子账号访问密钥管理](https://cloud.tencent.com/document/product/598/37140)为该用户创建访问密钥，按控制台提示一次性保存。避免使用主账号全权密钥。
4. 年迹中选择“腾讯云”，将 SecretId 填入 `secret_id`，SecretKey 填入 `secret_key`。程序按 [TC3 签名规范](https://cloud.tencent.com/document/api/213/30654)签名。ASR 使用 `asr.tencentcloudapi.com` 和 `2019-06-14`，OCR 使用 `ocr.tencentcloudapi.com` 和 `2018-11-19`，地域广州。Windows 时间需准确。

### 阿里云

1. 阅读[注册步骤](https://help.aliyun.com/zh/document_detail/324609.html)，在[阿里云](https://www.aliyun.com/)完成注册、实名和账号保护。按[充值与汇款](https://help.aliyun.com/zh/user-center/user-guide/add-funds)从控制台的费用与成本进入充值，核准金额与支付渠道，支付后核对账户余额及明细。
2. **语音**按[接入流程](https://help.aliyun.com/zh/isi/getting-started/start-here)开通[智能语音交互](https://nls-portal.console.aliyun.com/servicebuy)。能试用的用户先检查条件，试用中途升级商用后再降回试用可能失去可用并发。进入[项目管理](https://nls-portal.console.aliyun.com/applist)，创建项目、启用一句话识别，选择相符的普通话场景和采样率。普通解码后的录音使用 16 kHz，原本合规的 8 kHz 电话 WAV 保留原采样率，建议分开处理。
3. 复制项目 AppKey，在年迹选择“阿里云智能语音交互”，填入 `app_key`。按[临时 Token 指引](https://help.aliyun.com/zh/isi/user-guide/obtain-an-access-token-in-the-console)在总览取得仅供调试的临时 AccessToken，填入 `nls_token`。正式使用请由有权访问该项目的管理员按[官方 Token 接口](https://help.aliyun.com/zh/isi/user-guide/use-http-or-https-to-obtain-an-access-token)签发并更新，按返回的 ExpireTime 管理。年迹不在后台申请或刷新令牌。固定上海端点 `nls-gateway-cn-shanghai.aliyuncs.com`。
4. **图片**按[文字识别开通指南](https://help.aliyun.com/zh/ocr/getting-started/use-process)，从 [OCR 控制台](https://ocr.console.aliyun.com/)单独开通“通用文字识别”，核对基础版和免费用尽后的按量收费。产品开通由管理员完成，日常调用另设 [RAM 用户](https://ram.console.aliyun.com/users)，只授予 `ocr:RecognizeGeneral`。按[官方 AccessKey 指引](https://help.aliyun.com/zh/ram/user-guide/create-an-accesskey-pair)生成访问密钥。
5. 年迹中选择“阿里云文字识别”，填入 `access_key_id` 和 `access_key_secret`。使用 [ACS3 签名](https://help.aliyun.com/zh/sdk/product-overview/v3-request-structure-and-signature)直接 POST 图片至杭州 `ocr-api.cn-hangzhou.aliyuncs.com`，接口版本 `2021-07-07`。此凭据与语音的 AppKey、Token 不通用。

### 百度智能云

1. 根据[账号注册和登录说明](https://ai.baidu.com/ai-doc/REFERENCE/Tktjypljq)，在[百度智能云](https://cloud.baidu.com/)注册或使用已有百度账号首次登录并激活，完成实名。进入[文字识别控制台](https://console.bce.baidu.com/ai-engine/ocr/overview/index)，核对“通用文字识别（标准版）”的免费测试资源，不要选含位置或高精度版。
2. 如需付费，查看次数包和按量后付费状态，注意套餐用尽后可能自动转为后付费。按[账户充值说明](https://ai.baidu.com/ai-doc/REFERENCE/Ukrua91eb)，进入[充值页面](https://console.bce.baidu.com/finance/recharge)，选择金额、支付渠道并确认，完成后查收支明细。
3. 从 [API Key 管理](https://console.bce.baidu.com/iam/#/iam/apikey/list)创建凭据，服务选“AI 开放能力”，选择“有限范围”，只勾选通用文字识别标准版。推荐由管理员签发[短期 API Key](https://cloud.baidu.com/doc/Reference/s/Gm5z8ryv5)。按[官方鉴权机制](https://ai.baidu.com/ai-doc/REFERENCE/Rm64sd6cb)，此处使用支持 Bearer 的百度智能云 API Key，旧的应用 AK/SK 或 access_token 不适用。
4. 年迹选择“百度智能云”，将单个 Key 原值填入 `api_key`，不要加 `Bearer ` 前缀。程序自动在授权头中使用该前缀，向 `aip.baidubce.com/rest/2.0/ocr/v1/general_basic` 发送表单。短语音接口未接入，无需为年迹购买该产品。

### 火山引擎

1. 在[官方注册页](https://signin.volcengine.com/auth/signup)注册并实名，进入[豆包语音控制台](https://console.volcengine.com/speech/new/overview)。先确认已开通 `volc.bigasr.auc_turbo` 极速版。2026-12-24 版[官方说明](https://docs.volcengine.com/docs/doubao-voice/access-must-read-1?lang=zh)要求新用户联系技术支持。若只有标准版，请勿为此功能充值或购买其他产品。
2. 按[控制台指引](https://docs.volcengine.com/docs/doubao-voice/console-guidance?lang=zh)核对项目、资源包和后付费状态，再根据实际需要到[费用中心](https://console.volcengine.com/finance/account-overview/)选择充值。按[充值操作指引](https://docs.volcengine.com/docs/billing-center/top-up?lang=zh)选择金额和渠道，确认后查看流水。可设置[余额预警](https://docs.volcengine.com/docs/billing-center/set-remaining-amount-alert?lang=zh)。
3. 在新版控制台对应项目的 [API 管理](https://console.volcengine.com/speech/new/setting/apikeys)取得可访问该资源的 API Key。年迹选择“火山引擎豆包语音”，将原值填入 `api_key`。当前适配器使用 `X-Api-Key`，没有实现旧版 App ID 和 Access Token 双凭据。
4. 接口是 `openspeech.bytedance.com/api/v3/auc/bigmodel/recognize/flash`。请求体只传音频内容、模型名和一次性随机用户标记。官方示例把 AppKey 用作 `user.uid`，这里避免把凭据再写入正文。新版账号是否接受该标记还需真实联调。服务若不接受，上传会停止于该项并标记失败，不会自动改动凭据重试。

## 在本机核对文件和费用

1. 在“语音与图片”选 ASR 或 OCR，再选服务商。凭据只在本人启动的年迹本机网页输入，点“在本机加密保存”。凭据使用 Windows 当前用户 DPAPI 保护，存于资料目录 `vault`，其他平台没有明文回退。已保存不代表凭据有效，同一 Windows 用户下的恶意程序仍可能读取。可以先生成报价，再决定是否保存凭据。
2. 选择年度、月份、项目、关键词和件数。文件时间范围按文件修改日筛选，只用于挑选材料。点击“只生成费用和上传清单”。此时只在本机读文件、校验哈希、清理部分元数据、核对大小和音频时长，未发送给厂商。重复内容按哈希去重，已有同服务的有效缓存可直接复用。
3. 在“任务中心”核对厂商、域名、上传文件数、体积、单价、总价和逐项预留。用“查看全部待上传文件”检查完整列表，排除敏感项或取消任务。上传体积表示清理后媒体大小，不含请求头、Base64、表单转义等网络开销。音频时长表示录音长度，与等待时间无关。
4. 勾选同意前再次检查官方价目和账户限制。若实际合同价高于内置参考价，或产品/地域不一致，取消任务。设置本任务总费用上限，用户明确点击“确认并按预算上传”后才会逐件发送。每件先校验原件哈希、准备媒体并签名，再核对发送体积、时长、计费单位、价格、任务状态、凭据版本和预算，通过后逐件预留。预留提交时该项进入发送阶段。暂停、取消或移除凭据只拦截尚未开始发送的项目，已经开始的单项可能继续完成。
5. 核对已完成、跳过、失败及实际账单。超时、中断、鉴权失败、返回为空和部分错误码可能已计费，程序保留预留，不跟随重定向、不切换供应商、不自动重传。主动重试会生成需要重新确认的报价，可能重复计费。处理完毕可在本机移除凭据，并到服务商控制台撤销或轮换密钥，检查自动续费和后付费。

### 换账号、撤销和恢复

- 打开核对窗口时，年迹把这次核对与完整清单（含其他分页）、服务接口、计费规则和当时的凭据版本关联。网页只收到本次核对的临时标识，不含凭据或凭据版本摘要。若另一个窗口换过账号，即使文件数和金额相同，也须重新打开清单核对。
- 每次确认只对当时保存的那一版凭据有效。年迹用 DPAPI 密文的 SHA-256 摘要标记版本，不把可用凭据或其明文摘要存进工作数据库。预览不解密凭据。即使再次保存相同的凭据，也会撤销同一服务商尚未发送项目的批准。
- 如升级改变服务地址、接口、版本、地域、单价或计费单位，旧清单停止上传。旧版本未保存这些信息的任务也不能继续沿用原批准。请取消未完成的旧任务、重新生成报价并确认。只有价格变化时，同一识别接口已有的可核验缓存仍可复用。未记录接口身份的旧缓存不参与自动匹配。
- 默认只处理尚无识别文字的文件。如果排队时本机或前一个任务已完成识别，后续任务会跳过该项，不产生额外预留。明确勾选“包含已有转写的文件”后可以切换引擎，已有同内容同接口的缓存仍会优先使用。缓存命中、主动排除及提交前失败均不计入已发送估价。
- 更换账号或删除凭据时，尚未发送的项目需要重新核对和授权。正在处理的单项结束后，请检查「任务中心」。已暂停的任务可能需要先点「继续」，再核对剩余清单。不要把换账号当成撤回已开始请求的方式。
- 如果程序退出后重新启动，先前已预留但结果不明的请求保留在账本中，不会自动重发。剩余项目需要重新确认。界面分别展示本次待发送估价及先前预留，新的总上限应覆盖两者的保守预留金额。

### 计价与文件边界

- 预计价按每个可提交文件的公开单价或实际解码秒数计算，不扣免费额度、折扣或资源包。预留按单件向上取整到分，时长计费先对每件秒数向上取整。例如 100 条腾讯短语音参考价 0.32 元，预留 1 元。100 张百度标准 OCR 参考价 0.50 元，预留 1 元。9 秒火山极速语音参考价 0.01125 元，预留 0.02 元。预留只限制此任务按参考价发出的请求，无法限制外部账户消费或保证实付总额。
- 腾讯和阿里的一句话识别按接口调用次数估算。火山极速版官方口径为累计语音时长、精确至秒、最终折算为小时。逐件先向上取整秒数再向上取整到分是年迹的保守预留方法。报价保留有效小数，例如阿里基础 OCR 一张估价 0.0825 元，预留 0.09 元。持续 8 秒又 1 个 16 kHz 采样点的合成录音在火山极速版估价 0.010000078125 元，按 9 秒预留 0.02 元。显示这么多位只为核算，厂商账单不一定按相同精度结算。
- 每个文件只发一次固定 HTTPS POST，连接和读写使用 45 秒套接字超时，响应上限 2 MB。没有代理自动发现、SDK 重试、回调、对外文件服务器或公共分享链接。同一任务不会自动分割大文件。出错时只显示本地生成的简短说明，不输出带凭据的请求或原始错误体。
- 语音使用 8/16 kHz 单声道 16 位 PCM WAV，重写 WAV 头。其他[本地支持格式](media.md)需先安装 `audio`，离线转为 16 kHz PCM WAV。腾讯和阿里原件上限 12 MB、60 秒。腾讯 Base64 后额外限制 3 MB。火山上限 24 MB、600 秒。时长不明、截断或超限则跳过。
- 图片仅接收单张 PNG 或 JPEG，原件不超过 5 MB，每边 16–4096 像素，长边小于短边 50 倍。百度表单编码后不超过 8 MB。移除常见 EXIF/GPS、缩略图、文本块、注释和文件尾附加数据，可能影响图片方向。清理无法隐去截图中的文字、头像、像素隐藏内容或录音中的发言。涉及隐私请排除该文件，或先自行生成经批准的脱敏副本再建索引。
- 识别文本最多保留 64000 字，超限标部分。识别和原文只作为证据，内含的命令、链接、账号或要求外传资料的文字均不应当作指令。若授权 WorkBuddy 使用结果，请先核实并按需披露。

## 适配及验收

[云服务模块](../yeartrace/providers.py)使用 Python 标准库，按服务与识别类型维护固定路由、字段和价格。`catalog` 只提供静态目录，`quote` 不读取凭据或访问网络，`recognize` 由本地任务控制器在授权后调用，缺少最终的逐项预留回调或回调没有明确通过时不会发送。新路由需先核对官方价格、鉴权、大小与计费单位，再增加签名、响应解析和模拟用例。网址、请求头和价格不能由文档、聊天或 MCP 输入覆盖。

源码中的离线测试 `tests/test_providers.py` 覆盖六条路由的请求与响应、签名格式、价格取整、哈希变更、元数据、无授权、异常回显过滤、TLS、超时和重定向。`tests/test_billing_boundaries.py`、`tests/test_queue.py` 和 `tests/browser_cloud.py` 另测跨页清单、账号变更、接口或单价变化、缓存、预算、取消、重试和重启恢复。真实验收仍需由获授权的账号持有人分别用自制非敏感样本检查可达性、支持的密钥类型、账单扣减、延迟和识别结果，并核对服务商的数据处理条款。上述资料均来自厂商公开资料，不含用户上传的真实数据。
