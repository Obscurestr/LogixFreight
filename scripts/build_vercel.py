"""Assemble a self-contained Vercel project in build/vercel (see README "Deploy to Vercel").

The deployment differs from the local / Docker setup only where a serverless function requires it:
- RAG uses a static index (precomputed embeddings) and the ONNX export of the same MiniLM model,
  because PyTorch does not fit in a Python function bundle.
- The mock APIs run inside the agent process (no second service).
- Conversations live in Upstash Redis when its REST credentials are set (in memory otherwise).
- Every endpoint except /health requires the APP_PASSWORD (HTTP Basic).

The folder keeps its `.vercel/` link between builds, so `vercel deploy` targets the same project.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from importlib.metadata import version
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent.config import Settings  # noqa: E402
from agent.rag.encoder import MODEL_FILES, download_model  # noqa: E402
from agent.rag.ingest import build_static_index  # noqa: E402

# Runtime dependencies of the deployed app, pinned to the versions tested locally.
RUNTIME_PACKAGES = [
    "fastapi",
    "pydantic",
    "pydantic-settings",
    "python-dotenv",
    "httpx",
    "anthropic",
    "structlog",
    "pyyaml",
    "tzdata",
    "rank-bm25",
    "numpy",
    "onnxruntime",
    "tokenizers",
]

ENTRYPOINT = '''"""Vercel entrypoint: the agent API configured for a serverless function."""

import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
for key, value in {
    "RAG_BACKEND": "static",
    "RAG_STATIC_DIR": str(HERE / "data" / "kb_index"),
    "ONNX_MODEL_DIR": str(HERE / "models" / "all-MiniLM-L6-v2-onnx"),
    "MOCK_API_INPROCESS": "true",
    "SEED_DIR": str(HERE / "data" / "seed"),
    "TRACES_DIR": "/tmp/logix-traces",
}.items():
    os.environ.setdefault(key, value)

from agent.main import app  # noqa: E402

__all__ = ["app"]
'''

VERCEL_JSON = """{
  "$schema": "https://openapi.vercel.sh/vercel.json",
  "functions": {
    "app.py": { "maxDuration": 300 }
  }
}
"""

IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", ".mypy_cache", ".ruff_cache")


def build(out: Path) -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    out.mkdir(parents=True, exist_ok=True)
    for child in out.iterdir():  # keep the Vercel project link
        if child.name in (".vercel", ".env.local", ".gitignore"):  # project link and CLI-managed files
            continue
        shutil.rmtree(child) if child.is_dir() else child.unlink()

    for package in ("agent", "mock_apis", "web"):
        shutil.copytree(ROOT / package, out / package, ignore=IGNORE)
    shutil.copytree(ROOT / "data" / "seed", out / "data" / "seed", ignore=shutil.ignore_patterns("*.md"))

    model_dir = download_model(ROOT / settings.onnx_model_dir)
    target_model = out / "models" / "all-MiniLM-L6-v2-onnx"
    target_model.mkdir(parents=True)
    for name in MODEL_FILES.values():
        shutil.copy2(model_dir / name, target_model / name)
    chunks = build_static_index(ROOT / settings.kb_dir, out / "data" / "kb_index", model_dir)

    (out / "app.py").write_text(ENTRYPOINT, encoding="utf-8")
    (out / "vercel.json").write_text(VERCEL_JSON, encoding="utf-8")
    (out / ".python-version").write_text("3.12\n", encoding="utf-8")
    # `vercel link` / `vercel env pull` write tokens to .env* files: never upload them.
    (out / ".vercelignore").write_text("__pycache__/\n*.pyc\n.env*\n", encoding="utf-8")
    pins = "\n".join(f"{name}=={version(name)}" for name in RUNTIME_PACKAGES)
    (out / "requirements.txt").write_text(pins + "\n", encoding="utf-8")

    size_mb = sum(p.stat().st_size for p in out.rglob("*") if p.is_file()) / 1e6
    print(f"Built {out} ({size_mb:.0f} MB of files, {len(chunks)} KB chunks in the static index)")


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--out", default=str(ROOT / "build" / "vercel"))
    build(Path(parser.parse_args().out))


if __name__ == "__main__":
    main()
