"""Sole construction boundary for valid Execution Core objects."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any
from uuid import uuid4

from lco.core.execution_core_models import ExecutionContext, ExecutionSession
from lco.core.models import utc_now

from .execution_core_validator import ExecutionValidator


class ExecutionFactory:
    """Create mutually consistent, validated execution sessions and contexts."""

    def __init__(
        self,
        validator: ExecutionValidator,
        clock: Callable[[], datetime] = utc_now,
        identifier_factory: Callable[[], str] = lambda: str(uuid4()),
    ) -> None:
        self._validator = validator
        self._clock = clock
        self._identifier_factory = identifier_factory

    def create(
        self,
        *,
        workflow_id: str,
        task_id: str,
        node_id: str,
        variables: dict[str, Any] | None = None,
        configuration: dict[str, Any] | None = None,
        runtime_data: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
        correlation_id: str | None = None,
    ) -> tuple[ExecutionSession, ExecutionContext]:
        context = ExecutionContext(
            workflow_id=workflow_id,
            task_id=task_id,
            node_id=node_id,
            variables=variables or {},
            configuration=configuration or {},
            runtime_data=runtime_data or {},
            metadata=metadata or {},
        )
        now = self._clock()
        session = ExecutionSession(
            session_id=self._identifier_factory(),
            workflow_id=workflow_id,
            task_id=task_id,
            execution_id=self._identifier_factory(),
            created_at=now,
            updated_at=now,
            metadata=metadata or {},
            correlation_id=correlation_id or self._identifier_factory(),
        )
        self._validator.validate_session(session, context)
        return session, context
