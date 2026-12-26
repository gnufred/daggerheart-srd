// Run with Playwright available on NODE_PATH, after localize.py.
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const os = require('node:os');
const { pathToFileURL } = require('node:url');
const root = path.resolve(process.argv[2] || '.local/daggerheart-srd');
const live = process.env.SRD_LIVE_URL;
const server = http.createServer((req, res) => {
  const match = /^\/daggerheart-srd\/(en\/|fr\/)?$/.exec(req.url);
  if (!match) return res.writeHead(404).end();
  res.setHeader('Content-Type','text/html; charset=utf-8');
  res.end(fs.readFileSync(path.join(root,match[1] || '', 'index.html')));
});

async function check() {
  const browser = await chromium.launch({executablePath: process.env.CHROME_BIN, chromiumSandbox: true});
  const temp = fs.mkdtempSync(path.join(os.tmpdir(),'srd-downloads-'));
  try {
    const context = await browser.newContext();
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    await context.setOffline(true);
    for (const [lang, file] of [['fr','daggerheart-srd-2.0.fr.html'], ['en','daggerheart-srd-2.0.html']]) {
      const isolated = path.join(temp,lang);
      fs.mkdirSync(isolated);
      const local = path.join(isolated,file);
      fs.copyFileSync(path.join(root,file),local);
      await page.goto(pathToFileURL(local).href);
      assert.equal(await page.locator('a[download]').count(),0);
      assert.equal(await page.locator('img').count(),10);
      assert.ok(await page.locator('img').evaluateAll(imgs=>imgs.every(i=>i.complete && i.naturalWidth>0)));
      await page.setViewportSize({width:1001,height:770});
      await page.waitForFunction(()=>document.getElementById('reader-settings').open);
      assert.ok(await page.locator('#settings-toggle').isHidden());
      assert.ok(await page.locator('#fullscreen-toggle').isVisible());
      await page.setViewportSize({width:390,height:800});
      await page.waitForFunction(()=>!document.getElementById('reader-settings').open);
      await page.locator('#index-toggle').focus();
      await page.keyboard.press('Enter');
      assert.ok(await page.locator('#index-panel').isVisible());
      await page.keyboard.press('Escape');
      assert.ok(await page.locator('#index-panel').isHidden());
      assert.equal(await page.locator('html').getAttribute('lang'),lang);
      assert.equal(await page.locator('#language-switch').count(),0);
      assert.equal(await page.locator('.stat-block').count(),311);
      assert.equal(await page.locator('[data-index-heading]').count(),1322);
      const settings = page.locator('#settings-toggle');
      assert.equal(await settings.getAttribute('aria-label'), lang==='fr'?'Réglages':'Settings');
      assert.ok(await settings.evaluate(button=>{
        const icon=button.querySelector('svg').getBoundingClientRect();
        const label=button.querySelector('.settings-label').getBoundingClientRect();
        const control=button.getBoundingClientRect();
        const center=rect=>rect.top + rect.height/2;
        return icon.width===16 && icon.height===16 &&
          Math.abs(center(icon)-center(control))<1 && Math.abs(center(icon)-center(label))<1;
      }), 'The gear should be centered with the visible label and button');
      await settings.focus();
      await page.keyboard.press('Enter');
      assert.ok(await page.locator('#theme-toggle').isVisible());
      if (await page.locator('html').getAttribute('data-theme')==='light') await page.locator('#theme-toggle').click();
      assert.equal(await page.locator('#theme-label').textContent(), lang==='fr'?'Clair':'Light');
      await page.keyboard.press('Escape');
      assert.ok(await page.locator('#theme-toggle').isHidden());
      assert.ok(await settings.evaluate(el=>el === document.activeElement));
      const metrics = page.locator('.stat-metric-line').first();
      assert.equal(await metrics.locator(':scope > span').count(),4);
      assert.match(await metrics.textContent(),/ 14 \| .*8\/15 \| .*8 \| .*3$/);
      if (lang==='fr') {
        assert.match(await page.locator('h1.cover-title').textContent(),/en français/);
        assert.match(await page.locator('#core-materials-classes-brawler-focus').textContent(),/CONCENTRATION/);
        assert.match(await page.locator('#core-materials-classes-ranger-class-feature + p').textContent(),/Proie/);
        assert.match(await page.locator('[id$="domain-forest-sprites"]').textContent(),/FARFADETS/);
        const link=page.locator('article a[href$="-griffin"]').first();
        assert.equal(await link.textContent(),'Griffon');
        await link.click();
        await page.waitForURL(/-griffin$/);
        assert.equal(await page.locator('article [id$="-griffin"]').textContent(),'GRIFFON');
        assert.ok(await page.locator('td[data-label="Portée"]').count());
      }
      await page.evaluate(() => {for (let i=0;i<10;i++) document.querySelector('#font-plus').click();});
      for (const width of [1440,1024,820,360,280]) {
        await page.setViewportSize({width,height:800});
        await page.waitForTimeout(200);
        const overflow = await page.evaluate(() => ['.toolbar','#reading-pane','.app-body'].filter(selector=>{
          const el=document.querySelector(selector);
          return el.scrollWidth>el.clientWidth+1;
        }));
        assert.deepEqual(overflow,[],lang+' '+width+' '+overflow);
      }
    }
    await context.setOffline(false);
    if (!live) await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
    const url=live || 'http://127.0.0.1:'+server.address().port+'/daggerheart-srd/';
    await page.setViewportSize({width:1280,height:840});
    await page.emulateMedia({colorScheme:'dark'});
    const documents = [];
    page.on('request',req=>{ if (req.resourceType()==='document') documents.push(req.url().split('#')[0]); });
    await page.goto(url+'#character-creation');
    await page.waitForURL(url+'en/#character-creation');
    assert.deepEqual(documents,[url,url+'en/']);
    assert.equal(await page.locator('html').getAttribute('data-theme'),'dark');
    assert.ok(await page.locator('#settings-toggle').isHidden());
    await page.locator('#font-plus').click();
    await page.emulateMedia({colorScheme:'light'});
    await page.waitForFunction(()=>document.documentElement.dataset.theme==='light');
    await page.locator('#theme-toggle').click();
    await page.locator('#index-toggle').click();
    await page.locator('#language-switch').click();
    await page.waitForURL(url+'fr/#character-creation');
    assert.ok(await page.locator('#index-panel').isHidden());
    assert.equal(await page.locator('#font-value').textContent(),'110%');
    assert.equal(await page.locator('html').getAttribute('data-theme'),'dark');
    await page.setViewportSize({width:820,height:1180});
    const pane = page.locator('#reading-pane');
    const paneWidth = await pane.evaluate(el=>el.clientWidth);
    await page.locator('#index-toggle').click();
    assert.ok(await page.locator('#index-scrim').isVisible());
    assert.equal(await pane.evaluate(el=>el.clientWidth),paneWidth);
    await page.keyboard.press('Escape');
    assert.ok(await page.locator('#index-panel').isHidden());
    await page.goto(url+'#page-12');
    await page.waitForURL(url+'fr/#page-12');
    await page.locator('#language-switch').click();
    await page.waitForURL(url+'en/#page-12');
    assert.equal(await page.locator('a[download]').count(),2);
    await page.goto(url+'fr/');
    await page.waitForSelector('#index-nav [aria-current="location"]', {state:'attached'});
    await page.locator('#language-switch').focus();
    const active = await page.locator('#index-nav [aria-current="location"]').getAttribute('href');
    await page.keyboard.press('Enter');
    await page.waitForURL(url+'en/'+active);
    await page.addInitScript(()=>Object.defineProperty(window,'localStorage',{get(){throw new Error('disabled')}}));
    await page.goto(url+'#page-12');
    await page.waitForURL(url+'en/#page-12');
    await page.setViewportSize({width:280,height:800});
    await page.locator('#language-switch').click();
    await page.waitForURL(url+'fr/#page-12');
    assert.equal(await page.locator('html').getAttribute('lang'),'fr');
    const toolbar = page.locator('.toolbar');
    assert.ok(await toolbar.evaluate(el=>el.scrollWidth<=el.clientWidth+1 && el.offsetHeight<=65));
    await page.locator('#settings-toggle').click();
    assert.ok(await page.locator('.settings-panel').evaluate(el=>{
      const rect=el.getBoundingClientRect();
      return rect.left>=0 && rect.right<=innerWidth && el.scrollWidth<=el.clientWidth+1;
    }));
    assert.deepEqual(errors,[]);
    console.log('Both offline readers and online language switching verified.');
  } finally {if (server.listening) server.close();
    await browser.close();
    fs.rmSync(temp,{recursive:true,force:true});}
}
check().catch(err=>{console.error(err);process.exitCode=1;});
