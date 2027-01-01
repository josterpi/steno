"use strict";

// Finds org links, [[address]] and [[address][description]], in journal text.
// Uses webLink() from share.js. Kept apart from app.js so it can be tested.

// In an address, brackets are escaped with a backslash. A description may
// continue on the next line (Emacs wraps them), but not past a blank line.
const ORG_LINK = /\[\[((?:[^\][\\\n]|\\.)+)\](?:\[((?:(?!\n[ \t]*\n)[^])+?)\])?\]/g;

/**
 * The text in pieces, in order: {text} or, for a link, {text, href}. Links to
 * anything but the web (files, headings) stay as written: they only work in Emacs.
 */
function orgLinks(text) {
  const pieces = [];
  let end = 0;
  for (const m of text.matchAll(ORG_LINK)) {
    // Org halves backslashes only before a bracket or at the end.
    const address = m[1].replace(/\\+(?=[\][]|$)/g, (s) => s.slice(0, s.length / 2));
    const href = webLink(address);
    if (!href) continue;
    if (m.index > end) pieces.push({ text: text.slice(end, m.index) });
    pieces.push({ text: m[2] ?? address, href });
    end = m.index + m[0].length;
  }
  if (end < text.length) pieces.push({ text: text.slice(end) });
  return pieces;
}

/** The text as it reads with its links shown by their descriptions. */
function plainLinks(text) {
  return orgLinks(text).map((piece) => piece.text).join("");
}
