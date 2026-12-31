from lco.gui.shell import ApplicationShell
from lco.gui.onboarding import OnboardingDialog
from lco.gui.usability import UsabilityRecorder
from lco.gui.view_models import AssistantDefinition, WorkMode, WorkPlan


def test_primary_navigation_exposes_assistants_and_automations_separately() -> None:
    assert ApplicationShell.SECTIONS == (
        "Mission Control",
        "Nuovo lavoro",
        "I miei lavori",
        "Assistenti",
        "Automazioni",
        "Impostazioni",
    )


def test_onboarding_has_five_optional_steps() -> None:
    assert [title for title, _ in OnboardingDialog.STEPS] == [
        "Benvenuto",
        "Controlla il modello locale",
        "Controlla Codex",
        "Scegli la modalità",
        "Esegui una prova sicura",
    ]


def test_orchestrated_plan_requires_consent_but_local_plan_does_not() -> None:
    orchestrated = WorkPlan(
        "documenta", WorkMode.ORCHESTRATED, "prepara", "Codex modifica", "testo"
    )
    local = WorkPlan("riassumi", WorkMode.LOCAL_ONLY, "riassume", "", "")
    assert orchestrated.needs_consent is True
    assert local.needs_consent is False


def test_assistant_definition_is_bounded() -> None:
    assistant = AssistantDefinition(
        "Documenti",
        "Prepara documenti",
        ("workspace",),
        WorkMode.LOCAL_ONLY,
        3,
        "filesystem",
        "limite",
    )
    assert assistant.max_steps == 3
    assert assistant.mode is WorkMode.LOCAL_ONLY


def test_usability_recorder_is_disabled_by_default(tmp_path) -> None:
    recorder = UsabilityRecorder(tmp_path)
    recorder.record("Home", "screen_viewed")
    assert not list(tmp_path.iterdir())


def test_usability_recorder_exports_sanitized_json_and_csv(tmp_path) -> None:
    recorder = UsabilityRecorder(tmp_path / "events", enabled=True)
    recorder.record("Home", "screen_viewed")
    recorder.record("Nuovo lavoro", "cancel", cancelled=True)
    json_path, csv_path = recorder.export(tmp_path / "export" / "usability")
    assert json_path.exists() and csv_path.exists()
    assert "prompt" not in json_path.read_text(encoding="utf-8").lower()
    assert len(csv_path.read_text(encoding="utf-8").splitlines()) == 3
    recorder.clear()
    assert not recorder.path.exists()
