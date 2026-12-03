#!/usr/bin/env node
// Uses an installed Playwright. The exported board has no runtime dependencies.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {pathToFileURL} = require('node:url');
const {execFileSync} = require('node:child_process');
const {chromium} = require('playwright');

const repo = path.resolve(__dirname, '../..');
const venv = path.join(repo, '.venv/bin/python');
const python = process.env.PITCH_PYTHON || (fs.existsSync(venv) ? venv : 'python3');

function setFixturePayload(html, payload) {
  const serialized = JSON.stringify(payload).replaceAll('<', '\\u003c');
  return html.replace(/(<script id="board-data" type="application\/json">)[\s\S]*?(<\/script>)/,
    (_, start, end) => start + serialized + end);
}

(async () => {
  const site = path.resolve(process.argv[2]);
  const screenshots = process.argv[3] && path.resolve(process.argv[3]);
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'choice-browser-'));
  const executable = process.env.LAYOUT_REVIEW_CHROMIUM;
  const browser = await chromium.launch({headless: true, ...(executable ? {executablePath: executable} : {})});
  try {
    const context = await browser.newContext({acceptDownloads: true, viewport: {width: 1440, height: 1100}});
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    const requests = [];
    page.on('request', request => requests.push(request.url()));

    const originals = path.join(temp, 'originals');
    fs.mkdirSync(originals);
    const tool = path.join(repo, 'scripts/layout_review.py');
    const offer = JSON.parse(execFileSync(python, [tool, 'references', originals, 'template-001', 'figma-08']));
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
    const gate = path.join(repo, 'templates/deck-starter/layout-review.js');
    assert.deepEqual(JSON.parse(execFileSync('node', [gate, 'references', originals])).referenceIds, ['figma-08']);

    // The two stages must work from disk, including with a standalone copy of the second site.
    const html = fs.readFileSync(path.join(site, 'index.html'), 'utf8');
    const standalone = path.join(temp, 'standalone.html');
    fs.writeFileSync(standalone, html);
    await page.setViewportSize({width:1440, height:1100});
    await page.goto(pathToFileURL(standalone).href);
    await page.waitForSelector('.variant');
    const payload = JSON.parse(await page.locator('#board-data').textContent());
    const units = payload.manifest.units;
    assert.equal(payload.manifest.schemaVersion, 2);
    assert.deepEqual(units.map(unit => unit.variants.length).sort(), [1, 2], 'fixture covers both counts');
    const flexible = units.find(unit => unit.variants.length === 2);
    const single = units.find(unit => unit.variants.length === 1);
    const flexibleUnit = page.locator('.unit').nth(units.indexOf(flexible));
    const singleUnit = page.locator('.unit').nth(units.indexOf(single));
    const expected = {[flexible.id]: flexible.variants[1].id, [single.id]: single.variants[0].id};
    assert.equal(await page.locator('.unit').count(), 2);
    assert.equal(await page.locator('iframe').count(), 0, 'v2 displays native images only');
    assert.equal(await page.locator('input[type=radio]:checked').count(), 0, 'no preselection');
    assert.equal(await page.locator('#export-button').isDisabled(), true);

    for (const [index, unit] of units.entries()) {
      const section = page.locator('.unit').nth(index);
      assert.equal(await section.locator('h2').textContent(), unit.title);
      for (const [position, variant] of unit.variants.entries()) {
        const card = section.locator('.variant').nth(position);
        assert.equal(await card.locator('input[type=radio]').inputValue(), variant.id);
        assert.equal(await card.locator('.variant-label').evaluate(label => label.firstChild.textContent), variant.label);
        const metadata = await card.locator('.variant-kind').textContent();
        assert.ok(metadata.includes(variant.id));
        if (Number.isInteger(variant.sourcePage)) assert.ok(metadata.includes(`стр. ${variant.sourcePage}`));
        assert.deepEqual(await card.locator('figcaption').allTextContents(), ['Исходная страница', 'Слайд с вашим текстом']);
        const paths = [variant.originalImage, variant.previewImage];
        // Verify the visible image and its full-size link reference the correct, complete native image.
        for (const [imageIndex, file] of paths.entries()) {
          const image = card.locator('.image-panel img').nth(imageIndex);
          const actualData = await image.evaluate(async img => {
            await img.decode();
            const link = img.closest('a');
            if (link.href !== img.src || link.target !== '_blank' || !img.naturalWidth) return null;
            const blob = await (await fetch(link.href)).blob();
            return await new Promise(resolve => {
              const reader = new FileReader();
              reader.onload = () => resolve(reader.result);
              reader.readAsDataURL(blob);
            });
          });
          assert.equal(actualData, payload.images[file], file);
        }
      }
    }
    for (const link of await flexibleUnit.locator('.variant').first().getByRole('link', {name: /Открыть в полном размере/}).all()) {
      const popup = context.waitForEvent('page');
      await link.click();
      const fullSize = await popup;
      await fullSize.locator('img').waitFor();
      assert.equal(await fullSize.locator('img').evaluate(async img => {await img.decode(); return img.naturalWidth > 0;}), true);
      await fullSize.close();
    }

    // One available option still requires an explicit user choice.
    await flexibleUnit.locator('input[type=radio]').first().focus();
    await page.keyboard.press('Space');
    assert.equal(await page.locator('input[type=radio]:checked').count(), 1);
    assert.equal(await page.locator('#export-button').isDisabled(), true);
    await page.keyboard.press('ArrowRight');
    assert.equal(await flexibleUnit.locator('input:checked').inputValue(), expected[flexible.id]);
    await singleUnit.locator('input[type=radio]').check();
    const comment = 'Сохраняем крупное число и весь текст.';
    await flexibleUnit.locator('textarea').fill(comment);
    assert.equal(await page.locator('#export-button').isEnabled(), true);
    await page.reload();
    assert.equal(await page.locator('input:checked').count(), 2, 'board-specific persistence');
    assert.equal(await flexibleUnit.locator('textarea').inputValue(), comment);
    const downloadPromise = page.waitForEvent('download');
    await page.locator('#export-button').click();
    const exported = JSON.parse(fs.readFileSync(await (await downloadPromise).path(), 'utf8'));
    assert.equal(exported.choiceSource, 'user');
    assert.deepEqual(exported.choices, expected);
    assert.equal(exported.comments[flexible.id], comment);
    fs.writeFileSync(path.join(site, 'browser-test-choices.json'), JSON.stringify(exported, null, 2));
    await page.locator('#reset-button').click();
    assert.equal(await page.locator('input:checked').count(), 0);
    assert.equal(await page.locator('#export-button').isDisabled(), true);
    async function importDecision(value) {
      await page.locator('#import-file').setInputFiles({name: 'choices.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(value))});
      await page.waitForFunction(() => document.getElementById('import-file').files.length === 0);
    }
    await importDecision(exported);
    assert.match(await page.locator('#notice').textContent(), /импортировано/);
    assert.equal(await page.locator('input:checked').count(), 2);
    for (const mutate of [d => {d.manifestHash = '0'.repeat(64);}, d => {delete d.choices[single.id];},
                          d => {d.choices[flexible.id] = 'unknown';}, d => {d.choiceSource = 'agent';}]) {
      const invalid = structuredClone(exported);
      mutate(invalid);
      await importDecision(invalid);
      assert.match(await page.locator('#notice').textContent(), /Импорт не выполнен/);
      assert.equal(await page.locator('input:checked').count(), 2);
      assert.equal(await flexibleUnit.locator('input:checked').inputValue(), expected[flexible.id]);
    }

    await page.locator('#reset-button').click();
    await page.evaluate(value => {
      localStorage.clear();
      localStorage.setItem('layout-choice:other-board', JSON.stringify(value));
    }, exported);
    await page.reload();
    assert.equal(await page.locator('input:checked').count(), 0);
    if (screenshots) fs.mkdirSync(screenshots, {recursive: true});
    for (const [name, width] of [['desktop', 1440], ['mobile', 390]]) {
      await page.setViewportSize({width, height: 1000});
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true, `no overflow at ${width}`);
      const panels = page.locator('.comparison').first().locator('.image-panel');
      const original = await panels.nth(0).boundingBox();
      const render = await panels.nth(1).boundingBox();
      assert.ok(name === 'desktop' ? render.x >= original.x + original.width : render.y >= original.y + original.height);
      if (screenshots) {
        await page.evaluate(() => window.scrollTo(0, 0));
        await page.screenshot({path: path.join(screenshots, `${name}.png`)});
        await page.locator('.variant').first().screenshot({path: path.join(screenshots, `${name}-comparison.png`)});
      }
    }

    // An uploaded page is fully identified by its variant, independently of the bundled library.
    const extended = structuredClone(payload);
    const third = {...flexible.variants[0], id: 'provided-9', label: '09. Структура затрат', kind: 'provided',
      sourcePage: 9, sourceIds: ['provided-9'], preview: 'ignored.html'};
    const originalOnly = extended.manifest.units[units.indexOf(single)];
    originalOnly.text = '';
    originalOnly.originalOnly = true;
    extended.previews = {'ignored.html': '<p>Unexpected HTML preview</p>'};
    extended.manifest.units[units.indexOf(flexible)].variants.push(third);
    fs.writeFileSync(standalone, setFixturePayload(html, extended));
    await page.reload();
    const provided = flexibleUnit.locator('.variant').nth(2);
    assert.equal(await singleUnit.locator('details').count(), 0, 'no empty copy panel for unchanged originals');
    assert.equal(await singleUnit.locator('figcaption').last().textContent(), 'Слайд для презентации');
    assert.equal(await flexibleUnit.locator('input[type=radio]').count(), 3);
    assert.equal(await provided.locator('.variant-label').evaluate(label => label.firstChild.textContent), third.label);
    assert.equal(await provided.locator('.variant-kind').textContent(), 'Загруженная страница · provided-9 · стр. 9');
    assert.equal(await provided.locator('.image-panel img').count(), 2);
    assert.equal(await page.locator('iframe').count(), 0);
    await provided.locator('input').check();
    assert.equal(await provided.locator('input').isChecked(), true);

    // Old manifests are still viewable. A sandbox keeps their HTML previews isolated.
    const archived = structuredClone(payload);
    archived.manifest.schemaVersion = 1;
    archived.manifest.boardId = 'archived-board';
    archived.manifest.units = [{...single, variants: [{id: 'axis', label: 'Ось', kind: 'library',
      sourceIds: [single.variants[0].id], preview: 'old.html'}]}];
    archived.previews = {'old.html': '<p>Архивный слайд</p>'};
    fs.writeFileSync(standalone, setFixturePayload(html, archived));
    await page.reload();
    assert.equal(await page.locator('iframe[sandbox=""]').count(), 1);
    assert.equal(await page.frameLocator('iframe').locator('p').textContent(), 'Архивный слайд');
    assert.equal(await page.locator('.variant input').isDisabled(), true);
    assert.equal(await page.locator('#export-button').isVisible(), false);
    assert.deepEqual(requests.filter(url => /^https?:/.test(url)), [], 'standalone offline board');
    assert.deepEqual(errors, []);
    await context.close();
    console.log('PASS: offline original and native-render comparison, 1/2/3 options, user choices, keyboard, full-size images, persistence, download/import, archived board, desktop/mobile');
  } finally {
    await browser.close();
    fs.rmSync(temp, {recursive:true, force:true});
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
