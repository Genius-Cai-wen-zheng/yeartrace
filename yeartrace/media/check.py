"""Offline smoke check of installed native engines with pinned synthetic files."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

from .. import db
from . import decode_audio, recognize, status
from .prepare import InputError, read_local

_FIXTURES = Path(__file__).absolute().parents[2] / "tests" / "test_media_fixtures"
_SAMPLES = {
    "png": "885fd09823d98c2535a39989165b815a171a59473c054f5fa81d3c9f2afa6fc6",
    "wav": "78289742c8ed33e92f433057e987f9eed76e94e67a3e58a3350c5c4b94467851",
    "silk": "6aa331960f1293a99cb82138c8b7dd63b4049d614f8591efff50da01ec8d7454",
}
_CASES = {"audio": "silk", "ocr": "png", "asr": "wav", "whisper": "wav", "cuda": "wav"}


def _test_one(component: str, models: Path) -> str:
    suffix = _CASES[component]
    path = _FIXTURES / ("report." + suffix)
    digest = _SAMPLES[suffix]
    data = read_local(path, 100_000)
    if hashlib.sha256(data).hexdigest() != digest:
        raise InputError("样本校验失败，请从可信安装包修复。")
    if component == "audio":
        pcm = decode_audio(data, models, max_seconds=5)
        if len(pcm) != 61440 or not any(pcm):
            raise InputError("SILK 解码长度或内容异常，请检查解码组件。")
        return "SILK 解码约 1.92 秒"
    kind = "ocr" if component == "ocr" else "asr"
    device = component if component in ("whisper", "cuda") else "cpu"
    result = recognize(path, kind, models, device=device, expected_sha256=digest)
    if result["status"] != "ok" or result["partial"]:
        raise InputError(result["reason"] or "未完整识别合成样本。")
    # Report only whether the fixed phrase was found, never echo recognized data.
    if "工作" not in result["text"].replace(" ", ""):
        raise InputError("未识别出预期关键词，请核对所选引擎。")
    return "识别到“工作”，其余字词仍需核对"


def diagnose(models: Path, component: str = "installed", *, progress=None) -> dict:
    """No DB, job queue, credential access, arbitrary file parameter or network."""
    current = status(models)
    checks = []
    for name in _CASES:
        if component not in ("installed", name):
            continue
        entry = current[name]
        row = {"component": name, "engine": entry["engine"], "elapsed_seconds": 0.0}
        if not entry["ready"]:
            row.update(
                status="skipped" if component == "installed" else "failed", reason=entry["reason"]
            )
        elif current["hardware"]["profile"] == "skip":
            row.update(status="failed", reason="可用内存过低，请稍后再测。")
        else:
            start = time.monotonic()
            try:
                detail = _test_one(name, models)
            except InputError as exc:
                row.update(status="failed", reason=str(exc))
            except (OSError, ValueError, MemoryError):
                row.update(status="failed", reason="样本不可用或内存不足，请检查安装和运行环境。")
            else:
                row.update(status="ok", reason=detail)
            row["elapsed_seconds"] = round(time.monotonic() - start, 3)
        checks.append(row)
        if progress:
            progress(row)
    bad = any(item["status"] == "failed" for item in checks)
    good = any(item["status"] == "ok" for item in checks)
    return {"ok": good and not bad, "hardware": current["hardware"], "checks": checks}


def _print(row):
    label = {"skipped": "跳过", "failed": "未通过", "ok": "通过"}[row["status"]]
    elapsed = f" · 用时 {row['elapsed_seconds']:.2f} 秒" if row["elapsed_seconds"] else ""
    print(f"[{label}] {row['engine']}{elapsed} · {row['reason']}", flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description="年迹本地识别组件 · 离线自检")
    parser.add_argument("--home", type=Path, default=db.default_home())
    parser.add_argument("--component", choices=("installed", *_CASES), default="installed")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if not args.json:
        print("仅核对本机模型和自带合成样本，不读工作资料，不下载或上传。", flush=True)
    report = diagnose(
        args.home.absolute() / "models", args.component, progress=None if args.json else _print
    )
    if args.json:
        print(json.dumps(report, ensure_ascii=False))
    elif report["ok"]:
        print("本次已运行的样本检查通过。耗时包含启动与校验，不能代表实际资料的识别率。")
    else:
        print("未完成自检。请在年迹「语音与图片」安装或修复所需组件，然后再试。")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
