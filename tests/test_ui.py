"""Exercise the actual compiled React components against a temporary, local API."""

import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

import pytest
import uvicorn

from backend.main import create_app

FRONTEND = Path(__file__).parents[1] / "frontend"


@pytest.mark.skipif(
    not (FRONTEND / "dist" / "index.html").exists()
    or not (FRONTEND / "node_modules" / "jsdom").exists()
    or not shutil.which("node"),
    reason="Build frontend and install jsdom first",
)
def test_reader_agent_flow(tmp_path, monkeypatch):
    monkeypatch.delenv("ENABLE_INFERENCE", raising=False)
    server = uvicorn.Server(
        uvicorn.Config(create_app(tmp_path, samples=True), log_level="error", access_log=False)
    )
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{sock.getsockname()[1]}"
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.05)
            assert server.started
            subprocess.run(["node", "test-dom.mjs", origin], cwd=FRONTEND, check=True, timeout=25)
        finally:
            server.should_exit = True
            thread.join(timeout=4)
