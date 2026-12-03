(() => {
  'use strict';
  const {manifest, manifestHash, library, previews, images} = JSON.parse(document.getElementById('board-data').textContent);
  const storageKey = `layout-choice:${manifest.boardId}`;
  const unitIds = new Set(manifest.units.map(unit => unit.id));
  const sources = new Map(library.items.map(item => [item.id, item]));
  const kindLabels = {library: 'Библиотека композиций', figma: 'Figma', mixed: 'Смешанная композиция'};
  const exportButton = document.getElementById('export-button');
  const notice = document.getElementById('notice');
  const state = {choices: Object.create(null), comments: Object.create(null)};
  const fields = new Map();
  const unitStatuses = new Map();
  const radios = new Map();
  const previewUrls = [];

  function element(tag, className, text) {
    const el = document.createElement(tag);
    if (className) el.className = className;
    if (text !== undefined) el.textContent = text;
    return el;
  }
  function isRecord(value) { return value !== null && typeof value === 'object' && !Array.isArray(value); }
  function validDecision(value, complete) {
    if (!isRecord(value) || value.schemaVersion !== 1 || value.choiceSource !== 'user') throw new Error('Нужен JSON решения, скачанный с этой страницы.');
    for (const key of ['boardId', 'contentHash', 'libraryHash']) if (value[key] !== manifest[key]) throw new Error('Решение относится к другому тексту или набору вариантов. Откройте соответствующую страницу.');
    if (value.manifestHash !== manifestHash) throw new Error('Набор вариантов изменился. Сделайте выбор на этой странице заново.');
    if (!isRecord(value.choices) || !isRecord(value.comments)) throw new Error('В файле повреждены варианты или комментарии.');
    if (Object.keys(value.choices).some(id => !unitIds.has(id)) || Object.keys(value.comments).some(id => !unitIds.has(id))) throw new Error('В решении есть неизвестные слайды.');
    for (const unit of manifest.units) {
      if (Object.hasOwn(value.choices, unit.id) && !unit.variants.some(variant => variant.id === value.choices[unit.id])) throw new Error('В решении есть неизвестный вариант.');
      if (complete && !Object.hasOwn(value.choices, unit.id)) throw new Error('Решение неполное: выберите вариант для каждого слайда.');
      if (Object.hasOwn(value.comments, unit.id) && typeof value.comments[unit.id] !== 'string') throw new Error('Комментарий должен быть текстом.');
    }
    if (complete && (typeof value.exportedAt !== 'string' || !Number.isFinite(Date.parse(value.exportedAt)))) throw new Error('В решении отсутствует дата экспорта.');
    return value;
  }
  function decision() {
    return {schemaVersion: 1, choiceSource: 'user', boardId: manifest.boardId,
      contentHash: manifest.contentHash, libraryHash: manifest.libraryHash, manifestHash,
      choices: {...state.choices}, comments: {...state.comments}, exportedAt: new Date().toISOString()};
  }
  function update() {
    const count = Object.keys(state.choices).length;
    exportButton.disabled = count !== manifest.units.length;
    document.getElementById('progress').textContent = `Выбрано ${count} из ${manifest.units.length}${count === manifest.units.length ? '. Решение можно скачать.' : '. Выберите вариант для каждого слайда.'}`;
    for (const unit of manifest.units) {
      const chosen = unit.variants.find(variant => variant.id === state.choices[unit.id]);
      const status = unitStatuses.get(unit.id);
      status.textContent = chosen ? `Выбрано: ${chosen.label}` : 'Выбор не сделан';
      status.classList.toggle('chosen', Boolean(chosen));
      for (const radio of radios.get(unit.id)) radio.checked = radio.value === state.choices[unit.id];
      fields.get(unit.id).value = state.comments[unit.id] || '';
    }
  }
  function save() {
    try { localStorage.setItem(storageKey, JSON.stringify(decision())); }
    catch { notice.textContent = 'Браузер не разрешает сохранение. Оставьте страницу открытой и скачайте решение после выбора.'; }
  }
  function apply(value) {
    state.choices = Object.assign(Object.create(null), value.choices);
    state.comments = Object.assign(Object.create(null), value.comments);
    update();
  }
  // The outer board can run JavaScript; each actual slide is isolated with no capabilities.
  function sandboxedPreview(html) {
    const policy = "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; img-src data:; style-src 'unsafe-inline'; font-src data:; base-uri 'none'; form-action 'none'\">";
    return policy + html;
  }
  function safeSourceLink(url) {
    try { const parsed = new URL(url); return parsed.protocol === 'https:' ? parsed.href : null; }
    catch { return null; }
  }
  document.title = manifest.title + ' — выбор компоновки';
  document.getElementById('board-title').textContent = manifest.title;
  const main = document.getElementById('units');
  manifest.units.forEach((unit, unitIndex) => {
    const section = element('section', 'unit');
    section.setAttribute('aria-labelledby', `unit-${unitIndex}`);
    const header = element('div', 'unit-header');
    const title = element('h2', '', unit.title); title.id = `unit-${unitIndex}`;
    const status = element('span', 'unit-state', 'Выбор не сделан');
    unitStatuses.set(unit.id, status); header.append(title, status); section.append(header);
    if (unit.referenceUse) section.append(element('p', 'reference-use', `${unit.referenceIds.join(', ')} · ${unit.referenceUse}`));
    const original = element('details', 'original');
    original.append(element('summary', '', 'Исходный текст'), element('p', '', unit.text)); section.append(original);
    const variants = element('fieldset', 'variants');
    variants.append(element('legend', '', `Компоновка для слайда «${unit.title}»`));
    const unitRadios = [];
    unit.variants.forEach((variant, variantIndex) => {
      const card = element('article', 'variant');
      const label = element('label', 'variant-choice');
      const radio = element('input'); radio.type = 'radio'; radio.name = `unit-choice-${unitIndex}`; radio.value = variant.id;
      radio.id = `choice-${unitIndex}-${variantIndex}`;
      radio.addEventListener('change', () => { state.choices[unit.id] = variant.id; notice.textContent = ''; update(); save(); });
      const labelText = element('span', 'variant-label', variant.label);
      labelText.append(element('span', 'variant-kind', kindLabels[variant.kind])); label.append(radio, labelText); card.append(label);
      unitRadios.push(radio);
      const preview = element('div', 'preview-wrap');
      if (variant.previewImage) {
        const image = element('img', 'preview-image'); image.alt = `${unit.title} — ${variant.label}`;
        image.src = images[variant.previewImage]; preview.append(image);
      } else {
        const frame = element('iframe'); frame.setAttribute('sandbox', ''); frame.title = `${unit.title} — ${variant.label}`;
        frame.setAttribute('loading', 'eager'); frame.srcdoc = sandboxedPreview(previews[variant.preview]); preview.append(frame);
      }
      card.append(preview);
      if (variant.previewImage) {
        const fullImage = element('a', 'preview-open', 'Открыть рендер в полном размере');
        const imageUrl = URL.createObjectURL(new Blob([Uint8Array.from(atob(images[variant.previewImage].split(',')[1]), char => char.charCodeAt(0))], {type: images[variant.previewImage].split(';')[0].slice(5)}));
        previewUrls.push(imageUrl); fullImage.href = imageUrl; fullImage.target = '_blank'; fullImage.rel = 'noopener noreferrer'; card.append(fullImage);
      }
      const full = element('a', 'preview-open', variant.previewImage ? 'Открыть HTML варианта' : 'Открыть в полном размере');
      const previewUrl = URL.createObjectURL(new Blob([sandboxedPreview(previews[variant.preview])], {type: 'text/html;charset=utf-8'}));
      previewUrls.push(previewUrl); full.href = previewUrl; full.target = '_blank'; full.rel = 'noopener noreferrer'; card.append(full);
      const list = element('ul', 'source-list'); list.setAttribute('aria-label', 'Источники композиции');
      variant.sourceIds.forEach(id => {
        const source = sources.get(id);
        const item = element('li');
        const text = `${id} · ${source.title || id}`;
        const url = safeSourceLink(source.sourceUrl || '');
        if (url) { const link = element('a', 'source-id', text); link.href = url; link.target = '_blank'; link.rel = 'noopener noreferrer'; item.append(link); }
        else item.append(element('span', 'source-id', text));
        list.append(item);
      }); card.append(list); variants.append(card);
    });
    radios.set(unit.id, unitRadios); section.append(variants);
    const commentLabel = element('label', 'comment-label', 'Комментарий к выбранной компоновке (необязательно)');
    const comment = element('textarea'); comment.id = `comment-${unitIndex}`; comment.rows = 2; commentLabel.htmlFor = comment.id;
    comment.addEventListener('input', () => { state.comments[unit.id] = comment.value; save(); });
    fields.set(unit.id, comment); section.append(commentLabel, comment); main.append(section);
  });
  try {
    const stored = localStorage.getItem(storageKey);
    if (stored) { apply(validDecision(JSON.parse(stored), false)); notice.textContent = 'Восстановлен ваш выбор из этого браузера.'; }
  } catch { notice.textContent = 'Не удалось восстановить сохранённый выбор. Выберите варианты заново или импортируйте скачанный JSON.'; }
  update();
  exportButton.addEventListener('click', () => {
    try {
      const result = validDecision(decision(), true);
      const url = URL.createObjectURL(new Blob([JSON.stringify(result, null, 2) + '\n'], {type: 'application/json'}));
      const link = element('a'); link.href = url; link.download = 'choices.json'; document.body.append(link); link.click(); link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      notice.textContent = 'Решение скачано. Передайте choices.json для финальной сборки.';
    } catch (error) { notice.textContent = error.message; }
  });
  document.getElementById('import-file').addEventListener('change', async event => {
    const file = event.target.files[0];
    if (!file) return;
    try {
      const imported = validDecision(JSON.parse(await file.text()), true);
      apply(imported); save(); notice.textContent = 'Решение импортировано. Можно изменить выбор и скачать его снова.';
    } catch (error) { notice.textContent = `Импорт не выполнен: ${error.message}`; }
    event.target.value = '';
  });
  document.getElementById('reset-button').addEventListener('click', () => {
    apply({choices: {}, comments: {}}); save(); notice.textContent = 'Выбор сброшен. Выберите вариант для каждого слайда.';
  });
  window.addEventListener('pagehide', () => { previewUrls.forEach(url => URL.revokeObjectURL(url)); });
})();
