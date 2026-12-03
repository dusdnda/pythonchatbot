"""실제 ASGI 경로와 httpx mock을 사용하는 검사. 실 API·실제 키를 사용하지 않습니다."""

import asyncio
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import httpx

from app import create_app
from lib.proxy import ChatProxy, PROMPT_FILE, REFERENCE_FILE, PRACTICE_API_URL


ENV = {"PRACTICE_TOKEN": "test-only-shared-token"}
MESSAGES = [{"role": "user", "content": "반복문을 설명해 주세요."}]
SUCCESS = {
    "reply": "연결 성공",
    "usage": {"inputTokens": 19, "outputTokens": 7, "totalTokens": 26},
    "model": "gpt-5.4-mini",
    "requestId": "test-request-id",
}


class TrackingStream(httpx.AsyncByteStream):
    def __init__(self, chunks=(), forbid_read=False):
        self.chunks = chunks
        self.forbid_read = forbid_read
        self.closed = False

    async def __aiter__(self):
        if self.forbid_read:
            raise AssertionError("Upstream error body must not be read")
        for chunk in self.chunks:
            yield chunk

    async def aclose(self):
        self.closed = True


class ProxyTests(unittest.IsolatedAsyncioTestCase):
    async def make_client(self, *, env=None, upstream=None, read_text=None, **options):
        calls, reads = [], []

        async def mock_upstream(request):
            calls.append(request)
            return await upstream(request) if upstream else httpx.Response(200, json=SUCCESS)

        async def mock_read(path):
            reads.append(path)
            return await read_text(path) if read_text else ""

        proxy = ChatProxy(
            env=ENV if env is None else env,
            transport=httpx.MockTransport(mock_upstream),
            read_text=mock_read,
            **options,
        )
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(proxy)),
            base_url="https://student.example",
            trust_env=False,
        )
        self.addAsyncCleanup(client.aclose)
        return client, calls, reads

    async def post(self, client, body=None, **options):
        return await client.post("/api/chat", json={"messages": MESSAGES} if body is None else body, **options)

    async def test_asgi_history_empty_materials_and_contract(self):
        client, calls, reads = await self.make_client()
        messages = [
            {"role": "user", "content": "반복문이 뭐예요?"},
            {"role": "assistant", "content": "동작을 반복할 때 사용합니다."},
            {"role": "user", "content": "예제를 보여 주세요."},
        ]
        response = await self.post(client, {"messages": messages}, headers={"Origin": "https://student.example"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), SUCCESS)
        self.assertEqual(len(calls), 1)
        self.assertEqual(json.loads(calls[0].content), {"messages": messages, "systemPrompt": "", "referenceText": ""})
        self.assertEqual(str(calls[0].url), PRACTICE_API_URL)
        self.assertEqual(calls[0].headers["authorization"], "Bearer " + ENV["PRACTICE_TOKEN"])
        self.assertNotIn("origin", calls[0].headers)
        self.assertNotIn("x-classroom-password", calls[0].headers)
        self.assertNotIn("access-control-allow-origin", response.headers)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertNotIn("x-practice-gateway", response.headers)
        self.assertNotIn("x-practice-attempts", response.headers)
        self.assertEqual(reads, [PROMPT_FILE, REFERENCE_FILE])




    async def test_non_post_and_cors_preflight(self):
        for method in ("GET", "HEAD", "OPTIONS", "PUT", "DELETE", "PATCH"):
            client, calls, _ = await self.make_client()
            response = await client.request(method, "/api/chat")
            self.assertEqual(response.status_code, 405)
            self.assertEqual(response.headers["allow"], "POST")
            self.assertNotIn("access-control-allow-origin", response.headers)
            self.assertEqual(calls, [])

    async def test_client_cannot_set_secrets_routing_or_prompt(self):
        for key in ("systemPrompt", "referenceText", "model", "apiKey", "token", "url", "gateway", "route",
                    "PRACTICE_API_URL", "PRACTICE_TOKEN", "PRACTICE_API_URL_B", "PRACTICE_TOKEN_B"):
            client, calls, reads = await self.make_client()
            response = await self.post(client, {"messages": MESSAGES, key: "forbidden"})
            self.assertEqual(response.status_code, 400)
            self.assertEqual(calls, [])
            self.assertEqual(reads, [])

    async def test_bad_message_shapes_and_limits(self):
        bodies = [[], {}, {"messages": []}, {"messages": "text"}, {"messages": [None]},
                  {"messages": [{"role": "system", "content": "text"}]},
                  {"messages": [{"role": "user", "content": "   "}]},
                  {"messages": [{"role": "user", "content": ["text"]}]},
                  {"messages": [{"role": "user", "content": "text", "extra": 1}]},
                  {"messages": [{"role": "assistant", "content": "text"}]},
                  {"messages": [{"role": "user", "content": "a" * 8001}]},
                  {"messages": [{"role": "user", "content": "text"}] * 21}]
        for body in bodies:
            client, calls, _ = await self.make_client()
            self.assertEqual((await self.post(client, body)).status_code, 400)
            self.assertEqual(calls, [])
        client, calls, _ = await self.make_client()
        response = await client.post("/api/chat", content="null", headers={"Content-Type": "application/json"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(calls, [])

    async def test_unicode_codepoint_and_exact_message_boundaries(self):
        client, calls, _ = await self.make_client()
        messages = [{"role": "user", "content": "😀" * 8000}] + [{"role": "user", "content": "a"}] * 19
        response = await self.post(client, {"messages": messages})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(calls[0].content)["messages"], messages)

    async def test_invalid_json_content_type_utf8_and_nonstandard_constants(self):
        for body in (b"{", b"\xff", b'{"messages": NaN}', b'{"messages": Infinity}'):
            client, calls, _ = await self.make_client()
            response = await client.post("/api/chat", content=body, headers={"Content-Type": "application/json"})
            self.assertEqual(response.status_code, 400)
            self.assertEqual(calls, [])
        client, calls, _ = await self.make_client()
        response = await client.post("/api/chat", content="{}", headers={"Content-Type": "text/plain"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(calls, [])

    async def test_declared_and_streamed_body_limits(self):
        client, calls, _ = await self.make_client()
        headers = {"Content-Type": "application/json", "Content-Length": "65537"}
        response = await client.post("/api/chat", content="{}", headers=headers)
        self.assertEqual(response.status_code, 413)
        self.assertEqual(calls, [])

        async def chunks():
            for _ in range(7):
                yield b" " * 10_000

        client, calls, _ = await self.make_client()
        response = await client.post("/api/chat", content=chunks(), headers={"Content-Type": "application/json"})
        self.assertEqual(response.status_code, 413)
        self.assertEqual(calls, [])
        client, calls, _ = await self.make_client()
        body = json.dumps({"messages": MESSAGES}).encode()
        response = await client.post("/api/chat", content=body + b" " * (65536 - len(body)), headers={"Content-Type": "application/json"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(calls), 1)

    async def test_material_files_are_fixed_and_passed_to_upstream(self):
        async def read_text(path):
            return "수업 프롬프트" if path == PROMPT_FILE else "참고 자료"

        client, calls, reads = await self.make_client(read_text=read_text)
        self.assertEqual((await self.post(client)).status_code, 200)
        payload = json.loads(calls[0].content)
        self.assertEqual(payload["systemPrompt"], "수업 프롬프트")
        self.assertEqual(payload["referenceText"], "참고 자료")
        self.assertEqual(reads, [PROMPT_FILE, REFERENCE_FILE])
        self.assertEqual(PROMPT_FILE, Path(__file__).resolve().parent.parent / "prompt.txt")

    async def test_total_material_and_history_character_limits(self):
        async def exact(path):
            return "x" * 9999

        client, calls, _ = await self.make_client(read_text=exact)
        response = await self.post(client, {"messages": [{"role": "user", "content": "ab"}]})
        self.assertEqual(response.status_code, 200)
        client, calls, _ = await self.make_client(read_text=exact)
        response = await self.post(client, {"messages": [{"role": "user", "content": "abc"}]})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(calls, [])

    async def test_material_only_limit_read_failure_and_upstream_byte_limit(self):
        async def too_long(path):
            return "x" * 10001

        async def missing(path):
            raise OSError("PRIVATE_FILE_PATH")

        async def many_bytes(path):
            return "😀" * 9000

        for reader, status in ((too_long, 500), (missing, 500), (many_bytes, 413)):
            client, calls, _ = await self.make_client(read_text=reader)
            response = await self.post(client)
            self.assertEqual(response.status_code, status)
            self.assertNotIn("PRIVATE_FILE_PATH", response.text)
            self.assertEqual(calls, [])

    async def test_success_filter_truncation_and_usage_types(self):
        async def upstream(request):
            return httpx.Response(200, json={
                "reply": "😀" * 8010, "model": "m" * 200, "requestId": "i" * 200,
                "usage": {"inputTokens": None, "outputTokens": True, "totalTokens": 2**53, "raw": ENV["PRACTICE_TOKEN"]},
                "token": ENV["PRACTICE_TOKEN"], "debug": "PRIVATE_DEBUG",
            })

        client, calls, _ = await self.make_client(upstream=upstream)
        response = await self.post(client)
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual(len(result["reply"]), 8000)
        self.assertTrue(result["reply"].endswith("[일부 생략]"))
        self.assertEqual(len(result["model"]), 128)
        self.assertEqual(len(result["requestId"]), 128)
        self.assertEqual(result["usage"], {"inputTokens": None})
        self.assertEqual(set(result), {"reply", "model", "requestId", "usage"})
        self.assertNotIn(ENV["PRACTICE_TOKEN"], response.text)

    async def test_invalid_success_and_oversized_stream_have_no_second_generation(self):
        values = [b"PRIVATE_ERROR", b'{"reply":""}', b'{"reply":42}', b'{"reply":"text","usage":NaN}', b"x" * 262145]
        for raw in values:
            stream = TrackingStream([raw])

            async def upstream(request):
                return httpx.Response(200, stream=stream)

            client, calls, _ = await self.make_client(upstream=upstream)
            response = await self.post(client)
            self.assertEqual(response.status_code, 502)
            self.assertEqual(len(calls), 1)
            self.assertTrue(stream.closed)
            self.assertNotIn("PRIVATE_ERROR", response.text)






    async def test_no_fallback_for_auth_validation_redirect_or_network_exception(self):
        for status in (301, 302, 400, 401, 403, 422, 500):
            async def upstream(request):
                return httpx.Response(status, headers={"Location": "https://evil.example/private"})

            client, calls, _ = await self.make_client(upstream=upstream)
            self.assertEqual((await self.post(client)).status_code, 502)
            self.assertEqual(len(calls), 1)

        async def network_error(request):
            raise httpx.ConnectError("PRIVATE_NETWORK " + ENV["PRACTICE_TOKEN"])

        client, calls, _ = await self.make_client(upstream=network_error)
        response = await self.post(client)
        self.assertEqual(response.status_code, 502)
        self.assertEqual(len(calls), 1)
        self.assertNotIn("PRIVATE_NETWORK", response.text)



    async def test_http_client_disables_environment_proxies_and_redirects(self):
        client, calls, _ = await self.make_client()
        actual_client = httpx.AsyncClient
        with patch("lib.proxy.httpx.AsyncClient", wraps=actual_client) as factory:
            self.assertEqual((await self.post(client)).status_code, 200)
        self.assertEqual(factory.call_count, 1)
        self.assertIs(factory.call_args.kwargs["trust_env"], False)
        self.assertIs(factory.call_args.kwargs["follow_redirects"], False)
        self.assertIsNone(factory.call_args.kwargs["timeout"])


    async def test_first_attempt_timeout_does_not_start_second(self):
        cancelled = False

        async def upstream(request):
            nonlocal cancelled
            try:
                await asyncio.Event().wait()
            finally:
                cancelled = True

        client, calls, _ = await self.make_client(upstream=upstream, timeout_seconds=0.3)
        response = await self.post(client)
        self.assertEqual(response.status_code, 504)
        self.assertEqual(len(calls), 1)
        self.assertTrue(cancelled)

    async def test_deadline_also_cancels_material_preparation_without_upstream(self):
        async def slow_read(path):
            await asyncio.Event().wait()

        client, calls, _ = await self.make_client(read_text=slow_read, timeout_seconds=0.01)
        response = await self.post(client)
        self.assertEqual(response.status_code, 504)
        self.assertEqual(calls, [])
        self.assertNotIn("x-practice-gateway", response.headers)

    async def test_static_allowlist_private_files_and_disabled_docs(self):
        client, calls, _ = await self.make_client()
        for path in ("/", "/index.html", "/app.js", "/styles.css"):
            response = await client.get(path)
            self.assertEqual(response.status_code, 200, path)
            self.assertEqual(response.headers["x-content-type-options"], "nosniff")
            self.assertIn("frame-ancestors 'none'", response.headers["content-security-policy"])
            head = await client.head(path)
            self.assertEqual(head.status_code, 200)
            self.assertEqual(head.content, b"")
        for path in ("/.env", "/prompt.txt", "/rag.txt", "/lib/proxy.py", "/app.py", "/tests/test_proxy.py",
                     "/README.md", "/docs", "/openapi.json", "/redoc", "/api/chat/", "/public/index.html", "/%2e%2e/prompt.txt"):
            self.assertEqual((await client.get(path)).status_code, 404, path)
        self.assertEqual((await client.post("/app.js")).status_code, 404)
        self.assertEqual(calls, [])


    async def test_only_one_environment_variable_and_no_entry_code(self):
        client, calls, _ = await self.make_client()
        response = await self.post(client)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(str(calls[0].url), "https://asklab-api-shared.vercel.app/api/chat")
        self.assertEqual(calls[0].headers["authorization"], "Bearer " + ENV["PRACTICE_TOKEN"])
        self.assertNotIn(ENV["PRACTICE_TOKEN"], response.text + str(response.headers))
        self.assertNotIn("x-classroom-password", calls[0].headers)

    async def test_url_and_legacy_config_cannot_change_fixed_destination(self):
        env = {**ENV, "PRACTICE_API_URL": "https://evil.example", "PRACTICE_API_URL_B": "https://evil.example",
               "PRACTICE_TOKEN_B": "legacy", "CLASSROOM_PASSWORD": "legacy"}
        client, calls, _ = await self.make_client(env=env)
        self.assertEqual((await self.post(client)).status_code, 200)
        self.assertEqual(str(calls[0].url), PRACTICE_API_URL)
        self.assertEqual(calls[0].headers["authorization"], "Bearer " + ENV["PRACTICE_TOKEN"])

    async def test_invalid_token_configuration_stops_before_reading_files(self):
        for value in (None, "", " ", "has space", "line\nbreak", "한국어", "x" * 513):
            client, calls, reads = await self.make_client(env={"PRACTICE_TOKEN": value})
            response = await self.post(client)
            self.assertEqual(response.status_code, 500)
            self.assertEqual(calls, [])
            self.assertEqual(reads, [])

    async def test_cross_origin_rejected_without_upstream(self):
        for origin in ("null", "https://other.example", "https://student.example/", "http://student.example"):
            client, calls, _ = await self.make_client()
            response = await self.post(client, headers={"Origin": origin})
            self.assertEqual(response.status_code, 403)
            self.assertNotIn("access-control-allow-origin", response.headers)
            self.assertEqual(calls, [])

    async def test_safe_shared_diagnostics_and_no_client_control(self):
        async def upstream(request):
            return httpx.Response(200, json=SUCCESS, headers={"X-Practice-Gateway": "B", "X-Practice-Attempts": "2", "X-Private": ENV["PRACTICE_TOKEN"]})
        client, calls, _ = await self.make_client(upstream=upstream)
        response = await self.post(client, headers={"X-Practice-Gateway": "A", "X-Practice-Attempts": "1"})
        self.assertEqual(response.headers["x-practice-gateway"], "B")
        self.assertEqual(response.headers["x-practice-attempts"], "2")
        self.assertNotIn("x-private", response.headers)
        self.assertNotIn("x-practice-gateway", calls[0].headers)
        self.assertNotIn("x-practice-attempts", calls[0].headers)
        self.assertEqual(len(calls), 1)

    async def test_untrusted_diagnostic_values_are_omitted(self):
        async def upstream(request):
            return httpx.Response(200, json=SUCCESS, headers={"X-Practice-Gateway": ENV["PRACTICE_TOKEN"], "X-Practice-Attempts": "100"})
        client, calls, _ = await self.make_client(upstream=upstream)
        response = await self.post(client)
        self.assertNotIn("x-practice-gateway", response.headers)
        self.assertNotIn("x-practice-attempts", response.headers)

    async def test_shared_error_statuses_never_trigger_nested_retry(self):
        for status, expected in ((429, 429), (502, 502), (503, 502), (504, 504)):
            stream = TrackingStream(forbid_read=True)
            async def upstream(request):
                return httpx.Response(status, stream=stream, headers={"X-Practice-Gateway": "B", "X-Practice-Attempts": "2"})
            client, calls, _ = await self.make_client(upstream=upstream)
            response = await self.post(client)
            self.assertEqual(response.status_code, expected)
            self.assertEqual(len(calls), 1)
            self.assertTrue(stream.closed)
            self.assertEqual(response.headers["x-practice-attempts"], "2")


if __name__ == "__main__":
    unittest.main()
