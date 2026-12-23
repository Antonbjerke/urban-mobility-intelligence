// What the page shows and what happens on every click. Data loading is in dash.js.
(() => {
const TRIP = 9.6 / 9.0;      // pounds per trip: TfL's cycle hire income divided by its hires, 2025/26
const DRIVER = 20;           // pounds per hour: London Living Wage plus tax, pension and holiday
const gbp = (v, d = 0) => '£' + d3.format(`,.${d}f`)(v);
const num = d3.format(',.0f'), one = d3.format(',.1f');
const few = (v) => (v < 0.05 ? '0' : v < 10 ? one(v) : num(v));                                  // 0.4, 3.1, 24
const about = (v) => num(v >= 1000 ? Math.round(v / 100) * 100 : v >= 100 ? Math.round(v / 10) * 10 : v);   // 4,137 -> 4,100
const say = (v) => (v < 100 ? few(v) : about(v));                                                // in a sentence: 3.1, 24, 720
const plural = (n, word) => `${num(n)} ${word}${Math.round(n) === 1 ? '' : 's'}`;
const pct = (v) => (v > 0 && v < 1 ? '<1%' : Math.round(v) + '%');   // v is 0 to 100
const dayName = (day) => (day === 'weekend' ? 'weekend day' : 'weekday');
const hh = (h) => String(((+h % 24) + 24) % 24).padStart(2, '0') + ':00';
const C = dash.colors;
const DEF = { day: 'weekday', show: 'lost', hour: '', area: '', station: '', part: 'all', am: 'lost', sm: 'lost', sort: 'lost', who: 'lost', refill: 20, round: '', shift: 'morning', nvans: 2, pv: 1, find: '', q: 0, nv: 10, na: 8, nh: 8, nl: 10 };
const P = () => { const p = dash.params(), o = { ...DEF }; for (const k in o) if (p[k] !== undefined && p[k] !== null) o[k] = p[k]; return o; };
const rows = (id) => { const s = dash.data(id); return s.status === 'ok' ? s.data : null; };
const memo = new WeakMap();
function once(key, name, fn) { if (!memo.has(key)) memo.set(key, {}); const m = memo.get(key); return m[name] ?? (m[name] = fn()); }
const numbers = (text) => text.split(',').map(Number);
// station_id|day -> {empty, full, trips, lost}, 24 numbers each
const profiles = () => { const p = rows('profiles'); return p && once(p, 'map', () => new Map(p.map((r) => [r.station_id + '|' + r.day_type, { empty: numbers(r.empty_pct), full: numbers(r.full_pct), trips: numbers(r.trips), returned: numbers(r.returned), lost: numbers(r.lost) }]))); };
const byId = () => { const s = rows('stations'); return s && once(s, 'id', () => new Map(s.map((r) => [String(r.station_id), r]))); };
const current = () => { const m = byId(); if (!m) return null; const a = P().area; return m.get(String(P().station)) || d3.least([...m.values()].filter((r) => !a || r.borough === a), (r) => r.loss_rank); };
const areaNow = () => { const b = rows('boroughs'); return b && (b.find((r) => r.borough === P().area) || d3.greatest(b, (r) => r.lost)); };

// ---------- numbers worked out on the page
dash.calc('by_hour', {
  title: 'City totals by hour', description: 'Trips lost and share of stations empty or full per hour, for all stations or the chosen area.', inputs: ['profiles', 'stations'],
  fn: (profiles, stations) => {
    const area = dash.params().area || '', inside = new Set(stations.filter((s) => !area || s.borough === area).map((s) => s.station_id));
    const out = [];
    for (const day of ['weekday', 'weekend']) {
      const list = profiles.filter((r) => r.day_type === day && inside.has(r.station_id)), sum = (col) => { const t = Array(24).fill(0); for (const r of list) r[col].split(',').forEach((v, h) => { t[h] += +v; }); return t; };
      const lost = sum('lost'), empty = sum('empty_pct'), full = sum('full_pct'), n = list.length || 1, mean = (a) => a.reduce((x, y) => x + y, 0) / 24;
      for (let h = 0; h < 24; h++) out.push({ key: day + '-' + h, day_type: day, hour: h, lost: lost[h], empty_pct: empty[h] / n, full_pct: full[h] / n });
      out.push({ key: day + '-all', day_type: day, hour: null, lost: lost.reduce((x, y) => x + y, 0), empty_pct: mean(empty) / n, full_pct: mean(full) / n });
    }
    return out;
  },
});
dash.calc('round', {
  title: 'Planned van round', description: 'Totals for the stations ticked in the refill list.', inputs: ['refill'],
  fn: (refill) => {
    const p = dash.params(), picked = new Set(String(p.round || '').split(' ').filter(Boolean)), list = refill.filter((v) => picked.has(v.id) && v.day_type === (p.day || 'weekday'));
    return [{ stops: list.length, bikes: list.reduce((t, v) => t + v.bikes, 0), lost: list.reduce((t, v) => t + v.lost, 0) }];
  },
});
dash.calc('whatif', {
  title: 'What-if result', description: 'Trips lost with the chosen assumption, and what is won back if the worst stations never run empty.', inputs: ['stations'],
  fn: (stations) => {
    const p = dash.params(), who = p.who || 'lost', n = p.refill ?? 20, loss = stations.map((s) => s[who]).sort((a, b) => b - a);
    const before = loss.reduce((a, b) => a + b, 0), saved = loss.slice(0, n).reduce((a, b) => a + b, 0);
    return [{ before, saved, gbp: saved * 9.6 / 9.0, share: before ? saved / before : 0 }];
  },
});

// the vans that are part of the chosen plan: what the route promises, and what it won back on days it had not seen
dash.calc('plan_sum', {
  title: 'Refill plan totals', description: 'Totals for the chosen day type, shift, area and number of vans.', inputs: ['plan', 'plan_test'],
  fn: (plan, tests) => {
    const p = dash.params(), n = +(p.nvans ?? 2), chosen = (r) => r.day_type === (p.day || 'weekday') && r.shift === (p.shift || 'morning') && r.area === (p.area || '') && r.van <= n;
    const sum = (rows, f) => rows.reduce((t, r) => t + r[f], 0), list = plan.filter(chosen), vans = Math.max(0, ...list.map((r) => r.van));
    const test = tests.filter((r) => chosen(r) && r.van <= vans), net = (r) => r.won - r.lost_at_source;      // trips won back, minus trips lost where the bikes came from
    const won = Math.max(0, test.reduce((t, r) => t + net(r), 0)), last = test.find((r) => r.van === vans);
    return [{ vans, stops_add_up_to: sum(list, 'trips_won'), won, last_van: last ? net(last) : 0, days: test.length ? test[0].days : 0, bikes: sum(list.filter((r) => r.action === 'leave'), 'bikes'), km: sum(list, 'km'), per_hour: vans ? won * 9.6 / 9.0 / (vans * 6) : 0 }];
  },
});

dash.calc('best_van', {
  title: 'Best extra van', description: 'The highest tested value per hour of any single van and shift.', inputs: ['plan_test'],
  fn: (tests) => [{ per_hour: Math.max(0, ...tests.map((r) => (r.won - r.lost_at_source) * 9.6 / 9.0 / 6)) }],
});

// ---------- navigation
const TABS = ['map', 'now', 'vans', 'areas', 'station', 'whatif'].filter((t) => document.getElementById(t));
let live = { status: 'none' };        // what TfL's live feed said the last time it was read
function open(tab, link = true) {
  if (!TABS.includes(tab)) return;
  TABS.forEach((t) => document.querySelectorAll('#' + t).forEach((s) => { s.hidden = t !== tab; }));
  document.querySelectorAll('.bk-tabs [data-tab]').forEach((b) => { const on = b.dataset.tab === tab; b.setAttribute('aria-selected', String(on)); if (on && link) b.scrollIntoView({ block: 'nearest', inline: 'nearest' }); });
  if (tab !== 'map') stop();
  if (tab === 'now' && live.status !== 'reading' && !(live.read > Date.now() - 5 * 60000)) readLive();
  if (P().find) choose(null);
  if (link) dash.setLink(tab);
}
const on = (sel, type, fn) => document.querySelectorAll(sel).forEach((e) => e.addEventListener(type, fn));
// The frame around the chosen button is for the keyboard. After a click it is only in the way.
for (const [type, mouse] of [['pointerdown', true], ['keydown', false]]) document.addEventListener(type, () => document.querySelectorAll('.bk').forEach((e) => e.classList.toggle('bk-mouse', mouse)), true);
on('.bk-tabs [data-tab]', 'click', (e) => open(e.currentTarget.dataset.tab));
const toTop = () => document.querySelectorAll('.bk-tabs').forEach((t) => t.scrollIntoView({ block: 'start' }));
function goStation(id) { dash.setParams({ station: String(id), find: '' }); open('station'); toTop(); }
function pick(id) { dash.setParams({ station: String(id), find: '' }); }

on('[data-set]', 'click', (e) => { const [k, v] = e.currentTarget.dataset.set.split('='); if (k === 'hour') stop(); dash.setParams({ [k]: v }); });
dash.onData(() => {
  const p = P();
  document.querySelectorAll('[data-set]').forEach((b) => { const [k, v] = b.dataset.set.split('='); b.setAttribute('aria-pressed', String(String(p[k]) === v)); });
  document.querySelectorAll('[data-explain]').forEach((e) => { e.hidden = e.dataset.explain !== p.sm; });
  document.querySelectorAll('#refill').forEach((e) => { if (document.activeElement !== e) e.value = p.refill; });
  // no schedule when there is nothing to win
  const sum = rows('plan') && rows('plan_sum'), none = sum && sum[0].won < 0.5; document.querySelectorAll('#plan-kpis, #plan > .bk-split').forEach((e) => { e.hidden = !!none; });
  const v = vanList(); document.querySelectorAll('#more-vans').forEach((b) => { b.hidden = !v || v.length <= p.nv; });
  const a = areaNow(); document.querySelectorAll('#more-area').forEach((b) => { b.hidden = !a || a.stations <= p.na; });
  const h = habits(); document.querySelectorAll('#more-habits').forEach((b) => { b.hidden = !h || h.length <= p.nh; });
  const l = goFirst(); document.querySelectorAll('#more-live').forEach((b) => { b.hidden = !l || l.length <= p.nl; });
  document.querySelectorAll('#bring-first, .bk-live').forEach((e) => { e.hidden = !l; });
});
on('.bk-find', 'input', (e) => dash.setParams({ find: e.currentTarget.value.slice(0, 40) }));
on('.bk-find', 'keydown', (e) => { if (e.key === 'Enter') { const h = hits(); if (h.length) choose(h[0].station_id); } if (e.key === 'Escape') choose(null); });
function choose(id) {
  document.querySelectorAll('.bk-find').forEach((i) => { i.value = ''; });
  if (id === null) { dash.setParams({ find: '' }); return; }
  if (P().area && byId().get(String(id)).borough !== P().area) dash.setParams({ area: '' });
  pick(id); zoomTo = showTip = String(id); dash.draw('mapdots');
}
const plain = (t) => String(t).toLowerCase().replace(/[’'.]/g, '').replace(/\s+/g, ' ').trim();
function hits() { const s = rows('stations'), f = plain(P().find); return !s || f.length < 2 ? [] : s.filter((r) => f.split(' ').every((w) => plain(r.name).includes(w))); }
document.addEventListener('click', (e) => { if (P().find && !e.target.closest('.bk-search')) choose(null); });
on('#refill', 'input', (e) => dash.setParams({ refill: +e.currentTarget.value }));
on('[data-go]', 'click', (e) => { open(e.currentTarget.dataset.go); toTop(); });
on('[data-plan]', 'click', () => { stop(); const hr = P().hour; dash.setParams({ pv: 1, shift: hr === '' ? P().shift : +hr >= 17 ? 'evening' : +hr >= 11 ? 'midday' : 'morning' }); open('vans'); document.querySelectorAll('#best').forEach((e) => e.scrollIntoView({ block: 'start' })); });
on('#copy-plan', 'click', async () => {
  let ok = true; try { await navigator.clipboard.writeText(planText()); } catch { ok = false; }
  document.querySelectorAll('#copied').forEach((e) => { e.hidden = !ok; }); document.querySelectorAll('#not-copied').forEach((e) => { e.hidden = ok; });
  setTimeout(() => document.querySelectorAll('#copied, #not-copied').forEach((e) => { e.hidden = true; }), 2500);
});
on('#more-vans', 'click', () => dash.setParams({ nv: P().nv + 15 }));
on('#more-area', 'click', () => dash.setParams({ na: P().na + 20 }));
on('#more-habits', 'click', () => dash.setParams({ nh: P().nh + 15 }));
on('#more-live', 'click', () => dash.setParams({ nl: P().nl + 10 }));
on('#read-again', 'click', () => { if (live.status !== 'reading') readLive(); });
on('#clear-round', 'click', () => dash.setParams({ round: '' }));
on('#top5', 'click', () => dash.setParams({ round: (vanList() || []).slice(0, 5).map((v) => v.id).join(' ') }));
on('#area-on-map', 'click', () => { dash.setParams({ area: areaNow()?.borough || '' }); open('map'); toTop(); });
on('#station-on-map', 'click', () => { const s = current(); if (!s) return; zoomTo = String(s.station_id); dash.setParams({ station: String(s.station_id), area: P().area && P().area !== s.borough ? '' : P().area }); open('map'); toTop(); dash.draw('mapdots'); });

let timer = null;
function stop() { clearInterval(timer); timer = null; document.querySelectorAll('.bk-play').forEach((e) => { e.hidden = false; }); document.querySelectorAll('.bk-pause').forEach((e) => { e.hidden = true; }); }
on('#play', 'click', () => {
  if (timer) { stop(); return; }
  document.querySelectorAll('.bk-play').forEach((e) => { e.hidden = true; }); document.querySelectorAll('.bk-pause').forEach((e) => { e.hidden = false; });
  const step = () => dash.setParams({ hour: String(P().hour === '' ? 5 : (+P().hour + 1) % 24) });
  step(); timer = setInterval(step, 900);
});
const linked = () => { const t = location.hash.replace(/^#\/?/, ''); return TABS.includes(t) ? t : 'map'; };
open(linked(), false);
window.addEventListener('popstate', () => { open(linked(), false); dash.setParams({}); });
document.querySelectorAll('.bk-ka').forEach((i) => { i.style.background = C[0]; });
document.querySelectorAll('.bk-kb').forEach((i) => { i.style.background = C[1]; });

// ---------- helpers for drawings
function text(name, fn, where) { dash.draw(name, (el) => { let v; try { v = fn(); if (where) el.dataset.where = where(); } catch { v = null; } el.textContent = v ?? '…'; }); }
function make(tag, cls, words) { const e = document.createElement(tag); if (cls) e.className = cls; if (words !== undefined) e.textContent = words; return e; }
function button(cls, words, fn) { const b = make('button', cls, words); b.type = 'button'; b.addEventListener('click', fn); return b; }
function mark(words, source, field, where) { const e = make('span', '', words); e.dataset.source = source; e.dataset.field = field; e.dataset.where = where; return e; }
function wait(el, ...ids) {
  if (ids.some((id) => dash.data(id).status === 'error')) { el.replaceChildren(make('p', 'bk-muted', 'This part could not be loaded.')); return true; }
  return ids.some((id) => dash.data(id).status !== 'ok') ? (el.replaceChildren(), true) : false;
}
// A tap leaves the text on the screen until the next tap somewhere else. A mouse takes it away when it leaves.
let openTip = null;
document.addEventListener('pointerdown', (e) => { if (openTip && !openTip.parentNode?.contains(e.target)) openTip.hidden = true; });
const leave = (hide) => (e) => { if (e.pointerType !== 'touch') hide(); };
function tooltip(el) {
  const t = make('div', 'bk-tip'); t.hidden = true; el.append(t);
  return {
    show(x, y, title, lines) { if (openTip && openTip !== t) openTip.hidden = true; openTip = t; t.replaceChildren(make('b', '', title), ...lines.map((l) => make('div', '', l))); t.hidden = false; const w = t.offsetWidth, h = t.offsetHeight; t.style.left = Math.max(0, Math.min(el.clientWidth - w, x - w / 2)) + 'px'; t.style.top = (y - h - 12 < 0 ? y + 16 : y - h - 12) + 'px'; },
    hide() { t.hidden = true; },
  };
}
const svgIn = (el, w, h, label) => d3.select(el).append('svg').attr('viewBox', `0 0 ${w} ${h}`).attr('height', h).attr('role', 'img').attr('aria-label', label);

// ---------- top
const T = () => rows('totals')[0];
text('lost', () => about(T().lost)); text('low', () => about(T().low)); text('high', () => about(T().high)); text('nstations', () => num(T().stations));
text('onein', () => num(T().trips / T().lost)); text('value', () => '£' + about(T().gbp));
text('walkable', () => Math.round((1 - T().low / T().lost) * 100) + '%');
text('besthour', () => gbp(rows('best_van')[0].per_hour)); const signTrips = () => (T().lost - T().low) / 10;      // one in ten of the customers who give up although there is a bike within 300 m
text('signtrips', () => about(signTrips())); text('signyear', () => num(Math.round(signTrips() * TRIP * 52 / 1000) * 1000));
text('vansave', () => between(-tested('stay at home', 'weekday').most, -tested('stay at home', 'weekday').least), () => 'rule=stay at home&day_type=weekday'); text('movemost', () => num(tested('ten bikes already', 'weekday').most), () => 'rule=ten bikes already&day_type=weekday');
text('period', () => { const day = (t, f) => d3.utcFormat(f)(new Date(t)); return `${day(T().first_day, '%-d %B')} to ${day(T().last_day, '%-d %B %Y')}`; });
dash.draw('areapick', (sel) => {
  const b = rows('boroughs'); sel.replaceChildren(new Option('All areas', ''), ...(b ? [...b].sort((x, y) => d3.ascending(x.borough, y.borough)).map((x) => new Option(x.borough)) : []));
  sel.value = P().area; sel.onchange = () => { zoomTo = 'area'; dash.setParams({ area: sel.value, station: '' }); };
});
dash.draw('hits', (el) => {
  const all = hits(), list = all.slice(0, 6).map((s) => button('', s.name, () => choose(s.station_id)));
  if (all.length > 6) list.push(make('p', 'bk-muted', `${all.length - 6} more. Keep typing.`)); else if (!all.length && plain(P().find).length > 1) list.push(make('p', 'bk-muted', 'No station found.'));
  el.replaceChildren(...list);
});

// ---------- map
let zoomTo = null, showTip = null, view = d3.zoomIdentity;
const LABEL = { lost: 'lost', empty: 'empty', full: 'full' };
function dotValue(prof, show, hour) { if (!prof) return 0; const a = prof[show]; return hour === '' ? (show === 'lost' ? d3.sum(a) : d3.mean(a)) : a[+hour]; }
dash.draw('mapline', (el) => {
  const r = rows('by_hour'), p = P(); if (!r) { el.textContent = '…'; return; }
  const key = p.day + '-' + (p.hour === '' ? 'all' : p.hour), d = r.find((x) => x.key === key), w = 'key=' + key;
  const when = p.hour === '' ? `On an average ${dayName(p.day)}` : `Between ${hh(p.hour)} and ${hh(+p.hour + 1)}`, where = p.area ? ` in ${p.area}` : '';
  if (p.show === 'lost') el.replaceChildren(`${when}, empty stations${where} cost about `, mark(say(d.lost), 'by_hour', 'lost', w), ' trips.');
  else el.replaceChildren(`${when}, `, mark(one(d[p.show + '_pct']) + '%', 'by_hour', p.show + '_pct', w), ` of stations${where} are ${p.show}${p.hour === '' ? ' at any moment' : ''}.`);
});
dash.draw('mapdots', {
  mount(el) {
    return { box: make('div', 'bk-zoom'), w: 0 };
  },
  update(el, m) {
    if (wait(el, 'stations', 'profiles', 'borders')) { m.w = 0; return; }
    const st = rows('stations'), prof = profiles(), p = P(), w = el.clientWidth; if (!w) return;
    if (m.w !== w) {
      m.w = w; el.replaceChildren();
      const h = m.h = Math.round(Math.max(250, Math.min(540, w * 0.66)));
      m.proj = d3.geoMercator().fitExtent([[12, 12], [w - 12, h - 12]], { type: 'MultiPoint', coordinates: st.map((s) => [s.lon, s.lat]) });
      const path = d3.geoPath(m.proj), svg = m.svg = svgIn(el, w, h, 'Map of bike stations. Use the search field or the lists to reach a station by keyboard.');
      const id = 'bk' + Math.random().toString(36).slice(2); svg.append('clipPath').attr('id', id).append('rect').attr('width', w).attr('height', h);
      m.root = svg.append('g').attr('clip-path', `url(#${id})`).append('g');
      m.lines = m.root.append('g').selectAll('path').data(rows('borders')).join('path').attr('d', (b) => path({ type: 'Polygon', coordinates: JSON.parse(b.rings) })).style('fill', 'none').style('stroke', 'var(--chart-axis)').attr('vector-effect', 'non-scaling-stroke');
      m.dots = m.root.append('g'); m.names = m.root.append('g').style('pointer-events', 'none');
      m.ring = m.root.append('circle').style('fill', 'none').style('stroke', 'var(--color-fg)').attr('vector-effect', 'non-scaling-stroke').style('stroke-width', 2.5);
      m.zoom = d3.zoom().scaleExtent([1, 14]).translateExtent([[0, 0], [w, h]]).filter((e) => (e.type === 'wheel' ? e.ctrlKey || e.metaKey : e.type.startsWith('touch') ? e.touches.length > 1 || view.k > 1 : !e.button))
        .on('zoom', (e) => { view = e.transform; m.root.attr('transform', view); if (m.size) m.size(); if (m.tip) m.tip.hide(); svg.style('touch-action', view.k > 1 ? 'none' : 'pan-y'); });
      svg.call(m.zoom).on('dblclick.zoom', null);
      m.box.replaceChildren(...[['+', 'Zoom in', () => m.zoom.scaleBy(svg, 1.8, focus())], ['−', 'Zoom out', () => m.zoom.scaleBy(svg, 1 / 1.8)], ['All', 'Show all of London', () => { if (P().area) dash.setParams({ area: '' }); m.zoom.transform(svg, d3.zoomIdentity); }]].map(([s, l, f]) => { const b = button('', s, f); b.setAttribute('aria-label', l); return b; }));
      const focus = () => { const s = current(), at = s && m.shown.includes(s) ? view.apply(m.xy.get(s.station_id)) : [-1, -1]; return at[0] > 0 && at[0] < w && at[1] > 0 && at[1] < h ? at : [w / 2, h / 2]; };      // the chosen station stays in the picture
      el.append(m.box); m.tip = tooltip(el);
      const near = (e) => { const [x, y] = view.invert(d3.pointer(e, svg.node())); const s = d3.least(m.shown, (d) => Math.hypot(m.xy.get(d.station_id)[0] - x, m.xy.get(d.station_id)[1] - y)); if (!s) return null; const [a, b] = m.xy.get(s.station_id); return Math.hypot(a - x, b - y) * view.k < 26 ? s : null; };
      svg.on('pointermove', (e) => { const s = e.pointerType === 'touch' ? null : near(e); if (!s) { m.tip.hide(); return; } const [a, b] = view.apply(m.xy.get(s.station_id)); m.tip.show(a, b, s.name, m.lines_for(s)); })
        .on('pointerleave', () => m.tip.hide()).on('click', (e) => { const s = near(e); if (s) { m.tapped = s; pick(s.station_id); } });
      m.xy = new Map(st.map((s) => [s.station_id, m.proj([s.lon, s.lat])]));
      m.size = null; m.zoom.transform(svg, d3.zoomIdentity); m.area = '';
    }
    const list = m.shown = st.filter((s) => !p.area || s.borough === p.area), val = (s) => dotValue(prof.get(s.station_id + '|' + p.day), p.show, p.hour);
    const look = dotLook(p, m.w), r = (s) => look.radius(val(s));
    m.lines_for = (s) => { const v = val(s), t = p.hour === '' ? 'on an average ' + dayName(p.day) : `${hh(p.hour)} to ${hh(+p.hour + 1)}`; return [s.trips_week === 0 && p.show === 'lost' ? 'No journeys last year, so the loss is unknown' : p.show === 'lost' ? `Loses about ${few(v)} trips` : `${p.show === 'empty' ? 'Empty' : 'Full'} ${pct(v)} of the time`, t]; };
    const dots = m.dots.selectAll('circle').data([...list].sort((a, b) => val(b) - val(a)), (s) => s.station_id).join('circle').attr('cx', (s) => m.xy.get(s.station_id)[0]).attr('cy', (s) => m.xy.get(s.station_id)[1]).style('fill', (s) => look.fill(val(s))).style('fill-opacity', look.opacity).style('stroke', look.outline || 'none').style('stroke-width', 0.75).attr('vector-effect', 'non-scaling-stroke').order();
    const sel = current();
    m.names.selectAll('text').data(rows('borders').filter((b) => b.label)).join('text').attr('text-anchor', 'middle').text((b) => b.label).attr('x', (b) => m.proj([b.lx, b.ly])[0]).attr('y', (b) => m.proj([b.lx, b.ly])[1]).style('paint-order', 'stroke').style('stroke', 'var(--color-panel)').style('fill', 'var(--color-fg)');
    m.size = () => {
      const k = view.k;                 // same size on the screen at every zoom, so the key stays true
      dots.attr('r', (s) => r(s) / k);
      const at = m.shown.includes(sel) ? m.xy.get(sel.station_id) : null; m.ring.attr('visibility', at ? 'visible' : 'hidden'); if (at) m.ring.attr('cx', at[0]).attr('cy', at[1]).attr('r', Math.max(r(sel), 4.5) / k + 2 / view.k);
      const placed = []; m.names.selectAll('text').style('font-size', (m.w < 560 ? 11 : 13) / view.k + 'px').style('stroke-width', 3 / view.k).each(function () { this.removeAttribute('visibility'); const x = +this.getAttribute('x') * view.k, y = +this.getAttribute('y') * view.k, len = this.getComputedTextLength() * view.k, q = [x - len / 2 - 4, y - 13, x + len / 2 + 4, y + 5]; if (placed.some((z) => q[0] < z[2] && q[2] > z[0] && q[1] < z[3] && q[3] > z[1])) this.setAttribute('visibility', 'hidden'); else placed.push(q); });
    };
    m.size();
    // The text of a tapped or searched station stays until something else is chosen.
    const now = [p.day, p.show, p.hour, p.area, p.station].join(), asked = m.tapped || (showTip && byId().get(showTip)); m.tapped = null;
    if (asked) m.tipFor = [asked, now]; else if (m.tipFor && m.tipFor[1] !== now) m.tipFor = null;
    if (zoomTo && zoomTo !== 'area' && m.xy.has(+zoomTo)) { const [x, y] = m.xy.get(+zoomTo), k = 5; m.zoom.transform(m.svg, d3.zoomIdentity.translate(m.w / 2 - x * k, m.h / 2 - y * k).scale(k)); }
    if (p.area !== (m.area ?? '') || zoomTo === 'area') {
      if (!p.area) { if (!zoomTo || zoomTo === 'area') m.zoom.transform(m.svg, d3.zoomIdentity); }
      else if (zoomTo === 'area' || zoomTo === null) { const xs = list.map((s) => m.xy.get(s.station_id)), [x0, x1] = d3.extent(xs, (d) => d[0]), [y0, y1] = d3.extent(xs, (d) => d[1]), k = Math.min(8, 0.86 / Math.max((x1 - x0) / m.w, (y1 - y0) / m.h, 0.05)); m.zoom.transform(m.svg, d3.zoomIdentity.translate(m.w / 2 - k * (x0 + x1) / 2, m.h / 2 - k * (y0 + y1) / 2).scale(Math.max(1, k))); }
      m.area = p.area;
    }
    if (m.tipFor) { const s = m.tipFor[0]; m.tip.show(...view.apply(m.xy.get(s.station_id)), s.name, m.lines_for(s)); } else m.tip.hide();
    zoomTo = showTip = null;
  },
});
// Size and colour of the circles. The key above the map is drawn with the same rules.
function dotLook(p, width) {
  const base = width / 100, whole = p.hour === '', color = p.show === 'full' ? C[1] : C[0];
  if (p.show === 'lost') { const top = whole ? TOP_DAY : TOP_HOUR; return { fill: () => color, radius: (v) => Math.max(1.1, Math.sqrt(Math.min(1, v / top)) * base * 2.7), opacity: 0.6, samples: whole ? [1, 4, 8] : [0.5, 1, 2], words: (v) => (v === 1 ? '1 trip' : v) }; }
  const top = whole ? 40 : 60;
  const fill = (v) => `color-mix(in srgb, ${color} ${Math.round(8 + 92 * Math.sqrt(Math.min(1, v / top)))}%, var(--color-panel))`;
  return { fill, outline: 'var(--chart-reference)', radius: () => Math.max(2.6, base * 0.52), opacity: 1, samples: whole ? [0, 10, 40] : [0, 20, 60], words: (v) => (v === top ? v + '% or more' : v + '%') };
}
const TOP_DAY = 8, TOP_HOUR = 2.5;      // trips: circles stop growing here
dash.draw('legend', (el) => {
  const maps = document.querySelectorAll('.bk-map'), w = [...maps].reduce((t, e) => t || e.clientWidth, 0); if (!w || !rows('stations')) { el.replaceChildren(); return; }
  const p = P(), look = dotLook(p, w), item = (r, fill, opacity, line, words, width = 0.75) => {
    const d = Math.ceil(2 * r + 6), box = make('span', 'bk-item'), svg = d3.select(box).append('svg').attr('width', d).attr('height', d).attr('aria-hidden', 'true');
    svg.append('circle').attr('cx', d / 2).attr('cy', d / 2).attr('r', r).style('fill', fill).style('fill-opacity', opacity).style('stroke', line || 'none').style('stroke-width', width); box.append(make('span', '', String(words))); return box;
  };
  const what = p.show === 'lost' ? `Each circle is a station. The bigger, the more trips lost ${p.hour === '' ? 'a day' : 'in this hour'}:` : `Each circle is a station. The stronger the colour, the more of the ${p.hour === '' ? 'day' : 'hour'} it is ${p.show}:`;
  el.replaceChildren(make('span', '', what), ...look.samples.map((v) => item(look.radius(v), look.fill(v), look.opacity, look.outline, look.words(v))), item(6, 'none', 0, 'var(--color-fg)', 'the station you have chosen', 2.5));
});
text('now', () => (P().hour === '' ? '' : `${hh(P().hour)} to ${hh(+P().hour + 1)}`));
text('clocktitle', () => { const p = P(); return `${{ lost: 'Trips lost', empty: 'Share of stations that are empty', full: 'Share of stations that are full' }[p.show]} per hour, ${p.area || 'all of London'}. Choose a bar to see that hour on the map.`; });
dash.draw('clock', (el) => {
  if (wait(el, 'by_hour')) return;
  const p = P(), f = p.show === 'lost' ? 'lost' : p.show + '_pct', hours = rows('by_hour').filter((d) => d.hour !== null), data = hours.filter((d) => d.day_type === p.day);
  el.replaceChildren(); const fmt = (v) => (p.hour === '' ? '' : hh(p.hour) + ', ') + (p.show === 'lost' ? few(v) + ' trips lost' : one(v) + '%');
  bars(el, data.map((d) => ({ hour: d.hour, v: d[f] })), { h: 118, top: d3.max(hours, (d) => d[f]), long: true, fmt, color: p.show === 'full' ? C[1] : C[0], label: 'Bars per hour. Choose an hour to show it on the map.', picked: p.hour === '' ? null : +p.hour, click: (h) => { stop(); dash.setParams({ hour: String(P().hour) === String(h) ? '' : String(h) }); }, tip: (d) => [p.show === 'lost' ? `About ${few(d.v)} trips lost` : `${fmt(d.v)} of stations ${p.show}`] });
});
function bars(el, data, o) {
  const w = el.clientWidth, h = o.h, b = 20, t = 18, x = d3.scaleBand(d3.range(24), [0, w]).paddingInner(0.18), y = d3.scaleLinear([0, o.top || d3.max(data, (d) => d.v) || 1], [h - b, t]);      // o.top: the same scale on weekdays and weekends
  const svg = svgIn(el, w, h, o.label), tip = tooltip(el), top = d3.greatest(data, (d) => d.v), edge = o.long ? 5 : 2;
  const g = svg.append('g').selectAll('g').data(data).join('g');
  g.append('rect').attr('x', (d) => x(d.hour) - 1).attr('width', x.step()).attr('y', 0).attr('height', h).style('fill', 'transparent');
  g.append('rect').attr('x', (d) => x(d.hour)).attr('width', x.bandwidth()).attr('y', (d) => y(d.v)).attr('height', (d) => Math.max(d.v > 0 ? 1 : 0, y(0) - y(d.v))).attr('rx', 2).style('fill', o.color).style('fill-opacity', (d) => (o.picked === null || o.picked === undefined || o.picked === d.hour ? 1 : 0.35));
  svg.append('line').attr('x2', w).attr('y1', y(0)).attr('y2', y(0)).style('stroke', 'var(--chart-axis)');
  const show = o.picked === null || o.picked === undefined ? top : data[o.picked];
  if (show && show.v > 0) svg.append('text').attr('x', x(show.hour) + x.bandwidth() / 2).attr('y', y(show.v) - 5).attr('text-anchor', show.hour > 23 - edge ? 'end' : show.hour < edge ? 'start' : 'middle').style('fill', 'var(--color-fg)').style('paint-order', 'stroke').style('stroke', 'var(--color-panel)').style('stroke-width', 3).text(o.fmt(show.v));
  svg.append('g').selectAll('text').data([0, 6, 12, 18, 23]).join('text').attr('x', (d) => (d === 0 ? 0 : d === 23 ? w : x(d) + x.bandwidth() / 2)).attr('y', h - 4).attr('text-anchor', (d) => (d === 0 ? 'start' : d === 23 ? 'end' : 'middle')).text(hh);
  g.on('pointermove pointerenter', (e, d) => tip.show(x(d.hour) + x.bandwidth() / 2, Math.max(y(d.v), 40), `${hh(d.hour)} to ${hh(d.hour + 1)}`, o.tip(d))).on('pointerleave', leave(() => tip.hide()));
  if (o.click) svg.attr('role', 'group'); if (o.click) g.style('cursor', 'pointer').attr('role', 'button').attr('tabindex', 0).attr('aria-label', (d) => `${hh(d.hour)}, ${o.tip(d)[0]}`).on('click', (e, d) => o.click(d.hour)).on('keydown', (e, d) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); o.click(d.hour); } });
}
dash.draw('card', (el) => {
  if (wait(el, 'stations', 'profiles')) return;
  const s = current(), p = P(), w = 'station_id=' + s.station_id, box = make('div', 'bk-head'); box.style.gap = '12px';
  const head = make('div'); head.append(make('h2', '', s.name), make('span', 'bk-sub', `${s.borough}, ${s.docks} docks. ${s.trips_week === 0 ? 'No journeys last year, so the loss is unknown.' : `Number ${s.loss_rank} of ${rows('stations').length} by loss.`}`));
  const k = make('div', 'bk-kpis'); const cell = (v, field, words) => { const d = make('div'), b = make('b'); b.append(mark(v, 'stations', field, w)); d.append(b, make('span', '', words)); return d; };
  k.append(cell(s.trips_week === 0 ? 'Unknown' : few(s.lost), 'lost', 'trips lost a week'), cell(one(s.empty_hours_day) + ' h', 'empty_hours_day', 'empty per day'), cell(one(s.full_hours_day) + ' h', 'full_hours_day', 'full per day'));
  const chart = make('div', 'bk-draw'); box.append(head, k, make('span', 'bk-muted', `Trips lost per hour, ${p.day}s`), chart, button('bk-btn', 'Everything about this station', () => goStation(s.station_id)));
  el.replaceChildren(box);
  const data = profiles().get(s.station_id + '|' + p.day); if (data) bars(chart, data.lost.map((v, hour) => ({ hour, v })), { h: 110, fmt: few, color: C[0], label: 'Trips lost per hour at this station', picked: p.hour === '' ? null : +p.hour, tip: (d) => [`About ${few(d.v)} trips lost`, `${pct(data.empty[d.hour])} of the hour empty`, `${one(data.trips[d.hour])} trips normally`] });
});

// ---------- own round
function vanList() { const v = rows('refill'), p = P(); return v && v.filter((r) => r.day_type === p.day && (!p.area || r.borough === p.area) && (p.part === 'all' || (p.part === 'am') === (r.from_hour < 12))); }
const ticked = () => String(P().round).split(' ').filter(Boolean);
dash.draw('vanrows', (el) => {
  const v = vanList(); if (!v) { el.replaceChildren(); return; } const picked = new Set(ticked());
  el.replaceChildren(...v.slice(0, P().nv).map((r) => {
    const tr = document.createElement('tr'); tr.dataset.key = r.id;
    const c = make('td'), i = document.createElement('input'); i.type = 'checkbox'; i.checked = picked.has(r.id); i.setAttribute('aria-label', 'Add ' + r.name + ' to the round');
    i.addEventListener('change', () => { const t = ticked(); dash.setParams({ round: (i.checked ? [...t, r.id] : t.filter((x) => x !== r.id)).slice(-40).join(' ') }); }); c.append(i);
    const n = make('td'); n.append(button('bk-link', r.name, () => goStation(r.station_id)));
    tr.append(c, n, make('td', 'n', hh(r.from_hour)), make('td', 'n', num(r.bikes)), make('td', 'n', one(r.lost))); return tr;
  }));
});
text('roundsum', () => { const r = rows('round')[0]; return r.stops ? `${plural(r.stops, 'stop')} and ${plural(r.bikes, 'bike')}. In their worst three hours these stations lose ${one(r.lost)} trips on an average ${P().day}. That is the most the round can win back there.` : 'Tick stations in the list to add them.'; });
dash.draw('roundlist', (el) => {
  const v = rows('refill'); if (!v) { el.replaceChildren(); return; } const t = new Set(ticked()), list = v.filter((r) => t.has(r.id) && r.day_type === P().day).sort((a, b) => a.from_hour - b.from_hour);
  el.replaceChildren(...list.map((r) => { const b = button('', undefined, () => goStation(r.station_id)); b.append(make('span', '', r.name), make('span', '', `${hh(r.from_hour)}, ${plural(r.bikes, 'bike')}`)); return b; }));
});

// ---------- what the vans do today
const vansToday = (day) => rows('vans_today').find((r) => r.day_type === day);
const tested = (rule, day) => rows('van_test').find((r) => r.rule === rule && r.day_type === day);       // trips a day compared with today, counted in two ways
const between = (a, b) => `${about(a)} to ${about(b)}`;
const habits = () => { const h = rows('van_habits'); return h && h.filter((r) => r.day_type === P().day); };
text('todayline', () => { const t = tested('stay at home', P().day); return `TfL’s vans save about ${between(-t.most, -t.least)} trips a ${dayName(P().day)}`; });
text('tstops', () => num(vansToday(P().day).stops)); text('tbikes', () => about(vansToday(P().day).bikes)); text('tneeded', () => pct(100 * vansToday(P().day).needed)); text('tenough', () => pct(100 * vansToday(P().day).enough));
text('tstops1', () => num(vansToday('weekday').stops)); text('tstops2', () => num(vansToday('weekend').stops));
text('tdays', () => plural(vansToday(P().day).days, dayName(P().day)));
dash.draw('choices', (el) => {
  if (!rows('van_test')) { el.replaceChildren(); return; }
  const day = P().day, row = (words, note, trips) => { const tr = document.createElement('tr'), td = make('td', '', words); td.append(make('span', 'bk-sub', note)); tr.append(td, make('td', 'n', trips)); return tr; };
  const says = (t) => (t.most < 0 ? `${between(-t.most, -t.least)} fewer` : `${num(Math.max(0, t.least))} to ${num(t.most)} more`), stay = tested('stay at home', day), ten = tested('ten bikes already', day), all = tested('follow the forecast', day);
  el.replaceChildren(row('there were no vans?', 'No bikes left, and none collected', says(stay)),
    row('they left no bikes where there are ten?', `${num(ten.moved)} stops would move to a station within 2 km`, says(ten)),
    row('the forecast chose every stop?', `${num(all.moved)} of ${num(all.stops)} stops would move`, says(all)));
});
dash.draw('habitrows', (el) => {
  const h = habits(); if (!h) { el.replaceChildren(); return; }
  el.replaceChildren(...h.slice(0, P().nh).map((r) => {
    const tr = document.createElement('tr'), n = make('td'); tr.dataset.key = r.id; n.append(button('bk-link', r.name, () => goStation(r.station_id)));
    tr.append(n, make('td', 'n', num(r.stops)), make('td', 'n', num(r.bikes)), make('td', 'n', num(r.not_needed))); return tr;
  }));
});

// ---------- best way to refill
const SHIFT = { morning: 'morning shift (05:00 to 11:00)', midday: 'midday shift (11:00 to 17:00)', evening: 'evening shift (17:00 to 23:00)' };
const clock = (m) => String(Math.floor(m / 60)).padStart(2, '0') + ':' + String(m % 60).padStart(2, '0');
function planVans() { const r = rows('plan'), p = P(); if (!r) return []; const list = r.filter((x) => x.day_type === p.day && x.shift === p.shift && x.area === p.area && x.van <= +p.nvans); return d3.groups(list, (x) => x.van); }
function planVan() { const v = planVans(); return v.find(([n]) => n === +P().pv) || v[0] || [0, []]; }
function planText() { const p = P(); return [`${p.day === 'weekday' ? 'Weekday' : 'Weekend'} ${SHIFT[p.shift]}${p.area ? ', ' + p.area : ''}`].concat(...planVans().map(([n, stops]) => ['', 'Van ' + n, ...stops.map((s) => `${clock(s.minute)}  ${s.name}: ${s.action === 'leave' ? 'drop off' : 'pick up'} ${plural(s.bikes, 'bike')}`)])).join('\n'); }
dash.draw('planline', (el) => {
  const r = rows('plan_sum'), p = P(); if (!r) { el.textContent = '…'; return; } const s = r[0], where = p.area ? ` in ${p.area}` : '';
  if (!s.vans) { el.textContent = p.area ? `With bikes from ${p.area} only, no stop wins back a whole trip on the ${p.day} ${SHIFT[p.shift]}. Choose all areas to bring bikes from outside.` : `No stop wins back a whole trip on the ${p.day} ${SHIFT[p.shift]}. Try another shift.`; return; }
  if (s.won < 0.5) { el.textContent = `On the ${p.day} ${SHIFT[p.shift]}, extra stops${where} win back almost nothing. Leave the vans where they are.`; return; }
  const m = mark(few(s.won), 'plan_sum', 'won', ''); delete m.dataset.where; m.dataset.row = '0';
  const all = (rows('by_hour') || []).find((d) => d.key === p.day + '-all');
  el.replaceChildren(`On the ${p.day} ${SHIFT[p.shift]}, ${plural(s.vans, 'van')}${where} win${s.vans === 1 ? 's' : ''} back about `, m, `${all ? ` of the ${say(all.lost)}` : ''} trips lost a day.${s.vans < +p.nvans ? ' More vans would add nothing.' : ''}`);
});
text('plantest', () => {
  const s = rows('plan_sum')[0]; if (!s.vans) return '';
  const stops = `The stops of ${s.vans === 1 ? 'the van' : 'all vans'} add up to ${few(s.stops_add_up_to)} trips`;
  if (s.won < 0.5) return `${stops} on the days the plan was made from. Tested on other days, almost nothing was left.`;
  const pays = s.per_hour >= DRIVER ? 'That is more than a driver costs.' : 'That does not pay for an extra van. Use the route only when a van has time to spare.';
  const fewer = s.vans > 1 && s.last_van < 0.5 ? ` Van ${s.vans} ${s.last_van < 0 ? 'takes more than it gives' : 'adds almost nothing'}, so ${plural(s.vans - 1, 'van')} would be better.` : '';
  const why = s.won < 0.9 * s.stops_add_up_to ? ` ${stops}. Tested on other days it was ${few(s.won)}: sometimes the bikes were not there, sometimes they were needed where they came from.` : '';
  return pays + fewer + why;
});
text('pwon', () => few(rows('plan_sum')[0].won)); text('phour', () => { const v = rows('plan_sum')[0].per_hour; return v < 1 ? 'under £1' : gbp(v); }); text('pbikes', () => num(rows('plan_sum')[0].bikes)); text('pkm', () => num(rows('plan_sum')[0].km));
dash.draw('vanpick', (el) => { const now = planVan()[0]; el.replaceChildren(...planVans().map(([n, stops]) => { const b = button('', `Van ${n}`, () => dash.setParams({ pv: n })); b.setAttribute('aria-pressed', String(n === now)); return b; })); });
const waited = (s, last) => (last ? s.minute - last.minute - 3 - last.bikes / 2 - s.km * 4 : 0);      // 3 minutes per stop, 30 seconds per bike, 4 minutes per km
dash.draw('planrows', (el) => {
  el.replaceChildren(...planVan()[1].map((s, i, stops) => {
    const tr = document.createElement('tr'), leave = s.action === 'leave'; tr.dataset.key = s.id; if (!leave) tr.className = 'bk-tr-pick';
    const n = make('td'); n.append(button('bk-link', s.name, () => goStation(s.station_id)), make('span', 'bk-sub', `${s.stop}. ${leave ? 'Drop off' : 'Pick up'}${s.stop > 1 ? ', ' + one(s.km) + ' km from last stop' : ''}${waited(s, stops[i - 1]) >= 10 ? `, after ${Math.round(waited(s, stops[i - 1]) / 5) * 5} minutes of waiting` : ''}`));
    tr.append(make('td', '', clock(s.minute)), n, make('td', 'n', (leave ? '−' : '+') + s.bikes), make('td', 'n', num(s.on_board)), make('td', 'n', leave ? one(s.trips_won) : '')); return tr;
  }));
});
dash.draw('route', (el) => {
  if (wait(el, 'plan', 'stations', 'borders')) return; const m = byId(), all = planVans(), [now, stops] = planVan(); el.replaceChildren(); if (!stops.length) return;
  const at = (s) => { const x = m.get(String(s.station_id)); return [x.lon, x.lat]; }, w = el.clientWidth, h = Math.round(Math.min(460, Math.max(260, w * 0.95)));
  const proj = d3.geoMercator().fitExtent([[20, 20], [w - 20, h - 20]], { type: 'MultiPoint', coordinates: stops.map(at) }), path = d3.geoPath(proj), id = 'rt' + Math.random().toString(36).slice(2);
  const svg = svgIn(el, w, h, `Route for van ${now} with ${stops.length} numbered stops`); svg.append('clipPath').attr('id', id).append('rect').attr('width', w).attr('height', h);
  const g = svg.append('g').attr('clip-path', `url(#${id})`);
  g.append('g').selectAll('path').data(rows('borders')).join('path').attr('d', (b) => path({ type: 'Polygon', coordinates: JSON.parse(b.rings) })).style('fill', 'none').style('stroke', 'var(--chart-grid)').style('stroke-width', 1.5);
  const line = d3.line((s) => proj(at(s))[0], (s) => proj(at(s))[1]);
  all.filter(([n]) => n !== now).forEach(([, s]) => g.append('path').attr('d', line(s)).style('fill', 'none').style('stroke', 'var(--chart-axis)').style('stroke-width', 1.5));
  g.append('path').attr('d', line(stops)).style('fill', 'none').style('stroke', C[0]).style('stroke-width', 2).style('stroke-linejoin', 'round').style('stroke-opacity', 0.55);
  const tip = tooltip(el), dot = g.append('g').selectAll('g').data([...stops].reverse()).join('g').attr('transform', (s) => `translate(${proj(at(s))})`).style('cursor', 'pointer')
    .on('pointerenter pointerdown', (e, s) => { const [x, y] = proj(at(s)); tip.show(x, y - 6, `${clock(s.minute)}  ${s.name}`, [`${s.action === 'leave' ? 'Drop off' : 'Pick up'} ${s.bikes} bikes`, `${s.on_board} in the van after`]); }).on('pointerleave', leave(() => tip.hide()));
  dot.append('circle').attr('r', 10).style('fill', (s) => (s.action === 'leave' ? '#2166bf' : 'var(--color-panel)')).style('stroke', (s) => (s.action === 'leave' ? 'var(--color-panel)' : 'var(--color-fg)')).style('stroke-width', (s) => (s.action === 'leave' ? 1.5 : 2));
  dot.append('text').attr('text-anchor', 'middle').attr('y', 4).style('font-size', '11px').style('font-weight', 600).style('fill', (s) => (s.action === 'leave' ? '#fff' : 'var(--color-fg)')).text((s) => s.stop);
});

// ---------- right now: TfL's live feed and the forecast in forecast.js
const WEEK = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
function londonTime(date) {
  const part = {}; new Intl.DateTimeFormat('en-GB', { timeZone: 'Europe/London', weekday: 'long', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).formatToParts(date).forEach((x) => { part[x.type] = x.value; });
  return { day: WEEK.indexOf(part.weekday), hour: +part.hour, minute: +part.minute, text: `${part.weekday} ${part.hour}:${part.minute}` };
}
async function readLive() {
  live = { status: 'reading' }; dash.setParams({});
  try {
    const answer = await fetch('https://api.tfl.gov.uk/BikePoint', { signal: AbortSignal.timeout?.(30000) }); if (!answer.ok) throw new Error(answer.status);
    const feed = await answer.json(), find = (s, key) => s.additionalProperties?.find((p) => p.key === key), count = (s, key) => parseInt(find(s, key)?.value, 10);
    const newest = d3.max(feed, (s) => Date.parse(find(s, 'NbBikes')?.modified)), now = new Date();
    const stations = feed.map((s) => [String(s.id).replace('BikePoints_', ''), { bikes: count(s, 'NbBikes'), free: count(s, 'NbEmptyDocks') }]);
    if (!(newest > now - 60 * 60000)) live = { status: 'old' };                    // the same limit as in src/collector.py
    else live = { status: 'ok', read: +now, now: londonTime(now), seen: londonTime(new Date(newest)), stations: new Map(stations.filter(([, s]) => s.bikes >= 0 && s.free >= 0)) };      // without the ones that TfL left empty
  } catch { live = { status: 'error' }; }
  dash.setParams({});
}
// Every open station with its forecast, most lost trips first. A station with no bikes and no free docks is closed.
function forecast() {
  if (live.status !== 'ok' || !rows('stations') || !profiles()) return null;
  return once(live, 'forecast', () => {
    const usual = (s, what) => Object.fromEntries(['weekday', 'weekend'].map((day) => [day, profiles().get(s.station_id + '|' + day)?.[what] ?? Array(24).fill(0)]));
    const open = rows('stations').map((s) => ({ ...s, ...live.stations.get(String(s.station_id)) })).filter((s) => s.bikes + s.free > 0);
    return Forecast.forAll(open.map((s) => ({ ...s, taken: usual(s, 'trips'), returned: usual(s, 'returned') })), live.now).sort((a, b) => b.lost - a.lost);
  });
}
const goFirst = () => { const f = forecast(); return f && f.filter((s) => s.bring > 0 && s.lost >= 0.1); };
text('liveline', () => {
  const f = forecast(); if (!f) return { error: 'TfL’s live feed cannot be reached right now', old: 'TfL’s live feed is not being updated right now' }[live.status] || 'Reading TfL’s live feed…';
  return `${num(f.filter((s) => s.bikes === 0).length)} of ${num(f.length)} stations are empty right now`;
});
text('livetime', () => {
  const f = forecast(); if (!f) return ['error', 'old'].includes(live.status) ? 'So there is no forecast. Try again in a few minutes.' : '';
  return `In an hour it will be about ${num(d3.sum(f, (s) => s.chance))}. TfL’s numbers from ${live.seen.text}, London time.`;
});
const chanceColor = (v) => `color-mix(in srgb, ${C[0]} ${Math.round(8 + 92 * v)}%, var(--color-panel))`;
dash.draw('livekey', (el) => {
  if (!forecast()) { el.replaceChildren(); return; }
  const item = (r, fill, line, words, label) => { const d = Math.ceil(2 * r + 6), box = make('span', 'bk-item'), svg = d3.select(box).append('svg').attr('width', d).attr('height', d).attr('aria-hidden', 'true'); svg.append('circle').attr('cx', d / 2).attr('cy', d / 2).attr('r', r).style('fill', fill).style('stroke', line).style('stroke-width', 0.75); if (label) svg.append('text').attr('x', d / 2).attr('y', d / 2 + 4).attr('text-anchor', 'middle').style('font-size', '11px').style('font-weight', 600).style('fill', 'var(--color-bg)').text(label); box.append(make('span', '', words)); return box; };
  el.replaceChildren(make('span', '', 'Each circle is a station. The stronger the colour, the more likely it is empty in an hour:'), ...[0, 0.5, 1].map((v) => item(4.5, chanceColor(v), 'var(--chart-reference)', v * 100 + '%')), item(9, 'var(--color-fg)', 'none', 'place in the list', '1'));
});
dash.draw('livemap', (el) => {
  const f = forecast(); if (!f || wait(el, 'borders')) { el.replaceChildren(); return; } el.replaceChildren();
  const w = el.clientWidth, h = Math.round(Math.max(250, Math.min(540, w * 0.66))), proj = d3.geoMercator().fitExtent([[12, 12], [w - 12, h - 12]], { type: 'MultiPoint', coordinates: f.map((s) => [s.lon, s.lat]) }), path = d3.geoPath(proj);
  const id = 'lv' + Math.random().toString(36).slice(2), svg = svgIn(el, w, h, 'Map of the stations and how likely they are to be empty in an hour'); svg.append('clipPath').attr('id', id).append('rect').attr('width', w).attr('height', h);
  const g = svg.append('g').attr('clip-path', `url(#${id})`), at = new Map(f.map((s) => [s, proj([s.lon, s.lat])]));
  g.append('g').selectAll('path').data(rows('borders')).join('path').attr('d', (b) => path({ type: 'Polygon', coordinates: JSON.parse(b.rings) })).style('fill', 'none').style('stroke', 'var(--chart-axis)');
  g.append('g').selectAll('circle').data([...f].sort((a, b) => a.chance - b.chance)).join('circle').attr('cx', (s) => at.get(s)[0]).attr('cy', (s) => at.get(s)[1]).attr('r', Math.max(2.8, w / 200)).style('fill', (s) => chanceColor(s.chance)).style('stroke', 'var(--chart-reference)').style('stroke-width', 0.75);
  const top = goFirst().slice(0, 10), mark = g.append('g').selectAll('g').data([...top].reverse()).join('g').attr('transform', (s) => `translate(${at.get(s)})`);
  mark.append('circle').attr('r', 9).style('fill', 'var(--color-fg)').style('stroke', 'var(--color-panel)').style('stroke-width', 1.5);
  mark.append('text').attr('text-anchor', 'middle').attr('y', 4).style('font-size', '11px').style('font-weight', 600).style('fill', 'var(--color-bg)').text((s) => top.indexOf(s) + 1);
  const tip = tooltip(el), near = (e) => { const [x, y] = d3.pointer(e, svg.node()), far = (s) => Math.hypot(at.get(s)[0] - x, at.get(s)[1] - y), s = d3.least(f, far); return far(s) < 26 ? s : null; };
  svg.on('pointermove pointerdown', (e) => { const s = near(e); if (!s) { tip.hide(); return; } tip.show(...at.get(s), s.name, [`${plural(s.bikes, 'bike')} now`, ...(s.trips_week === 0 ? ['No journeys last year, so there is no forecast'] : [`Empty in an hour: ${pct(100 * s.chance)}`, `About ${few(s.lost)} trips lost in three hours`])]); }).on('pointerleave', leave(() => tip.hide()));
});
dash.draw('liverows', (el) => {
  const l = goFirst(); if (!l) { el.replaceChildren(); return; }
  if (!l.length) { const tr = document.createElement('tr'), td = make('td', '', 'No station needs more bikes in the next three hours.'); td.colSpan = 4; tr.append(td); el.replaceChildren(tr); return; }
  el.replaceChildren(...l.slice(0, P().nl).map((s, i) => {
    const tr = document.createElement('tr'), n = make('td'); tr.dataset.key = s.station_id; n.append(button('bk-link', s.name, () => goStation(s.station_id)), make('span', 'bk-sub', `${i + 1}. About ${few(s.lost)} trips lost`));
    tr.append(n, make('td', 'n', num(s.bikes)), make('td', 'n', pct(100 * s.chance)), make('td', 'n', num(s.bring))); return tr;
  }));
});
const trust = (test, name) => pct(100 * rows('forecast_test').find((r) => r.test === test && r.name === name).value);
text('ftrust35', () => trust('trust', '0.35')); text('ftrust', () => trust('trust', '0.75'));
text('flist', () => trust('list weekday', 'the forecast')); text('fempty', () => trust('list weekday', 'empty now, most customers first')); text('fsum', () => trust('list weekday', 'customers - returned - bikes now')); text('fperfect', () => trust('list weekday', 'perfect, seen afterwards'));

// ---------- areas
const AM = { lost: ['lost', num], rate: ['loss_rate', (v) => one(v * 100) + '%'], avg: ['avg_lost', one] };
dash.draw('areabars', (el) => {
  if (wait(el, 'boroughs')) return; const [f, fmt] = AM[P().am] || AM.lost, b = [...rows('boroughs')].sort((x, y) => y[f] - x[f]), now = areaNow(); el.replaceChildren();
  const w = el.clientWidth, rh = 36, h = b.length * rh, x = d3.scaleLinear([0, d3.max(b, (d) => d[f])], [0, w - 64]), svg = svgIn(el, w, h, 'Areas ranked. Choose one to see its stations.').attr('role', 'group'), tip = tooltip(el);
  const g = svg.selectAll('g').data(b).join('g').attr('transform', (d, i) => `translate(0,${i * rh})`).style('cursor', 'pointer').attr('role', 'button').attr('tabindex', 0).attr('aria-label', (d) => `${d.borough}, ${fmt(d[f])}`)
    .on('click', (e, d) => dash.setParams({ area: d.borough, na: 8 })).on('keydown', (e, d) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); dash.setParams({ area: d.borough, na: 8 }); } })
    .on('pointermove', (e, d) => tip.show(d3.pointer(e, el)[0], b.indexOf(d) * rh + 4, d.borough, [`${num(d.lost)} of ${num(d.trips_week)} trips a week`, `${one(d.loss_rate * 100)}% of trips, ${d.stations} stations`, `Worst: ${d.worst_station}`])).on('pointerleave', leave(() => tip.hide()));
  g.append('rect').attr('width', w).attr('height', rh).style('fill', 'transparent');
  g.append('text').attr('y', 13).text((d) => d.borough).style('fill', (d) => (d === now ? 'var(--color-fg)' : null)).style('font-weight', (d) => (d === now ? 600 : null));
  g.append('rect').attr('y', 19).attr('height', 9).attr('rx', 3).attr('width', (d) => Math.max(2, x(d[f]))).style('fill', C[0]).style('fill-opacity', (d) => (d === now ? 1 : 0.45));
  g.append('text').attr('y', 28).attr('x', (d) => x(d[f]) + 8).text((d) => fmt(d[f])).style('fill', 'var(--color-fg)');
});
const inArea = () => 'borough=' + encodeURIComponent(areaNow().borough);
text('areaname', () => areaNow().borough); text('alost', () => say(areaNow().lost), inArea); text('arate', () => one(areaNow().loss_rate * 100) + '%', inArea); text('acount', () => num(areaNow().stations), inArea); text('amed', () => one(areaNow().median_lost), inArea);
dash.draw('arearows', (el) => {
  const s = rows('stations'), a = areaNow(), p = P(); if (!s || !a) { el.replaceChildren(); return; }
  el.replaceChildren(...s.filter((r) => r.borough === a.borough).sort((x, y) => y[p.sort] - x[p.sort]).slice(0, p.na).map((r) => { const tr = document.createElement('tr'); tr.dataset.key = r.station_id; const n = make('td'); n.append(button('bk-link', r.name, () => goStation(r.station_id))); tr.append(n, make('td', 'n', r.trips_week === 0 ? 'unknown' : few(r.lost)), make('td', 'n', one(r.empty_hours_day)), make('td', 'n', one(r.full_hours_day))); return tr; }));
});
text('zoneline', () => {
  const z = rows('zones').filter((d) => d.day_type === 'weekday'), sum = (from, to, zone) => d3.sum(z.filter((d) => d.hour >= from && d.hour < to && (!zone || d.zone === zone)), (d) => d.lost);
  return `The centre has ${pct(100 * sum(0, 12, 'central') / sum(0, 12))} of the lost trips before noon, and ${pct(100 * sum(18, 24, 'central') / sum(18, 24))} after 18:00.`;
});
dash.draw('zones', (el) => {
  if (wait(el, 'zones')) return; const z = rows('zones').filter((d) => d.day_type === 'weekday'); el.replaceChildren();
  const w = el.clientWidth, h = 250, m = { t: 12, r: 58, b: 24, l: 36 }, names = ['central', 'inner', 'outer'], cap = (n) => n[0].toUpperCase() + n.slice(1), at = (n, hr) => z.find((d) => d.zone === n && +d.hour === hr).lost;
  const x = d3.scaleLinear([0, 23], [m.l, w - m.r]), y = d3.scaleLinear([0, d3.max(z, (d) => d.lost)], [h - m.b, m.t]).nice(4), svg = svgIn(el, w, h, 'Trips lost per hour in central, inner and outer London');
  svg.append('g').selectAll('line').data(y.ticks(4)).join('line').attr('x1', m.l).attr('x2', w - m.r).attr('y1', y).attr('y2', y).style('stroke', 'var(--chart-grid)');
  svg.append('g').selectAll('text').data(y.ticks(4)).join('text').attr('x', m.l - 8).attr('y', (d) => y(d) + 4).attr('text-anchor', 'end').text(num);
  svg.append('g').selectAll('text').data([0, 6, 12, 18, 23]).join('text').attr('x', x).attr('y', h - 4).attr('text-anchor', 'middle').text(hh);
  names.forEach((n, i) => svg.append('path').attr('d', d3.line((hr) => x(hr), (hr) => y(at(n, hr)))(d3.range(24))).style('fill', 'none').style('stroke', C[i]).style('stroke-width', 2).style('stroke-linejoin', 'round'));
  const ends = names.map((n, i) => ({ n, i, y: y(at(n, 23)) })).sort((a, b) => a.y - b.y); ends.forEach((e, i) => { if (i && e.y - ends[i - 1].y < 15) e.y = ends[i - 1].y + 15; });
  ends.forEach((e) => { svg.append('circle').attr('cx', w - m.r + 7).attr('cy', e.y).attr('r', 4).style('fill', C[e.i]); svg.append('text').attr('x', w - m.r + 14).attr('y', e.y + 4).text(cap(e.n)); });
  const rule = svg.append('line').attr('y1', m.t).attr('y2', h - m.b).style('stroke', 'var(--chart-reference)').attr('visibility', 'hidden'), tip = tooltip(el);
  svg.on('pointermove pointerdown', (e) => { const hr = Math.max(0, Math.min(23, Math.round(x.invert(d3.pointer(e, svg.node())[0])))); rule.attr('x1', x(hr)).attr('x2', x(hr)).attr('visibility', 'visible'); tip.show(x(hr), 70, `${hh(hr)} to ${hh(hr + 1)}`, names.map((n) => `${cap(n)}: ${few(at(n, hr))} trips lost`)); }).on('pointerleave', leave(() => { rule.attr('visibility', 'hidden'); tip.hide(); }));
});

// ---------- one station
const here = () => 'station_id=' + current().station_id;
const refillOf = (s) => d3.greatest((rows('refill') || []).filter((r) => r.station_id === s.station_id), (r) => r.lost);      // its worst three hours
text('sname', () => current().name);
text('ssentence', () => {
  const s = current(), n = rows('stations').length;
  if (s.trips_week === 0) return `${s.borough}. There are no journeys from here in last year’s files, so the loss cannot be estimated.`;
  if (s.empty_hours_day < 0.05) return `${s.borough}. This station is almost never empty, so it loses almost nothing.`;
  if (s.lost < 0.5) return `${s.borough}. This station almost never loses a trip: when it is empty, few customers come or the next bike is close.`;
  const need = refillOf(s);
  return `${s.borough}. Number ${s.loss_rank} of ${n} by lost trips. ${need ? `It is worst from ${hh(need.from_hour)} to ${hh(need.from_hour + 3)} on ${need.day_type}s.` : `The worst hour starts at ${hh(s.worst_hour)} on ${s.worst_day_type}s.`}`;
});
// Where should a sign point? To the nearest station that has bikes at least 80% of the time in the three hours when this one is worst.
function signFrom(s) {
  if (s.trips_week === 0 || s.lost_low >= s.lost / 2) return null;                          // most customers had no bike nearby
  const need = refillOf(s), day = need ? need.day_type : s.worst_day_type, from = need ? need.from_hour : Math.min(21, Math.max(0, s.worst_hour - 1));
  const has = (o) => { const p = profiles().get(o.station_id + '|' + day); return p ? 100 - d3.mean(p.empty.slice(from, from + 3)) : 0; };
  const best = nearby(s).map((d) => ({ ...d, has: has(d.o) })).find((d) => d.has >= 80);      // nearby is sorted by distance
  return best && { ...best, day, from };
}
text('sadvice', () => {
  const s = current(), need = refillOf(s), sign = signFrom(s), advice = [];
  if (s.trips_week === 0 || s.lost < 1) return '';
  if (sign) advice.push(`try a sign to ${sign.o.name}, ${num(sign.m)} m away. From ${hh(sign.from)} to ${hh(sign.from + 3)} on ${sign.day}s it has bikes ${pct(sign.has)} of the time.`);
  if (need) advice.push(`${sign ? 'Or bring' : 'bring'} ${plural(need.bikes, 'bike')} before ${hh(need.from_hour)} on ${need.day_type}s.`);
  if (need && s.taken_away >= need.bikes) advice.push(`TfL’s vans took away about ${num(s.taken_away)} bikes a weekday here in 2025, so look at their rounds first.`);
  return advice.length ? 'What to do: ' + advice.join(' ') : '';
});
// The three stations where a sign could win back most: the loss, minus what is left if everyone walks up to 300 metres.
dash.draw('signs', (el) => {
  if (!rows('stations') || !rows('refill') || !profiles()) { el.textContent = '…'; return; }
  const best = [...rows('stations')].sort((a, b) => (b.lost - b.lost_low) - (a.lost - a.lost_low)).filter((s) => signFrom(s)).slice(0, 3);
  el.replaceChildren(...best.flatMap((s, i) => [i === 0 ? '' : i === 2 ? ' and ' : ', ', button('bk-link', s.name.split(',')[0], () => goStation(s.station_id))]));
});
const known = (field) => () => (current().trips_week === 0 ? 'Unknown' : few(current()[field]));
text('slost', known('lost'), here); text('slow', known('lost_low'), here); text('shigh', known('lost_high'), here); text('strips', () => (current().trips_week === 0 ? 'Unknown' : num(current().trips_week)), here);
text('sempty', () => one(current().empty_hours_day) + ' h', here); text('sfull', () => one(current().full_hours_day) + ' h', here); text('sbrought', () => few(current().brought_in), here); text('staken', () => few(current().taken_away), here);
dash.draw('shours', (el) => {
  if (wait(el, 'stations', 'profiles')) return; const p = P(), d = profiles().get(current().station_id + '|' + p.day); el.replaceChildren(); if (!d) { el.append(make('p', 'bk-muted', 'No data for this day type.')); return; }
  if (current().trips_week === 0 && (p.sm === 'lost' || p.sm === 'trips')) { el.append(make('p', '', 'Unknown, because there are no journeys from here in last year’s files. Choose Empty or Full.')); return; }
  const fmt = { lost: few, trips: one, empty: pct, full: pct }[p.sm];
  bars(el, d[p.sm].map((v, hour) => ({ hour, v })), { h: 220, fmt, color: p.sm === 'full' ? C[1] : C[0], label: 'Values per hour at this station', tip: (x) => [`${few(d.lost[x.hour])} trips lost`, `${one(d.trips[x.hour])} trips normally`, `Empty ${pct(d.empty[x.hour])}, full ${pct(d.full[x.hour])}`] });
});
const metres = (a, b) => { const r = Math.PI / 180, s = Math.sin((b.lat - a.lat) * r / 2) ** 2 + Math.cos(a.lat * r) * Math.cos(b.lat * r) * Math.sin((b.lon - a.lon) * r / 2) ** 2; return 12742000 * Math.asin(Math.sqrt(s)); };
const nearby = (s) => rows('stations').filter((o) => o !== s).map((o) => ({ o, m: metres(s, o) })).filter((d) => d.m <= 300).sort((a, b) => a.m - b.m);
dash.draw('near', (el) => {
  const st = rows('stations'), s = current(); if (!st || !s) { el.replaceChildren(); return; }
  const list = nearby(s);
  el.replaceChildren(...(list.length ? list.map(({ o, m }) => { const b = button('', undefined, () => goStation(o.station_id)); b.append(make('span', '', o.name), make('span', '', `${num(m)} m, empty ${pct(o.empty_hours_day / 24 * 100)}`)); return b; }) : [make('p', '', s.lost_low < 0.8 * s.lost ? 'None today. A station close by was open for part of the period, so some customers had a bike within 300 m.' : 'None. A customer who finds this station empty has nowhere close to go.')]));
});
dash.draw('days', (el) => {
  if (wait(el, 'days', 'stations')) return; const id = String(current().station_id), got = new Map(rows('days').filter((r) => String(r.station_id) === id).map((r) => [r.day, r]));
  const all = d3.utcDays(new Date('2025-11-16'), new Date('2025-12-16')).map((t) => { const r = got.get(d3.utcFormat('%Y-%m-%d')(t)), n = +(r?.trips ?? 0), e = +(r?.ebike_trips ?? 0); return { t, a: n - e, b: e }; }); el.replaceChildren();
  if (!got.size) { el.append(make('p', '', 'No journeys from this station in the files.')); return; }
  const w = el.clientWidth, h = 200, m = { t: 12, b: 22, l: 34 }, x = d3.scaleBand(all.map((d) => +d.t), [m.l, w]).paddingInner(0.2), y = d3.scaleLinear([0, d3.max(all, (d) => d.a + d.b) || 1], [h - m.b, m.t]).nice(4), svg = svgIn(el, w, h, 'Trips per day, classic bikes and e-bikes');
  const ticks = y.ticks(4).filter(Number.isInteger); svg.append('g').selectAll('line').data(ticks).join('line').attr('x1', m.l).attr('x2', w).attr('y1', y).attr('y2', y).style('stroke', 'var(--chart-grid)'); svg.append('g').selectAll('text').data(ticks).join('text').attr('x', m.l - 8).attr('y', (d) => y(d) + 4).attr('text-anchor', 'end').text(num);
  const g = svg.append('g').selectAll('g').data(all).join('g').attr('transform', (d) => `translate(${x(+d.t)},0)`);
  g.append('rect').attr('width', x.bandwidth()).attr('y', (d) => y(d.a)).attr('height', (d) => y(0) - y(d.a)).style('fill', C[0]); g.append('rect').attr('width', x.bandwidth()).attr('y', (d) => y(d.a + d.b)).attr('height', (d) => Math.max(0, y(d.a) - y(d.a + d.b) - 1.5)).style('fill', C[1]);
  svg.append('g').selectAll('text').data(all.filter((d, i) => i % (w < 520 ? 10 : 5) === 0)).join('text').attr('x', (d) => x(+d.t)).attr('y', h - 4).text((d) => d3.utcFormat('%-d %b')(d.t));
  const tip = tooltip(el); svg.on('pointermove pointerdown', (e) => { const d = all[Math.floor((d3.pointer(e, svg.node())[0] - m.l) / x.step())]; if (!d) { tip.hide(); return; } tip.show(x(+d.t), y(d.a + d.b), d3.utcFormat('%A %-d %B')(d.t), [`Classic: ${num(d.a)}`, `E-bike: ${num(d.b)}`]); }).on('pointerleave', leave(() => tip.hide()));
});

// ---------- what if
const W = () => rows('whatif')[0];
const WHO = { lost_low: 'Everyone who has a bike within 300 m walks there. Beyond that, the further away it is, the more give up.', lost: 'The further away the next bike is, the more of them give up: 0.194% per metre, as measured in Paris. With that number a little more than half go on. In the collected data it is roughly 4 in 10.', lost_high: 'Everyone who meets an empty station gives up.' };
text('whotext', () => WHO[P().who]);
text('wbefore', () => num(W().before)); text('wsaved', () => num(W().saved)); text('wgbp', () => gbp(W().gbp)); text('wrefill', () => num(P().refill));
dash.draw('wsentence', (el) => { const r = rows('whatif'), p = P(); if (!r) { el.textContent = '…'; return; } if (!p.refill) { el.textContent = 'Move the slider to see what refilling is worth.'; return; } el.replaceChildren(`Keeping ${p.refill} of ${rows('stations').length} stations filled removes `, mark(Math.round(r[0].share * 100) + '%', 'whatif', 'share', ''), ' of the loss.'); el.querySelectorAll('span').forEach((s) => { delete s.dataset.where; s.dataset.row = '0'; }); });
dash.draw('curve', (el) => {
  if (wait(el, 'stations')) return; const p = P(), loss = rows('stations').map((s) => s[p.who]).sort((a, b) => b - a), cum = [0, ...d3.cumsum(loss)]; el.replaceChildren();
  const N = 300, w = el.clientWidth, h = 260, m = { t: 14, r: 12, b: 38, l: 48 }, x = d3.scaleLinear([0, N], [m.l, w - m.r]), y = d3.scaleLinear([0, cum[N] || 1], [h - m.b, m.t]).nice(4), pts = d3.range(0, N + 1, 5), svg = svgIn(el, w, h, 'Trips won back per week against the number of stations that never run empty');
  svg.append('g').selectAll('line').data(y.ticks(4)).join('line').attr('x1', m.l).attr('x2', w - m.r).attr('y1', y).attr('y2', y).style('stroke', 'var(--chart-grid)'); svg.append('g').selectAll('text').data(y.ticks(4)).join('text').attr('x', m.l - 8).attr('y', (d) => y(d) + 4).attr('text-anchor', 'end').text(num);
  svg.append('g').selectAll('text').data([0, 100, 200, 300]).join('text').attr('x', x).attr('y', h - 20).attr('text-anchor', (d) => (d === N ? 'end' : 'middle')).text(num); svg.append('text').attr('x', (m.l + w - m.r) / 2).attr('y', h - 3).attr('text-anchor', 'middle').text('Stations that never run empty');
  svg.append('path').attr('d', d3.area((d) => x(d), y(0), (d) => y(cum[d]))(pts.filter((d) => d <= p.refill))).style('fill', C[0]).style('fill-opacity', 0.16);
  svg.append('path').attr('d', d3.line((d) => x(d), (d) => y(cum[d]))(pts)).style('fill', 'none').style('stroke', C[0]).style('stroke-width', 2);
  const dot = cum[p.refill]; svg.append('circle').attr('cx', x(p.refill)).attr('cy', y(dot)).attr('r', 6).style('fill', C[0]).style('stroke', 'var(--color-panel)').style('stroke-width', 2);
  const tip = tooltip(el), at = (e) => Math.max(0, Math.min(N, Math.round(x.invert(d3.pointer(e, svg.node())[0]) / 5) * 5));
  svg.style('cursor', 'pointer').on('pointermove', (e) => { const n = at(e); tip.show(x(n), y(cum[n]), `${n} stations`, [`${num(cum[n])} trips won back a week`]); }).on('pointerleave', leave(() => tip.hide())).on('click', (e) => dash.setParams({ refill: at(e) }));
});

// ---------- example questions
const asked = () => { const a = rows('asked'); return a ? a[Math.min(a.length - 1, +P().q || 0)] : null; };
dash.draw('questions', (el) => { const now = asked(); el.replaceChildren(...(rows('asked') || []).map((r, i) => { const b = button('bk-btn', r.question, () => dash.setParams({ q: i })); b.setAttribute('aria-pressed', String(r === now)); return b; })); });
dash.draw('answer', (el) => {
  const a = asked(); if (!a) { el.replaceChildren(); return; } const list = JSON.parse(a.result), cols = JSON.parse(a.columns), isN = (c) => typeof list[0][c] === 'number', t = document.createElement('table'), th = document.createElement('thead'), tb = document.createElement('tbody'), hr = document.createElement('tr');
  hr.append(...cols.map((c) => make('th', isN(c) ? 'n' : '', c.replaceAll('_', ' ')))); th.append(hr); tb.append(...list.map((r) => { const tr = document.createElement('tr'); tr.append(...cols.map((c) => make('td', isN(c) ? 'n' : '', isN(c) ? d3.format(',')(r[c]) : r[c]))); return tr; })); t.append(th, tb); el.replaceChildren(t);
});
dash.draw('sql', (el) => { const a = asked(); el.replaceChildren(...(a ? [make('pre', '', a.sql)] : [])); });

})();
