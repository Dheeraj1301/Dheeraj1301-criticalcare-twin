from __future__ import annotations
import pandas as pd
import plotly.graph_objects as go

COLORS = {"raw":"#8ea6ad", "filtered":"#45d6c7", "baseline":"#ffbd59"}


def state_history(twin, variable):
    rows = []
    for state in twin.state_history:
        if variable in state.parameters:
            p = state.parameters[variable]
            rows.append({"timestamp": state.timestamp, "raw": p.raw_value, "filtered": p.filtered_value})
    fig = go.Figure()
    if rows:
        df = pd.DataFrame(rows)
        fig.add_trace(go.Scatter(x=df.timestamp, y=df.raw, name="Raw sensor", line=dict(color=COLORS["raw"], dash="dot")))
        fig.add_trace(go.Scatter(x=df.timestamp, y=df.filtered, name="Filtered twin", line=dict(color=COLORS["filtered"], width=3)))
        fig.add_hline(y=twin.profile.baseline.get(variable, 0), line_color=COLORS["baseline"], annotation_text="Patient baseline")
    fig.update_layout(template="plotly_dark", paper_bgcolor="#0a171d", plot_bgcolor="#0a171d", margin=dict(l=20,r=20,t=35,b=20), height=360, legend=dict(orientation="h"))
    return fig

