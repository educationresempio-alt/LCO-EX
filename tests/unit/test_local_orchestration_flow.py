from lco.orchestration.local_flow import (
    AcceptanceGate,
    CollaborationLoop,
    ContextBudget,
    LocalContextBuilder,
    LocalVerifier,
    FlowStatus,
    CollaborationSessionStore,
    SessionSnapshot,
    StopController,
)


def test_context_budget_and_local_verification() -> None:
    packet = LocalContextBuilder(ContextBudget(max_chars=50, max_records=2)).build("goal", ["evidence one", "evidence two", "ignored"])
    assert packet.chars <= 50
    assert LocalVerifier().verify(packet, "result")
    assert AcceptanceGate().evaluate(True).status is FlowStatus.PASSED


def test_bounded_loop_stops_on_success() -> None:
    packet = LocalContextBuilder().build("goal", ["evidence"])
    result = CollaborationLoop().run(packet, lambda _: "ok", LocalVerifier())
    assert result.status is FlowStatus.PASSED
    assert result.cycles == 1
    assert result.audit == ("cycle:1", "verified:local")


def test_bounded_loop_does_not_claim_provider_delegation() -> None:
    packet = LocalContextBuilder().build("goal", [])
    result = CollaborationLoop().run(packet, lambda _: "", LocalVerifier())
    assert result.status is FlowStatus.FAILED
    assert result.cycles == 2


def test_session_reopen_and_human_stop(tmp_path) -> None:
    store = CollaborationSessionStore(tmp_path / "session.json")
    store.save(SessionSnapshot("s1", FlowStatus.PREPARED, 1, 10, ("prepared",)))
    assert store.load().session_id == "s1"
    stop = StopController()
    stop.stop()
    packet = LocalContextBuilder().build("goal", [])
    result = CollaborationLoop().run(packet, lambda _: "ok", LocalVerifier(), stop)
    assert result.status is FlowStatus.BLOCKED
