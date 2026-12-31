from __future__ import annotations

import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from lco.benchmarks.real_world import BenchmarkSpec, ReadonlyResearchAgent


def test_readonly_benchmark_fetches_sources_deduplicates_and_artifacts(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("<html><title>Public listing</title><body>Product A price 10 EUR</body></html>", encoding="utf-8")
    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *_args: object) -> None:
            return None

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    old = Path.cwd()
    try:
        import os

        os.chdir(tmp_path)
        server_thread.start()
        url = f"http://127.0.0.1:{server.server_port}/index.html"
        output = tmp_path / "output"
        result = ReadonlyResearchAgent(output).run(BenchmarkSpec("price", "Price", "compare", "PRICE_REPORT", ("title", "source_url")), query="Product A", sources=(url, url, "https://invalid.invalid/blocked"))
        assert result.status == "PASS"
        assert result.sources_attempted == 2
        assert result.sources_succeeded == 1
        assert result.sources_blocked == 1
        assert Path(result.artifacts["json"]).is_file()
        assert result.verification["read_only"] is True
        assert result.items[0]["source_url"] == url
    finally:
        os.chdir(old)
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=2)
