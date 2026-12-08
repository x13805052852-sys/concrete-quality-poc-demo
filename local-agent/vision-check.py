#!/usr/bin/env python3
"""对可信本地 YOLO 分类权重做单帧推理，或在批次隔离的测试集上评估。"""

import argparse
import csv
import hashlib
import json
import math
import sys
from pathlib import Path


LABELS = ("NORMAL", "DRY", "WET")
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}


def existing_image(path):
    if not path.is_file() or path.suffix.lower() not in IMAGE_EXTENSIONS:
        raise ValueError(f"图片不可读取或格式不受支持: {path}")
    return path


def load_classifier(path):
    if not path.is_file() or path.suffix.lower() not in {".pt", ".onnx"}:
        raise ValueError("请提供可信的本地 YOLO 分类权重（.pt 或 .onnx）")
    try:
        from ultralytics import YOLO
    except ImportError as error:
        raise RuntimeError("视觉推理需要在选用的 Python 环境安装 ultralytics") from error
    return YOLO(str(path), task="classify")


def predict(model, image, minimum):
    result = model.predict(source=str(existing_image(image)), device="cpu", verbose=False)[0]
    scores = result.probs
    names = {key: str(value).strip().upper() for key, value in result.names.items()}
    if scores is None or len(names) != len(LABELS) or set(names.values()) != set(LABELS):
        raise ValueError("模型必须输出 NORMAL、DRY、WET 三类分类概率")
    label = names[scores.top1]
    confidence = float(scores.top1conf)
    if not math.isfinite(confidence) or not 0 <= confidence <= 1:
        raise ValueError("模型置信度无效")
    return {"label": label, "confidence": confidence, "needsReview": confidence < minimum}


def load_test_images(manifest):
    with manifest.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        if not {"batch_id", "image", "label", "split"}.issubset(reader.fieldnames or []):
            raise ValueError("清单必须包含 batch_id,image,label,split 列")
        rows = list(reader)

    batch_splits = {}
    image_splits = {}
    test_images = []
    for row in rows:
        batch_id = (row["batch_id"] or "").strip()
        label = (row["label"] or "").strip().upper()
        split = (row["split"] or "").strip().lower()
        if not batch_id or label not in LABELS or split not in {"train", "val", "test"}:
            raise ValueError("清单中的批次号、类别或数据划分无效")
        image = existing_image(manifest.parent / (row["image"] or "").strip())
        signature = hashlib.sha256(image.read_bytes()).hexdigest()
        if batch_splits.setdefault(batch_id, split) != split:
            raise ValueError(f"批次跨划分: {batch_id}")
        if signature in image_splits:
            raise ValueError(f"清单中存在重复原图: {image.name}")
        image_splits[signature] = split
        if split == "test":
            test_images.append((batch_id, image, label))
    if "train" not in batch_splits.values() or not test_images:
        raise ValueError("请将训练集和独立测试集都列入清单，以检查批次和原图是否重复")
    return test_images


def evaluate(model, samples, minimum):
    matrix = {label: dict.fromkeys((*LABELS, "REVIEW"), 0) for label in LABELS}
    details = []
    for batch_id, image, truth in samples:
        result = predict(model, image, minimum)
        classified = "REVIEW" if result["needsReview"] else result["label"]
        matrix[truth][classified] += 1
        details.append({"batchId": batch_id, "image": str(image), "reference": truth, **result})
    per_class = {}
    for label in LABELS:
        support = sum(matrix[label].values())
        per_class[label] = {"n": support, "recall": matrix[label][label] / support if support else None}
    return {
        "images": len(samples), "batches": len({x[0] for x in samples}),
        "minConfidence": minimum, "accuracy": sum(matrix[label][label] for label in LABELS) / len(samples),
        "reviewCount": sum(row["REVIEW"] for row in matrix.values()),
        "confusionMatrix": matrix, "perClass": per_class, "wetAsDry": matrix["WET"]["DRY"], "records": details,
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--weights", type=Path, required=True)
    inputs = cli.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--image", type=Path)
    inputs.add_argument("--manifest", type=Path)
    cli.add_argument("--min-confidence", type=float, default=0)
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    if not 0 <= args.min_confidence <= 1:
        cli.error("置信度阈值应在 0 与 1 之间")
    samples = load_test_images(args.manifest) if args.manifest else None
    model = load_classifier(args.weights)
    output = evaluate(model, samples, args.min_confidence) if samples else predict(model, args.image, args.min_confidence)
    result = json.dumps(output, ensure_ascii=False, indent=2)
    if args.json:
        args.json.write_text(result + "\n", encoding="utf-8")
    else:
        print(result)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError) as error:
        print(f"视觉验证失败: {error}", file=sys.stderr)
        sys.exit(1)
