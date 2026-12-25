// Node smoke-test: DOM и сеть подменены, платных вызовов нет.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

class Element {
  constructor() {
    this.children = []; this.dataset = {}; this.handlers = {}; this.value = '';
  }
  addEventListener(name, handler) { this.handlers[name] = handler; }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children = items; }
  querySelector() { return null; }
  setAttribute(name, value) { this[name] = value; }
  showModal() { this.open = true; }
  close() { this.open = false; this.handlers.close?.(); }
  focus() {}
}

async function check() {
  const elements = new Map();
  const events = {};
  const document = {
    getElementById(id) {
      if (!elements.has(id)) elements.set(id, new Element()); return elements.get(id);
    },
    createElement() { return new Element(); },
    querySelectorAll() { return []; },
    addEventListener(name, handler) { events[name] = handler; },
  };
  const find = document.getElementById.bind(document);
  const state = { document, snapshot: null, setTimeout, clearTimeout, AbortController };
  state.getCurveAssistantContext = () => state.snapshot ? {
    snapshot_id: state.snapshot.id, trade_date: state.snapshot.trade_date,
    scenario_code: 'steepener', name: 'Steepener', scenario_options: [{code: 'steepener', name: 'Steepener'}],
  } : null;
  let sent;
  state.fetch = async (_, options) => {
    sent = JSON.parse(options.body);
    return {ok: true, json: async () => ({
      status: 'answered', answer: '<script>unsafe</script>', snapshot_id: 7,
      trade_date: '2026-08-31', evidence: [{scenario_code: 'steepener', tenor_years: '30',
        base_rate_pct: '16', scenario_rate_pct: '18', delta_pp: '2', shift_bp: '200'}],
    })};
  };
  vm.runInNewContext(fs.readFileSync('src/api/static/assistant.js', 'utf8'), state);
  assert.equal(find('assistant-send').disabled, true);
  state.snapshot = {id: 7, trade_date: '2026-08-31'};
  events['curve-context-changed']();
  assert.equal(find('assistant-send').disabled, false);
  assert.match(find('assistant-context').textContent, /31.08.2026/);
  {
    assert.equal(find('assistant-dialog').open, undefined);
    find('assistant-toggle').handlers.click();
    assert.equal(find('assistant-dialog').open, true);
    find('assistant-close').handlers.click();
    assert.equal(find('assistant-dialog').open, false);
    assert.equal(find('assistant-toggle')['aria-expanded'], 'false');
  }
  find('assistant-question').value = 'Как изменилась кривая?';
  await find('assistant-form').handlers.submit({preventDefault() {}});
  assert.deepEqual(sent, {question: 'Как изменилась кривая?', snapshot_id: 7, scenario_code: 'steepener'});
  const reply = find('assistant-messages').children[1];
  assert.equal(reply.children[1].textContent, '<script>unsafe</script>'); // Только текст, без HTML.
  assert.match(reply.children[3].textContent, /30 лет/);
  assert.equal(find('assistant-send').disabled, false);
  state.fetch = async () => ({ok: false, json: async () => ({detail: 'Помощник не настроен'})});
  find('assistant-question').value = 'Какая ставка?';
  await find('assistant-form').handlers.submit({preventDefault() {}});
  const last = find('assistant-messages').children.at(-1);
  assert.equal(last.children[1].textContent, 'Помощник не настроен');
  assert.equal(find('assistant-send').disabled, false);
  find('assistant-clear').handlers.click();
  assert.equal(find('assistant-messages').children.length, 0);
  {
    state.snapshot = null;
    events['curve-context-changed']();
    assert.equal(find('assistant-send').disabled, true);
  }
  console.log('Assistant UI smoke OK: context, request, evidence, safe text, errors, clear');
}
check().catch(error => { console.error(error); process.exitCode = 1; });
