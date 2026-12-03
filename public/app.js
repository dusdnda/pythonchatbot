"use strict";

// 비밀 토큰과 프롬프트는 서버에서만 읽습니다.
(() => {
  const MAX_MESSAGES = 20;
  const REQUEST_TIMEOUT_MS = 60000;
  const elements = Object.fromEntries([
    "new-chat", "transcript", "conversation-area",
    "chat-form", "message-input", "send-button", "send-label", "send-icon", "chat-error"
  ].map((id) => [id, document.getElementById(id)]));

  let history = [];
  let sending = false;
  let composing = false;
  let lastCompositionEnd = -Infinity;

  function showError(id, message) {
    elements[id].textContent = message;
    elements[id].hidden = !message;
  }

  function updateComposer() {
    elements["send-button"].disabled = sending || !elements["message-input"].value.trim();
    elements["message-input"].disabled = sending;
    elements["new-chat"].disabled = sending;
    elements["send-label"].textContent = sending ? "응답 중" : "전송";
    elements["send-icon"].textContent = sending ? "···" : "↑";
    elements["chat-form"].setAttribute("aria-busy", String(sending));
  }

  function resizeInput() {
    const input = elements["message-input"];
    input.style.height = "auto";
    input.style.height = `${Math.min(input.scrollHeight, 200)}px`;
  }

  function makeMessage(message) {
    const row = document.createElement("article");
    row.className = `message message-${message.role}`;
    const label = document.createElement("div");
    label.className = "message-label";
    label.textContent = message.role === "user" ? "나" : "AI";
    const body = document.createElement("div");
    body.className = "message-body";
    // 사용자 입력과 모델 답변 모두 HTML로 해석하지 않고 텍스트로만 표시합니다.
    body.textContent = message.content;
    row.append(label, body);
    return row;
  }

  function renderConversation(messages = history, pending = false) {
    const rows = messages.map(makeMessage);
    if (pending) {
      const row = makeMessage({ role: "assistant", content: "응답 중…" });
      row.classList.add("message-pending");
      rows.push(row);
    }
    elements.transcript.replaceChildren(...rows);
    elements["conversation-area"].scrollTop = elements["conversation-area"].scrollHeight;
  }

  function errorMessage(response, data) {
    if (response.status === 429) return "요청이 많거나 이용 한도에 도달했습니다. 잠시 후 다시 시도하세요.";
    if (response.status === 413) return "내용이 너무 깁니다. 질문을 줄이거나 새 대화를 시작하세요.";
    if (response.status >= 500) return "응답을 받지 못했습니다. 잠시 후 다시 시도하세요.";
    const detail = typeof data?.error === "string" ? data.error : data?.error?.message;
    return typeof detail === "string" && detail.trim()
      ? detail.slice(0, 300)
      : "전송하지 못했습니다. 다시 시도하세요.";
  }

  elements["message-input"].addEventListener("input", () => {
    updateComposer();
    resizeInput();
  });
  elements["message-input"].addEventListener("compositionstart", () => { composing = true; });
  elements["message-input"].addEventListener("compositionend", () => {
    composing = false;
    lastCompositionEnd = performance.now();
    updateComposer();
  });
  elements["message-input"].addEventListener("keydown", (event) => {
    if (event.key !== "Enter" || event.shiftKey) return;
    if (event.isComposing || composing || event.keyCode === 229 || performance.now() - lastCompositionEnd < 50) return;
    event.preventDefault();
    if (!sending && elements["message-input"].value.trim()) elements["chat-form"].requestSubmit();
  });

  elements["new-chat"].addEventListener("click", () => {
    if (sending) return;
    history = [];
    elements["message-input"].value = "";
    showError("chat-error", "");
    renderConversation();
    updateComposer();
    resizeInput();
    elements["message-input"].focus();
  });

  elements["chat-form"].addEventListener("submit", async (event) => {
    event.preventDefault();
    if (sending) return;
    const draft = elements["message-input"].value;
    const content = draft.trim();
    if (!content) return;
    // 지난 질문·답변을 쌍으로 남겨 최신 질문이 잘리거나 답변만 남지 않게 합니다.
    // 요청은 최대 19개이며, 답변까지 받은 뒤 최대 20개가 됩니다.
    const outgoing = [...history.slice(-(MAX_MESSAGES - 2)), { role: "user", content }];
    sending = true;
    showError("chat-error", "");
    elements["message-input"].value = "";
    updateComposer();
    resizeInput();
    renderConversation(outgoing, true);

    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
    try {
      const response = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ messages: outgoing }),
        signal: controller.signal,
        cache: "no-store",
        credentials: "same-origin"
      });
      let data;
      try { data = await response.json(); } catch { data = null; }
      if (!response.ok) throw new Error(errorMessage(response, data));
      if (typeof data?.reply !== "string" || !data.reply.trim()) {
        throw new Error("응답을 받지 못했습니다. 다시 전송하세요.");
      }
      // 성공한 질문과 답변만 다음 요청의 대화 이력에 추가합니다.
      history = [...outgoing, { role: "assistant", content: data.reply }];
      renderConversation();
    } catch (error) {
      elements["message-input"].value = draft;
      renderConversation();
      const message = error.name === "AbortError"
        ? "응답 시간이 초과되었습니다."
        : error instanceof TypeError
          ? "서버에 연결할 수 없습니다."
          : error.message || "오류가 발생했습니다. 다시 시도하세요.";
      showError("chat-error", message);
    } finally {
      clearTimeout(timeout);
      sending = false;
      updateComposer();
      resizeInput();
      elements["message-input"].focus();
    }
  });

  updateComposer();
  resizeInput();
})();
