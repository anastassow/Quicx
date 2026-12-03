// Helpers every scene uses. Everything is a function of the scene's own time:
// footage time comes from the clip's segments, and every count or position is
// read from window.QX (assets/data.js) at that footage time.
(function () {
  const QX = window.QX;
  const U = {};

  U.fmt = (n) => Math.round(n).toLocaleString("en-US");

  // the 30 fps data frame of a footage at footage time tau (seconds)
  U.k = (name, tau) => {
    const f = QX.footage[name];
    return Math.max(0, Math.min(f.acc.length - 1, Math.floor(tau * f.dataFps + 1e-6)));
  };
  U.val = (name, key, tau) => QX.footage[name][key][U.k(name, tau)];
  U.anchor = (name, key, tau) => {
    const a = QX.footage[name].anchors[key];
    let k = U.k(name, tau);
    while (k > 0 && !a[k]) k--;
    return a[k] || [0, 0];
  };

  // segments [[t0, t1, tau0, rate], ...]: scene time -> footage time, as the clips play it
  U.tau = (segs, t) => {
    for (const s of segs) if (t < s[1]) return s[2] + Math.max(0, t - s[0]) * s[3];
    const s = segs[segs.length - 1];
    return s[2] + (s[1] - s[0]) * s[3];
  };

  // a pin: its dot sits on the anchor, the text box at (dx, dy) from it, a leader between
  U.buildPin = (el) => {
    const dx = parseFloat(el.dataset.dx), dy = parseFloat(el.dataset.dy);
    const lead = el.querySelector(".pin-lead");
    const len = Math.hypot(dx, dy) - 10;
    lead.style.width = len + "px";
    lead.style.transform = `rotate(${Math.atan2(dy, dx)}rad)`;
    const box = el.querySelector(".pin-box");
    box.style.left = dx + "px";
    box.style.top = dy + "px";
    box.style.transform = `translate(${dx < 0 ? "-100%" : "0"}, ${dy < 0 ? "-100%" : "0"})`;
  };
  U.place = (el, p, view) => {
    const v = view || { x: 0, y: 0, s: 1 };
    el.style.transform = `translate(${v.x + p[0] * v.s}px, ${v.y + p[1] * v.s}px)`;
  };
  // a pin arrives: the dot, then the leader drawing out, then the words
  U.pinIn = (tl, el, at) => {
    tl.fromTo(el, { opacity: 0 }, { opacity: 1, duration: 0.2, ease: "power2.out" }, at);
    tl.fromTo(el.querySelector(".pin-dot"), { scale: 0 }, { scale: 1, duration: 0.25, ease: "back.out(1.6)" }, at);
    tl.fromTo(el.querySelector(".pin-bar"), { scaleX: 0 }, { scaleX: 1, duration: 0.3, ease: "expo.out" }, at + 0.08);
    U.wordsIn(tl, el.querySelector(".pin-box"), at + 0.22);
  };

  // per word: blur 6 px -> 0 and opacity 0 -> 1 in 0.13 s, 0.067 s apart; then still
  U.split = (el) => {
    if (el.dataset.split) return el.querySelectorAll(".w");
    const walk = (node) => {
      for (const c of [...node.childNodes]) {
        if (c.nodeType === 3) {
          const frag = document.createDocumentFragment();
          c.textContent.split(/(\s+)/).forEach((part) => {
            if (!part) return;
            if (/^\s+$/.test(part)) frag.appendChild(document.createTextNode(part));
            else {
              const s = document.createElement("span");
              s.className = "w";
              s.textContent = part;
              frag.appendChild(s);
            }
          });
          node.replaceChild(frag, c);
        } else if (c.nodeType === 1 && !c.classList.contains("w")) walk(c);
      }
    };
    walk(el);
    el.dataset.split = "1";
    return el.querySelectorAll(".w");
  };
  U.wordsIn = (tl, el, at, gap = 0.067) => {
    const ws = U.split(el);
    tl.fromTo(ws, { opacity: 0, filter: "blur(6px)" },
      { opacity: 1, filter: "blur(0px)", duration: 0.13, ease: "power2.out", stagger: gap }, at);
    return at + ws.length * gap + 0.13;
  };
  U.wordsOut = (tl, el, at) => {
    const ws = U.split(el);
    tl.to(ws, { opacity: 0, filter: "blur(6px)", duration: 0.16, ease: "power2.in", stagger: 0.02 }, at);
  };
  // lines of real terminal output arrive one after another, as a terminal prints them
  U.linesIn = (tl, els, at, gap = 0.05) => {
    tl.fromTo(els, { opacity: 0 }, { opacity: 1, duration: 0.01, ease: "none", stagger: gap }, at);
    return at + els.length * gap;
  };

  // one driver tween per scene: render(t) on every seek
  U.drive = (tl, dur, render) => {
    const clock = { t: 0 };
    tl.to(clock, { t: dur, duration: dur, ease: "none", onUpdate: () => render(clock.t) }, 0);
    render(0);
  };

  // the runner's own lines for one test: its result line and its checks
  U.testLines = (title) => {
    const T = QX.terminal.map((l) => l[1]);
    const i = T.findIndex((l) => l.includes(title));
    const out = [T[i]];
    for (let j = i + 1; j < T.length && /^\s{6}/.test(T[j]); j++) out.push(T[j]);
    return out;
  };
  // fill a terminal box with lines; the result's "ok" in Quicx orange
  U.fillTerm = (box, lines) => {
    box.innerHTML = "";
    return lines.map((l) => {
      const d = document.createElement("div");
      const m = l.match(/^(.*\S)(\s+)(ok)(\s+[\d.]+ s)$/);
      if (m) {
        d.innerHTML = "";
        d.append(m[1] + m[2]);
        const ok = document.createElement("span");
        ok.className = "ok";
        ok.textContent = m[3];
        d.append(ok, m[4]);
      } else d.textContent = l || " ";
      box.appendChild(d);
      return d;
    });
  };

  window.QXU = U;
})();
