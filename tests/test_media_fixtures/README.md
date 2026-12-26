# 识别回归样本

本目录只含自行编写的中文短句及合成媒体。没有读取微信、个人录音或工作文档。语音为离线合成，未使用真人录音作为提示、声纹或克隆输入。这些短样本仅用于检查引擎能否运行，不用于估计实际准确率。

| 文件 | 预期内容 | 生成方法 |
|---|---|---|
| `report.png` | 年度工作报告 | Pillow 13.0.0 在 1080 × 180 白色 RGB 图像上用 Noto Sans CJK SC Regular 2.004，字号 64 px，起点 (48, 50) 画黑字 |
| `report.wav` | 年度工作报告已经提交。 | 离线合成中文普通话，重采样至 16 kHz、单声道、16 位有符号 PCM |
| `report.silk` | 同上 | pysilk-mod 1.7.0 接收同一条 16 kHz PCM，编码为带 `0x02` 前缀的 SILK_V3，解码时长约 1.92 秒 |

[字体来源](https://github.com/notofonts/noto-cjk)为 SIL Open Font License 1.1，此处仅提供栅格化文字图片。语音使用 [MeloTTS](https://github.com/myshell-ai/MeloTTS) 的[中文模型](https://huggingface.co/myshell-ai/MeloTTS-Chinese)及 [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) 2.0.4（Apache-2.0），`sid=0`、`speed=1`。生成时使用的 [ONNX 版本](https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/vits-melo-tts-zh_en.tar.bz2) SHA-256 为 `826530766943389dad1512371db97997f51676922039268178105d79b5db8217`。[MeloTTS 许可](MeloTTS-LICENSE.txt)随附。年迹的运行与测试不需要安装语音合成模型或字体。

## 校验摘要

```text
885fd09823d98c2535a39989165b815a171a59473c054f5fa81d3c9f2afa6fc6  report.png
78289742c8ed33e92f433057e987f9eed76e94e67a3e58a3350c5c4b94467851  report.wav
6aa331960f1293a99cb82138c8b7dd63b4049d614f8591efff50da01ec8d7454  report.silk
```

如需手工试用，请把三个 `report.*` 文件复制到单独的本地测试文件夹，授权导入该文件夹，确认所选年份包含样本修改日期，再从「语音与图片」运行本机识别。自动回归步骤见[本地识别文档](../../docs/media.md)。
