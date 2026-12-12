(function installArticleHighlights(root, factory) {
  const articleHighlights = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = articleHighlights;
  } else {
    root.FeedloomArticleHighlights = articleHighlights;
  }
})(typeof globalThis === 'object' ? globalThis : this, function createArticleHighlights() {
  function normalizeText(value) {
    return String(value || '').replace(/\s+/gu, ' ').trim();
  }

  function normalizedTextWithOffsets(value) {
    const text = String(value || '');
    const characters = [];
    const starts = [];
    const ends = [];
    const words = /\S+/gu;
    let match;
    let previousEnd = 0;

    while ((match = words.exec(text))) {
      if (characters.length) {
        characters.push(' ');
        starts.push(previousEnd);
        ends.push(match.index);
      }
      for (let index = 0; index < match[0].length; index += 1) {
        characters.push(match[0][index]);
        starts.push(match.index + index);
        ends.push(match.index + index + 1);
      }
      previousEnd = match.index + match[0].length;
    }

    return { text: characters.join(''), starts, ends };
  }

  function mappedRange(normalized, start, end) {
    if (start < 0 || end <= start || end > normalized.starts.length) return null;
    return {
      start: normalized.starts[start],
      end: normalized.ends[end - 1],
    };
  }

  function locateHighlight(textValue, item) {
    const text = String(textValue || '');
    const quote = normalizeText(item && item.quote);
    if (!quote) return null;
    const before = normalizeText(item.context_before);
    const after = normalizeText(item.context_after);

    if (
      Number.isInteger(item.start_offset) &&
      Number.isInteger(item.end_offset) &&
      item.start_offset >= 0 &&
      item.end_offset > item.start_offset &&
      item.end_offset <= text.length &&
      normalizeText(text.slice(item.start_offset, item.end_offset)) === quote &&
      (!before || normalizeText(text.slice(0, item.start_offset)).endsWith(before)) &&
      (!after || normalizeText(text.slice(item.end_offset)).startsWith(after))
    ) {
      return { start: item.start_offset, end: item.end_offset };
    }

    const normalized = normalizedTextWithOffsets(text);
    const occurrences = [];
    let offset = 0;
    while ((offset = normalized.text.indexOf(quote, offset)) !== -1) {
      occurrences.push({ start: offset, end: offset + quote.length });
      offset += 1;
    }
    if (occurrences.length === 1) {
      return mappedRange(normalized, occurrences[0].start, occurrences[0].end);
    }
    if (occurrences.length < 2) return null;

    const scored = occurrences.map((occurrence) => {
      const score = Number(
        Boolean(before) && normalized.text.slice(0, occurrence.start).trimEnd().endsWith(before),
      ) + Number(
        Boolean(after) && normalized.text.slice(occurrence.end).trimStart().startsWith(after),
      );
      return { ...occurrence, score };
    });
    const highestScore = scored.reduce(
      (highest, candidate) => Math.max(highest, candidate.score),
      0,
    );
    const best = scored.filter((candidate) => candidate.score === highestScore);
    if (highestScore === 0 || best.length !== 1) return null;
    return mappedRange(normalized, best[0].start, best[0].end);
  }

  return Object.freeze({ normalizeText, locateHighlight });
});
