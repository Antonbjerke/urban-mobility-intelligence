// A small data layer for page.js: loads the JSON files, remembers the visitor's choices,
// and redraws the visible parts of the page when something changes.
(() => {
  const loaded = {};        // file name -> {status, data}
  const calcs = {};         // name -> {inputs, fn}: numbers worked out from the files
  const remembered = {};    // name -> last calculated answer
  const params = {};        // the visitor's choices
  const listeners = [], drawings = [], mounted = new Map();
  let version = 0, waiting = false;
  const FOCUS = 'button, input, [tabindex]';

  function load(name) {
    loaded[name] = { status: 'loading', data: [] };
    fetch(`data/${name}.json`)
      .then((answer) => { if (!answer.ok) throw new Error(answer.status); return answer.json(); })
      .then((data) => { loaded[name] = { status: 'ok', data }; })
      .catch(() => { loaded[name] = { status: 'error', data: [] }; })
      .finally(redrawSoon);
  }

  function data(name) {
    if (!calcs[name]) { if (!loaded[name]) load(name); return loaded[name]; }
    const inputs = calcs[name].inputs.map(data), missing = inputs.find((i) => i.status !== 'ok');
    if (missing) return { status: missing.status, data: null };
    if (!remembered[name] || remembered[name].version !== version) remembered[name] = { version, data: calcs[name].fn(...inputs.map((i) => i.data)) };
    return { status: 'ok', data: remembered[name].data };
  }

  function draw(name, fn) {
    if (fn) { drawings.push([name, fn]); redrawSoon(); } else redraw(name);
  }

  function redraw(only) {
    listeners.forEach((fn) => fn());
    for (const [name, fn] of drawings) {
      if (only && only !== name) continue;
      document.querySelectorAll(`[data-draw="${name}"]`).forEach((el) => {
        if (el.closest('[hidden]')) return;
        const had = el.contains(document.activeElement) ? [...el.querySelectorAll(FOCUS)].indexOf(document.activeElement) : -1;
        try {
          if (typeof fn === 'function') { fn(el); if (had >= 0) el.querySelectorAll(FOCUS)[had]?.focus({ preventScroll: true }); return; }
          if (!mounted.has(el)) { el.replaceChildren(); mounted.set(el, fn.mount(el)); }
          fn.update(el, mounted.get(el));
        } catch (error) { console.error(name, error); }
      });
    }
  }

  function redrawSoon() {
    if (waiting) return;
    waiting = true;
    requestAnimationFrame(() => { waiting = false; redraw(); });
  }

  let width = window.innerWidth;
  window.addEventListener('resize', () => { if (window.innerWidth !== width) { width = window.innerWidth; redrawSoon(); } });

  window.dash = {
    colors: ['var(--series-1)', 'var(--series-2)', 'var(--series-3)'],
    data, draw,
    calc: (name, definition) => { calcs[name] = definition; },
    params: () => ({ ...params }),
    setParams: (changes) => { Object.assign(params, changes); version += 1; redrawSoon(); },
    onData: (fn) => { listeners.push(fn); redrawSoon(); },
    setLink: (tab) => { if (location.hash !== '#/' + tab) history.pushState(null, '', '#/' + tab); redrawSoon(); },
  };
})();
