# LCO Architecture

The 9.9 closure gate is a side-effect-free boundary over the Memory Engine
contracts. It validates a baseline, registry and handoff, then emits a typed
summary/report. It does not execute Learning Engine or Chapter 10 behavior.
- Chapter 10 transitions are governed by typed evaluation, human approval, append-only audit and explicit compensation rollback; no model output is executed directly.

## OC-01 Runtime

`lco.runtime` is the problem-driven control plane. It orders typed problems,
validates dependencies, emits bounded proposals and persists checkpoints. It
does not execute arbitrary code or cloud providers; governed controllers and
explicit consent remain required.

## 0.1.0a7 orchestration economy

Provider capability discovery, least-cost routing, bounded local collaboration,
payload preview/consent and economy measurements are separate deterministic
services. Ollama is optional and configured outside the repository; Codex real
execution is isolated behind an adapter and currently blocked by the host
environment. The simulated adapter is the certified acceptance path.
## 0.1.0a8 desktop composition

The desktop composes Assistant, Transition, Runtime, Economy, Provider, Routing, Collaboration, Governance and Validation views through a visible notebook. The views reuse existing local contracts and do not execute providers automatically.

## 0.1.0a9 provider collaboration baseline

The release certifies bounded, consent-governed collaboration with the configured
local Qwen/Ollama provider and the official Codex CLI. Provider calls remain
explicitly audited, timeout-bounded and non-destructive; no credentials are read
or stored by LCO. The simulated adapter remains available as a deterministic
fallback.

## 0.1.0a10 final Alpha hardening

Release readiness is evidence-based: quality debt, economy truthfulness, privacy
boundaries, reproducible artifacts and user acceptance limitations are recorded
separately. The product is Alpha and external-validation ready, not production or
enterprise ready.

## 0.1.0a11 simple desktop shell

The single desktop composition path now uses five user-oriented sections. Local
and combined work share the existing controller, persistence and governance
contracts; technical views remain available under advanced settings.
