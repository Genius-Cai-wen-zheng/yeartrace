"""Opt-in, single-request speech/OCR adapters. No LLM, telemetry or retries.

Only the local consent and budget controller may call recognize. Quote is
offline, never reads credentials and never opens a network connection.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import json
import re
import ssl
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_CEILING, Decimal
from pathlib import Path
from urllib.parse import urlencode

from .media.prepare import InputError, audio_snapshot, image_snapshot, read_local

_ASR = "asr"
_OCR = "ocr"
_JSON = "application/json; charset=utf-8"
_OCTET = "application/octet-stream"
_MAX_REPLY = 2_000_000
_MAX_TEXT = 64_000
_PRICE_DATE = "2026-12-26"


@dataclass(frozen=True)
class _Service:
    name: str
    fields: tuple[str, ...]
    description: str
    url: str


@dataclass(frozen=True)
class _Route:
    engine: str
    host: str
    price: str  # yuan per request, or yuan per hour for time-based routes
    price_url: str
    hourly: bool = False
    max_seconds: int = 60
    path: str = "/"
    version: str = ""
    region: str = ""

    def fingerprint(self, *, billing=True):
        # Update this protocol revision if media preparation or adapter semantics
        # change. A price-only change invalidates consent but not a prior result.
        identity = [1, self.host, self.path, self.engine, self.version, self.region]
        if billing:
            identity.extend([self.price, self.hourly, self.max_seconds])
        return hashlib.sha256(json.dumps(identity, separators=(",", ":")).encode()).hexdigest()


# Identifiers are also used by Windows DPAPI. Never accept endpoints from input.
_SERVICES = {
    "tencent": _Service(
        "腾讯云",
        ("secret_id", "secret_key"),
        "一句话识别（≤60 秒）和通用印刷体识别。请使用最小权限的 CAM 子用户。",
        "https://console.cloud.tencent.com/cam/capi",
    ),
    "baidu": _Service(
        "百度智能云",
        ("api_key",),
        "通用文字识别标准版。使用仅授权该接口的百度智能云 API Key，建议短期凭据。",
        "https://console.bce.baidu.com/iam/#/iam/apikey/list",
    ),
    "aliyunasr": _Service(
        "阿里云智能语音交互",
        ("app_key", "nls_token"),
        "上海地域一句话识别（≤60 秒）。使用匹配音频采样率的项目和有效 Token。",
        "https://nls-portal.console.aliyun.com/applist",
    ),
    "aliyun": _Service(
        "阿里云文字识别",
        ("access_key_id", "access_key_secret"),
        "杭州地域通用文字识别。请使用仅有 RecognizeGeneral 权限的 RAM 用户。",
        "https://help.aliyun.com/zh/ocr/getting-started/use-process",
    ),
    "volcengine": _Service(
        "火山引擎豆包语音（限已开通极速版）",
        ("api_key",),
        "录音文件识别极速版（≤600 秒）。官方已下线自助开通，新用户需联系官方支持。"
        "仅限已有 volc.bigasr.auc_turbo 权限的新版凭据。",
        "https://docs.volcengine.com/docs/doubao-voice/access-must-read-1?lang=zh",
    ),
}

_ROUTES = {
    ("tencent", _ASR): _Route(
        "SentenceRecognition",
        "asr.tencentcloudapi.com",
        "0.0032",
        "https://cloud.tencent.com/document/product/1093/35686",
        version="2019-06-14",
    ),
    ("tencent", _OCR): _Route(
        "GeneralBasicOCR",
        "ocr.tencentcloudapi.com",
        "0.15",
        "https://cloud.tencent.com/document/product/866/17619",
        version="2018-11-19",
        region="ap-guangzhou",
    ),
    ("baidu", _OCR): _Route(
        "general_basic",
        "aip.baidubce.com",
        "0.0050",
        "https://ai.baidu.com/ai-doc/OCR/9k3h7xuv6",
        path="/rest/2.0/ocr/v1/general_basic",
    ),
    ("aliyunasr", _ASR): _Route(
        "NLS /stream/v1/asr",
        "nls-gateway-cn-shanghai.aliyuncs.com",
        "0.0035",
        "https://help.aliyun.com/zh/isi/getting-started/billing-10",
        path="/stream/v1/asr",
    ),
    ("aliyun", _OCR): _Route(
        "RecognizeGeneral",
        "ocr-api.cn-hangzhou.aliyuncs.com",
        "0.0825",
        "https://help.aliyun.com/zh/ocr/product-overview/pay-as-you-go",
        version="2021-07-07",
    ),
    ("volcengine", _ASR): _Route(
        "volc.bigasr.auc_turbo",
        "openspeech.bytedance.com",
        "4.50",
        "https://www.volcengine.com/docs/6561/1359370",
        hourly=True,
        max_seconds=600,
        path="/api/v3/auc/bigmodel/recognize/flash",
    ),
}


def route_id(provider: str, kind: str, *, billing=True) -> str:
    route = _ROUTES.get((provider, kind))
    if route is None:
        raise ValueError("所选服务不再支持此种识别，请重新选择。")
    return route.fingerprint(billing=billing)


def catalog() -> dict:
    """Static vendor metadata only. Different Alibaba services use different credentials."""
    result = {}
    for key, service in _SERVICES.items():
        pricing = {}
        for (provider, kind), route in _ROUTES.items():
            if key == provider:
                pricing[kind] = {
                    "unit": "小时" if route.hourly else "次",
                    "yuan": route.price,
                    "url": route.price_url,
                    "host": route.host,
                    "engine": route.engine,
                    "max_seconds": route.max_seconds if kind == _ASR else 0,
                }
        result[key] = {
            "name": service.name,
            "fields": list(service.fields),
            "description": service.description,
            "url": service.url,
            "asr": _ASR in pricing,
            "ocr": _OCR in pricing,
            "pricing": pricing,
            "price_date": _PRICE_DATE,
        }
    return result


@dataclass(frozen=True)
class _Snapshot:
    route: _Route
    digest: str
    data: bytes
    rate: int = 0
    frames: int = 0


def _snapshot(path, kind, provider, model_dir, expected=None) -> _Snapshot:
    route = _ROUTES.get((provider, kind))
    if not route:
        raise InputError("此服务不支持该识别类型。")
    limit = 5_000_000 if kind == _OCR else (24_000_000 if route.hourly else 12_000_000)
    raw = read_local(Path(path), limit)
    digest = hashlib.sha256(raw).hexdigest()
    if expected is not None and not hmac.compare_digest(digest, expected):
        raise InputError("文件已发生变化，请重新预览、估价和授权。")
    if kind == _ASR:
        wav, rate, frames = audio_snapshot(raw, model_dir, route.max_seconds)
        if provider == "tencent" and 4 * ((len(wav) + 2) // 3) > 3_000_000:
            raise InputError("音频编码后超过 3 MB。")
        return _Snapshot(route, digest, wav, rate, frames)
    image = image_snapshot(raw)
    if provider == "baidu" and len(_baidu_body(image)) > 8_000_000:
        raise InputError("图片经表单编码后超过 8 MB。")
    return _Snapshot(route, digest, image)


def quote(path: Path, kind: str, provider: str, *, model_dir: Path | None = None) -> dict:
    """Estimate list price ignoring quotas. Reserve integer fen rounded up per item.

    'seconds' is the exact decoded duration, not expected latency. For hourly
    billing 'units' is duration in seconds rounded up, otherwise one API call.
    """
    try:
        item = _snapshot(path, kind, provider, model_dir)
    except InputError as exc:
        reason = str(exc)
    except (OSError, TypeError, ValueError, OverflowError):
        reason = "无法安全读取或估价，请改用本地识别。"
    else:
        return _estimate(item)
    return {
        "status": "skipped",
        "units": 0,
        "price_yuan": "0",
        "price_fen": 0,
        "seconds": 0.0,
        "sha256": "",
        "upload_bytes": 0,
        "description": reason,
        "reason": reason,
    }


def _estimate(item: _Snapshot) -> dict:
    route = item.route
    seconds = Decimal(item.frames) / Decimal(item.rate or 1)
    units = int(seconds.to_integral_value(rounding=ROUND_CEILING)) if route.hourly else 1
    price = Decimal(route.price)
    yuan = price * seconds / 3600 if route.hourly else price
    reserve = price * units / 3600 if route.hourly else price
    fen = int((reserve * 100).to_integral_value(rounding=ROUND_CEILING))
    unit = "小时" if route.hourly else "次"
    return {
        "status": "ok",
        "reason": "",
        "units": units,
        "seconds": float(seconds),
        "price_yuan": format(yuan, "f"),
        "price_fen": fen,
        "sha256": item.digest,
        "upload_bytes": len(item.data),
        "description": f"{route.engine} · {route.price} 元/{unit}，单项预留 {fen} 分，未扣免费额度。",
        "host": route.host,
        "route_id": route.fingerprint(),
        "price_url": route.price_url,
        "price_date": _PRICE_DATE,
    }


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _mac(key: bytes, value: str) -> bytes:
    return hmac.digest(key, value.encode("utf-8"), "sha256")


def _json(data: dict) -> bytes:
    return json.dumps(data, separators=(",", ":")).encode("utf-8")


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _baidu_body(data: bytes) -> bytes:
    return urlencode({"image": _b64(data)}).encode("ascii")


def _tencent(item, keys):
    """TC3 POST signing per Tencent Cloud API 3.0 (UTC date and exact bytes)."""
    host, action = item.route.host, item.route.engine
    service = host.split(".")[0]
    if service == _ASR:
        payload = {
            "SourceType": 1,
            "VoiceFormat": "wav",
            "Data": _b64(item.data),
            "DataLen": len(item.data),
            "EngSerViceType": "16k_zh" if item.rate == 16000 else "8k_zh",
        }
    else:
        payload = {"ImageBase64": _b64(item.data)}
    body = _json(payload)
    stamp = int(time.time())
    date = datetime.fromtimestamp(stamp, UTC).strftime("%Y-%m-%d")
    signed = "content-type;host;x-tc-action"
    canonical = f"content-type:{_JSON}\nhost:{host}\nx-tc-action:{action.lower()}\n"
    request = f"POST\n{item.route.path}\n\n{canonical}\n{signed}\n{_sha(body)}"
    scope = f"{date}/{service}/tc3_request"
    to_sign = f"TC3-HMAC-SHA256\n{stamp}\n{scope}\n{_sha(request.encode())}"
    date_key = _mac(("TC3" + keys["secret_key"]).encode(), date)
    signing_key = _mac(_mac(date_key, service), "tc3_request")
    headers = {
        "Content-Type": _JSON,
        "Host": host,
        "X-TC-Action": action,
        "X-TC-Version": item.route.version,
        "X-TC-Timestamp": str(stamp),
        "Authorization": f"TC3-HMAC-SHA256 Credential={keys['secret_id']}/{scope}, "
        f"SignedHeaders={signed}, Signature={_mac(signing_key, to_sign).hex()}",
    }
    if item.route.region:
        headers["X-TC-Region"] = item.route.region
    return item.route.path, headers, body


def _aliyun(item, keys):
    """Alibaba Cloud RPC v3, binary body, no public media URL."""
    body = item.data
    digest = _sha(body)
    headers = {
        "host": item.route.host,
        "content-type": _OCTET,
        "x-acs-action": item.route.engine,
        "x-acs-version": item.route.version,
        "x-acs-date": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "x-acs-content-sha256": digest,
        "x-acs-signature-nonce": str(uuid.uuid4()),
    }
    signed = ";".join(sorted(headers))
    canonical = "".join(f"{name}:{headers[name]}\n" for name in sorted(headers))
    request = f"POST\n{item.route.path}\n\n{canonical}\n{signed}\n{digest}"
    to_sign = "ACS3-HMAC-SHA256\n" + _sha(request.encode("utf-8"))
    signature = _mac(keys["access_key_secret"].encode(), to_sign).hex()
    headers["Authorization"] = (
        f"ACS3-HMAC-SHA256 Credential={keys['access_key_id']},SignedHeaders={signed},Signature={signature}"
    )
    return item.route.path, headers, body


def _aliyunasr(item, keys):
    query = urlencode({"appkey": keys["app_key"], "format": "wav", "sample_rate": item.rate})
    return (
        item.route.path + "?" + query,
        {"Content-Type": _OCTET, "X-NLS-Token": keys["nls_token"]},
        item.data,
    )


def _baidu(item, keys):
    return (
        item.route.path,
        {
            "Content-Type": "application/x-www-form-urlencoded",
            "Authorization": "Bearer " + keys["api_key"],
        },
        _baidu_body(item.data),
    )


def _volcengine(item, keys):
    # The vendor's example places an app identifier in user.uid. We generate a
    # per-request pseudonym so the audio body contains no API key or device ID.
    request_id = str(uuid.uuid4())
    return (
        item.route.path,
        {
            "Content-Type": _JSON,
            "X-Api-Key": keys["api_key"],
            "X-Api-Resource-Id": item.route.engine,
            "X-Api-Request-Id": request_id,
            "X-Api-Sequence": "-1",
        },
        _json(
            {
                "user": {"uid": request_id},
                "audio": {"data": _b64(item.data)},
                "request": {"model_name": "bigmodel"},
            }
        ),
    )


_ADAPTERS = {
    "tencent": _tencent,
    "aliyun": _aliyun,
    "aliyunasr": _aliyunasr,
    "baidu": _baidu,
    "volcengine": _volcengine,
}


def _post(host: str, path: str, headers: dict, body: bytes) -> tuple[dict, str | None]:
    """Exactly one HTTPS POST. No redirects, SDK retries, proxy variables or callbacks."""
    # Do not inherit SSLKEYLOGFILE. Cloud requests may contain private audio,
    # visible document content and authentication headers.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_default_certs()
    connection = http.client.HTTPSConnection(host, timeout=45, context=context)
    try:
        connection.set_debuglevel(0)
        connection.request("POST", path, body, headers)
        response = connection.getresponse()
        if response.status != 200 or (response.length or 0) > _MAX_REPLY:
            raise ValueError
        raw = response.read(_MAX_REPLY + 1)
        if len(raw) > _MAX_REPLY:
            raise ValueError
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise TypeError
        return data, response.getheader("X-Api-Status-Code")
    finally:
        connection.close()


def _parse(provider: str, kind: str, data: dict, code: str | None) -> str:
    if provider == "tencent":
        response = data["Response"]
        if "Error" in response:
            raise ValueError
        if kind == _ASR:
            text = response["Result"]
        else:
            text = "\n".join(row["DetectedText"] for row in response["TextDetections"])
    elif provider == "baidu":
        if "error_code" in data:
            raise ValueError
        text = "\n".join(row["words"] for row in data["words_result"])
    elif provider == "aliyun":
        if data.get("Code") not in (None, "200", "OK", "Success"):
            raise ValueError
        content = data["Data"]
        text = (json.loads(content) if isinstance(content, str) else content)["content"]
    elif provider == "aliyunasr":
        if data.get("status") != 20000000:
            raise ValueError
        text = data["result"]
    elif provider == "volcengine":
        if code != "20000000":
            raise ValueError
        text = data["result"]["text"]
    else:
        raise ValueError
    if not isinstance(text, str) or not text.strip():
        raise ValueError
    text.encode("utf-8", "strict")
    return text.strip()


def recognize(
    path: Path,
    kind: str,
    provider: str,
    credentials: dict,
    *,
    expected_sha256: str | None = None,
    model_dir: Path | None = None,
    before_submit: Callable[[dict], bool] | None = None,
) -> dict:
    """Only after controller approval. Charge conservatively on ambiguous failure."""
    result = {
        "status": "skipped",
        "text": "",
        "engine": "cloud",
        "reason": "",
        "partial": False,
        "submitted": False,
    }
    try:
        if (
            not callable(before_submit)
            or not isinstance(expected_sha256, str)
            or not re.fullmatch("[a-f0-9]{64}", expected_sha256)
        ):
            raise InputError("请先在本地完成费用预览和文件授权。")
        service = _SERVICES.get(provider)
        if (
            not service
            or not isinstance(credentials, dict)
            or not all(
                isinstance(credentials.get(field), str)
                and re.fullmatch(r"[!-~]{1,4096}", credentials[field])
                for field in service.fields
            )
        ):
            raise InputError("请在本机核对服务和凭据，不能填写空格或换行。")
        snapshot = _snapshot(path, kind, provider, model_dir, expected_sha256)
        result["engine"] = f"{provider}/{snapshot.route.engine}"
        target, headers, body = _ADAPTERS[provider](snapshot, credentials)
    except InputError as exc:
        result["reason"] = str(exc)
        return result
    except (TypeError, ValueError, OSError, KeyError, OverflowError):
        result["reason"] = "本地准备未通过，未提交。请重新预览。"
        return result

    # No request or budget reservation until decoding, file validation and signing
    # are complete. The controller checks the quote for this exact in-memory body.
    if before_submit(_estimate(snapshot)) is not True:
        result.update(approval_required=True, reason="授权、凭据或预算已变化，未上传，请重新确认。")
        return result

    result["submitted"] = True  # Network errors may arrive after a billable upload.
    try:
        response, code = _post(snapshot.route.host, target, headers, body)
        text = _parse(provider, kind, response, code)
        if any(len(credentials[key]) >= 8 and credentials[key] in text for key in service.fields):
            raise ValueError
    except (
        OSError,
        http.client.HTTPException,
        ValueError,
        KeyError,
        TypeError,
        RecursionError,
        OverflowError,
    ):
        # Do not interpolate external exceptions. They may echo credentials, raw
        # messages, URLs or user-supplied instructions.
        result.update(
            status="error",
            reason="云端未返回可用识别结果，可能已计费。请核对官方账单、权限、额度和网络。未自动重试。",
        )
        return result
    partial = len(text) > _MAX_TEXT
    result.update(
        status="ok",
        text=text[:_MAX_TEXT],
        partial=partial,
        reason="仅保留前 64000 字，请核对原件。" if partial else "",
    )
    return result
