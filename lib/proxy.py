"""공용 실습 서버에 안전하게 요청을 전달하는 Python 프록시."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import re
from typing import Awaitable, Callable, Mapping
from urllib.parse import urlsplit

import httpx
from starlette.requests import Request
from starlette.responses import Response


ROOT = Path(__file__).resolve().parent.parent
PROMPT_FILE = ROOT / "prompt.txt"
REFERENCE_FILE = ROOT / "rag.txt"
PRACTICE_API_URL = "https://asklab-api-shared.vercel.app/api/chat"
MAX_REQUEST_BYTES = 64 * 1024
MAX_RESPONSE_BYTES = 256 * 1024
MAX_MESSAGES = 20
MAX_MESSAGE_CHARS = 8_000
MAX_TOTAL_CHARS = 20_000
MAX_SAFE_INTEGER = 9_007_199_254_740_991


class BodyTooLarge(ValueError):
    pass


def _json_bytes(value: object) -> bytes:
    # UTF-8 문자 수를 유지하며 JSON에 들어온 단독 surrogate도 안전하게 이스케이프합니다.
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode(
        "utf-8", errors="backslashreplace"
    )


def json_response(status: int, body: dict, headers: dict | None = None) -> Response:
    return Response(
        _json_bytes(body),
        status_code=status,
        media_type="application/json",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", **(headers or {})},
    )


def fail(status: int, message: str, headers: dict | None = None) -> Response:
    return json_response(status, {"error": message}, headers)


def _reject_json_constant(value: str) -> None:
    raise ValueError("Invalid JSON constant")


def _parse_json(raw: bytes) -> object:
    return json.loads(raw.decode("utf-8"), parse_constant=_reject_json_constant)


def _request_origin(request: Request) -> str:
    parts = urlsplit(str(request.url))
    host = parts.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    default_port = 443 if parts.scheme == "https" else 80
    port = f":{parts.port}" if parts.port and parts.port != default_port else ""
    return f"{parts.scheme}://{host}{port}"


def _check_declared_length(headers: Mapping[str, str], limit: int) -> None:
    declared = headers.get("content-length", "")
    if re.fullmatch(r"[0-9]+", declared) and int(declared) > limit:
        raise BodyTooLarge()


async def _read_request(request: Request) -> bytes:
    _check_declared_length(request.headers, MAX_REQUEST_BYTES)
    result = bytearray()
    async for chunk in request.stream():
        if len(result) + len(chunk) > MAX_REQUEST_BYTES:
            raise BodyTooLarge()
        result.extend(chunk)
    return bytes(result)


async def _read_upstream(response: httpx.Response) -> bytes:
    _check_declared_length(response.headers, MAX_RESPONSE_BYTES)
    result = bytearray()
    async for chunk in response.aiter_bytes():
        if len(result) + len(chunk) > MAX_RESPONSE_BYTES:
            raise BodyTooLarge()
        result.extend(chunk)
    return bytes(result)


def _valid_messages(body: object) -> bool:
    if not isinstance(body, dict) or set(body) != {"messages"}:
        return False
    messages = body["messages"]
    if not isinstance(messages, list) or not 1 <= len(messages) <= MAX_MESSAGES:
        return False
    for message in messages:
        if not isinstance(message, dict) or set(message) != {"role", "content"}:
            return False
        if message["role"] not in ("user", "assistant") or not isinstance(message["content"], str):
            return False
        if not message["content"].strip() or len(message["content"]) > MAX_MESSAGE_CHARS:
            return False
    return messages[-1]["role"] == "user"


def _shorten(value: str, limit: int, suffix: str = "") -> str:
    return value if len(value) <= limit else value[:limit - len(suffix)] + suffix


def _filter_response(data: object) -> dict | None:
    if not isinstance(data, dict) or not isinstance(data.get("reply"), str) or not data["reply"].strip():
        return None
    result = {"reply": _shorten(data["reply"], MAX_MESSAGE_CHARS, "\n\n[일부 생략]")}
    if isinstance(data.get("usage"), dict):
        usage = {}
        for key in ("inputTokens", "outputTokens", "totalTokens"):
            if key not in data["usage"]:
                continue
            value = data["usage"][key]
            if value is None or (type(value) is int and 0 <= value <= MAX_SAFE_INTEGER):
                usage[key] = value
        if usage:
            result["usage"] = usage
    for key in ("model", "requestId"):
        if isinstance(data.get(key), str):
            result[key] = _shorten(data[key], 128)
    return result


async def _read_text(path: Path) -> str:
    return await asyncio.to_thread(path.read_text, encoding="utf-8")


class ChatProxy:
    """요청 검증 후 공용 서버를 한 번 호출합니다. 재시도는 공용 서버가 담당합니다."""

    def __init__(
        self,
        env: Mapping[str, str] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        read_text: Callable[[Path], Awaitable[str]] | None = None,
        timeout_seconds: float = 55,
    ) -> None:
        self.env = os.environ if env is None else env
        self.transport = transport
        self.read_text = read_text or _read_text
        self.timeout_seconds = timeout_seconds

    async def handle(self, request: Request) -> Response:
        diagnostics: dict[str, str] = {}
        try:
            # 검증·자료 읽기·공용 서버 호출이 하나의 마감 시간을 공유하며, 초과하면 실제 작업을 취소합니다.
            async with asyncio.timeout(self.timeout_seconds):
                return await self._handle(request, diagnostics)
        except TimeoutError:
            return fail(504, "응답 시간이 초과되었습니다. 잠시 후 다시 시도해 주세요.", diagnostics)
        except Exception:
            # 예외 메시지나 설정 값을 학생 화면으로 내보내지 않습니다.
            return fail(500, "서버에서 요청을 처리하지 못했습니다.", diagnostics)

    async def _handle(self, request: Request, diagnostics: dict[str, str]) -> Response:
        if request.method != "POST":
            return fail(405, "POST 요청만 사용할 수 있습니다.", {"Allow": "POST"})
        origin = request.headers.get("origin")
        if origin and origin != _request_origin(request):
            return fail(403, "이 사이트에서 보낸 요청만 사용할 수 있습니다.")
        token = self.env.get("PRACTICE_TOKEN")
        if not isinstance(token, str) or not re.fullmatch(r"[\x21-\x7e]{1,512}", token):
            return fail(500, "서버 환경변수 PRACTICE_TOKEN을 확인해 주세요.")
        if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
            return fail(400, "JSON 형식으로 요청해 주세요.")
        try:
            body = _parse_json(await _read_request(request))
        except BodyTooLarge:
            return fail(413, "요청이 너무 큽니다. 대화를 줄여 주세요.")
        except (ValueError, UnicodeError):
            return fail(400, "요청 내용을 확인해 주세요.")
        if not _valid_messages(body):
            return fail(400, "대화는 최대 20개, 메시지는 각 8,000자까지 보낼 수 있습니다. 마지막 메시지는 질문이어야 합니다.")
        try:
            system_prompt, reference_text = await asyncio.gather(
                self.read_text(PROMPT_FILE), self.read_text(REFERENCE_FILE)
            )
        except Exception:
            return fail(500, "수업 자료 파일을 읽을 수 없습니다.")
        material_chars = len(system_prompt) + len(reference_text)
        if material_chars > MAX_TOTAL_CHARS:
            return fail(500, "prompt.txt와 rag.txt의 합계는 20,000자 이하여야 합니다.")
        if material_chars + sum(len(message["content"]) for message in body["messages"]) > MAX_TOTAL_CHARS:
            return fail(400, "수업 자료와 대화의 합계는 20,000자까지입니다. 새 대화를 시작하거나 자료를 줄여 주세요.")
        payload = _json_bytes({
            "messages": body["messages"], "systemPrompt": system_prompt, "referenceText": reference_text,
        })
        if len(payload) > MAX_REQUEST_BYTES:
            return fail(413, "수업 자료와 대화의 전송 크기가 64KB를 넘었습니다. 대화나 자료를 줄여 주세요.")
        try:
            # 환경 프록시와 리디렉션은 사용하지 않습니다. 공용 서버만 한 번 호출합니다.
            async with httpx.AsyncClient(
                transport=self.transport, timeout=None, follow_redirects=False, trust_env=False,
            ) as client:
                async with client.stream(
                    "POST", PRACTICE_API_URL, content=payload,
                    headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
                ) as upstream:
                    # 공용 서버에서 확인된 비밀값 없는 진단 항목만 전달합니다.
                    gateway = upstream.headers.get("x-practice-gateway")
                    attempts = upstream.headers.get("x-practice-attempts")
                    if gateway in ("A", "B"):
                        diagnostics["X-Practice-Gateway"] = gateway
                    if attempts in ("1", "2"):
                        diagnostics["X-Practice-Attempts"] = attempts
                    # 오류 원문은 읽지 않고, 여기서 추가 생성을 요청하지 않습니다.
                    if not upstream.is_success:
                        if upstream.status_code == 429:
                            return fail(429, "실습 서버의 사용 한도에 도달했습니다. 잠시 후 다시 시도해 주세요.", diagnostics)
                        if upstream.status_code == 504:
                            return fail(504, "응답 시간이 초과되었습니다. 잠시 후 다시 시도해 주세요.", diagnostics)
                        return fail(502, "실습 서버에 연결하지 못했습니다. 교수자에게 문의해 주세요.", diagnostics)
                    try:
                        data = _parse_json(await _read_upstream(upstream))
                    except (ValueError, UnicodeError):
                        return fail(502, "실습 서버 응답을 읽지 못했습니다.", diagnostics)
                    result = _filter_response(data)
                    return (json_response(200, result, diagnostics) if result is not None
                            else fail(502, "실습 서버 응답 형식을 확인해 주세요.", diagnostics))
        except httpx.HTTPError:
            return fail(502, "실습 서버에 연결하지 못했습니다. 잠시 후 다시 시도해 주세요.", diagnostics)
