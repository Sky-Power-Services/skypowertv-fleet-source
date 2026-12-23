// Resolve bounded internal entities locally; external resources are never read.
export function normalizeModelXml(input) {
  let text = input.replace(/^[\s\uFEFF]+/, '');
  const entities = new Map();
  const start = text.search(/<!DOCTYPE/i);
  if (start >= 0) {
    let depth = 0, quote = '', end = start;
    for (; end < text.length; end++) {
      const c = text[end];
      if (quote) { if (c === quote) quote = ''; continue; }
      if (c === '"' || c === "'") quote = c;
      else if (c === '[') depth++;
      else if (c === ']') depth--;
      else if (c === '>' && depth === 0) break;
    }
    if (end === text.length) throw Error('Unterminated DOCTYPE');
    const declaration = text.slice(start, end + 1);
    if (/\b(?:SYSTEM|PUBLIC)\b/i.test(declaration.replace(/(["']).*?\1/gs, '""')))
      throw Error('External XML entity refused');
    let subset = declaration.match(/\[([\s\S]*)\]/)?.[1] || '';
    subset = subset.replace(/<!--[^]*?-->/g, '');
    subset = subset.replace(/<!ENTITY\s+([A-Za-z_][\w.-]*)\s+(["'])([\s\S]*?)\2\s*>/g, (_, name, quote, value) => {
      if (entities.has(name) || /^(?:amp|lt|gt|quot|apos)$/.test(name)) throw Error('Duplicate XML entity');
      entities.set(name, value);
      return '';
    });
    if (/<!ENTITY|%/.test(subset)) throw Error('Unsupported XML entity declaration');
    text = text.slice(0, start) + text.slice(end + 1);
  }
  let expanded = 0;
  const expand = (value, stack = []) => value.replace(/&([A-Za-z_][\w.-]*);/g, (ref, name) => {
    if (/^(?:amp|lt|gt|quot|apos)$/.test(name)) return ref;
    if (!entities.has(name)) throw Error('Unsupported XML entity');
    if (stack.includes(name) || stack.length >= 16) throw Error('XML entity expansion limit');
    const result = expand(entities.get(name), [...stack, name]);
    expanded += result.length;
    if (expanded > 1024 * 1024) throw Error('XML entity expansion limit');
    return result;
  });
  text = expand(text);
  if (/<!ENTITY|<!DOCTYPE|&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-f]+);)/i.test(text))
    throw Error('Unsupported XML entity');
  return text;
}

