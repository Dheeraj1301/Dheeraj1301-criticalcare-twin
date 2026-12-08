"""Browse and analyze the snapshots that MinIO has accepted."""

import io
import json
import zipfile

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from botocore.exceptions import BotoCoreError, ClientError

from src.analytics.forecast import TrajectoryForecaster
from src.twin.simulation import SCENARIOS_BY_NAME
from src.twin.state import DataClass, ParameterState, PhysiologicalState


@st.cache_data(max_entries=2048, show_spinner=False)
def read_snapshot(endpoint, bucket, key, etag, _client):
    with _client.get_object(Bucket=bucket, Key=key, IfMatch=etag)["Body"] as body:
        return body.read()


def render_archive(gateway, patient_id):
    st.caption("Each version is a timestamped copy of the filtered twin state, derived measures and model outputs after one accepted update.")
    store = gateway.object_store
    try:
        paginator = store.client.get_paginator("list_objects_v2")
        groups = {}
        for page in paginator.paginate(Bucket=store.bucket, Prefix="twins/"):
            for obj in page.get("Contents", []):
                key = obj["Key"]
                parts = key.split("/")
                if len(parts) == 4 and key.endswith(".json"):
                    groups.setdefault(parts[1], []).append(obj)
        if not groups:
            st.info("MinIO has no saved snapshots yet.")
            return
        active = gateway.patient_key(patient_id)
        choices = sorted(groups, key=lambda key: max(x["LastModified"] for x in groups[key]), reverse=True)
        choices.sort(key=lambda key: key != active)
        scope = st.selectbox("Archived encounter", ["Current twin", *choices], format_func=lambda key:
            key if key == "Current twin" else f"{key} · {len(groups[key])} saved")
        key = active if scope == "Current twin" else scope
        if key not in groups:
            st.info("The current twin has no saved snapshots yet. Select an archived encounter above.")
            return
        records = []
        for obj in groups[key]:
            raw = read_snapshot(store.endpoint_url, store.bucket, obj["Key"], obj["ETag"], store.client)
            records.append((obj["Key"], raw, json.loads(raw)))
    except (BotoCoreError, ClientError, ValueError) as exc:
        st.error(f"Could not read the MinIO archive. {exc}")
        return

    twins = list(dict.fromkeys(record[2]["twin_id"] for record in sorted(
        records, key=lambda record: record[2]["timestamp"], reverse=True)))
    twin = st.selectbox("Twin run", twins, key=f"archive_run_{key}")
    records = sorted((record for record in records if record[2]["twin_id"] == twin),
                     key=lambda record: (pd.Timestamp(record[2]["timestamp"]), record[2]["twin_version"]))
    st.metric("Saved in MinIO", len(records))
    choices = {obj_key: (raw, payload) for obj_key, raw, payload in records}
    selected = st.selectbox("Version to inspect", ["Latest saved", *reversed(choices)], key=f"archive_version_{key}_{twin}",
                            format_func=lambda value: value if value == "Latest saved" else
                            f"v{choices[value][1]['twin_version']} · {choices[value][1]['timestamp']}")
    if selected == "Latest saved":
        selected = records[-1][0]
    raw, snapshot = choices[selected]
    scenario = snapshot.get("scenario")
    if scenario:
        st.caption(f"Archived scenario · {scenario}")
        if phase := snapshot.get("phase"):
            st.caption(f"Episode phase · {phase}")
    st.caption(f"Version {snapshot['twin_version']} · {snapshot['timestamp']} · {snapshot['provenance_class']}")
    st.code(selected, language=None)
    left, middle, right = st.columns(3)
    left.download_button("Download selected JSON", raw, selected.rsplit("/", 1)[-1], "application/json", on_click="ignore")
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
        for obj_key, content, _ in records:
            bundle.writestr(obj_key, content)
    middle.download_button("Download all versions (ZIP)", archive.getvalue(), f"{twin}.zip", "application/zip", on_click="ignore")

    rows = []
    for obj_key, _, payload in records:
        rows.append({
            "Version": payload["twin_version"],
            "Timestamp UTC": pd.to_datetime(payload["timestamp"], utc=True),
            "Research risk (%)": 100 * payload["risk"]["probability"],
            "Anomaly score": payload["risk"]["anomaly_score"],
            "Object": obj_key,
            **payload["state"],
        })
    frame = pd.DataFrame(rows)
    right.download_button("Download analysis CSV", frame.to_csv(index=False), f"{twin}.csv", "text/csv", on_click="ignore")
    with st.expander("All saved versions", expanded=True):
        st.dataframe(frame, hide_index=True, width="stretch")
    with st.expander("Selected snapshot JSON"):
        st.json(snapshot)

    history = [payload for obj_key, _, payload in records[:list(choices).index(selected) + 1]]
    series = frame.iloc[:len(history)].set_index("Timestamp UTC")
    measures = sorted(snapshot["state"])
    if not measures:
        return
    episode = SCENARIOS_BY_NAME.get(scenario)
    default_signal = episode.signals[0][0] if episode else "heart_rate"
    signal = st.selectbox("Measurement to forecast", measures,
                          index=measures.index(default_signal) if default_signal in measures else 0,
                          key=f"archive_measurement_{key}")
    states = []
    for payload in history[-9:]:
        timestamp = pd.Timestamp(payload["timestamp"]).to_pydatetime()
        states.append(PhysiologicalState(timestamp=timestamp, parameters={
            signal: ParameterState(raw_value=payload["state"][signal], filtered_value=payload["state"][signal],
                                   rolling_mean=payload["state"][signal],
                                   timestamp=timestamp, source=DataClass.MODEL_ESTIMATED)
        } if signal in payload["state"] else {}))
    spacing = series.index.to_series().diff().dt.total_seconds().dropna()
    spacing = spacing[spacing > 0]
    figure = go.Figure()
    figure.add_scatter(x=series.index, y=series[signal], name="Saved values", mode="lines+markers")
    st.subheader("Measurement history and forecast")
    forecast = snapshot.get("forecast") if snapshot.get("phase") else None
    if forecast:
        figure.add_scatter(
            x=[series.index[-1], *[pd.Timestamp(row["timestamp"]) for row in forecast]],
            y=[snapshot["state"][signal], *[row[signal] for row in forecast]],
            name="Scenario projection", mode="lines+markers", line={"dash": "dash"},
        )
        st.caption("Archived six-step projection from the episode model and the filtered readings.")
    elif len(states) > 1 and not spacing.empty:
        seconds = float(spacing.tail(8).median())
        forecast = TrajectoryForecaster().forecast(states[:-1], states[-1], interval_minutes=seconds / 60)
        figure.add_scatter(x=[states[-1].timestamp, *[row["timestamp"] for row in forecast]],
                           y=[snapshot["state"][signal], *[row[signal] for row in forecast]],
                           name="Trend projection", mode="lines+markers", line={"dash": "dash"})
        st.caption(f"Six projected steps at approximately {seconds:g} seconds per step, using the archived history through the selected version.")
    else:
        st.caption("A forecast appears after two snapshots with different timestamps.")
    st.plotly_chart(figure, width="stretch")
    st.subheader("Research prediction and anomaly history")
    risk, anomaly = st.columns(2)
    risk.line_chart(series["Research risk (%)"])
    anomaly.line_chart(series["Anomaly score"])

    st.subheader("Measurement heat map")
    values = series[measures]
    spread = values.std(ddof=0).replace(0, 1)
    scaled = (values - values.mean()) / spread
    labels = [f"v{row['Version']} · {row['Timestamp UTC'].strftime('%H:%M:%S.%f')[:-3]}" for row in rows[:len(history)]]
    heatmap = go.Heatmap(x=labels, y=measures, z=scaled.T.to_numpy(), customdata=values.T.to_numpy(),
                         colorscale="RdBu_r", zmid=0, colorbar={"title": "Std. deviations"},
                         hovertemplate="%{x}<br>%{y}: %{customdata:.2f}<extra></extra>")
    st.plotly_chart(go.Figure(heatmap), width="stretch")
    st.caption("Color shows how far each value is above or below that measurement’s mean in the displayed history. Hover for the saved value.")
