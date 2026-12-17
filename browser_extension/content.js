// Перевод страницы прямо в её тексте, как встроенный переводчик Chrome.
//
// Страница делится на абзацы: подряд идущий текст и вложенные в него ссылки, выделения и т. п. Абзац уходит
// в программу целиком, вложенные элементы — метками: «Alaska is a <a1>U.S. state</a1>…». Перевод приходит
// с теми же метками, и мы меняем только текст: сами элементы (ссылки, жирный шрифт, сноски) остаются те же,
// со своими обработчиками и стилями. Поэтому ссылки работают, а вёрстка не ломается.
// Сначала переводится то, что видно на экране, остальное — по мере прокрутки. Текст, который сайт
// добавляет позже (комментарии, бесконечная лента), тоже переводится.
(() => {
  if (window.__stTranslator) return;
  window.__stTranslator = true;

  const DEFAULTS = {auto: true, hover: true, ai: true, sites: {}};
  const UI_ID = "st-translator-ui";
  const TAG_RE = /<(\/?)([ax])(\d{1,4})(\/?)>/g;
  const LETTER_RE = /\p{L}/gu;
  const CYR_RE = /[\u0400-\u04FF]/g;
  const LATIN_RE = /[A-Za-z]/g;
  // Кириллица, но не русский: такие тексты тоже переводим.
  const CYR_FOREIGN = new Set(["uk", "be", "bg", "sr", "mk", "kk", "ky", "tg", "mn"]);

  // Не трогаем и не заходим внутрь.
  const HIDDEN = new Set(["script", "style", "noscript", "template", "link", "meta", "head", "title"]);
  // Внутри абзаца остаются как есть, на своём месте (метка <xN/>).
  const ATOMIC = new Set(["img", "br", "wbr", "code", "kbd", "samp", "var", "tt", "svg", "math", "input",
    "select", "textarea", "canvas", "video", "audio", "iframe", "object", "embed", "picture", "pre"]);
  const INLINE = new Set(["a", "abbr", "b", "bdi", "bdo", "cite", "data", "dfn", "em", "font", "i", "mark", "q",
    "s", "small", "span", "strong", "sub", "sup", "time", "u", "big", "label", "ins", "del", "nobr", "strike",
    "acronym"]);
  // Сноски Википедии [1], координаты, произношение — не переводим.
  const ATOMIC_SELECTOR = "sup.reference, .mw-ref, .geo, .geo-dms, .geo-dec, .IPA, .mwe-math-element, " +
    ".notranslate, [translate='no'], [contenteditable='true'], .katex, .MathJax, " +
    "[title='English pronunciation respelling']";

  let cfg = {...DEFAULTS};
  let appStatus = null;
  let active = false;
  let pageLang = "";
  let segs = new Set();
  let segId = 0;
  const containerSegs = new WeakMap();  // элемент → абзацы в нём (для очереди и подсказки с оригиналом)
  const ownedText = new WeakMap();      // наш текстовый узел → абзац
  const visible = new WeakSet();        // элементы, которые сейчас на экране (с запасом)
  let io = null, mo = null;
  const fastQ = new Set(), aiQ = new Set();
  let fastBusy = 0, aiBusy = false;
  let needAiShown = false;
  let stats = {done: 0, ai: 0};

  // ------------------------------------------------------------------ настройки
  const loadCfg = () => new Promise(res => chrome.storage.sync.get(DEFAULTS, v => res({...DEFAULTS, ...v})));
  const send = (msg) => new Promise(res => {
    try {
      chrome.runtime.sendMessage(msg, r => {
        if (chrome.runtime.lastError) res({ok: false, reason: "ext"});
        else res(r || {ok: false});
      });
    } catch (e) {
      res({ok: false, reason: "ext"});  // расширение обновили: старый скрипт на странице больше не на связи
    }
  });
  const detect = (text) => new Promise(res => {
    try {
      chrome.i18n.detectLanguage(text, r => res(chrome.runtime.lastError ? null : r));
    } catch (e) {
      res(null);
    }
  });
  const normLang = (c) => {
    c = (c || "").toLowerCase().replace("_", "-").split("-")[0];
    return c === "und" ? "" : c;
  };
  const count = (s, re) => (s.match(re) || []).length;
  const stripTags = (s) => s.replace(TAG_RE, "");

  // ------------------------------------------------------------------ разбор страницы на абзацы
  const isUi = (el) => el.id === UI_ID;

  function display(el) {
    try {
      return getComputedStyle(el).display;
    } catch (e) {
      return "block";
    }
  }

  function hasBlockChild(el) {
    for (const c of el.children) {
      const d = display(c);
      if (d === "block" || d === "flex" || d === "grid" || d === "table" || d === "list-item") return true;
    }
    return false;
  }

  // block — граница абзаца (заходим внутрь), inline — часть абзаца, atomic — часть абзаца без перевода,
  // skip — пропустить целиком.
  function kind(el, parentLang) {
    const tag = el.localName;
    if (HIDDEN.has(tag) || isUi(el)) return "skip";
    if (el.translate === false || el.isContentEditable) return el.closest && display(el).startsWith("inline") ? "atomic" : "skip";
    const d = display(el);
    if (d === "none") return "block";  // скрытое меню: абзацы внутри переведутся, когда появятся на экране
    const inline = d === "inline" || d === "inline-block" || (d === "contents" && INLINE.has(tag));
    if (ATOMIC.has(tag)) return inline ? "atomic" : "skip";
    if (el.matches(ATOMIC_SELECTOR)) return inline ? "atomic" : "skip";
    // Имя на другом языке внутри абзаца (Википедия: <i lang="ale">Alaxsxaq</i>) не переводим.
    const lang = normLang(el.getAttribute("lang"));
    if (inline && lang && parentLang && lang !== parentLang) return "atomic";
    if (inline && !hasBlockChild(el)) return "inline";
    // Значок или кнопка в строке (проигрыватель произношения, бейдж): внутри блоки, но текста почти нет —
    // абзац вокруг не режем.
    if (inline && count(el.textContent, LETTER_RE) < 3) return "atomic";
    return "block";
  }

  function scan(root) {
    const found = [];
    const rootLang = normLang((root.closest && root.closest("[lang]") || document.documentElement).getAttribute("lang"));
    walk(root, rootLang, found);
    return found;
  }

  function walk(el, lang, found) {
    const own = normLang(el.getAttribute && el.getAttribute("lang"));
    if (own) lang = own;
    let run = [];
    const flush = () => {
      if (run.length) makeSeg(el, run, lang, found);
      run = [];
    };
    for (const n of Array.from(el.childNodes)) {
      if (n.nodeType === 3) {
        run.push(n);
      } else if (n.nodeType === 1) {
        const k = kind(n, lang);
        if (k === "inline" || k === "atomic") run.push(n);
        else if (k === "block") {
          flush();
          walk(n, lang, found);
        } else flush();
      }
    }
    flush();
    // Тень (веб-компоненты): заходим и туда.
    if (el.shadowRoot && !isUi(el)) walk(el.shadowRoot, lang, found);
  }

  function makeSeg(parent, run, lang, found) {
    // Пробелы по краям не в счёт.
    let a = 0, b = run.length;
    while (a < b && run[a].nodeType === 3 && !run[a].data.trim()) a++;
    while (b > a && run[b - 1].nodeType === 3 && !run[b - 1].data.trim()) b--;
    run = run.slice(a, b);
    if (!run.length) return;
    // Абзац — одна ссылка или один <span> целиком: переводим то, что внутри (так метка не нужна).
    if (run.length === 1 && run[0].nodeType === 1) {
      if (kind(run[0], lang) === "inline") walk(run[0], lang, found);
      return;
    }
    // Уже переведён нами и не менялся — пропускаем.
    if (run.some(n => n.nodeType === 3 && ownedText.has(n) && segs.has(ownedText.get(n)))) return;
    const textAll = run.map(n => n.textContent).join("");
    if (count(textAll, LETTER_RE) < 2) return;
    const pre = /^pre/.test(getComputedStyle(parent instanceof Element ? parent : parent.host).whiteSpace || "");
    const seg = {id: ++segId, parent, nodes: run, lang: "", hint: lang, map: {}, kids: {}, inner: {}, extra: {}, k: 0,
                 texts: [], pre, state: "new", undo: null, src: ""};
    const out = [];
    serialize(run, seg, out, lang);
    seg.src = out.join("").replace(/[ \t\r\f\v\u00a0]+/g, " ").trim();
    if (!seg.pre) seg.src = seg.src.replace(/\s+/g, " ");
    seg.lead = /^\s/.test(run[0].nodeType === 3 ? run[0].data : "") ? " " : "";
    const last = run[run.length - 1];
    seg.trail = /\s$/.test(last.nodeType === 3 ? last.data : "") ? " " : "";
    if (count(stripTags(seg.src), LETTER_RE) < 2) return;
    found.push(seg);
  }

  function serialize(nodes, seg, out, lang) {
    let prevAtom = 0;  // номер метки предыдущего узла, если это была вставка без перевода
    for (const n of nodes) {
      if (n.nodeType === 3) {
        out.push(n.data.replace(/</g, "‹").replace(/>/g, "›"));
        prevAtom = 0;
        continue;
      }
      if (n.nodeType !== 1) continue;
      const kd = kind(n, lang);
      if (kd !== "inline" || count(n.textContent, LETTER_RE) === 0) {
        // Сноски подряд [5][6][7] — одна метка: переводчику проще.
        if (prevAtom) { seg.extra[prevAtom].push(n); continue; }
        const k = ++seg.k;
        seg.map[k] = n;
        seg.extra[k] = [];
        out.push(`<x${k}/>`);
        prevAtom = k;
        continue;
      }
      prevAtom = 0;
      const k = ++seg.k;
      seg.map[k] = n;
      // Обёртки в одну строку (<a><span>текст</span></a>) — одна метка, текст меняем в самой внутренней.
      let inner = n;
      for (;;) {
        const kids = Array.from(inner.childNodes).filter(c => !(c.nodeType === 3 && !c.data.trim()));
        if (kids.length === 1 && kids[0].nodeType === 1 && kind(kids[0], lang) === "inline") inner = kids[0];
        else break;
      }
      seg.inner[k] = inner;
      seg.kids[k] = Array.from(inner.childNodes);
      const sub = [];
      serialize(seg.kids[k], seg, sub, normLang(n.getAttribute("lang")) || lang);
      if (count(stripTags(sub.join("")), LETTER_RE) === 0) {
        // Внутри только то, что не переводится (значок, произношение): весь элемент — вставка.
        for (const kk of Object.keys(seg.map)) if (+kk > k) { delete seg.map[kk]; delete seg.extra[kk]; delete seg.kids[kk]; delete seg.inner[kk]; }
        delete seg.kids[k];
        delete seg.inner[k];
        seg.extra[k] = [];
        out.push(`<x${k}/>`);
        prevAtom = k;
        continue;
      }
      out.push(`<a${k}>`, ...sub, `</a${k}>`);
    }
  }

  // ------------------------------------------------------------------ перевод → страница
  function parse(s) {
    const root = {children: []};
    const stack = [root];
    let last = 0;
    TAG_RE.lastIndex = 0;
    let m;
    while ((m = TAG_RE.exec(s))) {
      if (m.index > last) stack[stack.length - 1].children.push(s.slice(last, m.index));
      const [, close, kd, num, self] = m;
      if (kd === "x") stack[stack.length - 1].children.push({k: +num, atom: true});
      else if (close) {
        if (stack.length < 2 || stack[stack.length - 1].k !== +num) return null;
        stack.pop();
      } else {
        const node = {k: +num, children: []};
        stack[stack.length - 1].children.push(node);
        stack.push(node);
      }
      last = TAG_RE.lastIndex;
    }
    if (last < s.length) stack[stack.length - 1].children.push(s.slice(last));
    return stack.length === 1 ? root : null;
  }

  function apply(seg, translated) {
    const tree = parse(translated);
    if (!tree) return false;
    // Все метки оригинала должны найтись в переводе (сервер это проверяет, но мало ли).
    const seen = new Set();
    (function collect(t) {
      for (const c of t.children) if (typeof c !== "string") { seen.add(c.k); if (!c.atom) collect(c); }
    })(tree);
    for (const k of Object.keys(seg.map)) if (!seen.has(+k)) return false;
    if (seg.undo) undoSeg(seg);
    const log = {texts: [], created: [], orders: []};
    const items = tree.children.slice();
    if (seg.lead) items.unshift(seg.lead);
    if (seg.trail) items.push(seg.trail);
    applyLevel(seg, seg.parent, seg.nodes, items, log);
    seg.undo = log;
    seg.applied = translated;
    return true;
  }

  function applyLevel(seg, parent, origNodes, items, log) {
    // Подряд идущие куски текста — один кусок.
    const merged = [];
    for (const it of items) {
      if (typeof it === "string" && typeof merged[merged.length - 1] === "string") merged[merged.length - 1] += it;
      else merged.push(it);
    }
    const pool = origNodes.filter(n => n.nodeType === 3);
    const desired = [];
    for (const it of merged) {
      if (typeof it === "string") {
        let text = (seg.pre ? it : it.replace(/\s+/g, " ")).replace(/[‹›]/g, m => m === "‹" ? "<" : ">");
        let node = pool.shift();
        if (node) {
          log.texts.push([node, node.data]);
          node.data = text;
        } else {
          node = document.createTextNode(text);
          log.created.push(node);
        }
        ownedText.set(node, seg);
        desired.push(node);
      } else {
        const el = seg.map[it.k];
        desired.push(el, ...(seg.extra[it.k] || []));
        if (!it.atom) applyLevel(seg, seg.inner[it.k] || el, seg.kids[it.k] || [], it.children, log);
      }
    }
    for (const node of pool) {  // лишний текст оригинала (перевод короче по кускам) — пустой
      log.texts.push([node, node.data]);
      node.data = "";
      ownedText.set(node, seg);
    }
    // Порядок: в русском слова (и ссылки) могут стоять иначе, чем в английском.
    const anchor = origNodes.find(n => n.parentNode === parent) || null;
    let prev = null, moved = false;
    for (const node of desired) {
      const inPlace = node.parentNode === parent && (prev === null
        ? true : (prev.compareDocumentPosition(node) & Node.DOCUMENT_POSITION_FOLLOWING));
      if (!inPlace || (node.parentNode !== parent)) {
        if (!moved) {
          log.orders.push([parent, Array.from(parent.childNodes)]);
          moved = true;
        }
        const ref = prev ? prev.nextSibling : (anchor && anchor.parentNode === parent ? anchor : parent.firstChild);
        parent.insertBefore(node, ref);
      }
      prev = node;
    }
  }

  function undoSeg(seg) {
    const log = seg.undo;
    if (!log) return;
    for (const [node, data] of log.texts) node.data = data;
    for (const node of log.created) node.remove();
    for (const [parent, order] of log.orders.reverse()) {
      let prev = null;
      for (const node of order) {
        if (node.parentNode !== parent) continue;  // сайт убрал или перенёс узел — не возвращаем
        const ref = prev ? prev.nextSibling : parent.firstChild;
        if (node !== ref) parent.insertBefore(node, ref);
        prev = node;
      }
    }
    seg.undo = null;
    seg.applied = null;
  }

  // ------------------------------------------------------------------ язык абзаца
  // Языки не на латинице: короткий латинский текст на такой странице — не её язык.
  const NON_LATIN = new Set(["ru", "uk", "be", "bg", "sr", "mk", "kk", "ky", "tg", "mn", "zh", "ja", "ko", "ar",
    "he", "fa", "ur", "hi", "bn", "th", "el", "ka", "hy", "am", "ta", "te", "ml", "kn", "gu", "pa", "mr", "ne", "si",
    "km", "lo", "my"]);

  async function segLang(seg) {
    const text = stripTags(seg.src);
    const letters = count(text, LETTER_RE);
    const cyr = count(text, CYR_RE);
    const latin = count(text, LATIN_RE) > 0.8 * letters;
    const r = await detect(text);
    const top = r && r.languages && r.languages[0];
    const det = top ? normLang(top.language) : "";
    const sure = !!(r && r.isReliable && top);
    if (cyr > 0.6 * letters) return sure && CYR_FOREIGN.has(det) ? det : "ru";
    // Определитель языка надёжен только на фразах: «Demographics» он считает боснийским. Короткий текст
    // на странице того же алфавита — язык страницы (или языка, указанного у элемента).
    const short = text.length < 60 || text.split(/\s+/).length < 8;
    if (sure && !short) return det;
    const ctx = normLang(seg.hint) || pageLang;
    if (ctx && ctx !== "ru" && latin === !NON_LATIN.has(ctx)) return ctx;
    if (sure && top.percentage >= 90 && text.length >= 20) return det;
    // Не знаем: ИИ определит язык сам, а без ИИ латиницу считаем английским.
    if (latin) return appStatus && appStatus.ai ? "" : "en";
    return sure ? det : "";
  }

  // ------------------------------------------------------------------ очередь перевода
  function addSegs(list) {
    for (const seg of list) {
      segs.add(seg);
      const c = seg.parent instanceof Element ? seg.parent : seg.parent.host;
      seg.box = c;
      let arr = containerSegs.get(c);
      if (!arr) containerSegs.set(c, arr = []);
      arr.push(seg);
      if (io) io.observe(c);
      if (visible.has(c)) enqueue(seg);
    }
  }

  async function enqueue(seg) {
    if (seg.state !== "new") return;
    seg.state = "lang";
    seg.lang = await segLang(seg);
    if (!active || !segs.has(seg)) return;
    if (seg.lang === "ru") {
      seg.state = "skip";
      return;
    }
    if (seg.lang === "en" || (seg.lang === "" && !(appStatus && appStatus.ai))) {
      seg.state = "queued";
      fastQ.add(seg);
    } else if (appStatus && appStatus.ai) {
      seg.state = "queued";
      aiQ.add(seg);
    } else {
      seg.state = "need_ai";
      showNeedAi(seg);
      return;
    }
    schedulePump();
  }

  let pumpTimer = 0;
  function schedulePump() {
    if (!pumpTimer) pumpTimer = setTimeout(() => { pumpTimer = 0; pump(); }, 30);
  }

  function inView(seg) {
    return visible.has(seg.box) && seg.box.isConnected;
  }

  // Насколько абзац далеко от экрана (0 — на экране): сначала переводим то, что человек видит.
  function distance(seg) {
    const r = seg.box.getBoundingClientRect();
    if (!r.width && !r.height) return 1e9;
    return Math.max(0, r.top - innerHeight, -r.bottom);
  }

  function takeBatch(q, maxN, maxChars, onlyVisible, refine) {
    const batch = [];
    let chars = 0;
    const cands = [];
    for (const seg of q) {
      if (!segs.has(seg)) { q.delete(seg); continue; }
      if (onlyVisible && !inView(seg)) continue;
      if (refine !== undefined && (seg.state === "refine") !== refine) continue;
      cands.push([distance(seg), seg.src.length, seg]);
    }
    // Сначала то, что на экране; из него — сначала короткое (меню, заголовки: это быстро), потом абзацы.
    cands.sort((x, y) => x[0] - y[0] || x[1] - y[1]);
    for (const [dist, , seg] of cands) {
      if (onlyVisible && dist > 0) break;  // ИИ — только то, что прямо на экране
      if (batch.length && (batch.length >= maxN || chars + seg.src.length > maxChars)) break;
      batch.push(seg);
      chars += seg.src.length;
    }
    for (const s of batch) q.delete(s);
    return batch;
  }

  function pump() {
    if (!active) return;
    while (fastBusy < 1 && fastQ.size) {
      // Небольшими пачками: первые абзацы появляются через секунду, а не когда переведётся весь экран.
      const batch = takeBatch(fastQ, 8, 2000, false);
      if (!batch.length) break;
      fastBusy++;
      request(batch, "fast").finally(() => { fastBusy--; pump(); });
    }
    if (!aiBusy && aiQ.size && appStatus && appStatus.ai) {
      // ИИ медленный: переводим только то, что на экране, по одному-два абзаца.
      // Сначала то, что без ИИ вообще не переведено (другие языки), потом уточнение английского.
      let batch = takeBatch(aiQ, 2, 1500, true, false);
      if (!batch.length) batch = takeBatch(aiQ, 2, 1500, true, true);
      if (batch.length) {
        aiBusy = true;
        request(batch, "ai").finally(() => { aiBusy = false; pump(); });
      }
    }
    updateBusy();
  }

  async function request(batch, quality) {
    const r = await send({type: "translate", quality, items: batch.map(s => ({text: s.src, lang: s.lang}))});
    if (!active) return;
    if (!r.ok) {
      for (const s of batch) s.state = "new";  // переведём, когда программа снова будет на связи
      if (r.reason === "no_app") showNote("Программа «Экранный переводчик» не отвечает. Запустите её, и перевод продолжится.");
      setTimeout(() => { for (const s of batch) if (inView(s)) enqueue(s); }, 5000);
      return;
    }
    if (mo) handleMutations(mo.takeRecords());
    batch.forEach((seg, i) => {
      const res = r.items[i] || {};
      if (!segs.has(seg)) return;
      if (res.error === "need_ai") {
        seg.state = "need_ai";
        showNeedAi(seg);
        return;
      }
      if (res.text && seg.nodes.every(n => n.isConnected || n.parentNode)) {
        if (apply(seg, res.text)) {
          if (!seg.counted) { seg.counted = true; stats.done++; }
          if (res.engine === "ai") stats.ai++;
        }
      }
      seg.state = res.engine === "ai" ? "done" : "fast";
      // Английский: сначала быстрый перевод, потом ИИ уточняет то, что на экране.
      if (quality === "fast" && res.text && cfg.ai && appStatus && appStatus.ai) {
        seg.state = "refine";
        aiQ.add(seg);
      }
    });
    if (mo) mo.takeRecords();  // наши же правки страницы — не «новый текст сайта»
  }

  // ------------------------------------------------------------------ слежение за страницей
  function onIntersect(entries) {
    for (const e of entries) {
      if (e.isIntersecting) {
        visible.add(e.target);
        for (const s of containerSegs.get(e.target) || []) if (s.state === "new") enqueue(s);
      } else visible.delete(e.target);
    }
    schedulePump();
  }

  let dirty = new Set(), dirtyTimer = 0;
  function handleMutations(records) {
    for (const m of records) {
      if (m.type === "characterData") {
        const seg = ownedText.get(m.target);
        if (seg && segs.has(seg) && seg.undo) {
          // Сайт сам поменял текст, который мы перевели (обновился счётчик, React перерисовал):
          // этот абзац забываем и переводим заново.
          if (expectedData(seg, m.target)) continue;
          forget(seg);
        }
        if (m.target.parentNode) dirty.add(m.target.parentNode);
      } else if (m.type === "childList") {
        if (m.target.nodeType === 1 && isUi(m.target)) continue;
        let added = false;
        for (const n of m.addedNodes) {
          if (n.nodeType === 1 && isUi(n)) continue;
          if (n.nodeType === 3 && ownedText.has(n)) continue;
          added = true;
        }
        if (added) dirty.add(m.target);
      }
    }
    if (dirty.size && !dirtyTimer) dirtyTimer = setTimeout(rescanDirty, 400);
  }

  function expectedData(seg, node) {
    return !!(seg.applied && node.data !== undefined && seg.applied.includes(node.data.trim()));
  }

  function forget(seg) {
    segs.delete(seg);
    fastQ.delete(seg);
    aiQ.delete(seg);
  }

  function rescanDirty() {
    dirtyTimer = 0;
    if (!active) { dirty.clear(); return; }
    // Только самые верхние из изменившихся мест: вложенные просмотрятся вместе с ними.
    const roots = Array.from(dirty).filter(n => n.isConnected);
    dirty = new Set();
    const tops = roots.filter(n => !roots.some(o => o !== n && o.contains(n)));
    for (const r of tops) {
      let el = r.nodeType === 1 ? r : r.parentNode;
      // Поднимаемся до блока: новый текст мог дописаться в середину абзаца.
      while (el && el !== document.body && el.parentNode && el.nodeType === 1 &&
             display(el).startsWith("inline")) el = el.parentNode;
      if (!el || el.nodeType !== 1 || el.closest("#" + UI_ID)) continue;
      addSegs(scan(el));
    }
    schedulePump();
  }

  // ------------------------------------------------------------------ подсказка с оригиналом и плашка
  let ui = null, tipTimer = 0, tipFor = null;
  function uiRoot() {
    if (ui && ui.host.isConnected) return ui;
    const host = document.createElement("div");
    host.id = UI_ID;
    host.setAttribute("translate", "no");
    host.style.cssText = "all: initial; position: fixed; z-index: 2147483647; left: 0; top: 0; width: 0; height: 0;";
    const root = host.attachShadow({mode: "open"});
    root.innerHTML = `<style>
      .tip { position: fixed; max-width: 460px; padding: 8px 11px; border-radius: 8px; background: #202124;
             color: #f1f3f4; font: 13px/1.45 system-ui, "Segoe UI", sans-serif; box-shadow: 0 4px 16px #0005;
             white-space: pre-wrap; pointer-events: none; opacity: 0; transition: opacity .12s; }
      .tip b { display: block; font-weight: 600; color: #9aa0a6; font-size: 11px; margin-bottom: 3px; }
      .pill { position: fixed; right: 16px; bottom: 16px; padding: 7px 12px; border-radius: 16px; background: #202124;
              color: #f1f3f4; font: 12px/1.3 system-ui, "Segoe UI", sans-serif; box-shadow: 0 2px 10px #0004;
              display: none; max-width: 340px; }
      .pill.note { background: #5f4b00; cursor: pointer; }
    </style><div class="tip"></div><div class="pill"></div>`;
    (document.body || document.documentElement).appendChild(host);
    ui = {host, tip: root.querySelector(".tip"), pill: root.querySelector(".pill")};
    return ui;
  }

  function onOver(e) {
    if (!cfg.hover || !active) return;
    let el = e.target, found = null;
    for (let i = 0; el && el.nodeType === 1 && i < 6; i++, el = el.parentNode) {
      const arr = containerSegs.get(el);
      if (arr && arr.some(s => s.undo)) { found = el; break; }
    }
    if (found === tipFor) return;
    hideTip();
    if (!found) return;
    tipFor = found;
    tipTimer = setTimeout(() => showTip(found), 900);
  }

  function showTip(el) {
    const arr = (containerSegs.get(el) || []).filter(s => s.undo);
    if (!arr.length) return;
    let text = arr.map(s => stripTags(s.src).replace(/[‹›]/g, m => m === "‹" ? "<" : ">")).join("\n");
    if (text.length > 700) text = text.slice(0, 700) + "…";
    const u = uiRoot();
    const lang = arr[0].lang ? arr[0].lang.toUpperCase() : "";
    u.tip.innerHTML = "";
    const head = document.createElement("b");
    head.textContent = "Оригинал" + (lang ? " · " + lang : "");
    u.tip.append(head, document.createTextNode(text));
    const r = el.getBoundingClientRect();
    u.tip.style.left = "0px";
    u.tip.style.top = "0px";
    u.tip.style.opacity = "0";
    u.tip.style.display = "block";
    const tw = u.tip.offsetWidth, th = u.tip.offsetHeight;
    let x = Math.min(Math.max(8, r.left), innerWidth - tw - 8);
    let y = r.bottom + 6;
    if (y + th > innerHeight - 8) y = Math.max(8, r.top - th - 6);
    u.tip.style.left = x + "px";
    u.tip.style.top = y + "px";
    u.tip.style.opacity = "1";
  }

  function hideTip() {
    clearTimeout(tipTimer);
    tipFor = null;
    if (ui) ui.tip.style.opacity = "0";
  }

  let noteUntil = 0;
  function showNote(text, ms = 7000) {
    const u = uiRoot();
    u.pill.textContent = text;
    u.pill.className = "pill note";
    u.pill.style.display = "block";
    u.pill.onclick = () => { u.pill.style.display = "none"; noteUntil = 0; };
    noteUntil = Date.now() + ms;
    setTimeout(() => { if (Date.now() >= noteUntil) updateBusy(); }, ms + 50);
  }

  let needAiChars = 0;
  function showNeedAi(seg) {
    // Отдельные слова на других языках (имена, названия) — не повод для подсказки.
    if (seg) needAiChars += stripTags(seg.src).length;
    if (needAiShown || needAiChars < 150) return;
    needAiShown = true;
    showNote("Часть текста не на английском. Для перевода с других языков включите ИИ-переводчик в программе " +
             "(профиль «Сайты и программы» или «Уточнять перевод ИИ» в настройках).", 12000);
  }

  let busyShown = false;
  function updateBusy() {
    if (Date.now() < noteUntil) return;
    const busy = active && (fastBusy > 0 || aiBusy);
    if (busy === busyShown && !(ui && ui.pill.classList.contains("note"))) return;
    busyShown = busy;
    send({type: "badge", on: active, busy});
    if (!ui && !busy) return;
    const u = uiRoot();
    u.pill.className = "pill";
    u.pill.onclick = null;
    u.pill.textContent = fastBusy > 0 ? "Перевожу…" : "ИИ уточняет перевод…";
    u.pill.style.display = busy ? "block" : "none";
  }

  // ------------------------------------------------------------------ включить / выключить
  async function detectPageLang() {
    const attr = normLang(document.documentElement.getAttribute("lang"));
    const sample = (document.body ? document.body.innerText : "").slice(0, 4000);
    const r = sample.length > 40 ? await detect(sample) : null;
    const top = r && r.languages && r.languages[0];
    if (top && (r.isReliable || top.percentage >= 70)) return normLang(top.language);
    return attr;
  }

  async function start(manual) {
    if (active) return true;
    const st = await send({type: "status"});
    if (!st.ok) {
      if (manual) showNote("Программа «Экранный переводчик» не запущена. Запустите её и нажмите «Перевести» ещё раз.");
      return false;
    }
    if (st.sites_mode === "screen") {
      if (manual) showNote("В программе выбран перевод сайтов «с экрана». Чтобы переводило расширение, " +
                           "выберите в настройках программы «Сайты: через расширение».", 10000);
      return false;
    }
    appStatus = st;
    active = true;
    if (!pageLang) pageLang = await detectPageLang();
    io = new IntersectionObserver(onIntersect, {rootMargin: "800px 0px 800px 0px"});
    mo = new MutationObserver(handleMutations);
    addSegs(scan(document.body));
    mo.observe(document.body, {childList: true, subtree: true, characterData: true});
    document.addEventListener("mouseover", onOver, true);
    document.addEventListener("scroll", hideTip, true);
    send({type: "badge", on: true, busy: false});
    // Статус программы иногда меняется (ИИ догрузился, сменили режим) — проверяем раз в полминуты.
    statusTimer = setInterval(refreshStatus, 30000);
    return true;
  }

  let statusTimer = 0;
  async function refreshStatus() {
    const st = await send({type: "status"});
    if (!st.ok || !active) return;
    const aiNow = !!st.ai && !(appStatus && appStatus.ai);
    appStatus = st;
    if (aiNow) {  // ИИ появился: то, что ждало ИИ, — в очередь
      for (const s of segs) if (s.state === "need_ai") { s.state = "new"; if (inView(s)) enqueue(s); }
      needAiShown = false;
    }
  }

  function stop() {
    if (!active) return;
    active = false;
    clearInterval(statusTimer);
    if (io) io.disconnect();
    if (mo) mo.disconnect();
    io = mo = null;
    document.removeEventListener("mouseover", onOver, true);
    document.removeEventListener("scroll", hideTip, true);
    hideTip();
    const all = Array.from(segs).reverse();
    for (const s of all) if (s.undo) undoSeg(s);
    segs = new Set();
    fastQ.clear();
    aiQ.clear();
    stats = {done: 0, ai: 0};
    needAiShown = false;
    if (ui) ui.pill.style.display = "none";
    send({type: "badge", on: false, busy: false});
  }

  chrome.runtime.onMessage.addListener((msg, sender, reply) => {
    if (msg.type === "toggle") {
      if (active) { stop(); reply({active}); }
      else start(true).then(() => reply({active}));
      return true;
    }
    if (msg.type === "start") { start(true).then(() => reply({active})); return true; }
    if (msg.type === "stop") { stop(); reply({active}); return false; }
    if (msg.type === "state") {
      reply({active, pageLang, host: location.hostname, segs: segs.size, done: stats.done, ai: stats.ai});
      return false;
    }
    if (msg.type === "cfg") { cfg = {...cfg, ...msg.cfg}; reply({}); return false; }
    return false;
  });

  chrome.storage.onChanged.addListener((changes, area) => {
    if (area !== "sync") return;
    for (const [k, v] of Object.entries(changes)) cfg[k] = v.newValue;
    if (!cfg.hover) hideTip();
  });

  // Для проверок: страница может спросить, что осталось без перевода (только тексты самой страницы).
  window.addEventListener("message", (e) => {
    if (e.source !== window || !e.data || e.data.type !== "st-debug") return;
    const left = Array.from(segs).filter(s => !s.undo && s.state !== "skip").map(s => [s.state, s.lang, stripTags(s.src).slice(0, 120)]);
    window.postMessage({type: "st-debug-reply", active, busy: fastBusy + (aiBusy ? 1 : 0), queued: fastQ.size + aiQ.size,
                        segs: segs.size, done: stats.done, ai: stats.ai, left}, "*");
  });

  // ------------------------------------------------------------------ при открытии страницы
  (async () => {
    cfg = await loadCfg();
    const rule = (cfg.sites || {})[location.hostname];
    if (rule === "never") return;
    if (rule === "always") { start(false); return; }
    if (!cfg.auto) return;
    pageLang = await detectPageLang();
    if (pageLang && pageLang !== "ru") start(false);
  })();
})();
