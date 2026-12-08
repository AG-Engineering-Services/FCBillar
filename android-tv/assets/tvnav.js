// Navegació amb el comandament de la tele: les fletxes salten a l'element
// clicable visible més proper en aquella direcció i OK hi fa clic.
// Cal perquè molts menús fan servir <div> o <li> amb un gestor de clic,
// que el navegador no considera enfocables i les fletxes se'ls salten.
//
// La mateixa funció s'instal·la a la pàgina i a cada <iframe> de la mateixa
// web (per exemple, Billar en directe), i el focus passa d'un a l'altre.
//
// La web el carrega sola quan l'obre el navegador d'una tele (src/app.html),
// i l'app d'Android TV també.
//
// L'original és a la web dels clubs (CBBanyoles: static/tv/tvnav.js) i l'app
// d'Android TV el carrega d'allà, així que els canvis arriben a la tele amb
// cada desplegament. L'APK en porta una còpia (FCBillar:
// android-tv/assets/tvnav.js) per si no el pot baixar: copieu-hi els canvis
// quan es publiqui una versió nova de l'APK.
(function () {
  var SELECTOR = 'a[href], button, input, select, textarea, summary, [tabindex], ' +
    '[role=button], [role=link], [role=menuitem], [role=option], [role=tab], ' +
    '[role=checkbox], [role=switch], [onclick], iframe';
  var NATIVE = 'a[href], button, input, select, textarea, summary, iframe, [tabindex]';
  var BACK_KEYS = { 461: true, 10009: true };
  var DIRS = { ArrowDown: 'down', ArrowUp: 'up', ArrowLeft: 'left', ArrowRight: 'right' };

  function install(win, parentApi, frameEl) {
    var doc;
    try { doc = win.document; } catch (e) { return null; }  // una altra web: no s'hi pot entrar
    if (!doc || !doc.documentElement) return null;
    if (win.__tvnav) return win.__tvnav;

    var style = doc.createElement('style');
    style.textContent =
      '.tvnav-focus{outline:4px solid #f59e0b !important;outline-offset:2px !important;' +
      'box-shadow:0 0 0 7px rgba(245,158,11,.35) !important;border-radius:6px}' +
      // Billar en directe: a la tele, el mosaic de vídeos ocupa tota la pantalla.
      'body[data-active-tab="players"] .app-header,body[data-active-tab="players"] .app-footer,' +
      'body[data-active-tab="players"] .hard-refresh-btn{display:none !important}' +
      'body[data-active-tab="players"] #video-container{position:fixed !important;inset:0 !important;' +
      'height:100vh !important;grid-auto-rows:1fr !important;gap:2px !important;z-index:10 !important;background:#000 !important}' +
      'body[data-active-tab="players"] .video-wrapper{aspect-ratio:auto !important;height:100% !important}' +
      'body[data-active-tab="players"] .go-live-btn{z-index:20 !important}' +
      // Amb dos vídeos o més, cada reproductor es dibuixa a 2/3 de la mida i
      // s'amplia: YouTube tria la qualitat per la mida del reproductor i
      // envia vídeo de menys resolució, que la Mi Box descodifica amb menys
      // esforç.
      'body.tvnav-light[data-active-tab="players"] .video-wrapper iframe{width:66.667% !important;' +
      'height:66.667% !important;transform:scale(1.5);transform-origin:0 0}' +
      // L'iframe que conté el mosaic tapa també el botó Sortir de la pàgina de fora.
      '.tvnav-full{position:fixed !important;inset:0 !important;width:100vw !important;' +
      'height:100vh !important;z-index:2147483647 !important}';
    (doc.head || doc.documentElement).appendChild(style);

    function css(el) { return win.getComputedStyle(el); }

    function scrollable(el) {
      var cs = css(el);
      return /(auto|scroll|hidden)/.test(cs.overflowY + cs.overflowX);
    }

    // Rectangle on l'element es pot veure: la finestra, retallada per cada
    // contenidor amb scroll que el conté.
    function clipOf(el) {
      var c = { left: 0, top: 0, right: win.innerWidth, bottom: win.innerHeight };
      for (var a = el.parentElement; a && a !== doc.body; a = a.parentElement) {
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
      var cs = css(el);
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
        var hit = doc.elementFromPoint(x, y);
        if (!hit || !(el === hit || el.contains(hit) || hit.contains(el))) return false;
        return true;
      }
      return reachable(el, r);
    }

    // Un element fora de la vista compta només si s'hi pot arribar fent
    // scroll: dins un contenidor que fa scroll, o a la pàgina si no és dins
    // d'una caixa fixa. Un menú tancat que s'amaga desplaçat fora de la
    // pantalla no hi arriba mai.
    function reachable(el, r) {
      for (var a = el.parentElement; a && a !== doc.body && a !== doc.documentElement; a = a.parentElement) {
        var cs = css(a);
        if (/(auto|scroll)/.test(cs.overflowY + cs.overflowX) &&
            (a.scrollHeight > a.clientHeight + 1 || a.scrollWidth > a.clientWidth + 1)) return true;
        if (cs.position === 'fixed') return false;
      }
      if (css(el).position === 'fixed') return false;
      return r.right + win.pageXOffset > 0 && r.bottom + win.pageYOffset > 0;
    }

    // Un iframe compta si és de la mateixa web i té alguna cosa on anar.
    function childApi(frame) {
      var w;
      try { w = frame.contentWindow; if (!w || !w.document || !w.document.body) return null; }
      catch (e) { return null; }
      return install(w, api, frame);
    }

    function clickable(el) {
      if (el.tagName === 'IFRAME') {
        var child = childApi(el);
        return !!(child && child.candidates().length);
      }
      if (el.hasAttribute('data-tvnav')) return true;
      if (el.matches(SELECTOR)) return el.getAttribute('tabindex') !== '-1' || el.matches('[role]');
      return css(el).cursor === 'pointer' &&
        !(el.parentElement && css(el.parentElement).cursor === 'pointer');
    }

    function candidates() {
      if (!doc.body) return [];
      var out = [], all = doc.body.querySelectorAll('*');
      for (var i = 0; i < all.length; i++) {
        var el = all[i];
        if (clickable(el) && visible(el)) out.push(el);
      }
      // Si un element clicable en conté un altre que l'omple gairebé tot
      // (una fila amb l'enllaç a dins), ens quedem amb el de dins. Si el de
      // dins és petit (la campaneta d'una targeta de canal), valen tots dos.
      function area(el) { var r = el.getBoundingClientRect(); return r.width * r.height; }
      return out.filter(function (el) {
        var a = area(el);
        return !out.some(function (o) { return o !== el && el.contains(o) && area(o) > a * 0.5; });
      });
    }

    // Un menú lateral o una pantalla completa (fix i gairebé de l'alçada de la
    // finestra) fa de caixa: mentre el focus hi és, les fletxes no en surten.
    function panelOf(el) {
      for (var a = el; a && a !== doc.body; a = a.parentElement) {
        var cs = css(a);
        if ((cs.position === 'fixed' || a.getAttribute('role') === 'dialog' || a.getAttribute('aria-modal') === 'true') &&
            a.getBoundingClientRect().height > win.innerHeight * 0.6) return a;
      }
      return null;
    }

    // Fa scroll de cada contenidor (i de la finestra) fins que l'element es
    // veu sencer. A mà, perquè scrollIntoView no fa el mateix a totes les
    // versions de WebView.
    function reveal(el) {
      var M = 12;
      for (var a = el.parentElement; a && a !== doc.body && a !== doc.documentElement; a = a.parentElement) {
        if (!scrollable(a) || a.scrollHeight <= a.clientHeight + 1) continue;
        var ar = a.getBoundingClientRect(), r = el.getBoundingClientRect();
        if (r.top < ar.top + M) a.scrollTop -= (ar.top + M - r.top);
        else if (r.bottom > ar.bottom - M) a.scrollTop += Math.min(r.bottom - (ar.bottom - M), r.top - (ar.top + M));
      }
      var rr = el.getBoundingClientRect();
      if (rr.top < M) win.scrollBy(0, rr.top - M);
      else if (rr.bottom > win.innerHeight - M) win.scrollBy(0, Math.min(rr.bottom - win.innerHeight + M, rr.top - M));
    }

    var current = null;

    function unmark() {
      if (current) current.classList.remove('tvnav-focus');
      current = null;
    }

    function mark(el) {
      unmark();
      current = el;
      if (!el.matches(NATIVE)) {
        el.setAttribute('tabindex', '-1');
        el.setAttribute('data-tvnav', '');
      }
      el.classList.add('tvnav-focus');
      el.focus({ preventScroll: true });
      reveal(el);
    }

    // Tria el millor element en la direcció dir des del rectangle from
    // (coordenades d'aquesta finestra). Sense from, el primer de dalt.
    function best(dir, from, list, skip) {
      if (!list.length) return null;
      if (!from) {
        list = list.slice().sort(function (a, b) {
          var ra = a.getBoundingClientRect(), rb = b.getBoundingClientRect();
          return (ra.top - rb.top) || (ra.left - rb.left);
        });
        return list[0];
      }
      // Primer, només el que queda del tot en aquella direcció (a la dreta
      // vol dir que comença on acaba l'actual). Si no n'hi ha cap, també val
      // el que se solapa però té el centre més enllà (un iframe a pantalla
      // completa sota el botó Sortir, la campaneta de dins d'una targeta).
      return pickIn(dir, from, list, skip, true) || pickIn(dir, from, list, skip, false);
    }

    function pickIn(dir, c, list, skip, strict) {
      var cx = c.left + (c.right - c.left) / 2, cy = c.top + (c.bottom - c.top) / 2;
      var pick = null, score = Infinity;
      list.forEach(function (el) {
        if (el === skip) return;
        // Als botons de dins de l'element on som només s'hi arriba amunt.
        if (skip && skip.contains(el) && dir !== 'up') return;
        var r = el.getBoundingClientRect();
        var x = r.left + r.width / 2, y = r.top + r.height / 2;
        var ahead = dir === 'down' ? r.top >= c.bottom - 2 :
                    dir === 'up' ? r.bottom <= c.top + 2 :
                    dir === 'right' ? r.left >= c.right - 2 : r.right <= c.left + 2;
        var past = dir === 'down' ? y > cy + 2 : dir === 'up' ? y < cy - 2 :
                   dir === 'right' ? x > cx + 2 : x < cx - 2;
        var overlaps = r.left < c.right && r.right > c.left && r.top < c.bottom && r.bottom > c.top;
        if (!ahead && (strict || !past || !overlaps)) return;
        // side: distància lateral entre els dos elements (0 si se solapen),
        // perquè un botó petit a sota d'una opció ampla també compti com a "a sota".
        var main, side, hgap = Math.max(0, Math.max(r.left, c.left) - Math.min(r.right, c.right)),
            vgap = Math.max(0, Math.max(r.top, c.top) - Math.min(r.bottom, c.bottom));
        if (dir === 'down')  { main = Math.max(0, r.top - c.bottom); side = hgap; }
        if (dir === 'up')    { main = Math.max(0, c.top - r.bottom); side = hgap; }
        if (dir === 'right') { main = Math.max(0, r.left - c.right); side = vgap; }
        if (dir === 'left')  { main = Math.max(0, c.left - r.right); side = vgap; }
        side += (dir === 'up' || dir === 'down' ? Math.abs(r.left - c.left) : Math.abs(r.top - c.top)) * 0.05;
        var s = main + side * 2;
        if (s < score) { score = s; pick = el; }
      });
      return pick;
    }

    function rectOf(el) {
      var r = el.getBoundingClientRect();
      return { left: r.left, top: r.top, right: r.right, bottom: r.bottom };
    }

    // Rectangle d'un element d'un iframe fill, en coordenades d'aquesta finestra.
    function fromChild(frame, r) {
      var f = frame.getBoundingClientRect();
      var dx = f.left + frame.clientLeft, dy = f.top + frame.clientTop;
      return { left: r.left + dx, top: r.top + dy, right: r.right + dx, bottom: r.bottom + dy };
    }

    function toChild(frame, r) {
      var f = frame.getBoundingClientRect();
      var dx = f.left + frame.clientLeft, dy = f.top + frame.clientTop;
      return { left: r.left - dx, top: r.top - dy, right: r.right - dx, bottom: r.bottom - dy };
    }

    // Posa el focus a el; si és un iframe, hi entra i tria a dins.
    function go(el, dir, from) {
      if (el.tagName === 'IFRAME') {
        var child = childApi(el);
        if (child && child.enter(dir, from ? toChild(el, from) : null)) { unmark(); return true; }
        return false;
      }
      mark(el);
      return true;
    }

    // Mou en la direcció dir. Si aquí no hi ha res, ho passa a la finestra
    // de fora (si n'hi ha), que tria des d'on som.
    function move(dir) {
      var list = candidates();
      var from = current && doc.contains(current) && visible(current) ? current : null;
      if (from) {
        var panel = panelOf(from);
        if (panel) {
          var inside = list.filter(function (el) { return panel.contains(el); });
          if (inside.length > 1) list = inside;
        }
      }
      var next = best(dir, from ? rectOf(from) : null, list, from);
      if (next && go(next, dir, from ? rectOf(from) : null)) return true;
      if (from && parentApi && frameEl) return parentApi.exit(dir, fromChild(frameEl, rectOf(from)), frameEl);
      return false;
    }

    var api = {
      candidates: candidates,
      // Entra des de la finestra de fora amb el rectangle d'on venim.
      enter: function (dir, from) {
        var list = candidates();
        var next = (from && best(dir, from, list, null)) || best(dir, null, list, null);
        if (!next) return false;
        try { frameEl && frameEl.focus(); win.focus(); } catch (e) {}
        return go(next, dir, from);
      },
      // Surt d'un iframe fill: tria aquí, sense tornar a entrar al mateix iframe.
      exit: function (dir, from, frame) {
        var list = candidates();
        var panel = panelOf(frame);
        if (panel) {
          var inside = list.filter(function (el) { return panel.contains(el); });
          if (inside.length > 1) list = inside;
        }
        var next = best(dir, from, list, frame);
        if (next && go(next, dir, from)) { try { win.focus(); } catch (e) {} return true; }
        if (parentApi && frameEl) return parentApi.exit(dir, fromChild(frameEl, from), frameEl);
        return false;
      }
    };
    win.__tvnav = api;

    // Entra als iframes de la mateixa web tan aviat com carreguen (el mosaic
    // es pot obrir sol amb els canals que es van triar l'última vegada).
    // Un cop cada 2 s: és una llista curta i no costa res.
    win.setInterval(function () {
      var frames = doc.getElementsByTagName('iframe');
      for (var i = 0; i < frames.length; i++) {
        var f = frames[i];
        try { if (!f.contentWindow || f.contentWindow.__tvnav) continue; }
        catch (e) { continue; }  // una altra web (YouTube): no s'hi pot entrar
        childApi(f);
      }
    }, 2000);

    win.addEventListener('keydown', function (e) {
      var t = e.target;
      var typing = t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName));
      var dir = DIRS[e.key];
      if (dir) {
        // Dins un camp de text, esquerra i dreta mouen el cursor del text,
        // fins que arriba a la punta: llavors surten del camp.
        if (typing && (dir === 'left' || dir === 'right')) {
          var atEdge = false;
          try {
            var len = (t.value || '').length;
            atEdge = dir === 'left' ? t.selectionStart === 0 && t.selectionEnd === 0
                                    : t.selectionStart === len && t.selectionEnd === len;
          } catch (err) { atEdge = true; }  // checkbox i similars no tenen cursor
          if (!atEdge && t.tagName !== 'SELECT') return;
        }
        if (move(dir)) { e.preventDefault(); e.stopPropagation(); }
        // Si no hi ha res en aquella direcció, la pàgina fa scroll com sempre.
        return;
      }
      // Botó Enrere del comandament al navegador de la tele (LG: 461; Samsung:
      // 10009). Si hi ha un mosaic o un menú per tancar, es tanca; si no, el
      // navegador torna enrere com sempre. A l'app d'Android, Enrere arriba per
      // una altra via (MainActivity) i aquí no es veu.
      if (BACK_KEYS[e.keyCode] || e.key === 'GoBack' || e.key === 'BrowserBack') {
        var top = api;
        try { if (win.top.__tvnav) top = win.top.__tvnav; } catch (err) {}
        if (top.back && top.back()) { e.preventDefault(); e.stopPropagation(); }
        return;
      }
      if (e.key === 'Enter' && current && doc.contains(current) && !typing &&
          !current.matches('a[href], button, summary')) {
        e.preventDefault();
        e.stopPropagation();
        current.click();
      }
    }, true);

    // Si és la web qui mou el focus (per exemple, en obrir un menú), es parteix
    // d'aquell element.
    doc.addEventListener('focusin', function (e) {
      if (e.target === doc.body || e.target.tagName === 'IFRAME') return;
      if (current && e.target !== current) current.classList.remove('tvnav-focus');
      current = e.target;
      current.classList.add('tvnav-focus');
    });

    // Mentre el mosaic és obert, l'iframe ocupa tota la pantalla de la pàgina de fora.
    function mosaicOpen() {
      return !!(doc.body && doc.body.getAttribute('data-active-tab') === 'players');
    }
    if (frameEl && win.MutationObserver) {
      var sync = function () { frameEl.classList.toggle('tvnav-full', mosaicOpen()); };
      new win.MutationObserver(sync).observe(doc.body, { attributes: true, attributeFilter: ['data-active-tab'] });
      sync();
    }

    // La multivisió repassa tots els canals cada pocs minuts, i si la llista
    // del servidor és vella descarrega la pàgina de YouTube de cada canal: a la
    // Mi Box això atura els vídeos. La web ja se'l salta quan la pàgina és
    // amagada (document.hidden), així que mentre el mosaic és obert diem que
    // ho és. En tancar-lo, avisem perquè faci el repàs que s'hagi saltat.
    var hiddenDesc = Object.getOwnPropertyDescriptor(win.Document.prototype, 'hidden');
    if (doc.getElementById('video-container') && hiddenDesc && hiddenDesc.get && win.MutationObserver) {
      Object.defineProperty(doc, 'hidden', {
        configurable: true,
        get: function () { return mosaicOpen() || hiddenDesc.get.call(doc); }
      });
      var wasOpen = mosaicOpen();
      new win.MutationObserver(function () {
        var open = mosaicOpen();
        if (wasOpen && !open) doc.dispatchEvent(new win.Event('visibilitychange'));
        wasOpen = open;
      }).observe(doc.body, { attributes: true, attributeFilter: ['data-active-tab'] });
    }
    var videos = doc.getElementById('video-container');
    if (videos && win.MutationObserver) {
      var light = function () {
        doc.body.classList.toggle('tvnav-light', videos.querySelectorAll('.video-wrapper').length >= 2);
      };
      new win.MutationObserver(light).observe(videos, { childList: true });
      light();
    }

    // Botó de tancar d'un menú o d'una finestra: el text o l'etiqueta ha de
    // ser exactament un d'aquests, o bé un botó sense text amb la icona de la X.
    // Exacte a propòsit: «Tancar sessió» també comença per «Tanca».
    var CLOSE_WORDS = /^(tanca|tancar|tanca el menú|tanca el menu|close|cerrar|sortir|salir|×|✕|✖)$/i;
    var X_ICON = /M6 6l12 12M6 18L18 6|M18 6L6 18M6 6l12 12/;

    function closeButtonIn(panel) {
      var btns = panel.querySelectorAll('button, [role=button], a');
      for (var i = 0; i < btns.length; i++) {
        var b = btns[i];
        if (!visible(b) || !onScreen(b, 0.5)) continue;
        var text = (b.textContent || '').trim();
        var label = (b.getAttribute('aria-label') || b.getAttribute('title') || '').trim();
        if (CLOSE_WORDS.test(text) || CLOSE_WORDS.test(label)) return b;
        var path = b.querySelector('svg path');
        if (!text && path && X_ICON.test(path.getAttribute('d') || '')) return b;
      }
      return null;
    }

    // El menú o la finestra que hi ha oberta per sobre de la pàgina, si n'hi ha:
    // la caixa del focus o, si el focus és fora (s'acaba d'obrir el menú amb la
    // hamburguesa), l'última caixa fixa i alta que es veu.
    function openPanel() {
      var p = current && doc.contains(current) ? panelOf(current) : null;
      if (p) return p;
      var all = doc.body ? doc.body.querySelectorAll('*') : [];
      for (var i = all.length - 1; i >= 0; i--) {
        var el = all[i];
        if (el.tagName === 'IFRAME' || el.tagName === 'SCRIPT') continue;
        var cs = css(el);
        if (cs.position !== 'fixed' || cs.display === 'none' || cs.visibility === 'hidden') continue;
        var r = el.getBoundingClientRect();
        if (r.height > win.innerHeight * 0.6 && r.width > 40 && onScreen(el, 0.3) &&
            parseFloat(cs.opacity) > 0 && cs.pointerEvents !== 'none' && closeButtonIn(el)) return el;
      }
      return null;
    }

    // Quina part de l'element es veu dins la finestra (un menú tancat que
    // s'amaga desplaçat fora de la pantalla no compta com a obert).
    function onScreen(el, part) {
      var r = el.getBoundingClientRect();
      var w = Math.min(r.right, win.innerWidth) - Math.max(r.left, 0);
      var h = Math.min(r.bottom, win.innerHeight) - Math.max(r.top, 0);
      return w > 0 && h > 0 && w * h >= r.width * r.height * part;
    }

    var lastEscape = { panel: null, at: 0 };

    // Botó Enrere del comandament, per ordre: tanca el mosaic de Billar en
    // directe (aquí o dins un iframe); tanca el menú o la finestra oberta.
    // Retorna false si no hi havia res a tancar: llavors l'app torna enrere.
    api.back = function () {
      var frames = doc.querySelectorAll('iframe');
      for (var i = 0; i < frames.length; i++) {
        var child = childApi(frames[i]);
        if (child && child.back && child.back()) return true;
      }
      if (mosaicOpen()) {
        var tab = doc.querySelector('.tab-btn[data-tab="channels"]');
        if (tab) { tab.click(); return true; }
      }
      var panel = openPanel();
      if (!panel) return false;
      var close = closeButtonIn(panel);
      if (close) { close.click(); unmark(); return true; }
      // Sense botó de tancar: es prova amb Escape. Si en prémer Enrere un altre
      // cop la caixa encara hi és, Escape no ha servit i es deixa tornar enrere.
      var now = Date.now();
      if (lastEscape.panel === panel && now - lastEscape.at < 3000) return false;
      lastEscape = { panel: panel, at: now };
      var esc = { key: 'Escape', code: 'Escape', keyCode: 27, which: 27, bubbles: true, cancelable: true };
      (doc.activeElement || doc.body).dispatchEvent(new win.KeyboardEvent('keydown', esc));
      return true;
    };

    // Quan l'iframe torna a carregar, la seva finestra és nova: cal tornar-hi.
    if (frameEl) {
      frameEl.addEventListener('load', function onload() {
        frameEl.removeEventListener('load', onload);
        frameEl.classList.remove('tvnav-full');
        if (current) unmark();
      });
    }
    return api;
  }

  install(window, null, null);
})();
