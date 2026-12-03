#!/usr/bin/env node
// Uses an already-available Playwright installation only; the board has no npm runtime dependencies.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {pathToFileURL} = require('node:url');
const {execFileSync} = require('node:child_process');
const {chromium} = require('playwright');

(async () => {
  const site = path.resolve(process.argv[2]);
  const screenshots = process.argv[3] && path.resolve(process.argv[3]);
  const executable = process.env.LAYOUT_REVIEW_CHROMIUM;
  const browser = await chromium.launch({headless: true, ...(executable ? {executablePath: executable} : {})});
  try {
    const context = await browser.newContext({acceptDownloads: true, viewport: {width: 1440, height: 1100}});
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    const requests = [];
    page.on('request', request => requests.push(request.url()));
    const originals = fs.mkdtempSync(path.join(path.dirname(site), 'originals-'));
    const tool = path.resolve(__dirname, '../../scripts/layout_review.py');
    const offer = JSON.parse(execFileSync('python3', [tool, 'references', originals, 'template-001', 'figma-08']));
    await page.goto(pathToFileURL(offer.site).href);
    assert.equal(await page.locator('input:checked').count(), 0);
    assert.equal(await page.locator('button').isDisabled(), true);
    assert.equal(await page.locator('img').evaluateAll(imgs => imgs.filter(i => i.complete && i.naturalWidth > 0).length), 2);
    await page.setViewportSize({width:390, height:844});
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    await page.locator('input[value="figma-08"]').check();
    const referenceDownload = page.waitForEvent('download');
    await page.locator('button').click();
    await (await referenceDownload).saveAs(path.join(originals, 'data/reference-choice.json'));
    const gate = path.resolve(__dirname, '../../templates/deck-starter/layout-review.js');
    assert.deepEqual(JSON.parse(execFileSync('node', [gate, 'references', originals])).referenceIds, ['figma-08']);
    await page.setViewportSize({width:1440, height:1100});
    await page.goto(pathToFileURL(path.join(site, 'index.html')).href);
    await page.waitForSelector('.variant');
    const unitCount = await page.locator('.unit').count();
    assert.equal(unitCount, 2, 'run this test with the disposable make_fixture.py board');
    assert.equal(await page.locator('input[type=radio]:checked').count(), 0, 'no preselection');
    assert.equal(await page.locator('#export-button').isDisabled(), true, 'export disabled while incomplete');
    assert.equal(await page.locator('iframe[sandbox=""]').count(), 6, 'actual previews isolated without permissions');
    for (const frame of page.frames().slice(1)) {
      assert.match(await frame.locator('body').innerText(), /Доход|Запуск/);
    }
    // Keyboard selection uses native radio behavior, and choosing one unit leaves export disabled.
    await page.locator('.unit').nth(0).locator('input[type=radio]').first().focus();
    await page.keyboard.press('Space');
    assert.equal(await page.locator('input[type=radio]:checked').count(), 1);
    assert.equal(await page.locator('#export-button').isDisabled(), true);
    await page.keyboard.press('ArrowRight');
    assert.equal(await page.locator('.unit').first().locator('input[type=radio]:checked').inputValue(), 'editorial');
    await page.locator('.unit').nth(1).locator('input[type=radio]').nth(2).check();
    await page.locator('textarea').first().fill('Сохраняем крупное число и весь текст.');
    assert.equal(await page.locator('#export-button').isEnabled(), true);
    await page.reload();
    assert.equal(await page.locator('input[type=radio]:checked').count(), 2, 'board-specific persistence');
    assert.equal(await page.locator('textarea').first().inputValue(), 'Сохраняем крупное число и весь текст.');
    const downloadPromise = page.waitForEvent('download');
    await page.locator('#export-button').click();
    const download = await downloadPromise;
    const exported = JSON.parse(fs.readFileSync(await download.path(), 'utf8'));
    assert.equal(exported.choiceSource, 'user');
    assert.deepEqual(exported.choices, {results: 'editorial', next: 'split'});
    assert.equal(exported.comments.results, 'Сохраняем крупное число и весь текст.');
    fs.writeFileSync(path.join(site, 'browser-test-choices.json'), JSON.stringify(exported, null, 2));
    await page.locator('#reset-button').click();
    assert.equal(await page.locator('input[type=radio]:checked').count(), 0);
    assert.equal(await page.locator('#export-button').isDisabled(), true);
    await page.locator('#import-file').setInputFiles({name: 'choices.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(exported))});
    await page.waitForFunction(() => document.getElementById('notice').textContent.includes('импортировано'));
    assert.equal(await page.locator('input[type=radio]:checked').count(), 2);
    // Invalid imports must preserve the real prior choice instead of partially mutating state.
    for (const mutate of [d => {d.manifestHash = '0'.repeat(64);}, d => {delete d.choices.next;},
                          d => {d.choices.results = 'unknown';}, d => {d.choiceSource = 'agent';}]) {
      const invalid = structuredClone(exported); mutate(invalid);
      await page.locator('#import-file').setInputFiles({name: 'invalid.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(invalid))});
      await page.waitForFunction(() => document.getElementById('notice').textContent.includes('Импорт не выполнен'));
      assert.equal(await page.locator('input[type=radio]:checked').count(), 2);
      assert.equal(await page.locator('.unit').first().locator('input[type=radio]:checked').inputValue(), 'editorial');
    }
    // A foreign board's storage entry never preselects this board.
    await page.locator('#reset-button').click();
    await page.evaluate(value => {localStorage.clear(); localStorage.setItem('layout-choice:other-board', JSON.stringify(value));}, exported);
    await page.reload();
    assert.equal(await page.locator('input[type=radio]:checked').count(), 0);
    // Offline content works without a server or any fetch dependency.
    assert.deepEqual(requests.filter(url => /^https?:/.test(url)), []);
    if (screenshots) fs.mkdirSync(screenshots, {recursive: true});
    for (const [name, width] of [['desktop', 1440], ['mobile', 390]]) {
      await page.setViewportSize({width, height: 1000});
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), true, `no horizontal overflow at ${width}`);
      for (const frame of page.frames().slice(1)) {
        assert.match(await frame.locator('body').innerText(), /Доход|Запуск/, `all previews render at ${width}`);
      }
      // Force offscreen iframe surfaces to paint before a full-page capture.
      for (const preview of await page.locator('.preview-wrap').all()) {
        await preview.scrollIntoViewIfNeeded();
        if (screenshots) await preview.screenshot({path: path.join(screenshots, `${name}-preview-${await preview.evaluate(el => [...document.querySelectorAll('.preview-wrap')].indexOf(el))}.png`)});
      }
      await page.evaluate(() => window.scrollTo(0, 0));
      if (screenshots) await page.screenshot({path: path.join(screenshots, `${name}.png`), fullPage: true});
    }
    // Exercise the optional image branch with a real screenshot of its prepared HTML.
    const project = path.resolve(site, '../..');
    const specPath = path.join(project, 'layout-spec.json');
    const spec = JSON.parse(fs.readFileSync(specPath, 'utf8'));
    const imagePage = await context.newPage();
    await imagePage.setViewportSize({width: 1280, height: 720});
    await imagePage.goto(pathToFileURL(path.join(project, spec.units[0].variants[0].preview)).href);
    await imagePage.screenshot({path: path.join(project, 'prepared/results-axis.png')});
    await imagePage.close();
    spec.units[0].variants[0].previewImage = 'prepared/results-axis.png';
    fs.writeFileSync(specPath, JSON.stringify(spec));
    execFileSync('python3', [path.resolve(__dirname, '../../scripts/layout_review.py'), 'build', specPath, '--out', site, '--library', path.join(project, 'library.json')]);
    await page.reload();
    await page.waitForSelector('.preview-image');
    assert.equal(await page.locator('input[type=radio]:checked').count(), 0, 'image addition creates a new board');
    assert.equal(await page.locator('iframe').count(), 5);
    assert.equal(await page.locator('.preview-image').evaluate(img => img.complete && img.naturalWidth === 1280), true);
    assert.equal(await page.getByRole('link', {name: 'Открыть HTML варианта'}).count(), 1);
    if (screenshots) await page.screenshot({path: path.join(screenshots, 'mobile-image.png'), fullPage: true});
    assert.deepEqual(errors, []);
    await context.close();
    console.log('PASS: no preselection; keyboard; complete export; portable import; tamper rejection; persistence; offline previews; actual-render image; desktop/mobile');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
