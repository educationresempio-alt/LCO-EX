import runpy
import struct
import threading
from pathlib import Path
from types import SimpleNamespace as Obj

import pytest

from lco.monitoring import dial


def sensor(cpu, label, value):
    name = label.encode()
    return bytes([cpu, 0, len(name)]) + name + struct.pack("<?d", False, value)


def test_packet_selection():
    frame = struct.pack("<I", 5) + b"".join(
        [
            sensor(1, "CPU Core #1", 72),
            sensor(1, "CPU Package", 56),
            sensor(0, "VRM", 75),
            sensor(0, "System", 35.5),
            sensor(0, "Motherboard", float("nan")),
        ]
    )
    assert dial.decode_sensors(frame) == {"CPU": 56, "Scheda madre": 35.5}


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"\1",
        bytes(5),
        bytes(65537),
        struct.pack("<I", 257),
        struct.pack("<I", 1) + b"\1\1",
    ],
)
def test_invalid_packet(data):
    with pytest.raises(ValueError):
        dial.decode_sensors(data)


def test_process_tree_and_pid_reuse(monkeypatch):
    ps = dial.psutil

    def proc(pid, name, parent, start, cpu):
        return Obj(
            pid=pid,
            info={
                "name": name,
                "ppid": parent,
                "create_time": start,
                "cpu_times": Obj(user=cpu, system=0),
                "memory_info": Obj(rss=2**20),
            },
        )

    rows = [proc(71, "Codex.exe", 0, 1, 0), proc(72, "helper.exe", 71, 2, 0)]

    def counters():
        return len(rows), [
            (
                p.pid,
                p.info["name"],
                p.info["ppid"],
                p.info["create_time"],
                p.info["cpu_times"].user,
                p.info["memory_info"].rss,
            )
            for p in rows
        ]

    monkeypatch.setattr(dial, "read_counters", counters)
    monkeypatch.setattr(ps, "disk_io_counters", lambda: None)
    monkeypatch.setattr(dial.os, "cpu_count", lambda: 2)
    meter = dial.ProcessMeter()
    assert meter.sample()["agents"][0]["cpu"] is None
    meter.stamp = dial.time.monotonic() - 2
    rows[1] = proc(72, "helper.exe", 71, 2, 1)
    assert meter.sample()["agents"][0]["cpu"] == pytest.approx(25, abs=0.1)
    rows[0] = proc(71, "Codex.exe", 0, 3, 500)
    snapshot = meter.sample()
    assert snapshot["top"][0]["name"] == "helper"
    assert snapshot["agents"][0]["cpu"] == 0


def test_pressure_and_stop(monkeypatch):
    assert not dial.pressure(40, 50, {})
    assert len(dial.pressure(96, 95, {"CPU": 90, "GPU": 86})) == 4
    stop = threading.Event()
    stop.set()
    monkeypatch.setattr(
        dial.psutil, "cpu_percent", lambda **kw: pytest.fail("already stopped")
    )
    dial.resource_delay(stop)


def test_missing_reports_never_certify(tmp_path):
    module = runpy.run_path(
        str(Path(__file__).parents[2] / "scripts" / "golden_a41.py")
    )
    assert module["verify_audit_artifacts"](tmp_path)["status"] == "FAIL"


def test_dashboard(tk_root):
    from lco.gui.mission_control import MissionControlView

    view = MissionControlView(tk_root, object(), lambda _: None)
    try:
        view._render_system(
            {
                "dial": {
                    "temperatures": {"CPU": 51},
                    "peaks": {"CPU": 63},
                    "agents": [
                        {
                            "name": "codex",
                            "count": 2,
                            "group": "AI",
                            "cpu": 2,
                            "mib": 150,
                        }
                    ],
                }
            }
        )
        assert "63" in view.thermal_labels["CPU"].get()
        assert "codex" in view.texts["SISTEMA / PC"].get("1.0", "end")
        view._render_system({})
        assert view.thermal_labels["CPU"].get() == "Non disponibile"
    finally:
        view.close()
        view.destroy()


def test_result_inventory_ignores_stale_files_with_identical_timestamps(tmp_path):
    import os

    from lco.supervision.collector import ResultCollector

    prior = tmp_path / "old-report.json"
    prior.write_text("{}", encoding="utf8")
    collector = ResultCollector(tmp_path)
    collector.begin()
    new = tmp_path / "new-report.json"
    new.write_text("{}", encoding="utf8")
    os.utime(new, (prior.stat().st_mtime, prior.stat().st_mtime))
    assert collector._files(collector.REPORT_PATTERNS, "2099-01-01") == [new]


def test_load_delay_rechecks_and_resumes(monkeypatch):
    checks = iter([97, 30])
    waits = []
    monkeypatch.setattr(dial.psutil, "cpu_percent", lambda **kw: next(checks))
    monkeypatch.setattr(dial.psutil, "virtual_memory", lambda: Obj(percent=40))
    monkeypatch.setattr(dial, "temperatures", dict)
    monkeypatch.setattr(dial, "gpu_temperature", lambda: None)
    dial.resource_delay(Obj(is_set=lambda: False, wait=waits.append))
    assert waits == [2]


def test_windows_sample_returns_unique_ids_and_current_process():
    import os

    if os.name != "nt":
        pytest.skip("Windows Toolhelp")
    from lco.monitoring.windows_sample import collect

    count, data = collect()
    ids = {row[0] for row in data}
    assert count >= len(data) == len(ids)
    assert os.getpid() in ids
    assert all(row[3] > 0 and row[4] >= 0 and row[5] >= 0 for row in data)


def test_diagnostic_result_survives_refresh(tk_root):
    from lco.gui.mission_control import MissionControlView

    view = MissionControlView(
        tk_root,
        Obj(
            full_diagnostic=dict,
            mission_control_snapshot=dict,
            workflow_templates=list,
        ),
        lambda _: None,
    )
    calls = []
    view._background = lambda name, fn: calls.append(name)
    try:
        view.run_diagnostic()
        view.run_diagnostic()
        assert calls == ["diagnostic"]
        view.after_cancel(view._poll_job)
        view._messages.put(("diagnostic", {"status": "PASS", "markdown": "sample.md"}))
        view._poll_messages()
        view._render_snapshot({})
        assert "sample.md" in view.diagnostic_note.get()
        assert not view._diagnosing
    finally:
        view.close()
        view.destroy()
