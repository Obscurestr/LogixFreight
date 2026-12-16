"""Torch-free sentence encoder: all-MiniLM-L6-v2 exported to ONNX, run with onnxruntime.

Reproduces sentence-transformers' pipeline for this model (WordPiece tokenizer, 256-token truncation,
attention-masked mean pooling, L2 normalisation), so its vectors match the local Chroma index. Used by
the serverless deployment, where PyTorch does not fit in the function bundle.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import onnxruntime as ort  # type: ignore[import-untyped]
from tokenizers import Tokenizer

MODEL_REPO = "sentence-transformers/all-MiniLM-L6-v2"
# Files fetched from the Hugging Face repo by `download_model` (path in repo -> local file name).
MODEL_FILES = {"onnx/model.onnx": "model.onnx", "tokenizer.json": "tokenizer.json"}
MAX_SEQ_LENGTH = 256  # sentence-transformers' max_seq_length for all-MiniLM-L6-v2


class OnnxSentenceEncoder:
    def __init__(self, model_dir: Path) -> None:
        missing = [name for name in MODEL_FILES.values() if not (model_dir / name).exists()]
        if missing:
            raise FileNotFoundError(f"ONNX encoder files {missing} missing in {model_dir}")
        self.tokenizer = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=MAX_SEQ_LENGTH)
        self.tokenizer.enable_padding(pad_id=0, pad_token="[PAD]")
        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        self.session = ort.InferenceSession(
            str(model_dir / "model.onnx"), sess_options=options, providers=["CPUExecutionProvider"]
        )
        self._input_names = {i.name for i in self.session.get_inputs()}

    def encode(self, texts: list[str], batch_size: int = 32) -> np.ndarray[Any, np.dtype[np.float32]]:
        """Return one L2-normalised float32 vector per text."""
        out: list[np.ndarray[Any, np.dtype[np.float32]]] = []
        for start in range(0, len(texts), batch_size):
            encodings = self.tokenizer.encode_batch(texts[start : start + batch_size])
            ids = np.array([e.ids for e in encodings], dtype=np.int64)
            mask = np.array([e.attention_mask for e in encodings], dtype=np.int64)
            feeds = {"input_ids": ids, "attention_mask": mask}
            if "token_type_ids" in self._input_names:
                feeds["token_type_ids"] = np.zeros_like(ids)
            hidden = self.session.run(None, feeds)[0]  # (batch, seq, dim)
            weights = mask[..., None].astype(np.float32)
            pooled = (hidden * weights).sum(axis=1) / np.clip(weights.sum(axis=1), 1e-9, None)
            norms = np.linalg.norm(pooled, axis=1, keepdims=True)
            out.append((pooled / np.clip(norms, 1e-12, None)).astype(np.float32))
        if not out:
            return np.zeros((0, 0), dtype=np.float32)
        return np.concatenate(out)


def download_model(model_dir: Path, revision: str = "main") -> Path:
    """Fetch the ONNX export and tokenizer from Hugging Face (public, no token) unless present."""
    import httpx

    model_dir.mkdir(parents=True, exist_ok=True)
    for remote, local in MODEL_FILES.items():
        target = model_dir / local
        if target.exists() and target.stat().st_size > 0:
            continue
        url = f"https://huggingface.co/{MODEL_REPO}/resolve/{revision}/{remote}"
        tmp = target.with_suffix(target.suffix + ".part")
        with httpx.stream("GET", url, follow_redirects=True, timeout=120) as resp:
            resp.raise_for_status()
            with tmp.open("wb") as fh:
                for chunk in resp.iter_bytes():
                    fh.write(chunk)
        tmp.replace(target)
    return model_dir
