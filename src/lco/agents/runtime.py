"""Persistent assistant memory, skills, learning and reflection runtime."""
from __future__ import annotations

import json
import re
import threading
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Callable, Iterable
from uuid import uuid4


class MemoryKind(StrEnum):
    CONVERSATION = "conversation"
    PROCEDURAL = "procedural"
    ERROR = "error"
    CAPABILITY = "capability"
    USER_PREFERENCE = "user_preference"
    EVALUATION = "evaluation"
    SKILL = "skill"
    REFLECTION = "reflection"


class SkillStatus(StrEnum):
    DRAFT = "DRAFT"
    EXPERIMENTAL = "EXPERIMENTAL"
    TESTING = "TESTING"
    VERIFIED = "VERIFIED"
    ACTIVE = "ACTIVE"
    DEPRECATED = "DEPRECATED"
    DISABLED = "DISABLED"
    ROLLED_BACK = "ROLLED_BACK"
    REJECTED = "REJECTED"


@dataclass(frozen=True)
class AssistantIdentity:
    assistant_id: str
    name: str
    purpose: str
    version: str = "1.0.0"


@dataclass(frozen=True)
class MemoryRecord:
    memory_id: str
    assistant_id: str
    kind: MemoryKind
    origin: str
    timestamp: str
    reliability: float
    valid: bool
    related_task: str
    related_skill: str
    version: int
    content: dict[str, object]

    def as_dict(self) -> dict[str, object]:
        payload = asdict(self)
        payload["kind"] = self.kind.value
        return payload


class AssistantMemory:
    """Append-only, per-assistant memory split by purpose."""

    _SENSITIVE = re.compile(r"password|passwd|secret|token|cookie|api[_ -]?key", re.I)

    def __init__(self, root: Path, assistant_id: str) -> None:
        self.root = root.resolve() / assistant_id / "memory"
        self.root.mkdir(parents=True, exist_ok=True)
        self.assistant_id = assistant_id
        self._lock = threading.Lock()

    def add(
        self,
        kind: MemoryKind,
        content: dict[str, object],
        *,
        origin: str,
        reliability: float = 0.5,
        related_task: str = "",
        related_skill: str = "",
    ) -> MemoryRecord:
        sanitized = self._sanitize(content)
        existing = self.list(kind)
        record = MemoryRecord(
            memory_id=uuid4().hex,
            assistant_id=self.assistant_id,
            kind=kind,
            origin=origin,
            timestamp=datetime.now(UTC).isoformat(),
            reliability=max(0.0, min(1.0, reliability)),
            valid=True,
            related_task=related_task,
            related_skill=related_skill,
            version=len(existing) + 1,
            content=sanitized,
        )
        path = self.root / f"{kind.value}.jsonl"
        with self._lock, path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record.as_dict(), ensure_ascii=False, sort_keys=True) + "\n")
        return record

    def list(self, kind: MemoryKind | None = None) -> tuple[MemoryRecord, ...]:
        if kind is None:
            all_records = [record for member in MemoryKind for record in self.list(member)]
            return tuple(sorted(all_records, key=lambda record: (record.timestamp, record.memory_id)))
        path = self.root / f"{kind.value}.jsonl"
        if not path.is_file():
            return ()
        records: list[MemoryRecord] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                raw = json.loads(line)
                records.append(
                    MemoryRecord(
                        memory_id=str(raw["memory_id"]),
                        assistant_id=str(raw["assistant_id"]),
                        kind=MemoryKind(str(raw["kind"])),
                        origin=str(raw.get("origin", "")),
                        timestamp=str(raw.get("timestamp", "")),
                        reliability=float(raw.get("reliability", 0.0)),
                        valid=bool(raw.get("valid", True)),
                        related_task=str(raw.get("related_task", "")),
                        related_skill=str(raw.get("related_skill", "")),
                        version=int(raw.get("version", 1)),
                        content=dict(raw.get("content", {})),
                    )
                )
            except (KeyError, TypeError, ValueError, json.JSONDecodeError):
                continue
        return tuple(records)

    def invalidate(self, memory_id: str) -> MemoryRecord:
        """Invalidate a demo or incorrect memory while retaining its audit record."""
        target = next((record for record in self.list() if record.memory_id == memory_id), None)
        if target is None:
            raise KeyError(memory_id)
        updated = replace(target, valid=False)
        records = [updated if record.memory_id == memory_id else record for record in self.list(target.kind)]
        path = self.root / f"{target.kind.value}.jsonl"
        with self._lock:
            temporary = path.with_suffix(".tmp")
            temporary.write_text(
                "".join(json.dumps(record.as_dict(), ensure_ascii=False, sort_keys=True) + "\n" for record in records),
                encoding="utf-8",
            )
            temporary.replace(path)
        return updated

    @classmethod
    def _sanitize(cls, content: dict[str, object]) -> dict[str, object]:
        return {
            str(key): "[REDACTED]" if cls._SENSITIVE.search(str(key)) else value
            for key, value in content.items()
            if not cls._SENSITIVE.search(str(value))
        }


@dataclass
class SkillDefinition:
    skill_id: str
    assistant_id: str
    name: str
    description: str
    version: int
    status: SkillStatus
    applications: list[str] = field(default_factory=list)
    prerequisites: list[str] = field(default_factory=list)
    activation_conditions: list[str] = field(default_factory=list)
    required_inputs: list[str] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)
    permissions: list[str] = field(default_factory=list)
    risks: list[str] = field(default_factory=list)
    success_criteria: list[str] = field(default_factory=list)
    rollback: list[str] = field(default_factory=list)
    known_errors: list[str] = field(default_factory=list)
    examples: list[str] = field(default_factory=list)
    counterexamples: list[str] = field(default_factory=list)
    uses: int = 0
    successes: int = 0
    failures: int = 0
    reliability: float = 0.0
    last_test: str = ""
    dependencies: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        payload = asdict(self)
        payload["status"] = self.status.value
        return payload


class SkillRegistry:
    def __init__(self, root: Path, assistant_id: str) -> None:
        self.path = root.resolve() / assistant_id / "skills.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.assistant_id = assistant_id
        self._lock = threading.Lock()

    def list(self) -> tuple[SkillDefinition, ...]:
        if not self.path.is_file():
            return ()
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return ()
        return tuple(self._from_dict(item) for item in payload.get("skills", []) if isinstance(item, dict))

    def get(self, skill_id: str) -> SkillDefinition | None:
        return next((skill for skill in self.list() if skill.skill_id == skill_id), None)

    def active_for(self, query: str) -> tuple[SkillDefinition, ...]:
        words = set(query.casefold().split())
        return tuple(
            skill
            for skill in self.list()
            if skill.status is SkillStatus.ACTIVE
            and words.intersection(set((skill.name + " " + skill.description + " " + " ".join(skill.activation_conditions)).casefold().split()))
        )

    def save(self, skill: SkillDefinition) -> SkillDefinition:
        with self._lock:
            current = list(self.list())
            current = [item for item in current if item.skill_id != skill.skill_id]
            current.append(skill)
            payload = {
                "schema": "lco.assistant.skills.v1",
                "assistant_id": self.assistant_id,
                "skills": [item.as_dict() for item in sorted(current, key=lambda item: item.skill_id)],
            }
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
            temporary.replace(self.path)
        return skill

    def rollback(self, skill_id: str) -> SkillDefinition:
        skill = self.get(skill_id)
        if skill is None:
            raise KeyError(skill_id)
        skill.status = SkillStatus.ROLLED_BACK
        return self.save(skill)

    def record_outcome(self, skill_id: str, *, success: bool) -> SkillDefinition:
        """Persist one real use without making selection itself count as success."""
        skill = self.get(skill_id)
        if skill is None:
            raise KeyError(skill_id)
        skill.uses += 1
        if success:
            skill.successes += 1
        else:
            skill.failures += 1
        attempts = skill.successes + skill.failures
        skill.reliability = skill.successes / attempts if attempts else 0.0
        return self.save(skill)

    @staticmethod
    def _from_dict(raw: dict[str, object]) -> SkillDefinition:
        def strings(name: str) -> list[str]:
            value = raw.get(name, [])
            return [str(item) for item in value] if isinstance(value, list) else []

        def integer(name: str, default: int) -> int:
            value = raw.get(name, default)
            return value if isinstance(value, int) and not isinstance(value, bool) else default

        def number(name: str, default: float) -> float:
            value = raw.get(name, default)
            return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else default

        return SkillDefinition(
            skill_id=str(raw.get("skill_id", "")),
            assistant_id=str(raw.get("assistant_id", "")),
            name=str(raw.get("name", "")),
            description=str(raw.get("description", "")),
            version=integer("version", 1),
            status=SkillStatus(str(raw.get("status", SkillStatus.DRAFT.value))),
            applications=strings("applications"),
            prerequisites=strings("prerequisites"),
            activation_conditions=strings("activation_conditions"),
            required_inputs=strings("required_inputs"),
            tools=strings("tools"),
            steps=strings("steps"),
            permissions=strings("permissions"),
            risks=strings("risks"),
            success_criteria=strings("success_criteria"),
            rollback=strings("rollback"),
            known_errors=strings("known_errors"),
            examples=strings("examples"),
            counterexamples=strings("counterexamples"),
            uses=integer("uses", 0),
            successes=integer("successes", 0),
            failures=integer("failures", 0),
            reliability=number("reliability", 0.0),
            last_test=str(raw.get("last_test", "")),
            dependencies=strings("dependencies"),
        )


@dataclass(frozen=True)
class LearningEvidence:
    sandbox_passed: bool
    human_simulation_score: float
    regression_passed: bool
    repetitions: int
    observations: tuple[str, ...] = ()


class LearningEngine:
    def __init__(self, registry: SkillRegistry, memory: AssistantMemory) -> None:
        self.registry = registry
        self.memory = memory

    def learn(
        self,
        skill: SkillDefinition,
        evaluator: Callable[[SkillDefinition], LearningEvidence],
    ) -> SkillDefinition:
        skill.status = SkillStatus.TESTING
        self.registry.save(skill)
        evidence = evaluator(skill)
        passed = (
            evidence.sandbox_passed
            and evidence.regression_passed
            and evidence.repetitions >= 2
            and evidence.human_simulation_score >= 0.8
        )
        skill.last_test = datetime.now(UTC).isoformat()
        skill.reliability = max(0.0, min(1.0, evidence.human_simulation_score))
        skill.status = SkillStatus.ACTIVE if passed else SkillStatus.REJECTED
        if passed:
            skill.uses += evidence.repetitions
            skill.successes += evidence.repetitions
        else:
            skill.failures += 1
        self.registry.save(skill)
        self.memory.add(
            MemoryKind.SKILL if passed else MemoryKind.ERROR,
            {"skill_id": skill.skill_id, "status": skill.status.value, "observations": list(evidence.observations)},
            origin="learning_engine",
            reliability=skill.reliability,
            related_skill=skill.skill_id,
        )
        return skill


class ReflectionEngine:
    def __init__(self, memory: AssistantMemory) -> None:
        self.memory = memory

    def reflect(
        self,
        *,
        task_id: str,
        skill_id: str,
        worked: Iterable[str],
        failed: Iterable[str],
        improvements: Iterable[str],
    ) -> MemoryRecord:
        failures = tuple(failed)
        if failures:
            self.memory.add(
                MemoryKind.ERROR,
                {"failures": list(failures)},
                origin="reflection",
                related_task=task_id,
                related_skill=skill_id,
            )
        return self.memory.add(
            MemoryKind.REFLECTION,
            {"worked": list(worked), "failed": list(failures), "improvements": list(improvements)},
            origin="reflection",
            reliability=0.8,
            related_task=task_id,
            related_skill=skill_id,
        )


class CapabilityRouter:
    def __init__(self, registry: SkillRegistry) -> None:
        self.registry = registry

    def select(self, query: str) -> SkillDefinition | None:
        candidates = self.registry.active_for(query)
        return max(candidates, key=lambda skill: skill.reliability, default=None)


@dataclass
class AssistantRuntime:
    identity: AssistantIdentity
    memory: AssistantMemory
    skills: SkillRegistry
    learning: LearningEngine
    reflection: ReflectionEngine
    capabilities: CapabilityRouter

    @classmethod
    def open(cls, root: Path, identity: AssistantIdentity) -> "AssistantRuntime":
        memory = AssistantMemory(root, identity.assistant_id)
        skills = SkillRegistry(root, identity.assistant_id)
        return cls(
            identity,
            memory,
            skills,
            LearningEngine(skills, memory),
            ReflectionEngine(memory),
            CapabilityRouter(skills),
        )


__all__ = [
    "AssistantIdentity",
    "AssistantMemory",
    "AssistantRuntime",
    "CapabilityRouter",
    "LearningEngine",
    "LearningEvidence",
    "MemoryKind",
    "MemoryRecord",
    "ReflectionEngine",
    "SkillDefinition",
    "SkillRegistry",
    "SkillStatus",
]
