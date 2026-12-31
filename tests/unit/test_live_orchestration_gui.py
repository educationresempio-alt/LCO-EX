from __future__ import annotations

from lco.gui.live_orchestration_panel import dashboard_rows


def test_dashboard_rows_only_exposes_suspended_job_controls() -> None:
    rows = dashboard_rows(
        {
            "suspended_jobs": [
                {
                    "job_id": "job-1",
                    "state": "PAUSED_QUOTA_KIMI",
                    "provider_id": "kimi",
                    "recommended_action": "wait or reassign",
                }
            ]
        }
    )
    assert rows == [
        ("job-1", "PAUSED_QUOTA_KIMI", "kimi", "", "", "0%", "nessun checkpoint", "wait or reassign")
    ]
