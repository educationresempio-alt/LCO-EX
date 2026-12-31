from pathlib import Path

from lco.application.composition import PersistentStateStore, build_application
from lco.application.config import ApplicationConfig
from lco.core.models import TaskRequest


def test_composition_state_store_remove_is_atomic_and_idempotent(tmp_path: Path):
    app = build_application(ApplicationConfig(persistence_dir=tmp_path))
    session = app.engine.create_task(TaskRequest(task_id="remove", title="demo"))
    store = PersistentStateStore(app.persistence)
    store.remove(session.session_id)
    store.remove(session.session_id)
    assert all(item.session_id != session.session_id for item in store.list())
