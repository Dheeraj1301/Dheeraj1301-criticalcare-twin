from __future__ import annotations

import json
import os
from time import monotonic
from uuid import uuid4
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import httpx
import streamlit as st

from src.analytics.explainability import contribution_note
from src.edge.gateway import EdgeGateway
from src.twin.patient_twin import PatientDigitalTwin
from src.twin.repository import TwinRepository
from src.twin.simulation import SCENARIOS, update_batch
from src.twin.state import DataClass, Observation, PatientProfile
from src.ui.archive import render_archive
from src.ui.cohort import render_cohort
from src.ui.charts import state_history
from src.ui.components import analytics_panel, event_console, live_pipeline, live_signal_panel, metric_card, patient_visual, twin_engine_visual
from src.ui.styles import CSS

ROOT = Path(__file__).resolve().parent
STATE_DIR = Path(os.environ.get("CCT_STATE_DIR", ROOT / "data"))
PAGES = ["Digital Twin Platform", "Snapshot Analytics", "Observation Ingestion", "Evidence Lab"]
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


def create_twin(profile: PatientProfile) -> PatientDigitalTwin:
    repo = TwinRepository(STATE_DIR / "criticalcare_twin.sqlite")
    repo.save_patient(profile)
    gateway = EdgeGateway(outbox_path=STATE_DIR / "edge_outbox.sqlite")
    return PatientDigitalTwin(profile, repository=repo, edge_gateway=gateway)


def init_twin(profile: PatientProfile) -> None:
    twin = create_twin(profile)
    twin.ingest(Observation(patient_id=profile.patient_id, values=profile.baseline, quality={k: 0.82 for k in profile.baseline}, source=DataClass.OBSERVED))
    st.session_state.twin = twin
    st.session_state.ingestion_results = []


def ingest_frame(twin: PatientDigitalTwin, frame: pd.DataFrame) -> list[dict]:
    results = []
    for number, row in frame.iterrows():
        values = {name: float(row[name]) for name in MEASUREMENTS if name in row and pd.notna(row[name])}
        timestamp = pd.to_datetime(row.get("timestamp"), utc=True, errors="coerce")
        if pd.isna(timestamp):
            timestamp = datetime.now(timezone.utc)
        try:
            snapshot = twin.ingest(Observation(patient_id=twin.profile.patient_id, timestamp=timestamp.to_pydatetime() if hasattr(timestamp, "to_pydatetime") else timestamp, values=values, quality={k: 1.0 for k in values}, source=DataClass.OBSERVED))
            results.append({"row": int(number), "status": "accepted", "version": snapshot.twin_version, "timestamp": snapshot.timestamp})
        except ValueError as exc:
            results.append({"row": int(number), "status": "rejected", "reason": str(exc)})
    return results


public_demo = os.getenv("CCT_PUBLIC_DEMO") == "1"
profiles = [] if public_demo else load_profiles()
labels = [p.static_properties.get("display_label", f"Observed encounter {p.encounter_id or p.patient_id}") for p in profiles]
with st.sidebar:
    st.markdown('<div class="eyebrow">CRITICALCARE</div>', unsafe_allow_html=True)
    st.title("Digital twin")
    if not public_demo:
        selected = st.selectbox("Observed encounter", labels)
        profile = profiles[labels.index(selected)]
        if "twin" not in st.session_state or st.session_state.twin.profile.patient_id != profile.patient_id:
            init_twin(profile)
    page = st.radio("Workspace", PAGES)
    st.divider()
    st.caption("FIWARE ORION-LD · NGSI-LD · MINIO")
    simulated = public_demo or st.toggle("Simulated live twin")
    cohort = simulated and st.toggle("Multiple patients")
    count = st.selectbox("Patient count", [2, 3, 4], index=2) if cohort else 1
    interval = st.selectbox("Update interval (seconds)", [2, 3, 5], index=0, disabled=not simulated)
    running = st.toggle("Run generator", disabled=not simulated)
    active_patients = []
    detail = 0
    if simulated:
        st.caption("Synthetic research demo · updates while connected")
        patients = st.session_state.get("demo_twins_by_scenario", {})
        new_patients = []
        for scenario in SCENARIOS[:count]:
            if scenario.name in patients:
                continue
            demo_id = f"DEMO-{uuid4().hex}"
            profile = PatientProfile(
                patient_id=demo_id, encounter_id=demo_id, age=62, baseline=scenario.baseline,
                static_properties={"bmi": 25, "display_label": scenario.name, "scenario": scenario.name},
            )
            new_patients.append((create_twin(profile), scenario))
        if new_patients:
            update_batch(new_patients, interval)
            patients = {**patients, **{scenario.name: twin for twin, scenario in new_patients}}
            st.session_state.demo_twins_by_scenario = patients
        active_patients = [(patients[scenario.name], scenario) for scenario in SCENARIOS[:count]]
        if cohort and page in {"Snapshot Analytics", "Observation Ingestion"}:
            detail = st.selectbox(
                "Patient", range(count),
                format_func=lambda i: f"Patient {i + 1} · {active_patients[i][1].name}",
            )
        schedule = (running, interval, count)
        if schedule != st.session_state.get("demo_schedule"):
            st.session_state.demo_due = monotonic() + interval
            st.session_state.demo_schedule = schedule
    else:
        st.session_state.demo_schedule = None
    st.caption("Outcome model: hospital_death")


@st.fragment(run_every=interval if simulated and running else None)
def render_workspace() -> None:
    twin = active_patients[detail][0] if simulated else st.session_state.twin
    if simulated and running and monotonic() + 0.15 >= st.session_state.demo_due:
        update_batch(active_patients, interval)
        st.session_state.demo_due += interval
        if st.session_state.demo_due <= monotonic():
            st.session_state.demo_due = monotonic() + interval
    if cohort and page == "Digital Twin Platform":
        render_cohort(active_patients, interval, running)
        return
    source = "SIMULATED" if simulated else "OBSERVED"
    st.title("Digital twin" if page == "Digital Twin Platform" else page)
    st.markdown(f'<div class="statusbar"><span class="statuspill">{twin.status}</span><span class="statuspill">{twin.twin_id}</span><span class="statuspill">VERSION {twin.twin_version}</span><span class="statuspill">SOURCE {source}</span></div>', unsafe_allow_html=True)

    if simulated:
        last = twin.last_synchronization_time.isoformat(timespec="milliseconds")
        st.caption(f"Last simulated observation (UTC) · {last}")
        delivery = twin.events.events[-1].event_type
        if delivery == "CLOUD_SYNCED":
            st.success(f"Version {twin.twin_version} sent to Orion-LD and archived in MinIO.")
        elif delivery == "EDGE_SYNC_QUEUED":
            st.warning(f"Version {twin.twin_version} saved locally and queued for delivery.")

    if page == "Command Center":
        a, b, c, d = st.columns(4)
        a.metric("Hospital mortality estimate", f"{twin.risk_state.probability:.1%}", help="Dataset outcome estimate; not a diagnosis")
        b.metric("Anomaly state", twin.risk_state.anomaly_state.upper(), f"score {twin.risk_state.anomaly_score:.2f}")
        c.metric("State confidence", f"{twin.uncertainty.state_confidence:.0%}")
        d.metric("Data quality", f"{twin.uncertainty.data_quality_score:.0%}")
        left, right = st.columns([1.0, 1.8])
        with left:
            patient_visual(twin)
            st.info("This demo uses generated measurements." if simulated else "This encounter baseline comes from the audited ICU dataset.")
        with right:
            items = list(twin.current_state.parameters.items())
            for start in range(0, len(items), 3):
                cols = st.columns(3)
                for col, (name, parameter) in zip(cols, items[start:start + 3]):
                    with col:
                        metric_card(name, parameter.raw_value, parameter.filtered_value, parameter.delta, parameter.trend, parameter.measurement_confidence, parameter.source.value)

    elif page == "Observation Ingestion":
        st.subheader("Ingest observed measurements")
        st.write("Upload timestamped observations from a bedside export, device gateway, or EHR integration. Required measurement names are shown below; `timestamp` is recommended.")
        st.code("timestamp," + ",".join(MEASUREMENTS), language="text")
        uploaded = None if public_demo else st.file_uploader("Observed CSV", type=["csv"], disabled=simulated)
        if uploaded is not None and not simulated:
            frame = pd.read_csv(uploaded)
            st.dataframe(frame.head(20), width="stretch", hide_index=True)
            if st.button("Validate and synchronize observations", type="primary"):
                st.session_state.ingestion_results = ingest_frame(twin, frame)
        if not simulated and st.session_state.ingestion_results:
            st.dataframe(pd.DataFrame(st.session_state.ingestion_results), width="stretch", hide_index=True)
        live_pipeline(twin)
        incoming, engine, outputs = st.columns(3)
        with incoming: live_signal_panel(twin)
        with engine: twin_engine_visual(twin)
        with outputs: analytics_panel(twin)
        event_console(twin.events.events, 10)

    elif page == "State Explorer":
        variable = st.selectbox("State variable", list(twin.current_state.parameters))
        st.plotly_chart(state_history(twin, variable), width="stretch")
        previous = twin.previous_state.vector()
        rows = [{"Variable": name, "X(t-1)": previous.get(name), "Observation": p.raw_value, "X(t)": p.filtered_value, "Delta": p.delta, "Baseline": twin.profile.baseline.get(name), "Trend": p.trend, "Confidence": p.measurement_confidence, "Class": p.source.value} for name, p in twin.current_state.parameters.items()]
        st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)

    elif page == "Risk & Explainability":
        a, b, c = st.columns(3)
        a.metric("Model-estimated hospital mortality", f"{twin.risk_state.probability:.1%}", twin.risk_state.label)
        b.metric("Patient-normalized anomaly", f"{twin.risk_state.anomaly_score:.2f}", twin.risk_state.anomaly_state)
        c.metric("Prediction confidence", f"{twin.risk_state.confidence:.0%}")
        contributions = pd.DataFrame(twin.model_outputs.get("contributions", []), columns=["Feature", "Relative contribution"])
        if not contributions.empty: st.bar_chart(contributions.set_index("Feature"))
        st.info(contribution_note())

    elif page == "Digital Twin Platform":
        st.subheader("Current state")
        observation = twin.observation_buffer[-1]
        st.caption(f"{observation.timestamp.isoformat(timespec='milliseconds')} · {observation.source.value} · Version {twin.twin_version}")
        previous = twin.previous_state.vector()
        rows = [
            {
                "Measurement": name,
                "Incoming reading": value,
                "Previous state": previous.get(name),
                "Updated twin state": twin.current_state.parameters[name].filtered_value,
            }
            for name, value in observation.values.items()
            if value is not None and name in twin.current_state.parameters
        ]
        st.dataframe(rows, width="stretch", hide_index=True)
        risk, anomaly, forecast = st.columns(3)
        risk.metric("Research model estimate", f"{twin.risk_state.probability:.1%}")
        anomaly.metric("Anomaly score", f"{twin.risk_state.anomaly_score:.2f}")
        forecast.metric("Forecast steps recalculated", len(twin.forecast_outputs))
        entity_id = twin.edge_gateway.orion.entity_id(twin.edge_gateway.patient_key(twin.profile.patient_id))
        with twin.edge_gateway.connect() as db:
            receipt = db.execute(
                "SELECT object_key FROM sync_audit WHERE framework = ? ORDER BY synced_at DESC LIMIT 1",
                (entity_id,),
            ).fetchone()
        if receipt:
            with st.expander("Orion-LD current record"):
                try:
                    st.json(twin.edge_gateway.orion.get(twin.edge_gateway.patient_key(twin.profile.patient_id)))
                except httpx.HTTPError:
                    st.info("The current broker record is unavailable.")
            st.caption("Latest archived MinIO object")
            st.code(receipt[0], language=None)
        status = twin.edge_gateway.status()
        a, b, c, d = st.columns(4)
        a.metric("Orion-LD broker", "ONLINE" if status["orion_online"] else "OFFLINE")
        b.metric("MinIO object storage", "ONLINE" if status["storage_online"] else "OFFLINE")
        c.metric("Buffered at edge", status["queued"])
        d.metric("Platform-synced", status["synced"])
        if st.button("Flush edge buffer", disabled=not status["online"]):
            result = twin.edge_gateway.flush()
            st.success(f"Sent {result['sent']} messages; {result['remaining']} remain queued.")
        with st.expander("Processing log"):
            event_console(twin.events.events, 8)

    elif page == "Snapshot Analytics":
        if cohort:
            with st.expander("Orion-LD current record"):
                broker = twin.edge_gateway.orion
                try:
                    entity = broker.get(twin.edge_gateway.patient_key(twin.profile.patient_id))
                    st.caption(f"Broker version {entity['twinVersion']['value']} · {entity['scenario']['value']}")
                    if phase := entity.get("phase"):
                        st.caption(f"Broker phase · {phase['value']}")
                    st.json(entity, expanded=False)
                except (httpx.HTTPError, KeyError):
                    st.info("The current broker record is unavailable.")
        render_archive(twin.edge_gateway, twin.profile.patient_id)

    elif page == "Evidence Lab":
        st.subheader("Held-out model performance")
        metadata = json.loads((ROOT / "models" / "hospital_mortality_metadata.json").read_text(encoding="utf-8"))
        results = [{"Model": name, "ROC-AUC": m["roc_auc"], "PR-AUC": m["pr_auc"], "Precision @ .25": m["precision_at_0.25"], "Recall @ .25": m["recall_at_0.25"], "Brier": m["brier"]} for name, m in metadata["candidates"].items()]
        st.dataframe(pd.DataFrame(results), width="stretch", hide_index=True)


render_workspace()
