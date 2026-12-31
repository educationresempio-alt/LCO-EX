# Third-Party Notices

Runtime dependency inventory is intentionally small: Python standard library
plus Pydantic 2.x (MIT), cryptography (Apache-2.0 OR BSD-3-Clause), pytest (MIT) and psutil (BSD-3-Clause). The installer fetches
these dependencies separately. Dial AI EX and NVIDIA utilities remain optional
external components. Ollama, model weights, llama-cpp-python and Qwen Code CLI are optional and are not included. See also [OpenClaw provenance](THIRD_PARTY_NOTICES_OPENCLAW.md). Provider clients are external user-installed software and are
not redistributed by LCO.
# Plugin Secure Runtime Phase 2

- `cryptography` is used for standard Ed25519 signature verification of
  `.lcopkg` archives. LCO stores only public keys in its trust store and does
  not embed, collect, or export private signing keys.
