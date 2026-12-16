"""Start the mock APIs (:8001) and the agent service (:8000) together. Ctrl+C stops both."""

from __future__ import annotations

import subprocess
import sys
import time

COMMANDS = [
    [sys.executable, "-m", "uvicorn", "mock_apis.main:app", "--port", "8001"],
    [sys.executable, "-m", "uvicorn", "agent.main:app", "--port", "8000"],
]


def main() -> None:
    procs = [subprocess.Popen(cmd) for cmd in COMMANDS]
    print("Mock APIs: http://localhost:8001/docs | Agent UI: http://localhost:8000")
    try:
        while all(p.poll() is None for p in procs):
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        for p in procs:
            p.terminate()
        for p in procs:
            p.wait(timeout=10)


if __name__ == "__main__":
    main()
