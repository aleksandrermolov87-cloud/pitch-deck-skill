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

function checkBoard(project, config) {
  for (const field of ['manifest', 'decision', 'contentFile', 'libraryFile'])
    if (!nonempty(config[field])) fail(`layoutReview.${field}: required`);
  const manifestFile = fileInside(project, config.manifest, 'manifest');
  const site = path.dirname(manifestFile);
  const manifest = readJson(manifestFile, 'manifest');
  const decision = readJson(fileInside(project, config.decision, 'decision'), 'decision');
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
    if (!nonempty(unit.title) || !nonempty(unit.text)) fail(`unit ${unit.id}: title and text required`);
    if (!Array.isArray(unit.variants) || unit.variants.length < 3) fail(`unit ${unit.id}: at least three variants required`);
    const variants = new Map(), layouts = new Set(), hashes = new Set(), kinds = new Set();
    for (const variant of unit.variants) {
      if (!object(variant) || !nonempty(variant.id) || variants.has(variant.id)) fail(`unit ${unit.id}: missing or duplicate variant id`);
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
  return { manifest, decision, units };
}

function checkLayoutReview({ project, meta, slides, phase = process.env.LAYOUT_REVIEW_PHASE || 'final' }) {
  if (!Object.hasOwn(meta, 'layoutReview')) return { status: 'legacy', required: false };
  if (!object(meta.layoutReview) || meta.layoutReview.required !== true) fail('layoutReview.required: must be true for initialized projects');
  if (!['final', 'options'].includes(phase)) fail('LAYOUT_REVIEW_PHASE: use final (default) or options');
  if (phase === 'options') return { status: 'pending', required: true, phase: 'options' };
  const { manifest, decision, units } = checkBoard(project, meta.layoutReview);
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

module.exports = { checkLayoutReview, draftFile };

if (require.main === module) {
  try {
    const [command, dir, ...extra] = process.argv.slice(2);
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
