"""CyberRisk AI - Streamlit user interface.   Run: streamlit run app.py"""
import hmac
import os
import time

import pandas as pd
import streamlit as st

from api_client import APIError, Backend, trigger_n8n

st.set_page_config(page_title="CyberRisk AI", page_icon="🛡️", layout="wide")

st.markdown("""
<style>
  /* CyberRisk AI theme: graphite and violet */
  #MainMenu, footer, [data-testid="stDecoration"] {visibility: hidden;}
  .block-container {padding-top: 2rem; max-width: 1350px;}
  [data-testid="stSidebar"] {background: linear-gradient(180deg, #120F22 0%, #231B45 70%, #2E2260 100%);
                             border-right: 1px solid #3A2E6E;}
  [data-testid="stSidebar"] * {color: #ECE9F7 !important;}
  [data-testid="stSidebar"] .stButton button {background: rgba(167,139,250,.08); border: 1px solid #A78BFA;
                                              border-radius: 10px;}
  [data-testid="stSidebar"] .stButton button:hover {background: rgba(167,139,250,.22);}
  .stButton button, .stDownloadButton button {border-radius: 10px; font-weight: 600;}
  .stButton button[kind="primary"], .stFormSubmitButton button {background: #6D28D9; border-color: #6D28D9; color: #fff;}
  .stButton button[kind="primary"]:hover, .stFormSubmitButton button:hover {background: #5B21B6; border-color: #5B21B6;}
  [data-testid="stMetric"] {background: #FFFFFF; border: 1px solid #E6E1F5; border-top: 3px solid #7C3AED;
                            border-radius: 12px; padding: 14px 18px; box-shadow: 0 2px 6px rgba(35,27,69,.07);}
  [data-testid="stMetricLabel"] p {color: #6B6488; font-weight: 600; text-transform: uppercase;
                                   letter-spacing: .05em; font-size: .78rem;}
  [data-testid="stMetricValue"] {color: #231B45;}
  .stTabs [data-baseweb="tab-list"] {gap: 4px; border-bottom: 1px solid #E6E1F5;}
  .stTabs [data-baseweb="tab"] {padding: 8px 14px; border-radius: 8px 8px 0 0;}
  .stTabs [aria-selected="true"] {background: #FFFFFF; color: #6D28D9; font-weight: 700;}
  .stTabs [data-baseweb="tab-highlight"] {background-color: #7C3AED;}
  [data-testid="stExpander"] {border: 1px solid #E6E1F5; border-radius: 12px; background: #FFFFFF;}
  [data-testid="stDataFrame"] {border: 1px solid #E6E1F5; border-radius: 10px;}
  h1, h2, h3 {color: #231B45;}
  .cr-hero {background: radial-gradient(circle at 85% 20%, rgba(167,139,250,.35), transparent 40%),
                        linear-gradient(120deg, #120F22, #2E2260 55%, #6D28D9);
            color: #fff; border-radius: 16px; padding: 24px 30px; margin-bottom: 18px;
            box-shadow: 0 6px 18px rgba(35,27,69,.18);}
  .cr-hero h1 {color: #fff; margin: 0; font-size: 1.7rem; letter-spacing: .01em;}
  .cr-hero p {color: #D9D2F5; margin: 4px 0 0 0;}
  .cr-brand {font-size: 1.35rem; font-weight: 700; letter-spacing: .02em;}
  .cr-tag {display: inline-block; font-size: .72rem; padding: 2px 9px; border-radius: 999px;
           border: 1px solid #A78BFA; color: #C4B5FD !important; margin-top: 4px; background: rgba(167,139,250,.10);}
</style>
""", unsafe_allow_html=True)


def hero(title: str, subtitle: str = ""):
    st.markdown(f'<div class="cr-hero"><h1>{title}</h1><p>{subtitle}</p></div>', unsafe_allow_html=True)


APP_PASSWORD = os.getenv("APP_PASSWORD", "admin")
FRONTEND_VERSION = "1.0.0"
MAX_LOGIN_ATTEMPTS = 5
LEVEL_COLORS = {"Critical": "#C0392B", "High": "#E67E22", "Moderate": "#F4D03F", "Low": "#58B368"}
STAGE_LABELS = {
    "ingest": "1. Read documents", "extract": "2. Extract facts (AI)", "consolidate": "3. Verify evidence",
    "context": "4. Context & assets (AI)", "scenarios": "5. Risk scenarios (AI)", "score": "6. Risk scoring",
    "treat": "7. Treatments (AI)", "residual": "8. Residual risk",
}


# ============================================================ login
def login():
    _, mid, _ = st.columns([1, 1.3, 1])
    with mid:
        hero("🛡️ CyberRisk AI", "AI-assisted cybersecurity risk management · ISO/IEC 27005 · 100 % local")
    with mid, st.form("login"):
        user = st.text_input("Analyst name")
        pwd = st.text_input("Password", type="password")
        if st.form_submit_button("Sign in"):
            fails = st.session_state.get("login_fails", 0)
            if fails >= MAX_LOGIN_ATTEMPTS:
                st.error("Too many failed attempts. Restart the interface to try again.")
                return
            if user.strip() and hmac.compare_digest(pwd.encode(), APP_PASSWORD.encode()):
                st.session_state.user = user.strip()
                st.session_state.login_fails = 0
                st.rerun()
            else:
                st.session_state.login_fails = fails + 1
                time.sleep(1)
                st.error(f"Wrong password or empty name ({fails + 1}/{MAX_LOGIN_ATTEMPTS})")


if "user" not in st.session_state:
    login()
    st.stop()

api = Backend(st.session_state.user)


def safe(fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except APIError as exc:
        st.error(str(exc))
        return None


def level_style(v):
    c = LEVEL_COLORS.get(v)
    return f"background-color: {c}; color: black; font-weight: bold" if c else ""


# ============================================================ sidebar
st.sidebar.markdown('<div class="cr-brand">🛡️ CyberRisk AI</div><span class="cr-tag">local AI · ISO/IEC 27005</span>',
                    unsafe_allow_html=True)
st.sidebar.caption(f"Signed in as **{st.session_state.user}**")
page = st.sidebar.radio("Navigation", ["System status", "New assessment", "Assessments"])
if st.sidebar.button("Sign out"):
    del st.session_state["user"]
    st.rerun()


# ============================================================ system status
def page_system():
    hero("System status", "Backend, local AI engine and model")
    ok = api.health()
    st.metric("Backend API", "Online" if ok else "Offline")
    if not ok:
        st.error("The backend is not reachable. Start it with start_windows.bat (Windows) or docker compose up -d (Docker).")
        return
    s = safe(api.get, "/api/system")
    if not s:
        return
    c0, c1, c2, c3 = st.columns(4)
    c0.metric("Release", s.get("version", "unknown"))
    if s.get("version") != FRONTEND_VERSION:
        st.error(f"The backend runs version {s.get('version', 'unknown')} but the interface is version "
                 f"{FRONTEND_VERSION}. An old backend is probably still running: close every backend window "
                 "and start again with start_windows.bat.")
    c1.metric("Ollama", "Online" if s["ollama"]["reachable"] else "Offline")
    c2.metric("Model", s["model"])
    c3.metric("Context window (num_ctx)", s["num_ctx"])
    if not s["ollama"]["reachable"]:
        st.error(f"Ollama is not reachable at {s['ollama_url']}. Start the Ollama application on your computer.")
    elif not s["ollama"]["model_available"]:
        st.warning(f"The model '{s['model']}' is not downloaded. Run in a terminal:  ollama pull {s['model']}")
    else:
        st.success("Everything is ready.")
    if s.get("ocr") is False:
        st.info("OCR (Tesseract) is not installed: text PDFs and DOCX work normally, but scanned pages cannot be "
                "read. To analyse scanned documents, install Tesseract OCR and restart the backend.")
    elif s.get("ocr"):
        st.caption("OCR available: scanned pages can be read.")
    st.write("Models available in Ollama:", s["ollama"]["models"])


# ============================================================ new assessment
def document_checks(files) -> bool:
    """Checks every uploaded document before the analysis. Returns True if one cannot be read."""
    cache = st.session_state.setdefault("doc_checks", {})
    unreadable = False
    total_minutes = 0
    for f in files:
        key = (f.name, f.size)
        if key not in cache:
            with st.spinner(f"Checking {f.name}..."):
                cache[key] = safe(api.post, "/api/documents/check", files={"file": (f.name, f.getvalue())})
        res = cache[key]
        if not res:
            continue
        with st.container(border=True):
            if not res["readable"]:
                unreadable = True
                st.error(f"**{f.name}** cannot be analysed: {res['error']}")
                continue
            st.markdown(f"**{f.name}**")
            c1, c2, c3, c4 = st.columns(4)
            c1.metric("Pages", res["pages"])
            c2.metric("Sentences", res["sentences"])
            c3.metric("Language", res["language"])
            c4.metric("Estimated duration", f"≈ {res['estimated_minutes']} min")
            total_minutes += res["estimated_minutes"]
            for w in res["warnings"]:
                st.warning(w)
    if len(files) > 1 and total_minutes:
        st.caption(f"Estimated total duration on this computer: about {total_minutes} minutes "
                   "(less with a GPU or a plugged-in laptop in performance mode).")
    return unreadable


def page_new():
    hero("New risk assessment", "Upload the case study, review the detailed prompt, start the analysis")
    if "defaults" not in st.session_state:
        st.session_state.defaults = safe(api.get, "/api/config/default") or {"config_yaml": "", "instructions": ""}
    d = st.session_state.defaults

    name = st.text_input("Assessment name", "Risk assessment - " + time.strftime("%Y-%m-%d"))
    st.subheader("Input 1 - Case study")
    files = st.file_uploader("Upload the case study documents (PDF or DOCX)", type=["pdf", "docx"],
                             accept_multiple_files=True)
    unreadable = document_checks(files or [])

    st.subheader("Input 2 - Detailed Prompt")
    st.caption("Part A defines the criteria and parameters (read by Python). Part B gives the instructions to the AI.")
    tab_a, tab_b = st.tabs(["Part A - Assessment configuration (YAML)", "Part B - Analyst instructions"])
    with tab_a:
        up = st.file_uploader("Load a YAML file (optional)", type=["yaml", "yml"], key="cfgfile")
        cfg_text = st.text_area("Configuration", up.read().decode() if up else d["config_yaml"], height=420)
        if st.button("Validate configuration"):
            res = safe(api.post, "/api/config/validate", json={"config_yaml": cfg_text})
            if res and res["valid"]:
                st.success(f"Configuration valid. Risk levels: {', '.join(res['levels'])}")
            elif res:
                st.error(res["error"])
    with tab_b:
        ins_text = st.text_area("Instructions", d["instructions"], height=420)

    st.subheader("Run")
    mode = st.radio("Orchestration", ["n8n workflow (recommended)", "Backend directly (without n8n)"], horizontal=True)
    if st.button("🚀 Start risk assessment", type="primary", disabled=not files or unreadable):
        a = safe(api.post, "/api/assessments", data={"name": name, "config_yaml": cfg_text, "instructions": ins_text})
        if not a:
            return
        for f in files:
            if not safe(api.post, f"/api/assessments/{a['id']}/documents", files={"file": (f.name, f.getvalue())}):
                return
        if mode.startswith("n8n"):
            try:
                trigger_n8n(a["id"])
            except APIError as exc:
                st.error(str(exc))
                st.info("You can still run it from the Assessments page with 'Run all stages'.")
                return
        else:
            if not safe(api.post, f"/api/assessments/{a['id']}/run"):
                return
        st.session_state.selected = a["id"]
        st.success(f"Assessment #{a['id']} started. Open the 'Assessments' page to follow its progress.")


# ============================================================ assessment pages
def is_running(a) -> bool:
    return bool(a["running"]) or a["status"] in ("running", "queued")


def status_panel(a):
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Status", a["status"])
    c2.metric("Facts", a["counts"]["facts"])
    c3.metric("Risks", a["counts"]["risks"])
    c4.metric("AI calls", f"{a['llm']['calls']} ({a['llm']['seconds']} s)")
    if a["error"]:
        if a["status"] == "interrupted":
            st.warning(a["error"])
        else:
            st.error(f"Error: {a['error']}")
    if is_running(a):
        st.info(f"⏳ Running stage: {STAGE_LABELS.get(a['current_stage'], a['current_stage'])}. "
                "Local AI analysis can take several minutes.")
    done = a["current_stage"]
    idx = a["stages"].index(done) if done in a["stages"] else -1
    if a["status"] in ("awaiting_validation", "reported"):
        idx = len(a["stages"])
    st.progress(min(1.0, (idx + (0 if a["status"] == "failed" else 1)) / len(a["stages"])) if idx >= 0 else 0.0)


def overview(a):
    running = is_running(a)
    auto = st.toggle("🔄 Auto-refresh every 5 seconds", value=True, key="auto_refresh") if running else False

    @st.fragment(run_every=5 if auto else None)
    def live():
        cur = safe(api.get, f"/api/assessments/{a['id']}") or a
        status_panel(cur)
        if running and not is_running(cur):
            st.rerun()          # finished: reload the whole page with the results

    live()
    if running and not auto and st.button("🔄 Refresh"):
        st.rerun()

    with st.expander("Run stages manually"):
        st.caption("Useful to re-run one stage after changing the prompt or after an error.")
        cols = st.columns(4)
        for i, s in enumerate(a["stages"]):
            if cols[i % 4].button(STAGE_LABELS[s], key=f"st_{s}"):
                with st.spinner(f"Running {STAGE_LABELS[s]}..."):
                    res = safe(api.post, f"/api/assessments/{a['id']}/stages/{s}", params={"reset": True}, timeout=3600)
                if res:
                    st.success(res["result"])
        st.markdown("**Resume automatically from a stage** (runs in the background, the next stages follow "
                    "on their own: you do not need to stay in front of the screen)")
        rc1, rc2 = st.columns([3, 2])
        start = rc1.selectbox("Start from", a["stages"], index=a["stages"].index(a.get("current_stage")) if a["status"] in ("interrupted", "failed")
                              and a.get("current_stage") in a["stages"] else
                              (a["stages"].index("context") if "context" in a["stages"] else 0),
                              format_func=lambda x: STAGE_LABELS[x], key="resume_from", label_visibility="collapsed")
        if rc2.button("▶ Resume from this stage", key="resume_btn"):
            if safe(api.post, f"/api/assessments/{a['id']}/run", params={"start": start}):
                st.rerun()
        if st.button("▶ Run all stages (background)"):
            if safe(api.post, f"/api/assessments/{a['id']}/run"):
                st.rerun()

    st.subheader("Documents")
    st.dataframe(pd.DataFrame(a["documents"]), hide_index=True, width="stretch")
    if a["context"]:
        st.subheader("Organisation context")
        ctx = a["context"]
        st.write(f"**{ctx.get('organisation_name')}** - {ctx.get('industry')} - {ctx.get('size')}")
        st.write(ctx.get("summary", ""))
        st.write("Critical services:", ", ".join(ctx.get("critical_services", [])))
    if a["information_gaps"]:
        st.subheader("Information gaps")
        st.caption("Information that the documents do not give and that should be requested from the organisation.")
        for g in a["information_gaps"]:
            st.write(f"- {g}")


def evidence_tab(aid):
    facts = safe(api.get, f"/api/assessments/{aid}/facts") or []
    if not facts:
        st.info("No facts yet.")
        return
    df = pd.DataFrame(facts)
    c1, c2, c3 = st.columns(3)
    c1.metric("Facts extracted", len(df))
    c2.metric("Rejected (quote not found)", int((~df["evidence_valid"]).sum()))
    c3.metric("Duplicates merged", int(df["duplicate_of"].notna().sum()))
    types = st.multiselect("Type", sorted(df["type"].unique()), default=sorted(df["type"].unique()))
    only_valid = st.checkbox("Hide rejected and duplicate facts", value=True)
    view = df[df["type"].isin(types)]
    if only_valid:
        view = view[view["evidence_valid"] & view["duplicate_of"].isna()]
    st.dataframe(view[["id", "type", "description", "asset_code", "confidence", "quote", "document", "page",
                       "match_score", "evidence_valid", "status"]], hide_index=True, width="stretch")
    with st.form("fact_status"):
        c1, c2 = st.columns(2)
        fid = c1.selectbox("Fact", view["id"].tolist())
        status = c2.selectbox("Decision", ["accepted", "rejected", "pending"])
        if st.form_submit_button("Save decision"):
            if safe(api.patch, f"/api/facts/{fid}", {"status": status}):
                st.success("Saved. Re-run stage 3 to update the inventory if needed.")


def assets_tab(aid):
    assets = safe(api.get, f"/api/assessments/{aid}/assets") or []
    if assets:
        df = pd.DataFrame(assets)[["code", "name", "category", "criticality", "confidentiality", "integrity",
                                   "availability", "justification"]]
        st.dataframe(df, hide_index=True, width="stretch")
    else:
        st.info("No assets yet.")


def risks_tab(aid, assets):
    risks = safe(api.get, f"/api/assessments/{aid}/risks") or []
    if not risks:
        st.info("No risks yet.")
        return
    df = pd.DataFrame(risks)
    df["asset"] = df["asset_code"].map(assets).fillna("")
    table = df[["code", "asset_code", "asset", "threat_event", "likelihood", "impact", "score", "level", "validation_status"]]
    st.dataframe(table.style.map(level_style, subset=["level"]), hide_index=True, width="stretch")

    st.subheader("Review a risk")
    code = st.selectbox("Risk", df["code"].tolist())
    r = df[df["code"] == code].iloc[0]
    st.markdown(f"**Scenario:** {r['scenario']}")
    st.markdown(f"**Threat actor:** {r['threat_actor']} · **Event:** {r['threat_event']} · **Vulnerability:** {r['vulnerability']}")
    st.markdown(f"**Consequences:** {', '.join(r['consequences'])} · **CIA:** {', '.join(r['cia_affected'])}")
    st.markdown(f"**Evaluation:** {r['evaluation']}")
    facts = {f["id"]: f for f in (safe(api.get, f"/api/assessments/{aid}/facts") or [])}
    with st.expander("Evidence"):
        for fid in r["evidence_fact_ids"]:
            f = facts.get(fid)
            if f:
                st.markdown(f"> \"{f['quote']}\"  \n— {f['document']}, page {f['page']} (fact F{fid})")
    with st.form(f"risk_{code}"):
        c1, c2 = st.columns(2)
        l = c1.slider("Likelihood", 1, 5, int(r["likelihood"]))
        c1.caption(r["likelihood_justification"])
        i = c2.slider("Impact", 1, 5, int(r["impact"]))
        c2.caption(r["impact_justification"])
        comment = st.text_area("Analyst comment", r["analyst_comment"])
        decision = st.radio("Decision", ["validated", "rejected", "pending"], horizontal=True,
                            index=["validated", "rejected", "pending"].index(r["validation_status"]))
        if st.form_submit_button("Save"):
            res = safe(api.patch, f"/api/risks/{int(r['id'])}", {"likelihood": l, "impact": i, "analyst_comment": comment,
                                                                  "validation_status": decision})
            if res:
                st.success(f"Saved. New score {res['score']} ({res['level']}) calculated by the risk engine.")
                st.rerun()


def treatments_tab(aid):
    ts = safe(api.get, f"/api/assessments/{aid}/treatments") or []
    if not ts:
        st.info("No treatments yet.")
        return
    df = pd.DataFrame(ts)
    df["controls_txt"] = df["controls"].apply(lambda cs: ", ".join(c["ref"] for c in cs))
    st.dataframe(df[["risk_code", "option", "controls_txt", "priority", "deadline_days", "residual_score",
                     "residual_level", "status", "validation_status"]].style.map(level_style, subset=["residual_level"]),
                 hide_index=True, width="stretch")
    catalogue = safe(api.get, "/api/catalogue") or []
    labels = {c["ref"]: f"{c['ref']} {c['title']}" for c in catalogue}

    st.subheader("Review a treatment")
    code = st.selectbox("Risk", df["risk_code"].tolist(), key="tsel")
    t = df[df["risk_code"] == code].iloc[0]
    for w in t["warnings"] or []:
        st.warning(w)
    for c in t["controls"]:
        st.markdown(f"- **{c['ref']} {c['title']}** - {c.get('rationale', '')}")
    if t["secondary_risks"]:
        st.markdown("**Secondary risks:** " + "; ".join(t["secondary_risks"]))
    with st.form(f"treat_{code}"):
        opts = ["Avoid", "Reduce", "Share", "Accept"]
        option = st.selectbox("Treatment option", opts, index=opts.index(t["option"]) if t["option"] in opts else 1)
        refs = st.multiselect("Controls (ISO/IEC 27001:2022 Annex A)", list(labels), default=[c["ref"] for c in t["controls"]],
                              format_func=lambda x: labels.get(x, x))
        action = st.text_area("Action", t["action_summary"])
        c1, c2 = st.columns(2)
        rl = c1.slider("Expected residual likelihood", 1, 5, int(t["residual_likelihood"]))
        ri = c2.slider("Expected residual impact", 1, 5, int(t["residual_impact"]))
        c1, c2 = st.columns(2)
        owner = c1.text_input("Risk owner", t["risk_owner"])
        aowner = c2.text_input("Action owner", t["action_owner"])
        statuses = ["Proposed", "Approved", "In progress", "Implemented", "Verified"]
        status = st.selectbox("Treatment status", statuses, index=statuses.index(t["status"]) if t["status"] in statuses else 0)
        decision = st.radio("Validation", ["validated", "rejected", "pending"], horizontal=True,
                            index=["validated", "rejected", "pending"].index(t["validation_status"]))
        if st.form_submit_button("Save"):
            res = safe(api.patch, f"/api/treatments/{int(t['id'])}", {
                "option": option, "control_refs": refs, "action_summary": action, "residual_likelihood": rl,
                "residual_impact": ri, "risk_owner": owner, "action_owner": aowner, "status": status,
                "validation_status": decision})
            if res:
                st.success(f"Saved. Expected residual risk: {res['residual_score']} ({res['residual_level']})")
                st.rerun()


def matrix_df(points):
    grid = pd.DataFrame("", index=[f"L{l}" for l in range(5, 0, -1)], columns=[f"I{i}" for i in range(1, 6)])
    for l, i, code in points:
        cell = grid.loc[f"L{l}", f"I{i}"]
        grid.loc[f"L{l}", f"I{i}"] = (cell + " " + code).strip()
    return grid


def matrix_style(grid):
    def color(l, i):
        s = l * i
        lvl = "Critical" if s >= 17 else "High" if s >= 10 else "Moderate" if s >= 5 else "Low"
        return f"background-color: {LEVEL_COLORS[lvl]}; color: black"
    styles = pd.DataFrame([[color(int(r[1:]), int(c[1:])) for c in grid.columns] for r in grid.index],
                          index=grid.index, columns=grid.columns)
    return grid.style.apply(lambda _: styles, axis=None)


def dashboard_tab(aid):
    risks = safe(api.get, f"/api/assessments/{aid}/risks") or []
    ts = {t["risk_code"]: t for t in (safe(api.get, f"/api/assessments/{aid}/treatments") or [])}
    if not risks:
        st.info("No risks yet.")
        return
    df = pd.DataFrame(risks)
    c = st.columns(4)
    for col, lvl in zip(c, ["Critical", "High", "Moderate", "Low"]):
        col.metric(lvl, int((df["level"] == lvl).sum()))
    st.caption("Matrix colours use the default thresholds; the exact levels come from your configuration.")
    c1, c2 = st.columns(2)
    c1.subheader("Initial risk matrix")
    c1.dataframe(matrix_style(matrix_df([(r["likelihood"], r["impact"], r["code"]) for r in risks])), width="stretch")
    c2.subheader("Expected residual risk matrix")
    c2.dataframe(matrix_style(matrix_df([(t["residual_likelihood"], t["residual_impact"], code)
                                         for code, t in ts.items()])), width="stretch")
    st.subheader("Initial vs expected residual score")
    chart = pd.DataFrame({"Initial": df.set_index("code")["score"],
                          "Residual": pd.Series({k: v["residual_score"] for k, v in ts.items()})})
    st.bar_chart(chart, stack=False)


MIME = {"pdf": "application/pdf",
        "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}


def reports_tab(aid):
    st.info("Reports include proposals awaiting human review. Complete all eight analysis stages first, "
            "then review the validation status in the exported files before sharing them.")
    if st.button("📄 Generate the deliverables", type="primary"):
        with st.spinner("Generating..."):
            if safe(api.post, f"/api/assessments/{aid}/reports", timeout=300):
                st.success("Reports generated.")
    reports = safe(api.get, f"/api/assessments/{aid}/reports") or []
    for rep in reports:
        data = safe(api.download, f"/api/assessments/{aid}/reports/{rep['file']}")
        if data:
            # on_click='ignore': no page rerun on click, so the file cannot disappear
            # before the browser has downloaded it ("File not found").
            st.download_button(f"⬇ {rep['description']}", data, file_name=rep["file"],
                               mime=MIME.get(rep["file"].rsplit(".", 1)[-1], "application/octet-stream"),
                               key=f"dl-{aid}-{rep['file']}", on_click="ignore")
    if reports and reports[0].get("folder"):
        st.caption(f"The files are also saved on this computer in: {reports[0]['folder']}")


def audit_tab(aid):
    rows = safe(api.get, f"/api/assessments/{aid}/audit") or []
    st.subheader("Analyst changes")
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    st.subheader("AI calls")
    st.dataframe(pd.DataFrame(safe(api.get, f"/api/assessments/{aid}/llm-calls") or []), hide_index=True,
                 width="stretch")


def page_assessments():
    hero("Assessments", "Follow the analysis, review the results and generate the deliverables")
    items = safe(api.get, "/api/assessments") or []
    if not items:
        st.info("No assessment yet. Create one from 'New assessment'.")
        return
    ids = [x["id"] for x in items]
    default = ids.index(st.session_state.get("selected")) if st.session_state.get("selected") in ids else 0
    aid = st.selectbox("Assessment", ids, index=default,
                       format_func=lambda i: next(f"#{x['id']} - {x['name']} ({x['status']})" for x in items if x["id"] == i))
    st.session_state.selected = aid
    a = safe(api.get, f"/api/assessments/{aid}")
    if not a:
        return
    assets = {x["code"]: x["name"] for x in (safe(api.get, f"/api/assessments/{aid}/assets") or [])}
    tabs = st.tabs(["Overview", "Evidence", "Assets", "Risks", "Treatments", "Dashboard", "Reports", "Audit", "Prompt used"])
    with tabs[0]:
        overview(a)
    with tabs[1]:
        evidence_tab(aid)
    with tabs[2]:
        assets_tab(aid)
    with tabs[3]:
        risks_tab(aid, assets)
    with tabs[4]:
        treatments_tab(aid)
    with tabs[5]:
        dashboard_tab(aid)
    with tabs[6]:
        reports_tab(aid)
    with tabs[7]:
        audit_tab(aid)
    with tabs[8]:
        st.code(a["config_yaml"], language="yaml")
        st.code(a["instructions"], language="markdown")
    with st.sidebar:
        st.divider()
        if st.button("🗑 Delete this assessment"):
            if safe(api.delete, f"/api/assessments/{aid}"):
                st.session_state.pop("selected", None)
                st.rerun()


{"System status": page_system, "New assessment": page_new, "Assessments": page_assessments}[page]()
