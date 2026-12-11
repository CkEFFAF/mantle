"""CPU embedding inference in a separate process reached only by a local socket."""

import argparse
import asyncio
import os
import socket
import stat
from importlib import import_module
from pathlib import Path
from threading import Lock
from typing import Any, Protocol, cast

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from .embedding import BGE, DIMENSIONS, QWEN, EmbedRequest, EmbedResult, ModelName

_QUERY_INSTRUCTION = (
    "Instruct: Given a search query, retrieve relevant passages that answer the query\nQuery: "
)
_OUTPUTS = ("sentence_embedding", "dense_vecs", "embeddings", "last_hidden_state")


class OnnxEmbedder:
    """Run a Qwen3 or BGE-M3 dense embedding export on CPU."""

    def __init__(
        self, model: ModelName, weights: Path, tokenizer_path: Path, max_tokens: int
    ) -> None:
        self.model = model
        self._np = import_module("numpy")
        runtime = import_module("onnxruntime")
        tokenizer = import_module("tokenizers")
        self._session = runtime.InferenceSession(str(weights), providers=["CPUExecutionProvider"])
        self._tokenizer = tokenizer.Tokenizer.from_file(str(tokenizer_path))
        pad = "<|endoftext|>" if model == QWEN else "<pad>"
        pad_id = self._tokenizer.token_to_id(pad)
        if pad_id is None:
            raise ValueError("The tokenizer has no padding token for the configured model")
        self._tokenizer.enable_padding(pad_id=pad_id, pad_token=pad)
        self._tokenizer.enable_truncation(max_length=max_tokens)
        self._inputs = {item.name: item.type for item in self._session.get_inputs()}
        if not {"input_ids", "attention_mask"} <= self._inputs.keys() or not (
            self._inputs.keys() <= {"input_ids", "attention_mask", "token_type_ids", "position_ids"}
        ):
            raise ValueError("Unexpected ONNX model inputs")
        names = {item.name for item in self._session.get_outputs()}
        self._output = next((name for name in _OUTPUTS if name in names), None)
        if self._output is None:
            raise ValueError("The ONNX model has no supported embedding output")
        self._lock = Lock()

    def embed(self, request: EmbedRequest) -> EmbedResult:
        texts = request.texts
        if self.model == QWEN and request.purpose == "query":
            texts = [_QUERY_INSTRUCTION + text for text in texts]
        # Hold the lock in the worker thread so cancelling a request cannot overlap inference.
        with self._lock:
            encoded = self._tokenizer.encode_batch(texts)
            np = self._np
            mask = np.asarray([row.attention_mask for row in encoded], dtype=np.int64)
            values = {
                "input_ids": [row.ids for row in encoded],
                "attention_mask": mask,
                "token_type_ids": [row.type_ids for row in encoded],
                "position_ids": np.maximum(mask.cumsum(axis=1) - 1, 0),
            }
            inputs = {
                name: np.asarray(
                    values[name], dtype=np.int32 if kind == "tensor(int32)" else np.int64
                )
                for name, kind in self._inputs.items()
            }
            (output,) = self._session.run([self._output], inputs)
        vector = self._pool(output, mask)
        return EmbedResult(
            model=self.model,
            vectors=cast(list[tuple[float, ...]], vector.tolist()),
            input_tokens=int(mask.sum()),
        )

    def _pool(self, output: Any, mask: Any) -> Any:
        np = self._np
        batch, width = mask.shape
        if output.shape == (batch, width, DIMENSIONS):
            positions = mask.argmax(axis=1)
            if self.model == QWEN:
                positions = width - 1 - mask[:, ::-1].argmax(axis=1)
            output = output[np.arange(batch), positions]
        if output.shape != (batch, DIMENSIONS):
            raise ValueError("Unexpected dense embedding dimensions")
        vector = output.astype(np.float32)
        norms = np.linalg.norm(vector, axis=1, keepdims=True)
        if not np.isfinite(vector).all() or not np.isfinite(norms).all() or not (norms > 0).all():
            raise ValueError("The embedding model returned an invalid vector")
        return vector / norms


class Encoder(Protocol):
    def embed(self, request: EmbedRequest) -> EmbedResult: ...


def create_worker(encoder: Encoder) -> FastAPI:
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)

    @app.exception_handler(RequestValidationError)
    async def invalid(_request: Request, _error: RequestValidationError) -> JSONResponse:
        return JSONResponse({"error": "Invalid embedding request"}, status_code=422)

    @app.post("/embed")
    async def embed(request: EmbedRequest) -> EmbedResult:
        if any(not text.strip() for text in request.texts):
            raise HTTPException(status_code=422, detail="Embedding text is empty")
        try:
            return await asyncio.to_thread(encoder.embed, request)
        except Exception:
            # Inference exceptions can include input internals. Keep them out of the reply.
            raise HTTPException(status_code=503, detail="Local embedding failed") from None

    return app


def _remove_stale_socket(path: Path, family: socket.AddressFamily) -> None:
    try:
        current = path.lstat()
    except FileNotFoundError:
        return
    if not stat.S_ISSOCK(current.st_mode) or current.st_uid != getattr(os, "getuid")():
        raise ValueError("The socket path names a file that this worker cannot replace")
    with socket.socket(family, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.25)
        try:
            probe.connect(str(path))
        except ConnectionRefusedError:
            if path.lstat().st_ino == current.st_ino:
                path.unlink()
            return
    raise ValueError("An embedding process is already listening on this socket")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=(QWEN, BGE), default=QWEN)
    parser.add_argument("--weights", type=Path, required=True)
    parser.add_argument("--tokenizer", type=Path)
    parser.add_argument("--socket", type=Path, required=True)
    parser.add_argument("--max-tokens", type=int, default=4096, metavar="64..8192")
    options = parser.parse_args()
    address_family = getattr(socket, "AF_UNIX", None)
    if os.name != "posix" or address_family is None:
        parser.error("mantle-embed requires a POSIX Unix socket")
    if not 64 <= options.max_tokens <= 8192:
        parser.error("Token limit must be between 64 and 8192")
    if not options.socket.is_absolute():
        parser.error("The socket path must be absolute")
    try:
        encoder = OnnxEmbedder(
            options.model,
            options.weights,
            options.tokenizer or options.weights.parent / "tokenizer.json",
            options.max_tokens,
        )
    except ImportError:
        parser.error("Install Mantle with the embed extra for CPU inference")
    path: Path = options.socket
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.parent.stat().st_mode & 0o022:
        parser.error("The socket directory must not be writable by other users")
    _remove_stale_socket(path, address_family)
    with socket.socket(address_family, socket.SOCK_STREAM) as listener:
        previous = os.umask(0o077)
        try:
            listener.bind(str(path))
        finally:
            os.umask(previous)
        try:
            listener.listen(32)
            config = uvicorn.Config(
                create_worker(encoder), access_log=False, proxy_headers=False, limit_concurrency=8
            )
            uvicorn.Server(config).run(sockets=[listener])
        finally:
            path.unlink(missing_ok=True)
