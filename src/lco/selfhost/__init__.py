"""Governed, evidence-based self-hosted completion supervision."""
from .completion_model import CompletionGap, CompletionScore, CompletionState
from .project_probe import ProjectProbe
from .supervisor import SelfHostedSupervisor

__all__ = ["CompletionGap", "CompletionScore", "CompletionState", "ProjectProbe", "SelfHostedSupervisor"]
