(() => {
  const find = (id) => document.getElementById(id);
  const form = find("assistant-form");
  const question = find("assistant-question");
  const messages = find("assistant-messages");
  const send = find("assistant-send");
  let busy = false;
  const number = (value) => Number(value).toLocaleString("ru-RU", { maximumFractionDigits: 4 });
  const date = (value) => value.split("-").reverse().join(".");

  function currentContext() {
    if (typeof globalThis.getCurveAssistantContext === "function") {
      return globalThis.getCurveAssistantContext();
    }
    return null;
  }

  function refresh() {
    const context = currentContext();
    const scenarioSelect = find("assistant-scenario");
    if (scenarioSelect) {
      scenarioSelect.replaceChildren(...(context?.scenario_options || []).map((item) => {
        const option = document.createElement("option");
        option.value = item.code;
        option.textContent = item.name;
        return option;
      }));
      if (context) scenarioSelect.value = context.scenario_code;
      scenarioSelect.disabled = busy || !context;
    }
    find("assistant-context").textContent = context
      ? `Снимок #${context.snapshot_id} · ${date(context.trade_date)} · ${context.name}`
      : "Откройте готовый снимок из БД. Во время загрузки помощник недоступен.";
    send.disabled = busy || !context;
    find("assistant-clear").disabled = busy;
    question.disabled = busy;
    document.querySelectorAll("[data-curve-question]").forEach((button) => {
      button.disabled = busy || !context;
    });
  }

  function message(label, text, className = "") {
    messages.querySelector(".assistant-welcome")?.remove();
    const item = document.createElement("article");
    item.className = `assistant-message ${className}`;
    const title = document.createElement("strong");
    title.textContent = label;
    const body = document.createElement("p");
    body.textContent = text;
    item.append(title, body);
    messages.append(item);
    while (messages.children.length > 40) messages.firstElementChild.remove();
    messages.scrollTop = messages.scrollHeight;
    return item;
  }

  function renderAnswer(body) {
    const label = body.status === "out_of_scope" ? "Вне модуля кривых"
      : body.status === "insufficient_data" ? "Недостаточно данных" : "Помощник";
    const item = message(label, body.answer);
    const source = document.createElement("small");
    source.textContent = `Снимок #${body.snapshot_id}${body.trade_date ? ` · ${date(body.trade_date)}` : ""}`;
    item.append(source);
    for (const point of body.evidence || []) {
      const card = document.createElement("p");
      card.className = "assistant-evidence";
      card.textContent = `${point.scenario_code} · ${number(point.tenor_years)} лет\n`
        + `База: ${number(point.base_rate_pct)}% → сценарий: ${number(point.scenario_rate_pct)}%\n`
        + `Изменение: ${number(point.delta_pp)} п.п. · сдвиг: ${number(point.shift_bp)} б.п.`;
      item.append(card);
    }
    messages.scrollTop = messages.scrollHeight;
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const context = currentContext();
    const text = question.value.trim();
    if (busy || !context || text.length < 3) return;
    message(`Вы · ${context.name} · ${date(context.trade_date)}`, text, "assistant-user");
    busy = true;
    refresh();
    find("assistant-state").textContent = "Читаю выбранные кривые…";
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 40000);
    try {
      const response = await fetch("/api/v1/assistant/ask", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: text, snapshot_id: context.snapshot_id, scenario_code: context.scenario_code }),
        signal: controller.signal,
      });
      const body = await response.json();
      if (!response.ok) {
        const detail = typeof body.detail === "string" ? body.detail : "Проверьте вопрос и выбранный снимок.";
        throw new Error(detail);
      }
      renderAnswer(body);
      question.value = "";
    } catch (error) {
      message("Не удалось получить ответ", error.name === "AbortError"
        ? "Ожидание истекло. Запрос не повторяется автоматически. Попробуйте позже."
        : error.message, "assistant-error");
    } finally {
      clearTimeout(timer);
      busy = false;
      find("assistant-state").textContent = "";
      refresh();
      question.focus();
    }
  });
  find("assistant-clear").addEventListener("click", () => {
    messages.replaceChildren();
    question.value = "";
  });
  document.querySelectorAll("[data-curve-question]").forEach((button) => {
    button.addEventListener("click", () => { question.value = button.dataset.curveQuestion; question.focus(); });
  });
  document.addEventListener("curve-context-changed", refresh);
  find("assistant-scenario")?.addEventListener("change", refresh);
  const dialog = find("assistant-dialog");
  const toggle = find("assistant-toggle");
  if (dialog && toggle) {
    toggle.setAttribute("aria-expanded", "false");
    toggle.addEventListener("click", () => {
      if (!dialog.open) dialog.showModal();
      toggle.setAttribute("aria-expanded", "true");
      refresh();
      if (!question.disabled) question.focus();
    });
    find("assistant-close").addEventListener("click", () => dialog.close());
    dialog.addEventListener("close", () => {
      toggle.setAttribute("aria-expanded", "false");
      toggle.focus();
    });
  }
  refresh();
})();
