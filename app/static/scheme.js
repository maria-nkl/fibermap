// Схема разварки: подсказки с конечными точками, соединение перетаскиванием, выбор и удаление соединений.
(() => {
  const {api, toast, esc, changed, $} = FM;
  let selected = null; // {scheme, conn}

  const schemeOf = el => el.closest('.scheme');
  const tipOf = row => { try { return JSON.parse(row.dataset.tip); } catch (e) { return null; } };

  function placeTip(e) {
    const t = $('#tip'), w = t.offsetWidth, h = t.offsetHeight;
    let x = e.clientX + 16, y = e.clientY + 16;
    if (x + w > innerWidth - 8) x = e.clientX - w - 16;
    if (y + h > innerHeight - 8) y = e.clientY - h - 16;
    t.style.left = Math.max(8, x) + 'px'; t.style.top = Math.max(8, y) + 'px';
  }

  document.addEventListener('pointerover', e => {
    const sch = e.target.closest('.scheme');
    if (!sch) return;
    sch.querySelectorAll('.conn.hl').forEach(c => c.classList.remove('hl'));
    const row = e.target.closest('.row');
    if (!row) { $('#tip').hidden = true; return; }
    const k = row.dataset.key;
    sch.querySelectorAll(`.conn[data-k1="${CSS.escape(k)}"], .conn[data-k2="${CSS.escape(k)}"]`).forEach(c => c.classList.add('hl'));
    const tip = tipOf(row);
    if (!tip) return;
    $('#tip').innerHTML = `<b>${esc(tip.t)}</b><br>${tip.l.map(esc).join('<br>')}${tip.e ? `<div class="ends">${esc(tip.e)}</div>` : ''}`;
    $('#tip').hidden = false; placeTip(e);
  });
  document.addEventListener('pointermove', e => { if (!$('#tip').hidden && e.target.closest('.scheme')) placeTip(e); });
  document.addEventListener('pointerout', e => { if (e.target.closest('.scheme') && !e.relatedTarget?.closest?.('.scheme')) $('#tip').hidden = true; });

  const rowTitle = (sch, key) => { const r = sch.querySelector(`.row[data-key="${CSS.escape(key)}"]`); return r ? (tipOf(r)?.t || key) : key; };

  function select(sch, conn) {
    sch.querySelectorAll('.conn.sel').forEach(c => c.classList.remove('sel'));
    conn.classList.add('sel');
    selected = {sch, conn};
    const info = sch.parentElement.querySelector('#sinfo');
    const editable = sch.classList.contains('edit');
    const t1 = rowTitle(sch, conn.dataset.k1), t2 = rowTitle(sch, conn.dataset.k2);
    const row = sch.querySelector(`.row[data-key="${CSS.escape(conn.dataset.k1)}"]`);
    const ends = row ? tipOf(row)?.e : '';
    if (info) {
      info.className = 'info sel';
      info.innerHTML = `<div class="grow"><b>${esc(t1)} ⟷ ${esc(t2)}</b>${ends ? `<br>Концы: ${esc(ends)}` : ''}</div>` +
        (editable ? '<button class="btn acc" data-del>Удалить</button>' : '') + '<button class="btn" data-unsel>Снять выбор</button>';
    }
  }

  async function deleteSelected() {
    if (!selected) return;
    const {sch, conn} = selected;
    if (!sch.classList.contains('edit')) return;
    try {
      if (sch.dataset.kind === 'muff') await api('DELETE', `/api/splices/${conn.dataset.c}`);
      else await api('DELETE', `/api/crosses/${sch.dataset.place}/ports/${conn.dataset.k2.slice(2)}/connect`);
      selected = null; toast('Удалено в черновике'); changed();
    } catch (e) { /* показано */ }
  }

  document.addEventListener('click', e => {
    const zoom = e.target.closest('[data-scheme-zoom]');
    if (zoom) {
      const scheme = zoom.closest('.scheme-controls').nextElementSibling;
      const enlarged = scheme.classList.toggle('is-enlarged');
      zoom.setAttribute('aria-pressed', String(enlarged));
      zoom.textContent = enlarged ? 'Вписать схему' : 'Увеличить схему';
      if (!enlarged) scheme.scrollLeft = 0;
      return;
    }
    if (e.target.closest('[data-del]')) { deleteSelected(); return; }
    if (e.target.closest('[data-unsel]')) { selected = null; FM.reloadCard(); return; }
    const conn = e.target.closest('.scheme .conn');
    if (conn) { select(schemeOf(conn), conn); return; }
    const port = e.target.closest('.ports .port');
    if (port) portClick(port, e);
  });
  document.addEventListener('keydown', e => {
    if ((e.key === 'Delete' || e.key === 'Backspace') && selected && !e.target.closest('input,select,textarea')) { e.preventDefault(); deleteSelected(); }
  });

  async function portClick(btn, e) {
    const grid = btn.closest('.ports'), n = Number(btn.dataset.port);
    if (e && e.target.closest('[data-del-port]')) {
      try { await api('DELETE', `/api/crosses/${grid.dataset.cross}/ports/${n}`); toast(`Порт ${n} удалён`); changed(); } catch (err) { /* показано */ }
      return;
    }
    if (btn.classList.contains('na')) {
      if (grid.dataset.edit !== '1') { toast('Добавлять порты можно в черновике.'); return; }
      try { await api('POST', `/api/crosses/${grid.dataset.cross}/ports`, {n}); toast(`Порт ${n} добавлен`); changed(); } catch (err) { /* показано */ }
      return;
    }
    const settings = $('#portSettings');
    if (settings) {
      settings.hidden = false;
      const edit = $('#portConnector');
      edit.dataset.portConnector = String(n);
      edit.dataset.crossUid = grid.dataset.cross;
      edit.dataset.connectorId = btn.dataset.connector || '';
      edit.textContent = `Сменить разъём порта ${n}`;
    }
    const sch = document.querySelector(`.scheme[data-place="${grid.dataset.cross}"]`);
    const row = sch?.querySelector(`.row[data-key="P:${n}"]`);
    grid.querySelectorAll('.port.focus').forEach(p => p.classList.remove('focus'));
    btn.classList.add('focus');
    if (row) {
      sch.querySelectorAll('.row.focus').forEach(r => r.classList.remove('focus'));
      row.classList.add('focus');
      const conn = sch.querySelector(`.conn[data-k2="P:${n}"]`);
      if (conn) select(sch, conn);
      row.scrollIntoView({block: 'center', behavior: 'smooth'});
    }
  }

  document.addEventListener('click', async e => {
    const port = e.target.closest('[data-port-connector]');
    const lease = e.target.closest('[data-edit-lease]');
    if (!port && !lease) return;
    try {
      const refs = await api('GET', '/api/refs');
      if (port) {
        const values = await FM.dialog(`Разъём порта ${port.dataset.portConnector}`, [
          {name: 'connector_id', label: 'Разъём порта', type: 'select', value: port.dataset.connectorId,
            options: [{id: '', name: 'Как у кросса'}, ...refs.connectors]},
        ]);
        if (!values) return;
        await api('PUT', `/api/crosses/${port.dataset.crossUid}/ports/${port.dataset.portConnector}/connector`, values);
      } else {
        const o = JSON.parse(lease.dataset.lease);
        const values = await FM.dialog('Изменить аренду волокон', [
          {name: 'f_from', label: 'Первое волокно', type: 'number', value: o.f_from, required: true},
          {name: 'f_to', label: 'Последнее волокно', type: 'number', value: o.f_to, required: true},
          {name: 'org_id', label: 'Арендатор', type: 'select', value: o.org_id, options: refs.orgs},
          {name: 'basis', label: 'Договор', value: o.basis},
          {name: 'date_from', label: 'Дата начала', type: 'date', value: o.date_from},
          {name: 'date_to', label: 'Дата окончания (день возврата)', type: 'date', value: o.date_to},
        ]);
        if (!values) return;
        await api('PATCH', `/api/ownership/${lease.dataset.editLease}`, values);
      }
      toast('Сохранено в черновике');
      changed();
    } catch { /* Ошибка показана. */ }
  });

  // перетаскивание от свободного конца к свободному концу
  document.addEventListener('pointerdown', e => {
    const end = e.target.closest('.scheme.edit .end.free');
    if (!end) return;
    e.preventDefault();
    const sch = schemeOf(end), svg = sch.querySelector('svg'), tmp = svg.querySelector('.tmp');
    const vb = svg.viewBox.baseVal, from = end.dataset.end;
    const ax = Number(end.getAttribute('cx')), ay = Number(end.getAttribute('cy'));
    const local = ev => { const r = svg.getBoundingClientRect(); return [vb.x + (ev.clientX - r.left) * vb.width / r.width, vb.y + (ev.clientY - r.top) * vb.height / r.height]; };
    $('#tip').hidden = true;
    const mv = ev => { const [x, y] = local(ev); tmp.setAttribute('d', `M${ax} ${ay}L${x} ${y}`); };
    const up = async ev => {
      removeEventListener('pointermove', mv); removeEventListener('pointerup', up); tmp.setAttribute('d', '');
      const t = document.elementFromPoint(ev.clientX, ev.clientY)?.closest?.('.end.free');
      if (!t || t.dataset.end === from || schemeOf(t) !== sch) return;
      const to = t.dataset.end;
      try {
        if (sch.dataset.kind === 'muff') {
          if (from.startsWith('P:') || to.startsWith('P:')) return;
          await api('POST', '/api/splices', {muff_uid: sch.dataset.place, a: from, b: to});
          toast('Сварка добавлена в черновик');
        } else {
          const port = [from, to].find(k => k.startsWith('P:')), fiber = [from, to].find(k => !k.startsWith('P:'));
          if (!port || !fiber) { toast('Соедините волокно с портом.'); return; }
          await api('POST', `/api/crosses/${sch.dataset.place}/ports/${port.slice(2)}/connect`, {end: fiber});
          toast(`Подключено к порту ${port.slice(2)}`);
        }
        changed();
      } catch (err) { /* показано */ }
    };
    addEventListener('pointermove', mv); addEventListener('pointerup', up);
  });
})();
