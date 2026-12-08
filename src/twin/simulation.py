"""Condition-specific synthetic vital signs for the presentation."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from math import cos, sin

from src.data.validation import BOUNDS
from src.twin.state import DataClass, Observation


@dataclass(frozen=True)
class Scenario:
    name: str
    signals: tuple[tuple[str, str, str], ...]
    baseline: dict[str, float]
    swings: dict[str, float]

    def readings(self, tick: int) -> dict[str, float]:
        # A slow flare and recovery with smaller oscillations between peaks.
        flare = (1 - cos(tick * 0.32)) / 2
        readings = {}
        for index, (name, baseline) in enumerate(self.baseline.items()):
            low, high = BOUNDS[name]
            fluctuation = 0 if name == "gcs" else 0.008 * baseline * sin(tick * 0.71 + index)
            value = baseline + self.swings.get(name, 0) * flare + fluctuation
            readings[name] = round(min(high, max(low, value)), 2)
        return readings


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
             {"heart_rate": 31, "systolic_bp": -19, "diastolic_bp": -8, "respiratory_rate": 11, "spo2": -5}),
    Scenario("COPD flare", (_SPO2, _RR, _HR),
             {**_BASELINE, "spo2": 94, "respiratory_rate": 20},
             {"spo2": -8, "respiratory_rate": 14, "heart_rate": 16}),
    Scenario("Diabetes · glucose excursion", (_GLUCOSE, _HR, _SPO2),
             {**_BASELINE, "glucose": 127},
             {"glucose": 110, "heart_rate": 6}),
    Scenario("Hypertension", (_SBP, _DBP, _HR),
             {**_BASELINE, "systolic_bp": 144, "diastolic_bp": 90},
             {"systolic_bp": 36, "diastolic_bp": 20, "heart_rate": 9}),
)


def update_batch(patients):
    """Ingest one observation per twin with a shared tick time."""
    timestamp = datetime.now(timezone.utc)

    def ingest(patient):
        twin, scenario = patient
        return twin.ingest(Observation(
            patient_id=twin.profile.patient_id,
            timestamp=timestamp,
            values=scenario.readings(twin.twin_version),
            source=DataClass.SIMULATED,
        ))

    if len(patients) == 1:
        return [ingest(patients[0])]
    with ThreadPoolExecutor(max_workers=len(patients)) as executor:
        return list(executor.map(ingest, patients))
