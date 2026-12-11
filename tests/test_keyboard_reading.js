const assert = require('node:assert/strict');
const test = require('node:test');
const {
  createShortcutHandler,
  isReadingShortcutSuppressed,
} = require('../feedloom/keyboard_reading/keyboard_reading.js');

function keyboardEvent(key, target = null, overrides = {}) {
  return {
    key,
    target,
    defaultPrevented: false,
    prevented: false,
    preventDefault() {
      this.prevented = true;
    },
    ...overrides,
  };
}

test('快捷键切换收藏和稍后阅读状态', () => {
  let favorite = false;
  let queued = false;
  const handler = createShortcutHandler({
    favorite() { favorite = !favorite; },
    queue() { queued = !queued; },
  });

  handler(keyboardEvent('s'));
  handler(keyboardEvent('l'));
  assert.equal(favorite, true);
  assert.equal(queued, true);

  handler(keyboardEvent('s'));
  handler(keyboardEvent('l'));
  assert.equal(favorite, false);
  assert.equal(queued, false);
});

test('输入控件与正文选区不会触发阅读快捷键', () => {
  let nextCount = 0;
  const input = { closest: (selector) => selector.includes('input') ? input : null };
  const documentLike = { getSelection: () => ({ isCollapsed: false }) };
  const handler = createShortcutHandler({ next() { nextCount += 1; } }, { document: documentLike });
  const inputEvent = keyboardEvent('j', input);
  const selectionEvent = keyboardEvent('j');

  assert.equal(isReadingShortcutSuppressed(inputEvent, { getSelection: () => null }), true);
  assert.equal(handler(inputEvent), false);
  assert.equal(handler(selectionEvent), false);
  assert.equal(inputEvent.prevented, false);
  assert.equal(selectionEvent.prevented, false);
  assert.equal(nextCount, 0);
});

test('快捷键提示打开时屏蔽阅读命令，保留 ? 切换提示', () => {
  let nextCount = 0;
  let helpCount = 0;
  const dialog = { open: true };
  const button = { closest: (selector) => selector === 'dialog[open]' ? dialog : null };
  const handler = createShortcutHandler({
    next() { nextCount += 1; },
    help() { helpCount += 1; },
  });

  const nextEvent = keyboardEvent('j', button);
  const helpEvent = keyboardEvent('?', button);
  assert.equal(handler(nextEvent), false);
  assert.equal(handler(helpEvent), true);
  assert.equal(nextEvent.prevented, false);
  assert.equal(helpEvent.prevented, true);
  assert.equal(nextCount, 0);
  assert.equal(helpCount, 1);
});
