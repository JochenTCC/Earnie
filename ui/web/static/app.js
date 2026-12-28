'use strict';
// Web UI. The daemon sends data, this script draws them.

const $ = (id) => document.getElementById(id);
const state = { page: null, meta: null, window: { cycle: 0, segment: 0 }, anchor: null, timers: [], axis: null, busy: new Set(), failed: new Map(), weekOpen: new Set() };

// Everything goes through here before it becomes HTML: names come from the user's configuration.
const escapeHtml = (text) => String(text).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const markdown = (text) => escapeHtml(text ?? '')
  .replace(/:small\[(.*?)\]/g, '<small>$1</small>')
  .replace(/:orange\[(.*?)\]/g, '<span class="orange">$1</span>')
  .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
  .replace(/(^|[\s(])\*([^\s*](?:[^*\n]*[^\s*])?)\*(?=[\s.,;:)!?]|$)/g, '$1<em>$2</em>')
  .replace(/`(.+?)`/g, '<code>$1</code>')
  .replace(/\[([^\]]+)\]\((https:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>')
  .replace(/ {2}\n/g, '<br>')
  .replace(/\n+(?=- )/g, '\n').replace(/\n- /g, '<br>• ')
  .replace(/\n\n/g, '<br>');
const paragraphs = (lines) => (lines ?? []).map((line) => `<p>${markdown(line)}</p>`).join('');

function show(element, text) {
  element.hidden = !text;
  if (text) element.innerHTML = markdown(text);
}

async function api(path, options) {
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    show($('offline'), '○ Keine Verbindung zu Earnie');
    throw new Error('offline');
  }
  show($('offline'), null);
  const body = await response.json();
  if (!response.ok) throw new Error(body.error);
  return body;
}

let plotlyLoading = null;
const dayNames = (weekday) => Array.from({ length: 7 }, (_, day) => new Date(2026, 1, 1 + day).toLocaleDateString('de-DE', { weekday }).replace('.', '')); // from Sunday
const monthNames = (month) => Array.from({ length: 12 }, (_, index) => new Date(2026, index, 1).toLocaleDateString('de-DE', { month }).replace('.', ''));
const GERMAN = { moduleType: 'locale', name: 'de', dictionary: {}, format: { days: dayNames('long'), shortDays: dayNames('short'), months: monthNames('long'), shortMonths: monthNames('short'), date: '%d.%m.%Y' } };
function plotly() {
  plotlyLoading ??= new Promise((resolve, reject) => {
    const script = document.createElement('script');
    script.src = 'plotly.min.js';
    script.onload = () => { window.Plotly.register(GERMAN); resolve(window.Plotly); };
    script.onerror = () => { plotlyLoading = null; reject(new Error('Chart-Bibliothek nicht geladen.')); };
    document.head.append(script);
  });
  return plotlyLoading;
}

// The part of Plotly's Python default template the charts rely on: room for tick labels and titles.
const AXIS = { automargin: true, title: { standoff: 15 } };
const TEMPLATE = { layout: { xaxis: AXIS, yaxis: AXIS } };
const TOUCH = matchMedia('(hover: none)').matches;

async function draw(box, chart) {
  box.hidden = !chart?.data;
  if (box.hidden) return;
  const lib = await plotly();
  // Aspect rule of ui/chart_aspect.py: height from the width, never below the floor.
  if (chart.ratio) {
    box.style.aspectRatio = `${chart.ratio} / 1`;
    box.style.minHeight = `${chart.min_height}px`;
  }
  const layout = { template: TEMPLATE, ...chart.layout, uirevision: 'keep', paper_bgcolor: 'rgba(0,0,0,0)', autosize: true };
  await lib.react(box, chart.data, layout, { locale: 'de', responsive: true, displaylogo: false, displayModeBar: box.id === 'axis' || TOUCH ? false : 'hover' });
}

function drawLegend(box, entries) {
  box.replaceChildren(...(entries ?? []).map(([name, color]) => {
    const item = document.createElement('span'), swatch = document.createElement('i');
    swatch.style.backgroundColor = color;
    item.append(swatch, name);
    return item;
  }));
}

// --- Cockpit ---------------------------------------------------------------------------------

async function loadCockpitLive() {
  const data = await api('api/cockpit/live');
  $('status-line').innerHTML = markdown(`${data.status.icon} ${data.status.sentence}`);
  $('status-reason').innerHTML = markdown(data.status.reason);
  $('status-link').textContent = data.status.link;
  show($('flow-warning'), data.flow.warning);
  const flow = $('flow');
  // An unchanged picture stays, so that its animation runs on.
  if (flow.svgText !== data.flow.svg) { flow.svgText = data.flow.svg; flow.innerHTML = data.flow.svg ?? ''; }
  $('flow-captions').innerHTML = data.flow.captions.map((line) => `<p>${escapeHtml(line)}</p>`).join('');
  for (const [id, line] of Object.entries(data.evs)) {
    const place = document.querySelector(`[data-ev="${CSS.escape(id)}"] .live`);
    if (place) place.textContent = ` · ${line}`;
  }
}

// --- weekly plan, wallboxes, snow switch ------------------------------------------------------

const lastDayPlan = {}; // the plan of a day type before it was switched off, for switching it on again

function weekPlan(ev) {
  const box = document.createElement('details');
  box.className = 'week';
  box.open = state.weekOpen.has(ev.id);
  box.addEventListener('toggle', () => { if (box.isConnected) state.weekOpen[box.open ? 'add' : 'delete'](ev.id); });
  const { error, intro, days = [] } = ev.week;
  box.innerHTML = '<summary>📅 Jede Woche (Hausprofil)</summary>'
    + (error ? `<p class="notice error">${markdown(error)}</p>` : `<p class="caption">${markdown(intro)}</p>`);
  for (const day of days) {
    const key = `${ev.id}/${day.day}`;
    if (day.block) lastDayPlan[key] = day.block;
    const last = lastDayPlan[key], ready = day.on || !last ? day.ready : last.ready_by_hour % 24;
    const hours = Array.from({ length: 24 }, (_, h) => `<option value="${h}"${h === ready ? ' selected' : ''}>${String(h).padStart(2, '0')}:00</option>`).join('');
    const row = document.createElement('div');
    row.className = 'day';
    row.innerHTML = `<label class="switch"><input type="checkbox"${day.on ? ' checked' : ''}> ${escapeHtml(day.label)}</label>
      <label>Fertig um <select${day.on ? '' : ' disabled'}>${hours}</select></label><p class="caption">${escapeHtml(day.caption ?? '')}</p>`;
    row.querySelector('input').addEventListener('change', (e) => save({ kind: 'week', ev: ev.id, day: day.day, on: e.target.checked, restore: last ?? null }));
    row.querySelector('select').addEventListener('change', (e) => save({ kind: 'week', ev: ev.id, day: day.day, ready: Number(e.target.value) }));
    box.append(row);
  }
  return box;
}

function showWallboxes(data) {
  const box = $('wallboxes');
  box.hidden = !data;
  if (!data) return;
  const chosen = Object.fromEntries([...box.querySelectorAll('select')].map((s) => [s.name, s.value]));
  box.innerHTML = '<h3>🔌 Wallboxen</h3>';
  for (const row of data.rows) {
    const part = document.createElement('div');
    part.className = 'wallbox';
    part.innerHTML = `<p>${markdown(row.text)}</p>${row.note ? `<p class="caption">${escapeHtml(row.note)}</p>` : ''}`;
    if (row.choices.length) {
      const name = `${row.id}/${row.session}`;
      const options = row.choices.map(([id, label]) => `<option value="${escapeHtml(id)}"${chosen[name] === id ? ' selected' : ''}>${escapeHtml(label)}</option>`).join('');
      part.insertAdjacentHTML('beforeend', `<div class="pick"><label>Welches Auto steht hier? <select name="${escapeHtml(name)}">${options}</select></label><button>Zuordnen</button></div>`);
      part.querySelector('button').addEventListener('click', () => save(
        { kind: 'wallbox', wallbox: row.id, ev: part.querySelector('select').value, session: String(row.session) },
        'Auswahl gesendet – Earnie übernimmt sie gleich.',
      ));
    }
    box.append(part);
  }
  box.insertAdjacentHTML('beforeend', `<div class="caption">${paragraphs(data.captions)}</div>`);
}

function showSnow(data) {
  const box = $('snow');
  box.hidden = !data;
  if (!data) return;
  box.innerHTML = `<h3>❄️ Schnee auf der PV</h3>${data.error ? `<p class="notice error">${markdown(data.error)}</p><button>${escapeHtml(data.reset)}</button>` : ''}`
    + (data.hint ? `<p class="caption">${escapeHtml(data.hint)}</p>` : '');
  box.querySelector('button')?.addEventListener('click', () => save({ kind: 'snow_reset' }));
  for (const plane of data.planes) {
    const part = document.createElement('div');
    part.innerHTML = `<label class="switch"><input type="checkbox"${plane.on ? ' checked' : ''}> ${escapeHtml(plane.label)}</label><p class="caption">${escapeHtml(plane.caption ?? '')}</p>`;
    part.querySelector('input').addEventListener('change', (e) => save({ kind: 'snow', plane: plane.id, on: e.target.checked }));
    box.append(part);
  }
  box.insertAdjacentHTML('beforeend', `<div class="caption">${paragraphs([data.help, ...data.notes].filter(Boolean))}</div>`);
}

function evCard(ev) {
  const card = document.createElement('section');
  card.className = 'card';
  card.dataset.ev = ev.id;
  const live = document.querySelector(`[data-ev="${CSS.escape(ev.id)}"] .live`)?.textContent ?? '';
  card.innerHTML = `<h3>🚗 ${escapeHtml(ev.label)}<span class="live"></span></h3>`;
  card.querySelector('.live').textContent = live;
  const v = ev.inputs;
  if (!v) { card.append(weekPlan(ev)); return card; }
  const options = v.limit_options.map((n) => `<option value="${n}"${n === v.limit ? ' selected' : ''}>${n} %</option>`).join('');
  card.insertAdjacentHTML('beforeend', `
    <p class="caption">Nur bis zur nächsten Fertig-Zeit – danach gilt wieder der Wochenplan.</p>
    <div class="fields">
      <div><label>Fertig um <input type="time" step="900" name="ready" value="${v.ready ?? ''}"></label><p class="caption">${escapeHtml(v.ready_origin)}</p></div>
      <div>${v.limit === null ? 'Ladeziel: noch nicht gelesen' : `<label>Ladeziel <select name="limit">${options}</select></label>`}<p class="caption">${escapeHtml(v.limit_origin)}</p></div>
      <div><label class="switch"><input type="checkbox" name="charge_now"${v.charge_now ? ' checked' : ''}${v.charge_now_disabled ? ' disabled' : ''}> ⚡ Jetzt laden (bis zum Ladeziel, ohne auf günstigen Strom zu warten)</label><p class="caption">${escapeHtml(v.charge_now_origin)}</p></div>
      ${v.exceptions ? '<div><button name="reset">Ausnahmen beenden</button></div>' : ''}
    </div>`);
  const field = (name) => card.querySelector(`[name=${name}]`);
  // „change“ of a time field fires while typing; it is saved when the field is left.
  field('ready').addEventListener('blur', (e) => { if (e.target.value && e.target.value !== v.ready) save({ kind: 'ready', ev: ev.id, value: e.target.value }); });
  field('limit')?.addEventListener('change', (e) => save({ kind: 'limit', ev: ev.id, value: Number(e.target.value) }));
  field('charge_now').addEventListener('change', (e) => save({ kind: 'charge_now', ev: ev.id, on: e.target.checked }));
  field('reset')?.addEventListener('click', () => save({ kind: 'reset', ev: ev.id }));
  card.append(weekPlan(ev));
  return card;
}

const editing = () => document.activeElement?.closest('#evs, #absence, #wallboxes, #snow') && document.activeElement.matches('input, select');

function showCockpitPage(data, { force = false } = {}) {
  document.querySelector('[data-md=title]').innerHTML = markdown(data.title);
  document.querySelector('[data-md=savings_line]').innerHTML = markdown(data.savings_line);
  if (force || !editing()) {
    show($('cockpit-error'), data.error);
    $('reset-inputs').hidden = !data.error;
    showWallboxes(data.wallboxes);
    showSnow(data.snow);
    $('evs').replaceChildren(...data.evs.map(evCard));
    const absence = data.absence;
    $('absence').hidden = !absence;
    if (absence) {
      $('absent').checked = absence.on;
      Object.assign($('absent-until'), { value: absence.until, min: absence.min });
      const smarthome = 'Auch im Smarthome als abwesend gesetzt: Das Cockpit kann das nicht aufheben, das geht nur im Smarthome.';
      $('absent-caption').textContent = [absence.caption, absence.smarthome && smarthome].filter(Boolean).join(' · ');
    }
  }
  $('plan').hidden = !data.plan;
  if (data.plan) $('plan-lines').innerHTML = paragraphs(data.plan.lines);
  state.axis = data.plan?.axis;
  $('axis-box').hidden = !state.axis;
  if ($('axis-box').open) return draw($('axis'), state.axis);
}

const loadCockpitPage = async () => showCockpitPage(await api('api/cockpit/page'));

const post = (change) => api('api/input', {
  method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Earnie-Web': '1' }, body: JSON.stringify(change),
});

async function save(change, done = null) {
  try {
    const data = await post(change);
    await showCockpitPage(data, { force: true });
    show($('cockpit-message'), data.message ?? done);
  } catch (error) {
    // The fields go back to what is stored, the message says why.
    // Forced, because the refused field still has the focus.
    await api('api/cockpit/page').then((data) => showCockpitPage(data, { force: true })).catch(() => {});
    show($('cockpit-message'), null);
    show($('cockpit-error'), error.message);
  }
  run(loadCockpitLive);
  // The daemon plans again now; show its answer before the next regular refresh.
  if (change.kind === 'week' || change.kind === 'wallbox') setTimeout(() => { if (state.page === 'cockpit') run(loadCockpitPage); }, 8000);
}

async function loadCockpitSavings() {
  if (!$('savings-box').open) return;
  const query = new URLSearchParams(state.anchor ? { anchor: state.anchor } : {});
  await showSavings(document.querySelector('#cockpit .savings'), await api(`api/cockpit/savings?${query}`), loadCockpitSavings);
}

// --- savings tile and Chart 2, on both pages -------------------------------------------------

async function showSavings(box, data, reload) {
  if (!box.firstChild) {
    box.innerHTML = '<div class="tile"></div><h3></h3><details class="help"><summary>Wie wird gerechnet?</summary><div></div></details><fieldset class="anchors"></fieldset><p class="notice error" role="alert" hidden></p><div class="chart"></div><div class="legend"></div><div class="caption hints"></div>';
  }
  const part = (selector) => box.querySelector(selector), tile = data.savings, chart = data.chart2;
  part('.tile').innerHTML = (tile.warning ? `<p class="notice warning">${markdown(tile.warning)}</p>` : '')
    + (tile.amount ? `<div>${escapeHtml(tile.label)}</div><div class="amount">${escapeHtml(tile.amount)}</div>` : '')
    + `<div class="caption">${paragraphs(tile.captions)}</div>`;
  part('.help').hidden = !tile.help;
  if (tile.help) part('.help div').innerHTML = tile.help.split('\n\n').map((text) => `<p>${markdown(text)}</p>`).join('');
  part('h3').textContent = chart?.title ?? '';
  part('.hints').innerHTML = chart ? paragraphs(chart.captions) : '<p>Ohne aktuellen Plan gibt es hier keinen Chart.</p>';
  show(part('.notice.error'), chart?.error);
  const anchors = part('.anchors');
  anchors.innerHTML = Object.entries(chart?.anchors ?? {}).map(([key, label]) =>
    `<label class="switch"><input type="radio" name="anchor-${state.page}" value="${key}"${key === chart.anchor ? ' checked' : ''}> ${escapeHtml(label)}</label>`).join('');
  anchors.onchange = (e) => { state.anchor = e.target.value; run(reload); };
  drawLegend(part('.legend'), chart?.legend);
  await draw(part('.chart'), chart);
}

// --- Monitor ---------------------------------------------------------------------------------

let chartsRequest = 0;
async function loadMonitorCharts(move = {}) {
  const query = new URLSearchParams({ ...state.window, ...(state.anchor && { anchor: state.anchor }), ...move });
  const number = ++chartsRequest;
  const data = await api(`api/monitor/charts?${query}`);
  if (number !== chartsRequest) return; // a newer choice is on its way
  state.window = { cycle: data.nav.cycle, segment: data.nav.segment };
  const notices = [...data.notices, ...(data.no_plan ? [{ kind: 'info', text: data.no_plan }] : [])];
  $('notices').innerHTML = notices.map((n) => `<p class="notice ${n.kind === 'warning' ? 'warning' : ''}">${markdown(n.text)}</p>`).join('');
  $('chart1-title').textContent = data.chart1?.title ?? '';
  $('chart1-captions').innerHTML = (data.chart1?.captions ?? []).map(markdown).join('<br>');
  for (const button of document.querySelectorAll('#window-nav button')) button.disabled = !data.nav[button.dataset.go];
  Object.assign($('nav-date'), { min: data.nav.min ?? '', max: data.nav.max ?? '', value: data.nav.date, disabled: !data.nav.min });
  drawLegend($('chart1-legend'), data.chart1?.legend);
  await draw($('chart1'), data.chart1);
  await showSavings(document.querySelector('#monitor .savings'), data, loadMonitorCharts);
}

async function loadMonitorLive() {
  const data = await api('api/monitor/live');
  $('sankey-caption').innerHTML = markdown(data.caption);
  show($('sankey-warning'), data.warning);
  show($('sankey-scale'), data.scale);
  const c = data.countdown;
  $('countdown').innerHTML = markdown(`🔄 **Optimierungs-Takt:** Viertelstunden (:00 / :15 / :30 / :45) | ⏱️ Letzter Lauf (main.py): **${c.last ?? '–'}**  \n⏳ **Nächster main.py-Takt:** \`${c.next}\` (in \`${c.seconds}\` s)`);
  await draw($('sankey'), data.chart);
}

// --- manual devices --------------------------------------------------------------------------

const deviceCard = (device) => {
  const card = document.createElement('section');
  card.className = 'card';
  card.innerHTML = `<h3>${escapeHtml(device.name)}</h3><div class="caption">${paragraphs(device.captions)}</div>`;
  return card;
};
const tinted = ({ text, color }) => `<span${color ? ` style="color:${escapeHtml(color)}"` : ''}>${escapeHtml(text)}</span>`;

function adviceCard(device, labels) {
  const card = deviceCard(device);
  if (device.warning) {
    card.insertAdjacentHTML('beforeend', `<p class="notice warning">${markdown(device.warning)}</p>`);
    return card;
  }
  const rows = device.starts.map((start) => `<tr><td><label><input type="checkbox" value="${escapeHtml(start.at)}"${start.planned ? ' checked' : ''} aria-label="Start um ${escapeHtml(start.time)} einplanen">${escapeHtml(start.time)}</label></td>
    <td class="ranking" role="img" aria-label="${start.stars} von 5 Sternen">${escapeHtml(start.ranking)}</td><td class="delta">${tinted(start.delta)}</td></tr>`).join('');
  card.insertAdjacentHTML('beforeend', `<p>${markdown(device.best)} · Delta (sofort): ${tinted(device.now)}</p>
    ${device.plan ? `<p class="notice">${markdown(device.plan)}</p>` : ''}<p class="caption">${markdown(labels.plan_hint)}</p>
    <table class="starts"><thead><tr><th>Startzeit</th><th>Ranking</th><th class="delta">Delta (€)</th></tr></thead><tbody>${rows}</tbody></table>
    ${device.skipped ? `<p class="caption">${markdown(device.skipped)}</p>` : ''}`);
  card.querySelector('tbody').addEventListener('change', (e) => saveDevice({ kind: 'device_plan', device: device.id, start: e.target.value, on: e.target.checked }));
  return card;
}

function reserveCard(device, labels) {
  const card = deviceCard(device);
  if (device.error) {
    card.insertAdjacentHTML('beforeend', `<p class="notice error">${markdown(device.error)}</p>`);
    return card;
  }
  card.insertAdjacentHTML('beforeend', `<div class="actions"><button>${escapeHtml(labels.on)}</button><button title="${escapeHtml(device.released ? labels.off_help : labels.off_locked_help)}"${device.released ? '' : ' disabled'}>${escapeHtml(labels.off)}</button></div>`);
  card.querySelectorAll('button').forEach((button, index) => button.addEventListener('click', () => saveDevice({ kind: 'device_trigger', device: device.id, on: index === 0 })));
  return card;
}

function cards(box, title, list) {
  const heading = document.createElement('h2');
  heading.textContent = title;
  box.replaceChildren(...(list.length ? [heading, ...list] : []));
}

let starsEdited = false; // typed but not saved: a refresh leaves the fields alone

function showDevices(data) {
  $('devices-title').textContent = data.title;
  $('devices-help').innerHTML = paragraphs(data.help.split('\n\n'));
  show($('devices-intro'), data.intro);
  const notice = data.notice;
  $('devices-notice').innerHTML = notice ? `<p class="${notice.kind === 'caption' ? 'caption' : `notice ${notice.kind}`}">${markdown(notice.text)}</p>` : '';
  // The focus stays on the same start or button when the cards are drawn again.
  const focus = document.activeElement?.closest('#devices-advice, #devices-reserve');
  const place = focus && [...focus.querySelectorAll('input, button')].indexOf(document.activeElement);
  cards($('devices-advice'), 'Start-Empfehlung', data.advice.map((device) => adviceCard(device, data.labels)));
  cards($('devices-reserve'), 'Energiereserve', data.reserve.map((device) => reserveCard(device, data.labels)));
  focus?.querySelectorAll('input, button')[place]?.focus({ preventScroll: true });
  $('devices-stars').hidden = !data.stars;
  if (!data.stars || starsEdited) return;
  $('devices-stars-help').textContent = data.stars.help;
  $('devices-stars-form').firstElementChild.innerHTML = data.stars.fields.map((f) =>
    `<label>${escapeHtml(f.label)} <input type="number" name="${f.key}" min="${f.min}" step="${f.step}" value="${f.value}"></label>`).join('');
}

const loadDevices = async () => showDevices(await api('api/devices/page'));

async function saveDevice(change) {
  try {
    const data = await post(change);
    if (change.kind === 'device_stars') starsEdited = false;
    showDevices(data);
    show($('devices-error'), null);
    show($('devices-message'), data.message);
  } catch (error) {
    await loadDevices().catch(() => {}); // back to what is stored
    show($('devices-message'), null);
    show($('devices-error'), error.message);
  }
}

$('devices-stars-form').addEventListener('input', () => { starsEdited = true; });
$('devices-stars-form').addEventListener('submit', (e) => {
  e.preventDefault();
  // An empty or unreadable field is sent as null and refused with its name.
  const values = [...e.target.querySelectorAll('input')].map((field) => [field.name, Number.isNaN(field.valueAsNumber) ? null : field.valueAsNumber]);
  saveDevice({ kind: 'device_stars', ...Object.fromEntries(values) });
});

// --- optimizer service -----------------------------------------------------------------------

// Set the text only when it changed: a redraw would take away the user's selection and scroll position.
const setText = (element, text) => { if (element.textContent !== (text ?? '')) element.textContent = text ?? ''; };
const setHtml = (element, html) => { if (element.shown !== html) { element.shown = html; element.innerHTML = html; } };

function showService(data) {
  setText($('service-title'), data.title);
  setHtml($('service-help'), paragraphs(data.help.split('\n\n')));
  show($('service-ehal'), data.error);
  $('service-status').innerHTML = markdown(data.status);
  Object.assign($('service-switch-ui'), { textContent: data.switch_ui ?? '', hidden: !data.switch_ui });
  Object.assign($('service-recompute'), { textContent: data.recompute.label, disabled: !data.recompute.enabled });
  setText($('service-recompute-help'), data.recompute.help);
  Object.assign($('service-silent'), { checked: data.silent.on, disabled: data.silent.disabled });
  setText($('service-silent-label'), data.silent.label);
  setHtml($('service-silent-caption'), markdown(data.silent.caption));
  $('mqtt-release').hidden = !data.mqtt_release;
  if (data.mqtt_release) {
    setHtml($('mqtt-release-warning'), markdown(data.mqtt_release.warning));
    setHtml($('mqtt-release-check'), markdown(data.mqtt_release.check));
    setText($('mqtt-release-allow'), data.mqtt_release.button);
  } else $('mqtt-release-ready').checked = false;
  $('mqtt-release-allow').disabled = !$('mqtt-release-ready').checked;
  showConsumption(data.consumption);
  $('service-performance').innerHTML = paragraphs(data.performance.lines);
  show($('service-performance-warning'), data.performance.warning);
  setText($('service-log-title'), `Dienst-Log: letzte ${data.log.lines} Zeilen`);
  setText($('service-log-path'), `Pfad: ${data.log.path} · Auto-Aktualisierung alle ${state.meta.status_sec} s`);
  if (!$('service-log-levels').firstChild) {
    $('service-log-levels').innerHTML = data.log.levels.map((level) =>
      `<label class="switch"><input type="checkbox" value="${level}"${data.log.shown.includes(level) ? ' checked' : ''}> ${level}</label>`).join('');
  }
  const usage = data.usage;
  Object.assign($('usage-on'), { checked: usage.on, disabled: usage.disabled });
  setText($('usage-label'), usage.label);
  setHtml($('usage-caption'), markdown(usage.caption));
  setText($('usage-help'), usage.help);
  setText($('usage-fields'), usage.fields);
  show($('usage-error'), usage.error);
  $('usage-preview').hidden = !usage.preview;
  setText($('usage-preview'), usage.preview);
  setHtml($('usage-points'), markdown(usage.points));
  setHtml($('points-caption'), markdown(data.points.caption));
  show($('points-error'), data.points.error);
  setText($('points-total'), data.points.total === null ? '' : String(data.points.total));
  setHtml($('points-rows'), data.points.rows.map(([label, count]) => `<tr><td>${escapeHtml(label)}</td><td>${count}</td></tr>`).join(''));
}

function showConsumption(data) {
  $('consumption').hidden = !data;
  if (!data) return;
  show($('consumption-state'), data.state);
  show($('consumption-problem'), data.problem);
  setText($('consumption-help'), data.help);
  Object.assign($('consumption-generate'), { textContent: data.label, disabled: data.disabled || data.running });
  show($('consumption-busy'), data.running ? 'Verbrauchsdaten werden erzeugt, das kann einige Minuten dauern …' : null);
}

async function generateConsumption() {
  $('consumption-generate').disabled = true;
  show($('service-message'), null);
  show($('service-error'), null);
  show($('consumption-busy'), 'Verbrauchsdaten werden erzeugt, das kann einige Minuten dauern …');
  try {
    show($('service-message'), (await api('api/service/consumption', upload(''))).message);
  } catch (error) {
    show($('service-error'), error.message === 'offline' ? 'Keine Verbindung zu Earnie.' : error.message);
    $('service-error').scrollIntoView({ block: 'center' });
  }
  await loadService();
  await loadNotices();
}

const loadService = async () => showService(await api('api/service/page'));

async function loadServiceLog() {
  if (!$('service-log').open) return;
  const levels = [...$('service-log-levels').querySelectorAll('input:checked')].map((box) => box.value);
  const data = await api(`api/service/log?levels=${levels}`);
  const box = $('service-log-text');
  const atEnd = box.scrollTop + box.clientHeight >= box.scrollHeight - 5; // also true for the first text
  show($('service-log-note'), data.note);
  box.hidden = data.text === null;
  setText(box, data.text);
  if (atEnd) box.scrollTop = box.scrollHeight;
}

async function saveService(change) {
  try {
    const data = await post(change);
    showService(data);
    show($('service-error'), null);
    show($('service-message'), data.message);
    if (data.restarting) await waitForRestart();
    if (data.switching) await waitForStreamlit();
  } catch (error) {
    await loadService().catch(() => {});
    show($('service-message'), null);
    show($('service-error'), error.message);
  }
}

// Earnie is back when it answers with another start number; by default the page then loads anew.
async function waitForRestart(back = () => location.reload()) {
  state.restarting = true;
  schedule();
  for (const button of document.querySelectorAll('main button')) button.disabled = true;
  for (let tries = 0; tries < 150; tries++) {
    await new Promise((resolve) => setTimeout(resolve, 2000));
    const meta = await api('api/meta').catch(() => null);
    if (meta && meta.boot !== state.meta.boot) { back(meta); return; }
  }
  show($('offline'), 'Earnie antwortet seit 5 Minuten nicht. Bitte im Log nachsehen.');
}

async function waitForStreamlit() {
  state.restarting = true;
  schedule();
  for (const button of document.querySelectorAll('main button')) button.disabled = true;
  for (let tries = 0; tries < 150; tries++) {
    await new Promise((resolve) => setTimeout(resolve, 2000));
    const answer = await fetch('_stcore/health').catch(() => null);
    if (answer?.ok) { location.replace(location.pathname); return; }
  }
  show($('offline'), 'Earnie antwortet seit 5 Minuten nicht. Bitte im Log nachsehen.');
}

$('service-switch-ui').addEventListener('click', () => saveService({ kind: 'switch_ui' }));
$('service-restart').addEventListener('click', () => saveService({ kind: 'restart' }));
$('consumption-generate').addEventListener('click', () => run(generateConsumption, true));
$('service-recompute').addEventListener('click', () => saveService({ kind: 'recompute' }));
$('service-silent').addEventListener('change', (e) => saveService({ kind: 'silent', on: e.target.checked }));
$('mqtt-release-ready').addEventListener('change', (e) => { $('mqtt-release-allow').disabled = !e.target.checked; });
$('mqtt-release-allow').addEventListener('click', () => saveService({ kind: 'mqtt_release', fallback_ready: $('mqtt-release-ready').checked }));
$('usage-on').addEventListener('change', (e) => saveService({ kind: 'usage_ping', on: e.target.checked }));
for (const [id, event] of [['service-log', 'toggle'], ['service-log-levels', 'change'], ['service-log-refresh', 'click']]) $(id).addEventListener(event, () => run(loadServiceLog));

// --- Smarthome-Backend -------------------------------------------------------------------------

const backend = { data: null, chosen: null, drawn: null, scanned: false, busy: false };
const AFTER_RESTART = 'earnie-after-restart';

function showBackend(data) {
  backend.data = data;
  setText($('backend-title'), data.title);
  setHtml($('backend-help'), paragraphs(data.help.split('\n\n')));
  show($('backend-shadow'), data.shadow);
  $('backend-status-card').hidden = !data.configured;
  setHtml($('backend-status'), markdown(data.status));
  setHtml($('backend-notices'), data.notices.map(({ kind, text }) => `<p class="notice ${kind}">${markdown(text)}</p>`).join(''));
  setText($('backend-released'), data.released);
  $('backend-callback').hidden = !data.callback;
  setText($('backend-callback'), data.callback);
  const choice = backend.chosen ?? data.active;
  $('backend-access').hidden = !choice || Boolean(data.shadow);
  $('backend-choose').hidden = Boolean(data.shadow);
  setText($('backend-choose-title'), data.configured ? 'Backend ändern' : 'Backend suchen oder auswählen');
  // Only a new choice draws the form: the page reloads on its own while someone is typing.
  if (choice && backend.drawn !== choice) drawBackendForm(choice);
  setHtml($('backend-manual'), Object.entries(data.labels).map(([key, label]) => `<button data-choose="${key}">${escapeHtml(label)}</button>`).join(''));
  showBackendImport(data.import);
}

function backendField(field, ip) {
  const help = field.help ? `<small class="caption">${markdown(field.help)}</small>` : '';
  if (field.type === 'checkbox') return `<label class="switch"><input type="checkbox" name="${field.key}"${field.checked ? ' checked' : ''}> ${escapeHtml(field.label)}${help}</label>`;
  const range = field.type === 'number' ? ` min="${field.min}" max="${field.max}" required` : '';
  return `<label>${escapeHtml(field.label)} <input type="${field.type ?? 'text'}" name="${field.key}" value="${escapeHtml(field.key === 'ip' && ip ? ip : field.value)}"${range} placeholder="${escapeHtml(field.placeholder ?? '')}" autocomplete="${field.type === 'password' ? 'new-password' : 'off'}" autocapitalize="off" spellcheck="false">${help}</label>`;
}

function drawBackendForm(choice, ip = null) {
  const { data } = backend, form = data.forms[choice], switching = data.active && data.active !== choice;
  backend.drawn = choice;
  setText($('backend-access-title'), `Zugangsdaten: ${data.labels[choice]}`);
  show($('backend-switch'), switching ? `Noch nicht gespeichert, aktiv ist weiter **${data.labels[data.active]}**. Mit dem Speichern wechselt Earnie zu **${data.labels[choice]}**.` : null);
  $('backend-captions').innerHTML = form.captions.map((text) => `<p class="caption">${markdown(text)}</p>`).join('');
  $('backend-form').innerHTML = form.fields.map((field) => backendField(field, ip)).join('');
  $('backend-conflicts').innerHTML = choice !== 'loxone' ? '' : data.conflicts.map(({ label, path, text }) =>
    `<p class="notice warning">${markdown(text)}</p><button data-take-over="${escapeHtml(label)}">Zugangsdaten aus ${escapeHtml(path)} übernehmen</button>`).join('');
  $('backend-verify').hidden = choice !== 'loxone' || data.active !== 'loxone';
  $('backend-checks').replaceChildren();
  $('backend-access').open = !data.configured || Boolean(switching) || data.recovery || Boolean(ip);
}

function showBackendImport(section) {
  $('backend-import').hidden = !section;
  if (!section) return;
  $('import-note').hidden = !section.note;
  setText($('import-note'), section.note);
  $('import-loxone').hidden = Boolean(section.note);
  if (section.note) return;
  setHtml($('import-caption'), markdown(section.caption));
  setHtml($('import-hint'), markdown(section.hint));
  setText($('import-power-label'), section.power_label);
  setText($('import-power-help'), section.power_help);
  $('import-area-row').hidden = !section.areas;
  if (!section.areas) return;
  setText($('import-area-label'), section.area_label);
  setText($('import-area-help'), section.area_help);
  setHtml($('import-area'), `<option value="">Netzbereich wählen …</option>${section.areas.map(([key, label]) => `<option value="${escapeHtml(key)}">${escapeHtml(label)}</option>`).join('')}`);
}

async function loadBackend() {
  showBackend(await api('api/backend/page'));
  const message = sessionStorage.getItem(AFTER_RESTART);
  if (message) {
    sessionStorage.removeItem(AFTER_RESTART);
    show($('backend-message'), message);
  }
  if (!backend.data.configured && !backend.data.shadow && !backend.scanned) {
    $('backend-choose').open = true;
    scanBackends(false);
  }
}

// One action at a time, as in the daemon. A saving one ends with the restart of Earnie.
async function backendJob(job) {
  if (backend.busy) return null;
  backend.busy = true;
  const buttons = [...$('backend').querySelectorAll('button')];
  for (const button of buttons) button.disabled = true;
  show($('backend-error'), null);
  show($('backend-message'), null);
  try {
    const data = await api('api/backend/job', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Earnie-Web': '1' }, body: JSON.stringify(job) });
    show($('backend-message'), data.message);
    if (data.restarting) {
      $('backend-message').scrollIntoView({ block: 'center' });
      sessionStorage.setItem(AFTER_RESTART, data.done);
      await waitForRestart();
    }
    return data;
  } catch (error) {
    show($('backend-error'), error.message);
    $('backend-error').scrollIntoView({ block: 'center' });
    return null;
  } finally {
    backend.busy = false;
    if (!state.restarting) for (const button of buttons) button.disabled = false;
  }
}

async function scanBackends(active) {
  backend.scanned = true;
  $('backend-scanning').hidden = false;
  setText($('backend-scanning'), active ? 'Erweiterte Suche inkl. OpenEMS-Portscan, das kann einige Minuten dauern …' : 'Suche nach Loxone / Home Assistant im Netzwerk …');
  const found = await backendJob({ job: 'scan', active });
  $('backend-scanning').hidden = true;
  if (!found) return;
  $('backend-hits').innerHTML = (found.nothing ? `<p class="notice warning">${markdown(found.nothing)}</p>` : '')
    + found.hits.map((hit) => `<p>${markdown(hit.text)} <button data-choose="${hit.backend}" data-ip="${escapeHtml(hit.ip ?? '')}">Dieses Backend verwenden</button></p>`).join('')
    + (found.ha_hint ? `<p class="notice">${markdown(found.ha_hint)}</p><button data-choose="ha">Home Assistant wählen</button>` : '');
  $('backend-lan').hidden = !found.lan_hint;
  setHtml($('backend-lan-hint'), markdown(found.lan_hint));
  $('backend-active').hidden = !found.active_hint;
  setText($('backend-active-hint'), found.active_hint);
}

$('backend').addEventListener('click', (event) => {
  const { choose, ip, takeOver } = event.target.dataset;
  if (choose) {
    backend.chosen = choose;
    $('backend-access').hidden = false;
    drawBackendForm(choose, ip);
    $('backend-access').open = true;
    $('backend-access').scrollIntoView({ block: 'start' });
  }
  if (takeOver) backendJob({ job: 'take_over', label: takeOver });
});
$('backend-form').addEventListener('submit', (event) => {
  event.preventDefault();
  const { data, drawn } = backend;
  if (data.active && data.active !== drawn && !confirm(`Earnie wechselt von ${data.labels[data.active]} zu ${data.labels[drawn]} und startet neu. Fortfahren?`)) return;
  backendJob({ job: `save_${drawn}`, ...Object.fromEntries(new FormData(event.target)) });
});
$('backend-verify').addEventListener('click', async () => {
  $('backend-checks').innerHTML = '<p class="caption">Lese konfigurierte Merker vom Miniserver …</p>';
  const data = await backendJob({ job: 'verify' });
  $('backend-checks').innerHTML = (data?.lines ?? []).map(([kind, text]) => `<p class="notice ${kind}">${markdown(text)}</p>`).join('');
});
$('backend-scan').addEventListener('click', () => scanBackends(false));
$('backend-scan-active').addEventListener('click', () => scanBackends(true));
$('backend-lan-save').addEventListener('click', async () => {
  const saved = await backendJob({ job: 'save_lan', cidr: $('backend-cidr').value });
  if (!saved) return;
  await scanBackends(false);
  show($('backend-message'), saved.message);
});
$('import-start').addEventListener('click', async () => {
  const power = $('import-power');
  if (!power.reportValidity()) return;
  const data = await backendJob({ job: 'import', grid_area: $('import-area').value, heating_power_kw: power.value ? Number(power.value) : null });
  if (!data?.needs_heating_power) return;
  $('import-power-row').hidden = false;
  setText($('import-power-missing'), data.needs_heating_power);
  power.focus();
});

// --- EHAL-Com ----------------------------------------------------------------------------------

const ehal = { data: null, busy: false };

function dataTable({ columns, rows, colors }) {
  const body = rows.map((row, index) => `<tr${colors?.[index] ? ` style="color:${escapeHtml(colors[index])}"` : ''}>${row.map((cell) => `<td>${escapeHtml(cell)}</td>`).join('')}</tr>`).join('');
  return `<div class="scroll" tabindex="0"><table class="data"><thead><tr>${columns.map((name) => `<th>${escapeHtml(name)}</th>`).join('')}</tr></thead><tbody>${body}</tbody></table></div>`;
}
const partsHtml = (parts) => parts.map((part) => (part.table ? dataTable(part.table)
  : `<div class="${part.kind === 'caption' ? 'caption' : `notice ${part.kind}`}">${paragraphs(part.text.split('\n\n'))}</div>`)).join('');
const plainText = (text) => text.replaceAll('**', '').replaceAll('`', '');

function addressForm(form, section) {
  setHtml(form.querySelector('.fields'), `<label>${escapeHtml(section.host_label)} <input type="text" name="host" value="${escapeHtml(section.host)}" autocapitalize="off" spellcheck="false" required></label>
    <label>HTTP-Port <input type="number" name="port" min="1" max="65535" value="${section.port}" required></label>
    <label>Push-Token <input type="text" name="token" placeholder="${escapeHtml(section.token_hint)}" autocomplete="off" autocapitalize="off" spellcheck="false"><small class="caption">${escapeHtml(section.token_help)}</small></label>`);
}
const address = (form) => !form.elements.host ? {} : ({ host: form.elements.host.value, port: form.elements.port.valueAsNumber, token: form.elements.token.value });

function testRow(row) {
  let input = `<span class="caption">${escapeHtml(row.note ?? '')}</span>`;
  if (row.options) input = `<select name="value">${row.options.map(([value, label], index) => `<option value="${index}">${escapeHtml(label)}</option>`).join('')}</select>`;
  else if (!row.note) input = `<input type="number" name="value" min="${row.min}" max="${row.max}" step="any" value="${row.value}" required>`;
  return `<tr data-field="${escapeHtml(row.field)}"><td><input type="checkbox" name="send" aria-label="${escapeHtml(row.field)} senden"></td>
    <td><code>${escapeHtml(row.field)}</code>${row.unit_note ? `<div class="caption">${escapeHtml(row.unit_note)}</div>` : ''}</td>
    <td class="caption">${escapeHtml(row.mapping)}${row.force ? ' · Freigabe nötig' : ''}</td><td>${input}</td></tr>`;
}

// What can be ticked and sent now; a row that is locked again is no longer ticked.
function markTest() {
  const { test } = ehal.data, off = Boolean(test.silent) || ehal.busy, force = $('ehal-test-force').checked;
  $('ehal-test-force').disabled = off;
  $('ehal-test-wait').disabled = off;
  let chosen = 0;
  for (const line of $('ehal-test-rows').children) {
    const row = test.rows.find((one) => one.field === line.dataset.field), locked = Boolean(row.note) || (row.force && !force);
    const send = line.querySelector('[name=send]'), value = line.querySelector('[name=value]');
    if (locked) send.checked = false;
    send.disabled = off || locked;
    if (value) value.disabled = off || !send.checked;
    chosen += send.checked;
  }
  for (const button of $('ehal-test-actions').children) button.disabled = off || (button.value !== 'restore' && !chosen);
}

function showTest(test) {
  $('ehal-test').hidden = !test;
  if (!test) return;
  setHtml($('ehal-test-hints'), `<p class="caption">${markdown(test.intro)}</p>${[['info', test.housesim], ['warning', test.silent], ['error', test.error], ['caption', test.empty], ['warning', test.limit_warning]]
    .filter(([, text]) => text).map(([kind, text]) => `<p class="${kind === 'caption' ? 'caption' : `notice ${kind}`}">${markdown(text)}</p>`).join('')}`);
  $('ehal-test-form').hidden = !test.rows.length;
  setHtml($('ehal-test-force-label'), markdown(test.force_label));
  setHtml($('ehal-test-force-help'), markdown(test.force_help));
  setHtml($('ehal-test-rows'), test.rows.map(testRow).join(''));
  setHtml($('ehal-test-actions'), Object.entries(test.actions).map(([action, label]) => `<button value="${action}">${escapeHtml(label)}</button>`).join(''));
  setText($('ehal-test-restore-help'), `${test.actions.restore}: ${test.restore_help}`);
  const wait = $('ehal-test-wait');
  wait.max = test.wait_max;
  if (!wait.value && document.activeElement !== wait) wait.value = test.wait;
  markTest();
}

function safeField(signal) {
  const value = signal.value ?? '';
  const input = signal.choices
    ? `<select name="${escapeHtml(signal.id)}"><option value="">kein Wert</option>${signal.choices.map(([key, label]) => `<option value="${key}"${key === signal.value ? ' selected' : ''}>${escapeHtml(label)}</option>`).join('')}</select>`
    : `<input type="number" name="${escapeHtml(signal.id)}" step="any"${signal.min === null ? '' : ` min="${signal.min}"`} value="${value}" placeholder="kein Wert">`;
  return `<label>${escapeHtml(signal.label)} ${input}</label>`;
}

function showCarrier(data) {
  $('ehal-carrier').hidden = !data;
  if (!data) return;
  setHtml($('carrier-caption'), markdown(data.caption));
  show($('carrier-error'), data.error);
  setText($('carrier-safe-caption'), data.fail_safe_caption);
  setText($('carrier-note'), [data.note, data.readonly].filter(Boolean).join(' '));
  $('carrier-safe').hidden = !data.signals.length;
  setHtml($('carrier-safe-fields'), data.signals.map(safeField).join(''));
  for (const field of $('carrier-safe').elements) field.disabled = Boolean(data.readonly);
  addressForm($('carrier-form'), data);
}

function showSwitches() {
  const data = ehal.data.signals;
  const [device, order] = [$('signals-device').value, $('signals-order').value];
  const byId = new Map(data.optional.map((signal) => [signal.id, signal]));
  const shown = data.orders[order].map((id) => byId.get(id)).filter((signal) => !device || signal.device === device);
  setHtml($('signals-switches'), shown.map((signal) => `<label class="switch"><input type="checkbox" value="${escapeHtml(signal.id)}"> ${escapeHtml(signal.label)}</label>`).join(''));
  // Always the stored state, also after a refused switch.
  [...$('signals-switches').querySelectorAll('input')].forEach((box, index) => Object.assign(box, { checked: shown[index].on, disabled: Boolean(data.readonly) }));
}

function choices(select, options) {
  const chosen = select.value;
  setHtml(select, options.map(([value, label]) => `<option value="${escapeHtml(value)}">${escapeHtml(label)}</option>`).join(''));
  select.value = options.some(([value]) => value === chosen) ? chosen : options[0][0];
}

function showSignals(data) {
  show($('signals-error'), data.error);
  $('signals-body').hidden = Boolean(data.error);
  if (data.error) return;
  setText($('signals-caption'), data.caption);
  show($('signals-empty'), data.empty);
  setHtml($('signals-table'), data.empty ? '' : dataTable(data.table));
  $('signals-optional').hidden = !data.optional.length;
  setText($('signals-optional-title'), data.optional_title);
  setText($('signals-optional-caption'), data.optional_caption);
  show($('signals-readonly'), data.readonly);
  setText($('signals-device-label'), data.device_label);
  choices($('signals-device'), [['', data.all_devices], ...data.devices.map((device) => [device, device])]);
  setText($('signals-order-label'), data.order_label);
  choices($('signals-order'), Object.keys(data.orders).map((order) => [order, order]));
  showSwitches();
  setHtml($('export-caption'), markdown(data.export.caption));
  setHtml($('export-note'), data.export.note ? partsHtml([data.export.note]) : '');
  setText($('export-download'), data.export.label);
  setHtml($('export-modes'), !data.export.modes ? '' : `<legend>Umfang</legend>${Object.entries(data.export.modes).map(([mode, label], index) => `<label class="switch"><input type="radio" name="mode" value="${mode}"${index ? '' : ' checked'}> ${escapeHtml(label)}</label>`).join('')}`);
  if (data.export.address) addressForm($('export-form'), data.export.address);
  else setHtml($('export-form').querySelector('.fields'), '');
}

function showEhal(data) {
  ehal.data = data;
  setText($('ehal-title'), data.title);
  setHtml($('ehal-help'), paragraphs(data.help.split('\n\n')));
  setHtml($('ehal-path'), markdown(data.path));
  setHtml($('ehal-notices'), partsHtml(data.notices));
  setText($('ehal-callback'), data.callback);
  setHtml($('ehal-status'), partsHtml(data.status));
  setHtml($('ehal-reads-caption'), markdown(data.reads_caption));
  setHtml($('ehal-writes'), partsHtml(data.writes));
  $('ehal-would').hidden = !data.would_write;
  setText($('ehal-would-title'), data.would_write?.title);
  setHtml($('ehal-would-rows'), data.would_write ? partsHtml([data.would_write.part]) : '');
  showTest(data.test);
  $('ehal-snapshot').hidden = !data.snapshot;
  setText($('ehal-snapshot-title'), data.snapshot_title);
  setText($('ehal-snapshot-text'), data.snapshot);
  showCarrier(data.carrier);
  showSignals(data.signals);
}

const loadEhal = async () => showEhal(await api('api/ehal/page'));
async function loadEhalLive() {
  const { parts } = await api('api/ehal/live');
  $('ehal-reading').hidden = true;
  setHtml($('ehal-reads'), partsHtml(parts));
}

async function ehalAction(action) {
  show($('ehal-error'), null);
  show($('ehal-message'), null);
  try {
    await action();
  } catch (error) {
    show($('ehal-error'), error.message);
    $('ehal-error').scrollIntoView({ block: 'center' });
  }
}

async function saveEhal(change) {
  await ehalAction(async () => {
    try {
      const data = await post(change);
      showEhal(data);
      show($('ehal-message'), data.message);
    } catch (error) {
      await loadEhal().catch(() => {});
      throw error;
    }
  });
}

function chosenProbes() {
  const values = {};
  for (const line of $('ehal-test-rows').children) {
    if (!line.querySelector('[name=send]').checked) continue;
    const row = ehal.data.test.rows.find((one) => one.field === line.dataset.field), input = line.querySelector('[name=value]');
    values[row.field] = row.options ? row.options[input.value][0] : input.valueAsNumber;
  }
  return values;
}

function confirmProbes(action, values) {
  const { test } = ehal.data, list = (fields) => fields.map((field) => `${field}=${values[field]}`).join(', ');
  if (action === 'restore') return confirm(plainText(test.restore_confirm));
  const forced = Object.keys(values).filter((field) => test.rows.find((row) => row.field === field).force);
  if (forced.length && !confirm(plainText(test.force_warning.replace('{fields}', list(forced))))) return false;
  return confirm(`${test.actions[action]}: ${list(Object.keys(values))} — schreibt live auf das Smarthome-Backend.`);
}

$('ehal-test-form').addEventListener('change', markTest);
$('ehal-test-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const action = event.submitter?.value;
  if (!action || ehal.busy) return;
  const values = action === 'restore' ? {} : chosenProbes();
  if (!confirmProbes(action, values)) return;
  const job = { job: 'write_test', action, values, force: $('ehal-test-force').checked, wait: $('ehal-test-wait').valueAsNumber };
  const result = $('ehal-test-result');
  ehal.busy = true;
  markTest();
  result.innerHTML = '<p class="caption">Schreibe …</p>';
  try {
    const { notices } = await api('api/backend/job', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Earnie-Web': '1' }, body: JSON.stringify(job) });
    result.innerHTML = partsHtml(notices);
  } catch (error) {
    result.innerHTML = partsHtml([{ kind: 'error', text: error.message }]);
  } finally {
    ehal.busy = false;
    markTest();
  }
  run(loadEhal);
});
$('ehal-refresh').addEventListener('click', () => run(loadEhalLive));
for (const id of ['signals-device', 'signals-order']) $(id).addEventListener('change', showSwitches);
$('signals-switches').addEventListener('change', (e) => saveEhal({ kind: 'signal', signal: e.target.value, on: e.target.checked }));
$('carrier-safe').addEventListener('submit', (event) => {
  event.preventDefault();
  const fields = [...$('carrier-safe-fields').querySelectorAll('input, select')];
  saveEhal({ kind: 'ha_fail_safe', values: Object.fromEntries(fields.map((field) => [field.name, field.value === '' ? null : Number(field.value)])) });
});
for (const [id, path] of [['carrier-form', 'api/ehal/carrier'], ['export-form', 'api/ehal/export']]) {
  $(id).addEventListener('submit', (event) => {
    event.preventDefault();
    const body = { ...address(event.target), mode: event.target.elements.mode?.value };
    ehalAction(() => download(path, upload(JSON.stringify(body))));
  });
}

// --- backup, support package, contact ---------------------------------------------------------

const support = { name: null, timer: null };

function showUpload(data) {
  const { form } = data, sent = data.sent.includes(support.name);
  $('support-send').hidden = !form || !(support.name || data.name);
  $('support-send-form').hidden = data.running || !support.name || sent;
  $('support-send-progress').hidden = !data.running;
  $('support-send-bar').value = data.percent;
  setText($('support-send-text'), data.progress);
  setHtml($('support-send-status'), data.notices.map(({ kind, text }) => `<p class="notice ${kind}">${escapeHtml(data.name)}: ${markdown(text)}</p>`).join(''));
  $('support-last').className = data.last?.kind === 'warning' ? 'notice warning' : 'caption';
  $('support-last').hidden = !data.last;
  setHtml($('support-last'), data.last ? markdown(data.last.text) : '');
  if (form) {
    setText($('support-send-title'), form.title);
    setText($('support-send-intro'), form.intro);
    setText($('support-code-label'), form.code_label);
    $('support-code').placeholder = form.code_placeholder;
    setText($('support-consent-text'), form.consent);
    setText($('support-send-button'), form.send);
  }
  clearTimeout(support.timer);
  if (data.running) support.timer = setTimeout(loadUpload, 1000);
}

async function loadUpload() {
  try {
    showUpload(await api('api/support/upload'));
  } catch {
    support.timer = setTimeout(loadUpload, 5000);
  }
}

async function loadBackup() {
  const data = await api('api/backup/page');
  setHtml($('pack-caption'), markdown(data.pack));
  setHtml($('support-config-caption'), markdown(data.config_only));
  setHtml($('support-full-caption'), markdown(data.full));
  showUpload(data.upload);
  setText($('support-history-label'), data.history.label);
  setText($('support-history-help'), data.history.help);
  setHtml($('contact-caption'), markdown(data.contact));
  setHtml($('contact-private'), markdown(data.private));
  setHtml($('contact-type'), data.kinds.map((kind) => `<option>${escapeHtml(kind)}</option>`).join(''));
  setText($('sponsor-label'), data.sponsor.label);
  $('sponsor-off').checked = data.sponsor.on;
}

// One action at a time; its button waits, its failure is shown at the top.
async function backupAction(button, action) {
  button.disabled = true;
  show($('backup-error'), null);
  show($('backup-message'), null);
  try {
    await action();
  } catch (error) {
    show($('backup-error'), error.message);
    $('backup-error').scrollIntoView({ block: 'center' });
  } finally {
    if (!state.restarting) button.disabled = false;
  }
}

async function download(path, options) {
  let response;
  try { response = await fetch(path, options); } catch { throw new Error('Keine Verbindung zu Earnie.'); }
  if (!response.ok) throw new Error((await response.json()).error);
  const link = document.createElement('a');
  link.href = URL.createObjectURL(await response.blob());
  link.download = /filename="(.+?)"/.exec(response.headers.get('Content-Disposition'))[1];
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 60000);
}

const upload = (body) => ({ method: 'POST', headers: { 'Content-Type': 'application/octet-stream', 'X-Earnie-Web': '1' }, body });
function supportRequest() {
  const files = [...$('support-files').files];
  if (files.reduce((sum, file) => sum + file.size, 0) > 24 * 1024 * 1024) throw new Error('Die Anhänge sind zusammen größer als 24 MB.');
  const head = { title: $('support-title').value, symptom: $('support-symptom').value, full_history: $('support-history').checked, files: files.map((file) => [file.name, file.size]) };
  return upload(new Blob([JSON.stringify(head), '\n', ...files]));
}

// The config pack is on two pages: „Sichern“ and the page for a configuration that does not load.
function packControls(prefix, action, message) {
  $(`${prefix}pack-download`).addEventListener('click', (e) => action(e.target, () => download('api/backup/config.zip')));
  $(`${prefix}pack-file`).addEventListener('change', (e) => { $(`${prefix}pack-import`).disabled = !e.target.files.length; });
  $(`${prefix}pack-import`).addEventListener('click', (e) => action(e.target, async () => {
    const [file] = $(`${prefix}pack-file`).files;
    if (file.size > 25 * 1024 * 1024) throw new Error('Die Datei ist größer als 25 MB.');
    if (!confirm('Die Konfiguration aus der Datei ersetzt die jetzige, danach startet Earnie neu. Fortfahren?')) return;
    const data = await api('api/backup/import', upload(file));
    show($(message), data.message);
    $(message).scrollIntoView({ block: 'center' });
    await waitForRestart();
  }));
}
packControls('', backupAction, 'backup-message');
$('support-config').addEventListener('click', (e) => backupAction(e.target, () => download('api/support/config', supportRequest())));
$('support-full').addEventListener('click', (e) => backupAction(e.target, async () => {
  $('support-done').hidden = true;
  $('support-send-form').hidden = true;
  $('support-consent').checked = false;
  support.name = null;
  const data = await api('api/support/full', supportRequest());
  $('support-done').innerHTML = `${markdown(data.message)}${data.note ? `<br>${markdown(data.note)}` : ''}<br><a download href="api/support/package?name=${encodeURIComponent(data.name)}">Support-Paket herunterladen</a> (${(data.size / 1048576).toLocaleString('de-DE', { maximumFractionDigits: 1 })} MB)`;
  $('support-done').hidden = false;
  support.name = data.name;
  await loadUpload();
}));
$('support-send-form').addEventListener('submit', (event) => {
  event.preventDefault();
  backupAction($('support-send-button'), async () => {
    showUpload(await post({ kind: 'support_send', name: support.name, code: $('support-code').value, consent: $('support-consent').checked }));
  });
});
const contact = () => post({ kind: 'contact', type: $('contact-type').value, topic: $('contact-topic').value, text: $('contact-text').value });
$('contact-issue').addEventListener('click', (e) => {
  const tab = window.open('about:blank'); // opened by the click itself, else the browser blocks it
  backupAction(e.target, async () => {
    try {
      const { issue } = await contact();
      if (!tab) throw new Error('Der Browser hat das neue Fenster blockiert.');
      tab.opener = null;
      tab.location.href = issue;
    } catch (error) { tab?.close(); throw error; }
  });
});
$('contact-mail').addEventListener('click', (e) => backupAction(e.target, async () => { location.href = (await contact()).mail; }));
$('sponsor-off').addEventListener('change', (e) => backupAction(e.target, async () => {
  await post({ kind: 'sponsor_opt_out', on: e.target.checked });
  state.meta = await api('api/meta');
  showFrame();
  markPage();
}));

// --- configuration migration -------------------------------------------------------------------

const migration = { data: null };

function migrationField(question, index) {
  const label = escapeHtml(question.label);
  const name = `name="q${index}"`;
  if (question.kind === 'bool') return `<label class="switch"><input type="checkbox" ${name}> ${label}</label>`;
  if (question.kind === 'choice') {
    const empty = question.required ? '<option value="" selected disabled>Bitte wählen</option>' : '';
    return `<label>${label}<select ${name}>${empty}${question.choices.map((choice) => `<option>${escapeHtml(choice)}</option>`).join('')}</select></label>`;
  }
  if (question.kind === 'str') return `<label>${label}<input type="text" ${name}></label>`;
  if (question.kind !== 'number') return `<p class="notice error">Unbekannter Fragetyp „${escapeHtml(question.kind)}“: ${label}</p>`;
  const suggestion = question.suggestion === null ? '' : ` <button type="button" data-suggest="${index}">Vorschlag übernehmen</button>`;
  return `<div><label>${label}<input type="number" min="0" step="any" placeholder="${escapeHtml(question.placeholder)}" ${name}></label>${suggestion}</div>`;
}

const section = (title, html) => (html ? `<section class="card"><h3>${title}</h3>${html}</section>` : '');
const bullets = (lines) => (lines.length ? `<ul>${lines.map((line) => `<li>${markdown(line)}</li>`).join('')}</ul>` : '');

function showLogTail(prefix, log) {
  show($(`${prefix}-log-note`), log.note);
  $(`${prefix}-log`).hidden = !log.text;
  setText($(`${prefix}-log`), log.text);
}

function showMigration(data) {
  migration.data = data;
  setText($('migration-title'), data.title);
  show($('migration-restored'), data.restored);
  // Redrawn only when the plan changed: a redraw would take away the answers.
  setHtml($('migration-plan'), `<p class="notice warning">${markdown(data.hint)}</p>`
    + data.captions.map((line) => `<p class="caption">${markdown(line)}</p>`).join('')
    + data.blockers.map((text) => `<p class="notice error">${markdown(text)}</p>`).join('')
    + section('Schritte', bullets(data.steps))
    + section('Änderungen (Vorschau)', data.diffs.map((diff) => `<details><summary>${escapeHtml(diff.name)}</summary><pre class="scroll">${escapeHtml(diff.text)}</pre></details>`).join(''))
    + section('Fragen', data.questions.length ? `<div class="fields">${data.questions.map(migrationField).join('')}</div>` : '')
    + section('Manuelle Schritte außerhalb von Earnie', bullets(data.todos)));
  $('migration-run').disabled = !data.can_run;
  show($('migration-blocked'), data.blocked);
  setText($('migration-command'), data.command);
  setText($('migration-summary'), data.summary);
  showLogTail('migration', data.log);
}

const loadMigration = async () => showMigration(await api('api/migration/page'));

function migrationAnswers() {
  const fields = $('migration-form').elements;
  return Object.fromEntries(migration.data.questions.map((question, index) => {
    const field = fields[`q${index}`];
    if (question.kind === 'bool') return [question.id, field.checked];
    if (question.kind === 'number' && !field.validity.valid) throw new Error(`Ungültige Zahl: ${question.label}`);
    if (question.kind === 'number') return [question.id, field.value === '' ? null : field.valueAsNumber];
    return [question.id, question.kind === 'choice' ? field.value || null : field.value];
  }));
}

async function showMigrationReport(report) {
  $('migration-form').hidden = true;
  $('migration-restored').hidden = true;
  $('migration-report').hidden = false;
  $('migration-done').innerHTML = `<p class="notice success">${markdown(report.done)}</p>`
    + `<p><strong>Backup:</strong> <code>${escapeHtml(report.backup)}</code></p>`
    + section('Durchgeführte Schritte', bullets(report.steps))
    + (report.written ? `<p class="caption">${markdown(report.written)}</p>` : '')
    + section('Manuelle Schritte außerhalb von Earnie', report.todos.map((todo) => `<label class="switch"><input type="checkbox"> ${escapeHtml(todo)}</label>`).join(''));
  if (report.restart_error) {
    show($('migration-error'), report.restart_error);
    $('migration-continue').hidden = true;
    return;
  }
  show($('migration-state'), 'Earnie startet neu …');
  await waitForRestart((meta) => {
    show($('migration-state'), meta.pages.includes('cockpit')
      ? 'Earnie ist wieder da, der Optimierer-Dienst läuft.'
      : 'Earnie ist wieder da, kann mit der Konfiguration aber noch nicht arbeiten. „Weiter zur App“ zeigt den Grund.');
    $('migration-continue').disabled = false;
  });
}

$('migration-plan').addEventListener('click', (e) => {
  const index = e.target.dataset.suggest;
  if (index !== undefined) $('migration-form').elements[`q${index}`].value = migration.data.questions[index].suggestion;
});
$('migration-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  show($('migration-error'), null);
  $('migration-run').disabled = true;
  let report;
  try {
    report = await api('api/migration/run', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Earnie-Web': '1' },
      body: JSON.stringify({ plan: migration.data.plan, answers: migrationAnswers() }),
    });
  } catch (error) {
    $('migration-run').disabled = false;
    show($('migration-error'), error.message === 'offline' ? 'Keine Antwort von Earnie. Bitte die Seite neu laden: Steht hier dann noch die Migration, wurde sie nicht ausgeführt.' : error.message);
    return;
  }
  await showMigrationReport(report);
});
$('migration-continue').addEventListener('click', () => location.reload());

// --- configuration that does not load -----------------------------------------------------------

async function loadFault() {
  const data = await api('api/config_error/page');
  show($('fault-restored'), data.restored);
  setText($('fault-text'), data.error);
  setText($('fault-hint'), data.hint);
  setText($('fault-pack-caption'), data.pack);
  showLogTail('fault', data.log);
}

async function faultAction(button, action) {
  show($('fault-error'), null);
  button.disabled = true;
  try {
    await action();
  } catch (error) {
    show($('fault-error'), error.message);
  } finally {
    button.disabled = Boolean(state.restarting);
  }
}
packControls('fault-', faultAction, 'fault-message');
$('fault-restart').addEventListener('click', (e) => faultAction(e.target, async () => {
  show($('fault-message'), (await api('api/restart', upload(''))).message);
  await waitForRestart();
}));

// --- pages and refresh -----------------------------------------------------------------------

async function run(load, ...args) {
  if (state.busy.has(load) && !args.length) return; // the last refresh is still running
  state.busy.add(load);
  const { page } = state;
  try {
    await load(...args);
    state.failed.delete(load);
  } catch (error) {
    if (error.message !== 'offline' && page === state.page) state.failed.set(load, error.message);
  } finally {
    state.busy.delete(load);
  }
  show($('page-error'), [...new Set(state.failed.values())].join('\n\n'));
}

async function loadNotices() {
  const list = await api('api/notices');
  $('shell-notices').innerHTML = list.map((n) => `<p class="notice ${escapeHtml(n.kind)}">${markdown(n.text)}</p>`).join('');
  if (!state.meta.incomplete) return;
  const meta = await api('api/meta'); // a step of the first setup may have opened more pages
  const changed = String(meta.pages) !== String(state.meta.pages);
  state.meta = meta;
  if (changed) { showFrame(); markPage(); }
}

const TITLES = { cockpit: '🏡 Cockpit', monitor: '🔋 Monitor', devices: '🔌 Manuelle Geräte', setup: '🧭 Einrichtung', house_config: '🏠 Hauskonfigurator', analysis: '📈 Analyse Verbrauch & Kosten', scenario_editor: '🧪 Szenarienkonfigurator', tariffs: '💶 Tarife', service: '🛠️ Optimierer-Dienst', backend: '📡 Smarthome-Backend', ehal: '🔗 EHAL-Com', backup: '💾 Sichern', migration: 'Konfigurations-Migration', config_error: 'Konfigurationsfehler' };
function showFrame() {
  const { pages, attribution, links, sponsor } = state.meta;
  $('pages').innerHTML = pages.map((page) => `<a href="#${page}">${TITLES[page]}</a>`).join('');
  $('footer').innerHTML = (attribution ? `<p class="${attribution.unofficial ? 'notice warning' : attribution.bound ? 'bound' : 'unbound'}">${markdown(attribution.text)}</p>` : '')
    + (sponsor ? `<p><a class="sponsor" href="${escapeHtml(sponsor.url)}" title="${escapeHtml(sponsor.help)}" target="_blank" rel="noopener">${escapeHtml(sponsor.label)}</a></p>` : '')
    + `<p>${Object.entries(links).map(([label, url]) => markdown(`[${label}](${url})`)).join(' · ')}</p>`;
}

function openMenu(open) { $('menu').setAttribute('aria-expanded', open); }
$('menu').addEventListener('click', () => openMenu($('menu').getAttribute('aria-expanded') !== 'true'));
$('pages').addEventListener('click', () => openMenu(false));

const PAGES = {
  cockpit: { status: [loadCockpitLive], charts: [loadCockpitPage, loadCockpitSavings, loadNotices] },
  devices: { status: [], charts: [loadDevices, loadNotices] },
  setup: { status: [], charts: [() => openEditor('setup'), loadNotices] },
  house_config: { status: [], charts: [() => openEditor('house_config'), loadNotices] },
  analysis: { status: [], charts: [() => openEditor('analysis'), loadNotices] },
  scenario_editor: { status: [], charts: [() => openEditor('scenario_editor'), loadNotices] },
  tariffs: { status: [], charts: [() => openEditor('tariffs'), loadNotices] },
  service: { status: [loadServiceLog], charts: [loadService, loadNotices] },
  backend: { status: [], charts: [loadBackend, loadNotices] },
  ehal: { status: [loadEhalLive], charts: [loadEhal, loadNotices] },
  backup: { status: [], charts: [loadBackup, loadNotices] },
  migration: { status: [], charts: [loadMigration] },
  config_error: { status: [], charts: [loadFault] },
  monitor: { status: [loadMonitorLive], charts: [loadMonitorCharts, loadNotices] },
};
const refresh = (kind) => PAGES[state.page][kind].forEach((load) => run(load));

function schedule() {
  state.timers.forEach(clearInterval);
  state.timers = document.hidden || state.restarting ? [] : [
    setInterval(() => refresh('status'), state.meta.status_sec * 1000),
    setInterval(() => refresh('charts'), state.meta.charts_sec * 1000),
  ];
}

function markPage() {
  openMenu(false);
  setText($('menu'), `☰ ${TITLES[state.page]}`);
  for (const link of document.querySelectorAll('nav a')) {
    if (link.hash === `#${state.page}`) link.setAttribute('aria-current', 'page'); else link.removeAttribute('aria-current');
  }
}

async function openPage() {
  const wanted = location.hash.slice(1);
  state.page = state.meta.pages.includes(wanted) ? wanted : state.meta.start_page;
  for (const page of Object.keys(PAGES)) $(page).hidden = page !== state.page;
  show($('credit'), state.meta.credits?.[state.page]);
  state.failed.clear();
  show($('page-error'), null);
  editor.page = null;
  markPage();
  // The live line of an EV needs its card.
  await run(PAGES[state.page].charts[0]);
  refresh('status');
  PAGES[state.page].charts.slice(1).forEach((load) => run(load));
  schedule();
}

$('reset-inputs').addEventListener('click', () => save({ kind: 'reset_file' }));
$('absent').addEventListener('change', (e) => save({ kind: 'absence', on: e.target.checked, until: $('absent-until').value }));
$('absent-until').addEventListener('change', (e) => { if ($('absent').checked && e.target.value) save({ kind: 'absence', on: true, until: e.target.value }); });
$('axis-box').addEventListener('toggle', () => { if ($('axis-box').open) run(async () => draw($('axis'), state.axis)); });
$('savings-box').addEventListener('toggle', () => run(loadCockpitSavings));
$('window-nav').addEventListener('click', (e) => {
  const go = e.target.dataset.go;
  if (go === 'today') state.window = { cycle: 0, segment: 0 };
  if (go) run(loadMonitorCharts, go === 'today' ? { segment: 0 } : { go });
});
$('nav-date').addEventListener('change', (e) => { if (e.target.value) run(loadMonitorCharts, { date: e.target.value }); });
window.addEventListener('hashchange', openPage);
// A hidden window asks for nothing; it catches up when it is shown again.
document.addEventListener('visibilitychange', () => { if (!state.meta || state.restarting) return; schedule(); if (!document.hidden) { refresh('charts'); refresh('status'); } });

(async function start() {
  try {
    state.meta = await api('api/meta');
  } catch {
    setTimeout(start, 5000);
    return;
  }
  showFrame();
  await openPage();
})();
