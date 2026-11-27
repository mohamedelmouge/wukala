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

const postRun = (idea) =>
  api("/api/runs", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ idea }),
  });

/* ------------------------------------------------------------------ */
/* Helpers                                                             */
/* ------------------------------------------------------------------ */

const STATUS_AR = {
  done: "خلصت",
  failed: "فشلت",
  running: "شغالة",
  pending: "مستنية",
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

  const submit = async () => {
    if (!idea.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      const { id } = await postRun(idea.trim());
      window.location.hash = `#/run/${id}`;
    } catch (e) {
      setError("حصلت مشكلة في بدء التشغيلة. جرب تاني.");
      setBusy(false);
    }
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
      <div className="idea-actions">
        <button type="button" className="cta" onClick={submit} disabled={busy || !idea.trim()}>
          {busy ? <Spinner /> : "🚀"} ابدأ الشغل
        </button>
        <span className="hint">الشركة كلها هتشتغل على الفكرة: بحث، تخطيط، برمجة، مراجعة، اختبار، تسليم.</span>
      </div>
      {error && <div className="error">{error}</div>}
    </div>
  );
}

function RunCard({ run }) {
  return (
    <a className="run-card" href={`#/run/${run.id}`}>
      <div className="run-card-top">
        <Pill status={run.status} />
        <span className="muted small">{timeAgo(run.created_at)}</span>
      </div>
      <div className="run-card-idea">{run.idea}</div>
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

function Home() {
  const [runs, setRuns] = useState(null);
  useEffect(() => {
    let alive = true;
    const load = () =>
      api("/api/runs").then((d) => alive && setRuns(d.runs)).catch(() => {});
    load();
    const t = setInterval(load, 4000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, []);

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
      <section>
        <h2 className="section-title">التشغيلات</h2>
        {!runs && <div className="muted"><Spinner /> بيحمّل...</div>}
        {runs && runs.length === 0 && (
          <div className="empty">لسه مفيش تشغيلات. اكتب أول فكرة فوق 👆</div>
        )}
        <div className="runs-grid">
          {runs && runs.map((r) => <RunCard key={r.id} run={r} />)}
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

function Report({ runId }) {
  const [data, setData] = useState(null);
  useEffect(() => {
    api(`/api/runs/${runId}/file?p=${encodeURIComponent("09-client-report-ar.md")}`)
      .then(setData)
      .catch(() => {});
  }, [runId]);
  if (!data) return null;
  return (
    <section className="panel report-panel">
      <h2 className="panel-title">📄 تقرير العميل</h2>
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
        <div className="progress">
          <div className="progress-fill" style={{ width: `${pct}%` }} />
        </div>
        <div className="run-actions">
          <a className="btn" href={`/api/runs/${run.id}/download`}>⬇️ تحميل التسليم zip</a>
          <button type="button" className="btn" onClick={rerun}>🔁 نفس الفكرة من الأول</button>
          {run.status === "failed" && (
            <button type="button" className="btn btn-accent" onClick={resume}>▶️ كمّل من مكان ما وقف</button>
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

      {run.report && <Report runId={run.id} />}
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

function App() {
  const route = useHashRoute();
  const [settingsOpen, setSettingsOpen] = useState(false);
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
          <button type="button" className="btn" onClick={() => setSettingsOpen(true)}>⚙️ الإعدادات</button>
        </div>
      </nav>
      <main className="content">
        {route.page === "home" ? <Home /> : <RunPage id={route.id} />}
      </main>
      {settingsOpen && <SettingsModal onClose={() => setSettingsOpen(false)} />}
      <footer className="footer muted small">
        بيشتغل بموديلات محلية على جهازك · الكود كله ملكك
      </footer>
    </div>
  );
}

createRoot(document.getElementById("root")).render(<App />);
