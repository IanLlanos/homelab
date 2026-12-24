/* The daily crossword and the trivia questions. Progress is kept on this device
   (localStorage), keyed by the issue's date. Two devices that enter the same
   code share one crossword grid through the server (paper/shared.py).
   No template literals here. */
(function () {
  function store(key, val) {
    try {
      if (val === undefined) { return JSON.parse(localStorage.getItem(key) || "null"); }
      localStorage.setItem(key, JSON.stringify(val));
    } catch (e) { return null; }
  }

  function crossword(box) {
    var key = "paperCw-" + box.getAttribute("data-date");
    var inputs = Array.prototype.slice.call(box.querySelectorAll(".cw-grid input"));
    var clues = Array.prototype.slice.call(box.querySelectorAll(".cw-clues li"));
    var msg = box.querySelector(".cw-msg");
    var bar = box.querySelector(".cw-bar");
    var at = {};
    inputs.forEach(function (el) { at[el.dataset.r + "," + el.dataset.c] = el; });
    var dir = "across";
    var current = null;
    var link = null;

    function cell(r, c) { return at[r + "," + c] || null; }
    function wordFor(el, d) {
      var r = +el.dataset.r, c = +el.dataset.c;
      var dr = d === "down" ? 1 : 0, dc = d === "across" ? 1 : 0;
      while (cell(r - dr, c - dc)) { r -= dr; c -= dc; }
      var cells = [];
      while (cell(r, c)) { cells.push(cell(r, c)); r += dr; c += dc; }
      return cells;
    }
    function clueFor(cells, d) {
      var first = cells[0];
      for (var i = 0; i < clues.length; i++) {
        var li = clues[i];
        if (li.dataset.d === d && li.dataset.r === first.dataset.r && li.dataset.c === first.dataset.c) { return li; }
      }
      return null;
    }
    function paint() {
      inputs.forEach(function (el) { el.parentNode.classList.remove("cw-on", "cw-cur"); });
      clues.forEach(function (li) { li.classList.remove("cw-on"); });
      if (!current) { return; }
      var cells = wordFor(current, dir);
      if (cells.length < 2) { dir = dir === "across" ? "down" : "across"; cells = wordFor(current, dir); }
      cells.forEach(function (el) { el.parentNode.classList.add("cw-on"); });
      current.parentNode.classList.add("cw-cur");
      if (link) { link.moved(); }
      var li = clueFor(cells, dir);
      if (li) {
        li.classList.add("cw-on");
        if (bar) {
          bar.querySelector("b").textContent = li.querySelector("b").textContent + (dir === "across" ? " Across" : " Down");
          bar.querySelector("span").textContent = li.textContent.replace(/^\s*\d+\s*/, "");
        }
        var list = li.parentNode.parentNode.parentNode;
        if (list.scrollHeight > list.clientHeight + 4) {
          var top = li.offsetTop - list.offsetTop, h = list.clientHeight;
          if (top < list.scrollTop || top > list.scrollTop + h - 40) { list.scrollTop = top - h / 3; }
        }
      }
    }
    function save() {
      store(key, inputs.map(function (el) { return el.value; }));
    }
    function solved() {
      return inputs.every(function (el) { return el.value.toUpperCase() === el.dataset.a; });
    }
    /* A letter changed here, or arrived from the other device. */
    function settle() {
      save();
      var done = solved();
      if (done && !box.classList.contains("cw-done")) {
        msg.textContent = link && link.on() ? "Solved together! Nicely done." : "Solved! Nicely done.";
      } else if (!done && box.classList.contains("cw-done")) { msg.textContent = ""; }
      box.classList.toggle("cw-done", done);
    }
    function edited(els) {
      els.forEach(function (el) { el.parentNode.classList.remove("cw-wrong", "cw-theirs"); });
      settle();
      if (link) { link.edited(els); }
    }
    function step(delta) {
      var cells = wordFor(current, dir);
      var i = cells.indexOf(current) + delta;
      if (i >= 0 && i < cells.length) { cells[i].focus(); }
    }

    inputs.forEach(function (el) {
      el.addEventListener("focus", function () { current = el; paint(); el.select(); });
      el.addEventListener("click", function () {
        if (current === el && document.activeElement === el && el.dataset.tapped) {
          dir = dir === "across" ? "down" : "across"; paint();
        }
        el.dataset.tapped = "1";
      });
      el.addEventListener("blur", function () { delete el.dataset.tapped; });
      el.addEventListener("input", function () {
        el.value = el.value.replace(/[^a-z]/gi, "").slice(-1).toUpperCase();
        edited([el]);
        if (el.value) { step(1); }
        if (document.activeElement === el) { el.select(); }
      });
      el.addEventListener("keydown", function (e) {
        if (e.key === "Backspace" && !el.value) { step(-1); e.preventDefault(); }
        else if (e.key === "ArrowRight") { dir = "across"; step(1); }
        else if (e.key === "ArrowLeft") { dir = "across"; step(-1); }
        else if (e.key === "ArrowDown") { dir = "down"; step(1); }
        else if (e.key === "ArrowUp") { dir = "down"; step(-1); }
      });
    });
    if (bar) {
      bar.addEventListener("mousedown", function (e) { e.preventDefault(); });
      bar.addEventListener("click", function () {
        if (!current) { if (inputs[0]) { inputs[0].focus(); } return; }
        dir = dir === "across" ? "down" : "across"; paint(); current.focus();
      });
    }
    clues.forEach(function (li) {
      li.addEventListener("click", function () {
        dir = li.dataset.d;
        var el = cell(li.dataset.r, li.dataset.c);
        if (el) { el.focus(); }
      });
    });
    box.querySelector(".cw-actions").addEventListener("click", function (e) {
      var act = e.target.getAttribute("data-act");
      if (!act) { return; }
      if (act !== "check" && link && link.on() && !link.sure(e.target)) { return; }
      if (act === "check") {
        var wrong = 0, blank = 0;
        inputs.forEach(function (el) {
          if (!el.value) { blank++; return; }
          var bad = el.value.toUpperCase() !== el.dataset.a;
          el.parentNode.classList.toggle("cw-wrong", bad);
          if (bad) { wrong++; }
        });
        msg.textContent = solved() ? "Solved! Nicely done." :
          (wrong ? wrong + (wrong === 1 ? " square is" : " squares are") + " wrong." : "So far, so good.") +
          (blank ? " " + blank + " to go." : "");
      } else if (act === "reveal") {
        var filled = inputs.filter(function (el) { return el.value !== el.dataset.a; });
        filled.forEach(function (el) { el.value = el.dataset.a; });
        edited(filled);
        msg.textContent = "Revealed.";
      } else if (act === "clear") {
        var used = inputs.filter(function (el) { return el.value; });
        used.forEach(function (el) { el.value = ""; });
        edited(used);
        msg.textContent = "";
      }
    });
    var saved = store(key);
    if (saved && saved.length === inputs.length) {
      inputs.forEach(function (el, i) { el.value = saved[i] || ""; });
      if (solved()) { msg.textContent = "Solved! Nicely done."; box.classList.add("cw-done"); }
    }
    if (window.EventSource && window.fetch && box.querySelector(".cw-share")) {
      link = shared(box, inputs, {
        spot: function () { return { at: current ? inputs.indexOf(current) : null, dir: dir }; },
        word: function (i, d) { return wordFor(inputs[i], d); },
        settle: settle
      });
    }
  }

  function randomId() {
    var s = "";
    while (s.length < 16) { s += Math.random().toString(36).slice(2); }
    return s.slice(0, 16);
  }

  /* One grid on several devices. "known" is what the server last said about
     each square; "mine" holds letters typed here that it hasn't confirmed yet,
     and those win on this screen until it answers. */
  function shared(box, inputs, board) {
    var date = box.getAttribute("data-date"), puzzle = box.getAttribute("data-puzzle");
    var panel = box.querySelector(".cw-share");
    var form = panel.querySelector(".cw-join"), linked = panel.querySelector(".cw-linked");
    var whoText = panel.querySelector(".cw-who"), note = panel.querySelector(".cw-share-msg");
    var me = store("paperCwMe");
    if (!me) { me = randomId(); store("paperCwMe", me); }
    var code = null, tab = null, known = {}, mine = {};
    var stream = null, online = false, heard = 0, wait = 0;
    var sending = false, sendTimer = null, retry = null, hideTimer = null, askTimer = null;

    function post(path, body) {
      return fetch("/api/crossword/" + path, {
        method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify(body)
      }).then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (d) { return { status: r.status, data: d }; });
      });
    }
    function mineKey() { return "paperCwMine-" + code + "-" + date; }
    function keep() { store(mineKey(), mine); }
    function rev(i) { return known[i] ? known[i][2] : 0; }

    function show(i) {
      var el = inputs[i], k = known[i], own = mine[i];
      var v = own ? own.v : (k ? k[0] : el.value);
      if (el.value !== v) {
        el.value = v;
        el.parentNode.classList.remove("cw-wrong");
        if (document.activeElement === el) { el.select(); }
      }
      el.parentNode.classList.toggle("cw-theirs", !own && !!k && !!v && k[1] !== me);
    }
    function learn(rows) {
      rows.forEach(function (row) {
        if (inputs[row[0]] && row[3] > rev(row[0])) { known[row[0]] = [row[1], row[2], row[3]]; }
      });
      rows.forEach(function (row) { if (inputs[row[0]]) { show(row[0]); } });
    }

    function here(pages) {
      inputs.forEach(function (el) { el.parentNode.classList.remove("cw-other", "cw-other-word"); });
      var others = {};
      pages.forEach(function (p) {
        if (p.who === me) { return; }
        others[p.who] = 1;
        if (p.at === null || !inputs[p.at]) { return; }
        board.word(p.at, p.dir).forEach(function (el) { el.parentNode.classList.add("cw-other-word"); });
        inputs[p.at].parentNode.classList.add("cw-other");
      });
      var n = Object.keys(others).length;
      whoText.textContent = n === 0 ? "Waiting for your partner." :
        n === 1 ? "Your partner is here, in blue." : n + " others are here, in blue.";
      whoText.classList.toggle("cw-here", n > 0);
    }
    function away() {
      online = false;
      here([]);
      whoText.textContent = "Not connected. Keep going, your letters will be sent when it's back.";
    }

    function send() {
      clearTimeout(sendTimer); sendTimer = null;
      if (!online || sending) { return; }
      var late = null, sent = {}, cells = [];
      Object.keys(mine).forEach(function (i) {
        var m = mine[i];
        if (late === null) { late = !!m.late; }
        if (cells.length >= 100 || !!m.late !== late) { return; }
        sent[i] = m;
        cells.push([+i, m.v, m.base]);
      });
      var spot = board.spot(), room = code, line = tab;
      sending = true;
      post(code + "/" + date, { who: me, tab: tab, cells: cells, late: !!late, at: spot.at, dir: spot.dir }).then(function (r) {
        sending = false;
        if (room !== code) { return; }
        if (r.status !== 200) { throw new Error("status " + r.status); }
        Object.keys(sent).forEach(function (i) { if (mine[i] === sent[i]) { delete mine[i]; } });
        keep();
        learn(r.data.cells);
        board.settle();
        if (!r.data.open && line === tab) { drop(); return; }
        if (Object.keys(mine).length) { send(); }
      }).catch(function () {
        sending = false;
        if (room !== code) { return; }
        Object.keys(sent).forEach(function (i) { sent[i].late = true; });
        keep();
        if (line === tab) { drop(); } else { soon(3000); }
      });
    }
    function soon(ms) { if (!sendTimer) { sendTimer = setTimeout(send, ms); } }

    function close() {
      if (stream) { stream.close(); stream = null; }
      clearTimeout(retry); retry = null;
      online = false;
    }
    function drop() {  /* the line went dead: try again, waiting a little longer each time */
      close();
      if (!code) { return; }
      away();
      wait = Math.min(wait ? wait * 2 : 1500, 30000);
      retry = setTimeout(connect, wait);
    }
    function why() {  /* EventSource doesn't say why it was refused, so ask */
      var room = code;
      post(code + "/" + date, { who: me, tab: tab }).then(function (r) {
        if (room !== code || online) { return; }
        if (r.status === 401) {
          note.textContent = "This device needs to sign in again. ";
          var a = document.createElement("a");
          a.href = "/login?next=" + encodeURIComponent(location.pathname);
          a.textContent = "Sign in";
          note.appendChild(a);
        } else if (r.status === 404) {
          note.textContent = "This code no longer works for today's puzzle. Unlink and get a new one.";
        }
      }).catch(function () {});
    }
    function connect() {
      close();
      if (!code) { return; }
      tab = randomId();
      heard = Date.now();
      var es = stream = new EventSource("/api/crossword/" + code + "/" + date + "/stream?who=" + me + "&tab=" + tab);
      es.onmessage = function (e) {
        if (es !== stream) { return; }
        heard = Date.now();
        var d = JSON.parse(e.data);
        if (d.type === "grid") { opened(d); }
        else if (d.type === "cells") { learn(d.cells); board.settle(); }
        else if (d.type === "here") { here(d.pages); }
      };
      es.onerror = function () {
        if (es !== stream) { return; }
        drop();
        why();
      };
    }
    function opened(d) {
      if (puzzle && d.puzzle !== puzzle) {
        close();
        whoText.textContent = "";
        note.textContent = "This puzzle was reprinted. Reload the page to join in.";
        return;
      }
      online = true; wait = 0; note.textContent = "";
      known = {};
      d.cells.forEach(function (row) { known[row[0]] = [row[1], row[2], row[3]]; });
      inputs.forEach(function (el, i) {
        /* Letters filled in here before linking go into squares nobody has touched. */
        if (!known[i] && !mine[i] && el.value) { mine[i] = { v: el.value, base: 0, late: true }; }
        show(i);
      });
      keep();
      board.settle();
      send();
    }

    function face() {
      form.hidden = !!code;
      linked.hidden = !code;
      panel.querySelector(".cw-code").textContent = code || "";
    }
    function begin(c) {
      code = c;
      store("paperCwCode", c);
      mine = store(mineKey()) || {};
      known = {};
      note.textContent = "";
      whoText.textContent = "Connecting.";
      face();
      connect();
    }
    function unlink() {
      close();
      clearTimeout(sendTimer); sendTimer = null;
      here([]);
      inputs.forEach(function (el) { el.parentNode.classList.remove("cw-theirs"); });
      code = null; mine = {}; known = {}; wait = 0;
      store("paperCwCode", null);
      note.textContent = "";
      face();
    }
    function ask(path, body, missing) {
      note.textContent = "";
      post(path, body).then(function (r) {
        if (r.status === 200) { form.reset(); begin(r.data.code); }
        else if (r.status === 404) { note.textContent = missing; }
        else if (r.status === 401) { note.textContent = "Please reload the page and sign in again."; }
        else { note.textContent = "That didn't work. Try again in a moment."; }
      }).catch(function () { note.textContent = "Can't reach the paper right now."; });
    }

    panel.addEventListener("click", function (e) {
      var act = e.target.getAttribute("data-share");
      if (act === "start") { ask("start", {}, ""); }
      else if (act === "stop") { unlink(); }
    });
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var typed = form.elements.code.value.replace(/[^a-z]/gi, "");
      if (!typed) { note.textContent = "Type your partner's code first."; return; }
      ask("join", { code: typed }, "No puzzle has that code. Check it with your partner.");
    });
    document.addEventListener("visibilitychange", function () {
      clearTimeout(hideTimer);
      if (document.hidden) { hideTimer = setTimeout(close, 30000); }
      else if (code && (!online || Date.now() - heard > 40000)) { wait = 0; connect(); }
    });
    window.addEventListener("online", function () { if (code && !online) { wait = 0; connect(); } });
    window.addEventListener("pagehide", close);
    window.addEventListener("pageshow", function (e) { if (e.persisted && code) { connect(); } });
    setInterval(function () {
      if (!code || !stream || document.hidden) { return; }
      if (Date.now() - heard > 40000) { drop(); } else { soon(0); }
    }, 25000);

    panel.hidden = false;
    face();
    var before = store("paperCwCode");
    if (before) { begin(before); }

    return {
      on: function () { return !!code; },
      moved: function () { if (online) { soon(150); } },
      edited: function (els) {
        if (!code) { return; }
        els.forEach(function (el) {
          var i = inputs.indexOf(el), old = mine[i];
          mine[i] = { v: el.value, base: old && old.late ? old.base : rev(i), late: !online };
        });
        keep();
        if (online) { clearTimeout(sendTimer); sendTimer = null; soon(40); }
      },
      /* Reveal and Clear change your partner's grid too, so they take two taps. */
      sure: function (button) {
        if (!online) { note.textContent = "Reconnect first: that would change your partner's grid too."; return false; }
        if (button.dataset.armed) {
          clearTimeout(askTimer);
          button.textContent = button.dataset.armed;
          delete button.dataset.armed;
          return true;
        }
        var label = button.textContent;
        button.dataset.armed = label;
        button.textContent = label + " for both?";
        askTimer = setTimeout(function () {
          if (button.dataset.armed) { button.textContent = label; delete button.dataset.armed; }
        }, 4000);
        return false;
      }
    };
  }

  function trivia(box) {
    var key = "paperTv-" + box.getAttribute("data-date");
    var buttons = Array.prototype.slice.call(box.querySelectorAll(".tv-choices button"));
    var msg = box.querySelector(".tv-msg");
    function answer(i) {
      var picked = buttons[i];
      buttons.forEach(function (b) {
        b.disabled = true;
        if (b.dataset.right) { b.classList.add("tv-right"); }
      });
      if (!picked.dataset.right) { picked.classList.add("tv-wrong"); }
      msg.textContent = picked.dataset.right ? "Correct!" : "Not quite. The answer is marked.";
      store(key, i);
    }
    buttons.forEach(function (b, i) { b.addEventListener("click", function () { answer(i); }); });
    var saved = store(key);
    if (typeof saved === "number" && buttons[saved]) { answer(saved); }
  }

  Array.prototype.forEach.call(document.querySelectorAll(".pz-cross"), crossword);
  Array.prototype.forEach.call(document.querySelectorAll(".tv-item"), trivia);
})();
