import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

import httpx


def test_real_uvicorn_startup(seeded):
    """Exercise the required import/startup command in a separate process and real HTTP."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = {**os.environ, "MONGO_URI": os.getenv("TEST_MONGO_URI", "mongodb://localhost:27017"),
           "MONGO_DB": seeded.name}
    with tempfile.TemporaryFile() as logs:
        started = time.monotonic()
        process = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port),
                                    "--host", "127.0.0.1"], env=env,
                                   cwd=Path(__file__).resolve().parents[1], stdout=logs, stderr=logs,
                                   creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        try:
            with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=1, trust_env=False) as client:
                while time.monotonic() - started < 20:
                    assert process.poll() is None, "Uvicorn exited before readiness"
                    try:
                        response = client.get("/health")
                        if response.status_code == 200:
                            break
                    except httpx.TransportError:
                        pass
                    time.sleep(.1)
                else:
                    raise AssertionError("Uvicorn not ready within 20 seconds")
                assert response.json() == {"status": "ok"}
                assert client.get("/employees").json()["total"] == 6
                assert client.get("/attendance").json()["total"] == 9
                assert client.get("/openapi.json").status_code == 200
                print(f"\nUvicorn ready in {time.monotonic() - started:.2f}s")
        finally:
            process.terminate()
            process.wait(timeout=10)
