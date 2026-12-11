/* The Morning Ledger: page turns between the front page and the inside pages.
   The page peels up from its bottom-right corner, curls over, and lifts
   away to the left; coming back to the front page lays it down again.

   Runs on cross-document view transitions (Safari 18.2+, Chrome 126+).
   Other browsers, Reduce Motion and the e-ink style change pages instantly.
   No template literals here on purpose (scripts get pasted over SSH). */
(function () {
  var DURATION = 1150;
  var SAMPLES = 48;

  function still() {
    var root = document.documentElement;
    return root.classList.contains("eink") ||
      (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  }

  function ease(t) {  /* slow lift, steady pull, gentle landing */
    return t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2;
  }

  /* Keep the part of polygon pts where side(p) <= 0 (Sutherland-Hodgman). */
  function clip(pts, side) {
    var out = [];
    for (var i = 0; i < pts.length; i++) {
      var a = pts[i], b = pts[(i + 1) % pts.length];
      var sa = side(a), sb = side(b);
      if (sa <= 0) { out.push(a); }
      if ((sa < 0 && sb > 0) || (sa > 0 && sb < 0)) {
        var k = sa / (sa - sb);
        out.push([a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k]);
      }
    }
    return out;
  }

  function polygon(pts) {
    /* Same number of corners in every frame, so the browser can blend them. */
    if (!pts.length) { pts = [[0, 0]]; }
    while (pts.length < 6) { pts.push(pts[pts.length - 1]); }
    var s = [];
    for (var i = 0; i < pts.length; i++) {
      s.push(pts[i][0].toFixed(1) + "px " + pts[i][1].toFixed(1) + "px");
    }
    return "polygon(" + s.join(", ") + ")";
  }

  function frames(W, H, dark) {
    var rect = [[0, 0], [W, 0], [W, H], [0, H]];
    var page = [], flap = [];
    var back = dark ? ["#0f0e0c", "#3a352d", "#2a2621", "#1e1b17"] : ["#a8997a", "#f7f1e3", "#e6dcc5", "#d6c9ac"];
    for (var i = 0; i <= SAMPLES; i++) {
      var s = ease(i / SAMPLES);
      /* The fold starts as a diagonal across the corner and swings upright
         as the page is pulled over to the left. */
      var th = (54 - 46 * s) * Math.PI / 180;
      var nx = Math.cos(th), ny = Math.sin(th);
      var cmax = nx * W + ny * H;
      var c = cmax + (-60 - cmax) * s;
      var side = function (p) { return nx * p[0] + ny * p[1] - c; };
      var kept = clip(rect, side);
      var lifted = clip(rect, function (p) { return -side(p); });
      var flapPts = [];
      for (var j = 0; j < lifted.length; j++) {
        var p = lifted[j], d = 2 * side(p);
        flapPts.push([p[0] - d * nx, p[1] - d * ny]);
      }
      /* Shading across the back of the flap: dark in the crease, a highlight
         where it curls, then flatter paper toward the corner. */
      var a = Math.atan2(-nx, ny);
      var L = Math.abs(W * Math.sin(a)) + Math.abs(H * Math.cos(a));
      var f0 = nx * W / 2 + ny * H / 2 + L / 2 - c;
      var grad = "linear-gradient(" + (a * 180 / Math.PI).toFixed(2) + "deg, " +
        back[0] + " " + f0.toFixed(1) + "px, " +
        back[1] + " " + (f0 + 26).toFixed(1) + "px, " +
        back[2] + " " + (f0 + 90).toFixed(1) + "px, " +
        back[3] + " " + (f0 + 420).toFixed(1) + "px)";
      page.push({ clipPath: polygon(kept) });
      flap.push({ clipPath: polygon(flapPts), backgroundImage: grad });
    }
    return { page: page, flap: flap };
  }

  function peel(toFront) {
    var root = document.documentElement;
    var W = window.innerWidth, H = window.innerHeight;
    var f = frames(W, H, root.classList.contains("dark"));
    var page = f.page, flap = f.flap;
    if (toFront) { page = page.slice().reverse(); flap = flap.slice().reverse(); }
    var opts = { duration: DURATION, easing: "linear", fill: "both" };
    var who = toFront ? "::view-transition-new(root)" : "::view-transition-old(root)";
    root.animate(page, Object.assign({ pseudoElement: who }, opts));
    root.animate(flap, Object.assign({ pseudoElement: "::view-transition-image-pair(paper-flap)" }, opts));
  }

  /* Swipe (or the arrow keys) to turn from one section of the front page to
     the next with the same peel; on a story page, swipe right to go back. */
  function pages() {
    return Array.prototype.slice.call(document.querySelectorAll(".page > header.masthead, .page .section"));
  }

  function current(list) {
    var y = window.scrollY + 90, at = 0;
    for (var i = 0; i < list.length; i++) {
      if (list[i].getBoundingClientRect().top + window.scrollY <= y) { at = i; }
    }
    return at;
  }

  function turnTo(forward) {
    var root = document.documentElement;
    if (root.classList.contains("inside")) {
      if (!forward) {
        var back = document.querySelector(".story-nav a");
        if (back) { window.location.href = back.href; }
      }
      return;
    }
    var list = pages();
    if (!list.length) { return; }
    var i = current(list) + (forward ? 1 : -1);
    if (i < 0 || i >= list.length) { return; }
    var top = i === 0 ? 0 : Math.max(0, list[i].getBoundingClientRect().top + window.scrollY - 6);
    var go = function () { window.scrollTo(0, top); };
    if (!document.startViewTransition || still()) { go(); return; }
    root.classList.add(forward ? "vt-swipe-fwd" : "vt-swipe-back");
    var t = document.startViewTransition(go);
    var clean = function () { root.classList.remove("vt-swipe-fwd", "vt-swipe-back"); };
    t.ready.then(function () { peel(!forward); }, clean);
    t.finished.then(clean, clean);
  }

  var start = null;
  document.addEventListener("touchstart", function (e) {
    start = null;
    if (e.touches.length !== 1) { return; }
    var t = e.touches[0];
    var el = e.target;
    /* Leave the screen edges to the browser's own back gesture, and leave
       the crossword, charts and form fields alone. */
    if (t.clientX < 28 || t.clientX > window.innerWidth - 28) { return; }
    if (el.closest && el.closest("input, textarea, select, button, .cw-grid, .hc, .wx-table, .theme-toggle")) { return; }
    start = { x: t.clientX, y: t.clientY, at: Date.now() };
  }, { passive: true });
  document.addEventListener("touchend", function (e) {
    if (!start || !e.changedTouches.length) { return; }
    var t = e.changedTouches[0];
    var dx = t.clientX - start.x, dy = t.clientY - start.y, dt = Date.now() - start.at;
    start = null;
    if (dt > 700 || Math.abs(dx) < 70 || Math.abs(dx) < 2 * Math.abs(dy)) { return; }
    if (window.getSelection && String(window.getSelection())) { return; }
    turnTo(dx < 0);
  }, { passive: true });
  document.addEventListener("keydown", function (e) {
    if (e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) { return; }
    var tag = (e.target && e.target.tagName) || "";
    if (/INPUT|TEXTAREA|SELECT/.test(tag) || (e.target && e.target.isContentEditable)) { return; }
    if (e.key === "ArrowRight") { turnTo(true); }
    else if (e.key === "ArrowLeft") { turnTo(false); }
  });

  window.addEventListener("pagereveal", function (e) {
    if (!e.viewTransition) { return; }
    if (still()) { e.viewTransition.skipTransition(); return; }
    var toFront = document.documentElement.classList.contains("front");
    e.viewTransition.ready.then(function () { peel(toFront); }, function () {});
  });
})();
