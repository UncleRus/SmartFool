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
let lastPlayers = [];
let sel = new Set();
let target = null;

/* ============================ связь ============================ */
function connect() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  ws = new WebSocket(`${proto}://${location.host}/ws`);

  ws.onopen = () => {
    if (curRoom && myToken) send({ type: "join_room", room: curRoom, token: myToken, name: playerName() });
    else setMenuMsg("");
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
      state = msg;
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
  $("seatring").innerHTML = "";

  const s = room.settings;
  $("s-deck").value = s.deck_size; $("s-decks").value = s.num_decks;
  $("s-rounds").value = s.num_rounds; $("s-mult").value = s.multiplier;
  $("s-price").value = s.price;

  const host = room.players.find((p) => p.is_host);
  const iAmHost = host && host.sid === mySid;
  $("lobby-hint").textContent = iAmHost ? "(вы ведущий)" : "";
  $("addbot").disabled = !iAmHost;
  $("start").disabled = !iAmHost || room.players.length < 2;
  document.querySelectorAll(".settings-grid input, .settings-grid select").forEach((el) => (el.disabled = !iAmHost));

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
    if (iAmHost) {
      const acts = document.createElement("div");
      acts.className = "seat-actions";
      const tb = document.createElement("button");
      tb.textContent = p.is_bot ? "Сделать человеком" : "Бот";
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

function tag(text, cls) {
  const s = document.createElement("span");
  s.className = "tag " + (cls || "");
  s.textContent = "· " + text;
  return s;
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

function cardRects() {
  const map = new Map();
  document.querySelectorAll("img[data-id]").forEach((el) => {
    if (el.closest("#deck-pile")) return;   /* у козыря своя трансформация (поворот) */
    const box = boxOf(el);
    if (box) map.set(el.dataset.id, box);
  });
  return map;
}

/* откуда карта прилетела: из колоды или из места того, кто её выложил */
function sourceBox(el) {
  if (el.closest("#table")) {
    /* автор карты: заход — атакующий, подкидывание — тот, кто подкинул.
       Сервер присылает его в поле by; иначе падаем на атакующего/защищающегося. */
    const raw = el.dataset.by;
    const known = raw !== undefined && raw !== "";
    const seat = known ? Number(raw)
      : el.classList.contains("card-def") ? state.defender : state.attacker;
    if (seat != null && !Number.isNaN(seat)) {
      const r = boxOf(document.querySelector(`#seatring .pseat[data-i="${seat}"]`));
      if (r) return r;
    }
  }
  return boxOf($("deck-pile")) || boxOf($("deck-zone"));
}

/* Карта ложится на сукно: пока она летит, её пара уходит под остальные пары,
   чтобы кроющая карта не перекрывала уже отбитые карты соседей. Внутри своей
   пары она остаётся поверх карты атаки. */
function liftUnderPair(pair) {
  const table = $("table");
  if (!table) return;
  [...table.children].forEach((p) => { p.style.zIndex = p === pair ? "1" : "2"; });
}

function dropPairLift() {
  if (document.querySelector("#table img.flying")) return;   /* ещё летят другие */
  const table = $("table");
  if (!table) return;
  [...table.children].forEach((p) => { p.style.zIndex = ""; });
}

/* Полёт считается синхронно, в той же задаче, где обновлён DOM: если отложить
   запуск хотя бы на кадр, браузер успевает показать карту на новом месте, и
   вместо полёта видно «моргание» (карта сразу на столе, потом прыжок назад). */
function animateCards(before) {
  /* прошлые полёты снимаем, чтобы замерить чистую раскладку нового состояния */
  document.getAnimations().forEach((a) => { if (a.durakFlight) a.cancel(); });
  if (REDUCED_MOTION) return;
  const k = STAGE_SCALE || 1;
  let fresh = 0;
  document.querySelectorAll("img[data-id]").forEach((el) => {
    if (el.closest("#deck-pile")) return;
    const now = boxOf(el);
    if (!now) return;
    const prev = before.get(el.dataset.id);
    let from = null, delay = 0;
    if (prev) {
      const dx = prev.cx - now.cx, dy = prev.cy - now.cy;
      if (Math.abs(dx) < 1 && Math.abs(dy) < 1 && Math.abs(prev.w / now.w - 1) < 0.02) return;
      from = { box: prev, o: 1 };
    } else {
      /* карты на экране не было: она приходит из колоды или от игрока */
      const src = sourceBox(el);
      if (!src) return;
      if (el.closest("#table")) fresh += 1;
      from = { box: src, o: 0 };
      delay = el.closest("#table") ? 0 : Math.min(260, fresh * 45);
    }
    const rot = el.classList.contains("card-def") ? " rotate(12deg)" : "";
    const pair = el.closest("#table .pair");
    el.classList.add("flying");
    if (pair) liftUnderPair(pair);
    const a = el.animate([
      { transform: `translate(${((from.box.cx - now.cx) / k).toFixed(1)}px, ` +
                   `${((from.box.cy - now.cy) / k).toFixed(1)}px) ` +
                   `scale(${(from.box.w / now.w).toFixed(3)}) rotate(0deg)`,
        opacity: from.o },
      { transform: `rotate(0deg)` + rot, opacity: 1 },
    ], { duration: prev ? 280 : 380, delay, easing: "cubic-bezier(.22,.75,.3,1)",
         fill: "backwards" });
    a.durakFlight = true;
    a.onfinish = a.oncancel = () => {
      el.classList.remove("flying");
      dropPairLift();
    };
  });
}

/* ============================ игра ============================ */
function renderState() {
  /* где карты видны сейчас (в том числе посреди полёта) — оттуда и полетят */
  const before = cardRects();
  $("lobby").classList.add("hidden");
  $("board").classList.remove("hidden");
  $("score-btn").classList.remove("hidden");
  ["round-info", "trump-pill", "deck-pill"].forEach((id) => $(id).classList.remove("hidden"));
  lastPlayers = state.players;

  $("room-title").textContent = room ? room.name : (roomName || "Стол");
  const rc = $("room-code");
  const code = room ? room.id : curRoom;
  if (code) { rc.textContent = "код: " + code; rc.classList.remove("hidden"); }
  else { rc.textContent = ""; rc.classList.add("hidden"); }
  $("round-info").textContent = `Кон ${state.round_no}/${state.num_rounds}`;
  $("trump-pill").innerHTML = "Козырь: " + suitSpan(state.trump);
  $("deck-pill").textContent = `В колоде: ${state.deck_count}`;

  renderSeats();
  renderDeck();
  renderTable();
  renderHand();
  renderActions();
  renderLog();
  animateCards(before);
}

/* ---- кто на кого ходит: короткая стрелка между соседними местами ---- */
function rayExit(hw, hh, ux, uy) {
  return Math.min(hw / Math.max(Math.abs(ux), 1e-6), hh / Math.max(Math.abs(uy), 1e-6));
}

/* подгоняем сцену под окно: игра масштабируется целиком */
function fitStage() {
  const s = Math.min(window.innerWidth / STAGE_W, window.innerHeight / STAGE_H);
  STAGE_SCALE = s > 0 ? s : 1;
  const stage = $("stage");
  if (stage) stage.style.transform = `scale(${STAGE_SCALE.toFixed(4)})`;
  requestAnimationFrame(renderPairline);
}

function renderPairline() {
  const svg = $("pairline");
  if (!svg) return;
  svg.innerHTML = "";
  if (!state || state.finished) return;
  const ai = state.attacker, di = state.defender;
  if (ai == null || di == null || ai === di) return;
  const ringRect = $("ring").getBoundingClientRect();
  /* координаты внутри сцены: она может быть отмасштабирована целиком, поэтому делим на масштаб */
  const k = STAGE_SCALE || 1;
  const box = (el) => {
    const b = el.getBoundingClientRect();
    return { left: (b.left - ringRect.left) / k, top: (b.top - ringRect.top) / k,
             width: b.width / k, height: b.height / k };
  };
  const ring = { left: 0, top: 0, width: ringRect.width / k, height: ringRect.height / k };
  const ea = document.querySelector(`#seatring .pseat[data-i="${ai}"]`);
  const ed = document.querySelector(`#seatring .pseat[data-i="${di}"]`);
  if (!ea || !ed) return;
  const ra = box(ea), rd = box(ed);
  const C = { x: ring.width / 2, y: ring.height / 2 };
  const A = { x: ra.left - ring.left + ra.width / 2, y: ra.top - ring.top + ra.height / 2 };
  const D = { x: rd.left - ring.left + rd.width / 2, y: rd.top - ring.top + rd.height / 2 };
  const dist = Math.hypot(D.x - A.x, D.y - A.y) || 1;
  const ux = (D.x - A.x) / dist, uy = (D.y - A.y) / dist;
  const f = (pt) => pt.x.toFixed(1) + " " + pt.y.toFixed(1);

  /* прямая широкая стрелка по центру промежутка между местами: ничего лишнего не рисуем */
  const tA = rayExit(ra.width / 2, ra.height / 2, ux, uy) + 3;
  const tD = rayExit(rd.width / 2, rd.height / 2, -ux, -uy) + 3;
  const p1 = { x: A.x + ux * tA, y: A.y + uy * tA };
  const p2 = { x: D.x - ux * tD, y: D.y - uy * tD };
  const gap = Math.max(14, Math.hypot(p2.x - p1.x, p2.y - p1.y));
  const L = Math.max(18, Math.min(150, gap - 18));
  const mx = (p1.x + p2.x) / 2, my = (p1.y + p2.y) / 2;
  const nx = -uy, ny = ux;
  const w = Math.max(7, Math.min(15, L * 0.14));       /* полуширина древка */
  const hl = Math.max(18, Math.min(48, L * 0.42));     /* длина наконечника */
  const hw = w * 1.95;                                  /* полуширина наконечника */
  /* стрелка нарисована на сукне и не двигается: карты стола просто лежат поверх неё */
  const tip = { x: mx + ux * L / 2, y: my + uy * L / 2 };
  const tail = { x: mx - ux * L / 2, y: my - uy * L / 2 };
  /* силуэт: широкое древко и крупный наконечник */
  const P = (lx, ly) => ({ x: tail.x + ux * lx + nx * ly, y: tail.y + uy * lx + ny * ly });
  const pts = [P(0, -w), P(L - hl, -w), P(L - hl, -hw), P(L, 0), P(L - hl, hw), P(L - hl, w), P(0, w)];
  const d = `M ${pts.map(f).join(" L ")} Z`;

  const NS = "http://www.w3.org/2000/svg";
  const add = (tag, attrs) => {
    const el = document.createElementNS(NS, tag);
    for (const k in attrs) el.setAttribute(k, attrs[k]);
    svg.appendChild(el);
  };
  /* только контур: стрелка как будто прочерчена по сукну, без заливки */
  let outline = d;
  if (L < 44) {
    /* в тесном промежутке между соседними местами стрелка не читается — рисуем «галочку» */
    const hc = Math.max(7, Math.min(12, L * 0.55));
    outline = `M ${f(P(0, -hc))} L ${f(P(L * 0.8, 0))} L ${f(P(0, hc))}`;
  }
  add("path", { d: outline, fill: "none", stroke: "#e8bd57", "stroke-width": 2.2,
                "stroke-linejoin": "round", "stroke-linecap": "round", opacity: 0.95 });
}

/* ---- игроки по кругу ---- */
function seatPositions(n, you) {
  const pos = [];
  for (let i = 0; i < n; i++) {
    const th = (2 * Math.PI * ((i - you + n) % n)) / n;
    pos[i] = { x: 50 - 42 * Math.sin(th), y: 50 + 36 * Math.cos(th) };
  }
  return pos;
}

function tagEl(text, cls) {
  const s = document.createElement("span");
  s.className = "pbadge" + (cls ? " " + cls : "");
  s.textContent = text;
  return s;
}

function renderSeats() {
  const box = $("seatring");
  box.innerHTML = "";
  const n = state.players.length;
  const pos = seatPositions(n, state.you);
  state.players.forEach((p, i) => {
    const d = document.createElement("div");
    d.className = "pseat";
    d.dataset.i = String(i);
    d.style.left = pos[i].x + "%";
    d.style.top = pos[i].y + "%";
    if (i === state.you) d.classList.add("me");
    if (i === state.current && !state.finished) d.classList.add("turn");
    if (i === state.attacker && !state.finished) d.classList.add("atk");
    if (i === state.defender && !state.finished) d.classList.add("def");
    if (!p.in_kon) d.classList.add("out");

    const name = document.createElement("div");
    name.className = "pname";
    name.textContent = p.name + (i === state.you ? " (вы)" : "");
    d.appendChild(name);

    const meta = document.createElement("div");
    meta.className = "pmeta";
    meta.textContent = `карт: ${p.hand_count} · отбой: ${p.bita_count} очк.`;
    d.appendChild(meta);
    const meta2 = document.createElement("div");
    meta2.className = "pmeta";
    meta2.textContent = `счёт: ${p.score} очк.`;
    d.appendChild(meta2);

    const bd = document.createElement("div");
    if (!p.in_kon) bd.appendChild(tagEl("вышел из кона"));
    if (i === state.attacker && p.in_kon && !state.finished) bd.appendChild(tagEl("заходит", "atk"));
    if (i === state.defender && p.in_kon && !state.finished) bd.appendChild(tagEl("защищается", "def"));
    if (p.is_bot) bd.appendChild(tagEl("бот"));
    if (!p.connected) bd.appendChild(tagEl("офлайн"));
    if (bd.children.length) d.appendChild(bd);

    // рука соперника — рубашками вверх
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
    box.appendChild(d);
  });
  requestAnimationFrame(renderPairline);
}

/* ---- колода и козырь ---- */
function renderDeck() {
  const pile = $("deck-pile");
  pile.innerHTML = "";
  pile.classList.toggle("solo", state.deck_count === 0);
  if (state.trump_card) pile.appendChild(cardImg(state.trump_card, "trump"));
  /* толщина стопки пропорциональна числу карт в колоде (одна картинка на карту) */
  const total = Math.max(1, (state.deck_size || 36) * (state.num_decks || 1));
  const n = state.deck_count;
  const thick = 8 * (n / total);             // px при полной колоде — 8
  const step = n > 1 ? thick / (n - 1) : 0;
  for (let i = 0; i < n; i++) {
    const img = document.createElement("img");
    img.className = "back";
    img.src = "/static/cards/back.svg";
    img.alt = "";
    img.style.transform = `translate(${(i * step).toFixed(2)}px, ${(-i * step).toFixed(2)}px)`;
    pile.appendChild(img);
  }
  $("deck-zone").classList.toggle("empty", state.deck_count === 0);
  /* подпись в две строки: так блок колоды узкий и не отнимает место у руки */
  let label = `Колода: ${state.deck_count}`;
  if (state.trump_card) {
    const tc = suitSpan(state.trump) + rankRu(state.trump_card.rank);
    if (state.deck_count === 0 && state.trump_owner != null) {
      const o = state.players[state.trump_owner];
      label = `Козырь: ${tc}<br>у ${escapeHtml(o ? o.name : "?")}`;
    } else {
      label = `Козырь: ${tc}<br>Колода: ${state.deck_count}`;
    }
  }
  $("deck-label").innerHTML = label;
}

/* ---- указатель «кто на кого ходит» ---- */

/* карта захода, которую сейчас отбиваем: явный выбор игрока либо первая неотбитая */
function currentTarget() {
  if (!state || state.phase !== "defend") return null;
  const open = state.table.filter((s) => !s.defense).map((s) => s.attack.id);
  if (target && open.includes(target)) return target;
  return open.length ? open[0] : null;
}

function renderTable() {
  const box = $("table");
  box.innerHTML = "";
  /* стол не переносится: карты ужимаются, когда пар много (до 6) */
  const slots = state.table.length;
  const w = slots >= 6 ? 62 : slots >= 5 ? 70 : slots >= 4 ? 78 : 92;
  box.style.setProperty("--card-w", w + "px");
  box.style.setProperty("--card-h", Math.round(w * 1.5) + "px");
  const myTurn = state.current === state.you;
  const canTake = myTurn && state.phase === "defend";
  const tgt = currentTarget();
  state.table.forEach((slot) => {
    const pair = document.createElement("div");
    pair.className = "pair";
    const atk = cardImg(slot.attack, "card-atk");
    /* кто выложил карту — чтобы анимация летела от его места, а не от атакующего */
    if (slot.by != null) atk.dataset.by = slot.by;
    pair.appendChild(atk);
    if (slot.defense) {
      const def = cardImg(slot.defense, "card-def");
      def.dataset.by = state.defender;
      pair.appendChild(def);
    }
    else {
      pair.classList.add("uncovered");
      if (canTake) {
        pair.onclick = () => { target = slot.attack.id; sel.clear(); renderTable(); renderHand(); renderActions(); };
      }
    }
    if (canTake && tgt === slot.attack.id) {
      pair.classList.add("target");
      if (canTake && !slot.defense) {
        const mark = document.createElement("div");
        mark.className = "beat-mark";
        mark.textContent = "бейте";
        pair.appendChild(mark);
      }
    }
    box.appendChild(pair);
  });
  setStatus(statusLine());
}

function statusLine() {
  if (state.finished) return "Партия завершена";
  const me = state.players[state.you];
  if (me && me.is_bot) return "Ваше место под управлением бота — ходы делает компьютер";
  if (state.phase === "break") {
    const wait = state.waiting || [];
    return wait.length
      ? `Кон окончен. Следующий — после подтверждения: ${wait.join(", ")}`
      : "Кон окончен. Начинаем следующий…";
  }
  const p = state.players[state.current];
  if (!p) return "";
  const you = state.current === state.you;
  const phase = state.phase;
  const act = phase === "attack" ? ["заходите", "заходит"] : phase === "defend" ? ["защищаетесь", "защищается"] : phase === "throw" ? ["подкидываете", "подкидывает"] : ["", ""];
  const turn = you ? `Ваш ход: вы ${act[0]}` : `${p.name} ${act[1]}`;
  const a = state.players[state.attacker], d = state.players[state.defender];
  const duo = a && d && state.attacker !== state.defender ? `${a.name} → ${d.name}` : "";
  return duo ? `${duo}: ${turn}` : turn;
}

function renderHand() {
  const box = $("hand");
  box.innerHTML = "";
  const myTurn = state.current === state.you;
  const phase = state.phase;
  $("hand-label").textContent = `Ваша рука — ${state.hand.length} карт`;
  const allowedRanks = allowedSelectRanks();
  const playable = (card) => {
    if (!myTurn) return false;
    if (phase === "attack" || phase === "throw") return allowedRanks.has(card.rank);
    if (phase === "defend") {
      const t = currentTarget();
      if (!t) return false;
      const opt = (state.legal.defend.options || []).find((o) => o.attack === t);
      return !!(opt && opt.cards.includes(card.id));
    }
    return false;
  };
  state.hand.slice().sort(handCompare).forEach((card) => {
    const ok = playable(card);
    const img = cardImg(card);
    if (sel.has(card.id)) img.classList.add("selected");
    if (myTurn && !ok) img.classList.add("dim");
    img.onclick = () => onHandClick(card, ok);
    const wrap = document.createElement("div");
    wrap.className = "hcard" + (card.suit === state.trump ? " trump" : "") +
      (sel.has(card.id) ? " selected" : "");
    wrap.appendChild(img);
    box.appendChild(wrap);
  });
  /* карты не влезли в строку — наезжают друг на друга ровно настолько, насколько нужно.
     Считаем сразу, без requestAnimationFrame: карта должна получить окончательные
     координаты до замера полёта, иначе анимация начнётся из «неправильной» точки. */
  const cards = [...box.children];
  cards.forEach((c) => { c.style.marginLeft = ""; });
  box.style.gap = "4px";
  if (cards.length >= 2) {
    const gap = 4;
    const widths = cards.map((c) => c.getBoundingClientRect().width);
    const total = widths.reduce((s2, w) => s2 + w, 0) + gap * (cards.length - 1);
    const avail = box.clientWidth;
    if (total > avail) {
      box.style.gap = "0px";
      /* наезд не больше, чем позволяет видеть краешек карты (индекс достоинства) */
      const maxOverlap = Math.max(10, widths[0] - 16);
      const overlap = Math.min(maxOverlap, (total - gap * (cards.length - 1) - avail) / (cards.length - 1));
      cards.forEach((c, i) => { if (i) c.style.marginLeft = `-${overlap.toFixed(1)}px`; });
    }
  }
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

function onHandClick(card, playable) {
  const myTurn = state.current === state.you;
  if (!myTurn) return;
  if (state.phase === "defend") {
    const t = currentTarget();
    if (!t) { setStatus("Сначала выберите карту захода на столе"); return; }
    const opt = (state.legal.defend.options || []).find((o) => o.attack === t);
    if (!opt || !opt.cards.includes(card.id)) { setStatus("Эта карта не бьёт выбранную"); return; }
    send({ type: "action", action: { type: "defend", attack: t, card: card.id } });
    target = null; sel.clear();
    return;
  }
  if (!playable) return;
  const max = state.phase === "attack" ? state.legal.attack.max : state.legal.throw.max;
  if (sel.has(card.id)) { sel.delete(card.id); }
  else {
    if (sel.size >= max) { setStatus(`Можно выложить не больше ${max} карт`); return; }
    /* один достоинство — только у захода; при подкидывании карты могут быть
       разных достоинств, если каждое есть на столе (кодекс, V.5) */
    if (state.phase === "attack") selectedRankCheck(card);
    sel.add(card.id);
  }
  renderHand(); renderActions();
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
    box.appendChild(btn(sel.size ? `Сходить (${sel.size})` : "Сходить", () => {
      if (!sel.size) return;
      send({ type: "action", action: { type: "attack", cards: [...sel] } });
      sel.clear();
    }, !sel.size, "primary"));
  } else if (state.phase === "defend") {
    box.appendChild(btn("Забрать карты", () => { target = null; send({ type: "action", action: { type: "take" } }); }));
  } else if (state.phase === "throw") {
    box.appendChild(btn(sel.size ? `Подкинуть (${sel.size})` : "Подкинуть", () => {
      if (!sel.size) return;
      send({ type: "action", action: { type: "throw", cards: [...sel] } });
      sel.clear();
    }, !sel.size, "primary"));
    box.appendChild(btn("Пас", () => { send({ type: "action", action: { type: "pass" } }); }));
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
  (state.log || []).forEach((line) => {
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
  $("result-body").innerHTML = html + scoreTableHtml();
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

function init() {
  const savedName = localStorage.getItem(NAME_KEY);
  if (savedName) $("name").value = savedName;
  $("name").addEventListener("change", () => localStorage.setItem(NAME_KEY, playerName()));

  on("create", "click", () => {
    localStorage.setItem(NAME_KEY, playerName());
    send({ type: "create_room", name: playerName(), room_name: playerName() + " — стол" });
  });
  on("join", "click", () => {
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
  on("round-end", "click", (e) => { if (e.target === $("round-end")) $("round-end").classList.add("hidden"); });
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
  fitStage();

  /* журнал/чат можно свернуть: остаётся узкая полоска с кнопкой */
  const applySide = (hidden) => {
    $("game").classList.toggle("journal-hidden", hidden);
    $("side-toggle").textContent = hidden ? "Журнал" : "⟩";
    $("side-toggle").title = hidden ? "Показать журнал и чат" : "Свернуть панель";
  };
  applySide(localStorage.getItem(SIDE_KEY) === "1");
  on("side-toggle", "click", () => {
    const hidden = !$("game").classList.contains("journal-hidden");
    localStorage.setItem(SIDE_KEY, hidden ? "1" : "0");
    applySide(hidden);
    requestAnimationFrame(renderPairline);
  });
  on("leave", "click", () => {
    localStorage.removeItem(ROOM_KEY); localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(ROOMNAME_KEY);
    curRoom = null; myToken = null; roomName = null; room = null; state = null;
    if (ws) ws.close();
    showScreen("menu"); setMenuMsg("Вы вышли из стола");
    setTimeout(connect, 300);
  });

  ["s-deck", "s-decks", "s-rounds", "s-mult", "s-price"].forEach((id) =>
    on(id, "change", () => send({
      type: "set_settings",
      settings: {
        deck_size: +$("s-deck").value, num_decks: +$("s-decks").value,
        num_rounds: +$("s-rounds").value, multiplier: +$("s-mult").value, price: +$("s-price").value,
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
