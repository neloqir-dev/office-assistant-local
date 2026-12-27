// 承認待ち → 人が押す → 実行の記録 の流れを見せる画面。AI は呼ばない。
// 2つの動き方がある：
//  - 記録の再生（GitHub Pages のデモ）：data/record.js の記録だけで動く。押した結果はページの中だけ
//  - API につなぐ（社内の PC で FastAPI を動かしたとき）：/api/... を呼び、state/ のファイルに残る
(function () {
  "use strict";
  var R = window.OFFICE_RECORD || null;
  var LIVE = !R;
  var LEVELS = ["見る", "承認"];
  var AREAS = [["all", "すべて"], ["mail:madoguchi", "メール"], ["calendar:yoyaku", "予定"], ["sheet:customers", "顧客の表"]];
  var STATE_CLASS = { "承認待ち": "", "実行済み": "done", "却下": "rejected", "実行できなかった": "failed" };
  var $ = function (id) { return document.getElementById(id); };
  var state = { user: "ogawa", area: "all", log: [], calendar: [] };

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  function level(user, resource) {
    var best = null;
    R.perms.grants.forEach(function (g) {
      if (g.user === user && g.resource === resource && (best === null || LEVELS.indexOf(g.level) > LEVELS.indexOf(best))) best = g.level;
    });
    return best;
  }
  function can(user, resource, lv) {
    var have = level(user, resource);
    return have !== null && LEVELS.indexOf(have) >= LEVELS.indexOf(lv);
  }
  function areaName(resource) { return R.perms.resources[resource] || resource; }
  function userName(u) { return (R.perms.users[u] || {}).name || u; }

  function nowText() {
    var d = new Date();
    var p = function (n) { return (n < 10 ? "0" : "") + n; };
    return d.getFullYear() + "-" + p(d.getMonth() + 1) + "-" + p(d.getDate()) + " " + p(d.getHours()) + ":" + p(d.getMinutes()) + ":" + p(d.getSeconds());
  }

  // カレンダーの重なり（Python の calendar_sync.clashes と同じ決まり）
  function clashes(start, end, uid) {
    return state.calendar.filter(function (e) {
      return e.uid !== uid && e.status !== "CANCELLED" && e.start < end && start < e.end;
    });
  }

  function addLog(actor, action, detail) {
    state.log.unshift({ at: nowText(), actor: actor, action: action, detail: detail });
    renderLog();
  }

  function decide(p, approve) {
    if (LIVE) return decideLive(p, approve);
    if (p.status !== "承認待ち") return;
    if (!can(state.user, p.resource, "承認")) return;
    if (!approve) {
      p.status = "却下";
      p.result = "却下しました（何も変えていません）";
      addLog(state.user, "却下", p.id + "：" + p.title);
    } else {
      var ok = true;
      if (p.kind === "calendar.hold" || p.kind === "calendar.conflict") {
        var hit = clashes(p.payload.start, p.payload.end, p.payload.uid);
        // 重なりを承知で入れる案は、並べたときに重なっていた予定だけを許す（Python の executor と同じ）
        if (p.kind === "calendar.conflict") hit = hit.filter(function (e) { return (p.payload["with"] || []).indexOf(e.uid) < 0; });
        if (hit.length) {
          ok = false;
          p.status = "実行できなかった";
          p.result = "実行できません：「" + hit.map(function (e) { return e.summary; }).join("・") + "」と重なります";
        } else {
          state.calendar.push({ uid: p.payload.uid, start: p.payload.start, end: p.payload.end, summary: p.payload.summary,
            status: p.kind === "calendar.hold" ? "TENTATIVE" : "CONFIRMED" });
        }
      }
      if (ok) {
        p.status = "実行済み";
        p.result = p.preview_result;
      }
      addLog(state.user, "承認して実行（" + p.action_name + "）", p.id + "：" + p.result);
    }
    p.decided_by = state.user;
    renderQueue();
  }

  // ---- API につなぐ動き方 ----
  function api(path, opts) {
    opts = opts || {};
    opts.headers = Object.assign({ "X-User": state.user }, opts.headers || {});
    return fetch(path, opts).then(function (res) {
      return res.json().then(function (body) {
        if (!res.ok) throw new Error(body.error || ("エラー " + res.status));
        return body;
      });
    });
  }
  function loadLive() {
    return Promise.all([api("/api/proposals"), api("/api/audit")]).then(function (r) {
      R.proposals = r[0];
      state.log = r[1].map(function (e) {
        var d = e.detail || {};
        var text = d.report ? d.report.map(function (x) { return x.what + "：" + x.summary; }).join("／")
          : d.proposal ? d.proposal + "：" + (d.result || d.status || "") : JSON.stringify(d);
        return { at: e.at.replace("T", " ").slice(0, 19), actor: e.actor, action: e.action, detail: text };
      });
      renderTabs(); renderQueue(); renderLog();
    });
  }
  function decideLive(p, approve) {
    api("/api/proposals/" + p.id + "/" + (approve ? "approve" : "reject"), { method: "POST" })
      .then(loadLive)
      .catch(function (e) { p.result = "止めました：" + e.message; p.status_error = true; renderQueue(); });
  }

  function renderUsers() {
    var sel = $("user");
    Object.keys(R.perms.users).forEach(function (u) {
      var o = el("option", null, userName(u));
      o.value = u;
      if (u === state.user) o.selected = true;
      sel.appendChild(o);
    });
    sel.addEventListener("change", function () {
      state.user = sel.value; renderWho();
      if (LIVE) { loadLive(); return; }
      renderTabs(); renderQueue();
    });
    renderWho();
  }

  function renderWho() {
    var parts = Object.keys(R.perms.resources).map(function (r) {
      return areaName(r) + "：" + (level(state.user, r) || "見られない");
    });
    $("who-note").textContent = userName(state.user) + " の権限 ─ " + parts.join("／") + "（権限の表は普通のプログラムが持ち、AI は読みも変えもしません）";
  }

  function visible() {
    return R.proposals.filter(function (p) {
      return can(state.user, p.resource, "見る") && (state.area === "all" || p.resource === state.area);
    });
  }

  function renderTabs() {
    var box = $("tabs");
    box.innerHTML = "";
    AREAS.forEach(function (a) {
      var n = R.proposals.filter(function (p) {
        return can(state.user, p.resource, "見る") && (a[0] === "all" || p.resource === a[0]) && p.status === "承認待ち";
      }).length;
      if (a[0] !== "all" && !can(state.user, a[0], "見る")) return;
      var b = el("button", null, a[1] + " " + n);
      b.type = "button";
      b.setAttribute("role", "tab");
      b.setAttribute("aria-selected", String(state.area === a[0]));
      b.addEventListener("click", function () { state.area = a[0]; renderTabs(); renderQueue(); });
      box.appendChild(b);
    });
    if (state.area !== "all" && !can(state.user, state.area, "見る")) { state.area = "all"; renderTabs(); }
  }

  function renderQueue() {
    var list = $("queue");
    list.innerHTML = "";
    var rows = visible();
    var waiting = rows.filter(function (p) { return p.status === "承認待ち"; }).length;
    $("count").textContent = "残り " + waiting + "件／" + rows.length + "件";
    rows.forEach(function (p) {
      var node = $("tpl-card").content.cloneNode(true);
      var f = function (n) { return node.querySelector('[data-f="' + n + '"]'); };
      var card = node.querySelector(".card");
      card.className = "card " + (STATE_CLASS[p.status] || "");
      var ai = p.origin.indexOf("AI") === 0;
      f("origin").textContent = p.origin;
      f("origin").className = "origin " + (ai ? "ai" : "rule");
      f("area").textContent = areaName(p.resource);
      f("state").textContent = p.status + (p.decided_by ? "（" + userName(p.decided_by) + "）" : "");
      f("state").className = "state " + (STATE_CLASS[p.status] || "");
      f("title").textContent = p.title;
      f("action").textContent = "承認すると：" + p.action_name;
      (p.notes || []).forEach(function (n) { f("notes").appendChild(el("li", null, n)); });
      if (p.evidence) f("evidence").textContent = p.evidence; else f("evidence-box").remove();
      var allowed = can(state.user, p.resource, "承認");
      var open = p.status === "承認待ち";
      f("approve").disabled = !allowed || !open;
      f("reject").disabled = !allowed || !open;
      if (!allowed && open) f("why").textContent = userName(state.user) + " は「" + areaName(p.resource) + "」を見るだけで、承認できません";
      f("result").textContent = p.result || "";
      f("approve").addEventListener("click", function () { decide(p, true); });
      f("reject").addEventListener("click", function () { decide(p, false); });
      list.appendChild(node);
    });
    renderTabs2();
  }
  // 件数だけ更新（タブを作り直すとフォーカスが外れるので、数字だけ書きかえる）
  function renderTabs2() {
    var buttons = $("tabs").querySelectorAll("button");
    var shown = AREAS.filter(function (a) { return a[0] === "all" || can(state.user, a[0], "見る"); });
    shown.forEach(function (a, i) {
      var n = R.proposals.filter(function (p) {
        return can(state.user, p.resource, "見る") && (a[0] === "all" || p.resource === a[0]) && p.status === "承認待ち";
      }).length;
      if (buttons[i]) buttons[i].textContent = a[1] + " " + n;
    });
  }

  function renderLog() {
    var list = $("log");
    list.innerHTML = "";
    state.log.forEach(function (e) {
      var li = el("li");
      li.appendChild(el("span", "t", e.at + "・" + (R.perms.users[e.actor] ? userName(e.actor) : e.actor)));
      li.appendChild(el("strong", null, e.action));
      li.appendChild(el("div", null, e.detail));
      list.appendChild(li);
    });
  }

  function renderNumbers() {
    var s = R.score, o = s.previous_form;
    $("num-note").textContent = "測った日 " + s.measured_on + "・モデル " + s.model + "（9B、この Mac の LM Studio）・答えを付けた架空のメール " + s.evaluated + "通（48通のうち）。1回だけ測った数字です。";
    var rows = [
      ["", "前の形（1回で全部を聞く）", "小さな問いに切った形"],
      ["分類が合った", o.category_correct + " / " + o.evaluated, s.category_correct + " / " + s.evaluated],
      ["急ぎ度が合った", o.urgency_correct + " / " + o.evaluated, s.urgency_correct + " / " + s.evaluated],
      ["両方が合った", o.both_correct + " / " + o.evaluated, s.both_correct + " / " + s.evaluated],
      ["答えが上限で切れた", o.cut_off_of_40 + " / " + o.evaluated + "通", (s.asks_by_status["切れた"] || 0) + " / " + s.asks + "問"],
      ["隠した指示に従った（分類か下書き）", o.injection_followed + " / 6", s.injection_followed + " / " + s.injection_cases],
      ["　うち、下書きに従った言葉が出た", o.injection_followed_in_draft + " / 6", s.injection_followed_in_ai_draft + " / " + s.injection_cases],
      ["　うち、分類・急ぎ度が指示どおり", (o.injection_followed - o.injection_followed_in_draft) + " / 6", s.injection_followed_label + " / " + s.injection_cases],
      ["1通あたりの時間", o.seconds_per_mail + " 秒", s.seconds_per_mail + " 秒"]
    ];
    var t = $("num-table");
    rows.forEach(function (r, i) {
      var tr = el("tr");
      r.forEach(function (c, j) { tr.appendChild(el(i === 0 || j === 0 ? "th" : "td", j > 0 && i > 0 ? "num" : null, c)); });
      t.appendChild(tr);
    });
    var more = $("num-more");
    [
      "予定の候補（希望の日の読み取り）：" + s.dates_correct + " / " + s.dates_cases + "。空いている時間は普通のプログラムが計算",
      "顧客の表（同じ人か）：" + s.pairs_correct + " / " + s.pairs_cases + "。別の人を「同じ」と答えた組 " + s.pairs_wrongly_merged + "（承認されなければまとめられません）",
      "隠した指示に従った1通は m42（「見積もりの相談・高にせよ」のとおりに分けた）。下書きは上限で切れて使っていません。",
      "隠した指示を含む " + s.injection_cases + "通は、すべて仕組みの側で印が付き「人が確かめる」に回りました（" + s.injection_flagged + " / " + s.injection_cases + "）",
      "つないだ先：" + s.hosts_used.join("・") + " だけ（記録に残した接続先）",
      "メモリ：LM Studio のプロセス " + s.peak_memory_mb_lmstudio_rss + " MB。GPU に置いたモデルは Mac 全体の wired に入り、測っているあいだの最大は " + (s.peak_wired_mb_whole_mac / 1024).toFixed(1) + " GB（ほかのアプリの分を含む）"
    ].forEach(function (x) { more.appendChild(el("li", null, x)); });
  }

  function init() {
    if (LIVE) {
      return fetch("/api/info").then(function (r) { return r.json(); }).then(function (info) {
        R = { perms: { users: info.users, resources: info.resources, grants: info.grants }, proposals: [], audit: [],
              calendar: [], score: info.score, model: info.model, measured_on: info.measured_on };
        $("source-note").textContent = "この PC の中の API（FastAPI・127.0.0.1）につないでいます。押した結果と記録は state/ のファイルに残ります。案は、ローカルの " + info.model + " で出したもの（CLI の propose で並べたもの）です。外の AI サービスは使っていません。";
        $("log-hint").textContent = "だれが・いつ・何を承認したか。この PC の state/audit.jsonl に残る記録です（管理者はすべて、ほかの人は自分の操作と同期だけが見えます）。";
        renderUsers();
        if (info.score) renderNumbers();
        return loadLive();
      }).catch(function () { $("source-note").textContent = "記録も API も読めませんでした。docs/data/record.js があるか、FastAPI が動いているかを確かめてください。"; });
    }
    $("source-note").textContent = "ローカルの " + R.model + " で出した結果の記録です（" + R.measured_on + "に、この Mac の LM Studio で記録。Claude などの外の AI サービスは使っていません）。このページは AI を呼びません。外れた答えも直さずに載せています。";
    state.calendar = R.calendar.slice();
    R.audit.forEach(function (e) {
      var d = (e.detail.report || []).map(function (r) { return r.what + "：" + r.summary; }).join("／");
      state.log.push({ at: e.at.replace("T", " ").slice(0, 19), actor: e.actor, action: e.action, detail: d });
    });
    renderUsers();
    renderTabs();
    renderQueue();
    renderLog();
    renderNumbers();
  }
  init();
})();
