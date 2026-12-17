"use strict";

/* ============================ константы ============================ */
const SUIT_SYM = { s: "♠", h: "♥", c: "♣", d: "♦" };
const RANK_RU = { A: "Т", K: "К", Q: "Д", J: "В" };
/* порядок мастей в руке: пики → кресты → бубны → червы (m00680) */
const SUIT_ORDER = ["s", "c", "d", "h"];
/* старшинство по кодексу (младшая → старшая), 10 между K и Т */
const RANK_STRENGTH = ["2", "3", "4", "5", "6", "7", "8", "9", "J", "Q", "K", "10", "A"];
const RED = new Set(["h", "d"]);
/* сцена фиксированного размера: при изменении окна масштабируется целиком */
const STAGE_W = 1360, STAGE_H = 820;
let STAGE_SCALE = 1;
/* узкий или тач-экран: сцену не масштабируем, а перекладываем (см. style.css) */
const MOBILE_MQ = window.matchMedia("(max-width: 1100px), (pointer: coarse)");
/* в приложении на Android кодекс в PDF не нужен: файл там неудобно смотреть,
   а правила есть прямо в окне «Правила игры» */
const IS_ANDROID = /Android/i.test(navigator.userAgent);
function isMobile() { return MOBILE_MQ.matches; }
const SIDE_KEY = "durak_side_hidden";
const REDUCED_MOTION = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

const NAME_KEY = "durak_name";
const TOKEN_KEY = "durak_token";
const ROOM_KEY = "durak_room";
const ROOMNAME_KEY = "durak_room_name";

const $ = (id) => document.getElementById(id);

function rankRu(r) { return RANK_RU[r] || r; }
function cardFile(card) { return `/static/cards/${card.suit}${card.rank}.svg`; }
function cardLabel(card) { return rankRu(card.rank) + SUIT_SYM[card.suit]; }

/* значки мастей в текстах: пики/кресты — чёрные, бубны/червы — красные */
const SUIT_CODE = { "♠": "s", "♥": "h", "♣": "c", "♦": "d" };
function suitSpan(suit) { return `<span class="suit ${suit}">${SUIT_SYM[suit]}</span>`; }
function paintSuits(text) {
  return escapeHtml(text).replace(/[♠♥♣♦]/g, (m) => `<span class="suit ${SUIT_CODE[m]}">${m}</span>`);
}

function cardImg(card, cls) {
  const img = document.createElement("img");
  img.src = cardFile(card);
  img.alt = cardLabel(card);
  img.title = cardLabel(card);
  img.dataset.id = card.id;
  if (cls) img.className = cls;
  return img;
}

/* ============================ состояние ============================ */
let ws = null;
let mySid = null;
let myToken = localStorage.getItem(TOKEN_KEY) || null;
let curRoom = localStorage.getItem(ROOM_KEY) || null;
let roomName = localStorage.getItem(ROOMNAME_KEY) || null;
let seenRounds = -1;   /* сколько конов уже показано игроку (-1 — ещё не видели состояний) */
let room = null;
let state = null;
/* добор из колоды: какое состояние уже проанимировали и какие карты лежали
   на столе в предыдущем состоянии (их возврат в руку идёт не от колоды) */
let drawnSeq = -1;
let prevTableIds = new Set();
let prevHandIds = new Set();
let prevCardIds = new Set();
/* рубашки добора живут вне списка сцены: их нельзя сносить при перерисовке */
const drawGhosts = new Set();
const MAX_SEATS = 8;
let lastPlayers = [];
let sel = new Set();
let target = null;
/* ссылка, по которой другие игроки входят в этот стол (QR в лобби) */
let joinUrlCache = "";
let hashHint = "";

/* ссылка для подключения к этому столу: адрес в локальной сети + код */
async function joinLink() {
  if (!room) return "";
  const r = await fetch("/api/net", { cache: "no-store" });
  const data = await r.json();
  const addr = (data.addresses || [])[0];
  if (!addr) return "";
  const port = location.port || data.port || 80;
  return `http://${addr}:${port}/#room=${room.id}`;
}

async function updateJoinBox() {
  const box = $("join-box");
  if (!box) return;
  if (!room) { box.classList.add("hidden"); return; }
  try {
    const url = await joinLink();
    if (!url) { box.classList.add("hidden"); return; }
    if (url !== joinUrlCache) {
      joinUrlCache = url;
      /* в строке — только адрес: полный адрес с кодом не влезает и рвётся посередине */
      $("join-url").textContent = shortUrl(url);
      $("join-url").href = url;
      $("join-url").title = url;
      $("join-qr").src = "/api/qr.svg?text=" + encodeURIComponent(url);
    }
    box.classList.remove("hidden");
  } catch (e) {
    box.classList.add("hidden");
  }
}

/* короткое представление ссылки: схему и код стола не показываем — код виден рядом */
function shortUrl(url) {
  return String(url).replace(/^https?:\/\//, "").replace(/\/#room=.*$/, "");
}

/* окно «Подключить игрока»: QR-код и ссылка (открывается по тапу на код стола) */
async function openJoinModal() {
  const modal = $("join-modal");
  if (!modal) return;
  $("jm-code").textContent = room ? room.id : (curRoom || "");
  $("jm-url").textContent = "определяем адрес…";
  $("jm-url").removeAttribute("href");
  $("jm-qr").removeAttribute("src");
  modal.classList.remove("hidden");
  try {
    const url = await joinLink();
    if (!url) {
      $("jm-url").textContent = "Не удалось определить адрес в сети — подключите устройство к Wi-Fi или включите точку доступа.";
      return;
    }
    $("jm-url").textContent = shortUrl(url);
    $("jm-url").href = url;
    $("jm-url").title = url;
    $("jm-qr").src = "/api/qr.svg?text=" + encodeURIComponent(url);
  } catch (e) {
    $("jm-url").textContent = "Не удалось получить адрес сервера.";
  }
}

/* ============================ связь ============================ */
function connect() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  ws = new WebSocket(`${proto}://${location.host}/ws`);

  ws.onopen = () => {
    if (curRoom && myToken) send({ type: "join_room", room: curRoom, token: myToken, name: playerName() });
    else if (!hashHint) setMenuMsg("");
  };
  ws.onmessage = (ev) => { try { handle(JSON.parse(ev.data)); } catch (e) { console.error(e); } };
  ws.onclose = () => {
    setStatus("Соединение потеряно, переподключение…");
    setTimeout(connect, 1500);
  };
}

function send(obj) { if (ws && ws.readyState === 1) ws.send(JSON.stringify(obj)); else setMenuMsg("Нет соединения"); }
function playerName() { return ($("name").value || localStorage.getItem(NAME_KEY) || "Игрок").trim().slice(0, 20); }

/* ============================ сообщения ============================ */
function handle(msg) {
  switch (msg.type) {
    case "welcome":
      mySid = msg.sid; myToken = msg.token; curRoom = msg.room;
      seenRounds = -1;
      localStorage.setItem(TOKEN_KEY, myToken);
      localStorage.setItem(ROOM_KEY, curRoom);
      showScreen("game");
      break;
    case "room":
      room = msg.room;
      curRoom = room.id;
      roomName = room.name;
      localStorage.setItem(ROOM_KEY, curRoom);
      localStorage.setItem(ROOMNAME_KEY, roomName);
      if (room.players) lastPlayers = room.players;
      if (room.state !== "playing") seenRounds = -1;
      showScreen("game");
      if (room.state === "playing") {
        if (state) renderState();   /* партия (в т.ч. только что оконченная) — лобби не показываем */
      } else {
        state = null;
        renderRoom();
      }
      break;
    case "state":
      queueState(msg);
      break;
    case "game_over":
      renderResult(msg); break;
    case "chat":
      appendChat(msg); break;
    case "notice":
      /* системное уведомление (например, место передано боту) */
      setStatus(msg.message); setMenuMsg(msg.message);
      appendChat({ type: "chat", name: "Система", text: msg.message });
      break;
    case "error":
      setStatus(msg.message); setMenuMsg(msg.message);
      if (msg.message.includes("Комната не найдена") || msg.message.includes("нельзя")) {
        localStorage.removeItem(ROOM_KEY); localStorage.removeItem(TOKEN_KEY);
        localStorage.removeItem(ROOMNAME_KEY);
        curRoom = null; myToken = null; roomName = null; room = null; state = null;
        showScreen("menu");
      }
      break;
    case "pong": break;
  }
}

/* Состояния приходят на каждое действие, в том числе ботов. Если применять их сразу,
   ответ бота прилетает, пока карта ещё летит на стол, — анимации накладываются.
   Поэтому состояния выстраиваются в очередь: следующее применяется, когда сцена
   закончила анимацию (плюс короткая пауза, чтобы глаз успел увидеть результат). */
let stateQueue = [];
let stateBusy = false;

function queueState(msg) {
  stateQueue.push(msg);
  if (stateQueue.length > 4) stateQueue.splice(0, stateQueue.length - 4);
  pumpStates();
}

function pumpStates() {
  if (stateBusy || !stateQueue.length) return;
  stateBusy = true;
  applyState(stateQueue.shift());
  whenSceneIdle(() => { stateBusy = false; pumpStates(); });
}

function whenSceneIdle(fn) {
  const eng = sceneEngine();
  const t0 = performance.now();
  const step = () => {
    const now = performance.now();
    /* добор шести карт идёт ~1,6 с — ждём сцены дольше, иначе следующее
       состояние обрежет анимацию на середине */
    if ((!eng.busy() && now - t0 >= 90) || now - t0 > 2600) { fn(); return; }
    requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

function applyState(msg) {
  const prevPhase = state && state.phase;
  if (state && Array.isArray(state.hand)) {
    prevHandIds = new Set(state.hand.map((c) => c.id));
    prevCardIds = new Set(prevHandIds);
    for (const sl of state.table || []) {
      if (sl.attack) prevCardIds.add(sl.attack.id);
      if (sl.defense) prevCardIds.add(sl.defense.id);
    }
  }
  if (state && Array.isArray(state.table)) {
    prevTableIds = new Set();
    for (const sl of state.table) {
      if (sl.attack) prevTableIds.add(sl.attack.id);
      if (sl.defense) prevTableIds.add(sl.defense.id);
    }
  }
  state = msg;
  if (state.phase === "first" && prevPhase !== "first") {
    firstEndsAt = performance.now() + (state.first_left || 0) * 1000;
    tickFirst();
  }
      /* выбор карт живёт только пока я сам хожу или подкидываю: после паса,
         отбоя и чужого хода выбранные карты сбрасываются */
      if (!(state.current === state.you &&
            (state.phase === "attack" || state.phase === "throw" || state.phase === "defend"))) sel.clear();
      /* выброшенные карты не должны оставаться в выборе: после каждой отбитой
         ход подкидывания возвращается, а карта из руки уже ушла */
      if (sel.size) {
        const inHand = new Set((state.hand || []).map((c) => c.id));
        for (const id of [...sel]) if (!inHand.has(id)) sel.delete(id);
      }
      /* в защите карта на столе всегда выбрана: одна неотбитая — автоматически,
         при нескольких сохраняем явный выбор игрока, иначе берём первую (m00733/m00735) */
      if (state.phase === "defend") {
        const open = state.table.filter((s) => !s.defense).map((s) => s.attack.id);
        if (!target || !open.includes(target)) target = open.length ? open[0] : null;
      } else {
        target = null;
      }
      renderState();
      if (!$("score").classList.contains("hidden")) renderScoreTable();
      /* кон закончился — показываем итог кона и общий счёт (m01385) */
      const rr = state.round_results || [];
      if (seenRounds >= 0 && rr.length > seenRounds && !state.finished) showRoundEnd(rr[rr.length - 1]);
      seenRounds = rr.length;
      updateBreakUi();
}

/* ============================ экраны ============================ */
function showScreen(name) {
  document.querySelectorAll(".screen").forEach((s) => s.classList.remove("active"));
  $(name).classList.add("active");
}
function setMenuMsg(t) { $("menu-msg").textContent = t || ""; }
function setStatus(t) { const el = $("status"); if (el) el.textContent = t || ""; }

/* ============================ лобби ============================ */
function renderRoom() {
  $("lobby").classList.remove("hidden");
  $("board").classList.add("hidden");
  $("score-btn").classList.add("hidden");   /* таблица счёта доступна только в партии */
  ["round-info", "trump-pill", "deck-pill"].forEach((id) => $(id).classList.add("hidden"));
  $("room-title").textContent = room.name;
  $("room-code").textContent = "код: " + room.id;
  $("round-info").textContent = "";
  $("trump-pill").textContent = "";
  $("deck-pill").textContent = "";
  $("result").classList.add("hidden");
  $("score").classList.add("hidden");
  $("round-end").classList.add("hidden");

  const s = room.settings;
  $("s-deck").value = s.deck_size; $("s-decks").value = s.num_decks;
  $("s-rounds").value = s.num_rounds; $("s-mult").value = s.multiplier;
  $("s-price").value = s.price;
  $("s-throw-mode").value = s.throw_mode === "priority" ? "priority" : "circle";

  const host = room.players.find((p) => p.is_host);
  const iAmHost = host && host.sid === mySid;
  $("lobby-hint").textContent = iAmHost ? "(вы ведущий)" : "";
  /* восьмеро — предел: девятое место сервер всё равно не даст занять */
  $("addbot").disabled = !iAmHost || room.players.length >= MAX_SEATS;
  $("start").disabled = !iAmHost || room.players.length < 2;
  document.querySelectorAll(".settings-grid input, .settings-grid select").forEach((el) => (el.disabled = !iAmHost));

  updateJoinBox();
  const box = $("seats");
  box.innerHTML = "";
  room.players.forEach((p) => {
    const div = document.createElement("div");
    div.className = "seat";
    const who = document.createElement("span");
    who.className = "who";
    who.textContent = p.name + (p.sid === mySid ? " (вы)" : "");
    div.appendChild(who);
    if (p.is_host) div.appendChild(tag("ведущий", "host"));
    if (p.is_bot) div.appendChild(tag("бот", "bot"));
    if (!p.connected) div.appendChild(tag("офлайн"));
    if (p.is_bot) {
      const lv = document.createElement("select");
      lv.className = "bot-level";
      lv.title = "Сложность бота";
      [["easy", "простак"], ["normal", "обычный"], ["hard", "хитрец"]].forEach(([v, t]) => {
        const o = document.createElement("option"); o.value = v; o.textContent = t; lv.appendChild(o);
      });
      lv.value = p.bot_level || "normal";
      lv.disabled = !iAmHost;
      lv.onchange = () => send({ type: "set_bot_level", sid: p.sid, level: lv.value });
      div.appendChild(lv);
    }
    if (iAmHost) {
      const acts = document.createElement("div");
      acts.className = "seat-actions";
      const tb = document.createElement("button");
      tb.textContent = p.is_bot ? "Сделать человеком" : "Сменить на бота";
      tb.onclick = () => send({ type: "toggle_bot", sid: p.sid, is_bot: !p.is_bot });
      acts.appendChild(tb);
      if (p.sid !== mySid) {
        const rm = document.createElement("button");
        rm.textContent = "✕";
        rm.onclick = () => send({ type: "remove_seat", sid: p.sid });
        acts.appendChild(rm);
      }
      div.appendChild(acts);
    }
    box.appendChild(div);
  });
  $("log").innerHTML = "";
}

function nameOf(i) {
  const p = state && state.players ? state.players[i] : null;
  return p ? p.name : "игрок";
}

let firstEndsAt = 0;   // когда кончится показ младшего козыря (локальный отсчёт)
let firstTick = 0;

function firstLeft() {
  if (!state || state.phase !== "first" || !firstEndsAt) return 0;
  return Math.max(0, (firstEndsAt - performance.now()) / 1000);
}

function tickFirst() {
  const on = state && state.phase === "first";
  if (!on) {
    if (firstTick) { clearInterval(firstTick); firstTick = 0; }
    firstEndsAt = 0;
    return;
  }
  if (!firstTick) {
    firstTick = setInterval(() => { if (state && state.phase === "first") setStatus(statusLine()); }, 400);
  }
}

function statusLine() {
  if (!state) return "";
  if (state.finished) return "Партия окончена";
  const myTurn = state.current === state.you;
  if (state.phase === "break") {
    const wait = state.waiting || [];
    return wait.length
      ? "Кон окончен. Следующий — после подтверждения: " + wait.join(", ")
      : "Кон окончен";
  }
  if (state.phase === "first") {
    const fm = state.first_move;
    tickFirst();
    if (!fm) return "Первый ход";
    const left = Math.max(1, Math.ceil(firstLeft() || state.first_left || 0));
    const who = fm.player === state.you ? "вами" : nameOf(fm.player);
    if (isMobile()) return `Первый ход: ${who} · ${cardLabel(fm.card)} · ${left} с`;
    return fm.player === state.you
      ? `Первый ход ваш: младший козырь ${cardLabel(fm.card)} у вас. Начинаем через ${left} с`
      : `Первый ход за ${nameOf(fm.player)}: младший козырь ${cardLabel(fm.card)}. Начинаем через ${left} с`;
  }
  if (state.phase === "attack") return myTurn ? "Ваш заход: выберите карту" : "Заходит " + nameOf(state.attacker);
  if (state.phase === "defend") return myTurn ? "Отбивайтесь или берите карты" : nameOf(state.defender) + " отбивается";
  if (state.phase === "throw") return myTurn ? "Подкидывайте карты или жмите «Пас»" : "Подкидывает " + nameOf(state.current);
  if (state.phase === "linger") return "Ход окончен — смотрим последние карты";
  if (state.phase === "over") return "Ход окончен";
  return "";
}

const BOT_LEVEL_LABELS = { easy: "простак", normal: "обычный", hard: "хитрец" };

function tag(text, cls) {
  const s = document.createElement("span");
  s.className = "tag " + (cls || "");
  s.textContent = "· " + text;
  return s;
}

/* какая карта стола сейчас цель защиты: выбранная игроком или первая непокрытая */
function currentTarget() {
  if (!state || state.phase !== "defend") return null;
  const open = state.table.filter((s) => !s.defense).map((s) => s.attack.id);
  if (!open.length) return null;
  return open.includes(target) ? target : open[0];
}

/* ============================ анимации карт ============================ */
/* Карта узнаётся по data-id, поэтому переход «рука → стол», «колода → рука»,
   «стол → рука» рисуется как полёт. Замеряется ЦЕНТР карты (он не съезжает от
   поворота) и ширина раскладки: полёт не зависит от того, как карта повёрнута. */
function boxOf(el) {
  if (!el) return null;
  const b = el.getBoundingClientRect();
  if (!b.width) return null;
  /* offsetWidth — размер раскладки без учёта поворота и анимации */
  return { cx: b.left + b.width / 2, cy: b.top + b.height / 2,
           w: Math.max(1, el.offsetWidth * (STAGE_SCALE || 1)) };
}


/* ============================ игра ============================ */
function renderState() {
  $("lobby").classList.add("hidden");
  $("board").classList.remove("hidden");
  /* размеры окна и производные прямоугольники — до отрисовки объектов */
  computeGeo();
  applyGeo();
  $("score-btn").classList.remove("hidden");
  ["round-info", "trump-pill", "deck-pill"].forEach((id) => $(id).classList.remove("hidden"));
  lastPlayers = state.players;

  $("room-title").textContent = room ? room.name : (roomName || "Стол");
  const rc = $("room-code");
  const code = room ? room.id : curRoom;
  if (code) { rc.textContent = "код: " + code; rc.classList.remove("hidden"); }
  else { rc.textContent = ""; rc.classList.add("hidden"); }
  $("round-info").textContent = `Кон ${state.round_no}/${state.num_rounds}`;
  $("trump-pill").innerHTML = "Козырь: " + suitSpan(state.trump) +
    (state.trump_card ? rankRu(state.trump_card.rank) : "");
  $("deck-pill").textContent = `В колоде: ${state.deck_count}`;

  renderScene();
  renderActions();
  setStatus(statusLine());
  renderLog();
}

/* ---- кто на кого ходит: короткая стрелка между соседними местами ---- */
function rayExit(hw, hh, ux, uy) {
  return Math.min(hw / Math.max(Math.abs(ux), 1e-6), hh / Math.max(Math.abs(uy), 1e-6));
}

/* подгоняем сцену под окно: на широком экране игра масштабируется целиком,
   на узком — сцена занимает экран как есть, а раскладка перестраивается */
function fitStage() {
  /* сцену больше не масштабируем: раскладка считается в реальных пикселях окна,
     поэтому текст и карты всегда одного размера на любом экране */
  const stage = $("stage");
  STAGE_SCALE = 1;
  document.body.classList.toggle("mobile", MOBILE_MQ.matches);
  if (stage) stage.style.transform = "none";
  if (state && !$("board").classList.contains("hidden")) {
    computeGeo();
    applyGeo();
  }
  if (state && !$("board").classList.contains("hidden")) renderScene();
}

function onLayoutModeChange() {
  /* ширина перешла через порог или сменился тип указателя: раскладка другая,
     поэтому перерисовываем текущий экран заново */
  fitStage();
  applyTopbarLabels();
  /* на телефоне журнал по умолчанию свёрнут (лист снизу закрывал бы руку),
     но выбор игрока не перебиваем */
  if (MOBILE_MQ.matches && !sideTouched) applySide(true);
  if (state) renderState();
  else if (room) renderRoom();
}

/* кодекс в PDF: в Android-приложении ссылки не нужны */
function applyPlatform() {
  document.body.classList.toggle("android", IS_ANDROID);
  if (!IS_ANDROID) return;
  document.querySelectorAll("a.pdf-link").forEach((a) => a.classList.add("hidden"));
}
applyPlatform();

/* Полноэкранный режим. В браузере на планшете адресная строка и вкладки
   занимают верх экрана, а F11 там нет — кнопка в шапке просит браузер
   показать страницу целиком. В Android-приложении кнопка не нужна: там
   WebView и так без браузерных панелей. */
function fsElement() {
  return document.fullscreenElement || document.webkitFullscreenElement || null;
}

function updateFsBtn() {
  const btn = $("fs-btn");
  if (!btn) return;
  const on = !!fsElement();
  btn.title = on ? "Выйти из полноэкранного режима" : "Во весь экран";
  btn.setAttribute("aria-pressed", on ? "true" : "false");
}

function relayoutAfterResize() {
  /* после входа в полный экран высота окна меняется: места, рука и стол
     должны пересчитаться под новый размер */
  requestAnimationFrame(() => {
    fitStage();
    if (state && !$("board").classList.contains("hidden")) renderScene();
  });
}

async function toggleFullscreen() {
  try {
    if (!fsElement()) {
      const el = document.documentElement;
      const ask = el.requestFullscreen || el.webkitRequestFullscreen;
      if (!ask) {
        setStatus("Браузер не умеет полный экран: спрячьте адресную строку прокруткой или откройте игру отдельным приложением");
        return;
      }
      await ask.call(el, { navigationUI: "hide" });
    } else {
      const leave = document.exitFullscreen || document.webkitExitFullscreen;
      if (leave) await leave.call(document);
    }
  } catch (e) {
    setStatus("Браузер не разрешил перейти во весь экран");
  }
}

["fullscreenchange", "webkitfullscreenchange"].forEach((ev) =>
  document.addEventListener(ev, () => { updateFsBtn(); relayoutAfterResize(); }));

/* журнал/чат можно свернуть: остаётся узкая полоска с кнопкой */
let sideTouched = false;
function applySide(hidden) {
  $("game").classList.toggle("journal-hidden", hidden);
  $("side-toggle").textContent = hidden ? "Журнал" : "⟩";
  $("side-toggle").title = hidden ? "Показать журнал и чат" : "Свернуть панель";
  const jb = $("journal-open");
  if (jb) {
    jb.classList.toggle("active", !hidden);
    jb.setAttribute("aria-pressed", hidden ? "false" : "true");
  }
}

/* на телефоне в шапке нет места для длинной подписи */
function applyTopbarLabels() {
  $("score-btn").textContent = MOBILE_MQ.matches ? "Счёт" : "Таблица счёта";
}

/* ====================== геометрия сцены ======================
   Вся раскладка считается здесь, в пикселях окна, и больше нигде.
   CSS не решает, где стоят карты и места: он только описывает вид объектов. */
const GEO = {
  w: 0, h: 0, cw: 0, ch: 0, touch: false, gap: 8,
  statusH: 26, labelH: 16, actionsH: 42, handH: 200, ringH: 400,
  deckW: 80, landscape: false, seats: [], seatW: 158, seatH: 92, handW: 0,
  zone: { x: 0, y: 0, w: 0, h: 0 },
};

function cardMetrics() {
  const W = GEO.w, H = GEO.h;
  if (!GEO.touch) {
    /* десктоп: карта растёт с окном, но в разумных пределах */
    GEO.cw = Math.round(Math.min(98, Math.max(62, window.innerWidth / 14.5)));
  } else if (GEO.landscape) {
    /* телефон боком: по высоте окна, чтобы рука и стол влезли по вертикали */
    GEO.cw = Math.round(Math.min(58, Math.max(38, H * 0.085)));
  } else if (W >= 700) {
    GEO.cw = Math.round(Math.min(104, Math.max(72, W * 0.079)));
  } else {
    /* на узком телефоне карта компактнее: место уходит зазорам между картами
       в руке, чтобы по ним было легче попадать пальцем */
    GEO.cw = Math.round(Math.min(64, Math.max(38, W * 0.115)));
  }
  /* низкий экран (планшет боком): карта упирается в высоту, иначе не хватает
     места ни столу, ни местам игроков */
  if (GEO.touch && H < 700) GEO.cw = Math.min(GEO.cw, Math.round(H * 0.13));
  GEO.ch = Math.round(GEO.cw * 1.5);
}

function computeGeo() {
  const board = $("board");
  const W = Math.max(240, board.clientWidth || window.innerWidth);
  const H = Math.max(200, board.clientHeight || window.innerHeight);
  GEO.w = W;
  GEO.h = H;
  GEO.touch = MOBILE_MQ.matches || (navigator.maxTouchPoints > 0 && Math.min(window.innerWidth, window.innerHeight) < 900);
  GEO.landscape = GEO.touch && window.innerHeight <= 560;
  cardMetrics();
  GEO.gap = GEO.landscape
    ? Math.round(Math.min(8, Math.max(4, W * 0.01)))
    : Math.round(Math.min(12, Math.max(6, W * 0.012)));
  /* на низком экране (телефон боком) статус — одна короткая строка вместо
     двух: так кольцу достаётся высота и стол не наезжает на место соперника */
  GEO.statusH = GEO.landscape ? 18 : (GEO.touch ? 30 : 26);
  GEO.labelH = GEO.landscape ? 0 : 16;
  /* на телефоне и планшете боком кнопки уходят столбиком вправо: так рука и стол
     получают высоту, а кнопки остаются под большим пальцем */
  GEO.sideActions = GEO.touch && (GEO.landscape || W > H);
  GEO.actionsH = GEO.sideActions ? 0 : (GEO.touch ? 46 : 42);
  GEO.deckW = Math.round(GEO.cw * (GEO.sideActions ? 0.75 : 0.9));
  /* под картой козыря рисуется отдельная планка с зазором — место под неё
     резервируется в полосе руки, иначе на телефоне она лезет на кнопки */
  GEO.barGap = Math.max(5, Math.min(9, Math.round(GEO.ch * 0.07)));
  GEO.handH = GEO.labelH + GEO.ch + GEO.barGap + 5 + GEO.gap * (GEO.landscape ? 1 : 2) + GEO.actionsH;
  GEO.ringH = Math.max(140, H - GEO.statusH - GEO.handH - GEO.gap * 3);

  /* постоянная зона столешницы: места игроков ставятся вокруг неё и не ездят
     от того, сколько карт легло на стол в этом ходу */
  GEO.seatH = GEO.touch
    ? Math.round(Math.max(48, Math.min(86, (GEO.ringH - GEO.ch - 24) / 2)))
    : 92;
  /* столешница: по ширине — до четырёх пар в ряд (за ход на стол ложится
     не больше карт, чем было в руке защищающегося), по высоте — один ряд пар */
  /* стол шире, чем раньше: пять-шесть пар должны стоять в один ряд теми же
     картами, что и в руке (карты стола не мельчают при росте числа карт) */
  const zoneW = Math.min(Math.round(W * 0.90), Math.round(GEO.cw * 8));
  const zoneH = Math.max(GEO.ch, Math.min(Math.round(GEO.ch * 1.32), GEO.ringH - GEO.seatH * 2 - 14));
  GEO.zone = { x: Math.round((W - zoneW) / 2), y: Math.round(GEO.ringH / 2 - zoneH / 2), w: zoneW, h: zoneH };
  GEO.seatW = GEO.touch
    ? Math.round(Math.min(GEO.sideActions ? 132 : 150, Math.max(84, W * (GEO.sideActions ? 0.12 : 0.2))))
    : 158;
  GEO.seatH = Math.max(GEO.seatH, measuredSeatH());
}

/* настоящая высота плашки места: у чужого места есть веер рубашек и строка
   роли, поэтому она выше расчётной — по ней и ставится кольцо, иначе верхнее
   место вылезает за край доски и его верхний край срезается */
let seatProbe = null;
function measuredSeatH() {
  const key = [GEO.seatW, GEO.touch, isMobile()].join("|");
  if (seatProbe && seatProbe.key === key) return seatProbe.h;
  const fake = { name: "Проверка", hand_count: 9, bita_count: 0, score: 0,
                 is_bot: true, bot_level: "normal", bot_level_label: "Обычный",
                 connected: true, in_kon: true, __probe_role: true };
  const el = seatElement(fake, 998);
  el.style.cssText += ";position:absolute;left:-9999px;top:0;visibility:hidden;" +
    "pointer-events:none;width:" + GEO.seatW + "px";
  $("board").appendChild(el);
  const h = Math.round(el.offsetHeight);
  el.remove();
  seatEls.delete(998);
  seatProbe = { key, h };
  return h;
}

/* места по кругу: своё — внизу, дальше по часовой стрелке */
function layoutSeats(n, you) {
  const W = GEO.w, H = GEO.ringH;
  const sw = n > 6 ? Math.round(GEO.seatW * 0.88) : GEO.seatW;
  /* плашка выше расчётного seatH (веер рубашек, строка роли) — берём наибольшую
     из расчётной и настоящей, чтобы верхнее место не срезалось краем доски */
  const sh = Math.max(GEO.seatH, measuredSeatH());
  const rx = Math.max(sw / 2 + 2, W / 2 - sw / 2 - 4);
  const ry = Math.max(sh / 2 + 2, H / 2 - sh / 2 - 4);
  const cx = W / 2, cy = H / 2;
  const out = [];
  for (let i = 0; i < n; i++) {
    const th = Math.PI / 2 + (2 * Math.PI * (((i - you) % n + n) % n)) / n;
    out.push({
      x: Math.round(cx + rx * Math.cos(th)),
      /* клампим по кольцу: на низком окне эллипс сжимается, и место не должно
         уезжать за верхний или нижний край доски */
      y: Math.round(Math.max(sh / 2 + 2, Math.min(H - sh / 2 - 2, cy + ry * Math.sin(th)))),
      w: sw, h: sh,
    });
  }
  GEO.seats = out;
  GEO.seatW = sw;
  return out;
}

/* карты на столе: ряды пар внутри зоны, размер карты тот же, что в руке */
function tablePlace(n) {
  const z = GEO.zone;
  /* зазор между парами: карта защиты повёрнута и выступает за габарит,
     иначе её угол вылезает из-под соседней пары белым пятном */
  const gapX = Math.round(Math.min(Math.max(GEO.cw * 0.5, 14), 46));
  const gapY = Math.round(GEO.ch * 0.08);
  let pw = GEO.cw, ph = GEO.ch;
  const pairH = (h) => h + Math.round(h * 0.16);

  /* Карты стола всегда того же размера, что и в руке: при нехватке ширины
     помещается меньше пар в ряд, а ряды при нехватке высоты сдвигаются
     внахлёст (как на настоящем столе), но карты не уменьшаются. */
  const perRow = Math.max(1, Math.floor((z.w + gapX) / (pw + gapX)));
  const rows = Math.max(1, Math.ceil(n / perRow));
  const stepFull = pairH(ph) + gapY;
  const rowStep = rows > 1
    ? Math.round(Math.min(stepFull, Math.max(pairH(ph) * 0.55, (z.h - pairH(ph)) / (rows - 1))))
    : stepFull;
  const totalH = pairH(ph) + rowStep * (rows - 1);
  const y0 = Math.round(z.y + Math.max(0, (z.h - totalH) / 2));
  const pos = [];
  for (let i = 0; i < n; i++) {
    const row = Math.floor(i / perRow);
    const col = i % perRow;
    const inRow = Math.min(perRow, n - row * perRow);
    const rowW = inRow * pw + (inRow - 1) * gapX;
    pos.push({
      x: Math.round(z.x + (z.w - rowW) / 2 + col * (pw + gapX)),
      y: Math.round(y0 + row * rowStep),
    });
  }
  return { pos, pw, ph, rows, perRow };
}

/* положения контейнеров интерфейса — тоже абсолютные, от одной сетки */
function applyGeo() {
  const P = (v) => v.toFixed(1) + "px";
  const rootStyle = document.documentElement.style;
  rootStyle.setProperty("--card-w", GEO.cw + "px");
  rootStyle.setProperty("--card-h", GEO.ch + "px");
  /* старые контейнеры раскладки движку не нужны: сцену рисуют его слои */
  ["ring", "center", "table-wrap", "table", "seatring", "pairline", "hand", "deck-zone", "flylayer"]
    .forEach((id) => { const el = $(id); if (el) el.style.display = "none"; });
  const statusTop = GEO.ringH + GEO.gap;
  const rowTop = statusTop + GEO.statusH + GEO.gap;
  $("status").style.cssText = "position:absolute;left:0;top:" + P(statusTop) +
    ";width:" + P(GEO.w) + ";height:" + P(GEO.statusH) + ";margin:0;padding:0 10px";
  $("hand-row").style.cssText = "position:absolute;left:0;top:" + P(rowTop) +
    ";width:" + P(GEO.w) + ";height:" + P(GEO.handH) + ";display:block";
  $("hand-label").style.cssText = "position:absolute;left:10px;top:0;height:" + P(GEO.labelH) +
    ";line-height:" + P(GEO.labelH) + ";margin:0;display:" + (GEO.labelH ? "block" : "none");
  const actionsW = GEO.sideActions ? Math.min(170, Math.round(GEO.w * 0.24)) : 0;
  GEO.handW = Math.max(GEO.cw + 10, GEO.w - GEO.deckW - 16 - actionsW);
  if (GEO.sideActions) {
    $("actions").style.cssText = "position:absolute;left:" + P(GEO.w - actionsW - 4) + ";top:0" +
      ";width:" + P(actionsW) + ";height:" + P(GEO.handH) +
      ";display:flex;flex-direction:column;gap:8px;align-items:stretch;justify-content:flex-end;" +
      "padding-bottom:2px";
  } else {
    $("actions").style.cssText = "position:absolute;left:0;bottom:0;width:" + P(GEO.w) +
      ";height:" + P(GEO.actionsH) + ";display:flex;gap:6px;align-items:center;justify-content:center";
  }
  sceneEngine();
}

/* ======================= сцена на движке =======================
   Игра описывает сцену объектами, движок ставит их по абсолютным координатам,
   анимирует перемещения и разбирает нажатия. Карта имеет постоянный id, поэтому
   переход «рука → стол → отбой» — это тот же объект с новыми координатами:
   полёт, z-порядок и перестроение руки получаются сами, без ручных копий. */
let ENGINE = null;

function sceneEngine() {
  if (!ENGINE) {
    ENGINE = new Engine($("board"));
    /* порядок: сукно (фон) -> рисунки на сукне (стрелки) -> карты -> плашки мест */
    ENGINE.layer("marks", 2);
    ENGINE.layer("seats", 4);
    ENGINE.layer("cards", 5);
  }
  return ENGINE;
}

/* ---- место игрока: сложный блок, пересобирается только при смене содержимого ---- */
const seatEls = new Map();

function seatSignature(p, i) {
  return [p.name, p.hand_count, p.bita_count, p.score, p.is_bot, p.bot_level || "", p.connected, p.in_kon,
    i === state.you, i === state.current, i === state.attacker, i === state.defender,
    i === state.took, i === state.thrower,
    state.finished, state.phase].join("|");
}

function seatElement(p, i) {
  const sig = seatSignature(p, i);
  const cached = seatEls.get(i);
  if (cached && cached.sig === sig) return cached.el;

  const d = document.createElement("div");
  d.className = "pseat";
  d.dataset.i = String(i);
  if (i === state.you) d.classList.add("me");
  if (i === state.current && !state.finished) d.classList.add("turn");
  const inPlay = !state.finished && state.phase !== "break" && state.phase !== "first" && state.phase !== "linger";
  /* цветной абрис: красный — атакует, зелёный — защищается,
     синий — подкидывает (временно, пока у него право подкида),
     серый — в прошлом ходу взял карты и пропустил ход */
  if (state.phase === "first" && state.first_move && i === state.first_move.player) d.classList.add("first");
  if (i === state.attacker && inPlay) d.classList.add("atk");
  else if (i === state.defender && inPlay) d.classList.add("def");
  else if (i === state.thrower && inPlay) d.classList.add("thr");
  else if (i === state.took && inPlay) d.classList.add("took");
  if (!p.in_kon) d.classList.add("out");

  const name = document.createElement("div");
  name.className = "pname";
  name.textContent = p.name + (i === state.you ? " (вы)" : "");
  /* уровень бота — после имени, как «Бот 1 (простак)» */
  if (p.is_bot) {
    const lvl = p.bot_level_label || BOT_LEVEL_LABELS[p.bot_level] || "";
    if (lvl) {
      const sp = document.createElement("span");
      sp.className = "plvl";
      sp.textContent = " (" + lvl.toLowerCase() + ")";
      name.appendChild(sp);
    }
  }
  d.appendChild(name);

  const meta = document.createElement("div");
  meta.className = "pmeta";
  meta.textContent = isMobile()
    ? `${p.hand_count} карт · ${p.bita_count} очк.`
    : `карт: ${p.hand_count} · отбой: ${p.bita_count} очк.`;
  d.appendChild(meta);
  const meta2 = document.createElement("div");
  meta2.className = "pmeta";
  meta2.textContent = `счёт: ${p.score} очк.`;
  d.appendChild(meta2);

  const bd = document.createElement("div");
  bd.className = "pbadges";
  if (!p.in_kon) bd.appendChild(tag("вышел из кона"));
  if (state.phase === "first" && state.first_move && i === state.first_move.player) {
    bd.appendChild(tag("первый ход", "first"));
  } else if (i === state.attacker && p.in_kon && inPlay) bd.appendChild(tag("заходит", "atk"));
  else if (i === state.defender && p.in_kon && inPlay) bd.appendChild(tag("защищается", "def"));
  else if (i === state.thrower && p.in_kon && inPlay) bd.appendChild(tag("подкидывает", "thr"));
  else if (i === state.took && p.in_kon && inPlay) bd.appendChild(tag("взял карты", "took"));
  const role = i === state.attacker || i === state.defender ||
    i === state.took || i === state.thrower ||
    (state.phase === "first" && state.first_move && i === state.first_move.player);
  /* пробная плашка для замера высоты: учитываем и строку роли, и строку уровня */
  if (p.__probe_role) bd.appendChild(tag("защищается", "def"));
  if (!p.connected) bd.appendChild(tag("офлайн"));
  if (bd.children.length) d.appendChild(bd);

  if (i !== state.you) {
    const fan = document.createElement("div");
    fan.className = "fan";
    const shown = Math.min(p.hand_count, 8);
    for (let k = 0; k < shown; k++) {
      const img = document.createElement("img");
      img.src = "/static/cards/back.svg";
      img.alt = "";
      fan.appendChild(img);
    }
    if (p.hand_count > shown) {
      const c = document.createElement("span");
      c.className = "cnt";
      c.textContent = "×" + p.hand_count;
      fan.appendChild(c);
    }
    d.appendChild(fan);
  }
  seatEls.set(i, { sig, el: d });
  return d;
}

/* ---- стрелка захода: рисуется в объекте-сцене, координаты мест уже известны ---- */
function drawArrow(svg) {
  while (svg.firstChild) svg.removeChild(svg.firstChild);
  if (!state || state.finished) return;
  const ai = state.attacker, di = state.defender;
  if (ai == null || di == null || ai === di) return;
  /* на двоих стрелка не нужна: соперник один, его роль видна в плашке */
  if ((state.players || []).length <= 2) return;
  const sa = GEO.seats[ai], sd = GEO.seats[di];
  if (!sa || !sd) return;
  const A = { x: sa.x, y: sa.y }, D = { x: sd.x, y: sd.y };
  const dist = Math.hypot(D.x - A.x, D.y - A.y) || 1;
  const ux = (D.x - A.x) / dist, uy = (D.y - A.y) / dist;
  /* линия начинается у края своего места и заканчивается у края чужого */
  /* отступ от плашек маленький: у соседних мест просвет всего ~25 px,
     и стрелка должна занимать его почти целиком, иначе читается точкой */
  const tA = rayExit(sa.w / 2, sa.h / 2, ux, uy) + 3;
  const tD = rayExit(sd.w / 2, sd.h / 2, -ux, -uy) + 3;
  const p1 = { x: A.x + ux * tA, y: A.y + uy * tA };
  const p2 = { x: D.x - ux * tD, y: D.y - uy * tD };
  const gapPre = Math.hypot(p2.x - p1.x, p2.y - p1.y);
  if (gapPre < 14) return;

  const zone = GEO.zone;
  const inZone = (x, y) => x > zone.x - 6 && x < zone.x + zone.w + 6 &&
                           y > zone.y - 6 && y < zone.y + zone.h + 6;
  const mid = { x: (p1.x + p2.x) / 2, y: (p1.y + p2.y) / 2 };
  /* у соседних мест плашки почти соприкасаются: точку стрелки подталкиваем
     к центру стола, пока она не перестанет задевать плашки (та же середина
     между игроками, только сдвинутая внутрь кольца) */
  const need = Math.hypot(GEO.seatW, GEO.seatH) / 2 + 6;
  const ccx = GEO.w / 2, ccy = GEO.ringH / 2;
  let ax = mid.x, ay = mid.y;
  for (let i = 0; i < 14; i++) {
    const far = (sa && Math.hypot(ax - sa.x, ay - sa.y) >= need) &&
                (sd && Math.hypot(ax - sd.x, ay - sd.y) >= need);
    if (far) break;
    const vx = ccx - ax, vy = ccy - ay;
    const vl = Math.hypot(vx, vy) || 1;
    ax += (vx / vl) * 4;
    ay += (vy / vl) * 4;
  }

  const pts = [];
  const dir = { x: ux, y: uy };
  /* широкая короткая стрелка, только абрис: длина до 76 px, наконечник
     почти во всю длину, толщина линии — заметная */
  const mx = ax, my = ay;
  const overTable = inZone(mx, my);
  const gapLen = Math.hypot(p2.x - p1.x, p2.y - p1.y);
  /* длина подгоняется под просвет между местами, чтобы стрелка не уходила
     под плашки (слой places выше слоя marks) */
  /* +1/5 к длине и голова поуже (m07656) */
  const len = Math.min(91, Math.max(19, gapLen));
  const half = Math.max(7, Math.min(len / 2, gapLen / 2 - 1));
  pts.push({ x: mx - ux * half, y: my - uy * half },
           { x: mx + ux * half, y: my + uy * half });

  const tip = pts[pts.length - 1];
  /* в узкий просвет между соседними местами стрелка не влезает — рисуем уголок */
  if (gapLen < 46) {
    const a = Math.min(20, Math.max(9, gapLen * 0.55));
    const nx0 = -dir.y, ny0 = dir.x;
    const q = (k) => ({ x: tip.x - dir.x * a + nx0 * k * a, y: tip.y - dir.y * a + ny0 * k * a });
    const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    const pt = (v) => v.x.toFixed(1) + " " + v.y.toFixed(1);
    path.setAttribute("d", "M " + pt(q(1)) + " L " + pt(tip) + " L " + pt(q(-1)));
    path.setAttribute("fill", "none");
    path.setAttribute("stroke", "rgba(255,255,255,.5)");
    path.setAttribute("stroke-width", String(Math.max(2, Math.round(a * 0.3))));
    path.setAttribute("stroke-linejoin", "round");
    path.setAttribute("stroke-linecap", "round");
    svg.appendChild(path);
    return;
  }
  /* форма как в образце: пустотелый абрис — древко-прямоугольник и широкий
     треугольный наконечник, толстая равномерная линия */
  const L = Math.hypot(tip.x - pts[0].x, tip.y - pts[0].y);
  const hl = Math.round(L * 0.42);      // высота наконечника
  const hw = Math.round(L * 0.27);      // полуширина наконечника
  const st = Math.max(2, Math.round(L * 0.117));  // полуширина древка
  const nx = -dir.y, ny = dir.x;
  const back = { x: tip.x - dir.x * L, y: tip.y - dir.y * L };
  const hb = { x: tip.x - dir.x * hl, y: tip.y - dir.y * hl };   // основание головы
  const P = (b, k) => ({ x: b.x + nx * k, y: b.y + ny * k });
  const f = (q) => q.x.toFixed(1) + " " + q.y.toFixed(1);
  const g = document.createElementNS("http://www.w3.org/2000/svg", "path");
  const corners = [
    tip,
    P(hb, hw),
    P(hb, st),
    P(back, st),
    P(back, -st),
    P(hb, -st),
    P(hb, -hw),
  ];
  g.setAttribute("d", corners.map((q, i) => (i ? "L " : "M ") + f(q)).join(" ") + " Z");
  const paint = (el, color, width) => {
    el.setAttribute("fill", "none");
    el.setAttribute("stroke", color);
    el.setAttribute("stroke-width", String(width));
    el.setAttribute("stroke-linejoin", "round");
    el.setAttribute("stroke-linecap", "round");
    svg.appendChild(el);
  };
  if (overTable) {
    /* лёгкая тёмная подложка: белый абрис иначе теряется на белых картах */
    const shadow = g.cloneNode(false);
    paint(shadow, "rgba(6, 20, 14, .45)", Math.max(3, Math.round(L * 0.05) + 2));
  }
  paint(g, "rgba(255,255,255,.45)", Math.max(2, Math.round(L * 0.05)));
}

function renderScene() {
  const eng = sceneEngine();
  /* доска могла измениться без события resize: шапка перенеслась на вторую
     строку, подгрузился шрифт, открылась панель. Тогда пересчитываем сетку,
     иначе кольцо окажется выше доски и нижний ряд уедет за экран */
  const boardH = $("board").clientHeight;
  if (boardH > 0 && Math.abs(boardH - GEO.h) > 2) {
    computeGeo();
    applyGeo();
  }
  const objs = [];
  const ids = new Set();

  const add = (o) => { objs.push(o); ids.add(o.id); return o; };

  /* места */
  const n = state.players.length;
  const seats = layoutSeats(n, state.you);
  state.players.forEach((p, i) => {
    add({ id: "seat-" + i, kind: "el", el: seatElement(p, i), layer: "seats",
          x: seats[i].x, y: seats[i].y, anchor: "center", w: GEO.seatW, z: 1 });
  });

  /* младший козырь, определивший первый ход: показываем рядом с местом владельца */
  if (state.phase === "first" && state.first_move) {
    const who = state.first_move.player;
    const st = seats[who];
    if (st) {
      const fw = Math.round(GEO.cw * 0.62), fh = Math.round(GEO.ch * 0.62);
      /* карта — с внутренней стороны места, по направлению к центру кольца:
         так она стоит рядом с игроком и не накрывает ни его, ни край экрана */
      let dx = GEO.w / 2 - st.x, dy = GEO.ringH / 2 - st.y;
      const dist = Math.hypot(dx, dy) || 1;
      dx /= dist; dy /= dist;
      const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
      const fx = Math.round(clamp(st.x + dx * (st.w / 2 + fw / 2 + 6) - fw / 2, 4, GEO.w - fw - 4));
      const fy = Math.round(clamp(st.y + dy * (st.h / 2 + fh / 2 + 6) - fh / 2, 18, GEO.ringH - fh - 8));
      add({ id: "first-card", kind: "img", layer: "cards",
            src: cardFile(state.first_move.card), x: fx, y: fy, w: fw, h: fh,
            z: 940, cls: "first-card" });
      const labelY = dy >= 0 ? fy + fh + 4 : fy - 16;
      add({ id: "first-label", kind: "text", layer: "cards", text: "младший козырь",
            x: fx + fw / 2, y: labelY, w: fw + 60, h: 16, anchor: "center",
            z: 941, cls: "first-label" });
    }
  }

  /* стрелка захода */
  if (state.attacker != null && state.defender != null && state.attacker !== state.defender && state.phase !== "first") {
    /* стрелка читается поверх карт: короткие плечи она не задевает, а длинное
       (двое напротив друг друга) иначе уходило бы под стол */
    add({ id: "arrow", kind: "svg", layer: "marks", x: 0, y: 0, w: GEO.w, h: GEO.ringH,
          z: 10, draw: drawArrow });
  }

  /* стол: карта атаки и карта защиты — отдельные объекты, у каждой свой id */
  const myTurn = state.current === state.you;
  const canTake = myTurn && state.phase === "defend";
  const tgt = currentTarget();
  const place = tablePlace(state.table.length);
  /* карта, которой раньше не было на сцене, летит от места того, кто её бросил:
     у человека она уже нарисована в руке, у бота — в его месте */
  const seatFrom = (who) => {
    const st = GEO.seats[who == null ? state.attacker : who];
    if (!st) return null;
    return { x: st.x - place.pw / 2, y: st.y - place.ph / 2, w: place.pw, h: place.ph };
  };
  state.table.forEach((slot, i) => {
    const at = place.pos[i];
    const baseZ = 100 + i * 2;
    add({ id: "card-" + slot.attack.id, kind: "img", layer: "cards",
          src: cardFile(slot.attack), x: at.x, y: at.y, w: place.pw, h: place.ph,
          from: seatFrom(slot.by), z: baseZ, animate: REDUCED_MOTION ? 0 : 300,
          onClick: canTake && !slot.defense
            ? () => { target = slot.attack.id; sel.clear(); renderScene(); renderActions(); }
            : null,
          className: canTake && tgt === slot.attack.id ? "target" : "" });
    if (slot.defense) {
      add({ id: "card-" + slot.defense.id, kind: "img", layer: "cards",
            /* отбивающая карта ложится со сдвигом вниз-вправо: так видны
               достоинство и масть обеих карт пары */
            src: cardFile(slot.defense), x: at.x + Math.round(place.pw * 0.26),
            y: at.y + Math.round(place.ph * 0.14), w: place.pw, h: place.ph, angle: 8,
            from: seatFrom(state.defender),
            z: baseZ + 1, animate: REDUCED_MOTION ? 0 : 300 });
    }
    if (canTake && tgt === slot.attack.id && !slot.defense) {
      add({ id: "beat-" + slot.attack.id, kind: "text", layer: "cards", text: "Бейте",
            x: at.x + place.pw / 2, y: Math.max(12, at.y - 6), w: 64, h: 20,
            anchor: "center", z: 900, cls: "beat-mark" });
    }
  });

  /* рука: карты стоят вплотную, при нехватке места наезжают друг на друга */
  const list = state.hand.slice().sort(handCompare);
  /* на узком телефоне колода компактнее: освободившееся место уходит зазорам
     между картами в руке, чтобы по ним было легче попадать пальцем */
  const narrow = GEO.touch && !GEO.sideActions && GEO.w < 460;
  const pileW0 = Math.round(GEO.ch * (narrow ? 0.45 : 0.62));
  const pileH0 = Math.round(GEO.ch * (narrow ? 0.72 : 0.86));
  const sideW0 = GEO.sideActions ? Math.min(170, Math.round(GEO.w * 0.24)) : 0;
  /* козырь лежит боком под колодой и выглядывает влево на половину высоты карты */
  const overhang = Math.round(GEO.ch * (narrow ? 0.36 : 0.5));
  /* справа от кнопок действий колода не жмётся: в ландшафте там колонка кнопок */
  const deckX0 = GEO.w - sideW0 - pileW0 - (GEO.sideActions ? 34 : 10);
  const avail = Math.max(GEO.cw, deckX0 - overhang - GEO.gap * 2 - 8);
  /* зазор между картами: на узком телефоне он шире (легче попасть пальцем) */
  const handGapMax = (GEO.touch && GEO.w < 460) ? 9 : 5;
  const step = list.length > 1 ? Math.min(GEO.cw + handGapMax, (avail - GEO.cw) / (list.length - 1)) : 0;
  const total = GEO.cw + step * Math.max(0, list.length - 1);
  const x0 = (avail - total) / 2;
  const handY = GEO.ringH + GEO.gap + GEO.statusH + GEO.gap + GEO.labelH;
  /* добор: в этом состоянии кому-то пришли карты из колоды */
  const freshDraw = state.draw_seq !== drawnSeq && Array.isArray(state.draws) && state.draws.length > 0;
  /* очередь добора: карты вылетают из колоды по одной, чтобы было видно,
     сколько их и кому они достаются; все игроки идут в одной очереди */
  const DRAW_DUR = 520, DRAW_STEP = 220, DRAW_AFTER_FLIGHT = 430;
  /* добор начинается только после того, как карты прошлого хода улетели
     в отбой или к тому, кто их забрал: сначала сцена заканчивает тот полёт */
  const inNewScene = new Set([...(state.hand || []).map((c) => c.id)]);
  for (const sl of state.table || []) {
    if (sl.attack) inNewScene.add(sl.attack.id);
    if (sl.defense) inNewScene.add(sl.defense.id);
  }
  let leaving = false;
  for (const id of prevCardIds) if (!inNewScene.has(id)) { leaving = true; break; }
  const drawBase = leaving && !REDUCED_MOTION ? DRAW_AFTER_FLIGHT : 0;
  const drawPlan = [];
  if (freshDraw) {
    for (const d of state.draws) {
      for (let k = 0; k < d.count; k++) drawPlan.push({ player: d.player, n: k });
    }
  }
  const myStart = drawPlan.findIndex((x) => x.player === state.you);
  let myNew = 0;
  /* откуда появляется новая карта в руке: из колоды, если добрана,
     или из центра стола, если её только что забрали оттуда */
  const handFrom = (card) => {
    if (REDUCED_MOTION) return null;
    if (prevTableIds.has(card.id)) {
      return { x: GEO.w / 2 - GEO.cw / 2, y: GEO.ringH / 2 - GEO.ch / 2,
               w: GEO.cw, h: GEO.ch };
    }
    if (freshDraw && !prevHandIds.has(card.id)) {
      const slot = (myStart < 0 ? 0 : myStart) + myNew;
      myNew += 1;
      return { x: deckX0, y: handY, w: pileW0, h: pileH0,
               delay: drawBase + slot * DRAW_STEP };
    }
    return null;
  };
  const allowedRanks = allowedSelectRanks();
  const playable = (card) => {
    if (!myTurn) return false;
    if (state.phase === "attack" || state.phase === "throw") return allowedRanks.has(card.rank);
    if (state.phase === "defend") {
      const t = currentTarget();
      if (!t) return false;
      const opt = (state.legal.defend.options || []).find((o) => o.attack === t);
      return !!(opt && opt.cards.includes(card.id));
    }
    return false;
  };
  list.forEach((card, i) => {
    const ok = playable(card);
    const isTrump = card.suit === state.trump;
    const classes = [];
    if (isTrump) classes.push("trump");
    if (sel.has(card.id)) classes.push("selected");
    if (myTurn && !ok) classes.push("dim");
    const cx = 6 + x0 + i * step;
    const cy = handY - (sel.has(card.id) ? 12 : 0);
    const fr = handFrom(card);
    add({ id: "card-" + card.id, kind: "img", layer: "cards", src: cardFile(card),
          x: cx, y: cy, from: fr, delay: fr && fr.delay ? fr.delay : 0,
          w: GEO.cw, h: GEO.ch, z: 400 + i, angle: 0,
          animate: REDUCED_MOTION ? 0 : (fr && fr.delay != null ? DRAW_DUR : 260),
          className: classes.join(" "),
          onClick: () => onHandClick(card, ok) });
    /* козырь помечается отдельной золотой планкой под картой, с зазором */
    if (isTrump) {
      add({ id: "trumpsign-" + card.id, kind: "box", layer: "cards", cls: "trump-bar",
            x: cx + 6, y: cy + GEO.ch + GEO.barGap, w: GEO.cw - 12, h: 5, z: 399 + i,
            animate: REDUCED_MOTION ? 0 : 260 });
    }
  });

  /* колода: стопка, счётчик и козырная карта */
  const pileW = pileW0, pileH = pileH0;
  const sideW = sideW0;
  const deckX = deckX0;

  const deckY = handY;
  /* открытый козырь лежит боком под колодой: из-под стопки виден его левый край */
  const emptyDeck = state.deck_count <= 0;
  if (state.trump_card) {
    add({ id: "trump-card", kind: "img", layer: "cards", src: cardFile(state.trump_card),
          x: deckX, y: deckY + Math.round(pileH * 0.5),
          w: GEO.cw, h: GEO.ch, z: 48, angle: 90, anchor: "center",
          className: "", cls: "", alpha: emptyDeck ? 0.35 : 1 });
  }
  /* толщина колоды: несколько рубашек со сдвигом — сколько осталось, столько и «листов» */
  /* одна карта в колоде — это и есть открытый козырь: рубашку не рисуем вовсе */
  const thickness = Math.min(pileH * 0.34, Math.max(0, state.deck_count - 1) * 1.0);
  const layers = state.deck_count <= 0 ? 1
    : state.deck_count === 1 ? 0
    : Math.min(16, Math.max(1, Math.round(thickness / 1.4) + 1));
  const layerStep = layers > 1 ? thickness / (layers - 1) : 0;
  for (let li = 0; li < layers; li++) {
    const off = (layers - 1 - li) * layerStep;
    add({ id: li === layers - 1 ? "deck" : "deck-" + li, kind: "img", layer: "cards",
          src: "/static/cards/back.svg",
          x: deckX, y: deckY + off, w: pileW, h: pileH, z: 50 + li,
          alpha: emptyDeck ? 0.35 : 1 });
  }
  const badgeMaxX = GEO.w - sideW - 34;
  add({ id: "deck-count", kind: "text", layer: "cards", text: String(state.deck_count),
        x: Math.max(0, Math.min(badgeMaxX, deckX + pileW - 26)), y: Math.max(0, deckY - 9),
        w: 30, h: 20, z: 90,
        cls: "deck-badge" + (state.deck_count ? "" : " empty") });

  /* карты, которых больше нет в сцене, уводим коротким движением к тому,
     кто их забрал (отбой или рука), и убираем — без резкого исчезновения */
  const keep = new Set();
  /* кто забрал карты в руку: сервер говорит это полем took в новом состоянии;
     если никто не забирал — ход отбит, карты уходят в отбой (правый нижний угол) */
  const taker = state.took == null ? null : state.took;
  const sideW2 = GEO.sideActions ? Math.min(170, GEO.w * 0.24) : 0;
  for (const o of eng.objects.values()) {
    if (!o.id.startsWith("card-") || ids.has(o.id)) continue;
    keep.add(o.id);
    if (taker != null && GEO.seats[taker]) {
      const dest = GEO.seats[taker];
      eng.retire(o.id, { x: dest.x - o.w / 2, y: dest.y - o.h / 2, w: o.w, h: o.h },
        REDUCED_MOTION ? 0 : 320);
    } else {
      const tw = Math.round(o.w * 0.45), th = Math.round(o.h * 0.45);
      eng.retire(o.id, { x: GEO.w - sideW2 - 46 - tw / 2, y: GEO.h - 34 - th / 2,
                         w: tw, h: th, fade: true }, REDUCED_MOTION ? 0 : 380);
    }
  }

  eng.apply(objs, { keep: new Set([...keep, ...drawGhosts]) });

  /* добор у соперников: карт в их руке на сцене нет, поэтому показываем
     рубашки, летящие от колоды к месту игрока и тающие там */
  if (freshDraw && !REDUCED_MOTION) {
    drawPlan.forEach((step, idx) => {
      if (step.player === state.you) return;   /* свои карты уже летят в руку */
      const st = GEO.seats[step.player];
      if (!st) return;
      const gw = Math.round(GEO.cw * 0.6), gh = Math.round(GEO.ch * 0.6);
      const id = `draw-${state.draw_seq}-${step.player}-${step.n}`;
      drawGhosts.add(id);
      eng.set(id, { kind: "img", src: "/static/cards/back.svg", layer: "cards",
                    x: deckX0, y: handY, w: gw, h: gh, z: 700 });
      eng.retire(id, { x: st.x - gw / 2, y: st.y - gh / 2, w: gw, h: gh, fade: true },
        DRAW_DUR, drawBase + idx * DRAW_STEP);
    });
  }
  drawnSeq = state.draw_seq;
  renderPairlineLast();
}

/* стрелку перерисовываем в конце: места уже стоят */
function renderPairlineLast() {
  const o = ENGINE && ENGINE.objects.get("arrow");
  if (o) drawArrow(o.el);
}

/* рука сортируется по масти, затем по старшинству — в обратном порядке:
   слева старшие масти и старшие карты (Т → 2) */
function handCompare(a, b) {
  const sa = SUIT_ORDER.indexOf(a.suit), sb = SUIT_ORDER.indexOf(b.suit);
  if (sa !== sb) return sb - sa;
  return RANK_STRENGTH.indexOf(b.rank) - RANK_STRENGTH.indexOf(a.rank);
}

function allowedSelectRanks() {
  const l = state.legal || {};
  if (l.attack) return new Set(Object.keys(l.attack.ranks));
  if (l.throw) return new Set(Object.keys(l.throw.ranks));
  return new Set();
}

function sendAttack() {
  if (!sel.size) return;
  send({ type: "action", action: { type: "attack", cards: [...sel] } });
  setStatus("Ход отправлен");
  sel.clear();
  renderScene(); renderActions();
}

function sendThrow() {
  if (!sel.size) return;
  send({ type: "action", action: { type: "throw", cards: [...sel] } });
  setStatus("Карты подкинуты");
  sel.clear();
  renderScene(); renderActions();
}

/* Выбранная карта для защиты: одна карта из выбора, которая бьёт выбранную
   карту захода. Если выбор пуст или карта не бьёт — null. */
function selectedDefense() {
  const t = currentTarget();
  if (!t || state.phase !== "defend") return null;
  const opt = (state.legal.defend.options || []).find((o) => o.attack === t);
  if (!opt) return null;
  for (const id of sel) {
    if (opt.cards.includes(id)) return { attack: t, card: id };
  }
  return null;
}

function sendDefend() {
  const d = selectedDefense();
  if (!d) return;
  send({ type: "action", action: { type: "defend", attack: d.attack, card: d.card } });
  target = null; sel.clear();
  setStatus("Отбито");
  renderScene(); renderActions();
}

function onHandClick(card) {
  const myTurn = state.current === state.you;
  if (!myTurn) return;
  if (state.phase === "defend") {
    const t = currentTarget();
    if (!t) { setStatus("Сначала выберите карту захода на столе"); return; }
    const opt = (state.legal.defend.options || []).find((o) => o.attack === t);
    if (!opt || !opt.cards.includes(card.id)) {
      /* карта не бьёт выбранную: выбор не трогаем, только подсказываем */
      setStatus("Эта карта не бьёт выбранную");
      return;
    }
    /* один тап — один выбор: повторный тап по выбранной карте снимает выбор */
    if (sel.has(card.id)) { sel.clear(); setStatus(""); }
    else { sel.clear(); sel.add(card.id); setStatus("Нажмите «Покрыть», чтобы отбить этой картой"); }
    renderScene(); renderActions();
    return;
  }
  if (state.phase !== "attack" && state.phase !== "throw") return;
  const allowedRanks = allowedSelectRanks();
  if (!allowedRanks.has(card.rank)) return;
  const max = state.phase === "attack" ? state.legal.attack.max : state.legal.throw.max;
  if (sel.has(card.id)) {
    sel.delete(card.id);
    setStatus("");
  } else {
    if (sel.size >= max) { setStatus(`Можно выложить не больше ${max} карт`); return; }
    /* одно достоинство — только у захода; при подкидывании карты могут быть
       разных достоинств, если каждое есть на столе (кодекс, V.5) */
    if (state.phase === "attack") selectedRankCheck(card);
    sel.add(card.id);
  }
  renderScene(); renderActions();
}

function selectedRankCheck(card) {
  for (const id of sel) {
    const c = state.hand.find((h) => h.id === id);
    if (c && c.rank !== card.rank) { sel.clear(); break; }
  }
}

function renderActions() {
  const box = $("actions");
  box.innerHTML = "";
  const myTurn = state.current === state.you;
  if (!myTurn || state.finished) return;

  if (state.phase === "attack") {
    box.appendChild(btn(sel.size ? `Сходить (${sel.size})` : "Сходить", sendAttack, !sel.size, "primary"));
  } else if (state.phase === "defend") {
    box.appendChild(btn("Покрыть", sendDefend, !selectedDefense(), "primary"));
    box.appendChild(btn("Забрать карты", () => {
      target = null; sel.clear();
      send({ type: "action", action: { type: "take" } });
    }));
  } else if (state.phase === "throw") {
    box.appendChild(btn(sel.size ? `Подкинуть (${sel.size})` : "Подкинуть", sendThrow, !sel.size, "primary"));
    box.appendChild(btn("Пас", () => {
      sel.clear();
      send({ type: "action", action: { type: "pass" } });
      renderScene(); renderActions();
    }));
  }
}

function btn(label, fn, disabled, cls) {
  const b = document.createElement("button");
  b.textContent = label;
  b.onclick = fn;
  b.disabled = !!disabled;
  if (cls) b.className = cls;
  return b;
}

function renderLog() {
  const box = $("log");
  box.innerHTML = "";
  /* журнал всей партии (с уровнями ботов и сменой управления местом);
     старые серверы присылают только лог текущего кона */
  (state.game_log || state.log || []).forEach((line) => {
    const d = document.createElement("div");
    d.innerHTML = paintSuits(line);
    box.appendChild(d);
  });
  box.scrollTop = box.scrollHeight;
}

/* ============================ результат ============================ */
function renderResult(msg) {
  const names = lastPlayers.map((p) => p.name);
  let html = "<table><tr><th>Игрок</th><th>Очки</th><th>Баланс</th><th>Деньги</th></tr>";
  for (let i = 0; i < names.length; i++) {
    const bal = msg.balances[i], money = msg.money[i];
    const cls = money > 0 ? "pos" : money < 0 ? "neg" : "";
    html += `<tr><td>${escapeHtml(names[i])}</td><td>${msg.scores[i]}</td>
      <td class="${cls}">${fmt(bal)}</td><td class="${cls}">${fmtMoney(money)}</td></tr>`;
  }
  html += "</table>";
  /* таблица с очками/балансом дублирует «Итог партии» — в готовой партии её не показываем */
  $("result-body").innerHTML = (state && state.finished ? "" : html) + scoreTableHtml();
  $("result").classList.remove("hidden");
}

/* ---- итог только что закончившегося кона ---- */
function showRoundEnd(rec) {
  if (!rec) return;
  const names = state.players.map((p) => p.name);
  $("round-end-title").textContent = `Кон ${rec.round} из ${state.num_rounds} окончен`;
  let h = "";
  if (rec.durak != null) {
    const d = rec.durak;
    const pen = rec.bita[d] - rec.delta[d];
    const handPts = state.multiplier ? pen / state.multiplier : pen;
    h += `<div class="score-note">Дурак кона: <b>${escapeHtml(rec.durak_name || names[d])}</b> — ` +
         `карты на руке ${handPts} очк. × ${state.multiplier} = −${pen}</div>`;
    /* за эти карты начислен штраф — показываем их как есть */
    const dh = rec.durak_hand || [];
    if (dh.length) {
      h += '<div class="durak-hand">' + dh.map((c) =>
        `<img src="${cardFile(c)}" alt="${cardLabel(c)}" title="${cardLabel(c)}">`).join("") + "</div>";
    }
  } else {
    h += '<div class="score-note">Кон закончился ничьей — Дурака нет.</div>';
  }
  h += '<table class="score"><tr><th class="who">Игрок</th><th>Отбой, очк.</th>' +
       '<th>Итог кона</th><th class="tot">Общий счёт</th></tr>';
  names.forEach((nm, i) => {
    const me = i === state.you ? ' class="me"' : "";
    const dl = rec.delta[i];
    const tot = rec.scores[i];
    const cls = dl > 0 ? "val pos" : dl < 0 ? "val neg" : "val";
    h += `<tr${me}><td class="who">${escapeHtml(nm)}${i === state.you ? " (вы)" : ""}` +
         `${rec.durak === i ? ' <sup class="durak-mark" title="Дурак кона">Д</sup>' : ""}</td>` +
         `<td>${rec.bita[i]}</td><td class="${cls}">${dl > 0 ? "+" : ""}${dl}</td>` +
         `<td class="tot ${tot > 0 ? "pos" : tot < 0 ? "neg" : ""}">${tot > 0 ? "+" : ""}${tot}</td></tr>`;
  });
  h += "</table>";
  h += `<div class="score-note">Отбой — очки ваших отбитых карт (за кон). У Дурака из отбоя вычтен штраф ` +
       `за карты, оставшиеся на руке.</div>`;
  $("round-end-body").innerHTML = h;
  $("round-end").classList.remove("hidden");
}

/* ---- пауза между конами: подтверждение игроков и обратный отсчёт ---- */
let breakBase = 0, breakAt = 0, breakTick = 0;

function breakCanReady() {
  if (!state || state.phase !== "break") return false;
  const me = state.players[state.you];
  if (!me || me.is_bot) return false;
  return !(state.ready || []).includes(state.you);
}

function updateBreakUi() {
  const foot = $("round-end-foot");
  if (!state || state.phase !== "break") {
    if (breakTick) { clearInterval(breakTick); breakTick = 0; }
    foot.innerHTML = "";
    const modal = $("round-end");
    if (state && !state.finished && !modal.classList.contains("hidden")) modal.classList.add("hidden");
    return;
  }
  breakBase = state.break_left || 0;
  breakAt = performance.now();
  if (!breakTick) breakTick = setInterval(paintBreak, 500);
  paintBreak();
}

function paintBreak() {
  if (!state || state.phase !== "break") return;
  const foot = $("round-end-foot");
  const left = Math.max(0, Math.ceil(breakBase - (performance.now() - breakAt) / 1000));
  const wait = state.waiting || [];
  const mine = breakCanReady();
  const btnEl = $("round-end-close");
  btnEl.textContent = mine ? "Начать следующий кон" : "Ждём остальных…";
  btnEl.disabled = !mine;
  let h = wait.length
    ? `Ждём подтверждения: <b>${wait.map(escapeHtml).join(", ")}</b>`
    : "Все подтвердили — начинаем…";
  h += `<div class="break-timer">Следующий кон начнётся сам через ${left} с</div>`;
  foot.innerHTML = h;
}

function scoreTableHtml() {  if (!state || !state.round_results) return "";
  const names = state.players.map((p) => p.name);
  const rr = state.round_results;
  let h = '<table class="score"><tr><th class="who">Игрок</th>';
  for (let r = 0; r < state.num_rounds; r++) h += `<th>Кон ${r + 1}</th>`;
  h += "<th class=\"tot\">Итого</th></tr>";
  names.forEach((nm, i) => {
    const me = i === state.you ? " class=\"me\"" : "";
    h += `<tr${me}><td class="who">${escapeHtml(nm)}${i === state.you ? " (вы)" : ""}</td>`;
    for (let r = 0; r < state.num_rounds; r++) {
      const rec = rr[r];
      if (!rec) { h += '<td class="empty">—</td>'; continue; }
      const durak = rec.durak === i;
      const cls = ["val", rec.delta[i] > 0 ? "pos" : rec.delta[i] < 0 ? "neg" : "",
                   durak ? "durak" : ""].join(" ").trim();
      const title = `отбой: ${rec.bita[i]}` + (durak ? " · Дурак" : "");
      h += `<td class="${cls}" title="${title}">${rec.delta[i] > 0 ? "+" : ""}${rec.delta[i]}</td>`;
    }
    const tot = rr.length ? rr[rr.length - 1].scores[i] : 0;
    h += `<td class="tot ${tot > 0 ? "pos" : tot < 0 ? "neg" : ""}">${tot > 0 ? "+" : ""}${tot}</td></tr>`;
  });
  h += "</table>";
  const last = rr[rr.length - 1];
  if (last) {
    h += `<div class="score-note">Дурак кона отмечен красным; во всплывающей подсказке — очки отбоя.</div>`;
  }
  if (state.finished) {
    h += '<table class="score final"><tr><th class="who">Итог партии</th><th>Очки</th><th>Баланс</th><th>Деньги</th></tr>';
    names.forEach((nm, i) => {
      const bal = state.balances[i], money = state.money[i];
      const sc = state.scores ? state.scores[i] : ((state.players[i] || {}).score);
      const cls = money > 0 ? "pos" : money < 0 ? "neg" : "";
      h += `<tr><td class="who">${escapeHtml(nm)}</td><td>${sc}</td>` +
           `<td class="${cls}">${fmt(bal)}</td>` +
           `<td class="${cls}">${fmtMoney(money)}</td></tr>`;
    });
    h += "</table>";
  }
  return h;
}

function renderScoreTable() {
  const el = $("score-body");
  if (el) el.innerHTML = scoreTableHtml() || '<p class="hint">Партия ещё не начиналась.</p>';
}

function fmt(v) { return (Math.round(v * 100) / 100).toString(); }
function fmtMoney(v) { return (v > 0 ? "+" : "") + (Math.round(v * 100) / 100).toFixed(2); }

/* ============================ чат ============================ */
function appendChat(msg) {
  const box = $("chatlog");
  const d = document.createElement("div");
  d.innerHTML = `<span class="chan">${escapeHtml(msg.name)}:</span> ${escapeHtml(msg.text)}`;
  box.appendChild(d);
  box.scrollTop = box.scrollHeight;
}

/* ============================ утилиты ============================ */
function escapeHtml(s) { return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }

/* ============================ обработчики UI ============================ */
function on(id, ev, fn) { const el = $(id); if (el) el.addEventListener(ev, fn); }

async function loadVersion() {
  try {
    const r = await fetch("/api/health", { cache: "no-store" });
    const j = await r.json();
    const el = $("app-version");
    if (el && j.version) {
      el.textContent = "Версия " + j.version;
      el.title = "Версия приложения";
    }
  } catch (e) { /* версия не критична для игры */ }
}

function init() {
  const savedName = localStorage.getItem(NAME_KEY);
  if (savedName) $("name").value = savedName;
  $("name").addEventListener("change", () => localStorage.setItem(NAME_KEY, playerName()));
  loadVersion();

  /* ссылка из QR-кода: #room=CODE — подставляем код стола */
  const hashRoom = (location.hash.match(/room=([A-Za-z0-9]{4,16})/) || [])[1];
  if (hashRoom) {
    $("roomcode").value = hashRoom.toLowerCase();
    hashHint = "Код стола подставлен: впишите имя и нажмите «Войти»";
    setMenuMsg(hashHint);
    history.replaceState(null, "", location.pathname + location.search);
  }

  on("create", "click", () => {
    hashHint = "";
    localStorage.setItem(NAME_KEY, playerName());
    send({ type: "create_room", name: playerName(), room_name: playerName() + " — стол" });
  });
  on("join", "click", () => {
    hashHint = "";
    const code = $("roomcode").value.trim().toLowerCase();
    if (!code) return setMenuMsg("Введите код стола");
    localStorage.setItem(NAME_KEY, playerName());
    send({ type: "join_room", room: code, name: playerName() });
  });
  on("roomcode", "keydown", (e) => { if (e.key !== "Enter") return; $("join").click(); });
  on("addbot", "click", () => send({ type: "add_bot" }));
  on("start", "click", () => send({ type: "start_game" }));
  on("rematch", "click", () => { $("result").classList.add("hidden"); send({ type: "back_to_lobby" }); });
  on("score-btn", "click", () => { renderScoreTable(); $("score").classList.remove("hidden"); });
  on("room-code", "click", openJoinModal);
  on("join-modal-close", "click", () => $("join-modal").classList.add("hidden"));
  on("join-modal", "click", (e) => { if (e.target === $("join-modal")) $("join-modal").classList.add("hidden"); });
  on("score-close", "click", () => $("score").classList.add("hidden"));
  on("score", "click", (e) => { if (e.target === $("score")) $("score").classList.add("hidden"); });
  on("round-end-close", "click", () => {
    /* в паузе кнопка подтверждает следующий кон; после неё модалку закрываем сами,
       когда придёт состояние нового кона */
    if (breakCanReady()) {
      send({ type: "action", action: { type: "ready" } });
      $("round-end-close").disabled = true;
      $("round-end-close").textContent = "Ждём остальных…";
      return;
    }
    $("round-end").classList.add("hidden");
  });
  /* окно итогов кона НЕ закрывается тапом мимо: оно появляется в момент
     последнего действия, и такой тап случайно гасил его сразу же — закрыть
     можно только кнопкой */
  on("round-end", "click", (e) => { if (e.target === $("round-end")) e.stopPropagation(); });
  document.querySelectorAll(".help-open").forEach((b) => b.addEventListener("click", () => {
    $("help").classList.remove("hidden");
    $("help-body").scrollTop = 0;
  }));
  on("help-close", "click", () => $("help").classList.add("hidden"));
  on("help", "click", (e) => { if (e.target === $("help")) $("help").classList.add("hidden"); });
  /* Клавиатура: игра понимает ровно две клавиши — Enter в полях ввода (ввод кода стола,
     отправка сообщения в чат) и Escape (закрыть открытое окно). Всё остальное, включая
     служебные клавиши (PrintScreen, F1…F12, Insert, Win, меню и т. п.), игра не трогает:
     ни обработчиков, ни preventDefault для них нет. */
  const GAME_KEYS = new Set(["Enter", "Escape"]);
  document.addEventListener("keydown", (e) => {
    if (!GAME_KEYS.has(e.key)) return;
    if (e.key === "Escape") {
      $("help").classList.add("hidden");
      $("round-end").classList.add("hidden");
    }
  });
  window.addEventListener("resize", fitStage);
  window.addEventListener("orientationchange", () => requestAnimationFrame(fitStage));
  if (MOBILE_MQ.addEventListener) MOBILE_MQ.addEventListener("change", onLayoutModeChange);
  fitStage();
  applyTopbarLabels();
  updateFsBtn();
  on("fs-btn", "click", toggleFullscreen);

  applySide(localStorage.getItem(SIDE_KEY) === "1" ||
            (localStorage.getItem(SIDE_KEY) === null && isMobile()));
  on("side-toggle", "click", () => {
    const hidden = !$("game").classList.contains("journal-hidden");
    sideTouched = true;
    localStorage.setItem(SIDE_KEY, hidden ? "1" : "0");
    applySide(hidden);
    if (state && !$("board").classList.contains("hidden")) renderScene();
  });
  /* на телефоне свёрнутая панель не висит полоской поверх стола:
     её открывает кнопка в шапке */
  on("journal-open", "click", () => {
    /* повторный тап по «Журналу» закрывает панель */
    const open = !$("game").classList.contains("journal-hidden");
    const hidden = open;
    sideTouched = true;
    localStorage.setItem(SIDE_KEY, hidden ? "1" : "0");
    applySide(hidden);
    if (state && !$("board").classList.contains("hidden")) renderScene();
  });
  on("leave", "click", () => {
    localStorage.removeItem(ROOM_KEY); localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(ROOMNAME_KEY);
    curRoom = null; myToken = null; roomName = null; room = null; state = null;
    if (ws) ws.close();
    showScreen("menu"); setMenuMsg("Вы вышли из стола");
    setTimeout(connect, 300);
  });

  ["s-deck", "s-decks", "s-rounds", "s-mult", "s-price", "s-throw-mode"].forEach((id) =>
    on(id, "change", () => send({
      type: "set_settings",
      settings: {
        deck_size: +$("s-deck").value, num_decks: +$("s-decks").value,
        num_rounds: +$("s-rounds").value, multiplier: +$("s-mult").value, price: +$("s-price").value,
        throw_mode: $("s-throw-mode").value,
      },
    }))
  );

  document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((x) => x.classList.remove("active"));
    t.classList.add("active");
    $("log").classList.toggle("hidden", t.dataset.tab !== "log");
    $("chat-pane").classList.toggle("hidden", t.dataset.tab !== "chat");
  }));

  on("chatsend", "click", sendChat);
  on("chatinput", "keydown", (e) => { if (e.key !== "Enter") return; sendChat(); });

  setInterval(() => send({ type: "ping" }), 25000);
  connect();
}

function sendChat() {
  const inp = $("chatinput");
  const t = inp.value.trim();
  if (t) { send({ type: "chat", text: t }); inp.value = ""; }
}

init();
