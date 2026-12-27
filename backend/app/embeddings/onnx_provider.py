"""Pure-Python WordPiece tokenizer and local ONNX Runtime transformer embedding provider."""

from __future__ import annotations

import logging
import threading
import unicodedata
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from app.embeddings.model_manager import l2_normalize_matrix

logger = logging.getLogger(__name__)


class WordPieceTokenizer:
    """Standard BERT/BGE/MiniLM compatible WordPiece tokenizer with zero native dependencies."""

    def __init__(
        self,
        vocab: dict[str, int],
        *,
        do_lower_case: bool = True,
        max_length: int = 256,
        unk_token: str = "[UNK]",  # noqa: S107
        cls_token: str = "[CLS]",  # noqa: S107
        sep_token: str = "[SEP]",  # noqa: S107
        pad_token: str = "[PAD]",  # noqa: S107
    ) -> None:
        self.vocab = vocab
        self.do_lower_case = do_lower_case
        self.max_length = max_length
        self.unk_token = unk_token
        self.cls_id = vocab.get(cls_token, 101)
        self.sep_id = vocab.get(sep_token, 102)
        self.pad_id = vocab.get(pad_token, 0)
        self.unk_id = vocab.get(unk_token, 100)

    @classmethod
    def from_vocab_file(cls, vocab_path: Path, **kwargs: object) -> WordPieceTokenizer:
        vocab: dict[str, int] = {}
        with vocab_path.open("r", encoding="utf-8") as fh:
            for idx, line in enumerate(fh):
                token = line.rstrip("\r\n")
                if token:
                    vocab[token] = idx
        return cls(vocab, **kwargs)  # type: ignore[arg-type]

    @staticmethod
    def _is_punctuation(ch: str) -> bool:
        cp = ord(ch)
        if (33 <= cp <= 47) or (58 <= cp <= 64) or (91 <= cp <= 96) or (123 <= cp <= 126):
            return True
        return unicodedata.category(ch).startswith("P")

    @staticmethod
    def _is_cjk_char(ch: str) -> bool:
        cp = ord(ch)
        return (
            (0x3040 <= cp <= 0x30FF)
            or (0x3400 <= cp <= 0x4DBF)
            or (0x4E00 <= cp <= 0x9FFF)
            or (0xAC00 <= cp <= 0xD7AF)
            or (0xF900 <= cp <= 0xFAFF)
        )

    def _basic_tokenize(self, text: str) -> list[str]:
        normalized = unicodedata.normalize("NFKC", text)
        if self.do_lower_case:
            out_chars: list[str] = []
            for ch in normalized.lower():
                cp = ord(ch)
                # Preserve Indic, Arabic, and Hebrew combining marks; fold Latin accents only.
                if (0x0590 <= cp <= 0x06FF) or (0x0900 <= cp <= 0x0D7F):
                    out_chars.append(ch)
                else:
                    out_chars.extend(
                        c
                        for c in unicodedata.normalize("NFD", ch)
                        if unicodedata.category(c) != "Mn"
                    )
            normalized = "".join(out_chars)
        tokens: list[str] = []
        current: list[str] = []
        for ch in normalized:
            if ch.isspace() or unicodedata.category(ch) == "Cc":
                if current:
                    tokens.append("".join(current))
                    current.clear()
            elif self._is_punctuation(ch) or self._is_cjk_char(ch):
                if current:
                    tokens.append("".join(current))
                    current.clear()
                tokens.append(ch)
            else:
                current.append(ch)
        if current:
            tokens.append("".join(current))
        return tokens

    def _wordpiece_split(self, word: str) -> list[int]:
        if len(word) > 100:
            return [self.unk_id]
        sub_ids: list[int] = []
        start = 0
        while start < len(word):
            end = len(word)
            matched_id: int | None = None
            while start < end:
                substr = word[start:end]
                if start > 0:
                    substr = f"##{substr}"
                if substr in self.vocab:
                    matched_id = self.vocab[substr]
                    break
                end -= 1
            if matched_id is None:
                return [self.unk_id]
            sub_ids.append(matched_id)
            start = end
        return sub_ids

    def encode_batch(self, texts: list[str]) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
        """Encode batch of texts into padded (input_ids, attention_mask) int64 arrays."""
        encoded: list[list[int]] = []
        max_content = max(1, self.max_length - 2)
        for text in texts:
            piece_ids: list[int] = []
            for word in self._basic_tokenize(text):
                piece_ids.extend(self._wordpiece_split(word))
                if len(piece_ids) >= max_content:
                    break
            seq = [self.cls_id, *piece_ids[:max_content], self.sep_id]
            encoded.append(seq)

        batch_max = max((len(s) for s in encoded), default=2)
        input_ids = np.full((len(encoded), batch_max), self.pad_id, dtype=np.int64)
        attention_mask = np.zeros((len(encoded), batch_max), dtype=np.int64)
        for idx, seq in enumerate(encoded):
            input_ids[idx, : len(seq)] = np.asarray(seq, dtype=np.int64)
            attention_mask[idx, : len(seq)] = 1
        return input_ids, attention_mask

    def encode_pair(
        self,
        query: str,
        passage: str,
        *,
        max_length: int | None = None,
    ) -> tuple[NDArray[np.int64], NDArray[np.int64], NDArray[np.int64]]:
        """Encode a (query, passage) pair as [CLS] query [SEP] passage [SEP] with segment IDs."""
        limit = max(8, max_length if max_length is not None else self.max_length)
        budget = limit - 3
        q_ids: list[int] = []
        for word in self._basic_tokenize(query):
            q_ids.extend(self._wordpiece_split(word))
            if len(q_ids) >= max(1, budget // 2):
                break
        q_ids = q_ids[: max(1, budget // 2)]
        p_budget = max(1, budget - len(q_ids))
        p_ids: list[int] = []
        for word in self._basic_tokenize(passage):
            p_ids.extend(self._wordpiece_split(word))
            if len(p_ids) >= p_budget:
                break
        p_ids = p_ids[:p_budget]

        seq = [self.cls_id, *q_ids, self.sep_id, *p_ids, self.sep_id]
        seg = [0] * (len(q_ids) + 2) + [1] * (len(p_ids) + 1)
        input_ids = np.asarray([seq], dtype=np.int64)
        attention_mask = np.ones((1, len(seq)), dtype=np.int64)
        token_type_ids = np.asarray([seg], dtype=np.int64)
        return input_ids, attention_mask, token_type_ids


class ONNXTransformerEmbeddingProvider:
    """Runs local ONNX transformer models (e.g. BGE/MiniLM) directly via onnxruntime."""

    def __init__(
        self,
        *,
        model_name: str,
        model_version: str,
        model_dir: Path,
        pooling: str = "mean",
        max_length: int = 256,
    ) -> None:
        self.model_name = model_name
        self.model_version = model_version
        self.model_dir = model_dir
        self.pooling = pooling
        self.max_length = max_length
        self.dimensions = 0
        self._session: object | None = None
        self._tokenizer: WordPieceTokenizer | None = None
        self._load_error: str | None = None
        self._lock = threading.Lock()

    def _run_inference(self, texts: list[str]) -> NDArray[np.float32]:
        assert self._session is not None and self._tokenizer is not None
        input_ids, attention_mask = self._tokenizer.encode_batch(texts)
        session = self._session
        input_names = {inp.name for inp in session.get_inputs()}  # type: ignore[attr-defined]
        feeds: dict[str, NDArray[np.int64]] = {}
        if "input_ids" in input_names:
            feeds["input_ids"] = input_ids
        if "attention_mask" in input_names:
            feeds["attention_mask"] = attention_mask
        if "token_type_ids" in input_names:
            feeds["token_type_ids"] = np.zeros_like(input_ids, dtype=np.int64)

        outputs = session.run(None, feeds)  # type: ignore[attr-defined]
        hidden = np.asarray(outputs[0], dtype=np.float32)

        if hidden.ndim == 2:
            pooled = hidden
        elif self.pooling == "cls":
            pooled = hidden[:, 0, :]
        else:
            mask = attention_mask[:, :, None].astype(np.float32)
            summed = np.sum(hidden * mask, axis=1)
            counts = np.maximum(np.sum(mask, axis=1), np.float32(1e-9))
            pooled = summed / counts

        return l2_normalize_matrix(pooled)

    def _ensure_loaded(self) -> bool:
        with self._lock:
            if self._session is not None and self._tokenizer is not None and self.dimensions > 0:
                return True
            if self._load_error is not None:
                return False

            model_file = self.model_dir / "model.onnx"
            vocab_file = self.model_dir / "vocab.txt"
            if not model_file.is_file() or not vocab_file.is_file():
                self._load_error = (
                    f"Local ONNX artifacts missing in '{self.model_dir}' "
                    "(expected model.onnx and vocab.txt)."
                )
                return False

            try:
                import onnxruntime

                ort_mod: Any = onnxruntime
                tokenizer = WordPieceTokenizer.from_vocab_file(
                    vocab_file, max_length=self.max_length
                )
                session = ort_mod.InferenceSession(
                    str(model_file),
                    providers=["CPUExecutionProvider"],
                )
                out_shape = session.get_outputs()[0].shape
                dims = int(out_shape[-1]) if (out_shape and isinstance(out_shape[-1], int)) else 0
                self._tokenizer = tokenizer
                self._session = session
                self.dimensions = dims

                if self.dimensions <= 0:
                    probe = self._run_inference(["dimension probe"])
                    self.dimensions = int(probe.shape[1])
                if self.dimensions <= 0:
                    raise ValueError("Model output embedding dimension must be > 0")
                return True
            except Exception as exc:
                self._session = None
                self._tokenizer = None
                self.dimensions = 0
                self._load_error = f"ONNX Runtime initialization failed: {exc}"
                logger.warning("ONNX local provider unavailable: %s", exc)
                return False

    @property
    def load_error(self) -> str | None:
        return self._load_error

    def is_available(self) -> bool:
        return self._ensure_loaded()

    def embed_texts(self, texts: list[str]) -> NDArray[np.float32]:
        if not self._ensure_loaded() or self._session is None or self._tokenizer is None:
            raise RuntimeError(self._load_error or "ONNX provider unavailable")
        if not texts:
            return np.zeros((0, self.dimensions), dtype=np.float32)
        return self._run_inference(texts)
