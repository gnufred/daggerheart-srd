#!/usr/bin/env node
// Exercise the real local file with Chromium's browser automation protocol.
// This uses only Node's built-ins and an installed Chromium-compatible browser.
const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const { existsSync, mkdtempSync, mkdirSync, readFileSync, rmSync, writeFileSync } = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { StringDecoder } = require('node:string_decoder');
const { pathToFileURL } = require('node:url');

const repo = path.resolve(__dirname, '..');
const chrome = process.env.CHROME_BIN;
if (!chrome) {
  console.error('Set CHROME_BIN to an installed Chromium or Chrome executable.');
  process.exit(1);
}
const reader = path.resolve(process.argv[2] || path.join(repo, 'daggerheart-srd-2.0.html'));
const screenshots = process.argv[3] && path.resolve(process.argv[3]);
const version = path.basename(reader).match(/^daggerheart-srd-(.+)\.html$/)?.[1];
const french = version === '2.0.fr';
const current = version === '2.0' || french;
const objective = french ? 'Objectif' : 'Objective';
const griffinName = french ? 'Griffon' : 'Griffin';
const auditPath = path.join(path.dirname(reader), `audit-${version}.json`);
const audit = existsSync(auditPath) ? JSON.parse(readFileSync(auditPath, 'utf8')) : null;
const profile = mkdtempSync(path.join(os.tmpdir(), 'daggerheart-reader-'));
const browser = spawn(chrome, [
  '--headless=new', '--disable-gpu', '--disable-dev-shm-usage',
  ...(process.env.CHROME_NO_SANDBOX === '1' ? ['--no-sandbox'] : []),
  '--remote-debugging-pipe', `--user-data-dir=${profile}`, '--no-first-run',
  '--no-default-browser-check', '--disable-background-networking', '--disable-extensions', 'about:blank',
], { stdio: ['ignore', 'ignore', 'pipe', 'pipe', 'pipe'] });

let nextId = 0;
const pending = new Map();
const errors = [];
const requests = [];
const decoder = new StringDecoder('utf8');
let buffer = '';
let stderr = '';
let browserExited = false;
browser.stderr.on('data', data => { stderr = (stderr + data.toString()).slice(-4000); });

function failPending(error) {
  for (const { reject, timer } of pending.values()) {
    clearTimeout(timer);
    reject(error);
  }
  pending.clear();
}

browser.on('error', failPending);
browser.stdio[3].on('error', failPending);
browser.stdio[4].on('error', failPending);
browser.on('exit', code => {
  browserExited = true;
  failPending(new Error(`Browser exited (${code})`));
});

browser.stdio[4].on('data', data => {
  buffer += decoder.write(data);
  while (buffer.includes('\0')) {
    const end = buffer.indexOf('\0');
    const raw = buffer.slice(0, end);
    buffer = buffer.slice(end + 1);
    if (!raw) continue;
    const message = JSON.parse(raw);
    if (pending.has(message.id)) {
      const { resolve, reject, timer } = pending.get(message.id);
      pending.delete(message.id);
      clearTimeout(timer);
      if (message.error) reject(new Error(JSON.stringify(message.error)));
      else resolve(message.result);
    } else if (message.method === 'Runtime.exceptionThrown') {
      errors.push(message.params.exceptionDetails.exception?.description || message.params.exceptionDetails.text);
    } else if (message.method === 'Log.entryAdded' && message.params.entry.level === 'error') {
      errors.push(message.params.entry.text);
    } else if (message.method === 'Network.requestWillBeSent') {
      requests.push(message.params.request.url);
    }
  }
});

function send(method, params = {}, sessionId) {
  return new Promise((resolve, reject) => {
    const id = ++nextId;
    const timer = setTimeout(() => { pending.delete(id); reject(new Error(`Timed out: ${method}`)); }, 20000);
    pending.set(id, { resolve, reject, timer });
    browser.stdio[3].write(JSON.stringify({ id, method, params, ...(sessionId ? { sessionId } : {}) }) + '\0');
  });
}

const delay = ms => new Promise(resolve => setTimeout(resolve, ms));

async function run() {
  console.log((await send('Browser.getVersion')).product);
  const { targetId } = await send('Target.createTarget', { url: 'about:blank' });
  const { sessionId } = await send('Target.attachToTarget', { targetId, flatten: true });
  const cdp = (method, params = {}) => send(method, params, sessionId);
  const evaluate = async expression => {
    const result = await cdp('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true });
    if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
    return result.result.value;
  };
  const viewport = async (width, height) => {
    await cdp('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: false });
    await delay(120);
  };
  const click = async selector => {
    const position = await evaluate(`(() => {const e=document.querySelector(${JSON.stringify(selector)});if(!e)throw Error('Missing target');const r=e.getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2};})()`);
    await cdp('Input.dispatchMouseEvent', { type: 'mousePressed', button: 'left', clickCount: 1, ...position });
    await cdp('Input.dispatchMouseEvent', { type: 'mouseReleased', button: 'left', clickCount: 1, ...position });
    await delay(120);
  };
  const screenshot = async name => {
    if (!screenshots) return;
    mkdirSync(screenshots, { recursive: true });
    const { data } = await cdp('Page.captureScreenshot', { format: 'png', fromSurface: true });
    writeFileSync(path.join(screenshots, `${name}.png`), Buffer.from(data, 'base64'));
  };
  const setScale = async desired => {
    await evaluate(`(() => {const out=document.getElementById('font-value');const current=parseInt(out.textContent);const button=document.getElementById(current<${desired}?'font-plus':'font-minus');for(let i=0;i<Math.abs(current-${desired})/10;i++)button.click();})()`);
    await delay(60);
  };
  const setIndex = async open => {
    await evaluate(`if((document.body.dataset.indexOpen==='true')!==${open})document.getElementById('index-toggle').click()`);
    await delay(60);
  };
  const openSettings = async () => {
    if (!await evaluate('document.getElementById("reader-settings").open')) await click('#settings-toggle');
  };

  await cdp('Page.enable');
  await cdp('Runtime.enable');
  await cdp('Network.enable');
  await cdp('Log.enable');
  await cdp('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });
  await cdp('Network.emulateNetworkConditions', { offline: true, latency: 0, downloadThroughput: 0, uploadThroughput: 0 });
  await viewport(1440, 900);
  await cdp('Page.navigate', { url: pathToFileURL(reader).href });
  for (let attempt = 0; attempt < 60; attempt++) {
    if (await evaluate(`document.readyState==='complete' && document.querySelectorAll('.table-wrap').length>0`)) break;
    await delay(100);
  }
  await delay(250);
  const inventory = await evaluate(`({ title: document.title, pages: document.querySelectorAll('[id^="page-"]').length, headings: document.querySelectorAll('[data-index-heading]').length, tables: document.querySelectorAll('.rules-table').length, statBlocks: document.querySelectorAll('.stat-block').length, illustrations: [...document.querySelectorAll('img')].filter(i=>i.complete&&i.naturalWidth>0).length })`);
  console.log('Rendered inventory', inventory);
  if (audit) {
    assert.equal(inventory.pages, audit.source_pages);
    assert.equal(inventory.headings, audit.index_headings);
    assert.equal(inventory.tables, audit.responsive_tables);
    assert.equal(inventory.statBlocks, audit.stat_blocks);
    assert.equal(inventory.illustrations, audit.source_illustrations);
  }
  if (current) {
    const lootTables = await evaluate(`(() => {
      const tables = [...document.querySelectorAll('.rules-table')].filter(table =>
        [...(table.tHead?.rows[0]?.cells || [])].map(cell => cell.textContent.trim().toLowerCase()).join('/') === '${french ? "jet/butin/description" : "roll/loot/description"}');
      const roll = row => Number(row?.cells[0]?.querySelector('.cell-value')?.textContent);
      return {
        tables: tables.map(table => ({
          headings: table.querySelectorAll('tr:has(th)').length,
          rolls: [...table.tBodies[0].rows].map(roll),
        })),
        continuationRolls: [76, 81].map(page => roll(document.getElementById('page-' + page)?.closest('tbody tr'))),
      };
    })()`);
    assert.equal(lootTables.tables.length, 4, 'Each loot list must be a single table');
    const rolls = Array.from({ length: 60 }, (_, index) => index + 1);
    for (const table of lootTables.tables) {
      assert.equal(table.headings, 1, 'Loot tables must have a single heading row');
      assert.deepEqual(table.rolls, rolls);
    }
    assert.deepEqual(lootTables.continuationRolls, [19, 31], 'PDF page anchors must point to the continuation rolls');
    console.log('Verified four continuous loot tables and their continuation page anchors');
  }
  const checkObjectiveTable = async stacked => {
    if (!current) return;
    const table = await evaluate(`(() => {
      const table = [...document.querySelectorAll('.rules-table')].find(table =>
        table.rows[0]?.cells[0]?.textContent.trim() === '1d12' &&
        table.rows[0]?.cells[1]?.textContent.trim() === '${objective}');
      if (!table) return null;
      const row = table.tBodies[0].rows[0];
      return {
        headings: [...(table.tHead?.rows[0].cells || [])].map(cell => cell.textContent.trim()),
        rows: table.tBodies[0].rows.length,
        stacked: table.parentElement.classList.contains('is-stacked'),
        rollWidth: row.cells[0].getBoundingClientRect().width,
        width: table.getBoundingClientRect().width,
        labels: [...row.cells].map(cell => getComputedStyle(cell, '::before').content),
      };
    })()`);
    assert.ok(table, 'Random Objectives table is present');
    assert.deepEqual(table.headings, ['1d12', objective]);
    assert.equal(table.rows, 12);
    assert.equal(table.stacked, stacked);
    if (stacked) {
      assert.deepEqual(table.labels, ['"1d12"', JSON.stringify(objective)]);
    } else {
      assert.ok(table.rollWidth < table.width / 5, 'Objective text must get most of the table width');
    }
  };
  await checkObjectiveTable(false);
  const checkMarkedHeadings = async label => {
    const result = await evaluate(`(() => {
      const headings = [...document.querySelectorAll('#srd-document :is(.square-heading, .card-heading)')];
      const invalid = [];
      let anchors = 0;
      for (const heading of headings) {
        const box = heading.getBoundingClientRect();
        const fontSize = parseFloat(getComputedStyle(heading).fontSize);
        const walker = document.createTreeWalker(heading, NodeFilter.SHOW_TEXT);
        let text = walker.nextNode();
        while (text && !text.data.trim()) text = walker.nextNode();
        if (!text) {
          invalid.push(heading.id);
          continue;
        }
        const offset = text.data.search(/\\S/);
        const range = document.createRange();
        range.setStart(text, offset);
        range.setEnd(text, offset + 1);
        const first = range.getBoundingClientRect();
        const headingAnchors = heading.querySelectorAll(':scope > .page-anchor');
        anchors += headingAnchors.length;
        if (Math.abs(first.left - box.left - fontSize) > 1 || first.top - box.top > fontSize / 2 ||
            [...headingAnchors].some(anchor => Math.abs(anchor.getBoundingClientRect().top - box.top) > 1)) {
          invalid.push(heading.id);
        }
      }
      return { headings: headings.length, anchors, invalid };
    })()`);
    assert.deepEqual(result.invalid, [], `${label}: square markers, page anchors or heading text are misaligned`);
    console.log(`Verified ${result.headings} square-marked headings and ${result.anchors} heading page anchors at ${label}`);
  };
  await checkMarkedHeadings('desktop width');
  if (current) {
    await evaluate(`location.hash = 'page-12'`);
    await delay(150);
    const offset = await evaluate(`document.getElementById('page-12').parentElement.getBoundingClientRect().top -
      document.getElementById('reading-pane').getBoundingClientRect().top`);
    assert.ok(Math.abs(offset - 16) < 1, 'The page 12 link must scroll to the Brawler heading');
    assert.equal(await evaluate('location.hash'), '#page-12', 'An explicit page link keeps its fragment');
    await evaluate(`location.hash = ''; document.getElementById('reading-pane').scrollTop = 0`);
  }
  const checkLists = async label => {
    const lists = await evaluate(`(() => {
      const doc = document.getElementById('srd-document');
      const rows = [...doc.querySelectorAll('.srd-list .list-row')];
      function firstTextRect(element) {
        const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
        let text;
        while (text = walker.nextNode()) {
          const start = text.data.search(/\\S/);
          if (start >= 0) {
            const range = document.createRange();
            range.setStart(text, start);
            range.setEnd(text, start + 1);
            return range.getBoundingClientRect();
          }
        }
        return null;
      }
      const invalid = [];
      const decoratedMarkers = [];
      for (const row of rows) {
        const marker = row.querySelector(':scope > .list-marker');
        const body = row.querySelector(':scope > .list-content');
        if (!marker || !body || row.parentElement.tagName !== 'LI') {
          invalid.push(row.textContent.slice(0, 100));
          continue;
        }
        if (marker.closest('a, u, ins') || marker.querySelector('a, u, ins') ||
            getComputedStyle(marker).textDecorationLine.includes('underline')) {
          decoratedMarkers.push(body.textContent.trim().slice(0, 100));
        }
        const a = firstTextRect(marker);
        const b = firstTextRect(body);
        const markerBox = marker.getBoundingClientRect();
        const bodyBox = body.getBoundingClientRect();
        const tolerance = parseFloat(getComputedStyle(row).fontSize) * 0.35;
        if (!a || !b || Math.abs(a.top - b.top) > tolerance || markerBox.right > bodyBox.left + 1 || bodyBox.width <= 0 || body.scrollWidth > body.clientWidth + 1) {
          invalid.push(row.textContent.slice(0, 100));
        }
      }
      const orphaned = [...doc.querySelectorAll('p')].filter(p=>/^[•◦]\\s*/.test(p.textContent.trim())).map(p=>p.textContent.slice(0,100));
      const nested = [...doc.querySelectorAll('.srd-list li > .srd-list')];
      const misnested = nested.filter(list=>{
        const parent = list.parentElement.querySelector(':scope > .list-row .list-marker');
        const child = list.querySelector(':scope > li > .list-row .list-marker');
        return !parent || !child || child.getBoundingClientRect().left <= parent.getBoundingClientRect().left;
      }).map(list=>list.textContent.trim().slice(0,100));
      return { rows: rows.length, invalid, orphaned, misnested, decoratedMarkers };
    })()`);
    if (audit) assert.equal(lists.rows, audit.rendered_list_items ?? audit.list_items);
    assert.deepEqual(lists.orphaned, [], `${label}: bullet paragraphs outside a list`);
    assert.deepEqual(lists.invalid, [], `${label}: misaligned or clipped list items`);
    assert.deepEqual(lists.misnested, [], `${label}: nested lists are misaligned`);
    assert.deepEqual(lists.decoratedMarkers, [], `${label}: list markers must have no links or underlines`);
    console.log(`Verified ${lists.rows} list items at ${label}`);
  };
  await checkLists('desktop width');
  const splitLinkedWords = await evaluate(`(() => {
    const failures = [];
    for (const unit of document.querySelectorAll('#srd-document [data-source-unit]')) {
      if (!unit.querySelector('a[href]')) continue;
      const walker = document.createTreeWalker(unit, NodeFilter.SHOW_TEXT);
      let previous = null;
      let text;
      while (text = walker.nextNode()) {
        if (!text.data) continue;
        const href = text.parentElement.closest('a')?.getAttribute('href') || null;
        if (previous && previous.href !== href && /\\p{L}$/u.test(previous.text) && /^\\p{L}/u.test(text.data)) {
          failures.push(unit.textContent.trim().slice(0, 100));
          break;
        }
        previous = { text: text.data, href };
      }
    }
    return failures;
  })()`);
  assert.deepEqual(splitLinkedWords, [], 'A link must not split a printed word');
  const griffin = await evaluate(`(() => {
    const heading = [...document.querySelectorAll('.stat-name')].find(element=>element.textContent.trim()==='${griffinName.toUpperCase()}');
    if (!heading) return null;
    const href = '#'+heading.id;
    const body = [...document.querySelectorAll('.list-content')].find(element=>[...element.querySelectorAll('a')].some(link=>link.getAttribute('href')===href));
    return { id: heading.id, label: body?.textContent.trim(), links: [...(body?.querySelectorAll('a') || [])].map(link=>({ text: link.textContent, href: link.getAttribute('href') })) };
  })()`);
  if (current) assert.ok(griffin);
  if (griffin) {
    assert.equal(griffin.label, griffinName);
    assert.deepEqual(griffin.links, [{ text: griffinName, href: '#' + griffin.id }]);
    console.log('Verified the complete Griffin link');
  }
  const checkEmptyCellFills = async label => {
    const result = await evaluate(`(() => {
      function hasSourceFill(element) {
        return [...element.classList].some(name => name.startsWith('source-fill-'));
      }
      function background(element) {
        for (let target = element; target; target = target.parentElement) {
          const color = getComputedStyle(target).backgroundColor;
          if (color !== 'rgba(0, 0, 0, 0)' && color !== 'transparent') return color;
        }
        return 'transparent';
      }
      let empty = 0;
      let filled = 0;
      const failures = [];
      for (const row of document.querySelectorAll('.rules-table tr')) {
        const cells = [...row.cells];
        const populated = cells.filter(cell => cell.querySelector('.cell-value').textContent.trim());
        const backgrounds = new Set(populated.map(background));
        const blanks = cells.filter(cell => !cell.querySelector('.cell-value').textContent.trim());
        for (const cell of blanks) {
          empty++;
          if (hasSourceFill(row) || hasSourceFill(cell)) filled++;
          if (backgrounds.size === 1 && !hasSourceFill(cell) && background(cell) !== [...backgrounds][0]) {
            failures.push(row.textContent.trim().slice(0, 100));
          }
        }
      }
      return { empty, filled, failures };
    })()`);
    if (audit?.rendered_empty_cells !== undefined) {
      assert.equal(result.empty, audit.rendered_empty_cells);
      assert.equal(result.filled, audit.rendered_empty_cells_with_fill);
    }
    assert.deepEqual(result.failures, [], `${label}: empty cells interrupt uniform row backgrounds`);
    console.log(`Verified ${result.empty} empty table cells in ${label}`);
  };
  await checkEmptyCellFills('light desktop theme');
  const palette = await evaluate(`(() => {
    function rgb(hex) { return 'rgb('+[0,2,4].map(i=>parseInt(hex.slice(i,i+2),16)).join(', ')+')'; }
    return [...document.querySelectorAll('[class*="source-fill-"]')].every(e=>{
      const css=[...e.classList].find(name=>name.startsWith('source-fill-'));
      return getComputedStyle(e).backgroundColor===rgb(css.slice(12));
    }) && [...document.querySelectorAll('#srd-document [class*="c-"]')].filter(e=>[...e.classList].some(name=>/^c-[a-f0-9]{6}$/.test(name))).every(e=>{
      const css=[...e.classList].find(name=>/^c-[a-f0-9]{6}$/.test(name));
      return getComputedStyle(e).color===rgb(css.slice(2));
    });
  })()`);
  assert.equal(palette, true, 'Light mode must preserve the source text and table fill colors');
  const desktop = await evaluate(`(() => {
    const article = document.getElementById('srd-document');
    const paragraph = article.querySelector(':scope > p');
    return {
      font: getComputedStyle(article).fontSize,
      prose: paragraph.getBoundingClientRect().width,
      table: article.querySelector('.table-wrap').getBoundingClientRect().width
    };
  })()`);
  assert.equal(desktop.font, '18px');
  assert.ok(desktop.prose > 500 && desktop.prose < 740, 'Keep desktop prose at a readable width');
  assert.ok(desktop.table >= 900, 'Tables can use the full reading area');
  await screenshot('desktop-cover');
  const weapon = await evaluate(`Array.from(document.querySelectorAll('[data-index-heading]')).find(e=>e.textContent.trim()==='${french ? 'TABLEAUX DES ARMES PRINCIPALES' : 'PRIMARY WEAPON TABLES'}')?.id || document.querySelectorAll('[data-index-heading]')[2].id`);
  const stat = await evaluate(`Array.from(document.querySelectorAll('.stat-name')).find(e=>e.textContent.trim()==='${french ? 'GARGOUILLE' : 'GARGOYLE'}')?.id || document.querySelector('.stat-name').id`);
  const navigate = async id => { await evaluate(`document.querySelector('a[href="#'+${JSON.stringify(id)}+'"]').click()`); await delay(150); };

  await navigate(weapon);
  assert.equal(await evaluate('location.hash'), '#' + weapon);
  assert.equal(await evaluate('document.querySelector(".toolbar").getBoundingClientRect().top'), 0);
  const historyLength = await evaluate('history.length');
  await evaluate(`(() => {
    const pane = document.getElementById('reading-pane');
    const heading = document.getElementById('contents');
    pane.scrollTop += heading.getBoundingClientRect().top - pane.getBoundingClientRect().top - 16;
  })()`);
  await delay(120);
  assert.equal(await evaluate('location.hash'), '#contents');
  assert.equal(await evaluate('document.querySelector(\'#index-nav [aria-current="location"]\').hash'), '#contents');
  assert.equal(await evaluate('history.length'), historyLength, 'Scrolling keeps a single history entry');
  await navigate(weapon);
  await screenshot('desktop-weapons');
  await openSettings();
  await click('#theme-toggle');
  await click('#settings-toggle');
  assert.equal(await evaluate('document.documentElement.dataset.theme'), 'dark');
  if (griffin) {
    const linkSelector = `.list-content a[href="#${griffin.id}"]`;
    if (screenshots) {
      await evaluate(`(() => {const link=document.querySelector(${JSON.stringify(linkSelector)});const pane=document.getElementById('reading-pane');pane.scrollTop+=link.getBoundingClientRect().top-pane.getBoundingClientRect().top-105;})()`);
      await screenshot('dark-griffin-link');
    }
    await evaluate(`document.querySelector(${JSON.stringify(linkSelector)}).click()`);
    await delay(120);
    assert.equal(await evaluate('location.hash'), '#' + griffin.id);
  }
  await checkEmptyCellFills('dark desktop theme');
  if (screenshots) {
    await evaluate(`(() => {const row=[...document.querySelectorAll('.rules-table tr')].find(row=>row.cells[0]?.textContent.trim()==='${french ? 'Tablier de cuir' : 'Leather Apron'}');if(!row)return;const pane=document.getElementById('reading-pane');pane.scrollTop+=row.getBoundingClientRect().top-pane.getBoundingClientRect().top-105;})()`);
    await screenshot('dark-empty-table-cell');
  }
  await navigate(stat);
  await screenshot('desktop-dark-stat');
  assert.equal(await evaluate(`document.querySelector('a[data-section="${stat}"]').getAttribute('aria-current')`), 'location');
  await openSettings();
  await click('#font-plus');
  assert.equal(await evaluate('document.querySelector("#font-value").textContent'), '110%');
  await click('#font-minus');
  assert.equal(await evaluate('document.querySelector("#font-value").textContent'), '100%');
  await click('#index-toggle');
  assert.equal(await evaluate('document.querySelector("#index-panel").hidden'), true);
  await click('#index-toggle');
  assert.equal(await evaluate('document.querySelector("#index-panel").hidden'), false);
  const detailsToggled = await evaluate(`(() => {const group=document.querySelector('#index-nav details'); const before=group.open;group.querySelector('summary').click();return group.open!==before;})()`);
  assert.equal(detailsToggled, true);
  await openSettings();
  await click('#fullscreen-toggle');
  assert.equal(await evaluate('Boolean(document.fullscreenElement)'), true);
  await openSettings();
  await click('#fullscreen-toggle');
  assert.equal(await evaluate('Boolean(document.fullscreenElement)'), false);

  // Check real layout dimensions and text cells, including off-screen tables
  // in the continuous document. This catches overflow even if CSS clips it.
  const measure = `(() => {
    const pane = document.getElementById('reading-pane');
    const doc = document.getElementById('srd-document');
    const nav = document.getElementById('index-nav');
    const wrappers = [...document.querySelectorAll('.table-wrap')];
    return {
      width: innerWidth, scale: document.getElementById('font-value').textContent,
      index: document.body.dataset.indexOpen,
      stacked: wrappers.filter(t=>t.classList.contains('is-stacked')).length,
      horizontal: Math.max(document.documentElement.scrollWidth-document.documentElement.clientWidth, pane.scrollWidth-pane.clientWidth, doc.scrollWidth-doc.clientWidth, nav.scrollWidth-nav.clientWidth),
      tables: wrappers.filter(t=>t.scrollWidth>t.clientWidth+1).map(t=>[t.clientWidth,t.scrollWidth,t.querySelector('th')?.textContent]),
      cells: [...document.querySelectorAll('.cell-value')].filter(e=>e.clientWidth>1&&e.scrollWidth>e.clientWidth+1).slice(0,5).map(e=>[e.textContent.slice(0,52),e.clientWidth,e.scrollWidth])
    };
  })()`;
  const layouts = [];
  for (const width of [1440, 1024, 820, 500, 360, 320, 280]) {
    await viewport(width, 900);
    for (const desired of [80, 100, 150, 200]) {
      await setScale(desired);
      for (const open of [false, true]) {
        await setIndex(open);
        layouts.push(await evaluate(measure));
      }
    }
    console.log(`Checked ${width}px wide`);
  }
  const failures = layouts.filter(layout => layout.horizontal > 1 || layout.tables.length || layout.cells.length);
  if (screenshots) writeFileSync(path.join(screenshots, 'layout-results.json'), JSON.stringify(layouts, null, 2));
  assert.equal(failures.length, 0, `Horizontal overflow: ${JSON.stringify(failures.slice(0, 5))}`);
  console.log(`Verified ${layouts.length} viewport, font and index combinations`);
  await setIndex(false);
  await checkObjectiveTable(true);
  await checkMarkedHeadings('280px width and 200% font size');
  await checkLists('280px width and 200% font size');
  await checkEmptyCellFills('dark stacked tables at 280px');
  await viewport(360, 800);
  await setScale(100);
  await setIndex(false);
  await evaluate(`if(document.documentElement.dataset.theme==='dark')document.getElementById('theme-toggle').click()`);
  await checkEmptyCellFills('light stacked tables at 360px');
  await navigate(weapon);
  await screenshot('mobile-weapons');
  await evaluate(`(() => {const e=document.querySelector('.stat-list .list-row');if(!e)return;const pane=document.getElementById('reading-pane');pane.scrollTop+=e.getBoundingClientRect().top-pane.getBoundingClientRect().top-50;})()`);
  await screenshot('mobile-stat-bullets');
  await click('#index-toggle');
  await screenshot('mobile-index');
  await evaluate(`document.getElementById('index-scrim').click()`);
  assert.equal(await evaluate('document.getElementById("index-panel").hidden'), true);
  const external = requests.filter(url => /^https?:/.test(url));
  assert.deepEqual(external, [], 'The offline reader made a network request');
  assert.deepEqual(errors, [], 'Browser errors');
  console.log('Offline navigation, index, theme, font, fullscreen and responsive tables verified.');
}

(async () => {
  try { await run(); }
  catch (error) { console.error(error.stack); if (stderr) console.error(stderr.slice(-1200)); process.exitCode = 1; }
  finally {
    if (!browserExited) {
      try { await send('Browser.close'); } catch { browser.kill(); }
      await delay(300);
      if (!browserExited) browser.kill();
    }
    try { rmSync(profile, { recursive: true, force: true }); } catch { /* The browser may still be closing its temporary profile. */ }
  }
})();
