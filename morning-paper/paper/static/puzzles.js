/* The daily crossword and the trivia questions. Progress is kept on this device
   (localStorage), keyed by the issue's date. No template literals here. */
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
      if (bar) {
      bar.addEventListener("mousedown", function (e) { e.preventDefault(); });
      bar.addEventListener("click", function () {
        if (!current) { if (inputs[0]) { inputs[0].focus(); } return; }
        dir = dir === "across" ? "down" : "across"; paint(); current.focus();
      });
    }
    clues.forEach(function (li) { li.classList.remove("cw-on"); });
      if (!current) { return; }
      var cells = wordFor(current, dir);
      if (cells.length < 2) { dir = dir === "across" ? "down" : "across"; cells = wordFor(current, dir); }
      cells.forEach(function (el) { el.parentNode.classList.add("cw-on"); });
      current.parentNode.classList.add("cw-cur");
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
        el.parentNode.classList.remove("cw-wrong");
        save();
        if (el.value) { step(1); }
        if (document.activeElement === el) { el.select(); }
        if (solved()) { msg.textContent = "Solved! Nicely done."; box.classList.add("cw-done"); }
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
        inputs.forEach(function (el) { el.value = el.dataset.a; el.parentNode.classList.remove("cw-wrong"); });
        msg.textContent = "Revealed.";
        save();
      } else if (act === "clear") {
        inputs.forEach(function (el) { el.value = ""; el.parentNode.classList.remove("cw-wrong"); });
        box.classList.remove("cw-done");
        msg.textContent = "";
        save();
      }
    });
    var saved = store(key);
    if (saved && saved.length === inputs.length) {
      inputs.forEach(function (el, i) { el.value = saved[i] || ""; });
      if (solved()) { msg.textContent = "Solved! Nicely done."; box.classList.add("cw-done"); }
    }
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
