'use strict';
// Editor pages: draws the tree of ui/web/editor/runtime.py and sends back what was changed.
// Uses the helpers of app.js ($, api, draw, markdown, escapeHtml, show, upload).

const EDITOR_PAGES = ['setup', 'house_config'];
const editor = {
  page: null, // shown and up to date; app.js clears it when the page is left
  window: Array.from(crypto.getRandomValues(new Uint32Array(4)), (n) => n.toString(36).padStart(7, '0')).join(''),
  pending: {}, // widget id -> value not yet sent
  pendingPage: null, // the page these widgets are on
  running: false,
};
const ICONS = { ':material/help_outline:': '❔', ':material/menu_book:': '📖' };
const CONTAINERS = new Set(['box', 'columns', 'column', 'expander', 'popover']);

for (const page of EDITOR_PAGES) {
  $('footer').insertAdjacentHTML('beforebegin', `<main id="${page}" class="editor" hidden>
    <p class="notice error" data-part="error" role="alert" hidden></p>
    <p class="busy" data-part="busy" role="status" hidden></p>
    <div class="tree" data-part="tree"></div></main>`);
}
const editorPart = (part, page = editor.page) => $(page).querySelector(`:scope > [data-part=${part}]`);

// --- requests --------------------------------------------------------------------------------

function changed(id, value) {
  for (const text of $(editor.page).querySelectorAll('.wrong')) text.hidden = true;
  if (editor.pendingPage !== editor.page) editor.pending = {};
  editor.pendingPage = editor.page;
  editor.pending[id] = value;
  editorRun();
}

async function editorRun() {
  if (editor.running || !editor.page) return;
  editor.running = true;
  // Input made just before the page was left is still saved.
  const page = Object.keys(editor.pending).length ? editor.pendingPage : editor.page;
  const waits = setTimeout(() => show(editorPart('busy', page), 'Wird berechnet …'), 400);
  let sent = {};
  try {
    do {
      sent = editor.pending;
      editor.pending = {};
      const answer = await api('api/editor/run', upload(JSON.stringify({ page, window: editor.window, changes: sent })));
      sent = {};
      show(editorPart('error', page), answer.lost ? 'Die Sitzung war abgelaufen. Die letzte Eingabe wurde nicht übernommen, bitte wiederholen.' : null);
      patch(editorPart('tree', page), answer.tree);
    } while (Object.keys(editor.pending).length && editor.pendingPage === page);
    if (state.meta.incomplete) run(loadNotices); // the last step may be done
  } catch (error) {
    // Without a connection the values stay for the next try; a button is not pressed twice.
    if (error.message === 'offline') {
      editor.pending = { ...Object.fromEntries(Object.entries(sent).filter(([id]) => !id.includes(':button:'))), ...editor.pending };
    }
    const text = error.message === 'offline' ? 'Keine Verbindung zu Earnie. Die Eingabe wird mit der nächsten Änderung noch einmal gesendet.' : error.message;
    if (editor.page !== page) editor.pending = {}; // nobody sees that page any more
    show(editorPart('error', page), text);
    editorPart('error', page).scrollIntoView({ block: 'center' });
  } finally {
    clearTimeout(waits);
    show(editorPart('busy', page), null);
    editor.running = false;
  }
  if (editor.page && editor.page !== page) editorRun(); // another page was opened meanwhile
}

async function openEditor(page) {
  if (editor.page === page) return; // the periodic refresh of the other pages
  editor.page = page;
  if (!editorPart('tree').childElementCount) show(editorPart('busy'), 'Seite wird vorbereitet, beim ersten Mal bis zu 30 Sekunden …');
  await editorRun();
}

async function sendFile(node, file) {
  if (!file) { changed(node.id, null); return; }
  show(editorPart('busy'), 'Datei wird übertragen …');
  try {
    const head = JSON.stringify({ window: editor.window, name: file.name });
    changed(node.id, (await api('api/editor/file', upload(new Blob([head, '\n', file])))).file);
  } catch (error) {
    show(editorPart('busy'), null);
    show(editorPart('error'), error.message === 'offline' ? 'Keine Verbindung zu Earnie.' : error.message);
  }
}

// --- drawing ---------------------------------------------------------------------------------

const attributes = (node) => JSON.stringify(node, (name, value) => (name === 'c' ? undefined : value));

/** Bring the children of `parent` in line with `nodes`; what did not change stays as it is. */
function patch(parent, nodes) {
  const old = [...parent.children].filter((child) => child.node);
  const byId = new Map(old.filter((child) => child.node.id).map((child) => [child.node.id, child]));
  const unnamed = old.filter((child) => !child.node.id);
  const wanted = nodes.map((node) => {
    let element = node.id ? byId.get(node.id) : null;
    if (!node.id) {
      const at = unnamed.findIndex((child) => child.node.t === node.t);
      if (at >= 0) [element] = unnamed.splice(at, 1);
    }
    return update(element ?? create(node), node);
  });
  const keep = new Set(wanted);
  for (const child of old) if (!keep.has(child)) { child.leave?.(); child.remove(); }
  wanted.forEach((element, index) => {
    if (parent.children[index] !== element) parent.insertBefore(element, parent.children[index] ?? null);
  });
}

function create(node) {
  if (node.t === 'expander' || node.t === 'popover') {
    const element = document.createElement('details');
    element.className = node.t;
    element.innerHTML = '<summary></summary><div class="inner"></div>';
    element.open = Boolean(node.open);
    element.addEventListener('toggle', () => {
      if (element.node.live && element.open !== element.node.open) changed(element.node.id, element.open);
      if (element.open) for (const chart of element.querySelectorAll('.js-plotly-plot')) window.Plotly.Plots.resize(chart);
    });
    return element;
  }
  const element = document.createElement('div');
  element.className = `e-${node.t}`;
  return element;
}

function update(element, node) {
  const before = element.node;
  element.node = node;
  if (CONTAINERS.has(node.t)) {
    if (!before || attributes(before) !== attributes(node)) drawContainer(element, node, before);
    patch(element.querySelector(':scope > .inner') ?? element, node.c);
    return element;
  }
  const same = before && attributes({ ...before, value: null }) === attributes({ ...node, value: null });
  if (!same) {
    const focused = element.contains(document.activeElement) ? document.activeElement.dataset.control : null;
    DRAW[node.t](element, node);
    if (focused) element.querySelector(`[data-control="${CSS.escape(focused)}"]`)?.focus();
  }
  // A value typed while the answer was on its way wins; it is sent next.
  if (SET[node.t] && !(node.id in editor.pending)) SET[node.t](element, node.value);
  return element;
}

function drawContainer(element, node, before) {
  if (node.t === 'expander' || node.t === 'popover') {
    element.querySelector('summary').innerHTML = `${ICONS[node.icon] ?? ''} ${markdown(node.label)}`;
    if (node.help) element.querySelector('summary').title = node.help;
    if (before && node.live && element.open !== node.open) element.open = node.open;
  } else if (node.t === 'column') {
    element.style.flex = `${node.weight} 1 0`;
  } else {
    element.classList.toggle('row', Boolean(node.horizontal));
    element.classList.toggle('card', Boolean(node.border));
    element.style.alignItems = { top: 'flex-start', center: 'center', bottom: 'flex-end' }[node.align] ?? '';
    element.style.justifyContent = { center: 'center', right: 'flex-end', distribute: 'space-between' }[node.justify] ?? '';
  }
}

function markdownTable(lines) {
  const cells = (line, tag) => `<tr>${line.replace(/^\||\|\s*$/g, '').split('|').map((cell) => `<${tag}>${markdown(cell.trim())}</${tag}>`).join('')}</tr>`;
  return `<table><thead>${cells(lines[0], 'th')}</thead><tbody>${lines.slice(2).map((line) => cells(line, 'td')).join('')}</tbody></table>`;
}

/** List items; what is indented below an item is a list inside it. */
function markdownList(lines) {
  const items = [];
  for (const line of lines) {
    if (/^[-*] /.test(line)) items.push({ text: line.slice(2), inner: [] });
    else if (/^\s+[-*] /.test(line) && items.length) items[items.length - 1].inner.push(line.trim());
    else items[items.length - 1].text += `\n${line}`;
  }
  return `<ul>${items.map((item) => `<li>${markdown(item.text)}${item.inner.length ? markdownList(item.inner) : ''}</li>`).join('')}</ul>`;
}

/** Paragraphs, headings, lists and tables; everything else in `markdown` of app.js. */
function markdownBlocks(text) {
  return text.trim().split(/\n{2,}/).map((block) => {
    const heading = /^(#{1,6}) (.*)$/.exec(block);
    if (heading) return `<h${Math.max(2, heading[1].length)}>${markdown(heading[2])}</h${Math.max(2, heading[1].length)}>`;
    const lines = block.split('\n');
    if (lines.length > 1 && /^\|[\s:|-]+\|$/.test(lines[1])) return markdownTable(lines);
    const first = lines.findIndex((line) => /^\s*[-*] /.test(line));
    if (first < 0) return `<p>${markdown(block)}</p>`;
    const indent = lines[first].search(/\S/);
    return (first ? `<p>${markdown(lines.slice(0, first).join('\n'))}</p>` : '') + markdownList(lines.slice(first).map((line) => line.replace(new RegExp(`^ {0,${indent}}`), '')));
  }).join('');
}

const hint = (node) => (node.help ? '<button type="button" class="hint" data-control="hint" aria-expanded="false" aria-label="Erklärung">?</button>' : '');
const hintText = (node) => (node.help ? `<div class="caption hint-text" hidden>${markdownBlocks(node.help)}</div>` : '');
function wireHint(element) {
  const button = element.querySelector('.hint'), text = element.querySelector('.hint-text');
  button?.addEventListener('click', () => { text.hidden = !text.hidden; button.setAttribute('aria-expanded', String(!text.hidden)); });
}

/** Label, control and explanation of an input; returns the control. */
function field(element, node, control) {
  const hidden = node.label_shown ? ' class="unseen"' : '';
  element.innerHTML = `<label><span${hidden}>${markdown(node.label)}</span>${node.label_shown ? '' : hint(node)}${control}</label>`
    + `<p class="caption wrong" role="alert" hidden></p>${node.label_shown ? '' : hintText(node)}`;
  wireHint(element);
  const input = element.querySelector('[data-control=input]');
  input.disabled = Boolean(node.disabled);
  return input;
}

const digits = (format) => { const found = /%[0-9]*\.(\d+)f/.exec(format); return found ? Number(found[1]) : null; };
function numberText(node, value) {
  if (value === null || value === undefined) return '';
  const count = digits(node.format);
  return count === null ? String(value) : Number(value).toFixed(count);
}

function numberChanged(element, input) {
  const node = element.node, wrong = element.querySelector('.wrong');
  const value = input.value.trim() === '' && !input.validity.badInput ? null : input.valueAsNumber;
  const outside = value !== null && (Number.isNaN(value) || (node.whole && !Number.isInteger(value)) || value < (node.min ?? -Infinity) || value > (node.max ?? Infinity));
  if (outside || (value === null && !node.clearable)) {
    const limits = [node.min === undefined ? '' : `ab ${node.min}`, node.max === undefined ? '' : `bis ${node.max}`].filter(Boolean).join(' ').replaceAll('.', ',');
    show(wrong, `Nicht übernommen: ${node.whole ? 'ganze Zahl' : 'Zahl'} ${limits} erwartet.`);
    input.value = numberText(node, node.value);
    return;
  }
  show(wrong, null);
  changed(node.id, value);
}

const textual = (tag) => (element, node) => { element.innerHTML = `<${tag}>${markdown(node.text)}</${tag}>`; };
function drawSwitch(element, node) {
  element.innerHTML = `<label class="switch"><input type="checkbox" data-control="input"> <span${node.label_shown ? ' class="unseen"' : ''}>${markdown(node.label)}</span>${hint(node)}</label>${hintText(node)}`;
  wireHint(element);
  const input = element.querySelector('input');
  input.disabled = Boolean(node.disabled);
  input.addEventListener('change', () => changed(node.id, input.checked));
}
const choiceButtons = (element) => element.querySelectorAll('[data-option]');

const DRAW = {
  title: textual('h1'),
  header: textual('h2'),
  subheader: textual('h3'),
  markdown(element, node) { element.innerHTML = `${markdownBlocks(node.text)}${hint(node)}${hintText(node)}`; wireHint(element); },
  caption(element, node) { element.className = 'caption'; element.innerHTML = `${markdownBlocks(node.text)}${hint(node)}${hintText(node)}`; wireHint(element); },
  code(element, node) { element.innerHTML = `<pre>${escapeHtml(node.text)}</pre>`; },
  divider(element) { element.innerHTML = '<hr>'; },
  notice(element, node) { element.className = `notice ${node.kind}`; element.innerHTML = markdownBlocks(node.text); },
  metric(element, node) {
    element.innerHTML = `<div class="caption">${markdown(node.label)}${hint(node)}</div><div class="figure">${markdown(node.value)}</div>${node.delta ? `<div class="caption">${markdown(node.delta)}</div>` : ''}${hintText(node)}`;
    wireHint(element);
  },
  link(element, node) {
    element.innerHTML = `<a class="button" href="${escapeHtml(node.url)}" target="_blank" rel="noopener">${ICONS[node.icon] ?? ''} ${markdown(node.label)}</a>`;
    if (node.help) element.firstChild.title = node.help;
  },
  chart(element, node) {
    element.innerHTML = '<div class="chart"></div>';
    draw(element.firstChild, node.chart).catch((error) => show(editorPart('error'), error.message));
  },
  button(element, node) {
    element.innerHTML = `<button type="button" data-control="input" class="${node.look}${node.wide ? ' stretched' : ''}">${ICONS[node.icon] ?? ''} ${markdown(node.label)}</button>${hint(node)}${hintText(node)}`;
    wireHint(element);
    const button = element.querySelector('[data-control=input]');
    button.disabled = Boolean(node.disabled);
    button.addEventListener('click', () => changed(node.id, true));
  },
  checkbox: drawSwitch,
  toggle: drawSwitch,
  text(element, node) {
    const input = field(element, node, '<input type="text" data-control="input">');
    if (node.placeholder) input.placeholder = node.placeholder;
    if (node.max_chars) input.maxLength = node.max_chars;
    input.addEventListener('change', () => changed(node.id, input.value));
  },
  number(element, node) {
    const input = field(element, node, '<input type="number" data-control="input">');
    for (const name of ['min', 'max', 'placeholder']) if (node[name] !== undefined) input[name] = node[name];
    input.step = node.step;
    input.inputMode = node.whole && (node.min ?? -1) >= 0 ? 'numeric' : 'text';
    input.addEventListener('change', () => numberChanged(element, input));
  },
  select(element, node) {
    const empty = node.clearable || node.value === null || node.value === undefined;
    const input = field(element, node, `<select data-control="input">${empty ? `<option value="">${escapeHtml(node.placeholder ?? '— bitte wählen —')}</option>` : ''}${node.options.map((option, index) => `<option value="${index}">${escapeHtml(option)}</option>`).join('')}</select>`);
    input.addEventListener('change', () => changed(node.id, input.value === '' ? null : node.options[Number(input.value)]));
  },
  radio(element, node) {
    element.innerHTML = `<fieldset><legend${node.label_shown ? ' class="unseen"' : ''}>${markdown(node.label)}${hint(node)}</legend>${hintText(node)}<div class="${node.horizontal ? 'levels' : ''}">`
      + node.options.map((option, index) => `<label class="switch"><input type="radio" name="${escapeHtml(node.id)}" data-option="${index}" data-control="o${index}"> <span>${markdown(option)}</span></label>`).join('') + '</div></fieldset>';
    wireHint(element);
    element.querySelector('fieldset').disabled = Boolean(node.disabled);
    choiceButtons(element).forEach((input, index) => input.addEventListener('change', () => changed(node.id, node.options[index])));
  },
  segments(element, node) {
    element.innerHTML = `<div class="segments" role="group" aria-label="${escapeHtml(node.label)}">${node.options.map((option, index) => `<button type="button" data-option="${index}" data-control="o${index}">${markdown(option)}</button>`).join('')}</div>`;
    choiceButtons(element).forEach((button, index) => {
      button.disabled = Boolean(node.disabled);
      button.addEventListener('click', () => { if (element.node.value !== node.options[index]) changed(node.id, node.options[index]); });
    });
  },
  multi(element, node) {
    element.innerHTML = `<fieldset><legend${node.label_shown ? ' class="unseen"' : ''}>${markdown(node.label)}${hint(node)}</legend>${hintText(node)}`
      + node.options.map((option, index) => `<label class="switch"><input type="checkbox" data-option="${index}" data-control="o${index}"> <span>${markdown(option)}</span></label>`).join('')
      + (node.options.length ? '' : '<p class="caption">Keine Auswahl vorhanden.</p>') + '</fieldset>';
    wireHint(element);
    element.querySelector('fieldset').disabled = Boolean(node.disabled);
    element.addEventListener('change', () => changed(element.node.id, element.node.options.filter((_, index) => choiceButtons(element)[index].checked)));
  },
  file(element, node) {
    const input = field(element, node, '<input type="file" data-control="input">');
    if (node.accept) input.accept = node.accept.join(',');
    input.addEventListener('change', () => sendFile(node, input.files[0]));
  },
  component(element, node) { mountComponent(element, node); },
};

const SET = {
  checkbox(element, value) { element.querySelector('input').checked = value; },
  toggle(element, value) { element.querySelector('input').checked = value; },
  text(element, value) {
    const input = element.querySelector('[data-control=input]');
    if (!(input === document.activeElement && element.typing)) input.value = value ?? '';
  },
  number(element, value) {
    const input = element.querySelector('[data-control=input]');
    if (!(input === document.activeElement && element.typing)) input.value = numberText(element.node, value);
  },
  select(element, value) {
    const input = element.querySelector('select'), node = element.node;
    if (value === null && input.options[0]?.value !== '') input.insertAdjacentHTML('afterbegin', `<option value="">${escapeHtml(node.placeholder ?? '— bitte wählen —')}</option>`);
    input.value = value === null || value === undefined ? '' : String(node.options.indexOf(value));
  },
  radio(element, value) { choiceButtons(element).forEach((input, index) => { input.checked = element.node.options[index] === value; }); },
  segments(element, value) { choiceButtons(element).forEach((button, index) => button.setAttribute('aria-pressed', String(element.node.options[index] === value))); },
  multi(element, value) { choiceButtons(element).forEach((input, index) => { input.checked = value.includes(element.node.options[index]); }); },
};

// Typed but not finished: an answer that arrives meanwhile must not overwrite it.
document.addEventListener('input', (event) => { const element = event.target.closest('.e-text, .e-number'); if (element) element.typing = true; });
document.addEventListener('change', (event) => { const element = event.target.closest('.e-text, .e-number'); if (element) element.typing = false; }, true);

// --- components with their own script (ui/horizon_bars_component.py) ---------------------------

const componentPart = (name, part) => `api/editor/component?name=${encodeURIComponent(name)}&part=${part}`;
async function componentHtml(name) {
  const response = await fetch(componentPart(name, 'html'));
  if (!response.ok) throw new Error((await response.json()).error);
  return response.text();
}

async function mountComponent(element, node) {
  try {
    if (!element.component) {
      element.component = (async () => {
        const [html, script] = await Promise.all([componentHtml(node.name), import(`./${componentPart(node.name, 'js')}`)]);
        element.innerHTML = `<link rel="stylesheet" href="${componentPart(node.name, 'css')}">${html}`;
        return script.default;
      })();
    }
    const start = await element.component;
    element.leave?.();
    element.leave = start({
      data: element.node.data,
      parentElement: element,
      setStateValue: (name, value) => changed(element.node.id, { ...editor.pending[element.node.id], [name]: value }),
    });
  } catch (error) {
    element.component = null;
    show(editorPart('error'), `Eingabefeld nicht geladen: ${error.message}`);
  }
}
