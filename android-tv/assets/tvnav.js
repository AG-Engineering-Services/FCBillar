// Navegació amb el comandament de la tele: les fletxes salten a l'element
// clicable visible més proper en aquella direcció i OK hi fa clic.
// Cal perquè molts menús fan servir <div> o <li> amb un gestor de clic,
// que el navegador no considera enfocables i les fletxes se'ls salten.
(function () {
  if (window.__tvnav) return;
  window.__tvnav = true;

  var SELECTOR = 'a[href], button, input, select, textarea, summary, [tabindex], ' +
    '[role=button], [role=link], [role=menuitem], [role=option], [role=tab], ' +
    '[role=checkbox], [role=switch], [onclick]';

  var style = document.createElement('style');
  style.textContent =
    '.tvnav-focus{outline:4px solid #f59e0b !important;outline-offset:2px !important;' +
    'box-shadow:0 0 0 7px rgba(245,158,11,.35) !important;border-radius:6px}';
  (document.head || document.documentElement).appendChild(style);

  function scrollable(el) {
    var cs = getComputedStyle(el);
    return /(auto|scroll|hidden)/.test(cs.overflowY + cs.overflowX);
  }

  // Rectangle on l'element es pot veure: la pantalla, retallada per cada
  // contenidor amb scroll que el conté.
  function clipOf(el) {
    var c = { left: 0, top: 0, right: innerWidth, bottom: innerHeight };
    for (var a = el.parentElement; a && a !== document.body; a = a.parentElement) {
      if (!scrollable(a)) continue;
      var r = a.getBoundingClientRect();
      c = { left: Math.max(c.left, r.left), top: Math.max(c.top, r.top),
            right: Math.min(c.right, r.right), bottom: Math.min(c.bottom, r.bottom) };
    }
    return c;
  }

  function visible(el) {
    var r = el.getBoundingClientRect();
    if (r.width < 4 || r.height < 4) return false;
    var cs = getComputedStyle(el);
    if (cs.visibility === 'hidden' || cs.display === 'none' || parseFloat(cs.opacity) === 0) return false;
    if (el.disabled || el.getAttribute('aria-hidden') === 'true' || el.closest('[inert]')) return false;
    // Si es veu, ha de ser l'element de dalt de tot: així, amb un menú obert,
    // no es pot saltar als botons que queden tapats a sota. Si queda fora
    // perquè cal fer scroll (dins un menú llarg o a la pàgina), també val:
    // en arribar-hi, es fa scroll fins a ell.
    var x = r.left + r.width / 2, y = r.top + r.height / 2;
    var c = clipOf(el);
    if (c.right - c.left < 4 || c.bottom - c.top < 4) return false;
    if (x >= c.left && x < c.right && y >= c.top && y < c.bottom) {
      var hit = document.elementFromPoint(x, y);
      if (!hit || !(el === hit || el.contains(hit) || hit.contains(el))) return false;
    }
    return true;
  }

  // Un menú lateral obert (fix i gairebé de l'alçada de la pantalla) fa de
  // caixa: mentre el focus hi és, les fletxes no en surten.
  function panelOf(el) {
    for (var a = el; a && a !== document.body; a = a.parentElement) {
      var cs = getComputedStyle(a);
      if ((cs.position === 'fixed' || a.getAttribute('role') === 'dialog' || a.getAttribute('aria-modal') === 'true') &&
          a.getBoundingClientRect().height > innerHeight * 0.6) return a;
    }
    return null;
  }

  function clickable(el) {
    if (el.hasAttribute('data-tvnav')) return true;
    if (el.matches(SELECTOR)) return el.getAttribute('tabindex') !== '-1' || el.matches('[role]');
    return getComputedStyle(el).cursor === 'pointer' &&
      !(el.parentElement && getComputedStyle(el.parentElement).cursor === 'pointer');
  }

  function candidates() {
    var out = [], all = document.body.querySelectorAll('*');
    for (var i = 0; i < all.length; i++) {
      var el = all[i];
      if (clickable(el) && visible(el)) out.push(el);
    }
    // Si un element clicable en conté un altre, ens quedem amb el de dins.
    return out.filter(function (el) {
      return !out.some(function (o) { return o !== el && el.contains(o); });
    });
  }

  var current = null;

  function mark(el) {
    if (current) current.classList.remove('tvnav-focus');
    current = el;
    if (!el) return;
    if (!el.matches('a[href], button, input, select, textarea, summary, [tabindex]')) {
      el.setAttribute('tabindex', '-1');
      el.setAttribute('data-tvnav', '');
    }
    el.classList.add('tvnav-focus');
    el.focus({ preventScroll: true });
    el.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  }

  function best(dir) {
    var list = candidates();
    if (!list.length) return null;
    var from = current && document.contains(current) && visible(current) ? current : null;
    if (!from) {
      list.sort(function (a, b) {
        var ra = a.getBoundingClientRect(), rb = b.getBoundingClientRect();
        return (ra.top - rb.top) || (ra.left - rb.left);
      });
      return list[0];
    }
    var panel = panelOf(from);
    if (panel) {
      var inside = list.filter(function (el) { return panel.contains(el); });
      if (inside.length > 1) list = inside;
    }
    var c = from.getBoundingClientRect();
    var cx = c.left + c.width / 2, cy = c.top + c.height / 2;
    var pick = null, score = Infinity;
    list.forEach(function (el) {
      if (el === from) return;
      var r = el.getBoundingClientRect();
      var x = r.left + r.width / 2, y = r.top + r.height / 2;
      // side: distància lateral entre els dos elements (0 si se solapen),
      // perquè un botó petit a sota d'una opció ampla també compti com a "a sota".
      var main, side, hgap = Math.max(0, Math.max(r.left, c.left) - Math.min(r.right, c.right)),
          vgap = Math.max(0, Math.max(r.top, c.top) - Math.min(r.bottom, c.bottom));
      if (dir === 'down')  { if (r.top < c.bottom - 2 && y <= cy + 2) return; main = Math.max(0, r.top - c.bottom); side = hgap; }
      if (dir === 'up')    { if (r.bottom > c.top + 2 && y >= cy - 2) return; main = Math.max(0, c.top - r.bottom); side = hgap; }
      if (dir === 'right') { if (r.left < c.right - 2 && x <= cx + 2) return; main = Math.max(0, r.left - c.right); side = vgap; }
      if (dir === 'left')  { if (r.right > c.left + 2 && x >= cx - 2) return; main = Math.max(0, c.left - r.right); side = vgap; }
      side += (dir === 'up' || dir === 'down' ? Math.abs(r.left - c.left) : Math.abs(r.top - c.top)) * 0.05;
      var s = main + side * 2;
      if (s < score) { score = s; pick = el; }
    });
    return pick;
  }

  var DIRS = { ArrowDown: 'down', ArrowUp: 'up', ArrowLeft: 'left', ArrowRight: 'right' };

  window.addEventListener('keydown', function (e) {
    var t = e.target;
    var typing = t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName));
    var dir = DIRS[e.key];
    if (dir) {
      // Dins un camp de text, esquerra i dreta mouen el cursor del text.
      if (typing && (dir === 'left' || dir === 'right')) return;
      var next = best(dir);
      if (next) {
        e.preventDefault();
        e.stopPropagation();
        mark(next);
      }
      // Si no hi ha res en aquella direcció, la pàgina fa scroll com sempre.
      return;
    }
    if (e.key === 'Enter' && current && document.contains(current) && !typing &&
        !current.matches('a[href], button, summary')) {
      e.preventDefault();
      e.stopPropagation();
      current.click();
    }
  }, true);

  // Si és la web qui mou el focus (per exemple, en obrir un menú), es parteix
  // d'aquell element.
  document.addEventListener('focusin', function (e) {
    if (current && e.target !== current) current.classList.remove('tvnav-focus');
    if (e.target !== document.body) { current = e.target; current.classList.add('tvnav-focus'); }
  });
})();
