import base64
from getpass import getpass
from io import BytesIO
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

import requests
from PIL import Image


DECISIONS = {"held": "PLACE", "empty_grasp": "REALIGN", "uncertain": "REOBSERVE"}
EXPECTED = {"held": "held", "empty": "empty_grasp"}
PROMPT = (
    "这是桌面机械臂抬起后的两个视角。第一张是全局图，第二张是腕部图。"
    "任务目标是最初位于桌面中央的黑碗。根据实际画面判断它是否随夹爪抬起，"
    "还是夹爪抓空、黑碗仍在桌上。看不清或无法确认目标时用 uncertain。"
    '只返回一个 JSON 对象，字段为 status、next_action、evidence。'
    'status 只能是 held、empty_grasp、uncertain，分别对应 PLACE、REALIGN、REOBSERVE。'
    'evidence 用一句话说明可见依据。'
)


def image_part(path):
    # Keep the full-resolution PNG on disk and send a smaller image over the network.
    encoded_image = BytesIO()
    with Image.open(path) as image:
        image.convert("RGB").save(encoded_image, format="JPEG", quality=90, subsampling=0)
    encoded = base64.b64encode(encoded_image.getvalue()).decode("ascii")
    return {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{encoded}"}}


def camera_parts(folder):
    return [
        image_part(folder / "agentview.png"),
        image_part(folder / "robot0_eye_in_hand.png"),
    ]


def retryable_connection_error(exc):
    if isinstance(exc, requests.exceptions.SSLError):
        message = str(exc).lower()
        return "unexpected_eof" in message or "eof occurred" in message
    return isinstance(exc, (requests.exceptions.Timeout, requests.exceptions.ConnectionError))


def request_json(endpoint, model, key, prompt, images, *, on_retry=None):
    content = [{"type": "text", "text": prompt}, *images]
    payload = {"model": model, "messages": [{"role": "user", "content": content}]}
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    if not key:
        payload.update(response_format={"type": "json_object"}, temperature=0)
    for attempt in (1, 2):
        try:
            with requests.Session() as session:
                # Reconnect for each attempt. Loopback servers stay direct.
                session.trust_env = bool(key)
                response = session.post(
                    endpoint,
                    headers=headers,
                    json=payload,
                    timeout=(5, 60 if key else 120),
                    allow_redirects=False,
                )
        except requests.exceptions.RequestException as exc:
            if attempt == 2 or not retryable_connection_error(exc):
                raise
            reason = type(exc).__name__
        else:
            if attempt == 2 or response.status_code not in (502, 503, 504):
                break
            reason = f"HTTP {response.status_code}"
        if on_retry is not None:
            on_retry(reason)
    if response.status_code != 200:
        raise ValueError(f"视觉 API 返回 HTTP {response.status_code}")
    try:
        raw = response.json()["choices"][0]["message"]["content"]
        if not isinstance(raw, str):
            raise TypeError
        raw = raw.strip()
        if raw.startswith("```"):
            raw = raw.split("\n", 1)[1].rsplit("```", 1)[0]
        decision = json.loads(raw)
    except (KeyError, IndexError, TypeError, ValueError):
        raise ValueError("无法解析视觉 API 的 JSON 响应") from None
    if not isinstance(decision, dict):
        raise ValueError("视觉模型必须返回 JSON 对象")
    return decision


def inspect_pair(endpoint, model, key, folder):
    decision = request_json(endpoint, model, key, PROMPT, camera_parts(folder))
    status = decision.get("status")
    if not isinstance(status, str) or status not in DECISIONS or DECISIONS[status] != decision.get("next_action"):
        raise ValueError("视觉模型返回了无效的状态和动作组合")
    evidence = decision.get("evidence")
    if not isinstance(evidence, str) or not evidence.strip():
        raise ValueError("视觉模型没有提供画面依据")
    return {"status": status, "next_action": DECISIONS[status], "evidence": evidence}


PROJECT_ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = PROJECT_ROOT / ".env"
CONFIG_NAMES = ("VLM_CHAT_URL", "VLM_MODEL", "VLM_API_KEY", "VLM_HTTPS_PROXY")
BEARER_TOKEN = re.compile(r"[A-Za-z0-9._~+/-]+=*")


def load_vision_config():
    settings = {name: os.environ[name] for name in CONFIG_NAMES if name in os.environ}
    if ENV_PATH.is_symlink() or (ENV_PATH.exists() and not ENV_PATH.is_file()):
        raise SystemExit(".env 必须是普通文件。")
    if ENV_PATH.is_file():
        ENV_PATH.chmod(0o600)
        for line in ENV_PATH.read_text(encoding="utf-8-sig").splitlines():
            name, _, value = line.partition("=")
            name = name.strip()
            if name not in CONFIG_NAMES:
                continue
            value = value.strip()
            if len(value) >= 2 and value[0] in "\"'" and value[-1] == value[0]:
                value = value[1:-1]
            settings[name] = value

    endpoint = settings.get("VLM_CHAT_URL", "")
    model = settings.get("VLM_MODEL", "")
    if not endpoint or not model:
        raise SystemExit("请在项目的 .env 中填写 VLM_CHAT_URL 和 VLM_MODEL。")
    try:
        url = urlsplit(endpoint)
        has_valid_host = bool(url.hostname) and url.username is None and url.password is None
        is_local = has_valid_host and url.scheme == "http" and url.hostname in {
            "127.0.0.1", "localhost", "::1",
        }
        valid_url = is_local or (has_valid_host and url.scheme == "https")
    except ValueError:
        valid_url = False
    if not valid_url:
        raise SystemExit("VLM_CHAT_URL 应为完整的 HTTPS 请求地址或本机回环 HTTP 地址。")

    if is_local:
        return endpoint, model, ""

    key = settings.get("VLM_API_KEY", "")
    if not key and sys.stdin.isatty():
        key = getpass("视觉 API Key（输入隐藏，保存到 .env）: ").strip()
        if BEARER_TOKEN.fullmatch(key):
            descriptor = os.open(ENV_PATH, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
            with os.fdopen(descriptor, "a", encoding="utf-8") as handle:
                handle.write(f"\nVLM_API_KEY={key}\n")
    if not BEARER_TOKEN.fullmatch(key):
        raise SystemExit("请在项目的 .env 中填写有效的 VLM_API_KEY。")

    if "VLM_HTTPS_PROXY" in settings:
        proxy = settings["VLM_HTTPS_PROXY"]
        os.environ["HTTPS_PROXY"] = proxy
        os.environ["https_proxy"] = proxy
    return endpoint, model, key


def main():
    endpoint, model, key = load_vision_config()
    base = PROJECT_ROOT / "outputs" / "vision_samples"
    status_matches = True
    for label, expected in EXPECTED.items():
        try:
            decision = inspect_pair(endpoint, model, key, base / label)
        except requests.exceptions.RequestException as exc:
            raise SystemExit(f"视觉 API 请求失败 ({type(exc).__name__})。") from None
        except (KeyError, IndexError, TypeError, OSError, ValueError) as exc:
            if type(exc) is ValueError:
                raise SystemExit(str(exc)) from None
            raise SystemExit("无法读取图像或解析视觉 API 响应。") from None
        print(json.dumps({"sample": label, "expected": expected, **decision}, ensure_ascii=False))
        status_matches &= decision["status"] == expected
    if not status_matches:
        raise SystemExit("有样例未通过视觉判断。")


if __name__ == "__main__":
    main()
