from pathlib import Path

from streamlit.testing.v1 import AppTest


def test_all_dashboard_pages_render():
    pages = ["Digital Twin Platform", "Snapshot Analytics", "Observation Ingestion", "Evidence Lab"]
    app_path = Path(__file__).resolve().parents[1] / "app.py"
    app = AppTest.from_file(app_path, default_timeout=30).run()
    assert not app.exception
    for page in pages:
        app.radio[0].set_value(page).run()
        assert not app.exception, f"{page} raised {app.exception}"
