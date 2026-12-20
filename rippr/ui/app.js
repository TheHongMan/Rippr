/* Rippr's window. Calls Python through pywebview's bridge (window.pywebview.api)
   and gets pushed updates through window.rippr.receive(batch).
   Titles, uploaders and errors come from websites: they only ever reach the page
   as textContent, never as HTML. */
(() => {
  'use strict';

  const NS = 'http://www.w3.org/2000/svg';
  const boot = window.__RIPPR_BOOT__ || {};
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const reduceMotion = matchMedia('(prefers-reduced-motion: reduce)');
  const darkQuery = matchMedia('(prefers-color-scheme: dark)');
  const pageErrors = [];

  /* ---------- DOM helpers ---------------------------------------------------------- */

  function h(tag, props, ...children) {
    const el = document.createElement(tag);
    if (props) {
      for (const [key, value] of Object.entries(props)) {
        if (value == null || value === false) continue;
        if (key === 'class') el.className = value;
        else if (key === 'text') el.textContent = value;
        else if (key === 'dataset') Object.assign(el.dataset, value);
        else if (key.startsWith('on') && typeof value === 'function') el.addEventListener(key.slice(2), value);
        else el.setAttribute(key, value === true ? '' : String(value));
      }
    }
    for (const child of children.flat()) {
      if (child == null || child === false || child === '') continue;
      el.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
    return el;
  }

  function icon(name, cls) {
    const svg = document.createElementNS(NS, 'svg');
    svg.setAttribute('aria-hidden', 'true');
    if (cls) svg.setAttribute('class', cls);
    const use = document.createElementNS(NS, 'use');
    use.setAttribute('href', '#' + name);
    svg.append(use);
    return svg;
  }

  const dot = () => h('span', { class: 'dot', 'aria-hidden': 'true' });

  /* ---------- Formatting ------------------------------------------------------------ */

  function fmtBytes(n) {
    if (!n || n < 0) return '';
    const units = ['B', 'KB', 'MB', 'GB', 'TB'];
    let i = 0;
    while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
    const value = i === 0 ? Math.round(n) : n < 10 ? n.toFixed(1) : Math.round(n);
    return `${value} ${units[i]}`;
  }
  const fmtSpeed = (n) => (n > 0 ? `${fmtBytes(n)}/s` : '');
  function fmtClock(s) {
    s = Math.max(0, Math.round(s));
    const hh = Math.floor(s / 3600);
    const mm = Math.floor((s % 3600) / 60);
    const ss = String(s % 60).padStart(2, '0');
    return hh ? `${hh}:${String(mm).padStart(2, '0')}:${ss}` : `${mm}:${ss}`;
  }
  function fmtEta(s) {
    if (s == null || !isFinite(s) || s < 0) return '';
    return s < 5 ? 'almost done' : `${fmtClock(s)} left`;
  }
  const plural = (n, one, many) => `${Number(n).toLocaleString()} ${n === 1 ? one : many || one + 's'}`;
  function timeAgo(ts) {
    if (!ts) return '';
    const s = Date.now() / 1000 - ts;
    if (s < 60) return 'just now';
    if (s < 3600) return `${Math.floor(s / 60)} min ago`;
    if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
    if (s < 172800) return 'yesterday';
    return new Date(ts * 1000).toLocaleDateString(undefined, { day: 'numeric', month: 'short' });
  }
  function baseName(path) {
    if (!path) return '';
    const parts = String(path).replace(/[\\/]+$/, '').split(/[\\/]/);
    return parts[parts.length - 1] || String(path);
  }
  function shortUrl(url, max = 64) {
    try {
      const u = new URL(url);
      let s = u.hostname.replace(/^www\./, '') + u.pathname + u.search;
      if (s.endsWith('/')) s = s.slice(0, -1);
      return s.length > max ? `${s.slice(0, max - 1)}…` : s;
    } catch {
      return String(url || '');
    }
  }
  const clip = (s, n) => { s = String(s || ''); return s.length > n ? `${s.slice(0, n - 1)}…` : s; };
  const tierLabel = (t) => (t >= 4000 ? '8K' : t >= 2000 ? '4K' : `${t}p`);

  /* Same rules as rippr/links.py: first http(s) link, or a bare "site.com/path". */
  const URL_RE = /https?:\/\/[^\s<>"'`]+/i;
  const BARE_RE = /^(?:www\.)?[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9-]+)+(?:\/\S*)?$/i;
  const TRAILING = '.,;:!?\'"]}>';
  function stripTrailing(s) {
    while (s && TRAILING.includes(s[s.length - 1])) s = s.slice(0, -1);
    return s;
  }
  function extractUrl(text) {
    if (typeof text !== 'string') return '';
    text = text.trim().slice(0, 8192);
    if (!text) return '';
    const m = text.match(URL_RE);
    if (m) {
      let url = stripTrailing(m[0]);
      const count = (c) => url.split(c).length - 1;
      while (url.endsWith(')') && count('(') < count(')')) url = url.slice(0, -1);
      return url;
    }
    const first = text.split(/\s+/)[0];
    if (BARE_RE.test(first) && first.split('/')[0].includes('.')) return 'https://' + stripTrailing(first);
    return '';
  }

  /* ---------- Bridge ---------------------------------------------------------------- */

  const bridge = { ready: false, queue: [] };

  function call(name, ...args) {
    return new Promise((resolve, reject) => {
      const go = () => {
        const api = window.pywebview && window.pywebview.api;
        const fn = api && api[name];
        if (typeof fn !== 'function') { reject(new Error(`Rippr can't do "${name}" right now`)); return; }
        try {
          Promise.resolve(fn(...args)).then(resolve, reject);
        } catch (err) {
          reject(err);
        }
      };
      if (bridge.ready) go(); else bridge.queue.push(go);
    });
  }

  function onBridgeReady() {
    if (bridge.ready) return;
    const api = window.pywebview && window.pywebview.api;
    if (!api || typeof api.init !== 'function') return;
    keepPendingCalls();
    bridge.ready = true;
    bridge.queue.splice(0).forEach((go) => go());
    start();
  }
  window.addEventListener('pywebviewready', onBridgeReady);

  // pywebview injects its bridge again after every navigation the window sees, even
  // one Rippr cancels. That replaces window.pywebview, and calls still waiting for
  // Python's answer would never settle. Carry their callbacks over to each new bridge.
  function keepPendingCalls() {
    let current = window.pywebview;
    const pending = current && current._returnValuesCallbacks;
    if (!pending || typeof pending !== 'object') return;
    try {
      Object.defineProperty(window, 'pywebview', {
        configurable: true,
        enumerable: true,
        get: () => current,
        set: (next) => {
          if (next && typeof next === 'object') {
            next._returnValuesCallbacks = pending;
            const create = next._createApi;
            if (typeof create === 'function') {
              next._createApi = function (list) {
                const waiting = Object.assign({}, pending);
                create.call(this, list);
                for (const [name, calls] of Object.entries(waiting)) {
                  pending[name] = Object.assign(pending[name] || {}, calls);
                }
              };
            }
          }
          current = next;
        },
      });
    } catch (err) {
      pageErrors.push(`bridge: ${(err && err.message) || err}`);
    }
  }

  // The mouse's back and forward buttons would try to leave the page.
  for (const type of ['mousedown', 'mouseup', 'auxclick']) {
    window.addEventListener(type, (e) => { if (e.button === 3 || e.button === 4) e.preventDefault(); });
  }

  function reportError(message) {
    pageErrors.push(message);
    if (bridge.ready) call('log_js_error', message).catch(() => {});
  }
  window.addEventListener('error', (e) => {
    reportError(`${e.message} at ${e.filename || '?'}:${e.lineno || 0}\n${(e.error && e.error.stack) || ''}`);
  });
  window.addEventListener('unhandledrejection', (e) => {
    const r = e.reason;
    reportError(`Unhandled rejection: ${(r && (r.stack || r.message)) || r}`);
  });

  /* ---------- State ----------------------------------------------------------------- */

  const S = {
    version: boot.version || '',
    settings: Object.assign({
      folder: '', recent_folders: [], mode: 'video', quality: 'best', video_format: 'mp4',
      audio_format: 'mp3', subtitles: false, subtitle_lang: 'en', theme: 'system', concurrency: 2,
      filename_id: false, audio_cover: true, cookies_browser: 'auto', auto_start: false,
      auto_update_engine: true,
    }, boot.settings || {}),
    jobs: new Map(),
    order: [],
    url: '',
    preview: null, // {forUrl, playlist, hint, loading, ok, ...probe result}
    components: null,
    engine: null,
    engineProgress: null,
    appUpdate: null,
    interrupted: 0,
    dismissed: new Set(),
    installs: {},
    expanded: new Set(),
    logs: new Map(),
    clipSeq: null,
    lastRipped: '',
  };

  function setJobs(list) {
    S.jobs = new Map((list || []).map((j) => [j.id, j]));
    resort();
  }
  function resort() {
    S.order = [...S.jobs.values()].sort((a, b) => (b.created || 0) - (a.created || 0)).map((j) => j.id);
  }
  function upsert(job) {
    if (!job || !job.id) return;
    const isNew = !S.jobs.has(job.id);
    S.jobs.set(job.id, job);
    if (isNew) resort();
  }

  /* ---------- Elements -------------------------------------------------------------- */

  const el = {
    url: $('#url'), clear: $('#url-clear'), rip: $('#rip'), form: $('#capture'), field: $('#field'),
    previewWrap: $('#preview-wrap'), preview: $('#preview'), probeStatus: $('#probe-status'),
    quality: $('#quality'), qualityValue: $('#quality-value'), qualityPick: $('#quality-pick'),
    format: $('#format'), formatValue: $('#format-value'), subs: $('#subs'),
    folderBtn: $('#folder-btn'), folderName: $('#folder-name'), folderMenu: $('#folder-menu'),
    folderPath: $('#folder-path'), folderRecents: $('#folder-recents'),
    clip: $('#clip'), clipUrl: $('#clip-url'),
    downloads: $('#downloads'), list: $('#list'), listHead: $('#list-head'), count: $('#count'),
    clearFinished: $('#clear-finished'), empty: $('#empty'), emptyHelpers: $('#empty-helpers'),
    banners: $('#banners'), pulse: $('#pulse'), pulseText: $('#pulse-text'),
    settings: $('#settings'), settingsBtn: $('#settings-btn'), rowMenu: $('#row-menu'),
    quit: $('#quit-dialog'), quitCopy: $('#quit-copy'), veil: $('#veil'), toasts: $('#toasts'),
    announcer: $('#announcer'), engineBlock: $('#engine-block'), helpersBlock: $('#helpers-block'),
  };

  /* ---------- Theme ----------------------------------------------------------------- */

  function resolvedTheme() {
    const t = S.settings.theme;
    if (t === 'dark' || t === 'light') return t;
    return darkQuery.matches ? 'dark' : 'light';
  }
  function applyTheme() {
    const theme = resolvedTheme();
    document.documentElement.dataset.theme = theme;
    if (bridge.ready) {
      const dark = theme === 'dark';
      call('set_chrome', dark, dark ? '#110d0d' : '#fbf8f8', dark ? '#f4efee' : '#1f1717').catch(() => {});
    }
  }
  darkQuery.addEventListener('change', applyTheme);

  /* ---------- Settings -------------------------------------------------------------- */

  function saveSettings(patch) {
    Object.assign(S.settings, patch);
    return call('update_settings', patch).then((all) => {
      if (all && typeof all === 'object') S.settings = all;
      renderOptions();
      renderDrawer();
      return all;
    }).catch(() => {});
  }

  /* ---------- Options strip --------------------------------------------------------- */

  const VIDEO_FORMATS = [['mp4', 'MP4'], ['mkv', 'MKV'], ['webm', 'WebM']];
  const AUDIO_FORMATS = [['mp3', 'MP3'], ['m4a', 'M4A'], ['opus', 'Opus'], ['flac', 'FLAC'], ['wav', 'WAV']];
  const TIERS = [4320, 2160, 1440, 1080, 720, 480, 360, 240, 144];
  const FORMAT_HINTS = {
    mp4: 'Plays everywhere', mkv: 'Keeps every track', webm: 'Open format',
    mp3: 'Plays everywhere', m4a: 'Smaller, same quality', opus: 'Smallest files',
    flac: 'Lossless copy for editing', wav: 'Uncompressed, for editing',
  };

  function probedVideo() {
    const pv = S.preview;
    return pv && !pv.loading && pv.ok && pv.kind === 'video' && pv.forUrl === S.url ? pv : null;
  }

  function qualityLabel(q) {
    let label = q.label;
    if (q.fps && q.fps > 30) label += q.fps;
    if (q.hdr) label += ' HDR';
    return label;
  }

  function qualityOptions() {
    const pv = probedVideo();
    const pref = String(S.settings.quality || 'best');
    const opts = [];
    if (pv && pv.qualities && pv.qualities.length) {
      const top = pv.qualities[0];
      opts.push({ value: 'best', text: 'Best', detail: [qualityLabel(top), fmtBytes(top.size)].filter(Boolean).join(' · ') });
      for (const q of pv.qualities) {
        opts.push({ value: String(q.value), text: qualityLabel(q), detail: fmtBytes(q.size), tier: Number(q.value) });
      }
      if (pref !== 'best' && !opts.some((o) => o.value === pref)) {
        opts.push({ value: pref, text: `Up to ${tierLabel(Number(pref))}`, detail: '', tier: Number(pref) });
        const [best, ...rest] = opts;
        rest.sort((a, b) => b.tier - a.tier);
        return [best, ...rest];
      }
      return opts;
    }
    opts.push({ value: 'best', text: 'Best available', detail: '' });
    for (const t of TIERS) opts.push({ value: String(t), text: `Up to ${tierLabel(t)}`, detail: '' });
    if (pref !== 'best' && !opts.some((o) => o.value === pref)) {
      opts.push({ value: pref, text: `Up to ${tierLabel(Number(pref))}`, detail: '' });
    }
    return opts;
  }

  function fillSelect(select, options, value) {
    const sig = JSON.stringify(options) + '|' + value;
    if (select.dataset.sig !== sig) {
      select.replaceChildren(...options.map((o) => h('option', { value: o.value }, o.detail ? `${o.text} · ${o.detail}` : o.text)));
      select.dataset.sig = sig;
    }
    select.value = value;
    if (select.selectedIndex < 0) select.selectedIndex = 0;
  }

  function renderOptions() {
    const s = S.settings;
    const video = s.mode !== 'audio';
    for (const radio of $$('input[name="mode"]')) radio.checked = radio.value === (video ? 'video' : 'audio');

    const formats = video ? VIDEO_FORMATS : AUDIO_FORMATS;
    const fmt = video ? s.video_format : s.audio_format;
    fillSelect(el.format, formats.map(([value, text]) => ({ value, text, detail: FORMAT_HINTS[value] })), fmt);
    el.formatValue.textContent = (formats.find(([v]) => v === el.format.value) || formats[0])[1];

    el.qualityPick.hidden = !video;
    if (video) {
      const opts = qualityOptions();
      fillSelect(el.quality, opts, String(s.quality || 'best'));
      const chosen = opts.find((o) => o.value === el.quality.value) || opts[0];
      if (chosen.value === 'best') el.qualityValue.textContent = chosen.detail ? `Best · ${chosen.detail}` : 'Best';
      else el.qualityValue.textContent = chosen.detail ? `${chosen.text} · ${chosen.detail}` : chosen.text;
    }

    el.subs.hidden = !video;
    el.subs.setAttribute('aria-pressed', String(!!s.subtitles));

    el.folderName.textContent = baseName(s.folder) || 'Choose a folder';
    el.folderBtn.title = s.folder ? `Saving to ${s.folder}` : 'Choose where to save';
    el.folderBtn.setAttribute('aria-label', s.folder ? `Save folder: ${s.folder}` : 'Choose a save folder');
  }

  /* ---------- Link box and preview -------------------------------------------------- */

  let probeTimer = 0;
  let probeSeq = 0;
  const BLOCKING = new Set(['live', 'drm', 'unsupported', 'unavailable', 'geo']);

  function updateRip() {
    const pv = S.preview;
    const blocked = !!(pv && !pv.loading && !pv.ok && pv.forUrl === S.url && pv.error && BLOCKING.has(pv.error.code));
    el.rip.disabled = !S.url || blocked;
    el.clear.hidden = !el.url.value;
  }

  function onUrlInput() {
    const url = extractUrl(el.url.value);
    S.url = url;
    if (url) hideClip();
    updateRip();
    clearTimeout(probeTimer);
    if (!url) {
      probeSeq++;
      setPreview(null);
      return;
    }
    if (S.preview && S.preview.forUrl === url) return;
    probeTimer = setTimeout(() => probe(url, false), 380);
  }

  async function probe(url, playlist, hint = false) {
    clearTimeout(probeTimer);
    const seq = ++probeSeq;
    setPreview({ loading: true, forUrl: url, playlist, hint });
    el.probeStatus.textContent = 'Reading the link…';
    let res;
    try {
      res = await call('probe', url, playlist);
    } catch (err) {
      res = { ok: false, error: { code: 'unknown', title: "Couldn't read this link", hint: String((err && err.message) || err || '') } };
    }
    if (seq !== probeSeq) return;
    res = res || { ok: false, error: { code: 'unknown', title: "Couldn't read this link", hint: '' } };
    const showHint = hint || !!res.playlist_hint;
    setPreview(Object.assign({}, res, { loading: false, forUrl: url, playlist, hint: showHint }));
    el.probeStatus.textContent = res.ok ? `Found: ${res.title || 'video'}` : `${(res.error && res.error.title) || 'Problem with this link'}`;
  }

  function setPreview(pv) {
    S.preview = pv;
    renderPreview();
    renderOptions();
    updateRip();
  }

  function thumbImage(src, referer, onFail) {
    const img = h('img', { alt: '', decoding: 'async', referrerpolicy: 'no-referrer', draggable: 'false' });
    let triedProxy = false;
    img.addEventListener('error', async () => {
      if (!triedProxy && src && bridge.ready) {
        triedProxy = true;
        const data = await call('fetch_thumbnail', src, referer || '').catch(() => null);
        if (data) { img.src = data; return; }
      }
      img.remove();
      if (onFail) onFail();
    });
    img.src = src;
    return img;
  }

  function playlistToggle(pv) {
    const input = h('input', { type: 'checkbox', class: 'switch', role: 'switch' });
    input.checked = !!pv.playlist;
    input.addEventListener('change', () => probe(S.url, input.checked, true));
    return h('label', { class: 'pv-toggle' }, 'Whole playlist', input);
  }

  function renderPreview() {
    const pv = S.preview;
    const wrap = el.previewWrap;
    el.preview.classList.remove('leaving');
    if (!pv) {
      wrap.removeAttribute('data-open');
      return;
    }
    wrap.setAttribute('data-open', '');
    let content;
    if (pv.loading) {
      content = h('div', { class: 'skel', 'aria-hidden': 'true' },
        h('div', { class: 'skel-block' }),
        h('div', { class: 'skel-text' },
          h('div', { class: 'skel-line', style: 'width: 78%' }),
          h('div', { class: 'skel-line', style: 'width: 46%' }),
          h('div', { class: 'skel-caption' }, pv.playlist ? 'Reading the playlist…' : 'Reading the link…')));
    } else if (!pv.ok) {
      const err = pv.error || {};
      content = h('div', { class: 'pv-error', role: 'alert' },
        icon('i-alert'),
        h('div', null,
          h('div', { class: 'pv-error-title' }, err.title || "Couldn't read this link"),
          err.hint ? h('div', { class: 'pv-error-hint' }, err.hint) : null));
      if (pv.hint) content = h('div', { class: 'pv' , style: 'grid-template-columns: minmax(0,1fr) auto' }, content, h('div', { class: 'pv-side' }, playlistToggle(pv)));
    } else {
      const isList = pv.kind === 'playlist';
      const thumb = h('div', { class: 'pv-thumb' });
      const placeholder = () => thumb.prepend(icon(isList ? 'i-list' : 'i-video'));
      if (pv.thumbnail) thumb.append(thumbImage(pv.thumbnail, pv.url, placeholder)); else placeholder();
      if (isList && pv.count) thumb.append(h('span', { class: 'badge badge-br' }, icon('i-list'), String(pv.count)));
      else if (pv.duration) thumb.append(h('span', { class: 'badge badge-br' }, fmtClock(pv.duration)));

      const meta = [];
      const add = (text) => { if (!text) return; if (meta.length) meta.push(dot()); meta.push(h('span', null, text)); };
      if (isList) add(pv.count ? plural(pv.count, 'video') : 'Playlist');
      add(pv.site);
      add(pv.uploader);
      if (S.settings.mode === 'audio' && !isList && pv.audio_size) add(`Audio about ${fmtBytes(pv.audio_size)}`);
      if (!isList && pv.has_video === false) add('Sound only');

      content = h('div', { class: 'pv' },
        thumb,
        h('div', { class: 'pv-body' },
          h('div', { class: 'pv-title selectable', title: pv.title }, pv.title || shortUrl(pv.url)),
          h('div', { class: 'pv-meta' }, meta)),
        pv.hint ? h('div', { class: 'pv-side' }, playlistToggle(pv)) : h('div'));
    }
    el.preview.replaceChildren(content);
  }

  function clearStage() {
    el.url.value = '';
    S.url = '';
    probeSeq++;
    clearTimeout(probeTimer);
    setPreview(null);
    el.url.focus();
  }

  function takeLink(url, source) {
    el.url.value = url;
    S.url = url;
    hideClip();
    updateRip();
    if (S.settings.auto_start && source !== 'typed') {
      rip();
      return;
    }
    probe(url, false);
    el.url.focus();
    el.url.setSelectionRange(url.length, url.length);
  }

  /* ---------- Rip ------------------------------------------------------------------- */

  async function rip() {
    const url = S.url;
    if (!url || el.rip.disabled) return;
    const s = S.settings;
    const video = s.mode !== 'audio';
    const pv = S.preview && !S.preview.loading && S.preview.ok && S.preview.forUrl === url ? S.preview : null;
    const spec = {
      url: pv ? pv.url : url,
      mode: video ? 'video' : 'audio',
      fmt: video ? s.video_format : s.audio_format,
      quality: video ? String(s.quality || 'best') : 'best',
      subtitles: video && !!s.subtitles,
      subtitle_lang: s.subtitle_lang,
      playlist: !!(pv && pv.kind === 'playlist'),
    };
    if (pv) {
      Object.assign(spec, {
        title: pv.title, thumbnail: pv.thumbnail, site: pv.site, uploader: pv.uploader,
        duration: pv.duration, count: pv.count || 0,
      });
    }

    // Where the thumbnail flies from, measured before the link box resets.
    const pvThumb = pv && $('.pv-thumb', el.preview);
    const from = pvThumb ? pvThumb.getBoundingClientRect() : null;
    const pvImg = pvThumb && $('img', pvThumb);
    const flySrc = pvImg && pvImg.complete && pvImg.naturalWidth ? pvImg.currentSrc || pvImg.src : '';

    S.lastRipped = url;
    el.url.value = '';
    S.url = '';
    probeSeq++;
    clearTimeout(probeTimer);
    hideClip();
    updateRip();
    el.rip.classList.remove('fired');
    void el.rip.offsetWidth;
    el.rip.classList.add('fired');
    if (S.preview) el.preview.classList.add('leaving');

    let res;
    try {
      res = await call('add', spec);
    } catch (err) {
      res = { ok: false, error: (err && err.message) || String(err) };
    }
    if (!res || !res.ok) {
      const reason = String((res && res.error) || '');
      toast(/link/i.test(reason) ? "That doesn't look like a link Rippr can open." : `Couldn't start that download. ${reason}`, { tone: 'error' });
      el.url.value = url;
      S.url = url;
      el.preview.classList.remove('leaving');
      updateRip();
      return;
    }

    const before = measureRows();
    upsert(res.job);
    el.downloads.scrollTop = 0;
    renderList();
    renderPulse();
    const row = rows.get(res.job.id);
    if (row) {
      if (from && flySrc && !reduceMotion.matches) flyThumb(from, flySrc, row);
      else enterRow(row);
    }
    flipRows(before, res.job.id);
    setTimeout(() => { if (!S.url) setPreview(null); }, from && flySrc && !reduceMotion.matches ? 360 : 0);
    el.url.focus();
  }

  function flyThumb(from, src, row) {
    const target = row.thumb;
    const to = target.getBoundingClientRect();
    if (!to.width || !from.width) { enterRow(row); return; }
    const ghost = h('img', { class: 'ghost', src, alt: '' });
    Object.assign(ghost.style, { left: `${from.left}px`, top: `${from.top}px`, width: `${from.width}px`, height: `${from.height}px` });
    document.body.append(ghost);
    target.classList.add('awaiting');
    const sx = to.width / from.width;
    const sy = to.height / from.height;
    const anim = ghost.animate([
      { transform: 'translate(0, 0) scale(1, 1)', borderRadius: '10px', opacity: 1 },
      { transform: `translate(${to.left - from.left}px, ${to.top - from.top}px) scale(${sx}, ${sy})`, borderRadius: `${8 / sx}px / ${8 / sy}px`, opacity: 1 },
    ], { duration: 520, easing: 'cubic-bezier(.22, 1, .36, 1)' });
    // The row may rebuild its thumbnail mid-flight (a job that finishes at once),
    // so clear whichever element it has now as well as the one we aimed at.
    const done = () => { ghost.remove(); target.classList.remove('awaiting'); if (row.thumb) row.thumb.classList.remove('awaiting'); };
    anim.addEventListener('finish', done);
    anim.addEventListener('cancel', done);
    row.body.animate([{ opacity: 0, transform: 'translateX(-8px)' }, { opacity: 1, transform: 'none' }],
      { duration: 320, delay: 220, easing: 'cubic-bezier(.22, 1, .36, 1)', fill: 'backwards' });
  }

  function enterRow(row) {
    if (reduceMotion.matches) return;
    row.el.animate([{ opacity: 0, transform: 'translateY(-6px)' }, { opacity: 1, transform: 'none' }],
      { duration: 240, easing: 'cubic-bezier(.22, 1, .36, 1)' });
  }

  /* Rows already on screen glide to their new places when rows come or go. */
  function measureRows() {
    const out = new Map();
    if (reduceMotion.matches) return out;
    const view = el.downloads.getBoundingClientRect();
    for (const [id, row] of rows) {
      const r = row.el.getBoundingClientRect();
      if (r.bottom >= view.top && r.top <= view.bottom) out.set(id, r.top);
    }
    return out;
  }
  function flipRows(before, skipId) {
    if (!before || !before.size) return;
    for (const [id, top] of before) {
      if (id === skipId) continue;
      const row = rows.get(id);
      if (!row) continue;
      const dy = top - row.el.getBoundingClientRect().top;
      if (Math.abs(dy) < 1) continue;
      row.el.animate([{ transform: `translateY(${dy}px)` }, { transform: 'none' }],
        { duration: 280, easing: 'cubic-bezier(.22, 1, .36, 1)' });
    }
  }

  /* ---------- Downloads list -------------------------------------------------------- */

  const rows = new Map(); // id -> {el, thumb, img, body, title, meta, hint, bar, actions, details, sig...}
  const ACTIVE = new Set(['queued', 'running', 'processing']);
  const FINISHED = new Set(['done', 'failed', 'canceled']);
  const NO_RETRY = new Set(['drm', 'geo', 'unavailable', 'unsupported']);

  function jobTitle(job) {
    return job.title || job.item_title || shortUrl(job.url);
  }

  function specLabel(job) {
    const fmt = (job.saved_format || job.fmt || '').toUpperCase();
    if (job.mode === 'audio') return fmt;
    if (job.status === 'done') return job.resolution ? `${job.resolution} ${fmt}` : fmt;
    const q = job.quality === 'best' || !job.quality ? 'Best' : tierLabel(Number(job.quality));
    return `${q} ${fmt}`;
  }

  function develop(job) {
    switch (job.status) {
      case 'queued': return [1, 0.55];
      case 'running': {
        const p = job.progress == null ? 0 : job.progress;
        return [1 - p * 0.92, 0.55 + 0.45 * p];
      }
      case 'processing': return [0.08, 0.96];
      case 'done': return job.missing ? [0.9, 0.6] : [0, 1];
      default: return [0.85, 0.55];
    }
  }

  function createRow(job) {
    const r = { id: job.id };
    r.el = h('li', { class: 'row', dataset: { id: job.id } });
    r.body = h('div', { class: 'row-body' });
    r.title = h('div', { class: 'row-title selectable' });
    r.meta = h('div', { class: 'row-meta' });
    r.hint = h('div', { class: 'row-hint', hidden: true });
    r.bar = h('div', { class: 'bar', hidden: true, role: 'progressbar', 'aria-label': 'Progress' }, h('i'));
    r.actions = h('div', { class: 'row-actions' });
    r.body.append(r.title, r.meta, r.hint, r.bar);
    r.thumbBox = null;
    r.el.append(h('div'), r.body, r.actions);
    return r;
  }

  function buildThumb(r, job) {
    const done = job.status === 'done' && !job.missing && job.filepath;
    const kind = done ? 'button' : 'div';
    const sig = `${kind}|${job.thumbnail}|${job.mode}|${job.playlist}|${job.item_count}|${done ? 1 : 0}`;
    if (r.thumbSig === sig) return;
    r.thumbSig = sig;
    const thumb = done
      ? h('button', { type: 'button', class: 'thumb', tabindex: '-1', dataset: { act: 'open' }, 'aria-label': job.playlist ? 'Open the folder' : 'Open the file', title: job.playlist ? 'Open folder' : 'Open' })
      : h('div', { class: 'thumb' });
    const placeholder = () => thumb.prepend(icon(job.mode === 'audio' ? 'i-audio' : job.playlist ? 'i-list' : 'i-video', 'ph'));
    if (job.thumbnail) {
      const img = h('img', { alt: '', decoding: 'async', loading: 'lazy', referrerpolicy: 'no-referrer', draggable: 'false' });
      let triedCache = false;
      img.addEventListener('error', async () => {
        if (!triedCache && bridge.ready) {
          triedCache = true;
          const data = await call('job_thumbnail', job.id).catch(() => null);
          if (data) { img.src = data; return; }
        }
        img.remove();
        placeholder();
      });
      img.src = job.thumbnail;
      thumb.append(img);
    } else {
      placeholder();
    }
    if (job.mode === 'audio') thumb.append(h('span', { class: 'badge badge-bl' }, icon('i-audio')));
    if (job.playlist && job.item_count) thumb.append(h('span', { class: 'badge badge-br' }, icon('i-list'), String(job.item_count)));
    else if (job.duration) thumb.append(h('span', { class: 'badge badge-br' }, fmtClock(job.duration)));
    if (done) thumb.append(h('span', { class: 'thumb-play' }, icon('i-play')));
    if (r.thumb && r.thumb.classList.contains('awaiting')) thumb.classList.add('awaiting');
    r.el.firstChild.replaceWith(thumb);
    r.thumb = thumb;
  }

  function metaFor(job) {
    const parts = [];
    const add = (node) => { if (!node) return; if (parts.length) parts.push(dot()); parts.push(node); };
    const span = (text, cls) => (text ? h('span', { class: cls || null }, text) : null);
    const st = (name, text, cls) => h('span', { class: `st ${cls}` }, name === 'led' ? h('span', { class: 'led', 'aria-hidden': 'true' }) : icon(name), text);
    const isList = job.playlist && job.item_count > 1;

    switch (job.status) {
      case 'queued':
        add(st('i-clock', 'Waiting', 'st-muted'));
        add(span(specLabel(job)));
        if (job.subtitles) add(span('Subtitles'));
        break;
      case 'running': {
        if (isList && job.item_index) add(st('led', `Video ${job.item_index} of ${job.item_count}`, 'st-active'));
        if (job.progress == null) {
          if (!isList || !job.item_index) add(st('led', job.stage || 'Starting', 'st-active'));
          add(span(specLabel(job)));
        } else {
          if (!isList || !job.item_index) add(st('led', `${Math.floor(job.progress * 100)}%`, 'st-active'));
          else add(span(`${Math.floor(job.progress * 100)}%`));
          if (!isList && job.total) add(span(`${fmtBytes(job.downloaded)} of ${fmtBytes(job.total)}`));
          add(span(fmtSpeed(job.speed)));
          add(span(fmtEta(job.eta)));
        }
        break;
      }
      case 'processing':
        add(st('led', `${job.stage || 'Finishing'}…`, 'st-active'));
        if (isList) add(span(`Video ${job.item_index} of ${job.item_count}`));
        break;
      case 'done':
        if (job.missing) {
          add(st('i-alert', 'File moved or deleted', 'st-paused'));
        } else {
          add(st('i-check-circle', job.already && !isList ? 'Already saved' : 'Saved', 'st-done'));
          if (isList) add(span(plural(job.item_count - (job.items_failed || 0), 'video')));
          add(span(fmtBytes(job.filesize)));
          add(span(specLabel(job)));
        }
        add(span(job.site));
        if (job.finished) add(span(timeAgo(job.finished), 'grow'));
        break;
      case 'failed':
        add(st('i-alert', (job.error && job.error.title) || 'Download failed', 'st-failed'));
        break;
      case 'canceled':
        add(st('i-ban', 'Canceled', 'st-muted'));
        add(span(specLabel(job)));
        break;
      case 'interrupted':
        add(st('i-pause', 'Paused when Rippr closed', 'st-paused'));
        if (job.progress) add(span(`${Math.floor(job.progress * 100)}%`));
        break;
      default:
        add(span(job.status));
    }
    return parts;
  }

  function hintFor(job) {
    if (job.status === 'failed') {
      const e = job.error || {};
      return { text: e.hint || e.detail || '', subtle: false };
    }
    if (job.status === 'done' && job.missing) return { text: 'Rippr can download it again.', subtle: true };
    if (job.status === 'done' && job.note) return { text: job.note, subtle: true };
    if (job.status === 'running' && job.playlist && job.item_title) return { text: job.item_title, subtle: true };
    return null;
  }

  function fixLabel(job) {
    const action = job.error && job.error.action;
    if (action === 'install_ffmpeg') return 'Install FFmpeg';
    if (action === 'choose_folder') return 'Choose folder';
    if (action === 'update_engine' && S.engine && S.engine.available && S.engine.compatible && !S.engine.pending) return 'Update engine';
    return 'Retry';
  }

  function smallBtn(act, iconName, label, extra) {
    return h('button', Object.assign({ type: 'button', class: 'btn btn-sm', dataset: { act } }, extra || {}),
      icon(iconName), h('span', { class: 'lbl' }, label));
  }
  function iconBtn(act, iconName, label) {
    return h('button', { type: 'button', class: 'icon-btn icon-btn-sm', dataset: { act }, 'aria-label': label, title: label }, icon(iconName));
  }

  function actionsFor(job) {
    const out = [];
    switch (job.status) {
      case 'queued':
      case 'running':
      case 'processing':
        out.push(iconBtn('cancel', 'i-x', 'Cancel'));
        break;
      case 'done':
        if (job.missing) {
          out.push(smallBtn('retry', 'i-retry', 'Download again'));
        } else {
          out.push(smallBtn('open', job.playlist ? 'i-folder' : 'i-play', job.playlist ? 'Open folder' : 'Open', { 'aria-label': job.playlist ? 'Open the folder' : 'Open the file' }));
          out.push(iconBtn('reveal', 'i-reveal', 'Show in folder'));
        }
        out.push(iconBtn('more', 'i-more', 'More'));
        break;
      case 'failed': {
        const code = job.error && job.error.code;
        if (!NO_RETRY.has(code) || (job.error && job.error.action)) out.push(smallBtn('fix', job.error && job.error.action === 'install_ffmpeg' ? 'i-wrench' : 'i-retry', fixLabel(job)));
        out.push(iconBtn('details', 'i-log', S.expanded.has(job.id) ? 'Hide details' : 'Details'));
        out.push(iconBtn('more', 'i-more', 'More'));
        break;
      }
      case 'canceled':
        out.push(smallBtn('retry', 'i-retry', 'Retry'));
        out.push(iconBtn('more', 'i-more', 'More'));
        break;
      case 'interrupted':
        out.push(smallBtn('retry', 'i-play', 'Resume'));
        out.push(iconBtn('more', 'i-more', 'More'));
        break;
      default:
        out.push(iconBtn('more', 'i-more', 'More'));
    }
    return out;
  }

  function updateRow(r, job) {
    r.el.dataset.status = job.status;
    buildThumb(r, job);
    const [gray, dim] = develop(job);
    r.thumb.style.setProperty('--gray', gray.toFixed(3));
    r.thumb.style.setProperty('--dim', dim.toFixed(3));

    const title = jobTitle(job);
    if (r.title.textContent !== title) {
      r.title.textContent = title;
      r.title.title = title;
    }
    r.title.classList.toggle('untitled', !job.title && !job.item_title);

    const metaSig = JSON.stringify([job.status, job.progress == null ? null : Math.floor(job.progress * 1000), job.downloaded >> 16, job.total, Math.round((job.speed || 0) / 16384), job.eta == null ? null : Math.round(job.eta), job.stage, job.item_index, job.item_count, job.filesize, job.missing, job.already, job.resolution, job.saved_format, job.error && job.error.title, job.site, Math.floor((Date.now() / 1000 - (job.finished || 0)) / 60)]);
    if (r.metaSig !== metaSig) {
      r.metaSig = metaSig;
      r.meta.replaceChildren(...metaFor(job));
    }

    const hint = hintFor(job);
    r.hint.hidden = !hint || !hint.text;
    if (hint && hint.text) {
      if (r.hint.textContent !== hint.text) r.hint.textContent = hint.text;
      r.hint.classList.toggle('subtle', hint.subtle);
    }

    const running = job.status === 'running' || job.status === 'processing';
    const showBar = running || (job.status === 'interrupted' && job.progress);
    r.bar.hidden = !showBar;
    if (showBar) {
      const indeterminate = job.status === 'processing' || (job.status === 'running' && job.progress == null);
      r.bar.toggleAttribute('data-indeterminate', indeterminate);
      r.bar.toggleAttribute('data-paused', job.status === 'interrupted');
      const p = job.progress || 0;
      r.bar.style.setProperty('--p', p.toFixed(4));
      if (indeterminate) r.bar.removeAttribute('aria-valuenow');
      else r.bar.setAttribute('aria-valuenow', String(Math.round(p * 100)));
      r.bar.setAttribute('aria-valuemin', '0');
      r.bar.setAttribute('aria-valuemax', '100');
    }

    const actionSig = `${job.status}|${job.missing}|${job.playlist}|${job.error && job.error.action}|${job.error && job.error.code}|${S.expanded.has(job.id)}|${fixLabel(job)}`;
    if (r.actionSig !== actionSig) {
      r.actionSig = actionSig;
      r.actions.replaceChildren(...actionsFor(job));
    }

    renderDetails(r, job);
  }

  function renderDetails(r, job) {
    const open = S.expanded.has(job.id);
    if (!open) {
      if (r.details) { r.details.remove(); r.details = null; }
      return;
    }
    const log = S.logs.get(job.id);
    const detail = job.error && job.error.detail;
    const text = (detail ? `${detail}\n\n` : '') + (log == null ? 'Loading the log…' : log || 'No log for this download.');
    if (!r.details) {
      r.logEl = h('pre', { class: 'log', tabindex: '0', 'aria-label': 'Download log' });
      r.details = h('div', { class: 'row-details' }, r.logEl,
        h('div', { class: 'row-details-actions' },
          smallBtn('copy-log', 'i-copy', 'Copy log'),
          smallBtn('copy-link', 'i-link', 'Copy link')));
      r.el.append(r.details);
    }
    if (r.logEl.textContent !== text) {
      r.logEl.textContent = text;
      r.logEl.scrollTop = r.logEl.scrollHeight;
    }
  }

  function renderList() {
    for (const [id, r] of rows) {
      if (!S.jobs.has(id)) {
        r.el.remove();
        rows.delete(id);
      }
    }
    let prev = null;
    for (const id of S.order) {
      const job = S.jobs.get(id);
      let r = rows.get(id);
      if (!r) {
        r = createRow(job);
        rows.set(id, r);
      }
      updateRow(r, job);
      const want = prev ? prev.nextSibling : el.list.firstChild;
      if (r.el !== want) el.list.insertBefore(r.el, want);
      prev = r.el;
    }
    const total = S.jobs.size;
    el.empty.hidden = total > 0;
    el.listHead.hidden = total === 0;
    el.count.textContent = total ? String(total) : '';
    el.clearFinished.hidden = ![...S.jobs.values()].some((j) => FINISHED.has(j.status));
    renderBanners();
  }

  function renderPulse() {
    let active = 0;
    let waiting = 0;
    let speed = 0;
    for (const j of S.jobs.values()) {
      if (j.status === 'running' || j.status === 'processing') { active++; speed += j.speed || 0; }
      else if (j.status === 'queued') waiting++;
    }
    el.pulse.dataset.state = active ? 'active' : waiting ? 'waiting' : 'idle';
    const text = active
      ? `Ripping ${active}${speed > 0 ? ` · ${fmtSpeed(speed)}` : ''}${waiting ? ` · ${waiting} waiting` : ''}`
      : waiting ? `${waiting} waiting` : 'Ready';
    if (el.pulseText.textContent !== text) el.pulseText.textContent = text;
  }

  // Keep "5 min ago" honest without any pushes.
  setInterval(() => { renderList(); }, 60000);

  /* ---------- Row actions ----------------------------------------------------------- */

  el.list.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-act]');
    if (!btn) return;
    const rowEl = btn.closest('.row');
    const id = rowEl && rowEl.dataset.id;
    const job = id && S.jobs.get(id);
    if (!job) return;
    runAction(btn.dataset.act, job, btn);
  });

  async function runAction(act, job, btn) {
    const id = job.id;
    switch (act) {
      case 'open': {
        const ok = await call('open_file', id).catch(() => false);
        if (!ok) toast("Couldn't open it. The file may have been moved or deleted.", { tone: 'error' });
        break;
      }
      case 'reveal': {
        const ok = await call('show_file', id).catch(() => false);
        if (!ok) toast("Couldn't find the file. It may have been moved or deleted.", { tone: 'error' });
        break;
      }
      case 'cancel':
        call('cancel', id).catch(() => {});
        break;
      case 'retry': {
        const ok = await call('retry', id).catch(() => false);
        if (!ok) toast("Couldn't restart that download.", { tone: 'error' });
        break;
      }
      case 'fix':
        fix(job);
        break;
      case 'details':
        toggleDetails(id);
        break;
      case 'more':
        openRowMenu(job, btn);
        break;
      case 'remove':
        removeJobs([id], `Removed “${clip(jobTitle(job), 48)}”`);
        break;
      case 'copy-link':
        copyText(job.url).then((ok) => toast(ok ? 'Link copied' : "Couldn't copy the link", { tone: ok ? 'ok' : 'error' }));
        break;
      case 'copy-log': {
        const text = (job.error && job.error.detail ? `${job.error.detail}\n\n` : '') + (S.logs.get(id) || '');
        copyText(text).then((ok) => toast(ok ? 'Log copied' : "Couldn't copy the log", { tone: ok ? 'ok' : 'error' }));
        break;
      }
      case 'log':
        if (!S.expanded.has(id)) toggleDetails(id);
        break;
      default:
        break;
    }
  }

  async function fix(job) {
    const action = job.error && job.error.action;
    if (action === 'install_ffmpeg') {
      installHelper('ffmpeg', () => call('retry', job.id));
      return;
    }
    if (action === 'choose_folder') {
      const updated = await call('choose_folder').catch(() => null);
      if (!updated) return;
      S.settings = updated;
      renderOptions();
      renderDrawer();
      // A download keeps the folder it started with, so start it again in the new one.
      const res = await call('add', {
        url: job.url, mode: job.mode, fmt: job.fmt, quality: job.quality, subtitles: job.subtitles,
        subtitle_lang: job.subtitle_lang, playlist: job.playlist, title: job.title, thumbnail: job.thumbnail,
        site: job.site, uploader: job.uploader, duration: job.duration, count: job.item_count,
      }).catch(() => null);
      if (res && res.ok) {
        S.jobs.delete(job.id);
        upsert(res.job);
        resort();
        renderList();
        renderPulse();
        call('remove', [job.id]).catch(() => {});
        toast(`Trying again in ${baseName(updated.folder)}`, { tone: 'ok' });
      }
      return;
    }
    if (action === 'update_engine' && S.engine && S.engine.available && S.engine.compatible && !S.engine.pending) {
      updateEngine();
      return;
    }
    const ok = await call('retry', job.id).catch(() => false);
    if (!ok) toast("Couldn't restart that download.", { tone: 'error' });
  }

  async function toggleDetails(id) {
    if (S.expanded.has(id)) S.expanded.delete(id);
    else {
      S.expanded.add(id);
      call('job_log', id).then((text) => {
        S.logs.set(id, text || '');
        const r = rows.get(id);
        const job = S.jobs.get(id);
        if (r && job) renderDetails(r, job);
      }).catch(() => S.logs.set(id, ''));
    }
    const r = rows.get(id);
    const job = S.jobs.get(id);
    if (r && job) updateRow(r, job);
  }

  async function removeJobs(ids, message) {
    const before = measureRows();
    for (const id of ids) S.jobs.delete(id);
    resort();
    renderList();
    renderPulse();
    flipRows(before);
    const removed = await call('remove', ids).catch(() => []);
    if (removed && removed.length) {
      toast(message, {
        action: 'Undo',
        timeout: 9000,
        onAction: () => call('restore', removed).catch(() => {}),
      });
    }
  }

  el.clearFinished.addEventListener('click', () => {
    const ids = [...S.jobs.values()].filter((j) => FINISHED.has(j.status)).map((j) => j.id);
    if (ids.length) removeJobs(ids, `Cleared ${plural(ids.length, 'download')}`);
  });

  /* ---------- Row menu -------------------------------------------------------------- */

  let menuFor = null;
  let menuClosedAt = 0;
  let menuClosedFor = null;

  function openRowMenu(job, anchor) {
    if (menuClosedFor === job.id && performance.now() - menuClosedAt < 250) return;
    const items = [];
    const item = (act, iconName, text, cls) => h('button', { type: 'button', class: `menu-item ${cls || ''}`, role: 'menuitem', dataset: { act } }, icon(iconName), h('span', { class: 'menu-item-text' }, text));
    if (job.status === 'done' && !job.missing) items.push(item('reveal', 'i-reveal', 'Show in folder'));
    items.push(item('copy-link', 'i-link', 'Copy link'));
    if (!ACTIVE.has(job.status)) items.push(item('log', 'i-log', 'Show log'));
    if (!ACTIVE.has(job.status)) items.push(item('remove', 'i-x', 'Remove from list'));
    if (el.rowMenu.matches(':popover-open')) el.rowMenu.hidePopover();
    el.rowMenu.replaceChildren(...items);
    menuFor = job.id;
    el.rowMenu.showPopover();
    placePopover(el.rowMenu, anchor);
    const first = $('.menu-item', el.rowMenu);
    if (first) first.focus();
  }

  el.rowMenu.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-act]');
    if (!btn) return;
    const job = S.jobs.get(menuFor);
    el.rowMenu.hidePopover();
    if (job) runAction(btn.dataset.act, job, btn);
  });
  el.rowMenu.addEventListener('beforetoggle', (e) => {
    if (e.newState === 'closed') {
      menuClosedAt = performance.now();
      menuClosedFor = menuFor;
    }
  });

  function placePopover(pop, anchor, align = 'end') {
    const r = anchor.getBoundingClientRect();
    const pw = pop.offsetWidth;
    const ph = pop.offsetHeight;
    let left = align === 'end' ? r.right - pw : r.left;
    left = Math.max(8, Math.min(left, window.innerWidth - pw - 8));
    let top = r.bottom + 6;
    if (top + ph > window.innerHeight - 8) top = Math.max(8, r.top - ph - 6);
    pop.style.left = `${Math.round(left)}px`;
    pop.style.top = `${Math.round(top)}px`;
  }

  function menuKeys(pop) {
    pop.addEventListener('keydown', (e) => {
      const items = $$('.menu-item', pop);
      const i = items.indexOf(document.activeElement);
      if (e.key === 'ArrowDown') { e.preventDefault(); (items[i + 1] || items[0]).focus(); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); (items[i - 1] || items[items.length - 1]).focus(); }
      else if (e.key === 'Home') { e.preventDefault(); items[0].focus(); }
      else if (e.key === 'End') { e.preventDefault(); items[items.length - 1].focus(); }
    });
  }
  menuKeys(el.rowMenu);
  menuKeys(el.folderMenu);

  /* ---------- Folder menu ----------------------------------------------------------- */

  let folderClosedAt = 0;
  el.folderBtn.addEventListener('click', () => {
    if (el.folderMenu.matches(':popover-open')) { el.folderMenu.hidePopover(); return; }
    if (performance.now() - folderClosedAt < 250) return; // the click that light-dismissed it
    const s = S.settings;
    el.folderPath.textContent = s.folder || 'No folder chosen';
    const recents = (s.recent_folders || []).filter((f) => f && f !== s.folder);
    el.folderRecents.replaceChildren(...(recents.length ? [h('div', { class: 'menu-label' }, 'Recent folders')] : []),
      ...recents.map((f) => h('button', { type: 'button', class: 'menu-item', role: 'menuitem', title: f, dataset: { folder: f } },
        icon('i-folder'), h('span', { class: 'menu-item-text' }, baseName(f)))));
    el.folderMenu.showPopover();
    placePopover(el.folderMenu, el.folderBtn);
    const first = $('.menu-item', el.folderMenu);
    if (first) first.focus();
  });
  // beforetoggle fires synchronously, before the click that caused a light dismiss.
  el.folderMenu.addEventListener('beforetoggle', (e) => {
    const open = e.newState === 'open';
    el.folderBtn.setAttribute('aria-expanded', String(open));
    if (!open) {
      folderClosedAt = performance.now();
      if (el.folderMenu.contains(document.activeElement)) el.folderBtn.focus({ preventScroll: true });
    }
  });
  el.folderMenu.addEventListener('click', async (e) => {
    const btn = e.target.closest('button');
    if (!btn) return;
    el.folderMenu.hidePopover();
    if (btn.dataset.folderAction === 'open') {
      const ok = await call('open_folder').catch(() => false);
      if (!ok) toast("Couldn't open the folder.", { tone: 'error' });
    } else if (btn.dataset.folderAction === 'choose') {
      chooseFolder();
    } else if (btn.dataset.folder) {
      const updated = await call('set_folder', btn.dataset.folder).catch(() => null);
      if (updated) { S.settings = updated; renderOptions(); renderDrawer(); }
      else toast("That folder isn't available any more.", { tone: 'error' });
    }
  });

  async function chooseFolder() {
    const updated = await call('choose_folder').catch(() => null);
    if (updated) {
      S.settings = updated;
      renderOptions();
      renderDrawer();
      toast(`Saving to ${baseName(updated.folder)}`, { tone: 'ok' });
    }
  }

  /* ---------- Banners --------------------------------------------------------------- */

  let bannerSig = '';
  function renderBanners() {
    const interrupted = [...S.jobs.values()].filter((j) => j.status === 'interrupted').length;
    const en = S.engine;
    const sig = [interrupted > 1 ? interrupted : 0, en && en.pending !== en.active ? en.pending : '',
      S.appUpdate && S.appUpdate.version, [...S.dismissed].join(',')].join('|');
    // Rebuilding on every progress tick would eat clicks on the banner buttons.
    if (sig === bannerSig) return;
    bannerSig = sig;

    const out = [];
    const banner = (key, tone, iconName, text, actions) => {
      if (S.dismissed.has(key)) return;
      out.push(h('div', { class: 'banner', dataset: { tone } }, icon(iconName),
        h('div', { class: 'banner-text' }, text),
        h('div', { class: 'banner-actions' }, actions,
          h('button', { type: 'button', class: 'icon-btn icon-btn-sm', 'aria-label': 'Dismiss', title: 'Dismiss', onclick: () => { S.dismissed.add(key); renderBanners(); } }, icon('i-x')))));
    };

    if (interrupted > 1) {
      banner('interrupted', 'warn', 'i-pause',
        [h('strong', null, `${plural(interrupted, 'download')} stopped`), ' when Rippr closed.'],
        h('button', { type: 'button', class: 'btn btn-sm', onclick: () => call('resume_interrupted').catch(() => {}) }, icon('i-play'), 'Resume all'));
    }

    if (en && en.pending && en.pending !== en.active) {
      banner(`engine-${en.pending}`, 'brand', 'i-bolt',
        [h('strong', null, 'Download engine updated.'), ' Restart Rippr to start using it. Downloads in progress pick up where they left off.'],
        h('button', { type: 'button', class: 'btn btn-sm', onclick: restartApp }, 'Restart'));
    }

    if (S.appUpdate && S.appUpdate.version) {
      banner(`app-${S.appUpdate.version}`, 'brand', 'i-info',
        [h('strong', null, `Rippr ${S.appUpdate.version} is out.`), ' Get the new version from the download page.'],
        h('button', { type: 'button', class: 'btn btn-sm', onclick: () => call('open_link', 'update').catch(() => {}) }, icon('i-external'), 'Download'));
    }

    el.banners.replaceChildren(...out);
  }

  function restartApp() {
    call('restart').catch(() => {});
  }

  /* ---------- Helpers (FFmpeg, JavaScript runtime) ---------------------------------- */

  function helperModel(name) {
    const comps = S.components || {};
    const inst = S.installs[name];
    const isFF = name === 'ffmpeg';
    const info = isFF ? comps.ffmpeg : comps.js;
    const m = {
      name,
      title: isFF ? 'FFmpeg' : 'JavaScript runtime',
      available: !!(info && info.available),
      state: 'missing',
      desc: '',
      progress: null, // null: no bar, -1: unknown, 0..1
      action: null,   // 'install' | 'retry' | 'cancel'
    };
    if (inst && ['resolving', 'downloading', 'installing'].includes(inst.state)) {
      m.state = 'busy';
      m.action = 'cancel';
      if (inst.state === 'downloading' && inst.total) {
        m.desc = `Downloading… ${fmtBytes(inst.received)} of ${fmtBytes(inst.total)}`;
        m.progress = Math.min(1, inst.received / inst.total);
      } else {
        m.desc = inst.state === 'installing' ? 'Installing…' : 'Starting the download…';
        m.progress = -1;
      }
    } else if (m.available) {
      m.state = 'ok';
      const where = info.source === 'system' ? 'found on this PC' : 'installed by Rippr';
      const name2 = info.name ? info.name[0].toUpperCase() + info.name.slice(1) : 'Runtime';
      m.desc = `${isFF ? `Version ${info.version || 'unknown'}` : `${name2} ${info.version || ''}`.trim()}, ${where}`;
    } else if (inst && inst.state === 'failed') {
      m.state = 'failed';
      m.action = 'retry';
      m.desc = `Couldn't install: ${inst.error || 'unknown problem'}`;
    } else {
      m.action = 'install';
      m.desc = isFF
        ? 'Needed for HD video, MP3 and other audio formats, cover art and subtitles. About 30 MB.'
        : 'Lets YouTube downloads see every quality. Rippr installs Deno for this, about 40 MB.';
    }
    return m;
  }

  function buildHelper(m) {
    let act = null;
    if (m.action === 'cancel') act = h('button', { type: 'button', class: 'btn btn-sm', onclick: () => call('cancel_install', m.name === 'js' ? 'deno' : m.name).catch(() => {}) }, 'Cancel');
    else if (m.action === 'install') act = h('button', { type: 'button', class: 'btn btn-sm', onclick: () => installHelper(m.name) }, m.name === 'ffmpeg' ? 'Install' : 'Install Deno');
    else if (m.action === 'retry') act = h('button', { type: 'button', class: 'btn btn-sm', onclick: () => installHelper(m.name) }, 'Try again');
    const bar = m.progress == null ? null : h('div', { class: 'bar', 'data-indeterminate': m.progress < 0 ? '' : null }, h('i'));
    return h('div', { class: 'helper', dataset: { state: m.state, name: m.name } },
      h('div', { class: 'helper-icon' }, icon(m.available ? 'i-check' : m.name === 'ffmpeg' ? 'i-wrench' : 'i-bolt')),
      h('div', { class: 'helper-text' },
        h('span', { class: 'helper-name' }, m.title),
        h('span', { class: `helper-desc${m.state === 'failed' ? ' err' : ''}` }, m.desc),
        bar),
      h('div', { class: 'helper-act' }, act));
  }

  /* Helpers update in place, so a Cancel button doesn't vanish under the pointer
     while an install reports progress. */
  function renderHelperList(container, compact) {
    let prev = null;
    for (const name of ['ffmpeg', 'js']) {
      const m = helperModel(name);
      let node = container.querySelector(`.helper[data-name="${name}"]`);
      if (compact && m.available && m.state !== 'busy') {
        if (node) node.remove();
        continue;
      }
      const sig = `${m.state}|${m.action}|${m.progress == null ? 'none' : m.progress < 0 ? 'spin' : 'bar'}|${m.available}`;
      if (!node || node.dataset.sig !== sig) {
        const fresh = buildHelper(m);
        fresh.dataset.sig = sig;
        if (node) node.replaceWith(fresh); else container.insertBefore(fresh, prev ? prev.nextSibling : container.firstChild);
        node = fresh;
      }
      const desc = $('.helper-desc', node);
      if (desc.textContent !== m.desc) desc.textContent = m.desc;
      const bar = $('.bar', node);
      if (bar && m.progress != null && m.progress >= 0) bar.style.setProperty('--p', m.progress.toFixed(4));
      prev = node;
    }
  }

  function renderHelpers() {
    renderHelperList(el.helpersBlock, false);
    renderHelperList(el.emptyHelpers, true);
  }

  const afterInstall = {};
  function installHelper(name, then) {
    const key = name === 'deno' ? 'js' : name;
    const target = key === 'js' ? 'deno' : key;
    if (then) afterInstall[target] = then;
    S.installs[key] = { state: 'resolving' };
    renderHelpers();
    call('install_component', target).catch(() => {
      S.installs[key] = { state: 'failed', error: 'Rippr could not start the download' };
      renderHelpers();
    });
  }

  function onComponentProgress(p) {
    const key = p.component === 'deno' ? 'js' : p.component;
    S.installs[key] = p;
    renderHelpers();
    if (p.state === 'done') {
      toast(p.component === 'ffmpeg' ? 'FFmpeg is ready' : 'Deno is ready', { tone: 'ok' });
      const then = afterInstall[p.component];
      delete afterInstall[p.component];
      if (then) then();
      setTimeout(() => { delete S.installs[key]; renderHelpers(); }, 400);
    } else if (p.state === 'canceled') {
      delete S.installs[key];
      delete afterInstall[p.component];
      renderHelpers();
    } else if (p.state === 'failed') {
      delete afterInstall[p.component];
      toast(`Couldn't install ${p.component === 'ffmpeg' ? 'FFmpeg' : 'Deno'}. ${p.error || ''}`, { tone: 'error' });
    }
  }

  /* ---------- Download engine ------------------------------------------------------- */

  function renderEngine() {
    const en = S.engine;
    if (!en) { el.engineBlock.replaceChildren(); return; }
    const status = [];
    const actions = [];
    let tone = 'ok';
    let iconName = 'i-check-circle';
    let text;

    const prog = S.engineProgress;
    if (en.busy) {
      tone = 'brand';
      iconName = 'i-bolt';
      text = prog && prog.total ? `Downloading the update… ${Math.round((prog.received / prog.total) * 100)}%` : 'Downloading the update…';
    } else if (en.pending && en.pending !== en.active) {
      tone = 'brand';
      iconName = 'i-bolt';
      text = `Version ${en.pending} is ready. It starts working when Rippr restarts.`;
      actions.push(h('button', { type: 'button', class: 'btn btn-sm btn-primary', onclick: restartApp }, 'Restart Rippr'));
    } else if (en.available && en.compatible) {
      tone = 'brand';
      iconName = 'i-bolt';
      text = `Version ${en.latest} is available.`;
      actions.push(h('button', { type: 'button', class: 'btn btn-sm btn-primary', onclick: updateEngine }, 'Update now'));
    } else if (en.available && !en.compatible) {
      tone = 'warn';
      iconName = 'i-info';
      text = `Version ${en.latest} ${en.reason || 'needs a newer Rippr'}.`;
    } else if (en.check_error) {
      tone = 'warn';
      iconName = 'i-alert';
      text = "Couldn't check for updates. Check your connection.";
    } else {
      text = en.checked ? `Up to date. Checked ${timeAgo(en.checked)}.` : 'Not checked yet.';
    }
    status.push(h('div', { class: `engine-status ${tone}` }, icon(iconName), h('span', null, text)));
    if (!en.busy) actions.push(h('button', { type: 'button', class: 'btn btn-sm', onclick: checkEngine }, icon('i-retry'), 'Check now'));
    if (en.source === 'updated' && !en.busy) {
      actions.push(h('button', { type: 'button', class: 'btn btn-sm btn-quiet', onclick: revertEngine }, 'Use the built-in version'));
    }
    if (en.error) status.push(h('div', { class: 'engine-status warn' }, icon('i-alert'), h('span', null, en.error)));

    el.engineBlock.replaceChildren(h('div', { class: 'engine' },
      h('div', { class: 'engine-line' },
        h('strong', null, `yt-dlp ${en.active || en.bundled || ''}`.trim()),
        h('span', { class: 'tag' }, en.source === 'updated' ? 'Updated' : 'Built in')),
      status,
      h('div', { class: 'engine-actions' }, actions)));
  }

  async function checkEngine() {
    S.engineProgress = null;
    const btns = $$('.engine-actions button', el.engineBlock);
    btns.forEach((b) => { b.disabled = true; });
    const en = await call('check_engine').catch(() => null);
    if (en) S.engine = en;
    renderEngine();
    renderBanners();
    if (en && !en.available && !en.check_error) toast('The download engine is up to date', { tone: 'ok' });
  }

  async function updateEngine() {
    S.engineProgress = null;
    if (S.engine) S.engine.busy = true;
    renderEngine();
    const res = await call('update_engine').catch((err) => ({ ok: false, error: String((err && err.message) || err) }));
    const en = await call('engine').catch(() => null);
    if (en) S.engine = en;
    renderEngine();
    renderBanners();
    renderList();
    if (res && res.ok) toast('Engine update ready. Restart Rippr to use it.', { tone: 'ok', action: 'Restart', onAction: restartApp, timeout: 10000 });
    else toast(`Couldn't update the engine. ${(res && res.error) || ''}`, { tone: 'error' });
  }

  async function revertEngine() {
    const en = await call('revert_engine').catch(() => null);
    if (en) S.engine = en;
    renderEngine();
    toast('Rippr will use its built-in engine after a restart.', { action: 'Restart', onAction: restartApp, timeout: 10000 });
  }

  /* ---------- Settings drawer ------------------------------------------------------- */

  const SUB_LANGS = [
    ['en', 'English'], ['es', 'Spanish'], ['fr', 'French'], ['de', 'German'], ['it', 'Italian'],
    ['pt', 'Portuguese'], ['nl', 'Dutch'], ['sv', 'Swedish'], ['no', 'Norwegian'], ['da', 'Danish'],
    ['fi', 'Finnish'], ['pl', 'Polish'], ['cs', 'Czech'], ['tr', 'Turkish'], ['ru', 'Russian'],
    ['uk', 'Ukrainian'], ['ar', 'Arabic'], ['he', 'Hebrew'], ['hi', 'Hindi'], ['bn', 'Bengali'],
    ['ta', 'Tamil'], ['id', 'Indonesian'], ['ms', 'Malay'], ['th', 'Thai'], ['vi', 'Vietnamese'],
    ['tl', 'Filipino'], ['zh-Hans', 'Chinese (Simplified)'], ['zh-Hant', 'Chinese (Traditional)'],
    ['ja', 'Japanese'], ['ko', 'Korean'], ['el', 'Greek'], ['hu', 'Hungarian'], ['ro', 'Romanian'],
    ['fa', 'Persian'],
  ];
  (function fillLangs() {
    const select = $('#set-sub-lang');
    select.replaceChildren(...SUB_LANGS.map(([v, t]) => h('option', { value: v.toLowerCase() }, t)));
  })();

  function mirrorPick(select) {
    const mirror = $(`[data-mirror="${select.id}"]`);
    if (mirror) mirror.textContent = select.selectedOptions[0] ? select.selectedOptions[0].textContent : '';
  }

  function renderDrawer() {
    const s = S.settings;
    $('#set-folder').textContent = s.folder || 'No folder chosen';
    for (const input of $$('[data-setting]', el.settings)) {
      const key = input.dataset.setting;
      if (input.type === 'checkbox') input.checked = !!s[key];
      else {
        const value = String(s[key] == null ? '' : s[key]);
        if (input.tagName === 'SELECT' && ![...input.options].some((o) => o.value === value) && value) {
          input.append(h('option', { value }, value.toUpperCase()));
        }
        input.value = value;
        mirrorPick(input);
      }
    }
    for (const radio of $$('input[name="theme"]')) radio.checked = radio.value === (s.theme || 'system');
    $('#about-version').textContent = S.version;
    renderEngine();
    renderHelpers();
  }

  el.settings.addEventListener('change', (e) => {
    const input = e.target;
    if (input.name === 'theme') {
      saveSettings({ theme: input.value });
      S.settings.theme = input.value;
      applyTheme();
      return;
    }
    const key = input.dataset && input.dataset.setting;
    if (!key) return;
    let value = input.type === 'checkbox' ? input.checked : input.value;
    if (input.dataset.type === 'int') value = parseInt(value, 10);
    if (input.tagName === 'SELECT') mirrorPick(input);
    saveSettings({ [key]: value });
  });
  $('#set-folder-btn').addEventListener('click', chooseFolder);
  $('#open-logs').addEventListener('click', () => call('open_logs').catch(() => {}));
  for (const btn of $$('[data-link]', el.settings)) btn.addEventListener('click', () => call('open_link', btn.dataset.link).catch(() => {}));

  function openSettings() {
    if (el.settings.open) return;
    renderDrawer();
    el.settings.showModal();
    call('engine').then((en) => { if (en) { S.engine = en; renderEngine(); } }).catch(() => {});
    call('components', false).then((c) => { if (c) { S.components = c; renderHelpers(); } }).catch(() => {});
  }
  el.settingsBtn.addEventListener('click', openSettings);
  $('[data-close]', el.settings).addEventListener('click', () => el.settings.close());
  el.settings.addEventListener('click', (e) => { if (e.target === el.settings) el.settings.close(); });

  /* ---------- Options events -------------------------------------------------------- */

  for (const radio of $$('input[name="mode"]')) {
    radio.addEventListener('change', () => {
      if (!radio.checked) return;
      saveSettings({ mode: radio.value });
      renderOptions();
      renderPreview();
    });
  }
  el.format.addEventListener('change', () => {
    const video = S.settings.mode !== 'audio';
    saveSettings(video ? { video_format: el.format.value } : { audio_format: el.format.value });
    renderOptions();
  });
  el.quality.addEventListener('change', () => {
    saveSettings({ quality: el.quality.value });
    renderOptions();
  });
  el.subs.addEventListener('click', () => {
    saveSettings({ subtitles: !S.settings.subtitles });
    renderOptions();
  });

  /* ---------- Link box events ------------------------------------------------------- */

  el.url.addEventListener('input', onUrlInput);
  el.url.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && el.url.value) {
      e.preventDefault();
      clearStage();
    }
  });
  el.clear.addEventListener('click', clearStage);
  el.form.addEventListener('submit', (e) => {
    e.preventDefault();
    if (S.url) rip();
  });

  function isEditable(node) {
    return node && (node.isContentEditable || (node.tagName === 'INPUT' && !['checkbox', 'radio', 'button'].includes(node.type)) || node.tagName === 'TEXTAREA');
  }

  document.addEventListener('paste', (e) => {
    const text = (e.clipboardData && e.clipboardData.getData('text')) || '';
    const target = e.target;
    if (target === el.url) {
      const all = el.url.selectionStart === 0 && el.url.selectionEnd === el.url.value.length;
      const url = extractUrl(text);
      if (url && (all || !el.url.value)) {
        e.preventDefault();
        takeLink(url, 'paste');
      }
      return;
    }
    if (isEditable(target) || document.querySelector('dialog[open]')) return;
    const url = extractUrl(text);
    if (url) {
      e.preventDefault();
      takeLink(url, 'paste');
    } else if (text.trim()) {
      toast("That doesn't look like a link.", { tone: 'error' });
    }
  });

  document.addEventListener('keydown', (e) => {
    if (e.ctrlKey && !e.shiftKey && !e.altKey && e.key === ',') {
      e.preventDefault();
      openSettings();
    } else if (e.ctrlKey && !e.shiftKey && !e.altKey && (e.key === 'l' || e.key === 'L')) {
      e.preventDefault();
      el.url.focus();
      el.url.select();
    }
  });

  /* ---------- Drag and drop --------------------------------------------------------- */

  let dragDepth = 0;
  const dragKind = (e) => {
    const types = (e.dataTransfer && Array.from(e.dataTransfer.types)) || [];
    if (types.includes('text/uri-list') || types.includes('text/plain')) return 'link';
    if (types.includes('Files')) return 'file';
    return null;
  };
  window.addEventListener('dragenter', (e) => {
    const kind = dragKind(e);
    if (!kind) return;
    e.preventDefault();
    dragDepth++;
    if (kind === 'link' && !document.querySelector('dialog[open]')) el.veil.hidden = false;
  });
  window.addEventListener('dragover', (e) => {
    if (!dragKind(e)) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = dragKind(e) === 'link' ? 'copy' : 'none';
  });
  window.addEventListener('dragleave', (e) => {
    if (!dragKind(e)) return;
    dragDepth = Math.max(0, dragDepth - 1);
    if (!dragDepth) el.veil.hidden = true;
  });
  window.addEventListener('drop', (e) => {
    e.preventDefault();
    dragDepth = 0;
    el.veil.hidden = true;
    const dt = e.dataTransfer;
    if (!dt) return;
    const uriList = (dt.getData('text/uri-list') || '').split(/\r?\n/).find((l) => l && !l.startsWith('#'));
    const url = extractUrl(uriList || dt.getData('text/plain') || '');
    if (url) takeLink(url, 'drop');
    else if (dt.types && Array.from(dt.types).includes('Files')) toast('Drop a link from your browser, not a file.', { tone: 'error' });
    else toast("That doesn't look like a link.", { tone: 'error' });
  });

  /* ---------- Clipboard suggestion -------------------------------------------------- */

  function showClip(url) {
    el.clipUrl.textContent = shortUrl(url, 70);
    el.clip.dataset.url = url;
    el.clip.hidden = false;
  }
  function hideClip() {
    el.clip.hidden = true;
  }
  $('#clip-use').addEventListener('click', () => {
    const url = el.clip.dataset.url;
    hideClip();
    if (url) takeLink(url, 'clip');
  });
  $('#clip-dismiss').addEventListener('click', hideClip);

  async function checkClipboard() {
    if (!bridge.ready || el.url.value.trim() || document.querySelector('dialog[open]')) return;
    const res = await call('clipboard').catch(() => null);
    if (!res || !res.url) { hideClip(); return; }
    if (res.seq === S.clipSeq) return;
    S.clipSeq = res.seq;
    const recent = Date.now() / 1000 - 6 * 3600;
    if (res.url === S.lastRipped || [...S.jobs.values()].some((j) => j.url === res.url && (j.created || 0) > recent)) return;
    if (!el.url.value.trim()) showClip(res.url);
  }
  window.addEventListener('focus', () => {
    checkClipboard();
    if (bridge.ready) call('focused').catch(() => {});
  });

  /* ---------- Quit confirmation ----------------------------------------------------- */

  function openQuit(count) {
    el.quitCopy.textContent = count === 1
      ? "1 download is still going. If you quit, it picks up where it left off next time you open Rippr."
      : `${count} downloads are still going. If you quit, they pick up where they left off next time you open Rippr.`;
    if (el.settings.open) el.settings.close();
    if (!el.quit.open) el.quit.showModal();
  }
  $('#quit-keep').addEventListener('click', () => el.quit.close());
  $('#quit-go').addEventListener('click', () => call('quit', true).catch(() => {}));

  /* ---------- Toasts and announcements ---------------------------------------------- */

  function toast(message, opts = {}) {
    const { tone, action, onAction, timeout = 5000 } = opts;
    const iconName = tone === 'error' ? 'i-alert' : tone === 'ok' ? 'i-check-circle' : null;
    const node = h('div', { class: 'toast', dataset: { tone: tone || 'info' }, role: tone === 'error' ? 'alert' : 'status' },
      iconName ? icon(iconName) : null,
      h('span', { class: 'toast-msg' }, message));
    let timer = 0;
    const close = () => {
      clearTimeout(timer);
      if (!node.isConnected || node.classList.contains('leaving')) return;
      node.classList.add('leaving');
      setTimeout(() => node.remove(), reduceMotion.matches ? 0 : 170);
    };
    if (action) {
      node.append(h('button', { type: 'button', class: 'toast-action', onclick: () => { close(); if (onAction) onAction(); } }, action));
    }
    const arm = () => { clearTimeout(timer); timer = setTimeout(close, timeout); };
    node.addEventListener('mouseenter', () => clearTimeout(timer));
    node.addEventListener('mouseleave', arm);
    while (el.toasts.children.length >= 3) el.toasts.firstChild.remove();
    el.toasts.append(node);
    arm();
    return close;
  }

  function announce(text) {
    el.announcer.textContent = '';
    setTimeout(() => { el.announcer.textContent = text; }, 50);
  }

  async function copyText(text) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      const area = h('textarea', { style: 'position:fixed;left:-9999px;top:0;opacity:0' });
      area.value = text;
      document.body.append(area);
      area.select();
      let ok = false;
      try { ok = document.execCommand('copy'); } catch { ok = false; }
      area.remove();
      return ok;
    }
  }

  /* ---------- Pushed updates from Python -------------------------------------------- */

  let listFrame = 0;
  function scheduleList() {
    if (listFrame) return;
    listFrame = requestAnimationFrame(() => {
      listFrame = 0;
      renderList();
      renderPulse();
    });
  }

  window.rippr = {
    receive(batch) {
      if (!Array.isArray(batch)) return;
      let removedIds = null;
      for (const ev of batch) {
        try {
          const data = ev.data;
          switch (ev.kind) {
            case 'job':
              upsert(data);
              break;
            case 'removed':
              removedIds = removedIds || [];
              for (const id of data.ids || []) { S.jobs.delete(id); S.expanded.delete(id); removedIds.push(id); }
              resort();
              break;
            case 'finished': {
              const title = clip(data.title || 'Download', 80);
              announce(data.status === 'done' ? `Saved ${title}` : `Couldn't save ${title}`);
              if (data.status === 'failed' && S.expanded.has(data.id)) {
                call('job_log', data.id).then((t) => { S.logs.set(data.id, t || ''); scheduleList(); }).catch(() => {});
              }
              break;
            }
            case 'confirm_quit':
              openQuit(data.count || 1);
              break;
            case 'engine':
              S.engine = data;
              renderEngine();
              renderBanners();
              break;
            case 'engine_progress':
              S.engineProgress = data;
              renderEngine();
              break;
            case 'app_update':
              S.appUpdate = data;
              renderBanners();
              break;
            case 'component':
              onComponentProgress(data);
              break;
            case 'components':
              S.components = data;
              renderHelpers();
              break;
            case 'link':
              if (data && data.url) takeLink(data.url, 'drop');
              break;
            default:
              break;
          }
        } catch (err) {
          reportError(`receive(${ev && ev.kind}): ${(err && err.stack) || err}`);
        }
      }
      if (removedIds) {
        const before = measureRows();
        renderList();
        renderPulse();
        flipRows(before);
      } else {
        scheduleList();
      }
    },
  };

  /* ---------- Start-up -------------------------------------------------------------- */

  function renderAll() {
    renderOptions();
    renderPreview();
    renderList();
    renderPulse();
    renderDrawer();
    updateRip();
  }

  async function start() {
    applyTheme();
    try {
      const info = await call('init');
      if (info) {
        S.version = info.version || S.version;
        if (info.settings) S.settings = info.settings;
        S.components = info.components || null;
        S.engine = info.engine || null;
        S.appUpdate = info.app_update || null;
        setJobs(info.jobs || []);
        applyTheme();
        renderAll();
        if (info.folder_ok === false) {
          toast("Your save folder isn't available. Choose another one from the folder button.", { tone: 'error', timeout: 9000 });
        }
      }
    } catch (err) {
      reportError(`init failed: ${(err && err.stack) || err}`);
      toast("Rippr couldn't load your downloads. Try restarting it.", { tone: 'error', timeout: 9000 });
    }
    call('ui_ready').catch(() => {});
    setTimeout(checkClipboard, 300);
    if (boot.selftest) setTimeout(selfTest, 400);
  }

  async function selfTest() {
    const checks = [];
    const check = (name, ok, detail) => checks.push({ name, ok: !!ok, detail: detail == null ? '' : String(detail) });
    check('stage rendered', !!$('#url') && !!$('#rip'));
    check('rows match jobs', el.list.children.length === S.jobs.size, `${el.list.children.length}/${S.jobs.size}`);
    try {
      const c = await call('components', true);
      check('components', c && 'ffmpeg' in c, c && JSON.stringify({ ffmpeg: c.ffmpeg && c.ffmpeg.available, js: c.js && c.js.name }));
    } catch (err) { check('components', false, err); }
    try {
      const en = await call('engine');
      check('engine', en && en.active, en && `${en.active} (${en.source})`);
    } catch (err) { check('engine', false, err); }
    const sample = 'https://www.youtube.com/watch?v=jNQXAC9IVRw';
    el.url.value = sample;
    onUrlInput();
    check('rip arms on a link', !el.rip.disabled);
    try {
      const p = await call('probe', sample, false);
      check('probe', p && p.ok, p && (p.ok ? `${p.title} · ${(p.qualities || []).length} qualities` : p.error && p.error.title));
    } catch (err) { check('probe', false, err); }
    clearStage();
    openSettings();
    check('settings open', el.settings.open);
    el.settings.close();
    check('no page errors', pageErrors.length === 0, pageErrors.slice(0, 3).join(' | '));
    const ok = checks.every((c) => c.ok);
    call('selftest_report', { ok, checks, version: S.version, theme: resolvedTheme(), size: [window.innerWidth, window.innerHeight] }).catch(() => {});
  }

  // First paint from the data Python put in the page, before the bridge is up.
  setJobs(boot.jobs || []);
  applyTheme();
  renderAll();
  if (window.pywebview && window.pywebview.api && typeof window.pywebview.api.init === 'function') onBridgeReady();
})();
