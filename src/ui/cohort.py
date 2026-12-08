"""Compact overview of the live synthetic cohort."""

import plotly.graph_objects as go
import streamlit as st


def render_cohort(patients, interval, running):
    st.title("Live patient overview")
    state = "Running" if running else "Paused"
    synced = sum(twin.events.events[-1].event_type == "CLOUD_SYNCED" for twin, _ in patients)
    last = max(twin.last_synchronization_time for twin, _ in patients)
    st.caption(
        f"{state} · {len(patients)} synthetic patients · {interval}s interval · "
        f"{synced}/{len(patients)} synced to Orion-LD and MinIO · Latest observation {last:%H:%M:%S.%f} UTC"
    )
    for start in range(0, len(patients), 2):
        row = patients[start:start + 2]
        # A third patient spans the second row. Four patients use a 2 × 2 grid.
        for index, ((twin, scenario), column) in enumerate(zip(row, st.columns(len(row))), start=start + 1):
            with column, st.container(border=True, key=f"cohort_patient_{index}"):
                _, phase = scenario.phase(twin.twin_version - 1)
                st.markdown(f"**Patient {index}** · {scenario.name} · {phase}")
                vitals = twin.observation_buffer[-1].values
                st.markdown("  |  ".join(
                    f"{label} **{vitals[name]:g}** {unit}" for name, label, unit in scenario.signals
                ))
                key, label, unit = scenario.signals[0]
                history = twin.state_history[-16:]
                trace = [item.parameters[key].filtered_value for item in history]
                times = [item.timestamp for item in history]
                figure = go.Figure()
                figure.add_scatter(x=times, y=trace, mode="lines+markers", name="Filtered",
                                   marker={"size": 4, "color": "#45d6c7"})
                if twin.forecast_outputs:
                    forecast = twin.forecast_outputs
                    figure.add_scatter(
                        x=[times[-1], *[step["timestamp"] for step in forecast]],
                        y=[trace[-1], *[step[key] for step in forecast]], mode="lines",
                        line={"dash": "dash", "color": "#ffbd59"}, name="Scenario projection",
                    )
                figure.update_layout(
                    height=112, margin={"l": 0, "r": 4, "t": 2, "b": 1}, showlegend=False,
                    yaxis={"title": {"text": unit, "font": {"size": 10}}, "tickfont": {"size": 10}},
                    xaxis={"showticklabels": False}, hovermode="closest",
                )
                st.plotly_chart(figure, width="stretch", key=f"cohort_chart_{index}",
                                config={"displayModeBar": False})
                delivery = twin.events.events[-1].event_type
                status = "Orion-LD ✓ · MinIO ✓" if delivery == "CLOUD_SYNCED" else "Delivery queued"
                st.caption(f"v{twin.twin_version} · {status} · {label} trend (dashed projection)")
