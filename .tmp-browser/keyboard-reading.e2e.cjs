const assert = require('node:assert/strict');
const { chromium } = require('playwright');

const baseUrl = process.env.FEEDLOOM_URL || 'http://127.0.0.1:8765';

async function api(page, path) {
  const response = await page.evaluate(async (url) => {
    const result = await fetch(url);
    return { status: result.status, body: await result.json() };
  }, path);
  assert.equal(response.status, 200, `${path} returned ${response.status}`);
  return response.body;
}

async function waitForArticle(page, articleId) {
  await page.waitForFunction((id) => {
    const card = document.querySelector(`#articles .article[data-article-id="${id}"]`);
    return card?.querySelector(':scope > details.article-detail[open] .fulltext-controls');
  }, articleId);
}

async function activeArticleId(page) {
  return page.evaluate(() => {
    const activeDetail = document.querySelector('#articles .article > details.article-detail[open]');
    return activeDetail?.closest('.article')?.dataset.articleId || '';
  });
}

async function pressAndWait(page, key, articleId) {
  await page.keyboard.press(key);
  await waitForArticle(page, articleId);
  assert.equal(await activeArticleId(page), articleId, `shortcut ${key} should select ${articleId}`);
}

(async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage();
    page.setDefaultTimeout(10000);
    const pageErrors = [];
    page.on('pageerror', (error) => pageErrors.push(error.message));
    await page.goto(baseUrl, { waitUntil: 'domcontentloaded' });
    await page.locator('#articlesTab').click();
    await page.locator('#articles .article').nth(4).waitFor();

    const articleData = await api(page, '/api/articles');
    const articles = articleData.articles.slice(0, 5);
    assert.equal(articles.length, 5, 'the real RSS database should provide five articles');
    const ids = articles.map((article) => article.id);
    const titles = articles.map((article) => article.title);
    const firstCard = page.locator(`#articles .article[data-article-id="${ids[0]}"]`);
    await firstCard.locator(':scope > details.article-detail > summary').click();
    await waitForArticle(page, ids[0]);

    await page.keyboard.press('k');
    assert.equal(await activeArticleId(page), ids[0], 'previous at the first article should stay put');

    await page.locator('#search').focus();
    await page.keyboard.press('j');
    assert.equal(await activeArticleId(page), ids[0], 'typing focus should suppress article navigation');

    await firstCard.locator('.full-content').evaluate((node) => {
      const range = document.createRange();
      const text = node.firstChild;
      range.setStart(text, 0);
      range.setEnd(text, Math.min(text.length, 25));
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      document.activeElement?.blur();
    });
    assert.equal(await page.evaluate(() => window.getSelection()?.isCollapsed), false);
    await page.keyboard.press('j');
    assert.equal(await activeArticleId(page), ids[0], 'selected article text should suppress navigation');
    await page.evaluate(() => window.getSelection()?.removeAllRanges());

    await page.keyboard.press('?');
    await page.locator('#keyboardHelpDialog[open]').waitFor();
    await page.keyboard.press('Escape');
    await page.locator('#keyboardHelpDialog:not([open])').waitFor();

    const visited = [ids[0]];
    for (let index = 0; index < articles.length; index += 1) {
      await page.keyboard.press('m');
      await page.waitForFunction(async (id) => {
        const result = await fetch('/api/articles').then((response) => response.json());
        return Boolean(result.articles.find((article) => article.id === id)?.read_at);
      }, ids[index]);

      if (index < articles.length - 1) {
        await waitForArticle(page, ids[index + 1]);
        assert.equal(await activeArticleId(page), ids[index + 1], 'mark-read should continue to the next article');
        visited.push(ids[index + 1]);
        if (index + 1 === 1) {
          await page.keyboard.press('s');
          await page.waitForFunction(async (id) => {
            const result = await fetch('/api/articles').then((response) => response.json());
            return result.articles.find((article) => article.id === id)?.is_favorite === true;
          }, ids[1]);

          await page.keyboard.press('l');
          await page.waitForFunction(async (id) => {
            const result = await fetch('/api/queue').then((response) => response.json());
            return result.articles.some((article) => article.id === id);
          }, ids[1]);
        }
      }
    }

    const finalArticles = await api(page, '/api/articles');
    const byId = new Map(finalArticles.articles.map((article) => [article.id, article]));
    for (const id of ids) {
      assert.ok(byId.get(id)?.read_at, `article ${id} should be marked read`);
    }
    const queued = await api(page, '/api/queue');
    assert.ok(queued.articles.some((article) => article.id === ids[1]), 'second article should be queued');
    assert.deepEqual(visited, ids, 'keyboard flow should visit the five articles in RSS order');
    assert.deepEqual(pageErrors, [], 'page should not raise JavaScript errors');
    console.log(JSON.stringify({ result: '通过', article_titles: titles, read_count: ids.length, favorite: titles[1], queued: titles[1] }, null, 2));
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
