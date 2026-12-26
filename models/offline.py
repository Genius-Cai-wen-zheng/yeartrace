"""Prepare a verified cache on a connected computer, install on a disconnected one."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# The source checkout and Windows deployment use the same directory layout.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from yeartrace import db, jobs, media
from yeartrace.media import _store
from yeartrace.media._lock import ASSETS, GROUPS

_CHOICES = {
    "all": "中文语音与中英文图片（推荐普通办公电脑）",
    "ocr": "只安装图片识别",
    "asr": "只安装中文语音识别（含解码）",
    "audio": "仅解码非标准 WAV 和 SILK 等音频",
    "whisper": "备用语音引擎 Whisper（CPU）",
    "cuda": "备用语音引擎 Whisper（含 cuBLAS，需 NVIDIA 显卡和兼容驱动）",
}


def assets_for(component, target):
    definitions = GROUPS.get(target, {})
    needs = _store._NEEDS[component]
    if not all(name in definitions for name in needs):
        raise _store.PackageError("此平台不支持所选组件。")
    return [key for name in needs for key in definitions[name][1]]


def menu(target):
    print("选择与目标电脑一致的组件。离线安装时，请选择预下载过的组件。")
    options = []
    for key, title in _CHOICES.items():
        try:
            size = sum(ASSETS[k][1] for k in assets_for(key, target))
        except _store.PackageError:
            continue
        options.append(key)
        print(f"  {len(options)}. {title} · {size / 1_000_000:.1f} MB")
    index = input("输入序号后回车（直接回车选 1，输入 q 取消） ").strip() or "1"
    if index.lower() == "q":
        return None
    if (
        not index.isascii()
        or not index.isdigit()
        or len(index) > 2
        or not 1 <= int(index) <= len(options)
    ):
        raise _store.PackageError("序号无效。")
    return options[int(index) - 1]


def main(argv=None):
    parser = argparse.ArgumentParser(description="年迹识别组件 · 离线缓存助手")
    parser.add_argument("action", choices=("prepare", "check", "install"))
    parser.add_argument("--component", choices=tuple(_CHOICES), default="all")
    parser.add_argument("--target", choices=tuple(GROUPS))
    parser.add_argument("--cache-dir", type=Path, default=Path.home() / "Downloads" / "YearTraceModels")
    parser.add_argument("--home", type=Path, default=db.default_home())
    parser.add_argument("--interactive", action="store_true")
    args = parser.parse_args(argv)
    cache = args.cache_dir.expanduser().absolute()
    home = args.home.expanduser().absolute()
    target = args.target or (_store._target() if args.action == "install" else "windows-cp314")
    try:
        if args.action == "install" and target != _store._target():
            raise _store.PackageError("目标版本与当前运行环境不一致。")
        print(f"目标运行环境 {target}\n缓存目录 {cache}", flush=True)
        if args.interactive:
            if args.action == "prepare":
                print("仅从固定的上游网址下载所选组件，不读取或上传工作资料。")
            else:
                print("全程断网可用。请先退出年迹本地服务。")
            component = menu(target)
            if not component:
                return 0
        else:
            component = args.component
        keys = assets_for(component, target)
        if component == "cuda" and args.action != "check":
            size = sum(ASSETS[key][1] for key in keys)
            print(f"CUDA 组件合计 {size / 1_000_000:.1f} MB。建议目标电脑预留 3 GB。")
            print(f"请先核对 NVIDIA 许可 {_store.CUDA_LICENSE}")
            if args.interactive and input("确认使用此可选组件？输入 y 继续 ").strip().lower() != "y":
                print("已取消。")
                return 0
        if args.action in ("install", "check") and not _store._safe_dir(cache):
            raise _store.PackageError("找不到缓存，请将完整 YearTraceModels 文件夹复制到上述位置。")
        for index, key in enumerate(keys, start=1):
            url = ASSETS[key][0]
            print(f"[{index}/{len(keys)}] {url.rsplit('/', 1)[-1]}", flush=True)
            _store.cache_asset(cache, key, offline=args.action != "prepare")
        if args.action == "install":
            with jobs.worker_lock(home):
                result = media.install(home / "models", component, cache_dir=cache, offline=True)
            if result["status"] != "ok":
                raise _store.PackageError(result["reason"])
            print("安装和校验完成。请重新打开年迹查看识别设置。")
        elif args.action == "prepare":
            print("预下载和校验完成。请将缓存文件夹整体复制到目标电脑的下载目录。")
        else:
            print("校验通过。")
        return 0
    except _store.PackageError as exc:
        print(f"未完成。{exc}", file=sys.stderr)
    except (EOFError, KeyboardInterrupt):
        print("已取消。", file=sys.stderr)
    except (ValueError, OSError):
        print("未完成。请退出年迹后检查网络、缓存目录、磁盘权限和可用空间。", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
