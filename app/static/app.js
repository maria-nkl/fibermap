// Общие помощники: API-запросы с CSRF, уведомления, карточка, диалоги, data-api-кнопки и формы.
window.FM = (() => {
  const csrf = document.querySelector('meta[name=csrf]').content;
  const $ = (s, r = document) => r.querySelector(s);
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  let tt;
  function toast(m) { const t = $('#toast'); t.textContent = m; t.hidden = false; clearTimeout(tt); tt = setTimeout(() => t.hidden = true, 4500); }

  async function api(method, url, body, {silent = false} = {}) {
    const r = await fetch(url, {method, headers: {'Content-Type': 'application/json', 'X-CSRF-Token': csrf},
      body: body === undefined ? undefined : JSON.stringify(body)});
    let data = {};
    try { data = await r.json(); } catch (e) { /* пустой ответ */ }
    if (r.status === 401) { location.href = '/login'; throw new Error('login'); }
    if (!r.ok) {
      const d = data.detail;
      const msg = typeof d === 'string' ? d : Array.isArray(d) ? d.map(x => x.msg).join('; ') : `Ошибка ${r.status}`;
      if (!silent) toast(msg);
      throw Object.assign(new Error(msg), {affected: data.affected});
    }
    return data;
  }

  const drawer = () => $('#drawer');
  function openCard(url) {
    const d = drawer(); if (!d) { location.href = url; return; }
    htmx.ajax('GET', url, {target: '#drawer', swap: 'innerHTML'}).then(() => d.classList.add('open'));
    d.dataset.url = url;
  }
  function reloadCard() { const d = drawer(); if (d && d.dataset.url) htmx.ajax('GET', d.dataset.url, {target: '#drawer', swap: 'innerHTML'}); }
  function closeCard() { const d = drawer(); if (!d) return; d.classList.remove('open'); d.dataset.url = ''; $('#tip').hidden = true; document.dispatchEvent(new CustomEvent('fm:closed')); }
  function changed() { reloadCard(); document.dispatchEvent(new CustomEvent('fm:changed')); }

  // Модальная форма: fields = [{name, label, type: 'text'|'number'|'select', options: [{id, name}], value, required,
  //   str (значение select — строка), showIf: {field, values} — показывать поле, только если другое поле имеет одно из значений}]
  function dialog(title, fields) {
    const dlg = $('#dlg'), form = $('#dlgForm');
    form.innerHTML = `<h3>${esc(title)}</h3>` + fields.map(f => `<div class="fld" data-fld="${f.name}"><label for="f_${f.name}">${esc(f.label)}</label>` + (f.type === 'select'
      ? `<select id="f_${f.name}" name="${f.name}">${f.options.map(o => `<option value="${esc(o.id)}" ${o.id == f.value ? 'selected' : ''}>${esc(o.name)}</option>`).join('')}</select>`
      : `<input id="f_${f.name}" name="${f.name}" type="${f.type || 'text'}" ${f.type === 'number' ? 'step="any"' : ''} value="${esc(f.value ?? '')}" ${f.required ? 'required' : ''}>`) + '</div>').join('') +
      `<div class="acts"><button class="btn" value="cancel" formnovalidate>Отмена</button><button class="btn pri" value="ok">Сохранить</button></div>`;
    const visible = f => !f.showIf || f.showIf.values.map(String).includes(String(form.elements[f.showIf.field].value));
    const sync = () => fields.forEach(f => { form.querySelector(`[data-fld="${f.name}"]`).hidden = !visible(f); });
    form.onchange = sync; sync();
    return new Promise(res => {
      dlg.onclose = () => {
        if (dlg.returnValue !== 'ok') return res(null);
        const out = {};
        for (const f of fields) {
          if (!visible(f)) { out[f.name] = null; continue; }
          const v = form.elements[f.name].value;
          const numeric = (f.type === 'select' && !f.str) || f.type === 'number';
          out[f.name] = numeric ? (v === '' ? null : Number(v)) : (v || null);
        }
        res(out);
      };
      dlg.returnValue = ''; dlg.showModal();
    });
  }

  document.addEventListener('htmx:afterSwap', e => { if (e.detail.target.id === 'drawer') drawer().dataset.url = e.detail.pathInfo.requestPath; });

  // Кнопки data-api="METHOD /url", формы data-api-form, поля data-api-change
  document.addEventListener('click', async e => {
    if (e.target.closest('[data-close]')) { closeCard(); return; }
    const b = e.target.closest('[data-api]');
    if (!b) return;
    e.preventDefault();
    if (b.dataset.confirm && !confirm(b.dataset.confirm)) return;
    const [m, u] = b.dataset.api.split(' ');
    try {
      await api(m, u); toast('Сохранено в черновике');
      const after = b.dataset.after;
      if (after === 'close') { closeCard(); document.dispatchEvent(new CustomEvent('fm:changed')); }
      else if (after && after.startsWith('/')) { openCard(after); document.dispatchEvent(new CustomEvent('fm:changed')); }
      else changed();
    } catch (err) { /* показано */ }
  });
  document.addEventListener('submit', async e => {
    const f = e.target.closest('[data-api-form]');
    if (!f) return;
    e.preventDefault();
    const [m, u] = f.dataset.apiForm.split(' ');
    const body = {};
    for (const [k, v] of new FormData(f)) body[k] = (/(_id|^f_)/.test(k) && v !== '') ? Number(v) : (v || null);
    try { await api(m, u, body); toast('Сохранено в черновике'); changed(); } catch (err) { /* показано */ }
  });
  document.addEventListener('change', async e => {
    const i = e.target.closest('[data-api-change]');
    if (!i) return;
    const [m, u] = i.dataset.apiChange.split(' ');
    try { await api(m, u, {[i.dataset.field]: i.value === '' && i.dataset.field.endsWith('_id') ? null : i.value, version: Number(i.dataset.version) || null}); toast('Сохранено в черновике'); changed(); } catch (err) { reloadCard(); }
  });
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && !$('#dlg')?.open) closeCard(); });

  return {api, toast, esc, openCard, reloadCard, closeCard, changed, dialog, $};
})();
