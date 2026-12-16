"""在本机 CPU 上运行 BGE 句向量模型。通过标准输入输出与 Java 交换数据。"""
import base64
import json
import re
import sys
from functools import lru_cache
from pathlib import Path

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer


HELM_ENCODER_PROTOCOL = 1
HELM_DOCUMENT_WINDOWS = 1
# [CLS] 和 [SEP] 各占一位。重叠保留非自然断点处的短语。
WINDOW = 510
OVERLAP = 48
MAX_WINDOWS = 32


@lru_cache(maxsize=1)
def planner():
    tokenizer = Tokenizer.from_file(str(Path(__file__).resolve().parent / "model/tokenizer.json"))
    tokenizer.no_truncation()
    tokenizer.no_padding()
    return tokenizer


def windows(text):
    tokenizer = planner()
    whole = tokenizer.encode(text, add_special_tokens=False)
    if len(whole) <= WINDOW:
        return {"tokens": len(whole), "parts": [text]}

    def spans(value, encoding):
        if len(encoding) <= WINDOW:
            yield value
            return
        offsets = encoding.offsets
        start = 0
        while start < len(offsets):
            end = min(len(offsets), start + WINDOW)
            # 在词片中间重新编码可能改变边界。用实际编码结果复核每一段。
            while end > start:
                part = value[offsets[start][0]:offsets[end - 1][1]]
                if len(tokenizer.encode(part, add_special_tokens=False)) <= WINDOW:
                    break
                end -= 1
            if end <= start:
                raise ValueError("无法将文本分段")
            yield part
            if end == len(offsets):
                break
            start = max(start + 1, end - OVERLAP)

    # 优先按完整句子检索。重复句只编码一次。过于零散时改用有重叠的连续窗口。
    sentences = dict.fromkeys(s.strip() for s in re.split(r"(?<=[。！？；\n])", text) if s.strip())
    parts = []
    if len(sentences) <= MAX_WINDOWS:
        for value in sentences:
            parts.extend(spans(value, tokenizer.encode(value, add_special_tokens=False)))
    if not parts or len(parts) > MAX_WINDOWS:
        parts = list(spans(text, whole))
    if len(parts) > MAX_WINDOWS:
        raise ValueError("检索文本超出单条分段限制")
    return {"tokens": len(whole), "parts": parts}


@lru_cache(maxsize=1)
def runtime():
    model_dir = Path(__file__).resolve().parent / "model"
    tokenizer = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
    tokenizer.enable_truncation(max_length=512)
    tokenizer.enable_padding(pad_id=0, pad_token="[PAD]")
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    session = ort.InferenceSession(str(model_dir / "model.onnx"), options, providers=["CPUExecutionProvider"])
    names = {item.name for item in session.get_inputs()}
    return tokenizer, session, names


def encode(texts):
    tokenizer, session, names = runtime()
    output = []
    # 单独编码查询，保证命中缓存前后的查询向量一致。
    batches = [texts[:1]] + [texts[pos:pos + 8] for pos in range(1, len(texts), 8)]
    for batch_texts in batches:
        batch = tokenizer.encode_batch(batch_texts)
        feeds = {
            "input_ids": np.asarray([item.ids for item in batch], dtype=np.int64),
            "attention_mask": np.asarray([item.attention_mask for item in batch], dtype=np.int64),
            "token_type_ids": np.asarray([item.type_ids for item in batch], dtype=np.int64),
        }
        hidden = session.run(None, {key: value for key, value in feeds.items() if key in names})[0]
        vectors = hidden[:, 0, :]
        vectors /= np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-12)
        output.extend(base64.b64encode(v.astype("<f4").tobytes()).decode("ascii") for v in vectors)
    return output


if __name__ == "__main__":
    if sys.argv[1:] == ["--serve"]:
        # 每行一个独立请求，出错退出，避免把下一次响应当成本次结果。
        for line in sys.stdin.buffer:
            task = json.loads(line)
            if isinstance(task, dict) and task.get("op") == "windows":
                result = [windows(text) for text in task["texts"]]
            else:
                result = encode(task)
            print(json.dumps(result, separators=(",", ":"), ensure_ascii=False), flush=True)
    else:
        print(json.dumps(encode(json.load(sys.stdin))))
