const assert = require('node:assert/strict');
const test = require('node:test');
const { locateHighlight } = require('../feedloom/article_highlights/anchors.js');

test('UTF-16 偏移精确命中，正文移动后按唯一摘录重新定位', () => {
  const text = '前置📚目标摘录结束';
  const quote = '目标摘录';
  const start = text.indexOf(quote);
  const exact = locateHighlight(text, {
    quote,
    start_offset: start,
    end_offset: start + quote.length,
  });
  assert.deepEqual(exact, { start, end: start + quote.length });

  const changed = '已更新正文：目标摘录仍有效。';
  const moved = changed.indexOf(quote);
  assert.deepEqual(locateHighlight(changed, {
    quote,
    start_offset: 0,
    end_offset: quote.length,
  }), { start: moved, end: moved + quote.length });
});

test('空白规范化后返回原始 DOM 偏移', () => {
  const previousText = '前置📚目标摘录结束';
  const previousStart = previousText.indexOf('目标');
  const text = '前置📚 目标\n\t摘录 结束';
  const start = text.indexOf('目标');
  const end = text.indexOf('摘录') + '摘录'.length;

  assert.deepEqual(locateHighlight(text, {
    quote: '目标 摘录',
    start_offset: previousStart,
    end_offset: previousStart + '目标摘录'.length,
  }), { start, end });
});

test('重复摘录按上下文消歧，无上下文或原文已丢失时不猜位置', () => {
  const text = '甲开始目标摘录结束乙；丙开始目标摘录结束丁';
  const quote = '目标摘录';
  const start = text.indexOf(quote);
  const disambiguated = locateHighlight(text, {
    quote,
    start_offset: 0,
    end_offset: quote.length,
    context_before: '甲开始',
    context_after: '结束乙',
  });
  assert.deepEqual(disambiguated, { start, end: start + quote.length });

  const secondStart = text.lastIndexOf(quote);
  assert.deepEqual(locateHighlight(text, {
    quote,
    start_offset: secondStart,
    end_offset: secondStart + quote.length,
    context_before: '甲开始',
    context_after: '结束乙',
  }), { start, end: start + quote.length });

  assert.equal(locateHighlight(text, {
    quote,
    start_offset: 0,
    end_offset: quote.length,
  }), null);
  assert.equal(locateHighlight('已删除摘录的新版正文', {
    quote,
    start_offset: 0,
    end_offset: quote.length,
  }), null);

  const sameContext = '甲开始目标摘录结束乙；甲开始目标摘录结束乙';
  assert.equal(locateHighlight(sameContext, {
    quote,
    context_before: '甲开始',
    context_after: '结束乙',
  }), null);
});
