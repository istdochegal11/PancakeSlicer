(function () {
  if (window.orca && window.orca.__pancake) return;
  var handlers = [];
  var replies = {};
  var nextId = 1;
  var surface = document.currentScript ? document.currentScript.getAttribute('data-surface') : 'page';
  function send(kind, data, id) {
    var m = { __orca: 1, kind: kind, data: data === undefined ? null : data };
    if (id !== undefined) m.id = id;
    window.parent.postMessage(m, '*');
  }
  function ask(kind, data) {
    return new Promise(function (resolve, reject) {
      var id = nextId++;
      replies[id] = { resolve: resolve, reject: reject };
      send(kind, data, id);
    });
  }
  var api = {
    __pancake: true,
    postMessage: function (data) { send('message', data); },
    onMessage: function (callback) { if (typeof callback === 'function') handlers.push(callback); }
  };
  if (surface !== 'config') {
    api.fetchFile = function (id) { return ask('fetchFile', { id: String(id) }); };
    api.downloadFile = function (id, name) { return ask('downloadFile', { id: String(id), name: String(name || '') }); };
    api.importFile = function (id, name) { return ask('importFile', { id: String(id), name: String(name || '') }); };
  }
  if (surface === 'window' || surface === 'dock') {
    api.submit = function (data) { send('submit', data); };
    api.close = function () { send('close', null); };
  }
  if (surface === 'config') {
    var current = window.__orcaConfig || {};
    var context = window.__orcaContext || {};
    var configHandlers = [];
    var themeHandlers = [];
    var themeName = function () { return window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'; };
    var applyConfig = function (cfg) {
      current = cfg && typeof cfg === 'object' ? cfg : {};
      for (var i = 0; i < configHandlers.length; i++) { try { configHandlers[i](current); } catch (e) {} }
      return current;
    };
    api.getConfig = function () { return current; };
    api.saveConfig = function (value) { return ask('saveConfig', value).then(applyConfig); };
    api.restoreDefaults = function () { return ask('restoreDefaults', null).then(applyConfig); };
    api.getContext = function () { return context; };
    api.onConfig = function (cb) { if (typeof cb !== 'function') return; configHandlers.push(cb); try { cb(current); } catch (e) {} };
    api.onTheme = function (cb) { if (typeof cb !== 'function') return; themeHandlers.push(cb); try { cb(themeName()); } catch (e) {} };
    if (window.matchMedia) {
      var mq = window.matchMedia('(prefers-color-scheme: dark)');
      var onChange = function () { document.documentElement.setAttribute('data-orca-theme', themeName()); for (var i = 0; i < themeHandlers.length; i++) { try { themeHandlers[i](themeName()); } catch (e) {} } };
      if (mq.addEventListener) mq.addEventListener('change', onChange);
      document.documentElement && document.documentElement.setAttribute('data-orca-theme', themeName());
    }
    handlers.push(function (data) { if (data && data.__orcaConfig) applyConfig(data.__orcaConfig); });
  }
  window.orca = api;
  window.__orcaDispatch = function (payload) {
    var data = payload ? payload.data : null;
    for (var i = 0; i < handlers.length; i++) {
      try { handlers[i](data); } catch (e) { send('__error', String(e && e.stack || e)); }
    }
  };
  window.addEventListener('message', function (event) {
    if (event.source !== window.parent) return;
    var m = event.data;
    if (!m) return;
    if (m.__orcaDispatch) window.__orcaDispatch({ data: m.data });
    if (m.__orcaReply && replies[m.id]) {
      var r = replies[m.id];
      delete replies[m.id];
      if (m.error) r.reject(new Error(String(m.error))); else r.resolve(m.result);
    }
  });
  window.addEventListener('error', function (event) { send('__error', String(event.message || event)); });
  window.open = function (url) { if (url) send('__open_url', String(url)); return null; };
  document.addEventListener('click', function (event) {
    var a = event.target && event.target.closest ? event.target.closest('a[href]') : null;
    if (!a) return;
    var href = a.getAttribute('href') || '';
    if (/^https?:/i.test(href) && (a.target === '_blank' || a.target === '_new' || a.target === '_top' || a.target === '_parent')) {
      event.preventDefault();
      send('__open_url', a.href);
    }
  }, true);
  window.addEventListener('pagehide', function () { send('__leaving', null); });
  window.addEventListener('beforeunload', function () { send('__leaving', null); });
  if (document.readyState === 'complete') send('__ready', null);
  else window.addEventListener('load', function () { send('__ready', null); });
})();
