from __future__ import annotations

import numpy as np
from .state import PhysiologicalState, UncertaintyState


def estimate_uncertainty(state: PhysiologicalState, expected_count: int = 9) -> UncertaintyState:
    params = list(state.parameters.values())
    missing = max(0.0, 1 - len(params) / expected_count)
    confidence = float(np.mean([p.measurement_confidence for p in params])) if params else 0.0
    data_quality = float(np.clip(confidence * (1 - 0.7 * missing), 0, 1))
    return UncertaintyState(
        data_quality_score=data_quality,
        state_confidence=float(np.clip(confidence * (1 - missing), 0, 1)),
        missing_fraction=missing,
    )

