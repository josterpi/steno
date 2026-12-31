"use strict";

// Turns what another app shared ({title, text, url}, any of them missing) into
// a journal entry. Kept apart from app.js, which starts the app when loaded.

const SHARE_TAG = ":read:";

/** The address if it is a web link, in a form that cannot end an org link early; else null. */
function webLink(address) {
  try {
    const url = new URL(address);
    if (url.protocol !== "http:" && url.protocol !== "https:") return null;
    return url.href.replaceAll("[", "%5B").replaceAll("]", "%5D");
  } catch {
    return null;
  }
}

/** The first web address in the text, without punctuation that belongs to the sentence. */
function findAddress(text) {
  let address = text.match(/https?:\/\/[^\s<>"]+/i)?.[0] ?? "";
  for (;;) {
    const last = address.at(-1);
    // A closing bracket belongs to the address if it was opened there.
    const unopened = (last === ")" && address.split(")").length > address.split("(").length)
      || (last === "]" && address.split("]").length > address.split("[").length);
    if (!unopened && !/[.,;:!?'’”»…]$/.test(address)) return address;
    address = address.slice(0, -1);
  }
}

/**
 * The entry for a share, {text, cursor}, or null if nothing was shared.
 * `timestamp` is the org timestamp to put under the heading.
 */
function shareEntry(share, timestamp) {
  // Titles come from any web page: on one line, they cannot add headings.
  const oneLine = (s) => (s ?? "").replace(/\s+/g, " ").trim();
  const given = oneLine(share.url);
  let words = oneLine(share.text);

  // Android apps often put the link in the text and leave the URL empty.
  const address = findAddress(words);
  const link = webLink(given) ?? webLink(address);
  if (link && webLink(address) === link) {
    words = oneLine(words.replace(address, () => " ")).replace(/\s*[-–—:|]$/, "");
  }
  if (!link && given) words = oneLine(`${words} ${given}`); // not a web link: keep it as text

  const title = oneLine(share.title) || words;
  if (!title && !link) return null;

  let text = `*** ${title} ${SHARE_TAG}\n${timestamp}\n`;
  if (link) {
    const description = title.replaceAll("[", "(").replaceAll("]", ")");
    text += description ? `[[${link}][${description}]]\n` : `[[${link}]]\n`;
  }
  // Words beyond the title, such as a quotation. Stars at the start of a line would be a heading.
  if (words && words !== title) text += `${words.replace(/^\*/, " *")}\n`;
  return { text, cursor: title ? text.length : 4 };
}
