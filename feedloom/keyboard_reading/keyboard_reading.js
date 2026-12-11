(function installKeyboardReading(root, factory) {
  const keyboardReading = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = keyboardReading;
  } else {
    root.FeedloomKeyboardReading = keyboardReading;
  }
})(typeof globalThis === 'object' ? globalThis : this, function createKeyboardReading() {
  const shortcutActions = Object.freeze({
    j: 'next',
    k: 'previous',
    m: 'read',
    s: 'favorite',
    l: 'queue',
    '?': 'help',
  });
  const documentStates = new WeakMap();
  const editableSelector = 'input,textarea,select,[contenteditable]:not([contenteditable="false"]),[role="textbox"]';

  function isReadingShortcutSuppressed(event, documentLike = globalThis.document) {
    if (event.target?.closest?.(editableSelector)) return true;
    const selection = documentLike?.getSelection?.();
    return Boolean(selection && !selection.isCollapsed);
  }

  function createShortcutHandler(actions, options = {}) {
    const isActive = options.isActive || (() => true);
    const documentLike = options.document || globalThis.document;

    return function handleShortcut(event) {
      if (
        event.defaultPrevented ||
        event.repeat ||
        event.altKey ||
        event.ctrlKey ||
        event.metaKey ||
        (event.target?.closest?.('dialog[open]') && event.key !== '?') ||
        !isActive() ||
        isReadingShortcutSuppressed(event, documentLike)
      ) {
        return false;
      }

      const key = event.key === '?' ? '?' : String(event.key || '').toLowerCase();
      const actionName = shortcutActions[key];
      const action = actionName && actions[actionName];
      if (typeof action !== 'function') return false;

      event.preventDefault();
      action(event);
      return true;
    };
  }

  function isReaderVisible(reader) {
    for (let node = reader.root; node; node = node.parentElement) {
      if (node.hidden || node.getAttribute?.('aria-hidden') === 'true') return false;
      if (node.tagName === 'DETAILS' && !node.open) return false;
    }
    return reader.root.isConnected !== false;
  }

  function stateFor(documentLike) {
    let state = documentStates.get(documentLike);
    if (state) return state;

    state = { active: null, readers: new Set() };
    documentLike.addEventListener('keydown', (event) => {
      const active = state.active;
      if (!active || !isReaderVisible(active)) return;
      active.handleShortcut(event);
    });
    documentStates.set(documentLike, state);
    return state;
  }

  function bindReader(readerRoot, actions, documentLike = globalThis.document) {
    if (!readerRoot || !documentLike) return () => {};
    const state = stateFor(documentLike);
    const reader = { root: readerRoot };
    reader.handleShortcut = createShortcutHandler(actions, {
      document: documentLike,
      isActive: () => state.active === reader,
    });
    state.readers.add(reader);

    const activate = () => {
      if (isReaderVisible(reader)) state.active = reader;
    };
    const details = readerRoot.closest?.('details');
    readerRoot.addEventListener('focusin', activate);
    readerRoot.addEventListener('pointerdown', activate);
    details?.addEventListener('pointerdown', activate);
    details?.addEventListener('toggle', () => {
      if (details.open) activate();
    });
    if (!details) activate();

    return function unbindReader() {
      readerRoot.removeEventListener('focusin', activate);
      readerRoot.removeEventListener('pointerdown', activate);
      details?.removeEventListener('pointerdown', activate);
      state.readers.delete(reader);
      if (state.active === reader) state.active = null;
    };
  }

  return { bindReader, createShortcutHandler, isReadingShortcutSuppressed, shortcutActions };
});
