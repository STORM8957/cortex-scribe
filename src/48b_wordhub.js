/* ================= Word link: the hub (no DOM, no Node) =================
   Keeps the linked documents and passes the changes between the Word panels and the app. The same file runs in two
   places: the bridge for the browser version (scripts/word-bridge.mjs, Node.js) and the desktop app's page (the app's
   built-in Word link, src-tauri/src/wordrelay.rs, only carries the messages; 11b_platform.js connects them here).
   Connections are numbers the transport gives: hub.open(id, kind) with kind 'panel' (a Word panel), 'app' (the app)
   or 'file' (the browser version, which says the code), hub.message(id, msg), hub.closed(id). The hub answers through
   send(id, msg) and close(id). Per document (key = its path or name): { doc, ver, hist (ver → doc), wordBase }. A
   push is merged with WordSync.merge3 (the side that pushed wins a clash), counted up and sent to both sides. */
const WordHub = (() => {
  function create(o) {
    const { send, close } = o, log = o.log || (() => {}), code = () => (typeof o.code === 'function' ? o.code() : o.code);
    const docs = new Map(), words = new Map(), apps = new Set(), conns = new Map();
    function status() {
      const list = [...words.values()].map((w) => ({ connected: true, key: w.key, name: w.name, url: w.url, font: w.font || null }));
      const linked = [...apps].filter((a) => a.key).map((a) => ({ key: a.key, page: a.page || '' }));
      const msg = { type: 'status', words: list, word: list[list.length - 1] || { connected: false }, apps: linked };
      for (const w of words.values()) send(w.id, msg);
      for (const a of apps) send(a.id, msg);
    }
    function remember(st, doc) {
      st.ver++; st.doc = doc; st.hist.set(st.ver, doc);
      if (st.hist.size > 300) st.hist.delete(st.hist.keys().next().value);
    }
    function broadcast(key, st, by) {
      const msg = { type: 'doc', key, ver: st.ver, doc: st.doc, by: by || '' };
      const w = words.get(key);
      if (w) { send(w.id, msg); st.wordBase = st.doc; }
      for (const a of apps) if (a.key === key) send(a.id, msg);
    }
    function handle(c, m) {
      const id = c.id;
      if (m.type === 'hello') {
        if (m.role === 'word') {
          if (c.kind !== 'panel') return send(id, { type: 'error', why: 'origin' });
          const key = String(m.url || m.name || 'unsaved').slice(0, 500);
          const old = words.get(key);   // the same document in another Word window: the newer window takes over
          if (old && old.id !== id) { send(old.id, { type: 'error', why: 'same-doc' }); close(old.id); }
          const doc = WordSync.norm(m.doc);
          const font = m.font && typeof m.font.name === 'string' && m.font.size > 0 && m.font.size < 100 ? WordSync.mainOf(m.font) : null;   // { name, size, color }
          c.me = { id, key, name: String(m.name || 'Document').slice(0, 200), url: String(m.url || '').slice(0, 500), font, role: 'word' };
          words.set(key, c.me);
          let st = docs.get(key);
          if (!st) { st = { ver: 0, doc: [], hist: new Map(), wordBase: null }; docs.set(key, st); remember(st, doc); }
          else {   // Word comes back: keep what the app changed meanwhile and what was changed in Word itself
            const r = WordSync.merge3(st.wordBase || st.doc, doc, st.doc, 'mine');
            remember(st, r.doc);
          }
          log('Word connected:', c.me.name, '(' + doc.length + ' parts)');
          broadcast(key, st, '');
          status();
        } else {
          if (c.kind === 'panel') return send(id, { type: 'error', why: 'origin' });
          if (c.kind === 'file' && String(m.code || '') !== String(code() || '')) { send(id, { type: 'error', why: 'code' }); return close(id); }
          c.me = { id, key: m.key ? String(m.key).slice(0, 500) : null, page: String(m.page || '').slice(0, 200), role: 'app' };
          apps.add(c.me);
          log('Cortex Scribe connected' + (c.me.key ? ' (page “' + c.me.page + '”)' : ''));
          send(id, { type: 'welcome' });
          status();
          const st = c.me.key && docs.get(c.me.key);
          if (st) send(id, { type: 'doc', key: c.me.key, ver: st.ver, doc: st.doc, by: '' });
        }
        return;
      }
      const me = c.me;
      if (!me) return;
      if (m.type === 'link' && me.role === 'app') {      // the app opened (or left) a linked page
        me.key = m.key ? String(m.key).slice(0, 500) : null; me.page = String(m.page || '').slice(0, 200);
        status();
        const st = me.key && docs.get(me.key);
        if (st) send(id, { type: 'doc', key: me.key, ver: st.ver, doc: st.doc, by: '' });
        return;
      }
      if (m.type === 'push') {
        const key = me.key;
        const st = key && docs.get(key);
        if (!st) return send(id, { type: 'error', why: 'nodoc' });
        const base = st.hist.get(m.base) || st.doc;
        const r = WordSync.merge3(base, m.doc, st.doc, 'mine');   // the side that pushed is the one typing: it wins a clash
        if (WordSync.same(r.doc, st.doc)) { send(id, { type: 'doc', key, ver: st.ver, doc: st.doc, by: m.by || '' }); return; }
        remember(st, r.doc);
        log((me.role === 'word' ? 'Word' : 'Cortex Scribe') + ' changed “' + ((words.get(key) || {}).name || key) + '”' + (r.conflicts ? ' (same paragraph changed on both sides: kept the newer one)' : ''));
        broadcast(key, st, m.by);
        if (me.role === 'word' || r.conflicts) status();
      }
    }
    return {
      open(id, kind) { conns.set(id, { id, kind, me: null }); },
      message(id, m) {
        const c = conns.get(id); if (!c || !m || typeof m !== 'object') return;
        try { handle(c, m); } catch (e) { log('Problem with a message (the link keeps running):', (e && e.stack) || e); send(id, { type: 'error', why: 'internal' }); }
      },
      closed(id) {
        const c = conns.get(id); if (!c) return;
        conns.delete(id);
        const me = c.me;
        if (me && me.role === 'word' && words.get(me.key) === me) { words.delete(me.key); log('Word closed the link for', me.name); status(); }
        if (me && me.role === 'app') { apps.delete(me); status(); }
      },
      get words() { return [...words.values()].map((w) => ({ key: w.key, name: w.name, url: w.url })); },
    };
  }
  return { create };
})();
