from __future__ import annotations

import json
import os
import hashlib
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import streamlit as st

from src.analytics.explainability import contribution_note
from src.edge.gateway import EdgeGateway
from src.twin.patient_twin import PatientDigitalTwin
from src.twin.repository import TwinRepository
from src.twin.state import DataClass, Observation, PatientProfile
from src.ui.charts import state_history
from src.ui.components import event_console, live_pipeline, metric_card, patient_visual
from src.ui.styles import CSS

ROOT = Path(__file__).resolve().parent
PAGES = ["Command Center", "Observation Ingestion", "State Explorer", "Risk & Explainability", "Digital Twin Platform", "Evidence Lab"]
MEASUREMENTS = ["heart_rate", "systolic_bp", "diastolic_bp", "respiratory_rate", "spo2", "temperature", "glucose", "potassium", "gcs"]

st.set_page_config(page_title="CRITICALCARE-TWIN", page_icon="T", layout="wide", initial_sidebar_state="expanded")
st.markdown(CSS, unsafe_allow_html=True)


@st.cache_data
def load_profiles() -> list[PatientProfile]:
    path = ROOT / "data" / "metadata" / "observed_profiles.json"
    if not path.exists():
        st.error("Observed profiles are missing. Run `python scripts/download_data.py` and `python scripts/prepare_data.py`.")
        st.stop()
    return [PatientProfile.model_validate(x) for x in json.loads(path.read_text(encoding="utf-8"))]


def init_twin(profile: PatientProfile) -> None:
    repo = TwinRepository(ROOT / "data" / "criticalcare_twin.sqlite")
    repo.save_patient(profile)
    gateway = EdgeGateway(outbox_path=ROOT / "data" / "platform_outbox.sqlite")
    identity = hashlib.sha256(f"{profile.patient_id}:{profile.encounter_id}".encode()).hexdigest()[:24]
    twin = PatientDigitalTwin(profile, twin_id=f"TWIN-{identity}", repository=repo, edge_gateway=gateway)
    history = repo.snapshots(twin.twin_id)
    if history:
        latest = history[-1]
        twin.state_history = [snapshot.state for snapshot in history[-500:]]
        twin.previous_state = history[-2].state if len(history) > 1 else twin.previous_state
        twin.current_state = latest.state
        twin.derived_state = latest.derived_state
        twin.risk_state = latest.risk_state
        twin.uncertainty = latest.uncertainty
        twin.twin_version = latest.twin_version
        twin.last_synchronization_time = latest.state.timestamp
    else:
        from src.twin.state import PhysiologicalState
        from src.twin.state_estimator import StateEstimator
        baseline = Observation(patient_id=profile.patient_id, values=profile.baseline, timestamp=datetime(1970, 1, 1, tzinfo=timezone.utc), source=DataClass.DERIVED)
        twin.current_state = StateEstimator().estimate(baseline, PhysiologicalState(), [])
    st.session_state.twin = twin
    st.session_state.ingestion_results = []


def ingest_frame(twin: PatientDigitalTwin, frame: pd.DataFrame) -> list[dict]:
    results = []
    times = pd.to_datetime(frame.get("timestamp", pd.Series(index=frame.index, dtype=str)), utc=True, errors="coerce", format="mixed")
    for number in times.sort_values(kind="stable").index:
        row, timestamp = frame.loc[number], times.loc[number]
        try:
            if pd.isna(timestamp):
                raise ValueError("A valid observation timestamp is required.")
            if str(row.get("encounter_id")) != twin.profile.encounter_id:
                raise ValueError("Encounter ID does not match the selected encounter.")
            values = {name: float(row[name]) for name in MEASUREMENTS if name in row and pd.notna(row[name])}
            key = hashlib.sha256(json.dumps([twin.twin_id, timestamp.isoformat(), values], sort_keys=True).encode()).hexdigest()
            if twin.repository.has_observation(key):
                raise ValueError("Duplicate observation.")
            snapshot = twin.ingest(Observation(observation_id=key, patient_id=twin.profile.patient_id, timestamp=timestamp.to_pydatetime(), values=values, source=DataClass.OBSERVED))
            results.append({"row": int(number), "status": "accepted", "version": snapshot.twin_version, "timestamp": snapshot.timestamp})
        except ValueError as exc:
            results.append({"row": int(number), "status": "rejected", "reason": str(exc)})
    return results


profiles = load_profiles()
labels = [p.static_properties.get("display_label", f"Observed encounter {p.encounter_id or p.patient_id}") for p in profiles]
with st.sidebar:
    st.markdown('<div class="eyebrow">OBSERVED DATA / DIGITAL TWIN</div>', unsafe_allow_html=True)
    st.title("TWIN")
    selected = st.selectbox("Observed encounter", labels)
    profile = profiles[labels.index(selected)]
    if "twin" not in st.session_state or st.session_state.twin.profile.encounter_id != profile.encounter_id:
        init_twin(profile)
    page = st.radio("Workspace", PAGES)
    st.divider()
    st.caption("FIWARE ORION-LD · NGSI-LD · MINIO")
    st.caption("Outcome model: hospital_death")

twin = st.session_state.twin
st.markdown('<div class="eyebrow">PATIENT-SPECIFIC COMPUTATIONAL REPRESENTATION</div>', unsafe_allow_html=True)
st.title(page)
st.markdown(f'<div class="statusbar"><span class="statuspill">{twin.status}</span><span class="statuspill">{twin.twin_id}</span><span class="statuspill">VERSION {twin.twin_version}</span></div>', unsafe_allow_html=True)

if page == "Command Center":
    a, b, c, d = st.columns(4)
    a.metric("Hospital mortality estimate", format(twin.risk_state.probability, ".1%") if twin.risk_state.probability is not None else "Unavailable")
    b.metric("Anomaly state", twin.risk_state.anomaly_state.upper(), f"score {twin.risk_state.anomaly_score:.2f}")
    c.metric("State confidence", f"{twin.uncertainty.state_confidence:.0%}")
    d.metric("Data quality", f"{twin.uncertainty.data_quality_score:.0%}")
    left, right = st.columns([1.0, 1.8])
    with left:
        patient_visual(twin)
        st.info(f"Encounter {twin.profile.encounter_id}. Baseline values summarize the source ICU encounter.")
    with right:
        items = list(twin.current_state.parameters.items())
        for start in range(0, len(items), 3):
            cols = st.columns(3)
            for col, (name, parameter) in zip(cols, items[start:start + 3]):
                with col:
                    metric_card(name, parameter.raw_value, parameter.filtered_value, parameter.delta, parameter.trend, parameter.measurement_confidence, parameter.source.value)

elif page == "Observation Ingestion":
    st.subheader("Ingest observed measurements")
    st.write("Upload an authorized CSV with encounter ID, timestamp and at least one measurement per row. Use ISO 8601 timestamps with a time zone.")
    st.code("encounter_id,timestamp," + ",".join(MEASUREMENTS), language="text")
    uploaded = st.file_uploader("Observed CSV", type=["csv"])
    if uploaded is not None:
        if st.button("Validate and synchronize observations", type="primary"):
            try:
                st.session_state.ingestion_results = ingest_frame(twin, pd.read_csv(uploaded, dtype={"encounter_id": str}))
            except (ValueError, UnicodeError) as exc:
                st.error(f"Unable to read CSV: {exc}")
    feed = os.getenv("CCT_OBSERVATION_CSV")
    if feed:
        @st.fragment(run_every=5)
        def poll_feed():
            path = Path(feed)
            try:
                stamp = path.stat().st_mtime_ns
                feed_key = (str(path), stamp, twin.twin_id)
                if st.session_state.get("feed_key") != feed_key:
                    st.session_state.ingestion_results = ingest_frame(twin, pd.read_csv(path, dtype={"encounter_id": str}))
                    st.session_state.feed_key = feed_key
                    st.rerun()
                st.caption(f"Last synchronized observation: {twin.last_synchronization_time or 'Waiting for observations'}")
            except (OSError, ValueError) as exc:
                st.warning(f"Feed unavailable: {exc}")
        poll_feed()
    if st.session_state.ingestion_results:
        st.dataframe(pd.DataFrame(st.session_state.ingestion_results), width="stretch", hide_index=True)
    live_pipeline(twin)
    event_console(twin.events.events, 10)

elif page == "State Explorer":
    variable = st.selectbox("State variable", list(twin.current_state.parameters))
    st.plotly_chart(state_history(twin, variable), width="stretch")
    previous = twin.previous_state.vector()
    rows = [{"Variable": name, "X(t-1)": previous.get(name), "Observation": p.raw_value, "X(t)": p.filtered_value, "Delta": p.delta, "Baseline": twin.profile.baseline.get(name), "Trend": p.trend, "Confidence": p.measurement_confidence, "Class": p.source.value} for name, p in twin.current_state.parameters.items()]
    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)

elif page == "Risk & Explainability":
    a, b = st.columns(2)
    a.metric("Model-estimated hospital mortality", format(twin.risk_state.probability, ".1%") if twin.risk_state.probability is not None else "Unavailable", twin.risk_state.label)
    b.metric("Patient-normalized anomaly", f"{twin.risk_state.anomaly_score:.2f}", twin.risk_state.anomaly_state)
    contributions = pd.DataFrame(twin.model_outputs.get("contributions", []), columns=["Feature", "Relative contribution"])
    if not contributions.empty: st.bar_chart(contributions.set_index("Feature"))
    st.info(contribution_note())

elif page == "Digital Twin Platform":
    status = twin.edge_gateway.status()
    a, b, c, d = st.columns(4)
    a.metric("Orion-LD broker", "ONLINE" if status["orion_online"] else "OFFLINE")
    b.metric("MinIO object storage", "ONLINE" if status["storage_online"] else "OFFLINE")
    c.metric("Buffered at edge", status["queued"])
    d.metric("Platform-synced", status["synced"])
    if st.button("Flush edge buffer", disabled=not status["online"]):
        result = twin.edge_gateway.flush()
        st.success(f"Sent {result['sent']} messages; {result['remaining']} remain queued.")
    st.graphviz_chart('''digraph { rankdir=LR; node [shape=box style="rounded,filled" fillcolor="#10252c" color="#45d6c7" fontcolor="#e7f0f2"]; Source [label="Observed CSV / device / EHR"]; Edge [label="Edge validation + analytics"]; Queue [label="Offline outbox"]; Orion [label="FIWARE Orion-LD\nNGSI-LD entity graph"]; Mongo [label="MongoDB\ncurrent context"]; MinIO [label="MinIO\nimmutable JSON snapshots"]; Dashboard [label="Streamlit dashboard"]; Source -> Edge -> Queue -> Orion; Orion -> Mongo; Queue -> MinIO; Orion -> Dashboard; Edge -> Dashboard; }''', width="stretch")
    st.write(f"Framework: **{status['framework']}**  |  Storage: **{status['storage']}**  |  Broker: `{status['orion_url']}`")

elif page == "Evidence Lab":
    metadata = json.loads((ROOT / "models" / "hospital_mortality_metadata.json").read_text(encoding="utf-8"))
    results = [{"Model": name, "ROC-AUC": m["roc_auc"], "PR-AUC": m["pr_auc"], "Precision @ .25": m["precision_at_0.25"], "Recall @ .25": m["recall_at_0.25"], "Brier": m["brier"]} for name, m in metadata["candidates"].items()]
    st.dataframe(pd.DataFrame(results), width="stretch", hide_index=True)
    st.caption("Candidate metrics are from patient-grouped development validation.")
    if final := metadata.get("final_test"):
        st.subheader("Final patient-grouped test")
        st.dataframe(pd.DataFrame([
            {"Cutoff": metadata["threshold"], "Precision": final["precision"], "Recall": final["recall"], "Confusion matrix": str(final["confusion_matrix"])},
            {"Cutoff": .25, **{k.title(): v for k, v in final["baseline_threshold_0.25"].items() if k != "confusion_matrix"},
             "Confusion matrix": str(final["baseline_threshold_0.25"]["confusion_matrix"])},
        ]), hide_index=True)
        st.caption(f"ROC-AUC {final['roc_auc']:.3f} · PR-AUC {final['pr_auc']:.3f} · Brier {final['brier']:.3f}")
