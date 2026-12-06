// Карта: подложки (схема/спутник/гибрид), слои сети, поиск, рисование через Leaflet-Geoman в черновике.
(() => {
  const {api, toast, esc, openCard, dialog, $} = FM;
  const el = $('#map');
  const EDIT = el.dataset.edit === '1';

  const map = L.map(el, {zoomControl: false, preferCanvas: false}).setView([56.0, 37.2], 15);
  L.control.zoom({position: 'bottomright'}).addTo(map);
  L.control.scale({imperial: false, position: 'bottomright'}).addTo(map);

  // ---------- подложки
  const ESRI = 'https://server.arcgisonline.com/ArcGIS/rest/services';
  const esriAttr = 'Снимки © Esri, Maxar, Earthstar Geographics';
  const bases = {
    'Схема': L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {maxZoom: 19, attribution: '© участники OpenStreetMap'}),
    'Спутник': L.tileLayer(`${ESRI}/World_Imagery/MapServer/tile/{z}/{y}/{x}`, {maxZoom: 19, attribution: esriAttr}),
    'Гибрид': L.layerGroup([
      L.tileLayer(`${ESRI}/World_Imagery/MapServer/tile/{z}/{y}/{x}`, {maxZoom: 19, attribution: esriAttr}),
      L.tileLayer(`${ESRI}/Reference/World_Transportation/MapServer/tile/{z}/{y}/{x}`, {maxZoom: 19}),
      L.tileLayer(`${ESRI}/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}`, {maxZoom: 19}),
    ]),
  };
  let baseName = 'Схема';
  try { baseName = localStorage.getItem('fm.base') || baseName; } catch (e) { /* нет хранилища */ }
  (bases[baseName] || bases['Схема']).addTo(map);
  map.on('baselayerchange', e => { try { localStorage.setItem('fm.base', e.name); } catch (err) { /* */ } });

  map.createPane('lines').style.zIndex = 410;
  // ниже markerPane (600): служебный маркер Geoman при рисовании должен быть поверх объектов сети
  map.createPane('points').style.zIndex = 450;
  // в режимах рисования/правки/удаления клик по объекту не открывает карточку
  const busy = () => EDIT && (map.pm.globalDrawModeEnabled() || map.pm.globalEditModeEnabled() || map.pm.globalRemovalModeEnabled());
  const layers = {lines: L.featureGroup(), poles: L.featureGroup(), muffs: L.featureGroup(), nodes: L.featureGroup()};
  Object.values(layers).forEach(g => g.addTo(map));
  L.control.layers(bases, {'Линии': layers.lines, 'Опоры': layers.poles, 'Муфты': layers.muffs, 'Узлы и кроссы': layers.nodes},
    {position: 'topright'}).addTo(map);

  const syncZoomClass = () => el.classList.toggle('lo', map.getZoom() < 16);
  map.on('zoomend', syncZoomClass); syncZoomClass();

  // ---------- загрузка сети
  let refs = null, first = true;
  const ll = c => [c[1], c[0]];
  const label = (layer, text) => layer.bindTooltip(esc(text), {permanent: true, direction: 'right', offset: [8, 0], className: 'fm-label'});
  const flag = p => p.draft ? ' fm-draft' : p.locked ? ' fm-locked' : '';

  function spanEditor(p, i) {
    if (!EDIT || !refs) return '';
    const btn = (idx, l) => `<button class="btn sm ${idx !== '' && p.spans[idx] === l.id ? 'on' : ''}" data-span="${p.uid}|${idx}|${l.id}">${esc(l.name)}</button>`;
    return `<div class="spanbar"><div class="muted">Пролёт ${i + 1} из ${p.spans.length} (подсвечен):</div><div class="btns">${refs.lays.map(l => btn(i, l)).join('')}</div>
      <div class="muted">Весь участок:</div><div class="btns">${refs.lays.map(l => btn('', l)).join('')}</div></div>`;
  }
  function popupLine(p, i = 0) {
    const segInfo = p.segments > 1 ? `уч. ${p.n} из ${p.segments}: ` : '';
    return `<div class="pop"><h4>${esc(p.number)}</h4><div>${esc(p.mark)} · ${p.capacity} вол.</div><dl>
      <dt>Участок</dt><dd>${segInfo}${esc(p.a)} → ${esc(p.b)}</dd><dt>Прокладка</dt><dd>${esc(p.lay_text)}</dd>
      <dt>Длина</dt><dd>${p.length_m} м${p.reserve_m ? ` + запас ${p.reserve_m} м` : ''}</dd><dt>Владелец</dt><dd>${esc(p.owner)}</dd>
      ${p.ownership.length ? `<dt>Волокна</dt><dd>${p.ownership.map(esc).join('<br>')}</dd>` : ''}
      ${p.locked ? `<dt>Блокировка</dt><dd>черновик ${esc(p.locked)}</dd>` : ''}</dl>
      ${spanEditor(p, i)}
      <button class="btn" data-card="/cards/cable/${p.cable_uid}">Карточка линии</button></div>`;
  }

  // ближайший к точке клика пролёт линии
  function nearestEdge(lls, latlng) {
    const pt = map.latLngToLayerPoint(latlng);
    let best = Infinity, bi = 0;
    for (let i = 0; i < lls.length - 1; i++) {
      const d = L.LineUtil.pointToSegmentDistance(pt, map.latLngToLayerPoint(lls[i]), map.latLngToLayerPoint(lls[i + 1]));
      if (d < best) { best = d; bi = i; }
    }
    return bi;
  }
  let spanHL = null;
  function openLinePopup(line, p, latlng) {
    const lls = line.getLatLngs(), i = nearestEdge(lls, latlng);
    if (spanHL) map.removeLayer(spanHL);
    spanHL = EDIT ? L.polyline([lls[i], lls[i + 1]], {pane: 'lines', color: '#c8371e', weight: 12, opacity: .35, interactive: false, pmIgnore: true}).addTo(map) : null;
    L.popup({maxWidth: 340}).setLatLng(latlng).setContent(popupLine(p, i)).openOn(map);
  }
  map.on('popupclose', () => { if (spanHL) { map.removeLayer(spanHL); spanHL = null; } });
  function popupPole(p) {
    return `<div class="pop"><h4>${esc(p.number)}</h4><div>${esc(p.type)}</div><dl><dt>Владелец</dt><dd>${esc(p.owner || '—')}</dd>
      <dt>Линии</dt><dd>${esc(p.lines.join(', ') || 'нет')}</dd><dt>Муфта</dt><dd>${p.has_muff ? 'есть' : 'нет'}</dd></dl></div>`;
  }
  function popupNode(p) {
    const empty = !p.crosses.length;
    return `<div class="pop"><h4>${esc(p.number)} ${esc(p.name)}</h4><div>${esc(p.address)}</div><dl><dt>Кроссы</dt><dd>${
      p.crosses.map(c => `<a href="#" data-card="/cards/cross/${c.uid}">${esc(c.number)}</a>`).join(', ') || 'нет'}</dd></dl>
      ${EDIT && empty ? `<button class="btn sm" data-add-cross="${p.uid}">+ кросс</button>
        <button class="btn sm" data-api="DELETE /api/nodes/${p.uid}" data-confirm="Удалить здание ${esc(p.number)}?">Удалить здание</button>` : ''}</div>`;
  }

  async function load() {
    const fc = await api('GET', '/api/geo');
    map.closePopup();
    Object.values(layers).forEach(g => g.clearLayers());
    const lays = new Map();
    for (const f of fc.features) {
      const p = f.properties, g = f.geometry;
      if (p.kind === 'segment') {
        const coords = g.coordinates.map(ll);
        if (p.draft || p.locked) L.polyline(coords, {pane: 'lines', color: p.draft ? '#c8371e' : '#8a5a00', weight: p.weight + 8, opacity: .25, interactive: false, pmIgnore: true}).addTo(layers.lines);
        // каждый отрезок одного типа прокладки — своим стилем
        for (const r of p.runs) {
          lays.set(r.lay, r);
          L.polyline(coords.slice(r.i0, r.i1 + 1), {pane: 'lines', color: r.color, weight: r.weight, dashArray: r.dash || null, lineCap: 'round', interactive: false, pmIgnore: true}).addTo(layers.lines);
        }
        // прозрачная линия поверх: клики, подсветка, правка геометрии
        const line = L.polyline(coords, {pane: 'lines', color: '#c8371e', weight: 14, opacity: 0, lineCap: 'round'});
        line.fm = p;
        line.on('click', e => { if (!busy()) openLinePopup(line, p, e.latlng); });
        line.on('mouseover', () => { if (!busy()) line.setStyle({opacity: .18}); }).on('mouseout', () => { if (!busy()) line.setStyle({opacity: 0}); });
        line.addTo(layers.lines);
      } else if (p.kind === 'pole') {
        const m = L.marker(ll(g.coordinates), {pane: 'points', icon: L.divIcon({className: 'fm-pole' + flag(p), iconSize: null})});
        m.fm = p; m.on('click', () => { if (!busy()) L.popup({offset: [0, -4]}).setLatLng(m.getLatLng()).setContent(popupPole(p)).openOn(map); });
        if (!p.has_muff) label(m, p.number); m.addTo(layers.poles);
      } else if (p.kind === 'muff') {
        // pmIgnore: муфту не двигают и не стирают инструментами карты; snapIgnore:false — к ней привязывается линия
        const m = L.marker(ll(g.coordinates), {pane: 'points', pmIgnore: true, snapIgnore: false, icon: L.divIcon({className: 'fm-muff' + flag(p), iconSize: null}), zIndexOffset: 500});
        m.fm = p; m.on('click', () => { if (busy()) return; openCard(`/cards/muff/${p.uid}`); focus(m.getLatLng()); }); label(m, p.number); m.addTo(layers.muffs);
      } else if (p.kind === 'node') {
        const m = L.marker(ll(g.coordinates), {pane: 'points', pmIgnore: true, snapIgnore: false, icon: L.divIcon({className: 'fm-node' + (p.crosses.length ? '' : ' empty') + flag(p), iconSize: null,
          html: 'К' + (p.crosses.length > 1 ? `<b class="cnt">${p.crosses.length}</b>` : '')}), zIndexOffset: 800});
        m.fm = p;
        // один квадрат на здание; клик — карточка здания с кроссами по помещениям
        m.on('click', () => { if (busy()) return; openCard(`/cards/node/${p.uid}`); focus(m.getLatLng()); });
        m.bindTooltip(`<b>${esc(p.number)}</b> ${esc(p.name)}`, {permanent: true, direction: 'right', offset: [12, 0], className: 'fm-label'});
        m.addTo(layers.nodes);
      }
    }
    legend(lays);
    if (first) {
      first = false;
      const b = L.featureGroup([layers.lines, layers.nodes, layers.muffs]).getBounds();
      if (b.isValid()) map.fitBounds(b, {padding: [40, 40]});
    }
    if (EDIT && map.pm.globalEditModeEnabled()) { map.pm.disableGlobalEditMode(); map.pm.enableGlobalEditMode(); }
  }

  // объект — в центр видимой части карты (слева от открытой карточки)
  function focus(latlng) {
    const size = map.getSize(), drawer = $('#drawer');
    const dw = innerWidth > 900 ? Math.min(1020, size.x * 0.64) : 0;
    const pt = map.latLngToContainerPoint(latlng);
    if (!drawer || dw === 0) return;
    map.panBy([pt.x - (size.x - dw) / 2, pt.y - size.y / 2]);
  }

  function legend(lays) {
    const sw = p => `<svg viewBox="0 0 34 12"><line x1="2" y1="6" x2="32" y2="6" stroke="${p.color}" stroke-width="3" ${p.dash ? `stroke-dasharray="${p.dash}"` : ''} stroke-linecap="round"/></svg>`;
    $('#legend').innerHTML = '<div class="t">Тип прокладки</div>' + [...lays.values()].map(p => `<div>${sw(p)}${esc(p.lay_name)}</div>`).join('') +
      '<div class="t">Объекты</div><div><span class="fm-muff" style="position:static;display:inline-block;margin:0!important"></span>Муфта</div>' +
      '<div><span class="fm-node" style="position:static;display:inline-block;margin:0!important;width:16px!important;height:16px!important;line-height:16px;font-size:10px">К</span>Здание</div>' +
      '<div><span class="fm-pole" style="position:static;display:inline-block;margin:0!important"></span>Опора</div>' +
      (EDIT ? '<div><span style="display:inline-block;width:14px;height:14px;outline:2px dashed #c8371e"></span>В черновике</div>' : '');
  }

  document.addEventListener('click', e => {
    const c = e.target.closest('[data-card]');
    if (c) { e.preventDefault(); map.closePopup(); openCard(c.dataset.card); }
  });
  document.addEventListener('fm:changed', () => load());

  // «+ кросс» в карточке кросса: ещё один кросс в том же узле
  document.addEventListener('click', async e => {
    const b = e.target.closest('[data-add-cross]');
    if (!b) return;
    const r = await getRefs();
    const v = await dialog('Новый кросс в здании', [
      {name: 'room', label: 'Помещение', required: true},
      {name: 'location', label: 'Место в помещении (стойка, юнит, шкаф)'},
      {name: 'cross_type_id', label: 'Тип кросса', type: 'select', options: r.cross_types.map(x => ({id: x.id, name: `${x.name} (${x.capacity} портов)`}))},
      {name: 'connector_id', label: 'Разъём по умолчанию', type: 'select', options: r.connectors}]);
    if (!v) return;
    try {
      const out = await api('POST', `/api/nodes/${b.dataset.addCross}/crosses`, v);
      toast(`Кросс ${out.number} добавлен в здание`);
      openCard(`/cards/cross/${out.uid}`);
      load();
    } catch (err) { /* показано */ }
  });

  // ---------- поиск
  const q = $('#q'), res = $('#res');
  let qt, found = [];
  q.addEventListener('input', () => {
    clearTimeout(qt);
    qt = setTimeout(async () => {
      if (q.value.trim().length < 2) { res.hidden = true; return; }
      found = await api('GET', `/api/search?q=${encodeURIComponent(q.value)}`);
      res.innerHTML = found.length ? found.map((o, i) => `<button data-i="${i}"><b>${esc(o.number)}</b><span>${esc(o.text)}</span></button>`).join('')
        : '<button disabled><span>Ничего не найдено</span></button>';
      res.hidden = false;
    }, 200);
  });
  res.addEventListener('click', e => {
    const b = e.target.closest('[data-i]'); if (!b) return;
    const o = found[b.dataset.i];
    map.setView(o.ll, Math.max(map.getZoom(), 18));
    if (o.kind === 'muff') openCard(`/cards/muff/${o.uid}`);
    else if (o.kind === 'cross') openCard(`/cards/cross/${o.uid}`);
    else if (o.kind === 'node') openCard(`/cards/node/${o.uid}`);
    else if (o.kind === 'cable') openCard(`/cards/cable/${o.uid}`);
    res.hidden = true; q.value = '';
  });
  document.addEventListener('click', e => { if (!e.target.closest('.search')) res.hidden = true; });

  // ---------- редактирование (только в черновике)
  async function getRefs() { return refs || (refs = await api('GET', '/api/refs')); }

  if (EDIT) {
    map.pm.setLang('ru');
    map.pm.addControls({position: 'topleft', drawMarker: false, drawCircleMarker: false, drawPolygon: false, drawRectangle: false,
      drawCircle: false, drawText: false, cutPolygon: false, rotateMode: false, drawPolyline: true, editMode: true, dragMode: false, removalMode: true});
    map.pm.setGlobalOptions({snappable: true, snapDistance: 20, continueDrawing: false});
    const pointTool = (name, title, cls) => {
      const {drawInstance} = map.pm.Toolbar.copyDrawControl('Marker', {name, block: 'draw', title, className: `fm-ic ${cls}`});
      drawInstance.setOptions({markerStyle: {icon: L.divIcon({className: name === 'Pole' ? 'fm-pole' : name === 'Muff' ? 'fm-muff' : 'fm-node', iconSize: null})}});
    };
    pointTool('Pole', 'Поставить опору', 'fm-ic-pole');
    pointTool('Muff', 'Поставить муфту на линию', 'fm-ic-muff');
    pointTool('Node', 'Поставить здание', 'fm-ic-node');
    // во время рисования объекты сети не должны перехватывать мышь, иначе клик по кроссу/опоре
    // не становится точкой линии (привязка к ним работает по координатам и без этого)
    map.on('pm:globaldrawmodetoggled', e => el.classList.toggle('drawing', e.enabled));
    // узлы не редактируются и не удаляются инструментами карты
    layers.nodes.eachLayer(l => { l.options.pmIgnore = true; });

    map.on('pm:create', async e => {
      map.removeLayer(e.layer);
      const r = await getRefs();
      try {
        if (e.shape === 'Line') {
          const lls = e.layer.getLatLngs();
          const coords = lls.map(p => [p.lng, p.lat]);
          // конец линии в здании: по умолчанию новый кросс, можно выбрать существующий
          const nodeAt = ll0 => {
            let found = null;
            layers.nodes.eachLayer(m => { if (m.fm && map.distance(m.getLatLng(), ll0) <= 30) found = m.fm; });
            return found;
          };
          const crossField = (name, label, node) => node ? [{name, label: `${label}: ${node.number} ${node.name}`, type: 'select', str: true,
            options: [{id: '', name: 'Новый кросс (создать, ёмкость подберётся)'},
              ...node.crosses.map(c => ({id: c.uid, name: `${c.number} — свободно ${c.capacity - c.used} из ${c.capacity}${c.location ? ', ' + c.location : ''}`}))]}] : [];
          const air = r.lays.filter(l => l.code === 'air').map(l => l.id);
          const v = await dialog('Новая линия', [
            ...crossField('a_uid', 'Начало', nodeAt(lls[0])),
            ...crossField('b_uid', 'Конец', nodeAt(lls[lls.length - 1])),
            {name: 'mark_id', label: 'Марка кабеля', type: 'select', options: r.marks},
            {name: 'owner_id', label: 'Владелец кабеля', type: 'select', options: r.orgs},
            {name: 'lay_id', label: 'Тип прокладки (отдельные пролёты можно поменять потом кликом по линии)', type: 'select', options: r.lays},
            {name: 'year', label: 'Год прокладки', type: 'number', value: new Date().getFullYear()},
            {name: 'pole_type_id', label: 'Тип новых опор на промежуточных точках', type: 'select', options: r.pole_types, showIf: {field: 'lay_id', values: air}},
            {name: 'pole_owner_id', label: 'Владелец новых опор', type: 'select', options: [{id: '', name: '—'}, ...r.orgs], showIf: {field: 'lay_id', values: air}}]);
          if (!v) return;
          const out = await api('POST', '/api/cables', {coords, ...v});
          toast(`Линия ${out.number} добавлена в черновик` + (out.new_crosses.length ? `, новые кроссы: ${out.new_crosses.join(', ')}` : '') +
            (out.new_entries.length ? `, добавлен ввод в муфту ${out.new_entries.join(', ')}` : '') +
            (out.new_poles ? `, поставлено опор: ${out.new_poles}` : ''));
        } else {
          const {lat, lng} = e.layer.getLatLng();
          if (e.shape === 'Pole') {
            const v = await dialog('Новая опора', [
              {name: 'pole_type_id', label: 'Тип опоры', type: 'select', options: r.pole_types},
              {name: 'owner_id', label: 'Владелец опоры', type: 'select', options: [{id: '', name: '—'}, ...r.orgs]},
              {name: 'marking', label: 'Маркировка на месте'}]);
            if (!v) return;
            const out = await api('POST', '/api/poles', {lat, lon: lng, ...v});
            toast(`Опора ${out.number} добавлена. Перетащите её на линию, чтобы сделать точкой излома.`);
          } else if (e.shape === 'Muff') {
            const v = await dialog('Муфта в пролёт', [{name: 'muff_type_id', label: 'Тип муфты', type: 'select', options: r.muff_types}]);
            if (!v) return;
            const out = await api('POST', '/api/muffs', {lat, lon: lng, ...v});
            toast(`Муфта ${out.number} установлена, созданы прямые сварки`);
            openCard(`/cards/muff/${out.uid}`);
          } else if (e.shape === 'Node') {
            const ctIds = r.cross_types.map(x => x.id);
            const v = await dialog('Новое здание', [
              {name: 'name', label: 'Название здания', required: true}, {name: 'address', label: 'Адрес'},
              {name: 'cross_type_id', label: 'Первый кросс', type: 'select',
                options: [...r.cross_types.map(x => ({id: x.id, name: `${x.name} (${x.capacity} портов)`})), {id: '', name: '— без кросса, добавлю позже —'}]},
              {name: 'room', label: 'Помещение кросса', showIf: {field: 'cross_type_id', values: ctIds}},
              {name: 'location', label: 'Место в помещении (стойка, юнит, шкаф)', showIf: {field: 'cross_type_id', values: ctIds}},
              {name: 'connector_id', label: 'Разъём по умолчанию', type: 'select', options: r.connectors, showIf: {field: 'cross_type_id', values: ctIds}}]);
            if (!v) return;
            const out = await api('POST', '/api/nodes', {lat, lon: lng, ...v});
            toast(`Здание ${out.number} добавлено` + (out.cross_number ? `, кросс ${out.cross_number}` : ''));
            openCard(`/cards/node/${out.uid}`);
          }
        }
      } catch (err) { /* показано */ }
      load();
    });

    // кнопки выбора типа прокладки в попапе линии
    document.addEventListener('click', async e => {
      const b = e.target.closest('[data-span]');
      if (!b) return;
      const [uid, idx, lay] = b.dataset.span.split('|');
      try {
        const out = await api('PATCH', `/api/segments/${uid}/spans`, {index: idx === '' ? null : Number(idx), lay_id: Number(lay)});
        toast('Тип прокладки сохранён в черновике' + (out.new_poles ? `, поставлено опор: ${out.new_poles}` : ''));
        map.closePopup(); load();
      } catch (err) { /* показано */ }
    });
    getRefs();

    map.on('pm:globaleditmodetoggled', e => {
      // в режиме правки прозрачная линия участка становится видимой — её вершины и двигаются
      layers.lines.eachLayer(l => { if (l.fm) l.setStyle(e.enabled ? {opacity: .55, weight: 4} : {opacity: 0, weight: 14}); });
      if (!e.enabled) return;
      layers.lines.eachLayer(l => {
        if (!l.fm) return;
        l.off('pm:edit').on('pm:edit', async () => {
          try { await api('PATCH', `/api/segments/${l.fm.uid}`, {coords: l.getLatLngs().map(p => [p.lng, p.lat]), version: l.fm.version}); toast('Геометрия участка сохранена в черновике'); } catch (err) { /* */ }
          load();
        });
      });
      layers.poles.eachLayer(m => {
        m.off('pm:edit').on('pm:edit', async () => {
          const {lat, lng} = m.getLatLng();
          try {
            await api('PATCH', `/api/poles/${m.fm.uid}`, {lat, lon: lng, version: m.fm.version});
            try { await api('POST', `/api/poles/${m.fm.uid}/attach`, undefined, {silent: true}); toast(`${m.fm.number} — точка излома линии`); }
            catch (err) { toast(`${m.fm.number} перемещена`); }
          } catch (err) { /* */ }
          load();
        });
      });
    });

    map.on('pm:remove', async e => {
      const p = e.layer.fm;
      try {
        if (!p) return;
        if (p.kind === 'pole') { await api('DELETE', `/api/poles/${p.uid}`); toast(`${p.number} помечена удалённой`); }
        else if (p.kind === 'muff') { await api('DELETE', `/api/muffs/${p.uid}`); toast(`Муфта ${p.number} удалена, участки объединены`); }
        else if (p.kind === 'segment') toast('Линию не удаляют, а выводят из эксплуатации — в карточке линии.');
      } catch (err) { /* показано */ }
      load();
    });
  } else if (el.dataset.draft) {
    toast(`Черновик ${el.dataset.draft} на проверке — правка закрыта`);
  }

  document.addEventListener('fm:closed', () => map.invalidateSize());
  load();
})();
