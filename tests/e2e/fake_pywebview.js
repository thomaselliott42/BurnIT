/* Test stand-in for pywebview, for tests/e2e/click_through.py.

   pywebview needs a desktop, so in the test a small local server runs the real Python Api
   and this script gives the page what pywebview would: window.pywebview.api.<command>()
   returning promises, pywebview's own shared-state code, and a 'pywebviewready' event that
   arrives a moment after the page loads (as it does in the app). Never shipped in ui/. */
(function () {
  'use strict';
  window.pywebview = {};

  /*STATE_JS*/

  window.pywebview.api = {};

  function poll(version) {
    fetch('/__state?v=' + version).then(function (r) { return r.json(); }).then(function (body) {
      if (body.v > version) {
        // How Python's window.state.library = ... and window.state.app = ... arrive in the page.
        if (body.library !== null) { window.pywebview.state['__pywebviewHaltUpdate__library'] = body.library; }
        window.pywebview.state['__pywebviewHaltUpdate__app'] = body.app;
      }
      poll(body.v);
    }, function () { setTimeout(function () { poll(version); }, 300); });
  }

  fetch('/__methods').then(function (r) { return r.json(); }).then(function (names) {
    names.forEach(function (name) {
      window.pywebview.api[name] = function () {
        var args = Array.prototype.slice.call(arguments);
        return fetch('/__call', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ name: name, args: args })
        }).then(function (r) {
          return r.json().then(function (body) {
            if (!r.ok) { throw new Error(body.error); }
            return body.result;
          });
        });
      };
    });
    setTimeout(function () {
      window.dispatchEvent(new CustomEvent('pywebviewready'));
      poll(0);
    }, 300);
  });
})();
