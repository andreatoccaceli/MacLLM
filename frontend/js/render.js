// Turns the model's Markdown into safe HTML with code, tables and formulas.

import { Marked } from "../vendor/marked.js";
import DOMPurify from "../vendor/purify.js";
import hljs from "../vendor/highlight/highlight.js";
import katex from "../vendor/katex/katex.js";

const escape = (text) =>
  text.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

const mathHtml = ({ text, display }) =>
  `<span class="math"${display ? ' data-display="1"' : ""}>${escape(text)}</span>`;

const blockMath = {
  name: "blockMath",
  level: "block",
  start: (src) => src.match(/\$\$|\\\[/)?.index,
  tokenizer(src) {
    const match = /^ {0,3}(?:\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\])[ \t]*(?:\n|$)/.exec(src);
    if (match) {
      return { type: "blockMath", raw: match[0], text: (match[1] ?? match[2]).trim(), display: true };
    }
  },
  renderer: mathHtml,
};

const inlineMath = {
  name: "inlineMath",
  level: "inline",
  start: (src) => src.match(/\$|\\\(|\\\[/)?.index,
  tokenizer(src) {
    let match = /^\$\$([^$]+?)\$\$|^\\\[([\s\S]+?)\\\]/.exec(src);
    if (match) {
      return { type: "inlineMath", raw: match[0], text: (match[1] ?? match[2]).trim(), display: true };
    }
    // A closing dollar cannot follow a space or come before a digit, so "$5 and $10" stays text.
    match = /^\\\(([\s\S]+?)\\\)|^\$(?![\s$])((?:\\.|[^\\$\n])*?[^\s\\$])\$(?!\d)/.exec(src);
    if (match) {
      return { type: "inlineMath", raw: match[0], text: (match[1] ?? match[2]).trim(), display: false };
    }
  },
  renderer: mathHtml,
};

// The page never loads images from the internet, so an image becomes a link.
const image = ({ href, text }) => `<a href="${escape(href)}">${escape(text || href)}</a>`;

const marked = new Marked({
  gfm: true,
  breaks: true,
  extensions: [blockMath, inlineMath],
  renderer: { image },
});

export async function copy(button, text) {
  const label = button.textContent;
  try {
    await navigator.clipboard.writeText(text);
    button.textContent = "Copied";
  } catch {
    button.textContent = "Copy failed";
  }
  setTimeout(() => (button.textContent = label), 1500);
}

function dressCode(pre, finished) {
  const code = pre.querySelector("code");
  if (!code) return;
  const language = [...code.classList].find((c) => c.startsWith("language-"))?.slice(9) ?? "";
  const source = code.textContent;
  // Colouring waits for the end of the answer: redoing it for every word would stutter.
  if (finished && hljs.getLanguage(language)) {
    code.innerHTML = hljs.highlight(source, { language }).value;
  }
  const box = document.createElement("div");
  box.className = "code";
  const head = document.createElement("div");
  head.className = "code-head";
  const name = document.createElement("span");
  name.textContent = language || "text";
  const button = document.createElement("button");
  button.type = "button";
  button.className = "quiet";
  button.textContent = "Copy";
  button.addEventListener("click", () => copy(button, source));
  head.append(name, button);
  pre.replaceWith(box);
  box.append(head, pre);
}

export function renderMarkdown(target, text, finished = true) {
  target.innerHTML = DOMPurify.sanitize(marked.parse(text), {
    USE_PROFILES: { html: true },
    ADD_ATTR: ["data-display"],
    FORBID_TAGS: ["img", "style", "form", "input", "button", "textarea", "select"],
    FORBID_ATTR: ["style", "id", "name"],
  });
  for (const link of target.querySelectorAll("a[href]")) {
    link.target = "_blank";
    link.rel = "noopener noreferrer";
  }
  for (const pre of target.querySelectorAll("pre")) dressCode(pre, finished);
  for (const table of target.querySelectorAll("table")) {
    const box = document.createElement("div");
    box.className = "table";
    table.replaceWith(box);
    box.append(table);
  }
  for (const span of target.querySelectorAll(".math")) {
    katex.render(span.textContent, span, {
      displayMode: Boolean(span.dataset.display),
      throwOnError: false,
    });
  }
}
