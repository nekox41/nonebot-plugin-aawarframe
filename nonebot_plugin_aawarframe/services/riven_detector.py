# Desc: 基于 32×32 缩略图的紫卡视觉置信度模糊匹配与同图去重冷却。
# Date: 2026-11-28
# Author: Aameow

from __future__ import annotations

import hashlib
import io
import json
import time
from collections import OrderedDict
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np

TEMPLATE_PATH = Path(__file__).resolve().parents[1] / "assets" / "ocr" / "riven_template_32.json"
MIN_IMAGE_EDGE = 120
MAX_IMAGE_PIXELS = 16_000_000


@lru_cache(maxsize=1)
def _load_template() -> tuple[np.ndarray, np.ndarray]:
    import numpy as np

    data = json.loads(TEMPLATE_PATH.read_text(encoding="utf-8"))
    proto_rgb = np.asarray(data["rgb"], dtype=np.float32)
    proto_purple = np.asarray(data["purple"], dtype=np.float32)
    return proto_rgb, proto_purple


def _rgb_to_purple_prob(arr_float: np.ndarray) -> np.ndarray:
    """在 32×32 RGB 浮点图上计算 Warframe 紫卡色相软概率图。"""
    import numpy as np

    r, g, b = arr_float[:, :, 0], arr_float[:, :, 1], arr_float[:, :, 2]
    cmax = np.maximum(np.maximum(r, g), b)
    cmin = np.minimum(np.minimum(r, g), b)
    delta = cmax - cmin

    hue = np.zeros_like(cmax)
    nonzero = delta > 1e-6
    mask_r = nonzero & (cmax == r)
    mask_g = nonzero & (cmax == g)
    mask_b = nonzero & (cmax == b)
    hue[mask_r] = 60.0 * (((g[mask_r] - b[mask_r]) / delta[mask_r]) % 6.0)
    hue[mask_g] = 60.0 * (((b[mask_g] - r[mask_g]) / delta[mask_g]) + 2.0)
    hue[mask_b] = 60.0 * (((r[mask_b] - g[mask_b]) / delta[mask_b]) + 4.0)

    # OpenCV 0-179 标度的 [118, 165] 对应标准角度 [236°, 330°]
    h_half = hue * 0.5
    sat = np.where(cmax > 1e-6, (delta / np.maximum(cmax, 1e-6)) * 255.0, 0.0)
    val = cmax * 255.0

    h_dist = np.maximum(0.0, np.maximum(118.0 - h_half, h_half - 165.0))
    h_score = np.exp(-(h_dist ** 2) / (2.0 * 8.0 ** 2))
    s_score = np.clip((sat - 25.0) / 50.0, 0.0, 1.0)
    v_score = np.clip((val - 20.0) / 40.0, 0.0, 1.0)
    return h_score * s_score * v_score


def _ncc(a: np.ndarray, b: np.ndarray) -> float:
    import numpy as np

    af = a.reshape(-1) - float(a.mean())
    bf = b.reshape(-1) - float(b.mean())
    denom = float(np.linalg.norm(af) * np.linalg.norm(bf))
    return float(np.dot(af, bf) / denom) if denom > 1e-8 else 0.0


def _resize_block(arr: np.ndarray, size: int = 32) -> np.ndarray:
    """用 Pillow 对局部窗口做双线性缩放到 32×32 便于模板比较。"""
    import numpy as np
    from PIL import Image

    mode = "L" if arr.ndim == 2 else "RGB"
    uint8_arr = np.clip(arr * 255.0, 0, 255).astype(np.uint8)
    resized = Image.fromarray(uint8_arr, mode=mode).resize((size, size), Image.Resampling.BILINEAR)
    return np.asarray(resized, dtype=np.float32) / 255.0


def compute_dhash(arr_rgb_uint8: np.ndarray) -> int:
    """计算 64-bit 差异感知哈希（dHash），用于识别转发或轻微重压缩后的同一张图片。"""
    import numpy as np
    from PIL import Image

    im = Image.fromarray(arr_rgb_uint8, mode="RGB").convert("L").resize((9, 8), Image.Resampling.BILINEAR)
    pixels = np.asarray(im, dtype=np.int16)
    bits = (pixels[:, 1:] > pixels[:, :-1]).flatten()
    result = 0
    for bit in bits:
        result = (result << 1) | int(bit)
    return result


def _panel_confidence(arr: np.ndarray, pmap: np.ndarray, orig_w: int, orig_h: int) -> float:
    """通道 C：针对仅截取紫卡属性文本面板的截图，在 32×32 内核区匹配暗底+紫字条带特征。"""
    import numpy as np

    interior = arr[3:29, 4:28]
    iv = interior.max(axis=2)
    cmin = interior.min(axis=2)
    isat = np.where(iv > 1e-6, (iv - cmin) / np.maximum(iv, 1e-6), 0.0)
    ip = pmap[3:29, 4:28]

    dark_frac = float((iv < 0.32).mean())
    ip_mean = float(ip.mean())
    if dark_frac < 0.25 or ip_mean < 0.22:
        return 0.0

    dark_score = float(np.clip((dark_frac - 0.22) / 0.35, 0.0, 1.0))
    purple_score = (
        0.55 * min(1.0, ip_mean / 0.45)
        + 0.45 * min(1.0, float((ip > 0.25).mean()) / 0.55)
    )
    band_score = min(1.0, float(ip.mean(axis=1).max()) / 0.70)
    tex_score = float(np.clip((float(iv.std()) - 0.03) / 0.06, 0.0, 1.0))
    non_riven = float(((iv > 0.38) & (isat > 0.38) & (ip < 0.15)).mean())
    chroma_clean = float(np.clip(1.0 - max(0.0, non_riven - 0.05) / 0.20, 0.0, 1.0))
    aspect = orig_w / max(1, orig_h)
    aspect_penalty = 1.0 if 0.50 <= aspect <= 3.2 else 0.70
    return (0.30 * dark_score + 0.45 * purple_score + 0.25 * band_score) * tex_score * chroma_clean * aspect_penalty


def riven_confidence(image_bytes: bytes) -> tuple[float, int] | None:
    """将图片缩放到 32×32 计算是否为紫卡的模糊置信度；返回 (confidence, dhash) 或 None。"""
    try:
        import numpy as np
        from PIL import Image, ImageOps
    except ImportError:
        return None

    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
    try:
        with Image.open(io.BytesIO(image_bytes)) as source:
            if getattr(source, "is_animated", False) and getattr(source, "n_frames", 1) > 1:
                return None
            if source.width * source.height > MAX_IMAGE_PIXELS:
                return None
            if min(source.width, source.height) < MIN_IMAGE_EDGE:
                return None
            picture = ImageOps.exif_transpose(source).convert("RGB")
            orig_w, orig_h = picture.size
            small = picture.resize((32, 32), Image.Resampling.BILINEAR)
    except Exception:
        return None

    arr_u8 = np.asarray(small, dtype=np.uint8)
    arr = arr_u8.astype(np.float32) / 255.0
    pmap = _rgb_to_purple_prob(arr)
    gray = arr.mean(axis=2)
    proto_rgb, proto_purple = _load_template()

    # 通道 A：直接裁切过的紫卡整图模板匹配
    p_all = float(pmap.mean())
    p_low = float(pmap[14:, :].mean())
    ncc_rgb = max(0.0, _ncc(arr, proto_rgb))
    ncc_p = max(0.0, _ncc(pmap, proto_purple))
    tex = min(1.0, float(gray.std()) / 0.12)
    aspect = orig_w / max(1, orig_h)
    aspect_penalty = 1.0 if 0.45 <= aspect <= 1.15 else 0.65
    score_crop = (
        0.35 * min(1.0, p_low / 0.72)
        + 0.25 * min(1.0, p_all / 0.55)
        + 0.25 * ncc_rgb
        + 0.15 * ncc_p
    ) * tex * aspect_penalty

    # 通道 B：未裁切整屏/宽图内的 32×32 局部紫色卡片区域滑窗探测
    best_win = 0.0
    for win_h in (10, 14, 18, 22):
        win_w = max(4, min(28, round(win_h * 0.72 * (orig_h / max(1, orig_w)))))
        for y in range(0, 32 - win_h + 1, 2):
            for x in range(0, 32 - win_w + 1, 2):
                sub_p = pmap[y:y + win_h, x:x + win_w]
                density = float(sub_p.mean())
                if density < 0.48:
                    continue
                sub_low = float(sub_p[win_h // 2:, :].mean())
                sub_g = gray[y:y + win_h, x:x + win_w]
                sub_tex = min(1.0, float(sub_g.std()) / 0.10)
                sub_arr = _resize_block(arr[y:y + win_h, x:x + win_w], 32)
                sub_pmap = _resize_block(sub_p, 32)
                sub_ncc_rgb = max(0.0, _ncc(sub_arr, proto_rgb))
                sub_ncc_p = max(0.0, _ncc(sub_pmap, proto_purple))
                cand = (
                    0.35 * min(1.0, sub_low / 0.72)
                    + 0.20 * min(1.0, density / 0.60)
                    + 0.25 * sub_ncc_rgb
                    + 0.20 * sub_ncc_p
                ) * sub_tex
                if cand > best_win:
                    best_win = cand

    score_panel = _panel_confidence(arr, pmap, orig_w, orig_h)
    confidence = min(1.0, max(score_crop, best_win, score_panel))
    return confidence, compute_dhash(arr_u8)


class ImageCooldownCache:
    """按会话作用域记录近期已处理图片（SHA-256 精确匹配 + dHash 感知近似），防止刷屏。"""

    def __init__(self, max_entries: int = 512):
        self.max_entries = max_entries
        self._entries: OrderedDict[tuple[str, str], tuple[float, int]] = OrderedDict()

    @staticmethod
    def digest(image_bytes: bytes) -> str:
        return hashlib.sha256(image_bytes).hexdigest()

    def _prune(self, now: float, cooldown: float) -> None:
        if cooldown <= 0:
            self._entries.clear()
            return
        expired = [k for k, (ts, _) in self._entries.items() if now - ts >= cooldown]
        for k in expired:
            self._entries.pop(k, None)

    def seen_recently(
        self,
        scope: str,
        image_bytes: bytes,
        dhash: int,
        cooldown: float,
        *,
        now: float | None = None,
    ) -> bool:
        if cooldown <= 0:
            return False
        current = time.monotonic() if now is None else now
        self._prune(current, cooldown)
        sha = self.digest(image_bytes)
        if (scope, sha) in self._entries:
            return True
        for (entry_scope, _), (_, entry_dhash) in self._entries.items():
            if entry_scope == scope and (entry_dhash ^ dhash).bit_count() <= 2:
                return True
        return False

    def mark(
        self,
        scope: str,
        image_bytes: bytes,
        dhash: int,
        cooldown: float,
        *,
        now: float | None = None,
    ) -> None:
        if cooldown <= 0:
            return
        current = time.monotonic() if now is None else now
        self._prune(current, cooldown)
        key = (scope, self.digest(image_bytes))
        self._entries[key] = (current, dhash)
        self._entries.move_to_end(key)
        while len(self._entries) > self.max_entries:
            self._entries.popitem(last=False)
