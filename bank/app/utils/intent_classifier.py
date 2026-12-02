"""通用语义意图识别工具。

调用方只需要传入“标签 -> 示例句”即可完成分类，工具本身不绑定长期记忆业务。
"""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import errno
import msvcrt
import shutil
import tempfile
import threading
from dataclasses import dataclass
from typing import Mapping, Sequence

import numpy as np
from fastembed import TextEmbedding


DEFAULT_MODEL_NAME = "BAAI/bge-small-zh-v1.5"
FASTEMBED_CACHE_DIR = Path(tempfile.gettempdir()) / "fastembed_cache"
MODEL_CACHE_DIR_NAME = "fast-bge-small-zh-v1.5"
MODEL_LOAD_LOCK_FILE = FASTEMBED_CACHE_DIR / "semantic_intent_model.lock"
LOCK_BYTE_COUNT = 1


@contextmanager
def _model_file_lock():
    """Windows 跨进程文件锁，避免多个进程同时下载或整理 fastembed 缓存。"""
    FASTEMBED_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    with MODEL_LOAD_LOCK_FILE.open("a+b") as lock_file:
        lock_file.seek(0)
        msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, LOCK_BYTE_COUNT)
        try:
            yield
        finally:
            lock_file.seek(0)
            msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, LOCK_BYTE_COUNT)


@dataclass(frozen=True)
class IntentMatch:
    """语义分类结果。"""

    label: str
    score: float


class SemanticIntentClassifier:
    """轻量 Embedding 意图分类器：文本向量和示例句向量做余弦相似度。"""

    _instances: dict[str, "SemanticIntentClassifier"] = {}
    _instances_lock = threading.Lock()

    def __init__(self, model_name: str = DEFAULT_MODEL_NAME, **kwargs):
        self.model_name = model_name
        self.kwargs = kwargs
        self._model: TextEmbedding | None = None
        self._load_failed = False
        self._load_lock = threading.Lock()

    @classmethod
    def get(
        cls,
        model_name: str = DEFAULT_MODEL_NAME,
        **kwargs,
    ) -> "SemanticIntentClassifier":
        """按模型配置复用实例，避免重复加载模型。"""
        key = f"{model_name}:{sorted(kwargs.items())}"
        with cls._instances_lock:
            if key not in cls._instances:
                cls._instances[key] = cls(model_name, **kwargs)
            return cls._instances[key]

    def classify(
        self,
        text: str,
        examples: Mapping[str, Sequence[str]],
        threshold: float = 0.55,
        default_label: str = "chat",
    ) -> IntentMatch:
        """返回最相似的标签；低于阈值或模型不可用时返回 default_label。"""
        query = (text or "").strip()
        sentences, labels = self._flatten_examples(examples)
        if not query or not sentences:
            return IntentMatch(default_label, 0.0)

        model = self._get_model()
        if model is None:
            return IntentMatch(default_label, 0.0)

        try:
            # fastembed.embed a single sentence returns a list with one ndarray
            query_vec = list(model.embed(query))[0]
            example_vecs = np.array(list(model.embed(sentences)))

            # l2 norm
            query_vec /= np.linalg.norm(query_vec)
            example_vecs = example_vecs / np.linalg.norm(example_vecs, axis=1, keepdims=True)

            scores = (query_vec @ example_vecs.T)
            best_index = int(np.argmax(scores))
            score = float(scores[best_index])
        except Exception as exc:
            print("语义意图识别失败：{}", exc)
            return IntentMatch(default_label, 0.0)

        label = labels[best_index] if score >= threshold else default_label
        return IntentMatch(label, score)

    def warmup(self) -> None:
        """提前触发懒加载；失败时沿用分类降级逻辑。"""
        self._get_model()

    @staticmethod
    def _flatten_examples(examples: Mapping[str, Sequence[str]]) -> tuple[list[str], list[str]]:
        """把 {label: [examples]} 展平成两个对齐列表。"""
        sentences: list[str] = []
        labels: list[str] = []
        for label, label_examples in examples.items():
            for sentence in label_examples:
                sentences.append(sentence)
                labels.append(label)
        return sentences, labels

    def _get_model(self) -> TextEmbedding | None:
        """懒加载模型；加载失败后不重复重试。"""
        if self._model is not None or self._load_failed:
            return self._model

        with self._load_lock:
            if self._model is not None or self._load_failed:
                return self._model
            try:
                with _model_file_lock():
                    if self._model is not None or self._load_failed:
                        return self._model
                    self._model = self._load_model()
            except Exception as exc:
                self._load_failed = True
                print("语义意图模型加载失败：{}", exc)
        return self._model

    def _load_model(self) -> TextEmbedding:
        """加载模型；遇到 Windows 缓存目录冲突时清理后重试一次。"""
        self._clear_stale_tmp_cache()
        try:
            model = TextEmbedding(self.model_name, **self.kwargs)
        except OSError as exc:
            if not self._is_existing_cache_conflict(exc):
                raise
            print("语义意图模型缓存目录冲突，清理 fastembed 缓存后重试：{}", exc)
            self._clear_model_cache()
            model = TextEmbedding(self.model_name, **self.kwargs)
        print("语义意图模型加载完成：{} ({})", self.model_name, self.kwargs)
        return model

    @staticmethod
    def _clear_stale_tmp_cache() -> None:
        """清理上次下载中断留下的 tmp 模型目录。"""
        tmp_model_dir = FASTEMBED_CACHE_DIR / "tmp" / MODEL_CACHE_DIR_NAME
        if tmp_model_dir.exists():
            shutil.rmtree(tmp_model_dir, ignore_errors=True)

    @staticmethod
    def _clear_model_cache() -> None:
        """清理冲突的模型缓存目录和临时目录。"""
        shutil.rmtree(FASTEMBED_CACHE_DIR / MODEL_CACHE_DIR_NAME, ignore_errors=True)
        shutil.rmtree(FASTEMBED_CACHE_DIR / "tmp" / MODEL_CACHE_DIR_NAME, ignore_errors=True)

    @staticmethod
    def _is_existing_cache_conflict(exc: OSError) -> bool:
        """判断是否为 Windows 目标目录已存在导致的 fastembed 缓存冲突。"""
        return exc.errno == errno.EEXIST or getattr(exc, "winerror", None) == 183


def classify_intent(
    text: str,
    examples: Mapping[str, Sequence[str]],
    threshold: float = 0.55,
    default_label: str = "chat",
    model_name: str = DEFAULT_MODEL_NAME,
    **kwargs,
) -> IntentMatch:
    """便捷函数：直接传入文本和示例句，返回最相近的标签。"""
    return SemanticIntentClassifier.get(model_name, **kwargs).classify(
        text=text,
        examples=examples,
        threshold=threshold,
        default_label=default_label,
    )
