"""End-to-end verification against live Orion-LD and MinIO services."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.edge.gateway import EdgeGateway
from src.twin.patient_twin import PatientDigitalTwin
from src.twin.state import Observation, PatientProfile


def main() -> int:
    gateway = EdgeGateway(outbox_path=ROOT / "data" / "platform_verification.sqlite")
    if gateway.orion.online():
        gateway.object_store.ensure_bucket()
    before = gateway.status()
    if not before["online"]:
        print(json.dumps({"passed": False, "reason": "platform offline", "status": before}, indent=2))
        return 1
    profile = PatientProfile(patient_id="PLATFORM-VERIFICATION", encounter_id=f"VERIFY-{uuid4()}", baseline={"heart_rate": 80, "systolic_bp": 120, "diastolic_bp": 70, "spo2": 98})
    twin = PatientDigitalTwin(profile, edge_gateway=gateway)
    snapshot = twin.ingest(Observation(patient_id=profile.patient_id, values=profile.baseline))
    payload = gateway.build_payload(twin, snapshot)
    patient_key = payload["patient_key"]
    entity = gateway.orion.get(patient_key)
    after = gateway.status()
    with gateway.connect() as db:
        row = db.execute("SELECT object_key FROM sync_audit WHERE message_id=?", (snapshot.snapshot_id,)).fetchone()
    archived = False
    if row:
        response = gateway.object_store.client.get_object(Bucket=gateway.object_store.bucket, Key=row[0])
        with response["Body"] as body:
            archived = json.load(body) == payload
    result = {"passed": entity["id"].endswith(patient_key) and archived, "entity_id": entity["id"], "archive_readback": archived, "twin_version": snapshot.twin_version, "orion_online": after["orion_online"], "storage_online": after["storage_online"], "synced": after["synced"]}
    print(json.dumps(result, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
