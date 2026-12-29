// The page: list of chats, conversation and input box.

import * as api from "./api.js";
import { copy, renderMarkdown, webAddress } from "./render.js";
import { readAnswer } from "./stream.js";

const $ = (id) => document.getElementById(id);
const page = {
  list: $("chat-list"), title: $("chat-title"), messages: $("messages"), welcome: $("welcome"),
  scroller: $("scroller"), toBottom: $("to-bottom"), notice: $("notice"), form: $("composer"),
  prompt: $("prompt"), thinking: $("thinking"), thinkingSwitch: $("thinking-switch"),
  search: $("search"), searchSwitch: $("search-switch"), privacy: $("privacy"),
  send: $("send"), stop: $("stop"), modelLine: $("model-line"), dialog: $("dialog"),
};

let chats = [];
let currentId = null; // null while a new chat has not been sent yet
let currentVersion = null; // updated_at of the chat on screen
let answering = null; // { chatId, controller } while this page is reading an answer
let sending = false; // a prompt is on its way to the server

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// Notices

function showNotice(text) {
  page.notice.textContent = text;
  page.notice.hidden = !text;
}

async function attempt(action) {
  try {
    return await action();
  } catch (error) {
    if (error.name !== "AbortError") showNotice(error.message);
    return undefined;
  }
}

function askDialog({ title, text = "", ok, value = null, danger = false }) {
  $("dialog-title").textContent = title;
  $("dialog-text").textContent = text;
  $("dialog-text").hidden = !text;
  const input = $("dialog-input");
  input.hidden = value === null;
  input.value = value ?? "";
  const button = $("dialog-ok");
  button.textContent = ok;
  button.classList.toggle("danger", danger);
  page.dialog.returnValue = "cancel";
  page.dialog.showModal();
  if (value !== null) input.select();
  return new Promise((resolve) => {
    page.dialog.addEventListener("close", () => {
      if (page.dialog.returnValue !== "ok") resolve(null);
      else resolve(value === null ? true : input.value.trim() || null);
    }, { once: true });
  });
}
// Enter in the text field must confirm, not press the first button, which is Cancel.
$("dialog-input").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.isComposing) {
    event.preventDefault();
    page.dialog.close("ok");
  }
});

// Scrolling: follow the answer unless the reader has scrolled up.

let following = true;
const nearBottom = () =>
  page.scroller.scrollHeight - page.scroller.scrollTop - page.scroller.clientHeight < 60;
page.scroller.addEventListener("scroll", () => {
  following = nearBottom();
  page.toBottom.hidden = following;
});
function scrollDown(force = false) {
  if (force) following = true;
  if (following) page.scroller.scrollTop = page.scroller.scrollHeight;
  page.toBottom.hidden = nearBottom();
}
page.toBottom.addEventListener("click", () => scrollDown(true));

// List of chats

const ICONS = {
  Rename: "M4 16l1-4 8-8 3 3-8 8zM11 6l3 3",
  Delete: "M4 6h12M8 6V4h4v2M6 6l1 11h6l1-11",
};

function iconButton(label, title, action) {
  const button = element("button", "quiet");
  button.type = "button";
  button.setAttribute("aria-label", `${label} ${title}`);
  button.title = label;
  button.innerHTML = `<svg viewBox="0 0 20 20" aria-hidden="true"><path d="${ICONS[label]}"/></svg>`;
  button.addEventListener("click", action);
  return button;
}

function dayLabel(iso) {
  const midnight = (date) => new Date(date).setHours(0, 0, 0, 0);
  const days = Math.round((midnight(new Date()) - midnight(iso)) / 864e5);
  if (days <= 0) return "Today";
  if (days === 1) return "Yesterday";
  if (days < 7) return "Last 7 days";
  return new Date(iso).toLocaleDateString(undefined, { month: "long", year: "numeric" });
}

function drawList() {
  const focused = document.activeElement?.closest?.(".chat")?.dataset.id;
  const nodes = [];
  let label = "";
  for (const chat of chats) {
    const day = dayLabel(chat.updated_at);
    if (day !== label) nodes.push(element("h2", "", (label = day)));
    const row = element("div", `chat${chat.id === currentId ? " current" : ""}`);
    row.dataset.id = chat.id;
    const link = element("a", "", chat.title);
    link.href = `#${chat.id}`;
    link.title = chat.title;
    if (chat.id === currentId) link.setAttribute("aria-current", "page");
    row.append(
      link,
      iconButton("Rename", chat.title, () => rename(chat)),
      iconButton("Delete", chat.title, () => remove(chat)),
    );
    nodes.push(row);
  }
  page.list.replaceChildren(...nodes);
  if (focused) page.list.querySelector(`[data-id="${focused}"] a`)?.focus();
}

async function refreshList() {
  const fresh = await api.listChats();
  if (JSON.stringify(fresh) !== JSON.stringify(chats)) {
    chats = fresh;
    drawList();
  }
}

async function rename(chat) {
  const title = await askDialog({ title: "Rename chat", ok: "Rename", value: chat.title });
  if (!title) return;
  await attempt(async () => {
    await api.renameChat(chat.id, title);
    if (chat.id === currentId) setTitle(title);
    await refreshList();
  });
}

async function remove(chat) {
  const sure = await askDialog({
    title: `Delete "${chat.title}"?`,
    text: "It will be deleted for everyone who uses this chat.",
    ok: "Delete",
    danger: true,
  });
  if (!sure) return;
  await attempt(async () => {
    await api.deleteChat(chat.id);
    if (chat.id === currentId) location.hash = "";
    await refreshList();
  });
}

// Conversation

function setTitle(title) {
  page.title.textContent = title;
  document.title = title === "New chat" ? "Local chat" : `${title} - Local chat`;
}

function setBusy() {
  const busy = answering?.chatId === currentId && currentId !== null;
  page.stop.hidden = !busy;
  page.send.hidden = busy;
  page.send.disabled = sending || !page.prompt.value.trim();
}

function userMessage(content) {
  return element("div", "user", content);
}

const NOTES = {
  stopped: "Stopped",
  cut_off: "The answer reached the length limit",
  failed: "The answer was interrupted",
};

// The numbered web pages behind an answer, each once.
function sourcesOf(steps) {
  const sources = new Map();
  for (const step of steps) {
    for (const source of step.results ?? (step.url ? [step] : [])) sources.set(source.number, source);
  }
  return [...sources.values()];
}

function webLink(source) {
  const address = webAddress(source.url);
  const link = element(address ? "a" : "span", "", source.title || source.url);
  if (address) {
    link.href = address;
    link.title = address;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
  }
  return link;
}

// A copied answer keeps the pages that its numbers refer to.
function withSources(content, sources) {
  const used = sources.filter(({ number }) => content.includes(`[${number}]`));
  if (!used.length) return content;
  return `${content}\n\n${used.map(({ number, url }) => `[${number}] ${url}`).join("\n")}`;
}

// One search, or one page that was opened.
function stepView(step, running) {
  const row = element("li");
  if (step.tool === "search") {
    const label = `${running ? "Searching for" : "Searched for"} "${step.query}"`;
    if (step.results?.length) {
      const details = element("details");
      const list = element("ol");
      for (const source of step.results) {
        const item = element("li");
        item.value = source.number;
        item.append(webLink(source));
        list.append(item);
      }
      details.append(element("summary", "", label), list);
      row.append(details);
    } else {
      row.append(label);
    }
  } else if (step.tool === "read_page" && step.url) {
    row.append(running ? "Reading " : "Read ", webLink(step));
  } else {
    row.append(step.refused ? `Did not open ${step.refused}` : "Tried a tool that does not exist");
  }
  if (step.problem && !step.refused) row.append(element("div", "problem", step.problem));
  return row;
}

// One answer on the page. The same object shows a saved answer or a growing one.
function answerView() {
  const root = element("div", "assistant");
  const waiting = element("p", "waiting", "Reading");
  const thinking = element("details", "thinking");
  const summary = element("summary", "", "Thinking");
  const thought = element("div");
  const steps = element("ul", "steps");
  const text = element("div", "text");
  const foot = element("div", "answer-foot");
  thinking.append(summary, thought);
  thinking.hidden = true;
  root.append(thinking, steps, waiting, text, foot);
  const taken = [];
  let answer = "";
  let frame = 0;

  const draw = () => {
    frame = 0;
    renderMarkdown(text, answer, false, sourcesOf(taken));
    scrollDown();
  };

  return {
    root,
    wait(label) {
      waiting.textContent = label;
    },
    addStep(number, step, running) {
      taken[number] = step;
      const row = stepView(step, running);
      if (steps.children[number]) steps.children[number].replaceWith(row);
      else steps.append(row);
      waiting.hidden = running;
      waiting.textContent = "Reading what was found";
      scrollDown();
    },
    addThinking(piece) {
      waiting.hidden = true;
      if (thinking.hidden) thinking.hidden = false, (thinking.open = true);
      thought.append(piece);
      scrollDown();
    },
    addAnswer(piece) {
      waiting.hidden = true;
      if (!answer && !thinking.hidden) {
        thinking.open = false;
        summary.textContent = "Show thinking";
      }
      answer += piece;
      frame ||= requestAnimationFrame(draw);
    },
    finish(message, isLast) {
      cancelAnimationFrame(frame);
      waiting.hidden = true;
      thinking.hidden = !message.thinking;
      thought.textContent = message.thinking;
      summary.textContent = "Show thinking";
      if (message.content) thinking.open = false;
      steps.replaceChildren(...message.steps.map((step) => stepView(step, false)));
      const sources = sourcesOf(message.steps);
      renderMarkdown(text, message.content, true, sources);
      foot.replaceChildren();
      if (message.content) {
        const button = element("button", "quiet", "Copy");
        button.type = "button";
        button.addEventListener("click", () => copy(button, withSources(message.content, sources)));
        foot.append(button);
      }
      if (isLast) foot.append(retryButton());
      if (message.tokens && message.seconds) {
        foot.append(element("span", "", `${(message.tokens / message.seconds).toFixed(1)} tokens per second`));
      }
      if (NOTES[message.status]) foot.append(element("span", "note", NOTES[message.status]));
    },
  };
}

function retryButton() {
  const button = element("button", "quiet retry", "Try again");
  button.type = "button";
  button.addEventListener("click", retry);
  return button;
}

function drawMessages(messages, isAnswering) {
  page.messages.replaceChildren();
  messages.forEach((message, index) => {
    if (message.role === "user") {
      page.messages.append(userMessage(message.content));
    } else {
      const view = answerView();
      view.finish(message, index === messages.length - 1 && !isAnswering);
      page.messages.append(view.root);
    }
  });
  if (messages.at(-1)?.role === "user" && !isAnswering) offerRetry();
  page.welcome.hidden = messages.length > 0;
}

function offerRetry() {
  const row = element("div", "answer-foot");
  row.append(retryButton(), element("span", "", "This message has no answer yet."));
  page.messages.append(row);
}

function leaveAnswer() {
  // Only this page stops listening. The server finishes the answer and saves it.
  answering?.controller.abort();
  answering = null;
}

async function openChat(id, keepScroll = false) {
  leaveAnswer();
  // Searching is a choice for one chat, so another chat starts without it.
  if (id !== currentId) setSearch(false);
  currentId = id;
  if (!keepScroll) showNotice("");
  if (!id) {
    currentVersion = null;
    setTitle("New chat");
    drawMessages([], false);
    drawList();
    setBusy();
    return;
  }
  drawList();
  setBusy();
  try {
    const chat = await api.getChat(id);
    if (currentId !== id) return;
    currentVersion = chat.updated_at;
    setTitle(chat.title);
    const position = page.scroller.scrollTop;
    drawMessages(chat.messages, chat.answering);
    if (keepScroll && !following) page.scroller.scrollTop = position;
    else scrollDown(true);
    if (chat.answering) follow(id, "GET", "stream");
  } catch (error) {
    if (currentId !== id) return;
    if (error.status === 404) location.hash = "";
    showNotice(error.message);
  }
}

// Shows an answer while it is written. Returns false if it could not start.
async function follow(id, method, path, body) {
  const controller = new AbortController();
  const mine = { chatId: id, controller };
  const view = answerView();
  let started = false;
  let finished = false;
  answering = mine;
  setBusy();
  try {
    for await (const event of readAnswer(method, `conversations/${id}/${path}`, body, controller.signal)) {
      if (!started) {
        started = true;
        sending = false;
        if (path === "messages") {
          page.messages.append(userMessage(event.message.content));
          page.welcome.hidden = true;
        }
        page.messages.querySelectorAll(".retry").forEach((button) => button.remove());
        page.messages.append(view.root);
        scrollDown(true);
        refreshList().catch(() => {});
      }
      if (event.type === "waiting") view.wait("Waiting for another answer to finish");
      if (event.type === "started") view.wait("Reading");
      if (event.type === "step") view.addStep(event.number, event.step, event.running);
      if (event.type === "thinking") view.addThinking(event.text);
      if (event.type === "answer") view.addAnswer(event.text);
      if (event.type === "error") showNotice(event.text);
      if (event.type === "done") {
        finished = true;
        if (event.message) {
          view.finish(event.message, true);
        } else {
          view.root.remove();
          offerRetry();
        }
        scrollDown();
      }
    }
    if (!finished) throw new api.ApiError("", 0);
  } catch (error) {
    if (answering !== mine) return started; // the reader moved to another chat
    if (started) {
      view.wait("Connection lost. Reconnecting");
      answering = null;
      setBusy();
      setTimeout(() => currentId === id && !answering && openChat(id, true), 2000);
      return true;
    }
    if (error.status === 404 && path === "stream") {
      answering = null;
      openChat(id, true); // it finished just before we joined
      return true;
    }
    showNotice(error.message);
    return false;
  } finally {
    if (answering === mine) answering = null;
    setBusy();
  }
  await attempt(async () => {
    await refreshList();
    currentVersion = chats.find((chat) => chat.id === id)?.updated_at ?? currentVersion;
  });
  return true;
}

async function send() {
  const content = page.prompt.value;
  if (!content.trim() || sending || (answering && answering.chatId === currentId)) return;
  showNotice("");
  sending = true;
  setBusy();
  let id = currentId;
  let created = false;
  try {
    if (!id) {
      id = (await api.createChat(content.slice(0, 200))).id;
      created = true;
      currentId = id;
      history.pushState(null, "", `#${id}`);
      setTitle(content.trim().replace(/\s+/g, " ").slice(0, 60));
    }
    page.prompt.value = "";
    fitPrompt();
    const ok = await follow(id, "POST", "messages", {
      content, thinking: page.thinking.checked, search: page.search.checked,
    });
    if (!ok) {
      // Nothing was saved, so give the text back.
      if (!page.prompt.value) page.prompt.value = content;
      fitPrompt();
      if (created) {
        await api.deleteChat(id).catch(() => {});
        if (currentId === id) {
          currentId = null;
          history.replaceState(null, "", location.pathname);
          setTitle("New chat");
        }
        await refreshList().catch(() => {});
      }
    }
  } catch (error) {
    showNotice(error.message);
  } finally {
    sending = false;
    setBusy();
  }
}

async function retry() {
  if (answering || !currentId) return;
  showNotice("");
  const id = currentId;
  const last = page.messages.lastElementChild;
  const wasAnswer = last?.classList.contains("assistant") || last?.classList.contains("answer-foot");
  if (wasAnswer) last.hidden = true;
  const ok = await follow(id, "POST", "retry", {
    thinking: page.thinking.checked, search: page.search.checked,
  });
  if (wasAnswer) ok ? last.remove() : (last.hidden = false);
}

// Input box

function fitPrompt() {
  page.prompt.style.height = "auto";
  page.prompt.style.height = `${page.prompt.scrollHeight}px`;
  setBusy();
}
page.prompt.addEventListener("input", fitPrompt);
page.prompt.addEventListener("keydown", (event) => {
  const touch = matchMedia("(pointer: coarse)").matches;
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing && !touch) {
    event.preventDefault();
    send();
  }
});
page.form.addEventListener("submit", (event) => {
  event.preventDefault();
  send();
});
page.stop.addEventListener("click", () => attempt(() => api.stopAnswer(currentId)));
page.thinking.addEventListener("change", () =>
  localStorage.setItem("thinking", page.thinking.checked));

function setSearch(on) {
  page.search.checked = on;
  page.privacy.textContent = on
    ? "Answers come from the model on this Mac. Search words go to DuckDuckGo."
    : "Answers come from the model on this Mac. Nothing is sent to the internet.";
}
page.search.addEventListener("change", () => setSearch(page.search.checked));

// Navigation

function toggleSidebar(open) {
  document.body.classList.toggle("sidebar-open", open);
  $("open-sidebar").setAttribute("aria-expanded", open);
}
$("open-sidebar").addEventListener("click", () => toggleSidebar(true));
$("shade").hidden = true;
$("shade").addEventListener("click", () => toggleSidebar(false));
document.addEventListener("keydown", (event) => event.key === "Escape" && toggleSidebar(false));
page.list.addEventListener("click", (event) => event.target.closest("a") && toggleSidebar(false));
$("new-chat").addEventListener("click", () => {
  toggleSidebar(false);
  if (currentId) location.hash = "";
  page.prompt.focus();
});
const idFromAddress = () => (/^#[0-9a-f]{32}$/.test(location.hash) ? location.hash.slice(1) : null);
window.addEventListener("hashchange", () => {
  if (idFromAddress() !== currentId) openChat(idFromAddress());
});

// Status, and news from the other people who share these chats

async function checkStatus() {
  const status = await api.status();
  page.modelLine.textContent = `Model: ${status.model}`;
  page.thinkingSwitch.hidden = !status.thinking;
  page.searchSwitch.hidden = !status.search;
  if (!status.search) setSearch(false);
  if (!page.thinking.dataset.set) {
    page.thinking.dataset.set = "1";
    const saved = localStorage.getItem("thinking");
    page.thinking.checked = saved === null ? status.thinking_default : saved === "true";
  }
  if (status.problem) showNotice(status.problem);
  return status.ready;
}

let ready = false;
async function lookForNews() {
  if (document.hidden) return;
  try {
    if (!ready) {
      ready = await checkStatus();
      if (ready) showNotice("");
    }
    await refreshList();
    if (!currentId || answering || sending) return;
    const chat = chats.find((c) => c.id === currentId);
    if (!chat) {
      location.hash = "";
      showNotice("Someone deleted this chat.");
    } else if (chat.answering || (currentVersion && chat.updated_at !== currentVersion)) {
      openChat(currentId, true);
    }
  } catch (error) {
    ready = false;
    showNotice(error.message);
  }
}

await attempt(refreshList);
await openChat(idFromAddress());
await lookForNews();
fitPrompt();
setInterval(lookForNews, 5000);
document.addEventListener("visibilitychange", lookForNews);
