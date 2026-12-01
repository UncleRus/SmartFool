/* ==========================================================================
   Движок стола: объекты с размером и абсолютной позицией.
   --------------------------------------------------------------------------
   Игра не расставляет DOM-элементы флексом — она описывает сцену: список
   объектов {id, kind, x, y, w, h, z, ...}. Движок держит по одному узлу на
   объект, ставит его по абсолютным координатам, анимирует изменения и сам
   разбирает нажатия по прямоугольникам (сверху вниз по z). Поэтому:
     • объект с тем же id — это тот же объект: карта, ушедшая из руки на стол,
       просто меняет координаты, а не пересоздаётся;
     • z-порядок задаётся номером объекта, а не порядком в DOM;
     • во время движения объект поднимается в отдельный верхний слой.

   Слои сцены снизу вверх (жёсткий контракт, менять только по решению):
     1) сукно стола — фон, объектами не является;
     2) marks — рисунки на сукне (пока это только стрелка захода);
     3) cards — объекты на столе и в руке;
     4) seats — плашки мест игроков.
   Слой задаётся через Engine#layer(name, zIndex), внутри слоя порядок — z.
   ========================================================================== */
(function (global) {
  "use strict";

  const EASE = {
    linear: (t) => t,
    out: (t) => 1 - Math.pow(1 - t, 3),
    inOut: (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2),
  };

  const SVG_NS = "http://www.w3.org/2000/svg";

  class Engine {
    constructor(root) {
      this.root = root;
      this.layers = new Map();
      this.objects = new Map();
      this.tweens = new Map();
      this.raf = 0;
      this.topZ = 5000;
      root.addEventListener("pointerdown", (e) => this._hit(e), true);
      window.addEventListener("resize", () => this._all().forEach((o) => this._place(o)));
    }

    /* ---- слои: обычные контейнеры с фиксированным z-index ---- */
    layer(name, z) {
      let l = this.layers.get(name);
      if (!l) {
        l = document.createElement("div");
        l.className = "e-layer e-layer-" + name;
        l.style.cssText =
          "position:absolute;left:0;top:0;width:100%;height:100%;" +
          "pointer-events:none;z-index:" + z;
        this.root.appendChild(l);
        this.layers.set(name, l);
      }
      return l;
    }

    _all() { return [...this.objects.values()]; }

    /* идут ли ещё анимации: экран «занят», новое состояние ждёт */
    busy() { return this.tweens.size > 0; }

    /* ---- создание узла под объект ---- */
    _create(o) {
      let el;
      if (o.kind === "img") {
        el = document.createElement("img");
        el.draggable = false;
        el.alt = "";
      } else if (o.kind === "svg") {
        el = document.createElementNS(SVG_NS, "svg");
        el.setAttribute("aria-hidden", "true");
      } else if (o.kind === "el") {
        el = o.el;
      } else {
        el = document.createElement("div");
      }
      el.classList.add("e-obj");
      el.style.position = "absolute";
      el.style.left = "0";
      el.style.top = "0";
      el.style.margin = "0";
      el.style.transformOrigin = "50% 50%";
      el.dataset.eid = o.id;
      const extra = o.className || o.cls;
      if (extra) el.className += " " + extra;
      return el;
    }

    /* ---- постановка объекта по его координатам ---- */
    _place(o) {
      const el = o.el;
      if (!el) return;
      if (o.w) el.style.width = typeof o.w === "number" ? o.w + "px" : o.w;
      if (o.h) el.style.height = typeof o.h === "number" ? o.h + "px" : o.h;
      if (o.kind === "svg") {
        el.setAttribute("width", o.w || 0);
        el.setAttribute("height", o.h || 0);
        el.setAttribute("viewBox", "0 0 " + (o.w || 1) + " " + (o.h || 1));
      }
      const w = o.w || el.offsetWidth || 0;
      const h = o.h || el.offsetHeight || 0;
      let x = o.x || 0, y = o.y || 0;
      if (o.anchor === "center") { x -= w / 2; y -= h / 2; }
      const rot = o.angle || 0;
      el.style.transform =
        "translate(" + x.toFixed(2) + "px," + y.toFixed(2) + "px)" +
        (rot ? " rotate(" + rot + "deg)" : "");
      /* пока объект летит, он идёт поверх всей сцены: иначе карта, летящая
         на стол, ныряет под уже лежащие пары */
      el.style.zIndex = String(o.flying ? this.topZ + (o.z || 0) : (o.z || 0));
      el.style.opacity = o.alpha == null ? "" : String(o.alpha);
      el.style.visibility = o.visible === false ? "hidden" : "visible";
      el.style.pointerEvents = o.onClick ? "auto" : "none";
      if (o.src && el.getAttribute("src") !== o.src) el.setAttribute("src", o.src);
      if (o.text != null && el.textContent !== o.text) el.textContent = o.text;
      if (o.cls != null || o.className != null) {
        el.className = "e-obj" + (o.className ? " " + o.className : "") + (o.cls ? " " + o.cls : "");
      }
      if (o.draw) o.draw(el);
    }

    /* ---- сцена: список объектов; всё, чего нет в списке, удаляется ---- */
    apply(list, opts) {
      const seen = new Set();
      for (const props of list) {
        seen.add(props.id);
        this.set(props.id, props);
      }
      const keep = opts && opts.keep instanceof Set ? opts.keep : null;
      for (const [id, o] of [...this.objects]) {
        if (!seen.has(id) && !(keep && keep.has(id))) this.remove(id);
      }
    }

    set(id, props) {
      let o = this.objects.get(id);
      if (!o) {
        const el = this._create(props);
        o = {
          id, el, kind: props.kind || "box", layer: props.layer || "play",
          x: props.x || 0, y: props.y || 0, w: props.w || 0, h: props.h || 0,
          z: props.z || 0, alpha: props.alpha, angle: props.angle || 0,
          anchor: props.anchor, visible: props.visible, onClick: props.onClick,
          className: props.className, src: props.src, text: props.text, draw: props.draw,
        };
        this.layer(o.layer, props.layerZ == null ? 3 : props.layerZ).appendChild(el);
        this.objects.set(id, o);
        /* карта бота появляется не из ниоткуда: её рисуют у места игрока,
           который её бросил, и она летит на своё место на столе */
        const fr = props.from, dur0 = props.animate == null ? 0 : props.animate;
        if (fr && dur0 > 0) {
          o.x = fr.x; o.y = fr.y;
          if (fr.w) o.w = fr.w;
          if (fr.h) o.h = fr.h;
          this._place(o);
          this.tweens.set(id, {
            t0: performance.now() + Math.max(0, props.delay || 0),
            dur: dur0, ease: EASE[props.ease || "out"],
            from: { x: o.x, y: o.y, w: o.w, h: o.h },
            to: { x: props.x || 0, y: props.y || 0, w: props.w || o.w, h: props.h || o.h }, o,
          });
          o.flying = true;
          o.el.style.zIndex = String(this.topZ + (o.z || 0));
          this._start();
          return o;
        }
        this._place(o);
        return o;
      }
      /* объект могли пересобрать (например, место игрока): меняем DOM-узел,
         иначе на сцене остаётся старое содержимое */
      if (props.el && props.el !== o.el) {
        const parent = o.el.parentNode;
        if (parent) parent.replaceChild(props.el, o.el);
        o.el = props.el;
        o.kind = props.kind || o.kind;
      }
      /* обновление: цель тянется во времени, если просили animate */
      const target = {
        x: props.x == null ? o.x : props.x,
        y: props.y == null ? o.y : props.y,
        w: props.w == null ? o.w : props.w,
        h: props.h == null ? o.h : props.h,
      };
      o.onClick = props.onClick;
      o.src = props.src == null ? o.src : props.src;
      o.text = props.text == null ? o.text : props.text;
      o.draw = props.draw == null ? o.draw : props.draw;
      if (props.className !== undefined) o.className = props.className;
      /* cls раньше затирался в undefined, и классы карты (target/selected/trump)
         оставались от прошлого состояния — теперь обновляем оба поля */
      if (props.cls !== undefined) o.cls = props.cls;
      /* слой и z обязаны обновляться: карта, улетевшая из руки на стол,
         иначе навсегда остаётся поверх стола и других карт */
      if (props.z != null) o.z = props.z;
      if (props.layer && props.layer !== o.layer) {
        const l = this.layer(props.layer, props.layerZ == null ? 3 : props.layerZ);
        if (o.el.parentNode !== l) l.appendChild(o.el);
        o.layer = props.layer;
      }
      /* угол не переносится со старой роли: карта, побывавшая отбоем (8°),
         не должна оставаться перекошенной в руке или на столе */
      o.angle = props.angle == null ? 0 : props.angle;
      o.alpha = props.alpha == null ? o.alpha : props.alpha;
      o.visible = props.visible == null ? o.visible : props.visible;
      o.anchor = props.anchor || o.anchor;

      const moved = Math.abs(target.x - o.x) > 0.5 || Math.abs(target.y - o.y) > 0.5 ||
                    Math.abs(target.w - o.w) > 0.5 || Math.abs(target.h - o.h) > 0.5;
      const dur = props.animate == null ? 0 : props.animate;
      if (moved && dur > 0) {
        this.tweens.set(id, {
          t0: performance.now() + Math.max(0, props.delay || 0),
          dur, ease: EASE[props.ease || "out"],
          from: { x: o.x, y: o.y, w: o.w, h: o.h }, to: target, o,
        });
        o.flying = true;
        o.el.style.zIndex = String(this.topZ + (o.z || 0));
        this._start();
      } else {
        Object.assign(o, target);
      }
      this._place(o);
      return o;
    }

    /* увести объект и убрать: карта, которую забрали в отбой, улетает к месту */
    retire(id, to, dur, delay) {
      const o = this.objects.get(id);
      if (!o) return;
      o.onClick = null;
      if (!dur) { this.remove(id); return; }
      this.tweens.set(id, {
        t0: performance.now() + Math.max(0, delay || 0), dur, ease: EASE.inOut,
        from: { x: o.x, y: o.y, w: o.w, h: o.h },
        to: { x: to.x, y: to.y, w: to.w, h: to.h },
        o, done: () => this.remove(id),
      });
      /* карты, уходящие в отбой, тают на ходу */
      if (to.fade && o.el && o.el.animate) {
        o.el.animate([{ opacity: 1 }, { opacity: 0 }],
          { duration: dur, easing: "ease-in", fill: "forwards" });
      }
      o.flying = true;
      o.el.style.zIndex = String(this.topZ - 1);
      this._start();
    }

    remove(id) {
      const o = this.objects.get(id);
      if (!o) return;
      this.tweens.delete(id);
      if (o.el && o.el.parentNode) o.el.parentNode.removeChild(o.el);
      this.objects.delete(id);
    }

    /* ---- анимации ---- */
    _start() {
      if (this.raf) return;
      const step = (now) => {
        this.raf = 0;
        let alive = false;
        for (const [id, tw] of [...this.tweens]) {
          /* отложенные анимации (очередь добора): объект ждёт своей очереди невидимым */
          if (now < tw.t0) {
            if (!tw.hidden) { tw.hidden = true; tw.o.el.style.opacity = "0"; }
            alive = true;
            continue;
          }
          if (tw.hidden) { tw.hidden = false; tw.o.el.style.opacity = ""; }
          const k = Math.max(0, Math.min(1, (now - tw.t0) / tw.dur));
          const e = tw.ease(k);
          const o = tw.o;
          o.x = tw.from.x + (tw.to.x - tw.from.x) * e;
          o.y = tw.from.y + (tw.to.y - tw.from.y) * e;
          o.w = tw.from.w + (tw.to.w - tw.from.w) * e;
          o.h = tw.from.h + (tw.to.h - tw.from.h) * e;
          this._place(o);
          if (k >= 1) {
            this.tweens.delete(id);
            o.flying = false;
            this._place(o);
            if (tw.done) tw.done();
          } else {
            alive = true;
          }
        }
        if (alive || this.tweens.size) this._start();
      };
      this.raf = requestAnimationFrame(step);
    }

    /* ---- нажатия: ищем верхний объект под точкой ---- */
    _hit(ev) {
      if (ev.button != null && ev.button > 0) return;
      const r = this.root.getBoundingClientRect();
      const px = ev.clientX - r.left, py = ev.clientY - r.top;
      const list = this._all()
        .filter((o) => o.onClick && o.visible !== false && o.el.style.visibility !== "hidden")
        .sort((a, b) => (b.z || 0) - (a.z || 0) || (b.flying ? 1 : 0) - (a.flying ? 1 : 0));
      for (const o of list) {
        const w = o.w || o.el.offsetWidth, h = o.h || o.el.offsetHeight;
        let x = o.x, y = o.y;
        if (o.anchor === "center") { x -= w / 2; y -= h / 2; }
        if (px >= x && px <= x + w && py >= y && py <= y + h) {
          ev.preventDefault();
          o.onClick(ev, o);
          return;
        }
      }
    }

    /* абсолютные координаты объекта в системе сцены (для проверок и стрелок) */
    rect(id) {
      const o = this.objects.get(id);
      if (!o) return null;
      const w = o.w || o.el.offsetWidth, h = o.h || o.el.offsetHeight;
      let x = o.x, y = o.y;
      if (o.anchor === "center") { x -= w / 2; y -= h / 2; }
      return { x, y, w, h };
    }

    clear() {
      this._all().forEach((o) => this.remove(o.id));
    }
  }

  global.Engine = Engine;
  global.ENGINE_EASE = EASE;
})(window);
