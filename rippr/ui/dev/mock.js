/* Development stand-in for Rippr's Python side, so the UI can be opened in a
   normal browser (index.html?state=busy&theme=light). Never shipped: the app
   strips <script data-dev> tags when it builds the page.

   ?state=  empty | busy (default) | probe | playlist | error | settings | quit | drop | menu
   ?theme=  dark | light | system
   ?width=  (ignored here; set the window size in the browser)                    */
(() => {
  if (window.pywebview) return; // inside the real app
  const params = new URLSearchParams(location.search);
  const state = params.get('state') || 'busy';
  const now = Date.now() / 1000;

  const thumb = (hue, shape = 0) => {
    const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 180">
      <defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
        <stop offset="0" stop-color="hsl(${hue} 70% 46%)"/><stop offset="1" stop-color="hsl(${(hue + 40) % 360} 65% 22%)"/>
      </linearGradient></defs>
      <rect width="320" height="180" fill="url(#g)"/>
      ${shape === 0 ? '<circle cx="230" cy="70" r="38" fill="hsl(50 95% 70%)" opacity=".85"/><path d="M0 150 L90 95 L160 140 L230 100 L320 150 L320 180 L0 180Z" fill="rgba(0,0,0,.35)"/>'
        : shape === 1 ? '<rect x="40" y="40" width="110" height="100" rx="12" fill="rgba(255,255,255,.18)"/><circle cx="220" cy="95" r="52" fill="rgba(0,0,0,.25)"/>'
        : '<path d="M60 140 Q160 20 260 140" stroke="rgba(255,255,255,.55)" stroke-width="10" fill="none"/><circle cx="160" cy="62" r="14" fill="#fff" opacity=".8"/>'}
    </svg>`;
    return 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg);
  };

  const settings = {
    folder: 'C:\\Users\\Sam\\Downloads',
    recent_folders: ['C:\\Users\\Sam\\Downloads', 'D:\\Music\\Rips', 'C:\\Users\\Sam\\Videos\\Clips'],
    mode: 'video', quality: '1080', video_format: 'mp4', audio_format: 'mp3', subtitles: false,
    subtitle_lang: 'en', theme: params.get('theme') || 'dark', concurrency: 2, filename_id: false,
    audio_cover: true, cookies_browser: 'auto', auto_start: false, auto_update_engine: true,
    last_engine_check: now - 7200, window: null,
  };

  let seq = 0;
  const id = () => 'job' + (++seq).toString(16).padStart(6, '0');
  const job = (o) => Object.assign({
    id: id(), url: 'https://www.youtube.com/watch?v=dQw4w9WgXcQ', mode: 'video', quality: '1080', fmt: 'mp4',
    subtitles: false, subtitle_lang: 'en', folder: settings.folder, playlist: false, filename_id: false,
    audio_cover: true, title: '', thumbnail: '', site: 'YouTube', uploader: '', duration: null, video_id: '',
    ie: 'Youtube', status: 'queued', stage: '', progress: null, downloaded: 0, total: 0, speed: null, eta: null,
    item_index: 0, item_count: 0, item_title: '', items_failed: 0, filepath: '', filesize: 0, resolution: '',
    saved_format: '', note: '', error: null, already: false, cookies_used: '', created: now, started: 0,
    finished: 0, filename: '', missing: false,
  }, o);

  let jobs = [];
  if (state !== 'empty') {
    jobs = [
      job({ title: 'Lofi beats to study to, live from the rooftop: a 3 hour mix for deep focus', uploader: 'Rooftop Radio', thumbnail: thumb(260, 0), duration: 10830, status: 'running', progress: 0.42, downloaded: 312e6, total: 742e6, speed: 6.2e6, eta: 71, created: now - 30, stage: 'Downloading' }),
      job({ title: 'How suspension bridges actually work', uploader: 'Practical Engineering', thumbnail: thumb(200, 1), duration: 914, status: 'processing', progress: 1, stage: 'Merging video and audio', created: now - 60 }),
      job({ title: 'Summer festival highlights 2026', uploader: 'Wanderlust', site: 'Vimeo', url: 'https://vimeo.com/123456', thumbnail: thumb(20, 2), duration: 245, status: 'queued', created: now - 90 }),
      job({ title: 'Spring Playlist: 24 tracks', playlist: true, item_count: 24, item_index: 7, item_title: 'Golden Hour (Acoustic)', mode: 'audio', fmt: 'mp3', quality: 'best', thumbnail: thumb(320, 0), status: 'running', progress: 0.27, speed: 2.1e6, eta: 380, created: now - 120, site: 'YouTube' }),
      job({ title: 'Ocean waves at night (10 hours, no ads)', uploader: 'Calm Sounds', mode: 'audio', fmt: 'mp3', thumbnail: thumb(210, 2), duration: 36000, status: 'done', filepath: settings.folder + '\\Ocean waves at night.mp3', filesize: 287e6, saved_format: 'MP3', finished: now - 300, created: now - 400 }),
      job({ title: 'The best street food in Bangkok', uploader: 'Mark Wiens', thumbnail: thumb(35, 1), duration: 1260, status: 'done', resolution: '1080p', saved_format: 'MP4', filepath: settings.folder + '\\The best street food in Bangkok.mp4', filesize: 412e6, finished: now - 3600, created: now - 3700, note: 'No English subtitles', subtitles: true }),
      job({ title: '', url: 'https://www.instagram.com/reel/C9xyz123abc/', site: 'Instagram', status: 'failed', created: now - 4000, finished: now - 3990, error: { code: 'login', title: 'This needs a sign-in', hint: 'Sign in to Instagram in Firefox, then retry. Rippr borrows that sign-in.', action: 'retry', detail: 'instagram: Requested content is not available, rate-limit reached or login required' } }),
      job({ title: 'Building a tiny cabin by hand: full timelapse', uploader: 'Off Grid Living', thumbnail: thumb(120, 0), duration: 2700, status: 'interrupted', progress: 0.63, created: now - 5000 }),
      job({ title: 'Private family video', url: 'https://www.youtube.com/watch?v=private01', status: 'failed', created: now - 6000, finished: now - 5990, error: { code: 'unavailable', title: "This video isn't available", hint: 'It may have been deleted or made private.', action: null, detail: 'Video unavailable. This video has been removed by the uploader' } }),
      job({ title: 'Morning yoga, 20 minutes', uploader: 'Yoga with Kim', thumbnail: thumb(150, 2), duration: 1200, status: 'canceled', created: now - 7000 }),
      job({ title: 'Old concert recording', uploader: 'Archive', thumbnail: thumb(0, 1), duration: 5400, status: 'done', missing: true, resolution: '720p', saved_format: 'MKV', filesize: 1.2e9, filepath: 'C:\\old\\concert.mkv', finished: now - 90000, created: now - 90100 }),
    ];
  }
  const byId = new Map(jobs.map((j) => [j.id, j]));
  const trash = new Map();
  const missingHelpers = state === 'empty';
  const components = {
    ffmpeg: missingHelpers ? { available: false, dir: null, version: null, source: null, ffprobe: false }
      : { available: true, dir: 'C:\\ffmpeg\\bin', version: '8.1', source: 'system', ffprobe: true },
    js: missingHelpers ? { available: false, name: null, version: null, source: null, runtimes: [] }
      : { available: true, name: 'deno', version: '2.6.1', source: 'rippr', runtimes: [] },
  };
  const engine = { active: '2026.12.12', bundled: '2026.12.12', source: 'bundled', error: null, pending: null, latest: '2026.12.12', available: false, compatible: true, reason: '', check_error: null, checked: now - 7200, busy: false, auto: true };

  window.__RIPPR_BOOT__ = { version: '2.0.0', settings, jobs: jobs.slice().reverse(), selftest: false };

  const push = (kind, data) => setTimeout(() => window.rippr && window.rippr.receive([{ kind, data }]), 0);
  const pub = (j) => Object.assign({}, j);
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));

  function simulate(j) {
    j.status = 'running'; j.progress = null; j.stage = 'Starting'; j.started = Date.now() / 1000;
    push('job', pub(j));
    let p = 0;
    const total = 180e6 + Math.random() * 300e6;
    const tick = setInterval(() => {
      if (j.status !== 'running') { clearInterval(tick); return; }
      p = Math.min(1, p + 0.035 + Math.random() * 0.03);
      Object.assign(j, { progress: p, downloaded: total * p, total, speed: 4e6 + Math.random() * 4e6, eta: (1 - p) * 30 });
      push('job', pub(j));
      if (p >= 1) {
        clearInterval(tick);
        Object.assign(j, { status: 'processing', stage: j.mode === 'audio' ? 'Converting to MP3' : 'Merging video and audio' });
        push('job', pub(j));
        setTimeout(() => {
          if (j.status !== 'processing') return;
          Object.assign(j, { status: 'done', stage: '', finished: Date.now() / 1000, filesize: total, resolution: j.mode === 'video' ? '1080p' : '', saved_format: j.fmt.toUpperCase(), filepath: settings.folder + '\\' + (j.title || 'video') + '.' + j.fmt });
          push('job', pub(j));
          push('finished', { id: j.id, status: 'done', title: j.title });
        }, 1500);
      }
    }, 300);
  }

  const qualities = [
    { value: '2160', label: '4K', size: 1.9e9, fps: 60, hdr: true, tier: 2160 },
    { value: '1440', label: '1440p', size: 980e6, fps: 60, hdr: false, tier: 1440 },
    { value: '1080', label: '1080p', size: 512e6, fps: 60, hdr: false, tier: 1080 },
    { value: '720', label: '720p', size: 244e6, fps: 30, hdr: false, tier: 720 },
    { value: '480', label: '480p', size: 98e6, fps: 30, hdr: false, tier: 480 },
    { value: '360', label: '360p', size: 61e6, fps: 30, hdr: false, tier: 360 },
  ];

  const api = {
    async init() { return { version: '2.0.0', settings, jobs: [...byId.values()].sort((a, b) => b.created - a.created).map(pub), components, engine, app_update: state === 'busy' ? { version: '2.1.0', url: '#' } : null, interrupted: [...byId.values()].filter((j) => j.status === 'interrupted').length, folder_ok: true }; },
    async ui_ready() { return true; },
    async log_js_error(m) { console.error('[page error]', m); return true; },
    async probe(url, playlist) {
      await wait(state === 'probe' ? 200 : 900);
      if (/fail|nope/.test(url)) return { ok: false, url, error: { code: 'unsupported', title: "Rippr can't read this link", hint: 'Check that it opens a video or playlist page, not a search or a home feed.', action: null, detail: 'Unsupported URL' } };
      if (/live/.test(url)) return { ok: false, url, error: { code: 'live', title: 'This is a live stream', hint: 'Rippr can save it after the stream ends.', action: null, detail: 'is live' } };
      if (playlist || /playlist\?/.test(url)) return { ok: true, kind: 'playlist', url: 'https://www.youtube.com/playlist?list=PL123', id: 'PL123', title: 'Spring Playlist: Acoustic Covers', uploader: 'Indie Mixes', duration: null, site: 'YouTube', is_live: false, thumbnail: thumb(320, 0), playlist_hint: false, count: 24, entries: ['Golden Hour', 'Riptide', 'Holocene', 'Bloom'], qualities: [], audio_size: null, has_video: true, has_audio: true, cookies: '' };
      return { ok: true, kind: 'video', url: url.split('&list=')[0], id: 'abc123', title: 'A drone flight over Iceland’s highlands in 4K: glaciers, black sand and waterfalls', uploader: 'Nordic Skies', duration: 754, site: 'YouTube', is_live: false, thumbnail: thumb(190, 0), playlist_hint: /list=/.test(url), qualities, audio_size: 11.8e6, has_video: true, has_audio: true, cookies: '' };
    },
    async add(spec) {
      if (!/^https?:\/\//.test(spec.url)) return { ok: false, error: 'not a link' };
      const j = job({ url: spec.url, mode: spec.mode, fmt: spec.fmt, quality: spec.quality, subtitles: spec.subtitles, playlist: spec.playlist, title: spec.title || '', thumbnail: spec.thumbnail || '', site: spec.site || 'YouTube', uploader: spec.uploader || '', duration: spec.duration || null, item_count: spec.count || 0, created: Date.now() / 1000 });
      byId.set(j.id, j);
      setTimeout(() => simulate(j), 400);
      return { ok: true, job: pub(j) };
    },
    async cancel(jid) { const j = byId.get(jid); if (!j) return false; j.status = 'canceled'; j.progress = null; push('job', pub(j)); return true; },
    async retry(jid) { const j = byId.get(jid); if (!j) return false; Object.assign(j, { status: 'queued', error: null, missing: false, progress: null }); push('job', pub(j)); setTimeout(() => simulate(j), 500); return true; },
    async remove(ids) { const out = []; for (const i of ids) { const j = byId.get(i); if (j) { byId.delete(i); trash.set(i, j); out.push(i); } } push('removed', { ids: out }); return out; },
    async restore(ids) { let n = 0; for (const i of ids) { const j = trash.get(i); if (j) { trash.delete(i); byId.set(i, j); push('job', pub(j)); n++; } } return n; },
    async clear_finished() { return api.remove([...byId.values()].filter((j) => ['done', 'failed', 'canceled'].includes(j.status)).map((j) => j.id)); },
    async resume_interrupted() { const list = [...byId.values()].filter((j) => j.status === 'interrupted'); list.forEach((j) => api.retry(j.id)); return list.length; },
    async job_log(jid) { await wait(150); return `Rippr 2.0.0 · video · mp4 · quality 1080\n[youtube] Extracting URL: ${(byId.get(jid) || {}).url}\n[youtube] abc123: Downloading webpage\n[youtube] abc123: Downloading tv client config\n[info] abc123: Downloading 1 format(s): 299+140\nERROR: [instagram] C9xyz123abc: Requested content is not available, rate-limit reached or login required`; },
    async job_thumbnail() { return null; },
    async fetch_thumbnail() { return null; },
    async open_file() { return true; },
    async show_file() { return true; },
    async open_folder() { return true; },
    async choose_folder() { settings.folder = 'D:\\Music\\Rips'; settings.recent_folders = [settings.folder, ...settings.recent_folders.filter((f) => f !== settings.folder)]; return Object.assign({}, settings); },
    async set_folder(path) { settings.folder = path; settings.recent_folders = [path, ...settings.recent_folders.filter((f) => f !== path)]; return Object.assign({}, settings); },
    async open_logs() { return true; },
    async open_link() { return true; },
    async update_settings(patch) { Object.assign(settings, patch); return Object.assign({}, settings); },
    async clipboard() { return state === 'busy' || state === 'empty' ? { url: 'https://youtu.be/9bZkp7q19f0', seq: 7 } : { url: '', seq: 1 }; },
    async set_chrome() { return true; },
    async focused() { return true; },
    async components() { return components; },
    async install_component(name) {
      const total = name === 'ffmpeg' ? 31e6 : 42e6;
      push('component', { component: name, state: 'resolving' });
      let got = 0;
      const t = setInterval(() => {
        got = Math.min(total, got + total / 12);
        push('component', { component: name, state: 'downloading', received: got, total });
        if (got >= total) {
          clearInterval(t);
          push('component', { component: name, state: 'installing' });
          setTimeout(() => {
            if (name === 'ffmpeg') components.ffmpeg = { available: true, dir: 'x', version: '8.1', source: 'rippr', ffprobe: true };
            else components.js = { available: true, name: 'deno', version: '2.6.1', source: 'rippr', runtimes: [] };
            push('component', { component: name, state: 'done', version: '8.1' });
            push('components', components);
          }, 700);
        }
      }, 250);
      return true;
    },
    async cancel_install(name) { push('component', { component: name, state: 'canceled' }); return true; },
    async engine() { return engine; },
    async check_engine() { await wait(600); engine.checked = Date.now() / 1000; engine.latest = '2026.12.19'; engine.available = true; return engine; },
    async update_engine() { engine.busy = true; push('engine', engine); for (let i = 1; i <= 5; i++) { await wait(300); push('engine_progress', { state: 'downloading', file: 1, files: 1, received: i * 6e5, total: 3e6 }); } engine.busy = false; engine.pending = engine.latest; engine.available = false; return { ok: true }; },
    async revert_engine() { engine.source = 'bundled'; return engine; },
    async restart() { location.reload(); return true; },
    async quit() { document.body.innerHTML = '<p style="padding:40px;font:16px system-ui">The window would close now.</p>'; return true; },
    async selftest_report(r) { console.log('selftest', r); return true; },
  };

  window.pywebview = { api, platform: 'mock' };
  window.addEventListener('load', () => {
    window.dispatchEvent(new CustomEvent('pywebviewready'));
    const click = (sel) => setTimeout(() => { const n = document.querySelector(sel); if (n) n.click(); }, 300);
    const paste = (url) => setTimeout(() => {
      const input = document.querySelector('#url');
      input.value = url;
      input.dispatchEvent(new Event('input'));
    }, 200);
    if (state === 'settings') click('#settings-btn');
    if (state === 'quit') push('confirm_quit', { count: 3 });
    if (state === 'probe') paste('https://www.youtube.com/watch?v=abc123&list=PL123');
    if (state === 'playlist') paste('https://www.youtube.com/playlist?list=PL123');
    if (state === 'error') paste('https://example.com/nope');
    if (state === 'drop') setTimeout(() => { document.querySelector('#veil').hidden = false; }, 200);
    if (state === 'menu') click('#folder-btn');
  });
})();
