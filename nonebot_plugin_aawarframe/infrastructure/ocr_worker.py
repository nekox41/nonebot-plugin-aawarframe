# Desc: 在独立进程中预处理紫卡图片并运行微调 RapidOCR (ONNX Runtime)。
# Date: 2026-11-28
# Author: Aameow

import base64
import contextlib
import io
import json
import os
import re
import sys
from pathlib import Path

DEFAULT_THREADS = max(1, min(4, int(os.environ.get("AAWARFRAME_OCR_THREADS", "4"))))
os.environ.setdefault("OMP_NUM_THREADS", str(DEFAULT_THREADS))
os.environ.setdefault("OPENBLAS_NUM_THREADS", str(DEFAULT_THREADS))

ASSETS_OCR_DIR = Path(__file__).resolve().parents[1] / "assets" / "ocr"
DET_MODEL_PATH = ASSETS_OCR_DIR / "det.onnx"
REC_MODEL_PATH = ASSETS_OCR_DIR / "rec.onnx"
REC_KEYS_PATH = ASSETS_OCR_DIR / "warframe_riven_dict.txt"

NUMBER_PATTERN = re.compile(r"[+−－﹣-]\s*\d|[×xX]\s*\d")


def _pad_border(image, pad: int = 16):
    import cv2

    return cv2.copyMakeBorder(image, pad, pad, pad, pad, cv2.BORDER_REPLICATE)


def preprocess(payload):
    """解码图片，校正方向并做自适应缩放与边缘填充，提升检测边界稳定性。"""
    import cv2
    import numpy as np
    from PIL import Image, ImageOps

    Image.MAX_IMAGE_PIXELS = 16_000_000
    with Image.open(io.BytesIO(base64.b64decode(payload, validate=True))) as source:
        if source.width * source.height > 16_000_000:
            raise ValueError("图片尺寸过大，请裁剪紫卡区域。")
        picture = ImageOps.exif_transpose(source).convert("RGB")

    max_side = max(picture.size)
    if max_side > 1920:
        scale = 1920 / max_side
    elif max_side < 480:
        scale = min(1.5, 480 / max_side)
    else:
        scale = 1.0

    if scale != 1.0:
        new_size = (max(1, round(picture.width * scale)), max(1, round(picture.height * scale)))
        picture = picture.resize(new_size, Image.Resampling.LANCZOS)

    bgr = cv2.cvtColor(np.asarray(picture), cv2.COLOR_RGB2BGR)
    return _pad_border(bgr, pad=16)


def recognize(ocr, image):
    """运行 RapidOCR 并转换为标准识别行列表。"""
    res = ocr(image)
    results = []
    if res.boxes is not None and res.txts is not None and res.scores is not None:
        for box, text, score in zip(res.boxes, res.txts, res.scores):
            pts = [[float(x), float(y)] for x, y in box]
            results.append({"text": str(text), "score": float(score), "box": pts})
    return results


def _clahe_enhance(image):
    import cv2

    lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB)
    l_ch, a_ch, b_ch = cv2.split(lab)
    l_ch = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(l_ch)
    return cv2.cvtColor(cv2.merge((l_ch, a_ch, b_ch)), cv2.COLOR_LAB2BGR)


def variants(ocr, image):
    """首轮识别失败时依次尝试 ROI 聚焦裁剪、基线纠偏和局部对比度增强。"""
    import cv2
    import numpy as np

    first = recognize(ocr, image)
    yield first

    # 1) 根据数字/倍率框聚焦紫卡主体区域（适配整屏截图），并保留上方武器名与下方折行空间。
    number_boxes = [
        np.asarray(row["box"], dtype=float)
        for row in first
        if NUMBER_PATTERN.search(row["text"])
    ]
    working = image
    if len(number_boxes) >= 2:
        line_height = float(np.median([box[:, 1].max() - box[:, 1].min() for box in number_boxes]))
        min_x = min(box[:, 0].min() for box in number_boxes)
        max_x = max(box[:, 0].max() for box in number_boxes)
        box_w = max(80.0, max_x - min_x)
        left = max(0, int(min_x - 0.35 * box_w))
        right = min(image.shape[1], int(max_x + 0.55 * box_w))
        top = max(0, int(min(box[:, 1].min() for box in number_boxes) - 8 * line_height))
        bottom = min(image.shape[0], int(max(box[:, 1].max() for box in number_boxes) + 4 * line_height))
        crop_h, crop_w = bottom - top, right - left
        if crop_h > 50 and crop_w > 50 and (crop_h < image.shape[0] * 0.85 or crop_w < image.shape[1] * 0.85):
            working = image[top:bottom, left:right]
            if max(crop_h, crop_w) < 480:
                scale = min(1.8, 480 / max(crop_h, crop_w))
                working = cv2.resize(
                    working,
                    (max(1, round(crop_w * scale)), max(1, round(crop_h * scale))),
                    interpolation=cv2.INTER_CUBIC,
                )
            working = _pad_border(working, pad=16)
            yield recognize(ocr, working)

    # 2) 根据文字检测框基线斜率校正轻微倾斜（±1°~20°）。
    angles = []
    for row in first:
        box = np.asarray(row["box"], dtype=float)
        dx, dy = box[1] - box[0]
        if dx > 25:
            angle = float(np.degrees(np.arctan2(dy, dx)))
            if abs(angle) <= 20:
                angles.append(angle)
    angle = float(np.median(angles)) if angles else 0.0
    corrected = working
    if abs(angle) > 1.0:
        height, width = working.shape[:2]
        matrix = cv2.getRotationMatrix2D((width / 2, height / 2), angle, 1.0)
        corrected = cv2.warpAffine(working, matrix, (width, height), borderMode=cv2.BORDER_REPLICATE)
        yield recognize(ocr, corrected)

    # 3) LAB 亮度通道 CLAHE 局部增强，保留色彩信息同时提升暗底反光文本对比度。
    yield recognize(ocr, _clahe_enhance(corrected))


def build_ocr():
    """加载随包微调的 PP-OCRv6_tiny ONNX 模型。"""
    from rapidocr import EngineType, OCRVersion, RapidOCR

    for path in (DET_MODEL_PATH, REC_MODEL_PATH, REC_KEYS_PATH):
        if not path.is_file():
            raise FileNotFoundError(f"缺少随包 OCR 模型文件：{path}")

    return RapidOCR(
        params={
            "Global.use_det": True,
            "Global.use_cls": False,
            "Global.use_rec": True,
            "Global.text_score": 0.3,
            "Global.min_height": 10,
            "Global.width_height_ratio": -1,
            "EngineConfig.onnxruntime.intra_op_num_threads": DEFAULT_THREADS,
            "EngineConfig.onnxruntime.inter_op_num_threads": 1,
            "Det.engine_type": EngineType.ONNXRUNTIME,
            "Det.ocr_version": OCRVersion.PPOCRV5,
            "Det.model_path": str(DET_MODEL_PATH),
            "Det.mean": [0.485, 0.456, 0.406],
            "Det.std": [0.229, 0.224, 0.225],
            "Det.limit_side_len": 1920,
            "Det.limit_type": "max",
            "Det.thresh": 0.3,
            "Det.box_thresh": 0.5,
            "Det.unclip_ratio": 1.5,
            "Rec.engine_type": EngineType.ONNXRUNTIME,
            "Rec.ocr_version": OCRVersion.PPOCRV5,
            "Rec.model_path": str(REC_MODEL_PATH),
            "Rec.rec_keys_path": str(REC_KEYS_PATH),
            "Rec.rec_batch_num": 1,
        }
    )


def emit(data):
    payload = ("AAWARFRAME_OCR:" + json.dumps(data, ensure_ascii=False) + "\n").encode("utf-8")
    sys.stdout.buffer.write(payload)
    sys.stdout.buffer.flush()


def main():
    with contextlib.redirect_stdout(sys.stderr):
        ocr = build_ocr()
    emit({"ready": True})
    for line in sys.stdin:
        try:
            with contextlib.redirect_stdout(sys.stderr):
                request = json.loads(line)
                image = preprocess(request["image"])
                if request.get("retry"):
                    output = list(variants(ocr, image))
                else:
                    output = [recognize(ocr, image)]
            emit({"passes": output})
        except Exception as exc:
            emit({"error": str(exc)[:200]})


if __name__ == "__main__":
    main()
