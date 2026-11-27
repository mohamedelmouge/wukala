import React, { useCallback, useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";

/* ------------------------------------------------------------------ */
/* API                                                                 */
/* ------------------------------------------------------------------ */

async function api(path, options) {
  const resp = await fetch(path, options);
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  return resp.json();
}

const postRun = (idea, clientId) =>
  api("/api/runs", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(clientId ? { idea, client_id: clientId } : { idea }),
  });

/* ------------------------------------------------------------------ */
/* Helpers                                                             */
/* ------------------------------------------------------------------ */

const STATUS_AR = {
  done: "خلصت",
  failed: "فشلت",
  running: "شغالة",
  pending: "مستنية",
  canceled: "اتلغت",
};

const STAGE_TITLES = {
  research: "البحث",
  product: "المنتج",
  sprint: "السبرينت",
  design: "التصميم",
  build: "البناء",
  review: "المراجعة",
  qa: "الجودة",
  delivery: "التسليم",
  report: "التقرير",
};

const STAGE_ICONS = {
  research: "🔍",
  product: "📝",
  sprint: "🎯",
  design: "📐",
  build: "👨‍💻",
  review: "🔎",
  qa: "🧪",
  delivery: "📦",
  report: "📄",
};

function timeAgo(ts) {
  const mins = Math.max(0, Math.floor((Date.now() / 1000 - ts) / 60));
  if (mins < 1) return "دلوقتي";
  if (mins === 1) return "من دقيقة";
  if (mins === 2) return "من دقيقتين";
  if (mins <= 10) return `من ${mins} دقايق`;
  if (mins < 60) return `من ${mins} دقيقة`;
  const hours = Math.floor(mins / 60);
  if (hours === 1) return "من ساعة";
  if (hours === 2) return "من ساعتين";
  if (hours < 24) return `من ${hours} ساعات`;
  const days = Math.floor(hours / 24);
  return days === 1 ? "من يوم" : `من ${days} أيام`;
}

function fmtDuration(sec) {
  if (sec == null) return "";
  const s = Math.round(sec);
  if (s < 60) return `${s} ث`;
  const m = Math.floor(s / 60);
  const r = s % 60;
  return r ? `${m} د ${r} ث` : `${m} د`;
}

function fmtTokens(n) {
  if (!n) return "0";
  if (n < 1000) return String(n);
  return `${(n / 1000).toFixed(1)}k`;
}

function useHashRoute() {
  const parse = () => {
    const h = window.location.hash.replace(/^#\/?/, "");
    const c = h.match(/^compare\/([\w-]+)\/([\w-]+)/);
    if (c) return { page: "compare", a: c[1], b: c[2] };
    const m = h.match(/^run\/([\w-]+)/);
    return m ? { page: "run", id: m[1] } : { page: "home" };
  };
  const [route, setRoute] = useState(parse);
  useEffect(() => {
    const onChange = () => setRoute(parse());
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  return route;
}

/* Tiny Python-ish syntax highlighter. Input is raw code; output is HTML.
   Control characters are sentinels that never appear in real code. */
function highlight(code) {
  let h = code
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
  const KEYWORDS =
    "\\b(def|class|import|from|return|if|elif|else|for|while|try|except|finally|with|as|pass|raise|lambda|yield|async|await|in|is|not|and|or|None|True|False|self|print|assert)\\b";
  h = h
    .replace(/(#[^\n]*)/g, "\u0001$1\u0002")
    .replace(/("[^"\n]*"|'[^'\n]*')/g, "\u0003$1\u0004")
    .replace(new RegExp(KEYWORDS, "g"), "\u0005$1\u0006");
  return h
    .replace(/\u0001([\s\S]*?)\u0002/g, '<span class="tk-c">$1</span>')
    .replace(/\u0003([\s\S]*?)\u0004/g, '<span class="tk-s">$1</span>')
    .replace(/\u0005([\s\S]*?)\u0006/g, '<span class="tk-k">$1</span>');
}

/* ------------------------------------------------------------------ */
/* Small pieces                                                        */
/* ------------------------------------------------------------------ */

function Pill({ status }) {
  return <span className={`pill pill-${status}`}>{STATUS_AR[status] || status}</span>;
}

function HealthChip() {
  const [health, setHealth] = useState(null);
  useEffect(() => {
    let alive = true;
    const load = () => api("/api/health").then((h) => alive && setHealth(h)).catch(() => {});
    load();
    const t = setInterval(load, 15000);
    return () => { alive = false; clearInterval(t); };
  }, []);
  if (!health) return null;
  if (health.provider === "mock")
    return <span className="health health-mock" title="وضع تجريبي بدون موديل">⚪ وضع تجريبي</span>;
  if (health.reachable)
    return (
      <span className="health health-ok" title={health.endpoint || ""}>
        🟢 الموديل متصل{health.models.length ? ` · ${health.models.length}` : ""}
      </span>
    );
  return <span className="health health-bad" title={health.endpoint || ""}>🔴 الموديل مش متصل</span>;
}

function Spinner() {
  return <span className="spinner" aria-label="شغال" />;
}

function Modal({ title, path, onClose, children }) {
  useEffect(() => {
    const onKey = (e) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="modal-back" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <div>
            <div className="modal-title">{title}</div>
            {path && <div className="modal-path ltr">{path}</div>}
          </div>
          <button type="button" className="modal-x" onClick={onClose}>✕</button>
        </div>
        <div className="modal-body">{children}</div>
      </div>
    </div>
  );
}

function linkify(text) {
  const parts = text.split(/(https?:\/\/[^\s)]+)/g);
  return parts.map((part, i) =>
    /^https?:\/\//.test(part) ? (
      <a key={i} href={part} target="_blank" rel="noreferrer">{part}</a>
    ) : (
      part
    )
  );
}

function CodeView({ code }) {
  return (
    <pre
      className="code ltr"
      dangerouslySetInnerHTML={{ __html: highlight(code) }}
    />
  );
}

function ArtifactViewer({ runId, path, title, onClose }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    api(`/api/runs/${runId}/file?p=${encodeURIComponent(path)}`)
      .then(setData)
      .catch((e) => setError(e.message));
  }, [runId, path]);
  const isCode = /\.(py|js|jsx|ts|tsx|json|sh|sql|html|css)$/.test(path);
  const isReport = path.includes("client-report");
  return (
    <Modal title={title} path={path} onClose={onClose}>
      {error && <div className="error">مش قادر أفتح الملف: {error}</div>}
      {!data && !error && <div className="muted"><Spinner /> بيفتح...</div>}
      {data && isReport && <pre className="report-text">{linkify(data.content)}</pre>}
      {data && !isReport && isCode && <CodeView code={data.content} />}
      {data && !isReport && !isCode && <pre className="plain-text">{linkify(data.content)}</pre>}
    </Modal>
  );
}

/* ------------------------------------------------------------------ */
/* Home                                                                */
/* ------------------------------------------------------------------ */

const TEMPLATES = [
  "تطبيق يدير مواعيد عيادة أسنان: حجز، تذكير، وملف لكل مريض",
  "منصة عربية تلخّص الأوراق البحثية وتطلّع النقاط المهمة",
  "نظام مخزون لمحل صغير: منتجات، تنبيه نقص، وتقرير يومي",
];

function IdeaForm() {
  const [idea, setIdea] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [clients, setClients] = useState([]);
  const [clientId, setClientId] = useState("");
  useEffect(() => {
    api("/api/clients").then((d) => setClients(d.clients || [])).catch(() => {});
  }, []);

  const submit = async () => {
    if (!idea.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      const { id } = await postRun(idea.trim(), clientId || undefined);
      window.location.hash = `#/run/${id}`;
    } catch (e) {
      setError("حصلت مشكلة في بدء التشغيلة. جرب تاني.");
      setBusy(false);
    }
  };
  const enqueue = async () => {
    if (!idea.trim() || busy) return;
    setBusy(true);
    try {
      await api("/api/queue", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(clientId ? { idea: idea.trim(), client_id: clientId } : { idea: idea.trim() }),
      });
      setIdea("");
    } catch (e) {
      setError("حصلت مشكلة في إضافة الفكرة للطابور.");
    }
    setBusy(false);
  };

  return (
    <div className="idea-form">
      <textarea
        value={idea}
        rows={3}
        placeholder="اكتب فكرة العميل هنا... مثلا: تطبيق يدير مواعيد عيادة أسنان"
        onChange={(e) => setIdea(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) submit();
        }}
      />
      <div className="chips">
        {TEMPLATES.map((t) => (
          <button type="button" key={t} className="chip" onClick={() => setIdea(t)}>
            {t.split(":")[0]}
          </button>
        ))}
      </div>
      {(() => {
        const picked = clients.find((c) => c.id === clientId);
        const ct = (picked && picked.templates) || [];
        if (!ct.length) return null;
        return (
          <div className="chips client-chips">
            <span className="muted small">قوالب {picked.name}:</span>
            {ct.map((t) => (
              <button type="button" key={t} className="chip chip-client" onClick={() => setIdea(t)}>
                {t.length > 46 ? t.slice(0, 46) + "…" : t}
              </button>
            ))}
          </div>
        );
      })()}
      {clients.length > 0 && (
        <div className="client-pick">
          <label htmlFor="client-select">العميل:</label>
          <select id="client-select" value={clientId} onChange={(e) => setClientId(e.target.value)}>
            <option value="">بدون عميل محدد</option>
            {clients.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}{c.company ? ` (${c.company})` : ""}
              </option>
            ))}
          </select>
        </div>
      )}
      <div className="idea-actions">
        <button type="button" className="cta" onClick={submit} disabled={busy || !idea.trim()}>
          {busy ? <Spinner /> : "🚀"} ابدأ الشغل
        </button>
        <button type="button" className="btn" onClick={enqueue} disabled={busy || !idea.trim()} title="ضيفها للطابور وهيشتغلوا عليها بالترتيب">
          📥 للطابور
        </button>
        <span className="hint">الشركة كلها هتشتغل على الفكرة: بحث، تخطيط، برمجة، مراجعة، اختبار، تسليم.</span>
      </div>
      {error && <div className="error">{error}</div>}
    </div>
  );
}


function ArtifactSearchPanel() {
  const [q, setQ] = useState("");
  const [results, setResults] = useState(null);
  const [busy, setBusy] = useState(false);
  const run = async () => {
    if (!q.trim()) return;
    setBusy(true);
    try {
      const d = await api(`/api/search?q=${encodeURIComponent(q.trim())}&limit=30`);
      setResults(d.matches || []);
    } catch {
      setResults([]);
    }
    setBusy(false);
  };
  return (
    <section className="panel">
      <h2 className="panel-title">🔎 دوّر جوّه شغل الشركة</h2>
      <div className="inbox-add">
        <input
          value={q}
          placeholder="كلمة أو كود... مثلاً: حجز، السوق، def test"
          onChange={(e) => setQ(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter") run(); }}
        />
        <button type="button" className="btn" onClick={run} disabled={busy || !q.trim()}>
          {busy ? <Spinner /> : "🔍"} بحث
        </button>
      </div>
      {results && results.length === 0 && <div className="empty">مفيش نتائج مطابقة.</div>}
      {results && results.length > 0 && (
        <div className="inbox-list">
          {results.map((m, i) => (
            <div key={i} className="search-hit">
              <div className="search-hit-head">
                <a className="small" href={`#/run/${m.run_id}`}>{m.run_id}</a>
                <span className="muted small ltr">{m.file}:{m.line_no}</span>
              </div>
              <div className="small search-hit-snippet">{m.snippet}</div>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}

function DigestPanel() {
  const [days, setDays] = useState("7");
  const [client, setClient] = useState("");
  const [md, setMd] = useState(null);
  const [busy, setBusy] = useState(false);
  const load = async () => {
    setBusy(true);
    const params = new URLSearchParams();
    params.set("days", days || "7");
    if (client.trim()) params.set("client", client.trim());
    try {
      const d = await api(`/api/digest?${params}`);
      setMd(d.markdown || "");
    } catch {
      setMd(null);
    }
    setBusy(false);
  };
  return (
    <section className="panel">
      <h2 className="panel-title">📊 تقرير الفترة</h2>
      <div className="inbox-add digest-controls">
        <input
          className="digest-days"
          type="number"
          min="1"
          value={days}
          title="عدد الأيام"
          onChange={(e) => setDays(e.target.value)}
        />
        <span className="muted small">يوم</span>
        <input
          value={client}
          placeholder="اسم العميل (اختياري)"
          onChange={(e) => setClient(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter") load(); }}
        />
        <button type="button" className="btn" onClick={load} disabled={busy}>
          {busy ? <Spinner /> : "📊"} اطلع التقرير
        </button>
      </div>
      {md && <pre className="digest-md ltr-fix">{md}</pre>}
    </section>
  );
}

function RunCard({ run, compareMode, picked, onPick, onChanged }) {
  if (compareMode) {
    return (
      <div
        className={`run-card compare-pick ${picked ? "picked" : ""}`}
        role="button"
        tabIndex={0}
        onClick={() => onPick(run.id)}
        onKeyDown={(e) => e.key === "Enter" && onPick(run.id)}
      >
        <div className="run-card-top">
          <Pill status={run.status} />
          <span className="muted small">{timeAgo(run.created_at)}</span>
        </div>
        <div className="run-card-idea">{run.idea}</div>
        <div className="run-card-bottom">
          <span className="muted small">{picked ? "✅ اتختارت" : "اضغط للاختيار"}</span>
          {run.tokens > 0 && <span className="muted small">⚡ {fmtTokens(run.tokens)}</span>}
        </div>
      </div>
    );
  }
  const togglePin = (e) => {
    e.preventDefault();
    e.stopPropagation();
    api(`/api/runs/${run.id}/pin`, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }).catch(() => {});
  };
  const toggleArchive = (e) => {
    e.preventDefault();
    e.stopPropagation();
    api(`/api/runs/${run.id}/archive`, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" })
      .then(() => onChanged && onChanged())
      .catch(() => {});
  };
  return (
    <a className={`run-card ${run.pinned ? "pinned" : ""}`} href={`#/run/${run.id}`}>
      <div className="run-card-top">
        <Pill status={run.status} />
        <span className="run-card-top-left">
          <button
            type="button"
            className={`pin-btn ${run.pinned ? "on" : ""}`}
            title={run.pinned ? "شيل التثبيت" : "ثبّت فوق"}
            onClick={togglePin}
          >
            {run.pinned ? "📌" : "📍"}
          </button>
          <button
            type="button"
            className="pin-btn"
            title={run.archived ? "رجّع من الأرشيف" : "أرشفة"}
            onClick={toggleArchive}
          >
            {run.archived ? "📤" : "🗃"}
          </button>
          <span className="muted small">{timeAgo(run.created_at)}</span>
        </span>
      </div>
      <div className="run-card-idea">{run.idea}</div>
      {run.note && <div className="run-card-note muted small">📝 {run.note}</div>}
      <div className="run-card-bottom">
        <div className="mini-progress">
          <div
            className="mini-progress-fill"
            style={{ width: `${(100 * run.stages_done) / run.stages_total}%` }}
          />
        </div>
        <span className="muted small">{run.stages_done}/{run.stages_total} مراحل</span>
        {run.duration != null && <span className="muted small">⏱ {fmtDuration(run.duration)}</span>}
        {run.tokens > 0 && <span className="muted small">⚡ {fmtTokens(run.tokens)}</span>}
      </div>
    </a>
  );
}

function QueuePanel() {
  const [queue, setQueue] = useState(null);
  const load = () => api("/api/queue").then((d) => setQueue(d.queue || [])).catch(() => setQueue([]));
  useEffect(() => {
    load();
    const t = setInterval(load, 3000);
    return () => clearInterval(t);
  }, []);
  const cancel = async (id) => {
    await api(`/api/queue/${id}/delete`, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }).catch(() => {});
    load();
  };
  if (!queue || queue.length === 0) return null;
  const statusChip = (item) => {
    if (item.status === "queued") return <span className="pill pending">في الطابور</span>;
    if (item.status === "running") return <span className="pill running">شغالة</span>;
    if (item.status === "done") return <span className="pill done">خلصت</span>;
    return <span className="pill failed">فشلت</span>;
  };
  return (
    <section className="panel queue-panel">
      <h2 className="panel-title">📋 طابور الشغل</h2>
      {queue.map((item) => (
        <div key={item.id} className="queue-item">
          <span className="inbox-text">{item.idea}</span>
          <span className="inbox-actions">
            {statusChip(item)}
            {item.status === "queued" && (
              <button type="button" className="icon-btn" title="الغي من الطابور" onClick={() => cancel(item.id)}>🗑️</button>
            )}
            {item.run_id && <a className="btn" href={`#/run/${item.run_id}`}>التشغيلة ←</a>}
          </span>
        </div>
      ))}
    </section>
  );
}

function SchedulesPanel() {
  const [schedules, setSchedules] = useState(null);
  const [clients, setClients] = useState([]);
  const [idea, setIdea] = useState("");
  const [inMin, setInMin] = useState("");
  const [everyMin, setEveryMin] = useState("");
  const [clientId, setClientId] = useState("");
  const [busy, setBusy] = useState(false);
  const load = () => api("/api/schedules").then((d) => setSchedules(d.schedules || [])).catch(() => setSchedules([]));
  useEffect(() => {
    load();
    api("/api/clients").then((d) => setClients(d.clients || [])).catch(() => {});
    const t = setInterval(load, 5000);
    return () => clearInterval(t);
  }, []);
  const add = async () => {
    if (!idea.trim()) return;
    setBusy(true);
    await api("/api/schedules", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        idea: idea.trim(),
        client_id: clientId,
        in_minutes: inMin ? Number(inMin) : 0,
        every_minutes: everyMin ? Number(everyMin) : 0,
      }),
    }).catch(() => {});
    setBusy(false);
    setIdea(""); setInMin(""); setEveryMin("");
    load();
  };
  const remove = async (id) => {
    await api(`/api/schedules/${id}/delete`, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }).catch(() => {});
    load();
  };
  const fmtNext = (ts) => {
    const diff = Math.round(ts - Date.now() / 1000);
    if (diff <= 0) return "دورها دلوقتي";
    if (diff < 60) return `بعد ${diff} ثانية`;
    const m = Math.floor(diff / 60);
    if (m < 60) return `بعد ${m} دقيقة`;
    const h = Math.floor(m / 60);
    return `بعد ${h} ساعة ${m % 60 ? `و ${m % 60} دقيقة` : ""}`;
  };
  return (
    <section className="panel queue-panel">
      <h2 className="panel-title">⏰ تشغيلات مجدولة</h2>
      <div className="idea-actions" style={{ marginBottom: 10 }}>
        <input
          className="sched-input"
          type="text"
          placeholder="فكرة تتنفذ لوحدها في معادها..."
          value={idea}
          onChange={(e) => setIdea(e.target.value)}
        />
        <select className="client-select" value={clientId} onChange={(e) => setClientId(e.target.value)}>
          <option value="">بدون عميل</option>
          {clients.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
        </select>
        <input className="sched-num" type="number" min="0" placeholder="بعد (د)" title="بعد كام دقيقة" value={inMin} onChange={(e) => setInMin(e.target.value)} />
        <input className="sched-num" type="number" min="1" placeholder="كل (د)" title="تتكرر كل كام دقيقة" value={everyMin} onChange={(e) => setEveryMin(e.target.value)} />
        <button type="button" className="btn btn-accent" onClick={add} disabled={busy || !idea.trim()}>⏰ جدول</button>
      </div>
      {schedules && schedules.filter((s) => s.enabled).length === 0 && (
        <div className="muted small">مفيش تشغيلات مجدولة لسه.</div>
      )}
      {schedules && schedules.filter((s) => s.enabled).map((s) => (
        <div key={s.id} className="queue-item">
          <span className="inbox-text">
            {s.idea}
            <span className="muted small"> — {fmtNext(s.next_fire)}{s.every_minutes ? ` · بتتكرر كل ${s.every_minutes} د` : " · مرة واحدة"}</span>
          </span>
          <span className="inbox-actions">
            <button type="button" className="icon-btn" title="امسح الجدولة" onClick={() => remove(s.id)}>🗑️</button>
          </span>
        </div>
      ))}
    </section>
  );
}

function IdeasInbox() {
  const [ideas, setIdeas] = useState(null);
  const [text, setText] = useState("");
  const load = () => api("/api/ideas").then((d) => setIdeas(d.ideas || [])).catch(() => setIdeas([]));
  useEffect(() => {
    load();
    const t = setInterval(load, 5000);
    return () => clearInterval(t);
  }, []);
  const add = async () => {
    if (!text.trim()) return;
    await api("/api/ideas", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: text.trim() }),
    });
    setText("");
    load();
  };
  const start = async (id) => {
    const d = await api(`/api/ideas/${id}/start`, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
    if (d && d.id) window.location.hash = `#/run/${d.id}`;
  };
  const remove = async (id) => {
    await api(`/api/ideas/${id}/delete`, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
    load();
  };
  return (
    <section className="panel ideas-inbox">
      <h2 className="panel-title">💡 صندوق الأفكار</h2>
      <div className="inbox-add">
        <input
          value={text}
          placeholder="فكرة خطرتلك؟ ارميها هنا وشغّلها وقت ما تحب..."
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter") add(); }}
        />
        <button type="button" className="btn" onClick={add} disabled={!text.trim()}>➕ ضيف</button>
      </div>
      {ideas && ideas.length > 0 && (
        <div className="inbox-list">
          {ideas.map((i) => (
            <div key={i.id} className="inbox-item">
              <span className="inbox-text">{i.text}</span>
              <span className="inbox-actions">
                {i.status === "inbox" ? (
                  <>
                    <button type="button" className="btn btn-accent" onClick={() => start(i.id)}>▶️ شغّل</button>
                    <button type="button" className="icon-btn" onClick={() => remove(i.id)}>🗑️</button>
                  </>
                ) : (
                  <a className="btn" href={`#/run/${i.run_id}`}>اتشغّلت ←</a>
                )}
              </span>
            </div>
          ))}
        </div>
      )}
      {ideas && ideas.length === 0 && <div className="muted small">فاضي. أي فكرة تجيلك بالليل ارميها هنا.</div>}
    </section>
  );
}

function ClientsStats({ runs }) {
  if (!runs || !runs.length) return null;
  const groups = {};
  for (const r of runs) {
    const key = r.client_name || "بدون عميل محدد";
    if (!groups[key]) groups[key] = { runs: 0, done: 0, tokens: 0, seconds: 0 };
    groups[key].runs += 1;
    if (r.status === "done") groups[key].done += 1;
    groups[key].tokens += r.tokens || 0;
    groups[key].seconds += r.duration || 0;
  }
  const rows = Object.entries(groups).sort((a, b) => b[1].runs - a[1].runs);
  if (rows.length === 1 && rows[0][0] === "بدون عميل محدد") return null;
  return (
    <section className="panel clients-stats">
      <h2 className="panel-title">📊 حسابات العملاء</h2>
      <table className="compare-table">
        <thead>
          <tr><th>العميل</th><th>تشغيلات</th><th>خلصت</th><th>التوكنات</th><th>وقت الشغل</th></tr>
        </thead>
        <tbody>
          {rows.map(([name, g]) => (
            <tr key={name}>
              <td><strong>{name}</strong></td>
              <td>{g.runs}</td>
              <td>{g.done}</td>
              <td className="ltr">{fmtTokens(g.tokens)}</td>
              <td>{fmtDuration(g.seconds)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

function StageTiming({ stages }) {
  const timed = stages.filter((s) => s.duration != null);
  if (timed.length === 0) return null;
  const max = Math.max(...timed.map((s) => s.duration), 0.1);
  return (
    <section className="panel">
      <h2 className="panel-title">⏱ وقت كل مرحلة</h2>
      {timed.map((s) => (
        <div className="timing-row" key={s.key}>
          <span className="timing-label">{s.title_ar}</span>
          <div className="timing-track">
            <div
              className={`timing-fill ${s.status === "running" ? "live" : ""}`}
              style={{ width: `${Math.max(4, (100 * s.duration) / max)}%` }}
            />
          </div>
          <span className="timing-value muted small">{fmtDuration(s.duration)}</span>
        </div>
      ))}
    </section>
  );
}

function NoteEditor({ runId, initial }) {
  const [note, setNote] = useState(initial);
  const [saved, setSaved] = useState(false);
  const save = async () => {
    await api(`/api/runs/${runId}/note`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ note }),
    }).catch(() => {});
    setSaved(true);
    setTimeout(() => setSaved(false), 1500);
  };
  return (
    <div className="note-editor">
      <input
        type="text"
        className="note-input"
        placeholder="ملاحظة عن التشغيلة دي (ليك أنت)..."
        value={note}
        onChange={(e) => setNote(e.target.value)}
        onKeyDown={(e) => e.key === "Enter" && save()}
      />
      <button type="button" className="btn" onClick={save} disabled={note === initial}>
        {saved ? "✓ اتحفظت" : "احفظ الملاحظة"}
      </button>
    </div>
  );
}

function StatsStrip() {
  const [stats, setStats] = useState(null);
  useEffect(() => {
    let alive = true;
    const load = () => api("/api/stats").then((d) => alive && setStats(d)).catch(() => {});
    load();
    const t = setInterval(load, 5000);
    return () => { alive = false; clearInterval(t); };
  }, []);
  if (!stats || stats.total_runs === 0) return null;
  const items = [
    { label: "تشغيلة", value: stats.total_runs, icon: "🚀" },
    stats.success_rate != null && { label: "نسبة النجاح", value: `${stats.success_rate}%`, icon: "🎯" },
    stats.total_tokens > 0 && { label: "توكن", value: fmtTokens(stats.total_tokens), icon: "⚡" },
    stats.avg_duration != null && { label: "متوسط التشغيلة", value: fmtDuration(stats.avg_duration), icon: "⏱" },
    stats.running > 0 && { label: "شغالة دلوقتي", value: stats.running, icon: "🔄" },
  ].filter(Boolean);
  return (
    <div className="stats-strip">
      {items.map((it) => (
        <div className="stats-item" key={it.label}>
          <span className="stats-value">{it.icon} {it.value}</span>
          <span className="stats-label">{it.label}</span>
        </div>
      ))}
    </div>
  );
}

function OnboardingPanel() {
  const [data, setData] = useState(null);
  const [hidden, setHidden] = useState(false);
  useEffect(() => {
    let alive = true;
    const load = () => api("/api/onboarding").then((d) => alive && setData(d)).catch(() => {});
    load();
    const t = setInterval(load, 15000);
    return () => { alive = false; clearInterval(t); };
  }, []);
  if (!data || data.all_done || hidden) return null;
  const pct = Math.round((data.done_count / data.total) * 100);
  return (
    <section className="panel onboarding">
      <div className="onboarding-head">
        <h2 className="panel-title">🧭 البداية السريعة</h2>
        <span className="muted small">{data.done_count} من {data.total}</span>
        <button type="button" className="btn btn-ghost" onClick={() => setHidden(true)} title="إخفاء القايمة">✕</button>
      </div>
      <div className="ob-progress"><div className="ob-progress-fill" style={{ width: `${pct}%` }} /></div>
      <ul className="ob-steps">
        {data.steps.map((s) => (
          <li className={`ob-step ${s.done ? "done" : ""}`} key={s.key}>
            <span className="ob-check">{s.done ? "✓" : "○"}</span>
            <div className="ob-body">
              <span className="ob-label">{s.label}</span>
              {!s.done && <span className="ob-hint">{s.hint}</span>}
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}

function Home() {
  const [runs, setRuns] = useState(null);
  const [compareMode, setCompareMode] = useState(false);
  const [picked, setPicked] = useState([]);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [showArchived, setShowArchived] = useState(false);
  const [reloadTick, setReloadTick] = useState(0);
  const pick = (id) => {
    setPicked((cur) => {
      if (cur.includes(id)) return cur.filter((x) => x !== id);
      const next = [...cur, id];
      if (next.length === 2) {
        window.location.hash = `#/compare/${next[0]}/${next[1]}`;
        return [];
      }
      return next;
    });
  };
  useEffect(() => {
    let alive = true;
    const load = () => {
      const params = new URLSearchParams();
      if (search.trim()) params.set("q", search.trim());
      if (statusFilter) params.set("status", statusFilter);
      if (showArchived) params.set("archived", "only");
      const suffix = params.toString() ? `?${params}` : "";
      api(`/api/runs${suffix}`).then((d) => alive && setRuns(d.runs)).catch(() => {});
    };
    load();
    const t = setInterval(load, 4000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, [search, statusFilter, showArchived, reloadTick]);

  return (
    <>
      <section className="hero">
        <h1>شركة برمجة كاملة، <span className="accent">في جهازك</span></h1>
        <p>
          تسع وكلاء بأدوار سكرم حقيقية: باحث، مالك منتج، قائد سبرينت، معماري،
          مطورين، مراجع، مهندس جودة، وكاتب تقرير. اكتب الفكرة وسيبهم يشتغلوا.
        </p>
        <IdeaForm />
      </section>
      <StatsStrip />
      <OnboardingPanel />
      <QueuePanel />
      <SchedulesPanel />
      <ClientsStats runs={runs} />
      <IdeasInbox />
      <ArtifactSearchPanel />
      <DigestPanel />
      <section>
        <div className="runs-head">
          <h2 className="section-title">التشغيلات</h2>
          <input
            className="runs-search"
            type="search"
            placeholder="دوّر في التشغيلات..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          <select
            className="client-select"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            title="فلترة بالحالة"
          >
            <option value="">كل الحالات</option>
            <option value="running">شغالة</option>
            <option value="done">خلصت</option>
            <option value="failed">فشلت</option>
            <option value="canceled">اتلغت</option>
          </select>
          <button
            type="button"
            className={`btn ${showArchived ? "btn-accent" : ""}`}
            onClick={() => setShowArchived(!showArchived)}
            title={showArchived ? "ارجع للتشغيلات" : "شوف الأرشيف"}
          >
            {showArchived ? "← التشغيلات" : "🗃 الأرشيف"}
          </button>
          {runs && runs.length >= 2 && (
            <button
              type="button"
              className={`btn ${compareMode ? "btn-accent" : ""}`}
              onClick={() => { setCompareMode(!compareMode); setPicked([]); }}
            >
              ⚖️ {compareMode ? `اختار ${2 - picked.length} تشغيلة` : "قارن تشغيلتين"}
            </button>
          )}
        </div>
        {!runs && <div className="muted"><Spinner /> بيحمّل...</div>}
        {runs && runs.length === 0 && (search || statusFilter) && (
          <div className="empty">مفيش نتائج مطابقة للبحث.</div>
        )}
        {runs && runs.length === 0 && !search && !statusFilter && showArchived && (
          <div className="empty">الأرشيف فاضي. أرشف أي تشغيلة قديمة من زرار 🗃 على الكارت.</div>
        )}
        {runs && runs.length === 0 && !search && !statusFilter && !showArchived && (
          <div className="empty">لسه مفيش تشغيلات. اكتب أول فكرة فوق 👆</div>
        )}
        <div className="runs-grid">
          {runs && runs.map((r) => (
            <RunCard
              key={r.id}
              run={r}
              compareMode={compareMode}
              picked={picked.includes(r.id)}
              onPick={pick}
              onChanged={() => setReloadTick((t) => t + 1)}
            />
          ))}
        </div>
      </section>
    </>
  );
}

/* ------------------------------------------------------------------ */
/* Run page                                                            */
/* ------------------------------------------------------------------ */

function StageCard({ stage, onOpen, onDiff }) {
  const clickable = !!stage.artifact;
  return (
    <div
      className={`stage stage-${stage.status} ${clickable ? "clickable" : ""}`}
      onClick={() => clickable && onOpen(stage)}
      role={clickable ? "button" : undefined}
      tabIndex={clickable ? 0 : undefined}
      onKeyDown={(e) => clickable && e.key === "Enter" && onOpen(stage)}
    >
      <div className="stage-icon">{STAGE_ICONS[stage.key] || "⚙️"}</div>
      <div className="stage-main">
        <div className="stage-title-row">
          <span className="stage-title">{stage.title_ar}</span>
          {stage.status === "running" && <Spinner />}
          {stage.status === "done" && <span className="ok">✓</span>}
          {stage.status === "failed" && <span className="bad">✕</span>}
        </div>
        <div className="stage-role">{stage.role_title_ar}</div>
        {(stage.started_at || stage.tokens_prompt > 0) && (
          <div className="stage-meta muted">
            {stage.finished_at && stage.started_at && (
              <span>⏱ {fmtDuration(stage.finished_at - stage.started_at)}</span>
            )}
            {stage.tokens_prompt + stage.tokens_completion > 0 && (
              <span>⚡ {fmtTokens(stage.tokens_prompt + stage.tokens_completion)}</span>
            )}
          </div>
        )}
        {stage.attempts > 1 && (
          <div className="stage-attempts">
            {stage.attempts} محاولات
            {onDiff && (
              <button
                type="button"
                className="diff-btn"
                title="الفروقات بين الجولات"
                onClick={(e) => { e.stopPropagation(); onDiff(); }}
              >
                🔄 الفروقات
              </button>
            )}
          </div>
        )}
        {stage.summary && <div className="stage-summary">{stage.summary}</div>}
      </div>
    </div>
  );
}

function Deliverable({ runId, files, onOpen }) {
  const [selected, setSelected] = useState(files[0] || null);
  useEffect(() => {
    if (!selected && files.length) setSelected(files[0]);
  }, [files, selected]);
  if (!files.length) return null;
  return (
    <section className="panel">
      <h2 className="panel-title">📦 التسليم <span className="muted small">({files.length} ملف)</span></h2>
      <div className="deliverable">
        <div className="file-list">
          {files.map((f) => (
            <button
              type="button"
              key={f}
              className={`file-item ltr ${f === selected ? "active" : ""}`}
              onClick={() => setSelected(f)}
            >
              {f}
            </button>
          ))}
        </div>
        {selected && (
          <div className="file-view">
            <DeliverableFile runId={runId} path={selected} />
          </div>
        )}
      </div>
    </section>
  );
}

function DeliverableFile({ runId, path }) {
  const [data, setData] = useState(null);
  useEffect(() => {
    setData(null);
    api(`/api/runs/${runId}/file?p=${encodeURIComponent(`deliverable/${path}`)}`)
      .then(setData)
      .catch(() => setData({ content: "(مش قادر يفتح الملف)" }));
  }, [runId, path]);
  if (!data) return <div className="muted pad"><Spinner /> بيفتح...</div>;
  return <CodeView code={data.content} />;
}

function Report({ runId, runIdea, clientName }) {
  const [data, setData] = useState(null);
  useEffect(() => {
    api(`/api/runs/${runId}/file?p=${encodeURIComponent("09-client-report-ar.md")}`)
      .then(setData)
      .catch(() => {});
  }, [runId]);
  if (!data) return null;
  return (
    <section className="panel report-panel print-area">
      <div className="print-only">
        <h1>وكالة — تقرير العميل</h1>
        <div className="print-meta">
          {clientName ? `العميل: ${clientName} · ` : ""}{runIdea || ""} · {new Date().toLocaleDateString("ar-EG", { dateStyle: "long" })}
        </div>
        <hr />
      </div>
      <div className="report-head no-print">
        <h2 className="panel-title">📄 تقرير العميل</h2>
        <button type="button" className="btn no-print" onClick={() => window.print()}>
          🖨️ تصدير PDF
        </button>
      </div>
      <pre className="report-text">{linkify(data.content)}</pre>
    </section>
  );
}

const ROLE_ORDER = [
  ["researcher", "الباحث"],
  ["po", "مالك المنتج"],
  ["scrum_master", "قائد السبرينت"],
  ["architect", "المعماري"],
  ["dev", "المطور"],
  ["reviewer", "مراجع الكود"],
  ["qa", "مهندس الجودة"],
  ["reporter", "كاتب التقرير"],
  ["devops", "مهندس التشغيل"],
];

function ClientsModal({ onClose }) {
  const [clients, setClients] = useState(null);
  const [form, setForm] = useState({ name: "", company: "", notes: "", templates: "" });
  const [editId, setEditId] = useState(null);
  const load = () => api("/api/clients").then((d) => setClients(d.clients || [])).catch(() => setClients([]));
  useEffect(() => { load(); }, []);
  const save = async () => {
    if (!form.name.trim()) return;
    await api("/api/clients", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: form.name, company: form.company, notes: form.notes,
        templates: form.templates.split("\n").map((t) => t.trim()).filter(Boolean),
        ...(editId ? { id: editId } : {}),
      }),
    });
    setForm({ name: "", company: "", notes: "", templates: "" });
    setEditId(null);
    load();
  };
  const remove = async (id) => {
    await api(`/api/clients/${id}/delete`, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
    load();
  };
  return (
    <Modal title="👥 العملاء" onClose={onClose}>
      <div className="client-form">
        <input
          placeholder="اسم العميل *"
          value={form.name}
          onChange={(e) => setForm({ ...form, name: e.target.value })}
        />
        <input
          placeholder="الشركة (اختياري)"
          value={form.company}
          onChange={(e) => setForm({ ...form, company: e.target.value })}
        />
        <textarea
          rows={3}
          placeholder="ملاحظات عن العميل: ذوقه، مشاريعه، حاجات يحبها أو يكرهها..."
          value={form.notes}
          onChange={(e) => setForm({ ...form, notes: e.target.value })}
        />
        <textarea
          rows={3}
          placeholder="قوالب أفكار للعميل (اختياري): قالب في كل سطر - بتظهر كاقتراحات في نموذج الفكرة لما تختار العميل ده"
          value={form.templates}
          onChange={(e) => setForm({ ...form, templates: e.target.value })}
        />
        <div className="client-form-actions">
          <button type="button" className="btn btn-accent" onClick={save} disabled={!form.name.trim()}>
            {editId ? "💾 حفظ التعديل" : "➕ إضافة عميل"}
          </button>
          {editId && (
            <button type="button" className="btn" onClick={() => { setEditId(null); setForm({ name: "", company: "", notes: "", templates: "" }); }}>
              إلغاء
            </button>
          )}
        </div>
      </div>
      {!clients && <div className="muted pad"><Spinner /> بيحمّل...</div>}
      {clients && clients.length === 0 && <div className="empty pad">لسه مفيش عملاء. ضيف أول عميل فوق.</div>}
      {clients && clients.map((c) => (
        <div key={c.id} className="client-row">
          <div className="client-info">
            <strong>{c.name}</strong>
            {c.company && <span className="muted"> · {c.company}</span>}
            {c.notes && <div className="muted small client-notes">{c.notes}</div>}
            {c.templates && c.templates.length > 0 && <div className="muted small">🧩 {c.templates.length} قالب أفكار</div>}
          </div>
          <div className="client-actions">
            <button type="button" className="icon-btn" title="تعديل" onClick={() => { setEditId(c.id); setForm({ name: c.name, company: c.company || "", notes: c.notes || "", templates: (c.templates || []).join("\n") }); }}>✏️</button>
            <button type="button" className="icon-btn" title="حذف" onClick={() => remove(c.id)}>🗑️</button>
          </div>
        </div>
      ))}
    </Modal>
  );
}

function DoctorPanel() {
  const [doc, setDoc] = useState(null);
  useEffect(() => {
    api("/api/doctor").then(setDoc).catch(() => setDoc({ error: true }));
  }, []);
  if (!doc) return <div className="muted small"><Spinner /> بيفحص النظام...</div>;
  if (doc.error) return <div className="error">الفحص مش متاح دلوقتي</div>;
  const row = (ok, label, detail) => (
    <div className="doctor-row" key={label}>
      <span className={ok ? "doctor-ok" : "doctor-bad"}>{ok ? "✓" : "✗"}</span>
      <span>{label}</span>
      {detail && <span className="muted small ltr">{detail}</span>}
    </div>
  );
  return (
    <div className="doctor-panel">
      <div className="field"><span>فحص النظام</span></div>
      {doc.provider === "mock"
        ? row(true, "وضع تجريبي (mock) - وصّل Ollama عشان تشتغل بجد", "")
        : row(doc.reachable, doc.reachable ? "سيرفر الموديل متصل" : "سيرفر الموديل مش متصل - شغّل Ollama", doc.endpoint)}
      {doc.provider !== "mock" && doc.reachable &&
        row(doc.models_count > 0, `الموديلات المتاحة: ${doc.models_count}`, "")}
      {row(doc.runs_dir_writable, "مجلد التشغيلات قابل للكتابة", doc.runs_dir)}
      {row(doc.disk_free_mb > 500, `مساحة فاضية على القرص: ${doc.disk_free_mb} ميجا`, "")}
      {row(true, `في الطابور: ${doc.queued} · تشغيلات مجدولة شغالة: ${doc.schedules_active}`, "")}
    </div>
  );
}

function SettingsModal({ onClose }) {
  const [cfg, setCfg] = useState(null);
  const [models, setModels] = useState([]);
  const [saved, setSaved] = useState(false);
  useEffect(() => {
    api("/api/config").then(setCfg).catch(() => setCfg({ error: true }));
    api("/api/health").then((h) => setModels(h.models || [])).catch(() => {});
  }, []);
  const save = async () => {
    await api("/api/config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        models: cfg.models,
        roles: cfg.roles,
        endpoint: cfg.endpoint,
      }),
    });
    setSaved(true);
    setTimeout(onClose, 700);
  };
  return (
    <Modal title="الإعدادات" onClose={onClose}>
      <DoctorPanel />
      {!cfg && <div className="muted"><Spinner /> بيحمّل...</div>}
      {cfg && cfg.error && <div className="error">مش قادر يقرا الإعدادات</div>}
      {cfg && !cfg.error && (
        <>
          <label className="field">
            <span>عنوان سيرفر الموديل (base URL)</span>
            <input
              className="ltr input"
              value={cfg.endpoint.base_url}
              onChange={(e) => setCfg({ ...cfg, endpoint: { base_url: e.target.value } })}
            />
          </label>
          <label className="field">
            <span>الموديل الافتراضي</span>
            <ModelInput
              value={cfg.models.default || ""}
              options={models}
              onChange={(v) => setCfg({ ...cfg, models: { ...cfg.models, default: v } })}
            />
          </label>
          <div className="field"><span>موديل كل وكيل (فاضي = الافتراضي)</span></div>
          <div className="roles-grid">
            {ROLE_ORDER.map(([key, ar]) => (
              <label className="field" key={key}>
                <span>{ar}</span>
                <ModelInput
                  value={(cfg.roles[key] && cfg.roles[key].model) || ""}
                  placeholder={cfg.models.default || "default"}
                  options={models}
                  onChange={(v) =>
                    setCfg({ ...cfg, roles: { ...cfg.roles, [key]: { model: v || "default" } } })
                  }
                />
              </label>
            ))}
          </div>
          <div className="callout">
            تشغيل الاختبارات: {cfg.pipeline_readonly.run_tests ? "مفعّل" : "مقفول افتراضياً"} ·
            المشغّل: {cfg.pipeline_readonly.test_runner} · إعدادات الأمان دي بتتغير يدوي من
            ملف الكونفيج بس، مش من هنا.
          </div>
          <button type="button" className="cta" onClick={save}>
            {saved ? "✓ اتحفظت" : "احفظ الإعدادات"}
          </button>
        </>
      )}
    </Modal>
  );
}

function ModelInput({ value, options, onChange, placeholder }) {
  const listId = useRef("models-" + Math.random().toString(36).slice(2, 8)).current;
  return (
    <>
      <input
        className="ltr input"
        list={listId}
        value={value}
        placeholder={placeholder || ""}
        onChange={(e) => onChange(e.target.value)}
      />
      <datalist id={listId}>
        {(options || []).map((m) => (
          <option key={m} value={m} />
        ))}
      </datalist>
    </>
  );
}

function ActivityLog({ runId, active }) {
  const [log, setLog] = useState("");
  const boxRef = useRef(null);
  useEffect(() => {
    let alive = true;
    const load = () =>
      api(`/api/runs/${runId}/log`).then((d) => alive && setLog(d.log)).catch(() => {});
    load();
    if (!active) return;
    const t = setInterval(load, 2000);
    return () => { alive = false; clearInterval(t); };
  }, [runId, active]);
  useEffect(() => {
    if (boxRef.current) boxRef.current.scrollTop = boxRef.current.scrollHeight;
  }, [log]);
  if (!log) return null;
  return (
    <section className="panel">
      <h2 className="panel-title">🖥️ سجل النشاط {active && <Spinner />}</h2>
      <pre className="activity-log" ref={boxRef}>{log}</pre>
    </section>
  );
}

function TokenChart({ stages }) {
  const byModel = {};
  for (const st of stages) {
    const t = (st.tokens_prompt || 0) + (st.tokens_completion || 0);
    if (!st.model || t === 0) continue;
    if (!byModel[st.model]) byModel[st.model] = { tokens: 0, stages: 0 };
    byModel[st.model].tokens += t;
    byModel[st.model].stages += 1;
  }
  const rows = Object.entries(byModel).sort((a, b) => b[1].tokens - a[1].tokens);
  if (!rows.length) return null;
  const max = rows[0][1].tokens;
  return (
    <section className="panel token-chart">
      <h2 className="panel-title">⚡ التوكنات حسب الموديل</h2>
      {rows.map(([model, d]) => (
        <div key={model} className="token-row">
          <span className="token-model ltr" title={model}>{model}</span>
          <div className="token-bar-track">
            <div className="token-bar-fill" style={{ width: `${Math.max(3, (100 * d.tokens) / max)}%` }} />
          </div>
          <span className="token-val muted small">{fmtTokens(d.tokens)} · {d.stages} مراحل</span>
        </div>
      ))}
    </section>
  );
}

function ComparePage({ a, b }) {
  const [runs, setRuns] = useState(null);
  useEffect(() => {
    Promise.all([api(`/api/runs/${a}`), api(`/api/runs/${b}`)])
      .then(([ra, rb]) => setRuns([ra, rb]))
      .catch(() => setRuns({ error: true }));
  }, [a, b]);
  if (!runs) return <div className="muted pad"><Spinner /> بيحمّل...</div>;
  if (runs.error) return <div className="error pad">مش قادر أفتح التشغيلتين</div>;
  const [ra, rb] = runs;
  const faster = ra.duration != null && rb.duration != null && ra.duration !== rb.duration
    ? (ra.duration < rb.duration ? 0 : 1) : null;
  const cheaper = ra.tokens !== rb.tokens ? (ra.tokens < rb.tokens ? 0 : 1) : null;
  const stages = ra.stages.map((sa) => {
    const sb = rb.stages.find((x) => x.key === sa.key) || {};
    return { key: sa.key, title: sa.title_ar, a: sa, b: sb };
  });
  const dur = (d) => (d != null ? fmtDuration(d) : "—");
  const tok = (s) => fmtTokens((s.tokens_prompt || 0) + (s.tokens_completion || 0));
  const runCard = (r, badgeIdx, badgeText) => (
    <div className="compare-col">
      <Pill status={r.status} />
      <div className="compare-idea">{r.idea}</div>
      <div className="muted small">
        ⏱ {dur(r.duration)} {badgeIdx === "fast" && <span className="badge-best">أسرع</span>}
        {" · "}⚡ {fmtTokens(r.tokens)} توكن {badgeIdx === "cheap" && <span className="badge-best">أقل توكن</span>}
      </div>
    </div>
  );
  return (
    <>
      <section className="panel">
        <div className="compare-head">
          <h2 className="panel-title">⚖️ مقارنة تشغيلتين</h2>
          <a className="btn" href="#/">← رجوع</a>
        </div>
        <div className="compare-cols">
          {runCard(ra, faster === 0 ? "fast" : cheaper === 0 ? "cheap" : null, "")}
          {runCard(rb, faster === 1 ? "fast" : cheaper === 1 ? "cheap" : null, "")}
        </div>
      </section>
      <section className="panel">
        <h2 className="panel-title">المراحل جنب بعض</h2>
        <table className="compare-table">
          <thead>
            <tr><th>المرحلة</th><th>الأولى</th><th>التانية</th></tr>
          </thead>
          <tbody>
            {stages.map((row) => (
              <tr key={row.key}>
                <td>{row.title}</td>
                <td>
                  <Pill status={row.a.status} />
                  <div className="muted small">
                    {row.a.status === "done" && <>⏱ {dur(row.a.finished_at - row.a.started_at)} · ⚡ {tok(row.a)}</>}
                    {row.a.attempts > 1 && <> · {row.a.attempts} محاولات</>}
                  </div>
                </td>
                <td>
                  <Pill status={row.b.status || "pending"} />
                  <div className="muted small">
                    {row.b.status === "done" && <>⏱ {dur((row.b.finished_at || 0) - (row.b.started_at || 0))} · ⚡ {tok(row.b)}</>}
                    {row.b.attempts > 1 && <> · {row.b.attempts} محاولات</>}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </>
  );
}

function LivePanel({ runId }) {
  const [live, setLive] = useState(null);
  const liveRef = useRef(null);
  useEffect(() => {
    let stop = false;
    const tick = () =>
      api(`/api/runs/${runId}/live`)
        .then((l) => { if (!stop) setLive(l && l.stage ? l : null); })
        .catch(() => {});
    tick();
    const t = setInterval(tick, 1200);
    return () => { stop = true; clearInterval(t); };
  }, [runId]);
  useEffect(() => {
    if (liveRef.current) liveRef.current.scrollTop = liveRef.current.scrollHeight;
  }, [live]);
  if (!live) return null;
  return (
    <section className="panel live-panel">
      <div className="live-head">
        ⚡ لايف الآن: {STAGE_TITLES[live.stage] || live.stage}
        {live.role_ar ? ` · ${live.role_ar}` : ""}
      </div>
      <pre className="live-text" ref={liveRef}>{live.text}<span className="live-cursor">▌</span></pre>
    </section>
  );
}

function DiffModal({ runId, maxAttempt, onClose }) {
  const [attempt, setAttempt] = useState(maxAttempt);
  const [diff, setDiff] = useState(null);
  useEffect(() => {
    setDiff(null);
    api(`/api/runs/${runId}/diff?attempt=${attempt}`)
      .then(setDiff)
      .catch(() => setDiff({ error: true }));
  }, [runId, attempt]);
  const opts = [];
  for (let i = 2; i <= maxAttempt; i++) opts.push(i);
  return (
    <Modal title="🔄 إيه اللي اتغيّر بعد المراجعة" onClose={onClose}>
      <div className="diff-picker">
        <select value={attempt} onChange={(e) => setAttempt(Number(e.target.value))}>
          {opts.map((i) => (
            <option key={i} value={i}>الجولة {i - 1} ← الجولة {i}</option>
          ))}
        </select>
      </div>
      {!diff && <div className="muted pad"><Spinner /> بيحمّل...</div>}
      {diff && diff.error && <div className="empty pad">الفروقات مش متاحة</div>}
      {diff && diff.files && diff.files.length === 0 && (
        <div className="empty pad">مفيش فروقات في الملفات بين الجولتين</div>
      )}
      {diff && diff.files && diff.files.map((f) => (
        <div key={f.path} className="diff-file">
          <div className="diff-path ltr">{f.path}</div>
          <pre className="diff-text ltr">
            {f.diff.split("\n").map((line, i) => {
              let cls = "diff-ctx";
              if (line.startsWith("+++") || line.startsWith("---")) cls = "diff-head";
              else if (line.startsWith("+")) cls = "diff-add";
              else if (line.startsWith("-")) cls = "diff-del";
              else if (line.startsWith("@@")) cls = "diff-hunk";
              return <div key={i} className={cls}>{line}</div>;
            })}
          </pre>
        </div>
      ))}
    </Modal>
  );
}

function RunPage({ id }) {
  const [run, setRun] = useState(null);
  const [error, setError] = useState(null);
  const [openStage, setOpenStage] = useState(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [showDiff, setShowDiff] = useState(() => window.location.hash.endsWith("/diff"));
  const [notifyOn, setNotifyOn] = useState(
    () => typeof Notification !== "undefined" && Notification.permission === "granted"
  );
  const runRef = useRef(run);
  runRef.current = run;

  const post = (path) =>
    api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });

  const resume = () => post(`/api/runs/${id}/resume`).then(() => {
    setRun({ ...runRef.current, status: "running" });
  }).catch(() => {});
  const cancelRun = () => post(`/api/runs/${id}/cancel`).catch(() => {});
  const remove = () =>
    post(`/api/runs/${id}/delete`).then(() => {
      window.location.hash = "#/";
    }).catch(() => {});
  const rerun = () =>
    postRun(runRef.current.idea).then((d) => {
      window.location.hash = `#/run/${d.id}`;
    }).catch(() => {});
  const enableNotify = () => {
    if (typeof Notification === "undefined") return;
    Notification.requestPermission().then((p) => setNotifyOn(p === "granted"));
  };

  useEffect(() => {
    let alive = true;
    const load = () =>
      api(`/api/runs/${id}`)
        .then((d) => {
          if (!alive) return;
          const prev = runRef.current;
          if (
            prev &&
            prev.status === "running" &&
            d.status !== "running" &&
            typeof Notification !== "undefined" &&
            Notification.permission === "granted"
          ) {
            new Notification(d.status === "done" ? "وكالة: التشغيلة خلصت 🎉" : "وكالة: التشغيلة فشلت", {
              body: d.idea.slice(0, 120),
            });
          }
          setRun(d);
        })
        .catch((e) => alive && setError(e.message));
    load();
    const t = setInterval(() => {
      if (!runRef.current || runRef.current.status === "running") load();
    }, 2000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, [id]);

  if (error) return <div className="error pad">التشغيلة دي مش موجودة ({error})</div>;
  if (!run) return <div className="muted pad"><Spinner /> بيحمّل...</div>;

  const done = run.stages.filter((s) => s.status === "done").length;
  const pct = Math.round((100 * done) / run.stages.length);

  return (
    <>
      <section className="run-head">
        <div className="run-head-top">
          <Pill status={run.status} />
          {run.status === "running" && <Spinner />}
          <span className="muted small">{timeAgo(run.created_at)}</span>
          <span className="muted small ltr">{run.id}</span>
        </div>
        <h1 className="run-idea">{run.idea}</h1>
        {run.client_name && <div className="client-chip">👤 العميل: {run.client_name}</div>}
        <div className="progress">
          <div className="progress-fill" style={{ width: `${pct}%` }} />
        </div>
        <div className="run-actions">
          <a className="btn" href={`/api/runs/${run.id}/download`}>⬇️ تحميل التسليم zip</a>
          <a className="btn" href={`/api/runs/${run.id}/export`} title="كل المخرجات: الأبحاث والباك لوج والكود والتقارير">📦 تصدير التشغيلة كلها</a>
          <button type="button" className="btn" onClick={rerun}>🔁 نفس الفكرة من الأول</button>
          {run.status === "failed" && (
            <button type="button" className="btn btn-accent" onClick={resume}>▶️ كمّل من مكان ما وقف</button>
          )}
          {run.status === "running" && (
            <button type="button" className="btn btn-danger" onClick={cancelRun} title="بتوقف عند أول حدود مرحلة - المرحلة الشغالة بتكمل">⏹ أوقف التشغيلة</button>
          )}
          {!notifyOn && (
            <button type="button" className="btn" onClick={enableNotify}>🔔 فعّل التنبيهات</button>
          )}
          {run.status !== "running" && !confirmDelete && (
            <button type="button" className="btn btn-danger" onClick={() => setConfirmDelete(true)}>🗑️ احذف</button>
          )}
          {confirmDelete && (
            <>
              <button type="button" className="btn btn-danger" onClick={remove}>متأكد؟ احذف نهائي</button>
              <button type="button" className="btn" onClick={() => setConfirmDelete(false)}>إلغاء</button>
            </>
          )}
        </div>
        <NoteEditor runId={run.id} initial={run.note || ""} />
        <div className="run-stats muted small">
          <span>{done} من {run.stages.length} مراحل ({pct}٪)</span>
          {run.duration != null && <span>⏱ {fmtDuration(run.duration)}</span>}
          {run.tokens > 0 && <span>⚡ {fmtTokens(run.tokens)} توكن (موديل محلي - مجاني)</span>}
        </div>
      </section>

      <section className="board">
        {run.stages.map((s) => (
          <StageCard
            key={s.key}
            stage={s}
            onOpen={setOpenStage}
            onDiff={s.key === "build" && s.attempts > 1 ? () => setShowDiff(true) : null}
          />
        ))}
      </section>

      {run.status === "running" && <LivePanel runId={run.id} />}
      <ActivityLog runId={run.id} active={run.status === "running"} />

      <StageTiming stages={run.stages} />
      {run.report && <Report runId={run.id} runIdea={run.idea} clientName={run.client_name} />}
      <TokenChart stages={run.stages} />
      <Deliverable runId={run.id} files={run.deliverable} onOpen={setOpenStage} />

      {openStage && (
        <ArtifactViewer
          runId={run.id}
          path={openStage.artifact}
          title={`${openStage.title_ar} - ${openStage.role_title_ar}`}
          onClose={() => setOpenStage(null)}
        />
      )}
      {showDiff && (
        <DiffModal
          runId={run.id}
          maxAttempt={(run.stages.find((s) => s.key === "build") || {}).attempts || 2}
          onClose={() => setShowDiff(false)}
        />
      )}
    </>
  );
}

/* ------------------------------------------------------------------ */
/* Shell                                                               */
/* ------------------------------------------------------------------ */


function CommandPalette({ onClose }) {
  const [q, setQ] = useState("");
  const [runs, setRuns] = useState(null);
  const [index, setIndex] = useState(0);
  useEffect(() => {
    api("/api/runs").then((d) => setRuns(d.runs || [])).catch(() => setRuns([]));
  }, []);
  useEffect(() => {
    const onKey = (e) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  const filtered = (runs || [])
    .filter((r) => !q.trim() || r.idea.toLowerCase().includes(q.trim().toLowerCase()) || r.id.includes(q.trim()))
    .slice(0, 8);
  const go = (id) => {
    window.location.hash = `#/run/${id}`;
    onClose();
  };
  const onKeyDown = (e) => {
    if (e.key === "ArrowDown") { e.preventDefault(); setIndex(Math.min(index + 1, filtered.length - 1)); }
    if (e.key === "ArrowUp") { e.preventDefault(); setIndex(Math.max(index - 1, 0)); }
    if (e.key === "Enter" && filtered[index]) go(filtered[index].id);
  };
  return (
    <div className="palette-overlay" onClick={onClose}>
      <div className="palette" onClick={(e) => e.stopPropagation()}>
        <input
          autoFocus
          className="palette-input"
          placeholder="اقفز لأي تشغيلة... (Ctrl+K)"
          value={q}
          onChange={(e) => { setQ(e.target.value); setIndex(0); }}
          onKeyDown={onKeyDown}
        />
        {!runs && <div className="muted pad"><Spinner /> بيحمّل...</div>}
        {runs && filtered.length === 0 && <div className="empty">مفيش تشغيلة بالاسم ده.</div>}
        {filtered.map((r, i) => (
          <div
            key={r.id}
            className={`palette-item ${i === index ? "active" : ""}`}
            onMouseEnter={() => setIndex(i)}
            onClick={() => go(r.id)}
          >
            <Pill status={r.status} />
            <span className="palette-idea">{r.idea}</span>
            <span className="muted small">{timeAgo(r.created_at)}</span>
          </div>
        ))}
        <div className="muted small palette-hint">↑↓ للتنقل · Enter للفتح · Esc للقفل</div>
      </div>
    </div>
  );
}

function App() {
  const route = useHashRoute();
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [clientsOpen, setClientsOpen] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);
  useEffect(() => {
    const onKey = (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((v) => !v);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  return (
    <div className="shell">
      <nav className="topbar">
        <a className="brand" href="#/">
          <span className="brand-logo">🤖</span>
          <span className="brand-name">وكالة</span>
          <span className="brand-tag">شركة البرمجة بالوكلاء</span>
        </a>
        <div className="topbar-left">
          <HealthChip />
          <button type="button" className="btn" title="Ctrl+K" onClick={() => setPaletteOpen(true)}>⚡ اقفز لتشغيلة</button>
          <button type="button" className="btn" onClick={() => setClientsOpen(true)}>👥 العملاء</button>
          <button type="button" className="btn" onClick={() => setSettingsOpen(true)}>⚙️ الإعدادات</button>
        </div>
      </nav>
      <main className="content">
        {route.page === "home" && <Home />}
        {route.page === "run" && <RunPage id={route.id} />}
        {route.page === "compare" && <ComparePage a={route.a} b={route.b} />}
      </main>
      {settingsOpen && <SettingsModal onClose={() => setSettingsOpen(false)} />}
      {clientsOpen && <ClientsModal onClose={() => setClientsOpen(false)} />}
      {paletteOpen && <CommandPalette onClose={() => setPaletteOpen(false)} />}
      <footer className="footer muted small">
        بيشتغل بموديلات محلية على جهازك · الكود كله ملكك
      </footer>
    </div>
  );
}

createRoot(document.getElementById("root")).render(<App />);
