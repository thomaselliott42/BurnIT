/* The connection to Python.

   Inside the app, pywebview gives the page:
     pywebview.api.<command>(...)  -> a promise with Python's answer
     pywebview.state.app           -> the app state, kept in sync by Python
     pywebview.state.library       -> the library, sent by itself and only when it changes
   Opened in an ordinary browser there's no pywebview, so a pretend backend (mock.js)
   takes over and the screens can be clicked through without Python. */
(function (B) {
  'use strict';

  function real() {
    var listeners = [];
    var state = window.pywebview.state;
    // Put the library back into the state, as get_state and the browser preview give it.
    function emit() {
      var app = state.app, whole = {};
      if (!app) { return; }
      Object.keys(app).forEach(function (k) { whole[k] = app[k]; });
      whole.library = state.library || [];
      listeners.forEach(function (cb) { cb(whole); });
    }
    if (state && state.addEventListener) {
      state.addEventListener('change', function (e) {
        if (e.detail && (e.detail.key === 'app' || e.detail.key === 'library')) { emit(); }
      });
    }
    return {
      kind: 'pywebview',
      call: function (name) {
        var args = Array.prototype.slice.call(arguments, 1);
        var fn = window.pywebview.api && window.pywebview.api[name];
        if (typeof fn !== 'function') { return Promise.reject(new Error('Python has no command called ' + name)); }
        return fn.apply(null, args);
      },
      onState: function (cb) { listeners.push(cb); }
    };
  }

  /* main.py opens the page as index.html#app. Without that mark the page was opened in an
     ordinary browser, and the pretend backend takes over. Inside the app the page waits for
     pywebview however long it takes, so it can never end up talking to the pretend one. */
  B.inApp = /(^|[#&])app(&|$)/.test(location.hash);

  function pywebviewReady() {
    return !!(window.pywebview && window.pywebview.api && typeof window.pywebview.api.get_state === 'function');
  }

  B.connect = function (onSlow) {
    return new Promise(function (resolve) {
      if (pywebviewReady()) { resolve(real()); return; }
      if (!B.inApp) { resolve(B.createMock()); return; }
      // pywebview arrives after the page has loaded, which takes a moment on a slow PC.
      window.addEventListener('pywebviewready', function () { resolve(real()); }, { once: true });
      if (onSlow) { setTimeout(function () { if (!pywebviewReady()) { onSlow(); } }, 5000); }
    });
  };
})(window.BurnIT);
