from datetime import timedelta

from src.twin.patient_twin import PatientDigitalTwin
from src.twin.simulation import SCENARIOS, update_batch
from src.twin.state import PatientProfile


def test_episode_shapes_diverge_and_their_projections_follow_the_active_phase():
    heart, copd, diabetes, pressure = SCENARIOS
    assert heart.readings(4)["heart_rate"] < heart.readings(12)["heart_rate"]
    assert heart.readings(12)["systolic_bp"] < heart.readings(30)["systolic_bp"]
    assert copd.readings(6)["spo2"] < copd.readings(13)["spo2"]
    assert copd.readings(15)["spo2"] < copd.readings(13)["spo2"]
    assert diabetes.readings(10)["glucose"] > diabetes.readings(20)["glucose"] > diabetes.readings(31)["glucose"]
    assert pressure.readings(4)["systolic_bp"] > pressure.readings(11)["systolic_bp"]

    patients = [
        (PatientDigitalTwin(PatientProfile(
            patient_id=str(index), baseline=scenario.baseline,
            static_properties={"scenario": scenario.name},
        )), scenario)
        for index, scenario in enumerate(SCENARIOS)
    ]
    for _ in range(5):
        snapshots = update_batch(patients, interval_seconds=2)
        assert len({snapshot.state.timestamp for snapshot in snapshots}) == 1

    for twin, _ in patients:
        assert twin.forecast_outputs[0]["timestamp"] - twin.last_synchronization_time == timedelta(seconds=2)
        assert len(twin.forecast_outputs) == 6
    heart, copd, diabetes, pressure = [twin for twin, _ in patients]
    assert heart.forecast_outputs[-1]["heart_rate"] > heart.current_state.parameters["heart_rate"].filtered_value
    assert copd.forecast_outputs[1]["spo2"] < copd.current_state.parameters["spo2"].filtered_value
    assert diabetes.forecast_outputs[-1]["glucose"] > diabetes.current_state.parameters["glucose"].filtered_value
    assert pressure.forecast_outputs[-1]["systolic_bp"] < pressure.current_state.parameters["systolic_bp"].filtered_value
