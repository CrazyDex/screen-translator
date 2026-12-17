// Фоновая часть расширения: связь с программой «Экранный переводчик» на этом компьютере.
// Страница сама к программе обратиться не может (браузер не пускает сайты на 127.0.0.1),
// поэтому абзацы идут через этот скрипт.

const PORTS = [47615, 47616, 47617];
let base = null;          // http://127.0.0.1:порт — где нашлась программа
let lastStatus = null;

async function fetchJson(url, opts = {}, timeoutMs = 4000) {
  const ctl = new AbortController();
  const t = setTimeout(() => ctl.abort(), timeoutMs);
  try {
    const r = await fetch(url, {...opts, signal: ctl.signal, cache: "no-store"});
    if (!r.ok) throw new Error("HTTP " + r.status);
    return await r.json();
  } finally {
    clearTimeout(t);
  }
}

async function findApp() {
  const order = base ? [base, ...PORTS.map(p => `http://127.0.0.1:${p}`).filter(b => b !== base)]
                     : PORTS.map(p => `http://127.0.0.1:${p}`);
  for (const b of order) {
    try {
      const st = await fetchJson(b + "/v1/status", {}, 1500);
      if (st && st.app === "ScreenTranslator") {
        base = b;
        lastStatus = st;
        return st;
      }
    } catch (e) { /* следующий порт */ }
  }
  base = null;
  lastStatus = null;
  return null;
}

async function status() {
  const st = await findApp();
  return st ? {ok: true, ...st} : {ok: false, reason: "no_app"};
}

async function translate(items, quality) {
  if (!base && !(await findApp())) return {ok: false, reason: "no_app"};
  // ИИ на процессоре думает над абзацем до 20 секунд, а запросы стоят в очереди.
  const timeout = quality === "ai" ? 300000 : 90000;
  const body = JSON.stringify({items, quality});
  for (let attempt = 0; attempt < 2; attempt++) {
    try {
      const res = await fetchJson(base + "/v1/translate",
        {method: "POST", headers: {"Content-Type": "application/json"}, body}, timeout);
      return {ok: true, items: res.items};
    } catch (e) {
      // Программу перезапустили (другой порт) или она закрылась.
      if (attempt === 0 && await findApp()) continue;
      return {ok: false, reason: base ? "error" : "no_app", message: String(e)};
    }
  }
  return {ok: false, reason: "error"};
}

chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  if (msg.type === "status") {
    status().then(reply);
    return true;
  }
  if (msg.type === "translate") {
    translate(msg.items, msg.quality).then(reply);
    return true;
  }
  if (msg.type === "badge" && sender.tab) {
    const tabId = sender.tab.id;
    chrome.action.setBadgeBackgroundColor({tabId, color: msg.busy ? "#8a8a8a" : "#2e7d32"});
    chrome.action.setBadgeText({tabId, text: msg.on ? "RU" : ""});
    chrome.action.setTitle({tabId, title: msg.on ? "Страница переведена. Нажмите, чтобы вернуть оригинал или настроить"
                                                : "Перевести страницу на русский"});
    return false;
  }
  return false;
});

async function toggleTab(tab) {
  if (!tab || tab.id === undefined) return;
  try {
    await chrome.tabs.sendMessage(tab.id, {type: "toggle"});
  } catch (e) { /* служебная страница браузера: туда расширениям нельзя */ }
}

chrome.commands.onCommand.addListener((cmd, tab) => {
  if (cmd === "toggle-page") toggleTab(tab);
});

chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.removeAll(() => {
    chrome.contextMenus.create({id: "toggle", title: "Перевести страницу / вернуть оригинал",
                                contexts: ["page", "selection", "link"]});
  });
});

chrome.contextMenus.onClicked.addListener((info, tab) => {
  if (info.menuItemId === "toggle") toggleTab(tab);
});
