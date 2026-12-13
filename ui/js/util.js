/* Small helpers shared by every screen. */
window.BurnIT = window.BurnIT || {};

(function (B) {
  'use strict';

  /* Everything that came from outside (track titles, channel names, disc names) goes
     through esc() before it touches HTML. A title with script in it must stay text,
     because this page can call Python. */
  var ESCAPES = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
  B.esc = function (value) {
    return String(value === null || value === undefined ? '' : value).replace(/[&<>"']/g, function (c) { return ESCAPES[c]; });
  };

  /* 222 -> "3:42", 4800 -> "80:00", 17500 -> "4:51:40" */
  B.fmt = function (seconds) {
    var s = Math.max(0, Math.round(Number(seconds) || 0));
    var h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = s % 60;
    return (h ? h + ':' + (m < 10 ? '0' : '') : '') + m + ':' + (x < 10 ? '0' : '') + x;
  };

  /* 205 -> "3 min 25 s" */
  B.fmtWords = function (seconds) {
    var s = Math.max(0, Math.round(Number(seconds) || 0));
    var m = Math.floor(s / 60), x = s % 60;
    if (m >= 60) { return Math.floor(m / 60) + ' h ' + (m % 60) + ' min'; }
    return (m ? m + ' min ' : '') + x + ' s';
  };

  B.mb = function (n) { return Math.round(Number(n) || 0) + ' MB'; };
  /* Bytes as CD-Rs are labelled: 80 minutes is "700 MB". */
  B.megabytes = function (bytes) { return Math.max(1, Math.round(bytes / 1048576)) + ' MB'; };

  B.date = function (iso) {
    var d = new Date(iso);
    if (isNaN(d.getTime())) { return ''; }
    return d.getDate() + ' ' + ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'][d.getMonth()];
  };

  B.plural = function (n, one, many) { return n + ' ' + (n === 1 ? one : (many || one + 's')); };

  /* Track colours, matching the capacity disc rings. */
  B.PALETTE = ['#7C9BFF', '#FF8FC8', '#6FE0CC', '#FFC65C', '#B79CFF', '#7FD0FF', '#FF9F7A', '#A8E36B'];
  B.color = function (i) { return B.PALETTE[((Number(i) || 0) % 8 + 8) % 8]; };

  /* Inline icons (stroke style, decorative). */
  function svg(size, body, extra) {
    return '<svg aria-hidden="true" width="' + size + '" height="' + size + '" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" ' + (extra || 'stroke-width="2"') + '>' + body + '</svg>';
  }
  B.icon = {
    right: svg(18, '<path d="M5 12h14M13 6l6 6-6 6"/>', 'stroke-width="2.2"'),
    left: svg(18, '<path d="M19 12H5M11 6l-6 6 6 6"/>', 'stroke-width="2.2"'),
    check: svg(16, '<path d="M4 13l5 5L20 6"/>', 'stroke-width="2.8"'),
    x: svg(18, '<path d="M6 6l12 12M18 6L6 18"/>'),
    up: svg(16, '<path d="M6 15l6-6 6 6"/>', 'stroke-width="2.2"'),
    down: svg(16, '<path d="M6 9l6 6 6-6"/>', 'stroke-width="2.2"'),
    disc: svg(20, '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="2.5"/>'),
    sliders: svg(20, '<path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12"/><circle cx="16" cy="6" r="2"/><circle cx="10" cy="12" r="2"/><circle cx="18" cy="18" r="2"/>', 'stroke-width="1.8"'),
    download: svg(20, '<path d="M12 4v11M7 10l5 5 5-5M5 20h14"/>', 'stroke-width="1.9"'),
    code: svg(20, '<path d="M8 8l-4 4 4 4M16 8l4 4-4 4"/>', 'stroke-width="1.9"'),
    wave: svg(20, '<path d="M3 12h2M7 8v8M11 5v14M15 9v6M19 11v2"/>', 'stroke-width="1.9"'),
    folder: svg(20, '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>', 'stroke-width="1.9"'),
    refresh: svg(20, '<path d="M20 12a8 8 0 1 1-2.3-5.6M20 4v5h-5"/>', 'stroke-width="2.2"'),
    image: svg(20, '<rect x="3" y="3" width="18" height="18" rx="3"/><circle cx="9" cy="9" r="2"/><path d="M21 15l-5-5L5 21"/>', 'stroke-width="1.9"'),
    printer: svg(20, '<path d="M7 9V3h10v6"/><rect x="3" y="9" width="18" height="8" rx="2"/><path d="M7 14h10v7H7z"/>', 'stroke-width="1.9"'),
    copy: svg(20, '<rect x="8" y="8" width="13" height="13" rx="2"/><path d="M16 8V5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h3"/>', 'stroke-width="1.9"'),
    eject: svg(20, '<path d="M12 15V5M8 9l4-4 4 4M5 19h14"/>', 'stroke-width="2.2"'),
    pencil: svg(18, '<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M14 6l4 4"/>', 'stroke-width="1.9"'),
    external: svg(18, '<path d="M14 4h6v6M20 4l-9 9"/><path d="M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/>', 'stroke-width="1.9"'),
    play: '<svg class="glyph" aria-hidden="true" width="16" height="16" viewBox="0 0 24 24"><path d="M8 5.5v13a1 1 0 0 0 1.5.86l10.5-6.5a1 1 0 0 0 0-1.72L9.5 4.64A1 1 0 0 0 8 5.5z" fill="currentColor"/></svg>',
    pause: '<svg class="glyph" aria-hidden="true" width="16" height="16" viewBox="0 0 24 24"><rect x="6" y="5" width="4.5" height="14" rx="1.2" fill="currentColor"/><rect x="13.5" y="5" width="4.5" height="14" rx="1.2" fill="currentColor"/></svg>',
    note: svg(16, '<path d="M9 18V5l11-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="17" cy="16" r="3"/>', 'stroke-width="2"')
  };
  B.icon.star = function (size, color, style) {
    return '<svg class="spark" aria-hidden="true" width="' + size + '" height="' + size + '" viewBox="0 0 24 24" style="' + (style || '') + '"><path d="M12 0C13 8 16 11 24 12C16 13 13 16 12 24C11 16 8 13 0 12C8 11 11 8 12 0Z" fill="' + color + '"/></svg>';
  };

  /* Whether nobody can see the window. Some web views (WebView2 on Windows) don't count a
     minimised window as hidden, so main.py says so itself with a 'burnit:minimized' event. */
  var minimised = false;
  window.addEventListener('burnit:minimized', function (e) { minimised = !!(e && e.detail); });
  B.pageHidden = function () { return document.hidden || minimised; };
})(window.BurnIT);
