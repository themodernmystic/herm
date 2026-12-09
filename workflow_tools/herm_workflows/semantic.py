"""Local MiniLM sentence embeddings. Downloading is a separate, explicit command."""

import hashlib
import os
import tempfile
import urllib.request
from functools import lru_cache
from pathlib import Path

REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
BASE = (
    f"https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/resolve/{REVISION}/"
)
FILES = {
    "model.onnx": (
        "onnx/model.onnx",
        "6fd5d72fe4589f189f8ebc006442dbb529bb7ce38f8082112682524616046452",
    ),
    "tokenizer.json": (
        "tokenizer.json",
        "be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037",
    ),
}


def location():
    base = os.environ.get("HERM_MODEL_CACHE") or os.path.join(
        os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache", "herm-workflows"
    )
    return Path(base) / REVISION


def valid(path, expected):
    if not path.is_file():
        return False
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest() == expected


def fetch_model():
    folder = location()
    folder.mkdir(exist_ok=True, parents=True)
    for filename, (remote, expected) in FILES.items():
        final = folder / filename
        if valid(final, expected):
            continue
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as stream:
            temp = Path(stream.name)
        try:
            with (
                urllib.request.urlopen(BASE + remote, timeout=75) as response,
                temp.open("wb") as out,
            ):
                for chunk in iter(lambda: response.read(1024 * 1024), b""):
                    out.write(chunk)
            if not valid(temp, expected):
                raise ValueError(f"Model file failed integrity check: {filename}")
            temp.replace(final)
        finally:
            temp.unlink(missing_ok=True)
    return {
        "model": "sentence-transformers/all-MiniLM-L6-v2",
        "revision": REVISION,
        "cache": str(folder),
    }


@lru_cache(maxsize=1)
def runtime():
    try:
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer
    except ImportError as err:
        raise ValueError(
            "Semantic search needs the semantic dependencies and Python 3.12 or later."
        ) from err
    folder = location()
    if any(not valid(folder / name, sha) for name, (_, sha) in FILES.items()):
        raise ValueError("Run fetch-model to install the verified MiniLM files first.")
    tok = Tokenizer.from_file(str(folder / "tokenizer.json"))
    tok.enable_truncation(max_length=256)
    tok.enable_padding(pad_id=0, pad_token="[PAD]")
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    return (
        np,
        tok,
        ort.InferenceSession(
            str(folder / "model.onnx"), options, providers=["CPUExecutionProvider"]
        ),
    )


def rank(query, texts):
    np, tok, model = runtime()
    tokens = tok.encode_batch([query, *texts])
    inputs = {
        key: np.asarray([getattr(t, attr) for t in tokens], dtype=np.int64)
        for key, attr in (
            ("input_ids", "ids"),
            ("attention_mask", "attention_mask"),
            ("token_type_ids", "type_ids"),
        )
    }
    hidden = model.run(None, {i.name: inputs[i.name] for i in model.get_inputs()})[0]
    mask = inputs["attention_mask"][:, :, None]
    pooled = (hidden * mask).sum(axis=1) / np.maximum(mask.sum(axis=1), 1)
    vectors = pooled / np.maximum(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-9)
    return (vectors[1:] @ vectors[0]).tolist()
