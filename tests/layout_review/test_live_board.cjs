#!/usr/bin/env node
// Start a disposable two-stage review and complete each choice in a real browser.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const readline = require('node:readline');
const {execFileSync, spawn} = require('node:child_process');
const {once} = require('node:events');
const {chromium} = require('playwright');

const repo = path.resolve(__dirname, '../..');
const python = process.env.PITCH_PYTHON || path.join(repo, '.venv/bin/python');
const cli = path.join(repo, 'scripts/layout_review.py');
const root = fs.mkdtempSync(path.join(os.tmpdir(), 'pitch-review-live-'));
const inProject = (...parts) => path.join(root, ...parts);
const json = file => JSON.parse(fs.readFileSync(file, 'utf8'));

(async () => {
  let server, browser, stopped;
  try {
    execFileSync(python, ['-c', "from make_fixture import make; import sys; make(sys.argv[1], render=False)", root],
      {cwd:path.join(repo, 'tests/layout_review')});
    const receipt = inProject('data', 'reference-choice.json');
    fs.unlinkSync(receipt); // The fixture only supplies copy and options. Both choices come from the browser.
    const expectedFile = inProject('out', 'Готовая презентация.pptx');
    const urlFile = inProject('url.txt');
    server = spawn(python, ['-I', cli, 'serve', root, '--port', '0', '--out', expectedFile, '--url-file', urlFile],
      {stdio:['ignore', 'pipe', 'pipe']});
    const lines = readline.createInterface({input:server.stdout});
    let stderr = '';
    server.stderr.on('data', chunk => {stderr += chunk;});
    stopped = once(server, 'exit');
    const url = await Promise.race([
      once(lines, 'line', {signal:AbortSignal.timeout(20000)}).then(([line]) => JSON.parse(line).url),
      stopped.then(([code]) => {throw Error('Local server exited ' + code + ' ' + stderr);}),
    ]);
    lines.close();
    assert.equal(fs.readFileSync(urlFile, 'utf8').trim(), url);
    const origin = new URL(url).origin;
    assert.equal(new URL(url).hostname, '127.0.0.1');
    const launch = process.env.LAYOUT_REVIEW_CHROMIUM ? {executablePath:process.env.LAYOUT_REVIEW_CHROMIUM} : {};
    browser = await chromium.launch(launch);
    const page = await browser.newPage({acceptDownloads:true});
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));

    assert.equal((await page.request.get(origin + '/')).status(), 404, 'session-specific URL');
    assert.equal((await page.request.get(url + 'data/source.md')).status(), 404, 'project files stay private');
    for (const headers of [{Origin:'https://example.test'}, {Origin:origin, Host:'example.test'}, {}]) {
      const response = await page.request.post(url + 'submit-references', {headers, data:{}});
      assert.equal(response.status(), 403, 'only a same-origin request may commit a choice');
    }
    await page.goto(url);
    const submit = page.getByRole('button', {name:'Подтвердить выбор референсов'});
    assert.equal(await submit.isDisabled(), true);
    for (const id of ['template-097', 'figma-08']) await page.locator('input[value="' + id + '"]').check();
    await submit.click();
    await page.getByRole('heading', {name:'Выбор референсов сохранён'}).waitFor();
    assert.deepEqual(json(receipt).referenceIds, ['template-097','figma-08']);
    const unchanged = fs.readFileSync(receipt, 'utf8');
    assert.equal((await page.request.post(url + 'submit-references',
      {headers:{Origin:origin}, data:{...json(receipt), referenceIds:['unknown']}})).status(), 409);
    assert.equal(fs.readFileSync(receipt, 'utf8'), unchanged);
    assert.equal((await (await page.request.get(url + 'state')).json()).phase, 'waiting');

    const site = inProject('out', 'choice-site');
    execFileSync(python, ['-I', cli, 'build', inProject('layout-spec.json'), '--out', site]);
    const sections = page.locator('.unit');
    await sections.first().waitFor({timeout:20000}); // The same waiting tab picks up the newly-built board.
    assert.equal(await page.locator('input:checked').count(), 0);
    const finish = page.getByRole('button', {name:'Подтвердить и скачать PowerPoint'});
    assert.equal(await finish.isDisabled(), true);
    await sections.nth(0).locator('input[value="figma-08"]').check();
    await sections.nth(1).locator('input[value="template-097"]').check();
    await sections.nth(0).locator('textarea').fill('Согласовано');
    const downloadEvent = page.waitForEvent('download', {timeout:60000});
    // Cancelled downloads also abandon this wait. The HTTP response reports the actionable error.
    downloadEvent.catch(() => {});
    const responseEvent = page.waitForResponse(response => response.url() === url + 'export', {timeout:60000});
    await finish.click();
    const response = await responseEvent;
    if (!response.ok()) throw Error('PowerPoint export failed: ' + await response.text());
    const download = await downloadEvent;
    assert.equal(download.suggestedFilename(), path.basename(expectedFile));
    assert.deepEqual(fs.readFileSync(await download.path()), fs.readFileSync(expectedFile));
    const decisionPath = path.join(site, 'choices.json');
    const selected = json(decisionPath);
    assert.deepEqual(selected.choices, {results:'figma-08',next:'template-097'});
    assert.equal(selected.comments.results, 'Согласовано');
    const rejected = await page.request.post(url + 'export', {headers:{Origin:origin},
      data:{...selected, manifestHash:'0'.repeat(64)}});
    assert.equal(rejected.status(), 409);
    assert.deepEqual(json(decisionPath), selected, 'a stale page cannot replace the last successful choice');
    const checked = JSON.parse(execFileSync(python, ['-I', cli, 'check', site, '--decision', decisionPath, '--project', root, '--exported']));
    assert.equal(checked.status, 'approved');
    assert.equal(checked.units, 2);
    assert.deepEqual(errors, []);
    console.log('PASS: loopback reference confirmation → automatically loaded native board → verified PPTX download and persisted choices');
  } finally {
    if (browser) await browser.close();
    if (server && server.exitCode === null && !server.signalCode) server.kill();
    if (stopped) await stopped;
    fs.rmSync(root, {recursive:true, force:true});
  }
})().catch(error => {console.error(error); process.exitCode = 1;});
