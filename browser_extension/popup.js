// Окно расширения: состояние программы, кнопка «Перевести», настройки сайта.
const DEFAULTS = {auto: true, hover: true, ai: true, sites: {}};
const $ = (id) => document.getElementById(id);
let tab = null, cfg = null, state = null;

const tabMsg = (msg) => new Promise(res => {
  chrome.tabs.sendMessage(tab.id, msg, r => res(chrome.runtime.lastError ? null : r));
});

function setStatus(text, bad) {
  $("status").textContent = text;
  $("status").className = "status" + (bad ? " bad" : "");
}

function render() {
  $("toggle").textContent = state && state.active ? "Показать оригинал" : "Перевести страницу";
  const host = state ? state.host : "";
  $("host").textContent = host || "этот сайт";
  const rule = (cfg.sites || {})[host];
  $("always").checked = rule === "always";
  $("never").checked = rule === "never";
  $("always").disabled = $("never").disabled = !host;
  $("auto").checked = !!cfg.auto;
  $("hover").checked = !!cfg.hover;
  $("ai").checked = !!cfg.ai;
}

async function save(patch) {
  cfg = {...cfg, ...patch};
  await chrome.storage.sync.set(patch);
  render();
}

async function setRule(rule) {
  const sites = {...(cfg.sites || {})};
  if (rule) sites[state.host] = rule; else delete sites[state.host];
  await save({sites});
}

(async () => {
  cfg = await chrome.storage.sync.get(DEFAULTS);
  [tab] = await chrome.tabs.query({active: true, currentWindow: true});
  state = tab ? await tabMsg({type: "state"}) : null;
  render();
  const st = await chrome.runtime.sendMessage({type: "status"});
  if (!st || !st.ok) {
    setStatus("Программа «Экранный переводчик» не запущена. Запустите её: переводит она, без интернета.", true);
  } else if (st.sites_mode === "screen") {
    setStatus("В программе выбран перевод сайтов «с экрана». Выберите в её настройках «Сайты: через расширение».", true);
  } else {
    const ai = st.ai ? `ИИ включён (${st.ai_device || "готов"})` : (st.ai_loading ? "ИИ загружается…" : "ИИ выключен: другие языки, кроме английского, не переведутся");
    setStatus(`Программа на связи, версия ${st.version}. ${ai}.`);
    $("aiNote").textContent = st.ai ? "ИИ в программе включён" : "Сейчас ИИ в программе выключен";
  }
  if (!state) {
    setStatus("На этой странице браузер не разрешает расширениям менять текст (служебная страница или магазин расширений). " +
              "Если страницу открыли до установки расширения, обновите её (F5).", true);
  }
  $("toggle").disabled = !state || !st || !st.ok || st.sites_mode === "screen";
})();

$("toggle").onclick = async () => {
  $("toggle").disabled = true;
  const r = await tabMsg({type: "toggle"});
  if (r) state.active = r.active;
  render();
  $("toggle").disabled = false;
  if (state.active) window.close();
};
$("always").onchange = async (e) => {
  await setRule(e.target.checked ? "always" : null);
  if (e.target.checked && state && !state.active) { const r = await tabMsg({type: "start"}); if (r) state.active = r.active; render(); }
};
$("never").onchange = async (e) => {
  await setRule(e.target.checked ? "never" : null);
  if (e.target.checked && state && state.active) { const r = await tabMsg({type: "stop"}); if (r) state.active = r.active; render(); }
};
$("auto").onchange = (e) => save({auto: e.target.checked});
$("hover").onchange = (e) => save({hover: e.target.checked});
$("ai").onchange = (e) => save({ai: e.target.checked});
