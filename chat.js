var memStore = {};
var sessions = [];
var activeSessionId = "";

function getVal(k) {
  try { return localStorage.getItem(k); } catch (e) { return memStore[k] || ""; }
}

function setVal(k, v) {
  memStore[k] = v;
  try { localStorage.setItem(k, v); } catch (e) {}
}

function escapeHtml(s) {
  return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function saveSessions() {
  setVal("ai_chat_sessions", JSON.stringify(sessions));
  setVal("ai_active_session", activeSessionId);
}

function loadSessions() {
  try {
    var raw = getVal("ai_chat_sessions");
    if (raw) sessions = JSON.parse(raw);
  } catch (e) { sessions = []; }
  if (!Array.isArray(sessions) || sessions.length === 0) {
    var firstId = "chat_" + Date.now();
    sessions = [{ id: firstId, title: "Чат 1", messages: [] }];
    activeSessionId = firstId;
    saveSessions();
  } else {
    var savedActive = getVal("ai_active_session");
    var exists = false;
    for (var i = 0; i < sessions.length; i++) {
      if (sessions[i].id === savedActive) { exists = true; break; }
    }
    activeSessionId = exists ? savedActive : sessions[0].id;
  }
}

function getCurrentSession() {
  for (var i = 0; i < sessions.length; i++) {
    if (sessions[i].id === activeSessionId) return sessions[i];
  }
  return sessions[0];
}

function renderSessionSelector() {
  var sel = document.getElementById("chatSessionSelect");
  sel.innerHTML = "";
  for (var i = 0; i < sessions.length; i++) {
    var opt = document.createElement("option");
    opt.value = sessions[i].id;
    opt.textContent = sessions[i].title + " (" + sessions[i].messages.length + ")";
    if (sessions[i].id === activeSessionId) opt.selected = true;
    sel.appendChild(opt);
  }
}

function renderChatMessages() {
  var box = document.getElementById("chatBox");
  box.innerHTML = "";
  var sess = getCurrentSession();
  if (!sess || sess.messages.length === 0) {
    var welcome = document.createElement("div");
    welcome.className = "message bot";
    welcome.innerHTML = "<div class='msg-header'>Система</div>Чат «" + escapeHtml(sess.title) + "» пуст. Введите сообщение ниже или создайте новый чат кнопкой «+ Новый чат».";
    box.appendChild(welcome);
    return;
  }
  for (var i = 0; i < sess.messages.length; i++) {
    var m = sess.messages[i];
    var div = document.createElement("div");
    div.className = "message " + (m.role === "user" ? "user" : "bot");
    if (m.role === "user") {
      div.textContent = m.text;
    } else {
      div.innerHTML = "<div class='msg-header'>" + escapeHtml(m.sender || "ИИ") + "</div>" + escapeHtml(m.text);
    }
    box.appendChild(div);
  }
  box.scrollTop = box.scrollHeight;
}

function createNewChat(customTitle) {
  var newId = "chat_" + Date.now();
  var title = customTitle || ("Чат " + (sessions.length + 1));
  sessions.unshift({ id: newId, title: title, messages: [] });
  activeSessionId = newId;
  saveSessions();
  renderSessionSelector();
  renderChatMessages();
}

function addMsgToDOM(role, title, text) {
  var box = document.getElementById("chatBox");
  var div = document.createElement("div");
  div.className = "message " + role;
  if (role === "bot") {
    div.innerHTML = "<div class='msg-header'>" + escapeHtml(title) + "</div>" + escapeHtml(text);
  } else {
    div.textContent = text;
  }
  box.appendChild(div);
  box.scrollTop = box.scrollHeight;
  return div;
}

function updateQuotaDisplay() {
  var sel = document.getElementById("modelSelect");
  var opt = sel.options[sel.selectedIndex];
  var max = parseInt(opt.getAttribute("data-max"), 10);
  var rpm = opt.getAttribute("data-rpm");
  var tier = opt.getAttribute("data-tier");
  var desc = opt.getAttribute("data-desc");
  var dayKey = "q_" + new Date().toISOString().slice(0, 10) + "_" + opt.value;
  var used = parseInt(getVal(dayKey) || "0", 10);
  var left = Math.max(0, max - used);

  var badge = document.getElementById("limitBadge");
  badge.textContent = "Осталось: " + left + " / " + max + " (" + rpm + "/мин)";
  badge.className = "limit-badge limit-" + tier;
  document.getElementById("modelDesc").textContent = desc;
}

function getGasUrl() {
  var inp = document.getElementById("gasUrlInput");
  var v = inp.value.trim();
  if (v) {
    setVal("gas_url", v);
    return v;
  }
  var saved = getVal("gas_url");
  if (saved) {
    inp.value = saved;
    return saved;
  }
  document.getElementById("settingsPanel").style.display = "flex";
  inp.focus();
  return "";
}

document.getElementById("btn-toggle-settings").onclick = function() {
  var p = document.getElementById("settingsPanel");
  p.style.display = (p.style.display === "none") ? "flex" : "none";
};

document.getElementById("btn-save-settings").onclick = function() {
  var v = document.getElementById("gasUrlInput").value.trim();
  setVal("gas_url", v);
  if (v) {
    document.getElementById("settingsPanel").style.display = "none";
    addMsgToDOM("bot", "Система", "Ссылка успешно сохранена.");
  } else {
    addMsgToDOM("bot", "Система", "Поле пустое — вставьте ссылку на скрипт.");
  }
};

document.getElementById("btn-new-chat").onclick = function() {
  createNewChat();
};

document.getElementById("chatSessionSelect").onchange = function() {
  activeSessionId = this.value;
  saveSessions();
  renderChatMessages();
};

document.getElementById("btn-rename-chat").onclick = function() {
  var sess = getCurrentSession();
  if (!sess) return;
  var newName = prompt("Введите новое название чата:", sess.title);
  if (newName && newName.trim()) {
    sess.title = newName.trim();
    saveSessions();
    renderSessionSelector();
    renderChatMessages();
  }
};

document.getElementById("btn-delete-chat").onclick = function() {
  if (sessions.length <= 1) {
    var sess = getCurrentSession();
    sess.messages = [];
    sess.title = "Чат 1";
    saveSessions();
    renderSessionSelector();
    renderChatMessages();
    return;
  }
  var nextSessions = [];
  for (var i = 0; i < sessions.length; i++) {
    if (sessions[i].id !== activeSessionId) nextSessions.push(sessions[i]);
  }
  sessions = nextSessions;
  activeSessionId = sessions[0].id;
  saveSessions();
  renderSessionSelector();
  renderChatMessages();
};

document.getElementById("modelSelect").onchange = updateQuotaDisplay;

document.getElementById("btn-reset-quota").onclick = function() {
  var sel = document.getElementById("modelSelect");
  var dayKey = "q_" + new Date().toISOString().slice(0, 10) + "_" + sel.value;
  setVal(dayKey, "0");
  updateQuotaDisplay();
};

document.getElementById("btn-clear-chat").onclick = function() {
  var sess = getCurrentSession();
  if (sess) {
    sess.messages = [];
    saveSessions();
    renderSessionSelector();
    renderChatMessages();
  }
};

function sendChatMsg() {
  var url = getGasUrl();
  if (!url) {
    addMsgToDOM("bot", "Система", "Вставьте ссылку Google Apps Script в поле сверху и нажмите «Сохранить».");
    return;
  }
  var inp = document.getElementById("userInput");
  var txt = inp.value.trim();
  if (!txt) return;

  var sel = document.getElementById("modelSelect");
  var model = sel.value;
  var modelName = sel.options[sel.selectedIndex].text;
  var sess = getCurrentSession();

  if (sess.messages.length === 0 && sess.title.indexOf("Чат ") === 0) {
    sess.title = txt.slice(0, 28) + (txt.length > 28 ? "..." : "");
  }

  sess.messages.push({ role: "user", text: txt });
  saveSessions();
  renderSessionSelector();
  renderChatMessages();
  inp.value = "";

  var apiContents = [];
  for (var i = 0; i < sess.messages.length; i++) {
    apiContents.push({
      role: sess.messages[i].role === "user" ? "user" : "model",
      parts: [{ text: sess.messages[i].text }]
    });
  }

  var wait = addMsgToDOM("bot", modelName, "Думаю...");

  fetch(url, {
    method: "POST",
    body: JSON.stringify({ action: "chat", model: model, contents: apiContents })
  })
  .then(function(r) { return r.json(); })
  .then(function(d) {
    if (d.error) {
      wait.innerHTML = "<div class='msg-header'>" + escapeHtml(modelName) + "</div>Ошибка: " + escapeHtml(d.error);
    } else {
      sess.messages.push({ role: "model", sender: modelName, text: d.reply });
      saveSessions();
      renderSessionSelector();
      renderChatMessages();

      var dayKey = "q_" + new Date().toISOString().slice(0, 10) + "_" + model;
      var used = parseInt(getVal(dayKey) || "0", 10) + 1;
      setVal(dayKey, String(used));
      updateQuotaDisplay();
    }
  })
  .catch(function(err) {
    wait.innerHTML = "<div class='msg-header'>" + escapeHtml(modelName) + "</div>Ошибка сети: " + escapeHtml(err.toString());
  });
}

document.getElementById("btn-send-chat").onclick = sendChatMsg;
document.getElementById("userInput").onkeydown = function(e) {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    sendChatMsg();
  }
};

function moveTextToChat(txt) {
  var radio = document.getElementById("r-chat");
  if (radio) radio.checked = true;
  createNewChat("Разбор: " + txt.slice(0, 20) + "...");
  var inp = document.getElementById("userInput");
  inp.value = "Кратко перескажи и разбери суть:\n\n" + txt;
  inp.focus();
}

document.getElementById("btn-fetch-yt").onclick = function() {
  var url = getGasUrl();
  if (!url) return;
  var feed = document.getElementById("ytFeed");
  feed.innerHTML = "<div class='card'>Загрузка видео...</div>";

  fetch(url, {
    method: "POST",
    body: JSON.stringify({
      action: "youtube",
      mode: document.getElementById("ytMode").value,
      query: document.getElementById("ytQuery").value
    })
  })
  .then(function(r) { return r.json(); })
  .then(function(d) {
    if (d.error) { feed.innerHTML = "<div class='card'>Ошибка: " + escapeHtml(d.error) + "</div>"; return; }
    feed.innerHTML = "";
    var items = d.items || [];
    for (var i = 0; i < items.length; i++) {
      (function(it) {
        var c = document.createElement("div");
        c.className = "card";
        c.innerHTML = "<div class='card-title'>" + escapeHtml(it.title) + "</div><div class='card-body'>" + escapeHtml(it.description) + "</div><div class='card-footer'><span>" + escapeHtml(it.channelTitle) + "</span><div><a href='" + escapeHtml(it.url) + "' target='_blank'>Открыть</a> <button type='button' class='icon-btn'>В новый чат</button></div></div>";
        c.querySelector("button").onclick = function() { moveTextToChat(it.title + "\n" + it.description); };
        feed.appendChild(c);
      })(items[i]);
    }
  })
  .catch(function(err) { feed.innerHTML = "<div class='card'>Ошибка: " + escapeHtml(err.toString()) + "</div>"; });
};

document.getElementById("btn-fetch-tg").onclick = function() {
  var url = getGasUrl();
  if (!url) return;
  var feed = document.getElementById("tgFeed");
  feed.innerHTML = "<div class='card'>Загрузка постов...</div>";

  fetch(url, {
    method: "POST",
    body: JSON.stringify({
      action: "telegram",
      channel: document.getElementById("tgChannel").value,
      translate: document.getElementById("tgTranslate").checked
    })
  })
  .then(function(r) { return r.json(); })
  .then(function(d) {
    if (d.error) { feed.innerHTML = "<div class='card'>Ошибка: " + escapeHtml(d.error) + "</div>"; return; }
    feed.innerHTML = "";
    var items = d.items || [];
    for (var i = 0; i < items.length; i++) {
      (function(it) {
        var c = document.createElement("div");
        c.className = "card";
        c.innerHTML = "<div class='card-body'>" + escapeHtml(it.text) + "</div><div class='card-footer'><a href='" + escapeHtml(it.url) + "' target='_blank'>Оригинал</a><button type='button' class='icon-btn'>В новый чат</button></div>";
        c.querySelector("button").onclick = function() { moveTextToChat(it.text); };
        feed.appendChild(c);
      })(items[i]);
    }
  })
  .catch(function(err) { feed.innerHTML = "<div class='card'>Ошибка: " + escapeHtml(err.toString()) + "</div>"; });
};

document.getElementById("btn-fetch-x").onclick = function() {
  var url = getGasUrl();
  if (!url) return;
  var feed = document.getElementById("xFeed");
  feed.innerHTML = "<div class='card'>Загрузка твитов...</div>";

  fetch(url, {
    method: "POST",
    body: JSON.stringify({
      action: "x",
      user: document.getElementById("xUser").value,
      translate: document.getElementById("xTranslate").checked
    })
  })
  .then(function(r) { return r.json(); })
  .then(function(d) {
    if (d.error) { feed.innerHTML = "<div class='card'>Ошибка: " + escapeHtml(d.error) + "</div>"; return; }
    feed.innerHTML = "";
    var items = d.items || [];
    for (var i = 0; i < items.length; i++) {
      (function(it) {
        var c = document.createElement("div");
        c.className = "card";
        c.innerHTML = "<div class='card-body'>" + escapeHtml(it.text) + "</div><div class='card-footer'><span>" + escapeHtml(it.date || "") + "</span><div><a href='" + escapeHtml(it.url) + "' target='_blank'>Открыть</a> <button type='button' class='icon-btn'>В новый чат</button></div></div>";
        c.querySelector("button").onclick = function() { moveTextToChat(it.text); };
        feed.appendChild(c);
      })(items[i]);
    }
  })
  .catch(function(err) { feed.innerHTML = "<div class='card'>Ошибка: " + escapeHtml(err.toString()) + "</div>"; });
};

var saved = getVal("gas_url");
if (saved) {
  document.getElementById("gasUrlInput").value = saved;
  document.getElementById("settingsPanel").style.display = "none";
}
loadSessions();
renderSessionSelector();
renderChatMessages();
updateQuotaDisplay();
