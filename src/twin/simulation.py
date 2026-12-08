"""Condition-specific synthetic vital signs for the presentation."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from itertools import pairwise
from math import sin

from src.data.validation import BOUNDS
from src.twin.state import DataClass, Observation


@dataclass(frozen=True)
class Scenario:
    name: str
    signals: tuple[tuple[str, str, str], ...]
    baseline: dict[str, float]
    swings: dict[str, float]

    phases: tuple[tuple[int, float, str], ...]

    def phase(self, tick: int) -> tuple[float, str]:
        position = tick % self.phases[-1][0]
        for (start, initial, label), (end, target, _) in pairwise(self.phases):
            if position < end:
                fraction = (position - start) / (end - start)
                return initial + fraction * (target - initial), label
        raise ValueError("Scenario phases must cover the complete episode")

    def readings(self, tick: int) -> dict[str, float]:
        severity, _ = self.phase(tick)
        readings = {}
        for index, (name, baseline) in enumerate(self.baseline.items()):
            low, high = BOUNDS[name]
            fluctuation = 0 if name == "gcs" else 0.004 * baseline * sin(tick * 0.71 + index)
            value = baseline + self.swings.get(name, 0) * severity + fluctuation
            readings[name] = round(min(high, max(low, value)), 2)
        return readings

    def project(self, state, tick: int, interval_minutes: float) -> list[dict]:
        """Anchor each projection to filtered vitals, then advance the scripted episode."""
        severity, _ = self.phase(tick)
        projections = []
        for step in range(1, 7):
            future_severity, future_phase = self.phase(tick + step)
            row = {
                "timestamp": state.timestamp + timedelta(minutes=step * interval_minutes),
                "step": step,
                "phase": future_phase,
            }
            for name, parameter in state.parameters.items():
                low, high = BOUNDS[name]
                shift = self.swings.get(name, 0) * (future_severity - severity)
                row[name] = round(min(high, max(low, parameter.filtered_value + shift)), 2)
            projections.append(row)
        return projections


_BASELINE = {
    "heart_rate": 82, "systolic_bp": 116, "diastolic_bp": 72, "respiratory_rate": 17,
    "spo2": 97, "temperature": 36.9, "glucose": 108, "potassium": 4.1, "gcs": 15,
}
_HR = ("heart_rate", "Heart rate", "bpm")
_SPO2 = ("spo2", "SpO₂", "%")
_RR = ("respiratory_rate", "Breathing", "/min")
_SBP = ("systolic_bp", "Systolic BP", "mmHg")
_DBP = ("diastolic_bp", "Diastolic BP", "mmHg")
_GLUCOSE = ("glucose", "Glucose", "mg/dL")

SCENARIOS = (
    Scenario("Heart failure", (_HR, _SBP, _SPO2),
             {**_BASELINE, "heart_rate": 88, "systolic_bp": 110, "spo2": 96},
             {"heart_rate": 31, "systolic_bp": -19, "diastolic_bp": -8, "respiratory_rate": 11, "spo2": -5},
             ((0, 0, "Baseline"), (2, 0, "Congestion builds"), (12, 1, "Sustained congestion"),
              (17, 1, "Gradual recovery"), (30, 0, "Stable"), (34, 0, "Baseline"))),
    Scenario("COPD flare", (_SPO2, _RR, _HR),
             {**_BASELINE, "spo2": 94, "respiratory_rate": 20},
             {"spo2": -8, "respiratory_rate": 14, "heart_rate": 16},
             ((0, 0, "Baseline"), (4, 0, "Abrupt flare"), (6, 1, "Low oxygen"),
              (9, 0.8, "Partial recovery"), (13, 0.3, "Second dip"), (15, 0.8, "Recovery"),
              (23, 0, "Stable"), (28, 0, "Baseline"))),
    Scenario("Diabetes · glucose excursion", (_GLUCOSE, _HR, _SPO2),
             {**_BASELINE, "glucose": 127},
             {"glucose": 110, "heart_rate": 6},
             ((0, 0, "Pre-meal baseline"), (3, 0, "Post-meal rise"), (10, 1, "Glucose peak"),
              (12, 0.95, "Slow glucose clearance"), (31, 0, "Baseline"), (39, 0, "Pre-meal baseline"))),
    Scenario("Hypertension", (_SBP, _DBP, _HR),
             {**_BASELINE, "systolic_bp": 144, "diastolic_bp": 90},
             {"systolic_bp": 36, "diastolic_bp": 20, "heart_rate": 9},
             ((0, 0, "Elevated baseline"), (1, 0, "Pressure rises"), (4, 1, "Brief pressure surge"),
              (6, 0.85, "Pressure settles"), (11, 0, "Elevated baseline"), (20, 0, "Elevated baseline"))),
)


SCENARIOS_BY_NAME = {scenario.name: scenario for scenario in SCENARIOS}


def update_batch(patients, interval_seconds):
    """Ingest one observation per twin with a shared tick time."""
    timestamp = datetime.now(timezone.utc)

    def ingest(patient):
        twin, scenario = patient
        return twin.ingest(Observation(
            patient_id=twin.profile.patient_id,
            timestamp=timestamp,
            values=scenario.readings(twin.twin_version),
            source=DataClass.SIMULATED,
            sample_interval_seconds=interval_seconds,
        ))

    if len(patients) == 1:
        return [ingest(patients[0])]
    with ThreadPoolExecutor(max_workers=len(patients)) as executor:
        return list(executor.map(ingest, patients))
