// Portable final-build gate. Node built-ins only; copied into every new deck.
// CLI: node layout-review.js check <project> — JSON result, nonzero for pending/invalid.
// A JSON choiceSource claim is checked, not a cryptographic proof of human identity.
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');

const fail = message => { throw new Error(`layout review: ${message}`); };
const object = value => value !== null && typeof value === 'object' && !Array.isArray(value);
const nonempty = value => typeof value === 'string' && value.trim().length > 0;
const digest = bytes => crypto.createHash('sha256').update(bytes).digest('hex');
const inside = (root, file) => file.startsWith(root + path.sep);

function fileInside(root, relative, label) {
  if (!nonempty(relative) || path.isAbsolute(relative) || relative.includes('\\') || relative.split('/').includes('..'))
    fail(`${label}: expected a relative path inside project`);
  const base = fs.realpathSync(root), file = path.resolve(base, relative);
  if (!inside(base, file)) fail(`${label}: path outside project`);
  if (!fs.existsSync(file)) fail(`${label}: missing file ${relative}`);
  const actual = fs.realpathSync(file);
  if (!inside(base, actual)) fail(`${label}: symlink outside project`);
  if (!fs.statSync(actual).isFile()) fail(`${label}: not a file ${relative}`);
  return actual;
}

function readJson(file, label) {
  let value;
  try {
    const raw = fs.readFileSync(file, 'utf8');
    value = JSON.parse(raw);
    // JSON.parse keeps the last duplicate key. Review inputs must be unambiguous.
    const stack = [];
    for (const match of raw.matchAll(/"(?:\\.|[^"\\])*"|[{}\[\],:]|[^{}\[\],:\s]+/g)) {
      const token = match[0], top = stack[stack.length - 1];
      if (token === '{') stack.push({ keys: new Set(), key: true });
      else if (token === '[') stack.push(null);
      else if (token === '}' || token === ']') stack.pop();
      else if (token === ',' && top) top.key = true;
      else if (token === ':' && top) top.key = false;
      else if (token.startsWith('"') && top && top.key) {
        const key = JSON.parse(token);
        if (top.keys.has(key)) fail(`${label}: duplicate JSON key ${key}`);
        top.keys.add(key);
      }
    }
  }
  catch (e) { fail(`${label}: invalid JSON (${e.message})`); }
  if (!object(value)) fail(`${label}: expected an object`);
  return value;
}

function hashMatches(actual, expected, label) {
  if (typeof expected !== 'string' || !/^[a-f0-9]{64}$/.test(expected) || actual !== expected)
    fail(`${label}: mismatch; rebuild options and obtain the user's current decision`);
}

// The reference receipt is independent of the later choice of a text layout.
function checkReferences(project, config = {}) {
  const offerFile = fileInside(project, 'data/reference-offer.json', 'reference offer');
  const offer = readJson(offerFile, 'reference offer');
  const decisionFile = fileInside(project, 'data/reference-choice.json', 'reference choice');
  const decision = readJson(decisionFile, 'reference choice');
  if (offer.schemaVersion !== 1 || decision.schemaVersion !== 1 || decision.choiceSource !== 'user')
    fail('reference choice: a user decision is required');
  hashMatches(digest(fs.readFileSync(offerFile)), decision.offerHash, 'reference offerHash');
  const libraryFile = fileInside(project, config.libraryFile || offer.libraryFile, 'reference library');
  hashMatches(digest(fs.readFileSync(libraryFile)), offer.libraryHash, 'reference libraryHash');
  const library = readJson(libraryFile, 'reference library');
  const options = new Map((offer.options || []).map(item => [item.id, item]));
  const ids = decision.referenceIds;
  if (!Array.isArray(ids) || !ids.length || new Set(ids).size !== ids.length)
    fail('reference choice: select one or more distinct references');
  for (const id of ids) {
    const item = options.get(id);
    if (!item) fail(`reference choice: unknown reference ${id}`);
    if (item.file) {
      hashMatches(digest(fs.readFileSync(fileInside(project, item.file, 'reference page'))), item.imageHash, 'reference page');
    } else if (!library.items.some(source => source.id === id && source.status === 'reference')) {
      fail(`reference choice: inactive reference ${id}`);
    }
  }
  return { referenceHash: digest(fs.readFileSync(decisionFile)), referenceIds: ids };
}

// Check standalone display lines. Dots inside a date, version, URL or abbreviation carry meaning.
function checkCopy(blocks) {
  const abbreviation = /(?:^|[^\p{L}\p{N}])(?:гг?|кв|шт|тыс|руб|коп|мин|сек|чел|стр|рис|табл|ед|мес|п\.\s*п|т\.\s*[ед]|др|inc|ltd|e\.g|i\.e)\.$/iu;
  const initial = /(?:^|\s)(?:[A-ZА-ЯЁ]\.\s*)+$/u;
  for (const [label, value] of blocks) {
    for (const raw of value.split(/\r?\n/)) {
      const line = raw.trim().replace(/[»”"’)\]]+$/u, '').trimEnd();
      if (line.includes('—') || (line.endsWith('.') && !abbreviation.test(line) && !initial.test(line)))
        fail(`${label}: перепишите длинное тире или уберите конечную точку: ${raw.trim()}`);
    }
  }
}

function checkReferenceUse(unit, selection) {
  if (!selection) return;
  if (!Array.isArray(unit.referenceIds) || !unit.referenceIds.length ||
      unit.referenceIds.some(id => !selection.referenceIds.includes(id)) || !nonempty(unit.referenceUse))
    fail(`unit ${unit.id}: name the chosen reference and the composition detail carried into this slide`);
}

function checkBoard(project, config, selection) {
  for (const field of ['manifest', 'decision', 'contentFile', 'libraryFile'])
    if (!nonempty(config[field])) fail(`layoutReview.${field}: required`);
  const manifestFile = fileInside(project, config.manifest, 'manifest');
  const site = path.dirname(manifestFile);
  const manifest = readJson(manifestFile, 'manifest');
  const decision = readJson(fileInside(project, config.decision, 'decision'), 'decision');
  if (selection || manifest.referenceHash) {
    selection ||= checkReferences(project, config);
    hashMatches(selection.referenceHash, manifest.referenceHash, 'manifest.referenceHash');
  }
  if (manifest.schemaVersion !== 1) fail('manifest.schemaVersion: expected 1');
  if (decision.schemaVersion !== 1) fail('decision.schemaVersion: expected 1');
  if (decision.choiceSource !== 'user') fail('decision.choiceSource: must be user; agents cannot approve layouts');
  if (!nonempty(manifest.boardId) || decision.boardId !== manifest.boardId) fail('decision.boardId: mismatch');
  hashMatches(digest(fs.readFileSync(manifestFile)), decision.manifestHash, 'decision.manifestHash');
  if (manifest.contentFile !== config.contentFile) fail('manifest.contentFile: does not match deck.json');
  const content = fs.readFileSync(fileInside(project, config.contentFile, 'contentFile'));
  hashMatches(digest(content), manifest.contentHash, 'contentHash');
  hashMatches(manifest.contentHash, decision.contentHash, 'decision.contentHash');
  const frozenLibrary = fs.readFileSync(fileInside(site, 'library.json', 'board library'));
  const projectLibrary = fs.readFileSync(fileInside(project, config.libraryFile, 'project library'));
  hashMatches(digest(frozenLibrary), manifest.libraryHash, 'board libraryHash');
  hashMatches(digest(projectLibrary), manifest.libraryHash, 'project libraryHash');
  hashMatches(manifest.libraryHash, decision.libraryHash, 'decision.libraryHash');
  const library = readJson(fileInside(site, 'library.json', 'board library'), 'library');
  if (!object(library) || library.schemaVersion !== 1 || !Array.isArray(library.items)) fail('library: invalid schema');
  const sources = new Map();
  for (const item of library.items) {
    if (!object(item) || !nonempty(item.id) || sources.has(item.id)) fail('library: missing or duplicate source id');
    sources.set(item.id, item);
  }
  if (!Array.isArray(manifest.units) || !manifest.units.length) fail('manifest.units: expected nonempty array');
  if (!object(decision.choices)) fail('decision.choices: expected an object');
  if (!object(decision.comments)) fail('decision.comments: expected an object');
  if (!nonempty(decision.exportedAt) || !Number.isFinite(Date.parse(decision.exportedAt))) fail('decision.exportedAt: expected date');
  const units = new Map();
  for (const unit of manifest.units) {
    if (!object(unit) || !nonempty(unit.id) || units.has(unit.id)) fail('manifest.units: missing or duplicate unit id');
    checkReferenceUse(unit, selection);
    if (!nonempty(unit.title) || !nonempty(unit.text)) fail(`unit ${unit.id}: title and text required`);
    if (!Array.isArray(unit.variants) || unit.variants.length < 3) fail(`unit ${unit.id}: at least three variants required`);
    const variants = new Map(), layouts = new Set(), hashes = new Set(), kinds = new Set();
    for (const variant of unit.variants) {
      if (!object(variant) || !nonempty(variant.id) || variants.has(variant.id)) fail(`unit ${unit.id}: missing or duplicate variant id`);
      if (Object.hasOwn(variant, 'visibleCopy') && !nonempty(variant.visibleCopy)) fail(`variant ${variant.id}: visibleCopy must be text`);
      if (!nonempty(variant.label) || !nonempty(variant.layoutKey)) fail(`variant ${variant.id}: label and layoutKey required`);
      if (layouts.has(variant.layoutKey)) fail(`unit ${unit.id}: different layoutKey values required`);
      if (!['library', 'figma', 'mixed'].includes(variant.kind)) fail(`variant ${variant.id}: invalid kind`);
      if (!Array.isArray(variant.sourceIds) || !variant.sourceIds.length || new Set(variant.sourceIds).size !== variant.sourceIds.length)
        fail(`variant ${variant.id}: sourceIds must be nonempty and unique`);
      const collections = new Set();
      for (const id of variant.sourceIds) {
        const source = sources.get(id);
        if (!source || source.status !== 'reference') fail(`variant ${variant.id}: source ${id} is not active (status reference required)`);
        collections.add(source.collection);
      }
      if (selection) {
        for (const family of collections) {
          const anchors = unit.referenceIds.filter(ref => sources.get(ref)?.collection === family);
          if (anchors.length && !anchors.some(ref => variant.sourceIds.includes(ref)))
            fail(`variant ${variant.id}: use a selected source from ${family}`);
        }
      }
      const required = variant.kind === 'mixed' ? ['templates', 'figma'] : [variant.kind === 'library' ? 'templates' : 'figma'];
      if (collections.size !== required.length || required.some(c => !collections.has(c))) fail(`variant ${variant.id}: source collections do not match kind`);
      const preview = fileInside(site, variant.preview, `preview ${unit.id}/${variant.id}`);
      hashMatches(digest(fs.readFileSync(preview)), variant.previewHash, `previewHash ${unit.id}/${variant.id}`);
      if (Object.hasOwn(variant, 'previewImage') || Object.hasOwn(variant, 'previewImageHash')) {
        if (!nonempty(variant.previewImage) || !nonempty(variant.previewImageHash)) fail(`variant ${variant.id}: previewImage and previewImageHash must be provided together`);
        const previewImage = fileInside(site, variant.previewImage, `previewImage ${unit.id}/${variant.id}`);
        hashMatches(digest(fs.readFileSync(previewImage)), variant.previewImageHash, `previewImageHash ${unit.id}/${variant.id}`);
      }
      if (hashes.has(variant.previewHash)) fail(`unit ${unit.id}: different preview bytes required`);
      variants.set(variant.id, variant); layouts.add(variant.layoutKey); hashes.add(variant.previewHash); kinds.add(variant.kind);
    }
    if (['library', 'figma', 'mixed'].some(k => !kinds.has(k))) fail(`unit ${unit.id}: library, figma and mixed variants required`);
    if (!Object.hasOwn(decision.choices, unit.id) || !variants.has(decision.choices[unit.id])) fail(`decision.choices: missing or unknown variant for ${unit.id}`);
    units.set(unit.id, { ...unit, variants });
  }
  if (Object.keys(decision.choices).some(id => !units.has(id)) || Object.keys(decision.choices).length !== units.size)
    fail('decision.choices: must cover every unit exactly once, without unknown ids');
  for (const [id, comment] of Object.entries(decision.comments))
    if (!units.has(id) || typeof comment !== 'string') fail('decision.comments: unknown unit or non-string comment');
  if (selection) {
    const used = new Set([...units.values()].flatMap(unit => unit.referenceIds));
    if (selection.referenceIds.some(id => !used.has(id))) fail('every selected reference must be used on a slide');
  }
  return { manifest, decision, units };
}

function slideTexts(slide) {
  const elements = slide.els ? slide.els.filter(el => el.t === 'text') : (slide.texts || []);
  return elements.map(el => ({ id: el.id || '', text: el.runs.map(run => typeof run === 'string' ? run : run.t).join('') }));
}

function checkLayoutReview({ project, meta, slides, selection, phase = process.env.LAYOUT_REVIEW_PHASE || 'final' }) {
  if (!Object.hasOwn(meta, 'layoutReview')) return { status: 'legacy', required: false };
  if (!object(meta.layoutReview) || meta.layoutReview.required !== true) fail('layoutReview.required: must be true for initialized projects');
  if (!['final', 'options'].includes(phase)) fail('LAYOUT_REVIEW_PHASE: use final (default) or options');
  if (Object.hasOwn(meta.layoutReview, 'referenceChoice') && meta.layoutReview.referenceChoice !== true)
    fail('layoutReview.referenceChoice: expected true');
  if (meta.layoutReview.referenceChoice === true) selection ??= checkReferences(project, meta.layoutReview);
  if (selection && Array.isArray(slides)) {
    const blocks = [];
    slides.forEach((slide, i) => {
      for (const el of slideTexts(slide)) blocks.push([`slide ${i + 1} ${el.id || 'text'}`, el.text]);
    });
    checkCopy(blocks);
  }
  if (phase === 'options') return { status: 'pending', required: true, phase: 'options' };
  const { manifest, decision, units } = checkBoard(project, meta.layoutReview, selection);
  if (!Array.isArray(slides)) fail('slides: expected an array');
  const covered = new Set();
  slides.forEach((slide, i) => {
    // PPTX visibility and serialized numbering use the actual array position.
    // A caller-supplied slide.n must never exempt a different visible slide.
    const n = i + 1;
    if (slide.hidden || (meta.hidden || []).includes(n)) return;
    const choice = slide.layoutChoice;
    if (!object(choice) || !units.has(choice.unitId) || decision.choices[choice.unitId] !== choice.variantId)
      fail(`slide ${n} layoutChoice: missing, unknown, or different from the user's choice`);
    if (manifest.referenceHash) {
      const texts = slideTexts(slide);
      const titles = texts.filter(el => /-title$/.test(el.id));
      const normalize = value => value.normalize('NFKC').toLowerCase().replace(/\s+/gu, ' ').trim();
      const visible = (titles.length ? titles : texts).map(el => el.text).join(' ');
      const unit = units.get(choice.unitId);
      if (!normalize(visible).includes(normalize(unit.title)))
        fail(`slide ${n}: visible title differs from the title reviewed by the user`);
      const variant = unit.variants.get(choice.variantId);
      // Older boards store only the canonical unit copy, with or without the title.
      const canonical = normalize(unit.text).startsWith(normalize(unit.title)) ? unit.text : unit.title + ' ' + unit.text;
      const expected = variant.visibleCopy ?? canonical;
      const copy = value => value.normalize('NFC').replace(/\s+/gu, ' ').trim();
      if (copy(texts.map(el => el.text).join(' ')) !== copy(expected))
        fail(`slide ${n}: final body text differs from the approved variant; rebuild the board after editing copy`);
    }
    if (covered.has(choice.unitId)) fail(`layoutChoice coverage: unit ${choice.unitId} must appear exactly once`);
    covered.add(choice.unitId);
  });
  if (covered.size !== units.size) fail('layoutChoice coverage: visible slides must cover every unit exactly once');
  return { status: 'approved', required: true, phase: 'final', boardId: manifest.boardId,
    manifestHash: decision.manifestHash, contentHash: manifest.contentHash, libraryHash: manifest.libraryHash, units: units.size };
}

function draftFile(file, review) {
  if (review.status !== 'pending') return file;
  return file.replace(/(?:_DRAFT-layout-options)?\.pptx$/i, '_DRAFT-layout-options.pptx');
}

module.exports = { checkReferences, checkLayoutReview, draftFile };

if (require.main === module) {
  try {
    const [command, dir, ...extra] = process.argv.slice(2);
    if (command === 'copy') {
      checkCopy(JSON.parse(fs.readFileSync(0, 'utf8')));
      console.log(JSON.stringify({status:'passed'}));
      return;
    }
    if (command === 'references' && dir && !extra.length) {
      const project = fs.realpathSync(dir);
      const config = fs.existsSync(path.join(project, 'deck.json')) ? readJson(path.join(project, 'deck.json'), 'deck.json').layoutReview : {};
      console.log(JSON.stringify(checkReferences(project, config)));
      return;
    }
    if (command !== 'check' || !dir || extra.length) fail('usage: node layout-review.js check <project>');
    const project = fs.realpathSync(dir);
    const meta = readJson(fileInside(project, 'deck.json', 'deck.json'), 'deck.json');
    if (Object.hasOwn(meta, 'layoutReview')) {
      for (const out of ['out', 'out-light']) {
        const html = path.join(project, out, 'deck.html');
        if (fs.existsSync(html) && /<meta\s+name="layout-review-status"\s+content="pending"\s*\/?\s*>/i.test(fs.readFileSync(html, 'utf8')))
          fail(`${out}/deck.html: pending options build; final build required`);
      }
    }
    const slidesFile = path.join(project, 'out/slides.json');
    const slides = fs.existsSync(slidesFile) ? JSON.parse(fs.readFileSync(slidesFile, 'utf8')) : [];
    const result = checkLayoutReview({ project, meta, slides, phase: 'final' });
    console.log(JSON.stringify(result));
  } catch (error) {
    console.log(JSON.stringify({ status: 'failed', error: error.message }));
    process.exitCode = 1;
  }
}
