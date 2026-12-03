(() => {
  'use strict';
  const {manifest, manifestHash, library, previews, images} = JSON.parse(document.getElementById('board-data').textContent);
  const live = Boolean(document.querySelector('meta[name="layout-review-live"]'));
  const storageKey = `layout-choice:${manifest.boardId}`;
  const unitIds = new Set(manifest.units.map(unit => unit.id));
  const archived = manifest.schemaVersion === 1;
  const sources = new Map((library?.items || []).map(item => [item.id, item]));
  const kindLabels = {library: 'Библиотека композиций', figma: 'Figma', provided: 'Загруженная страница', mixed: 'Смешанная композиция'};
  const exportButton = document.getElementById('export-button');
  const notice = document.getElementById('notice');
  const state = {choices: Object.create(null), comments: Object.create(null)};
  const fields = new Map();
  const unitStatuses = new Map();
  const radios = new Map();
  const imageUrls = new Map();
  let submitting = false;
  let downloadUrl;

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
    exportButton.disabled = archived || submitting || count !== manifest.units.length;
    document.getElementById('progress').textContent = `Выбрано ${count} из ${manifest.units.length}${count === manifest.units.length ? (live ? '. Можно собрать PowerPoint.' : '. Решение можно скачать.') : '. Выберите вариант для каждого слайда.'}`;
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
  function imagePanel(path, caption, description) {
    // Repeated originals share one local URL, including in a standalone copy of index.html.
    if (!imageUrls.has(path)) {
      const data = images[path];
      const comma = data.indexOf(',');
      const mime = data.slice(5, data.indexOf(';'));
      if (data.slice(0, comma) !== `data:${mime};base64` || !['image/png', 'image/jpeg'].includes(mime)) {
        throw new Error('Нужен оригинал или рендер в формате PNG или JPEG.');
      }
      const binary = atob(data.slice(comma + 1));
      const bytes = new Uint8Array(binary.length);
      for (let i = 0; i < bytes.length; i++) bytes[i] = binary.charCodeAt(i);
      imageUrls.set(path, URL.createObjectURL(new Blob([bytes], {type: mime})));
    }
    const panel = element('figure', 'image-panel');
    const heading = element('figcaption', '', caption);
    const link = element('a', 'preview-open');
    link.href = imageUrls.get(path); link.target = '_blank'; link.rel = 'noopener noreferrer';
    link.setAttribute('aria-label', `${caption}. ${description}. Открыть в полном размере`);
    const image = element('img', 'preview-image');
    image.alt = `${caption}. ${description}`; image.src = link.href;
    link.append(image, element('span', 'full-size', 'В полном размере ↗'));
    panel.append(heading, link);
    return panel;
  }
  // Archived HTML is only displayed inside a sandboxed frame.
  function sandboxedPreview(html) {
    const policy = "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; img-src data:; style-src 'unsafe-inline'; font-src data:; base-uri 'none'; form-action 'none'\">";
    return policy + html;
  }
  function sourceLink(id, title) {
    try {
      const url = new URL(sources.get(id)?.sourceUrl);
      if (url.protocol === 'https:') {
        const link = element('a', 'source-link', title);
        link.href = url.href; link.target = '_blank'; link.rel = 'noopener noreferrer';
        return link;
      }
    } catch { /* Some sources are only available offline. */ }
    return null;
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
    if (archived && unit.referenceUse) section.append(element('p', 'reference-use', `${unit.referenceIds.join(', ')} · ${unit.referenceUse}`));
    if (unit.text) {
      const original = element('details', 'original');
      original.append(element('summary', '', 'Исходный текст'), element('p', '', unit.text));
      section.append(original);
    }
    const variants = element('fieldset', 'variants');
    variants.append(element('legend', '', `Компоновка для слайда «${unit.title}»`));
    const unitRadios = [];
    unit.variants.forEach((variant, variantIndex) => {
      const card = element('article', 'variant');
      const label = element('label', 'variant-choice');
      const radio = element('input'); radio.type = 'radio'; radio.name = `unit-choice-${unitIndex}`; radio.value = variant.id;
      radio.id = `choice-${unitIndex}-${variantIndex}`;
      radio.addEventListener('change', () => { state.choices[unit.id] = variant.id; notice.textContent = ''; update(); save(); });
      radio.disabled = archived;
      const labelText = element('span', 'variant-label', variant.label);
      const metadata = [kindLabels[variant.kind]];
      if (!archived) {
        metadata.push(variant.id);
        if (Number.isInteger(variant.sourcePage)) metadata.push(`стр. ${variant.sourcePage}`);
      }
      labelText.append(element('span', 'variant-kind', metadata.join(' · ')));
      label.append(radio, labelText); card.append(label);
      unitRadios.push(radio);
      if (archived) {
        const description = `${unit.title} — ${variant.label}`;
        if (variant.previewImage) {
          card.append(imagePanel(variant.previewImage, 'Слайд с вашим текстом', description));
        } else {
          const preview = element('div', 'preview-wrap');
          const frame = element('iframe'); frame.setAttribute('sandbox', ''); frame.title = description;
          frame.srcdoc = sandboxedPreview(previews[variant.preview]); preview.append(frame); card.append(preview);
        }
        for (const id of variant.sourceIds) {
          const title = [id, sources.get(id)?.title].filter(Boolean).join(' · ');
          card.append(sourceLink(id, title) || element('p', 'sources', title));
        }
      } else {
        const comparison = element('div', 'comparison');
        comparison.append(imagePanel(variant.originalImage, 'Исходная страница', variant.label),
          imagePanel(variant.previewImage, unit.originalOnly ? 'Слайд для презентации' : 'Слайд с вашим текстом',
            `${unit.title} — ${variant.label}`));
        card.append(comparison);
        const link = sourceLink(variant.id, 'Перейти к источнику');
        if (link) card.append(link);
      }
      variants.append(card);
    });
    radios.set(unit.id, unitRadios); section.append(variants);
    const commentLabel = element('label', 'comment-label', 'Комментарий к выбранной компоновке (необязательно)');
    const comment = element('textarea'); comment.id = `comment-${unitIndex}`; comment.rows = 2; comment.readOnly = archived; commentLabel.htmlFor = comment.id;
    comment.addEventListener('input', () => { state.comments[unit.id] = comment.value; save(); });
    fields.set(unit.id, comment); section.append(commentLabel, comment); main.append(section);
  });
  try {
    const stored = localStorage.getItem(storageKey);
    if (stored) { apply(validDecision(JSON.parse(stored), false)); notice.textContent = 'Восстановлен ваш выбор из этого браузера.'; }
  } catch { notice.textContent = 'Не удалось восстановить сохранённый выбор. Выберите варианты заново или импортируйте скачанный JSON.'; }
  update();
  if (archived) {
    document.getElementById('board-intro').textContent = 'Архив компоновок. Варианты доступны для просмотра.';
    document.querySelector('.actions').hidden = true;
    document.querySelector('.status-bar').hidden = true;
    document.querySelector('footer').hidden = true;
    return;
  }
  if (live) {
    document.querySelector('label[for="import-file"]').hidden = true;
    document.getElementById('import-file').hidden = true;
    exportButton.textContent = 'Подтвердить и скачать PowerPoint';
    document.querySelector('footer p').textContent = 'После подтверждения выбранные слайды сохранятся в проекте и начнётся скачивание PowerPoint.';
  }
  exportButton.addEventListener('click', async () => {
    try {
      const result = validDecision(decision(), true);
      if (live) {
        submitting = true;
        update();
        main.inert = true;
        document.getElementById('reset-button').disabled = true;
        notice.textContent = 'Собираем PowerPoint из выбранных слайдов…';
        const response = await fetch('export', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(result)});
        if (!response.ok) throw new Error((await response.json()).error);
        if (downloadUrl) URL.revokeObjectURL(downloadUrl);
        downloadUrl = URL.createObjectURL(await response.blob());
        const link = element('a', '', 'Скачать PowerPoint');
        link.href = downloadUrl;
        link.download = decodeURIComponent(response.headers.get('X-Download-Name') || 'deck.pptx');
        notice.textContent = 'Презентация готова. ';
        notice.append(link);
        link.click();
        return;
      }
      const url = URL.createObjectURL(new Blob([JSON.stringify(result, null, 2) + '\n'], {type: 'application/json'}));
      const link = element('a'); link.href = url; link.download = 'choices.json'; document.body.append(link); link.click(); link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      notice.textContent = 'Решение скачано. Передайте choices.json для финальной сборки.';
    } catch (error) { notice.textContent = error.message; }
    finally {
      if (submitting) {
        submitting = false;
        main.inert = false;
        document.getElementById('reset-button').disabled = false;
        update();
      }
    }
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
})();
