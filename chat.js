var chatHistory = [];
var memStore = {};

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

function addMsg(role, title, text) {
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
    addMsg("bot", "Система", "Ссылка успешно сохранена.");
  } else {
    addMsg("bot", "Система", "Поле пустое — вставьте ссылку на скрипт.");
  }
};

document.getElementById("modelSelect").onchange = updateQuotaDisplay;

document.getElementById("btn-reset-quota").onclick = function() {
  var sel = document.getElementById("modelSelect");
  var dayKey = "q_" + new Date().toISOString().slice(0, 10) + "_" + sel.value;
  setVal(dayKey, "0");
  updateQuotaDisplay();
};

document.getElementById("btn-clear-chat").onclick = function() {
  chatHistory = [];
  document.getElementById("chatBox").innerHTML = "";
};

function sendChatMsg() {
  var url = getGasUrl();
  if (!url) {
    addMsg("bot", "Система", "Вставьте ссылку Google Apps Script в поле сверху и нажмите «Сохранить».");
    return;
  }
  var inp = document.getElementById("userInput");
  var txt = inp.value.trim();
  if (!txt) return;

  var sel = document.getElementById("modelSelect");
  var model = sel.value;
  var modelName = sel.options[sel.selectedIndex].text;

  addMsg("user", "Вы", txt);
  inp.value = "";
  chatHistory.push({ role: "user", parts: [{ text: txt }] });

  var wait = addMsg("bot", modelName, "Думаю...");

  fetch(url, {
    method: "POST",
    body: JSON.stringify({ action: "chat", model: model, contents: chatHistory })
  })
  .then(function(r) { return r.json(); })
  .then(function(d) {
    if (d.error) {
      wait.innerHTML = "<div class='msg-header'>" + escapeHtml(modelName) + "</div>Ошибка: " + escapeHtml(d.error);
    } else {
      wait.innerHTML = "<div class='msg-header'>" + escapeHtml(modelName) + "</div>" + escapeHtml(d.reply);
      chatHistory.push({ role: "model", parts: [{ text: d.reply }] });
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
        c.innerHTML = "<div class='card-title'>" + escapeHtml(it.title) + "</div><div class='card-body'>" + escapeHtml(it.description) + "</div><div class='card-footer'><span>" + escapeHtml(it.channelTitle) + "</span><div><a href='" + escapeHtml(it.url) + "' target='_blank'>Открыть</a> <button type='button' class='icon-btn'>В чат</button></div></div>";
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
        c.innerHTML = "<div class='card-body'>" + escapeHtml(it.text) + "</div><div class='card-footer'><a href='" + escapeHtml(it.url) + "' target='_blank'>Оригинал</a><button type='button' class='icon-btn'>В чат</button></div>";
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
        c.innerHTML = "<div class='card-body'>" + escapeHtml(it.text) + "</div><div class='card-footer'><span>" + escapeHtml(it.date || "") + "</span><div><a href='" + escapeHtml(it.url) + "' target='_blank'>Открыть</a> <button type='button' class='icon-btn'>В чат</button></div></div>";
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
updateQuotaDisplay();
