"""Safe browser action harness backed by the existing governed CDP worker."""
from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from lco.automation.browser import BrowserAction, BrowserActionType, BrowserPolicy, ChromeCdpWorker

from .manager import RealActionManager
from .models import ActionRecord


class BrowserSafeActionHarness:
    """Prepare and execute only local/allowlisted, non-persistent browser work."""

    ACTION_TYPE = "SAFE_BROWSER_ACTION"

    def __init__(self, manager: RealActionManager, state_dir: str | Path) -> None:
        self.manager = manager
        self.state_dir = Path(state_dir).expanduser().resolve()
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.manager.register_executor(self.ACTION_TYPE, self._execute)

    def create_plan(
        self,
        url: str,
        *,
        selector: str = "",
        operation: str = "OPEN",
        value: str = "",
        run_id: str = "",
        agent_id: str = "lco-office-agent",
    ) -> ActionRecord:
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or parsed.hostname not in {"localhost", "127.0.0.1"}:
            raise ValueError("Browser Safe Harness accetta soltanto localhost")
        return self.manager.create_plan(
            action_type=self.ACTION_TYPE,
            target=url,
            run_id=run_id or None,
            workflow_id="browser-safe-action",
            agent_id=agent_id,
            scope={"max_records": 1, "max_files": 0, "max_actions": 1, "allowed_targets": [url]},
            records_count=1,
            expected_changes={"url": url, "selector": selector, "operation": operation.upper(), "value": value, "side_effects_expected": False},
            risk_level="LOW",
            rollback_supported=False,
            dry_run_supported=True,
            approval_required=True,
            metadata={"read_only": True, "external_writes": False},
        )

    def _execute(self, record: ActionRecord) -> dict[str, Any]:
        expected = record.plan.expected_changes
        operation = str(expected.get("operation", "OPEN")).upper()
        action_type = BrowserActionType(operation)
        policy = BrowserPolicy(
            allowed_domains=("localhost", "127.0.0.1"),
            state_dir=self.state_dir,
            download_dir=self.state_dir / "downloads",
            visible=False,
            timeout_seconds=20.0,
        )
        worker = ChromeCdpWorker(policy)
        try:
            action = BrowserAction(
                action_type,
                url=record.plan.target,
                selector=str(expected.get("selector", "")),
                value=str(expected.get("value", "")),
                action_id=record.plan.action_id,
            )
            result = worker.execute(action, retries=1)
            if result.status != "PASS":
                raise RuntimeError(result.error or "azione browser non verificata")
            return {"verified": True, "url": result.url_after, "proof": result.proof, "screenshot": result.screenshot_after, "side_effects_expected": False}
        finally:
            worker.stop()


__all__ = ["BrowserSafeActionHarness"]
