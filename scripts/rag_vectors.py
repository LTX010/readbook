"""Local, evaluation-only semantic retrieval over the same passages as BM25."""

import sqlite3
from hashlib import sha256
from time import perf_counter

from backend.text import HEADING, search_passages


class BGE:
    """BGE-small-zh-v1.5 ONNX, with an optional local content-addressed cache."""

    def __init__(self, directory, cache=None):
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.np = np
        model, tokenizer = directory / "model.onnx", directory / "tokenizer.json"
        options = ort.SessionOptions()
        options.intra_op_num_threads = 6
        self.session = ort.InferenceSession(str(model), options, providers=["CPUExecutionProvider"])
        self.tokenizer = Tokenizer.from_file(str(tokenizer))
        self.tokenizer.enable_truncation(max_length=512)
        self.tokenizer.enable_padding()
        self.salt = sha256(b"bge-zh-cls-l2-v1")
        for path in (model, tokenizer):
            self.salt.update(sha256(path.read_bytes()).digest())
        self.db = sqlite3.connect(cache or ":memory:")
        self.db.execute("CREATE TABLE IF NOT EXISTS vectors (key BLOB PRIMARY KEY, value BLOB)")
        self.encoded = 0
        self.seconds = 0.0

    def close(self):
        self.db.close()

    def _key(self, text):
        digest = self.salt.copy()
        digest.update(text.encode("utf8"))
        return digest.digest()

    def _batch(self, passages):
        tokens = self.tokenizer.encode_batch(passages)
        inputs = {
            key: self.np.array([getattr(t, field) for t in tokens], dtype="int64")
            for key, field in (
                ("input_ids", "ids"),
                ("attention_mask", "attention_mask"),
                ("token_type_ids", "type_ids"),
            )
        }
        hidden = self.session.run(["last_hidden_state"], inputs)[0][:, 0]
        norms = self.np.linalg.norm(hidden, axis=1, keepdims=True)
        if not self.np.isfinite(norms).all() or (norms == 0).any():
            raise ValueError("Invalid embedding")
        return hidden / norms

    def encode(self, passages):
        start = perf_counter()
        keys = [self._key(p) for p in passages]
        missing, found = {}, {}
        for key, passage in zip(keys, passages):
            row = self.db.execute("SELECT value FROM vectors WHERE key = ?", (key,)).fetchone()
            if row:
                found[key] = self.np.frombuffer(row[0], dtype="float32")
            else:
                missing[key] = passage
        ordered = sorted(missing, key=lambda k: len(missing[k]))
        for i in range(0, len(ordered), 32):
            batch = ordered[i : i + 32]
            vectors = self._batch([missing[k] for k in batch])
            with self.db:
                self.db.executemany(
                    "INSERT INTO vectors VALUES (?, ?)",
                    [(k, v.tobytes()) for k, v in zip(batch, vectors, strict=True)],
                )
            found.update(zip(batch, vectors, strict=True))
        self.encoded += len(missing)
        self.seconds += perf_counter() - start
        return self.np.stack([found[k] for k in keys])


class VisibleVectors:
    """Only offsets from this snapshot can participate, including on a rewind."""

    def __init__(self, encoder):
        self.encoder = encoder
        self.index = self.matrix = None
        self.stable = self.cursor = 0

    def update(self, prefix):
        index = prefix._bm25
        index.update(prefix.text, search_passages, heading=HEADING)
        if self.index is index and self.cursor == len(prefix.text):
            return
        # A growing prefix may change the last, unsealed line. A rewind or a
        # different TextIndex invalidates the entire list of addressable rows.
        start = self.stable if self.index is index and self.cursor < len(prefix.text) else 0
        size = len(index.starts)
        if size > start:
            added = self.encoder.encode(
                [prefix.text[a:b] for a, b in zip(index.starts[start:], index.ends[start:])]
            )
            if self.matrix is None or len(self.matrix) < size:
                matrix = self.encoder.np.empty((max(2 * start, size), added.shape[1]), "float32")
                if start:
                    matrix[:start] = self.matrix[:start]
                self.matrix = matrix
            self.matrix[start:size] = added
        self.index, self.stable, self.cursor = index, index.stable_docs, len(prefix.text)

    def rank(self, prefix, term, question, limit):
        self.update(prefix)
        n = len(self.index.starts)
        if not n or not limit:
            return []
        query = f"{term}，{question}" if term and term not in question else question
        vector = self.encoder.encode(["为这个句子生成表示以用于检索相关文章：" + query])[0]
        scores = self.matrix[:n] @ vector
        order = self.encoder.np.argsort(-scores, kind="stable")[:limit]
        return [(self.index.starts[i], self.index.ends[i]) for i in order]
