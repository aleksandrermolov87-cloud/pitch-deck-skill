// Shared entry point for the starter, archived projects and the installed report CLI.
// CLI: node layout-review.js check <project> — JSON result, nonzero for pending/invalid.
// A JSON choiceSource claim is checked, not a cryptographic proof of human identity.
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const os = require('os');
const { spawnSync } = require('child_process');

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

// Editable slide scripts belong only to old projects without a review and stock QA.
const reviewArtifacts = [
  'data/reference-offer.json', 'data/reference-choice.json', 'out/reference-options.html',
  'out/choice-site/manifest.json', 'out/native-export.json',
];

function requiresNative(project, meta) {
  return Object.hasOwn(meta, 'layoutReview') || reviewArtifacts.some(file => fs.existsSync(path.join(project, file)));
}

function projectMeta(project) {
  return fs.existsSync(path.join(project, 'deck.json'))
    ? readJson(fileInside(project, 'deck.json', 'deck.json'), 'deck.json') : {};
}

function configOf(meta) {
  const config = meta.layoutReview ?? {};
  if (!object(config)) fail('layoutReview: expected an object');
  return config;
}

// new_deck.sh records the installation used to create the project. Detached copies
// can use a standard installation or point PITCH_SKILL at a compatible checkout.
const starterInstallation = null;

function bindInstallation(source, root) {
  return source.replace('const starterInstallation = null;', () => 'const starterInstallation = ' + JSON.stringify(root) + ';');
}

function migrate(project) {
  // Check known engine bytes, never execute a project's code or overwrite its custom engine.
  const legacy = {
    'build.js': 'aa75bb5eafc40274208ad98f4e77a6d415876d67ec0a15cb7156346a6cff25ff',
    'layout-review.js': '4c9fb0fa62d8aa2e15dcfc25b52584e6aad92a85e33ba8dc64c13db46d48430e',
  };
  if (!Object.keys(legacy).some(name => fs.existsSync(path.join(project, name)))) return { status: 'absent' };
  const root = path.resolve(__dirname, '../..');
  if (path.basename(__dirname) !== 'deck-starter' || !fs.existsSync(path.join(root, 'scripts/layout_review.py')))
    fail('migrate: use the installed templates/deck-starter/layout-review.js');
  const pending = new Map();
  for (const [name, oldHash] of Object.entries(legacy)) {
    const file = path.join(project, name);
    const original = fs.readFileSync(path.join(__dirname, name), 'utf8');
    // A project may have been created by another 1.18 installation.
    const normalize = value => name === 'layout-review.js'
      ? value.replace(/^const starterInstallation = (?:"(?:[^"\\]|\\.)*"|null);$/m, 'const starterInstallation = null;') : value;
    if (fs.existsSync(file) && fs.lstatSync(file).isFile()) {
      const current = fs.readFileSync(file, 'utf8');
      if (normalize(current) === normalize(original)) {
        // Calling the installed CLI binds a detached stock starter to that installation.
        if (name === 'layout-review.js' && fs.realpathSync(file) !== fs.realpathSync(path.join(__dirname, name))) {
          const bound = bindInstallation(original, root);
          if (current !== bound) pending.set(name, bound);
        }
        continue;
      }
      if (digest(current) === oldHash) {
        pending.set(name, name === 'layout-review.js' ? bindInstallation(original, root) : original);
        continue;
      }
    }
    return { status: 'custom', message: 'Custom or older build scripts preserved. Use layout_review.py export for the native PowerPoint.' };
  }
  if (!pending.size) return { status: 'current' };
  const tmp = fs.mkdtempSync(path.join(project, '.pitch-engine-'));
  try {
    for (const [name, source] of pending) fs.writeFileSync(path.join(tmp, name), source);
    // Install the gate before the builder. Both replacements use atomic renames.
    for (const name of ['layout-review.js', 'build.js']) {
      if (pending.has(name)) fs.renameSync(path.join(tmp, name), path.join(project, name));
    }
  } finally { fs.rmSync(tmp, { recursive: true, force: true }); }
  return { status: pending.has('build.js') ? 'migrated' : 'current' };
}

function runtime() {
  const candidates = [];
  if (process.env.PITCH_SKILL) {
    if (!path.isAbsolute(process.env.PITCH_SKILL)) fail('PITCH_SKILL: expected an absolute skill installation path');
    candidates.push(process.env.PITCH_SKILL);
  } else {
    // When the report calls the installed gate, use the same release as the report.
    if (path.basename(__dirname) === 'deck-starter' && path.basename(path.dirname(__dirname)) === 'templates')
      candidates.push(path.resolve(__dirname, '../..'));
    if (starterInstallation) candidates.push(starterInstallation);
    for (const home of ['.agents', '.codex', '.claude', '.zcode'])
      candidates.push(path.join(os.homedir(), home, 'skills', 'pitch-deck-skill'));
  }
  for (const root of candidates) {
    const cli = path.join(root, 'scripts/layout_review.py'), python = path.join(root, '.venv/bin/python');
    if (!fs.existsSync(cli) || !fs.existsSync(path.join(root, 'scripts/native_pages.py')) ||
        !fs.existsSync(path.join(root, 'reference/curated-library/catalog.json'))) continue;
    try { fs.accessSync(python, fs.constants.X_OK); } catch { continue; }
    return { python, cli };
  }
  fail('install pitch-deck-skill 1.18 or newer, run scripts/setup.sh, or set PITCH_SKILL to its installed directory');
}

function nativeCommand(project, config, command, flags) {
  const manifest = fileInside(project, config.manifest || 'out/choice-site/manifest.json', 'board manifest');
  if (path.basename(manifest) !== 'manifest.json') fail('board manifest: expected manifest.json');
  const board = readJson(manifest, 'board manifest');
  if (config.contentFile && config.contentFile !== board.contentFile)
    fail('board contentFile differs from deck.json; build the board using the current source');
  const decision = fileInside(project, config.decision || 'out/choice-site/choices.json', 'decision');
  const { python, cli } = runtime();
  const result = spawnSync(python, ['-I', cli, command, path.dirname(manifest), '--project', project, '--decision', decision, ...flags],
    { cwd: project, encoding: 'utf8' });
  if (result.error) fail(result.error.message);
  if (result.status !== 0) fail((result.stderr || result.stdout || 'native layout command failed').trim());
  return JSON.parse(result.stdout);
}

function buildNative(project, meta) {
  const config = configOf(meta);
  checkReferences(project, config);
  if ((process.env.LAYOUT_REVIEW_PHASE || 'final') !== 'final')
    fail('build layout options with layout_review.py build after choosing the references');
  if (process.env.ONLY)
    fail('ONLY: open the individual approved page in the choice board; node build.js exports the full decision');
  const theme = process.env.THEME || 'source';
  if (!['source', 'dark', 'light'].includes(theme)) fail('THEME: use source, light or dark');
  if (process.env.THEME || process.env.BOTH_THEMES)
    console.error('The approved original page styling is preserved in each named export.');
  const suffix = theme === 'light' ? '_светлая' : (process.env.BOTH_THEMES ? '_темная' : '');
  if (!nonempty(meta.name) || path.basename(meta.name) !== meta.name || meta.name.includes('\\')) fail('deck.name: expected a filename');
  const file = path.resolve(process.env.OUTFILE || path.join(project, '..', meta.name + suffix + '.pptx'));
  if (!/\.pptx$/i.test(file)) fail('OUTFILE: expected .pptx');
  nativeCommand(project, config, 'export', ['--out', file]);
  const result = nativeCommand(project, config, 'check', ['--exported']);
  console.log('ok', file, `${result.units} слайдов`);
}

function checkLayoutReview({ project, meta, phase = process.env.LAYOUT_REVIEW_PHASE || 'final' }) {
  // A copied 1.17 build.js can still import this API. Never approve its authored geometry.
  if (requiresNative(project, meta)) fail('use the current build.js or layout_review.py export for source-page layouts');
  if (phase === 'options' || meta.testFixture === 'stock-demo')
    return { status: 'pending', required: true, phase: 'options' };
  return { status: 'legacy', required: false };
}

function draftFile(file, review) {
  if (review.status !== 'pending') return file;
  return file.replace(/(?:_DRAFT-layout-options)?\.pptx$/i, '_DRAFT-layout-options.pptx');
}

module.exports = { checkReferences, requiresNative, buildNative, checkLayoutReview, draftFile };

if (require.main === module) {
  try {
    const [command, dir, ...extra] = process.argv.slice(2);
    if (command === 'copy') {
      checkCopy(JSON.parse(fs.readFileSync(0, 'utf8')));
      console.log(JSON.stringify({status:'passed'}));
      return;
    }
    if (command === 'migrate' && dir && !extra.length) {
      console.log(JSON.stringify(migrate(fs.realpathSync(dir))));
      return;
    }
    if (command === 'references' && dir && !extra.length) {
      const project = fs.realpathSync(dir);
      const config = configOf(projectMeta(project));
      console.log(JSON.stringify(checkReferences(project, config)));
      return;
    }
    if (command === 'export-pdf' && dir && extra.length >= 1 && extra.length <= 2) {
      const project = fs.realpathSync(dir);
      const file = path.resolve(extra[0]);
      const meta = projectMeta(project);
      if (!requiresNative(project, meta)) {
        console.log('legacy');
        return;
      }
      if (!/\.pdf$/i.test(file) || (extra[1] && extra[1] !== '--overwrite')) fail('export-pdf: expected OUTPUT.pdf [--overwrite]');
      const config = configOf(meta);
      checkReferences(project, config);
      nativeCommand(project, config, 'check', ['--exported']);
      const flags = ['--out', file];
      if (!extra[1]) flags.push('--no-overwrite');
      nativeCommand(project, config, 'export', flags);
      console.log(file);
      return;
    }
    if (!['check', 'component-options', 'workflow'].includes(command) || !dir || extra.length)
      fail('usage: node layout-review.js check <project>');
    const project = fs.realpathSync(dir);
    const meta = projectMeta(project);
    if (requiresNative(project, meta)) {
      const config = configOf(meta);
      checkReferences(project, config);
      if (command === 'workflow') { console.log(JSON.stringify({ status: 'native' })); return; }
      if (command === 'component-options') fail('use layout_review.py build for options from the selected reference pages');
      console.log(JSON.stringify(nativeCommand(project, config, 'check', ['--exported'])));
    } else {
      if (command === 'check' && meta.testFixture === 'stock-demo') fail('pending stock QA draft');
      console.log(JSON.stringify({ status: 'legacy', required: false }));
    }
  } catch (error) {
    console.log(JSON.stringify({ status: 'failed', error: error.message }));
    process.exitCode = 1;
  }
}
