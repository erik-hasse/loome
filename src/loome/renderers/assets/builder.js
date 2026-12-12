const progressVersion = 1;
const storagePrefix = 'loome:builder:progress:';
const storageKey = storagePrefix + BUILDER_KEY;
const runKeys = new Set(BUILDER_ENTRIES.map(entry => entry.run_key));
const firstComponent = document.querySelector('#loome-builder-component option')?.value ||
  document.querySelector('.component-view')?.dataset.component || '';
const scrollRoot = document.getElementById('loome-builder-main');
const checklist = document.getElementById('loome-builder-checklist');
const search = document.getElementById('loome-builder-search');
const checklistRows = [];
const diagramControls = [...document.querySelectorAll('svg [data-seg-id]')]
  .filter(element => runKeys.has(element.dataset.segId));

let needsReview = false;
function readProgress(value){
  needsReview = false;
  const progress = JSON.parse(value);
  if(progress?.version !== progressVersion || !Array.isArray(progress.done)){
    throw new Error('Select a Loome progress JSON file.');
  }
  if(progress.plan === BUILDER_KEY && progress.done.every(key => runKeys.has(key))){
    return new Set(progress.done);
  }
  const legacy = BUILDER_LEGACY_PROGRESS;
  if(legacy){
    let keys;
    if(progress.plan === legacy.previous && progress.done.every(key => runKeys.has(key))){
      keys = progress.done;
    }else if(progress.plan === legacy.plan &&
      progress.done.every(key => typeof key === 'string' && Object.hasOwn(legacy.keys, key))){
      keys = progress.done.map(key => legacy.keys[key]);
    }
    if(keys){
      const review = new Set(legacy.review);
      needsReview = keys.some(key => review.has(key));
      return new Set(keys.filter(key => !review.has(key)));
    }
  }
  throw new Error('This progress file belongs to a different wiring plan.');
}
function progressJSON(done){
  return JSON.stringify({version: progressVersion, plan: BUILDER_KEY, done: [...done].sort()}, null, 2) + '\n';
}
function loadState(){
  try{
    const saved = localStorage.getItem(storageKey) ?? (BUILDER_LEGACY_PROGRESS
      ? localStorage.getItem(storagePrefix + BUILDER_LEGACY_PROGRESS.previous) ??
        localStorage.getItem(storagePrefix + BUILDER_LEGACY_PROGRESS.plan) : null);
    return saved === null ? new Set() : readProgress(saved);
  }catch(_error){
    return new Set();
  }
}
let done = loadState();
const reviewMessage = 'Older progress omits cable pinouts. Recheck cables that cross disconnects.';
if(needsReview)showMessage(reviewMessage);
function showMessage(text, searchMessage = false){
  const message = document.getElementById(searchMessage ? 'loome-builder-empty' : 'loome-builder-message');
  message.hidden = !text;
  message.textContent = text;
}
function saveState(next){
  done = next;
  applyState();
  try{
    localStorage.setItem(storageKey, progressJSON(done));
    return true;
  }catch(_error){
    showMessage('Browser storage is unavailable. Export progress before closing this page.');
    return false;
  }
}
function currentComponent(){
  return new URLSearchParams(window.location.search).get('component') || firstComponent;
}
function selectorOption(name){
  const selector = document.getElementById('loome-builder-component');
  if(!selector)return null;
  return [...selector.options].find(option => option.value === name) || null;
}
function setupStickyHeaders(){
  document.querySelectorAll('.component-view svg').forEach(svg => {
    if(svg.dataset.builderSticky === '1')return;
    svg.dataset.builderSticky = '1';
    const ns = 'http://www.w3.org/2000/svg';
    const overlay = document.createElementNS(ns, 'g');
    overlay.setAttribute('pointer-events', 'none');
    svg.appendChild(overlay);
    const mk = el => ({el, y: Number(el.id.split('-')[2]), parent: el.parentNode, next: el.nextSibling});
    const components = [...svg.querySelectorAll('[id^="sh-comp-"]')].map(mk).sort((a, b) => a.y - b.y);
    const connectors = [...svg.querySelectorAll('[id^="sh-conn-"]')].map(mk).sort((a, b) => a.y - b.y);
    const square = header => {
      header.el.querySelectorAll('rect').forEach(rect => {
        const rx = rect.getAttribute('rx');
        if(rx){
          rect.dataset.stickyRx = rx;
          rect.dataset.stickyRy = rect.getAttribute('ry') || '';
          rect.removeAttribute('rx');
          rect.removeAttribute('ry');
        }
      });
    };
    const unsquare = header => {
      header.el.querySelectorAll('rect').forEach(rect => {
        if(rect.dataset.stickyRx){
          rect.setAttribute('rx', rect.dataset.stickyRx);
          if(rect.dataset.stickyRy)rect.setAttribute('ry', rect.dataset.stickyRy);
          delete rect.dataset.stickyRx;
          delete rect.dataset.stickyRy;
        }
      });
    };
    const state = {
      svg, overlay, components, connectors,
      activeComponent: null, activeConnector: null,
      square, unsquare
    };
    svg._loomeStickyState = state;
  });
}
function findHeader(headers, threshold){
  let result = null;
  headers.forEach(header => {
    if(header.y <= threshold)result = header;
  });
  return result;
}
function svgScale(svg){
  const box = svg.getBoundingClientRect();
  const viewBox = svg.viewBox.baseVal;
  const height = viewBox && viewBox.height ? viewBox.height : Number(svg.getAttribute('height'));
  return height / box.height;
}
function svgViewTop(svg){
  const box = svg.getBoundingClientRect();
  const rootBox = scrollRoot.getBoundingClientRect();
  const viewBox = svg.viewBox.baseVal;
  const viewY = viewBox ? viewBox.y : 0;
  return viewY + (rootBox.top - box.top) * svgScale(svg);
}
function stickHeader(state, header, y){
  state.overlay.appendChild(header.el);
  header.el.setAttribute('transform', `translate(0,${y - header.y})`);
  state.square(header);
}
function unstickHeader(state, header){
  state.unsquare(header);
  if(header.next && header.next.parentNode === header.parent)header.parent.insertBefore(header.el, header.next);
  else header.parent.appendChild(header.el);
  header.el.removeAttribute('transform');
}
function updateStickyHeaders(){
  document.querySelectorAll('.component-view:not([hidden]) svg').forEach(svg => {
    const state = svg._loomeStickyState;
    if(!state)return;
    const CH = 28;
    const top = svgViewTop(svg);
    let component = findHeader(state.components, top);
    let connector = findHeader(state.connectors, top + CH);
    if(component && connector && connector.y <= component.y)connector = null;
    if(component !== state.activeComponent){
      if(state.activeComponent)unstickHeader(state, state.activeComponent);
      state.activeComponent = component;
    }
    if(connector !== state.activeConnector){
      if(state.activeConnector)unstickHeader(state, state.activeConnector);
      state.activeConnector = connector;
    }
    if(component){
      const nextComponent = state.components[state.components.indexOf(component) + 1];
      const y = nextComponent ? Math.min(top, nextComponent.y - CH) : top;
      stickHeader(state, component, y);
    }
    if(connector){
      const nextConnector = state.connectors[state.connectors.indexOf(connector) + 1];
      const nextComponent = component ? state.components[state.components.indexOf(component) + 1] : null;
      let nextY = Infinity;
      if(nextConnector)nextY = Math.min(nextY, nextConnector.y);
      if(nextComponent)nextY = Math.min(nextY, nextComponent.y);
      const y = Number.isFinite(nextY) ? Math.min(top + CH, nextY - CH) : top + CH;
      stickHeader(state, connector, y);
    }
  });
}
function scrollToTarget(targetId){
  const target = document.getElementById(targetId);
  if(!target)return;
  const rootBox = scrollRoot.getBoundingClientRect();
  const targetBox = target.getBoundingClientRect();
  const jumpOffset = Number.parseFloat(getComputedStyle(document.documentElement).getPropertyValue(
    '--builder-jump-offset'
  )) || 88;
  const top = scrollRoot.scrollTop + targetBox.top - rootBox.top - jumpOffset;
  scrollRoot.scrollTo({top: Math.max(0, top), behavior: 'auto'});
  updateStickyHeaders();
}
function showComponent(name, targetId, mode){
  const selected = name || firstComponent;
  const option = selectorOption(selected);
  const optionTarget = option?.dataset.target || '';
  const scrollTarget = targetId || (BUILDER_SINGLE_PAGE ? optionTarget : '');
  document.querySelectorAll('.component-view').forEach(view => {
    view.hidden = !BUILDER_SINGLE_PAGE && view.dataset.component !== selected;
  });
  const selector = document.getElementById('loome-builder-component');
  if(selector)selector.value = selected;
  const url = new URL(window.location.href);
  url.searchParams.set('component', selected);
  if(scrollTarget)url.hash = scrollTarget;else url.hash = '';
  if(mode === 'push')history.pushState(null, '', url);
  else if(mode === 'replace')history.replaceState(null, '', url);
  if(scrollTarget){
    requestAnimationFrame(() => scrollToTarget(scrollTarget));
  }else{
    scrollRoot.scrollTo({top: 0, behavior: 'auto'});
    updateStickyHeaders();
  }
}
function setupChecklist(){
  const entries = [...BUILDER_ENTRIES].sort((left, right) =>
    (left.label || left.id).localeCompare(right.label || right.id, undefined, {numeric: true}));
  for(const entry of entries){
    const row = document.createElement('li');
    const label = document.createElement('label');
    const input = document.createElement('input');
    input.type = 'checkbox';
    input.addEventListener('change', () => updateRun(entry.run_key, input.checked));
    const text = document.createElement('span');
    const id = document.createElement('strong');
    const name = entry.label || entry.id;
    const side = entry.side ? `Side ${entry.side.toUpperCase()}` : '';
    const marking = entry.marked === false ? 'unlabeled' : '';
    id.textContent = [name, side, marking].filter(Boolean).join(' · ');
    text.appendChild(id);
    const endpoints = (entry.endpoints || []).join(' ↔ ');
    if(endpoints){
      const detail = document.createElement('span');
      detail.className = 'checklist-endpoints';
      detail.textContent = endpoints;
      text.appendChild(detail);
    }
    label.append(input, text);
    row.appendChild(label);
    checklist.appendChild(row);
    const terms = [entry.id, name, side, marking, entry.system, endpoints].join(' ').toLowerCase();
    checklistRows.push({row, input, terms, key: entry.run_key});
  }
  search.addEventListener('input', filterChecklist);
  filterChecklist();
}
function filterChecklist(){
  const query = search.value.trim().toLowerCase();
  let visible = 0;
  for(const entry of checklistRows){
    entry.row.hidden = !entry.terms.includes(query);
    if(!entry.row.hidden)visible++;
  }
  const empty = checklistRows.length ? 'No runs match your search.' : 'This plan has no wire runs.';
  showMessage(visible ? '' : empty, true);
}
function applyState(){
  checklistRows.forEach(entry => {entry.input.checked = done.has(entry.key);});
  diagramControls.forEach(el => el.classList.toggle('wire--done', done.has(el.dataset.segId)));
  document.getElementById('loome-builder-progress').textContent = `${done.size} / ${runKeys.size} runs complete`;
  document.getElementById('loome-builder-progress-fill').style.width =
    runKeys.size ? `${Math.round((done.size / runKeys.size) * 100)}%` : '0';
}
function updateRun(key, checked){
  const next = new Set(done);
  if(checked)next.add(key);else next.delete(key);
  saveState(next);
}
function attachHandlers(){
  setupChecklist();
  setupStickyHeaders();
  showComponent(currentComponent(), window.location.hash ? window.location.hash.slice(1) : '', 'replace');
  scrollRoot.addEventListener('scroll', updateStickyHeaders, {passive: true});
  window.addEventListener('resize', updateStickyHeaders, {passive: true});
  document.getElementById('loome-builder-component')?.addEventListener('change', event => {
    showComponent(event.target.value, event.target.selectedOptions[0]?.dataset.target || '', 'push');
  });
  document.querySelectorAll('svg a.pin-link').forEach(link => {
    link.addEventListener('click', event => {
      const href = link.getAttribute('href') || link.getAttribute('xlink:href') || '';
      if(!href.startsWith('#'))return;
      const targetId = href.slice(1);
      const component = BUILDER_PIN_INDEX[targetId];
      if(!component)return;
      event.preventDefault();
      event.stopPropagation();
      showComponent(component, targetId, 'push');
    });
  });
  diagramControls.forEach(el => {
    el.style.cursor = 'pointer';
    el.addEventListener('click', event => {
      if(event.target.closest('a.pin-link'))return;
      event.preventDefault();
      event.stopPropagation();
      const key = el.dataset.segId;
      updateRun(key, !done.has(key));
    });
  });
  applyState();
}
window.addEventListener('popstate', () => {
  showComponent(currentComponent(), window.location.hash ? window.location.hash.slice(1) : '', 'none');
});
function exportProgress(){
  const blob = new Blob([progressJSON(done)], {type: 'application/json'});
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = BUILDER_PROGRESS_NAME;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}
async function importProgress(event){
  const input = event.target;
  const file = input.files[0];
  if(!file)return;
  input.value = '';
  try{
    const imported = readProgress(await file.text());
    const merged = new Set([...done, ...imported]);
    const added = merged.size - done.size;
    if(saveState(merged)){
      showMessage(needsReview ? reviewMessage : added ? `Imported ${added} completed ${added === 1 ? 'run' : 'runs'}.` : 'Progress is up to date.');
    }
  }catch(error){
    showMessage(error instanceof SyntaxError ? 'Select a Loome progress JSON file.' : error.message);
  }
}
window.addEventListener('storage', event => {
  if(event.key === storageKey || event.key === null){
    done = loadState();
    applyState();
  }
});
const progressFile = document.getElementById('loome-builder-progress-file');
document.getElementById('loome-builder-export-progress').addEventListener('click', exportProgress);
document.getElementById('loome-builder-import-progress').addEventListener('click', () => progressFile.click());
progressFile.addEventListener('change', importProgress);
attachHandlers();
