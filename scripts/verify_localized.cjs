// Run with Playwright available on NODE_PATH, after localize.py.
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const root = path.resolve(process.argv[2] || '.local/daggerheart-srd');
const server = http.createServer((req, res) => {
  const match = /^\/daggerheart-srd\/(en\/|fr\/)?$/.exec(req.url);
  if (!match) return res.writeHead(404).end();
  res.setHeader('Content-Type','text/html; charset=utf-8');
  res.end(fs.readFileSync(path.join(root,match[1] || '', 'index.html')));
});

async function check() {
  const browser = await chromium.launch({executablePath: process.env.CHROME_BIN, chromiumSandbox: true});
  try {
    const context = await browser.newContext();
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    await context.setOffline(true);
    for (const [lang, file] of [['fr','daggerheart-srd-2.0.fr.html'], ['en','daggerheart-srd-2.0.html']]) {
      await page.goto(pathToFileURL(path.join(root,file)).href);
      assert.equal(await page.locator('html').getAttribute('lang'),lang);
      assert.equal(await page.locator('#language-switch').count(),0);
      assert.equal(await page.locator('.stat-block').count(),311);
      assert.equal(await page.locator('[data-index-heading]').count(),1322);
      if (await page.locator('html').getAttribute('data-theme')==='light') await page.locator('#theme-toggle').click();
      assert.equal(await page.locator('#theme-label').textContent(), lang==='fr'?'Clair':'Light');
      if (lang==='fr') {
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
      for (const width of [1440,760,360,280]) {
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
    await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
    const url='http://127.0.0.1:'+server.address().port+'/daggerheart-srd/';
    await page.setViewportSize({width:1280,height:840});
    await page.goto(url+'#character-creation');
    await page.waitForURL(url+'en/#character-creation');
    await page.locator('#theme-toggle').click();
    await page.locator('#font-plus').click();
    await page.locator('#language-switch').click();
    await page.waitForURL(url+'fr/#character-creation');
    assert.equal(await page.locator('#font-value').textContent(),'110%');
    assert.equal(await page.locator('html').getAttribute('data-theme'),'dark');
    await page.goto(url+'#page-12');
    await page.waitForURL(url+'fr/#page-12');
    await page.locator('#language-switch').click();
    await page.waitForURL(url+'en/#page-12');
    assert.deepEqual(errors,[]);
    console.log('Both offline readers and online language switching verified.');
  } finally {server.close();await browser.close();}
}
check().catch(err=>{console.error(err);process.exitCode=1;});
