"""Run the fast offline suite with an isolated store and no project dotenv."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def block_network(event, args):
    if event in {"socket.connect", "socket.sendto", "socket.getaddrinfo"}:
        # Windows asyncio creates a TCP loopback pair for its event loop.
        host = args[0] if event == "socket.getaddrinfo" else args[1][0]
        if host not in ("127.0.0.1", "::1", "localhost"):
            raise RuntimeError("External network disabled for offline tests")


def main():
    os.chdir(Path(__file__).resolve().parents[1])
    for name in list(os.environ):
        if name.upper().startswith(("SCIWEAVER_", "LLM_", "DEEPSEEK_", "OPENAI_", "PUBMED_", "OPENALEX_")):
            os.environ.pop(name)
    with tempfile.TemporaryDirectory(prefix="sciweaver-ci-") as tmp:
        os.environ.update(
            PYTHON_DOTENV_DISABLED="1",
            SCIWEAVER_DATA_DIR=tmp,
            SCIWEAVER_DB_PATH=str(Path(tmp) / "test.db"),
            STREAMLIT_BROWSER_GATHER_USAGE_STATS="false",
        )
        # Let Windows close all SQLite handles before removing the directory.
        return subprocess.call([sys.executable, "-c", (
            "from scripts.test_offline import run_suite; raise SystemExit(run_suite())"
        )])


def run_suite():
    sys.addaudithook(block_network)
    import pytest

    return pytest.main(["-m", "not network and not slow", "-ra"])


if __name__ == "__main__":
    sys.exit(main())
