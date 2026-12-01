"""
Swarnshilp Multi-Stage Jewellery Visual Search & Exact-Match Engine.

Architecture (CPU-fast, 100% self-hosted in Docker, scales to 50,000+ designs):
  Stage 1 : Cryptographic SHA-256 exact-file check (0.01 ms -> 100% Exact Match)
  Stage 2a: Multi-Hash Perceptual Fingerprints (pHash + dHash + wHash, <1 ms)
  Stage 3 : Dual ONNX Neural Embeddings via FastEmbed:
              - CLIP ViT-B/32 Vision (full + foreground-focused crop, 512-d)
              - ResNet50 ONNX (fine convolutional pattern/texture, 2048-d)
  Stage 4 : Jewellery Metal-Tone (Lab+HSV) & Edge-Orientation Descriptor (128-d)
  Stage 2b: OpenCV AKAZE Local Keypoint + RANSAC Homography Geometric Verification
            on top visual candidates -> proves exact same design even under
            WhatsApp re-compression, cropping, screenshots, rotation, or watermarks!
  Bonus   : CLIP ViT-B/32 Text Zero-Shot Jewellery Attribute Classifier & Semantic Search
"""

import hashlib
import io
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np
from PIL import Image, ImageOps

try:
    import pillow_heif
    pillow_heif.register_heif_opener()
except Exception:
    pass

logger = logging.getLogger("swarnshilp.visual")

# Fast popcount lookup table for vectorized 64-bit Hamming distance
_POPCOUNT_LUT = np.array([bin(i).count("1") for i in range(256)], dtype=np.uint8)

# Curated Indian & global jewellery prompts for zero-shot CLIP recognition
JEWELLERY_CATEGORY_PROMPTS = [
    ("gold chain", "a studio photo of a gold jewellery chain"),
    ("gold nawabi chain", "a studio photo of a heavy gold nawabi indo-italian handmade chain"),
    ("gold rope chain", "a studio photo of a twisted gold rope cord chain necklace"),
    ("gold box chain", "a studio photo of a gold box link venetian chain"),
    ("gold figaro chain", "a studio photo of a gold figaro curb flat link chain"),
    ("gold lotus chain", "a studio photo of a gold lotus floral link chain"),
    ("gold kada", "a studio photo of a thick gold kada bracelet bangle"),
    ("gold bangle", "a studio photo of ornate Indian gold bangles"),
    ("antique temple bangle", "a studio photo of antique temple nakshi gold bangle"),
    ("diamond bangle", "a studio photo of diamond stone studded gold bangle"),
    ("gold ring", "a studio photo of a gold finger ring jewellery"),
    ("gents gold ring", "a studio photo of a heavy mens gents casting gold ring"),
    ("diamond solitaire ring", "a studio photo of a diamond solitaire gold engagement ring"),
    ("mangalsutra", "a studio photo of an Indian gold mangalsutra with black beads"),
    ("short mangalsutra", "a studio photo of a short modern gold mangalsutra pendant with black beads"),
    ("long mangalsutra", "a studio photo of a long traditional Indian gold vati mangalsutra with black beads"),
    ("gold necklace", "a studio photo of a bridal Indian gold necklace haar"),
    ("gold earrings", "a studio photo of Indian gold jhumka earrings"),
    ("gold pendant", "a studio photo of a gold pendant locket jewellery"),
    ("gold bracelet", "a studio photo of a gold link bracelet jewellery"),
]

JEWELLERY_STYLE_PROMPTS = [
    ("yellow gold", "bright 22k yellow gold metal jewellery"),
    ("rose gold", "pink rose gold copper-tone jewellery"),
    ("white gold / rhodium", "silver white gold platinum rhodium jewellery"),
    ("two-tone gold", "two tone yellow and white rhodium polished gold jewellery"),
    ("antique matte finish", "antique oxidized matte finish traditional Indian gold jewellery"),
    ("diamond / CZ studded", "gold jewellery studded with sparkling white diamonds or cubic zirconia"),
    ("meenakari enamel", "colourful meenakari enamel painted Indian gold jewellery"),
    ("CNC laser cut", "precision CNC diamond-cut faceted shiny gold jewellery"),
]


def _l2_normalize(vec: np.ndarray) -> np.ndarray:
    arr = np.asarray(vec, dtype=np.float32).reshape(-1)
    norm = float(np.linalg.norm(arr))
    if norm > 1e-12:
        arr = arr / norm
    return arr


def vec_to_bytes(vec: Optional[np.ndarray]) -> Optional[bytes]:
    if vec is None:
        return None
    return np.asarray(vec, dtype=np.float32).tobytes()


def bytes_to_vec(raw: Optional[bytes], expected_dim: Optional[int] = None) -> Optional[np.ndarray]:
    if not raw:
        return None
    arr = np.frombuffer(bytes(raw), dtype=np.float32).copy()
    if expected_dim and arr.size != expected_dim:
        return None
    return arr


def load_and_normalize_image(raw_bytes: bytes, max_edge: int = 4096) -> Tuple[Image.Image, int, int, str]:
    """Decode any supported image (JPEG, PNG, WebP, HEIC/HEIF, TIFF, BMP), fix EXIF rotation, convert to RGB."""
    sha256_hex = hashlib.sha256(raw_bytes).hexdigest()
    Image.MAX_IMAGE_PIXELS = 80_000_000
    with Image.open(io.BytesIO(raw_bytes)) as img:
        img = ImageOps.exif_transpose(img)
        if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
            rgba = img.convert("RGBA")
            bg = Image.new("RGB", rgba.size, (255, 255, 255))
            bg.paste(rgba, mask=rgba.split()[3])
            rgb = bg
        else:
            rgb = img.convert("RGB")
        w, h = rgb.size
        if max(w, h) > max_edge:
            rgb.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
            w, h = rgb.size
        else:
            rgb = rgb.copy()
    return rgb, w, h, sha256_hex


def make_thumbnail_bytes(pil_img: Image.Image, max_size: int = 560, quality: int = 86) -> bytes:
    thumb = pil_img.copy()
    thumb.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    thumb.save(buf, format="WEBP", quality=quality, method=4)
    return buf.getvalue()


def pil_to_bgr(pil_img: Image.Image, max_edge: int = 720) -> np.ndarray:
    img = pil_img
    if max(img.size) > max_edge:
        img = pil_img.copy()
        img.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
    rgb = np.asarray(img, dtype=np.uint8)
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)


def detect_foreground_crop(pil_img: Image.Image) -> Image.Image:
    """
    Focus tightly on the jewellery object, removing studio whitespace,
    WhatsApp letterbox black bars, or excessive table/velvet padding.
    """
    w, h = pil_img.size
    if w < 64 or h < 64:
        return pil_img
    bgr = pil_to_bgr(pil_img, max_edge=480)
    bh, bw = bgr.shape[:2]

    # Sample border color median (top/bottom/left/right 5% strips)
    pad_y = max(2, int(bh * 0.05))
    pad_x = max(2, int(bw * 0.05))
    border_pixels = np.concatenate([
        bgr[:pad_y, :].reshape(-1, 3),
        bgr[-pad_y:, :].reshape(-1, 3),
        bgr[:, :pad_x].reshape(-1, 3),
        bgr[:, -pad_x:].reshape(-1, 3),
    ], axis=0)
    bg_median = np.median(border_pixels, axis=0).astype(np.float32)

    # Combine color distance from border + Sobel edge energy
    diff = np.linalg.norm(bgr.astype(np.float32) - bg_median, axis=2)
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    mag = cv2.magnitude(gx, gy)
    mag_norm = (mag / (float(np.percentile(mag, 98)) + 1e-5)) * 60.0

    saliency = diff + 0.85 * mag_norm
    thresh = max(22.0, float(np.percentile(saliency, 72)))
    mask = (saliency > thresh).astype(np.uint8) * 255
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))

    ys, xs = np.where(mask > 0)
    if xs.size < 40 or ys.size < 40:
        # Fallback: gentle 78% center crop
        mx, my = int(w * 0.11), int(h * 0.11)
        return pil_img.crop((mx, my, w - mx, h - my))

    x1, x2 = int(np.percentile(xs, 2)), int(np.percentile(xs, 98))
    y1, y2 = int(np.percentile(ys, 2)), int(np.percentile(ys, 98))
    box_w, box_h = x2 - x1, y2 - y1
    area_ratio = (box_w * box_h) / float(bw * bh)

    if area_ratio < 0.08 or area_ratio > 0.90:
        mx, my = int(w * 0.10), int(h * 0.10)
        return pil_img.crop((mx, my, w - mx, h - my))

    # Add 8% breathing margin around detected jewellery
    margin_x = int(box_w * 0.08)
    margin_y = int(box_h * 0.08)
    x1 = max(0, x1 - margin_x)
    y1 = max(0, y1 - margin_y)
    x2 = min(bw, x2 + margin_x)
    y2 = min(bh, y2 + margin_y)

    scale_x = w / float(bw)
    scale_y = h / float(bh)
    crop_box = (
        int(x1 * scale_x),
        int(y1 * scale_y),
        max(int(x1 * scale_x) + 16, int(x2 * scale_x)),
        max(int(y1 * scale_y) + 16, int(y2 * scale_y)),
    )
    return pil_img.crop(crop_box)


def compute_perceptual_hashes(pil_img: Image.Image) -> Tuple[str, str, str]:
    """Compute 64-bit pHash (DCT), dHash (gradient), and wHash (Haar wavelet) as 16-char hex strings."""
    gray = np.asarray(pil_img.convert("L"), dtype=np.uint8)

    # 1. pHash: 32x32 DCT -> 8x8 low-frequency block
    g32 = cv2.resize(gray, (32, 32), interpolation=cv2.INTER_AREA).astype(np.float32)
    dct = cv2.dct(g32)
    low = dct[:8, :8].copy()
    flat = low.reshape(-1)
    med = float(np.median(flat[1:]))  # exclude DC term
    pbits = (flat > med).astype(np.uint8)

    # 2. dHash: 9x8 horizontal gradient
    g98 = cv2.resize(gray, (9, 8), interpolation=cv2.INTER_AREA)
    dbits = (g98[:, 1:] > g98[:, :-1]).astype(np.uint8).reshape(-1)

    # 3. wHash: 2-level 2D Haar DWT (32x32 -> 16x16 -> 8x8 LL approximation)
    def haar_ll(arr: np.ndarray) -> np.ndarray:
        row_avg = (arr[:, 0::2] + arr[:, 1::2]) * 0.5
        return (row_avg[0::2, :] + row_avg[1::2, :]) * 0.5

    ll2 = haar_ll(haar_ll(g32)).reshape(-1)
    wbits = (ll2 > float(np.median(ll2))).astype(np.uint8)

    def bits_to_hex(bits: np.ndarray) -> str:
        packed = np.packbits(bits)
        return packed.tobytes().hex()

    return bits_to_hex(pbits), bits_to_hex(dbits), bits_to_hex(wbits)


def hex_to_u8(hex_str: str) -> np.ndarray:
    if not hex_str or len(hex_str) != 16:
        return np.zeros(8, dtype=np.uint8)
    try:
        return np.frombuffer(bytes.fromhex(hex_str), dtype=np.uint8).copy()
    except Exception:
        return np.zeros(8, dtype=np.uint8)


def compute_color_texture_descriptor(pil_img: Image.Image) -> np.ndarray:
    """
    Compute 128-d L2-normalized jewellery descriptor capturing:
      - Lab color distribution (distinguishes 22K yellow, 18K, rose, white gold, black beads, meenakari)
      - HSV hue & saturation histograms on center-weighted region
      - Multi-orientation edge histogram (chain weave & carving texture)
    """
    bgr = pil_to_bgr(pil_img, max_edge=256)
    h, w = bgr.shape[:2]

    # Center elliptical weight mask to emphasize jewellery over background
    yy, xx = np.ogrid[:h, :w]
    cy, cx = h / 2.0, w / 2.0
    dist_sq = ((yy - cy) / (h * 0.52 + 1e-5)) ** 2 + ((xx - cx) / (w * 0.52 + 1e-5)) ** 2
    mask = (dist_sq <= 1.0).astype(np.uint8) * 255

    # Lab histograms (16 L + 24 a + 24 b = 64 dims)
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    h_l = cv2.calcHist([lab], [0], mask, [16], [0, 256]).flatten()
    h_a = cv2.calcHist([lab], [1], mask, [24], [0, 256]).flatten()
    h_b = cv2.calcHist([lab], [2], mask, [24], [0, 256]).flatten()
    lab_vec = _l2_normalize(np.concatenate([h_l, h_a, h_b]))

    # HSV histograms (24 H + 16 S = 40 dims)
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    h_h = cv2.calcHist([hsv], [0], mask, [24], [0, 180]).flatten()
    h_s = cv2.calcHist([hsv], [1], mask, [16], [0, 256]).flatten()
    hsv_vec = _l2_normalize(np.concatenate([h_h, h_s]))

    # Edge orientation & magnitude histogram (24 dims: 12 orientation bins x 2 spatial rings)
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    mag, ang = cv2.cartToPolar(gx, gy, angleInDegrees=True)
    ang180 = np.mod(ang, 180.0)
    inner_mask = dist_sq <= 0.45
    outer_mask = (dist_sq > 0.45) & (dist_sq <= 1.05)
    e_in, _ = np.histogram(ang180[inner_mask], bins=12, range=(0, 180), weights=mag[inner_mask])
    e_out, _ = np.histogram(ang180[outer_mask], bins=12, range=(0, 180), weights=mag[outer_mask])
    edge_vec = _l2_normalize(np.concatenate([e_in, e_out]).astype(np.float32))

    return _l2_normalize(np.concatenate([lab_vec * 0.45, hsv_vec * 0.30, edge_vec * 0.25]))


def extract_akaze_features(pil_img: Image.Image, max_keypoints: int = 320) -> Tuple[np.ndarray, np.ndarray]:
    """
    Extract compact AKAZE local keypoints & binary descriptors.
    Scale-, rotation-, crop-, and JPEG-compression-invariant for proving exact matches!
    """
    bgr = pil_to_bgr(pil_img, max_edge=640)
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    clahe = cv2.createCLAHE(clipLimit=2.2, tileGridSize=(8, 8))
    gray = clahe.apply(gray)
    detector = cv2.AKAZE_create(threshold=0.0008)
    kps, descs = detector.detectAndCompute(gray, None)
    if not kps or descs is None or len(kps) == 0:
        return np.zeros((0, 2), dtype=np.float32), np.zeros((0, 61), dtype=np.uint8)
    if len(kps) > max_keypoints:
        order = np.argsort([-kp.response for kp in kps])[:max_keypoints]
        kps = [kps[i] for i in order]
        descs = descs[order]
    pts = np.array([kp.pt for kp in kps], dtype=np.float32)
    return pts, np.ascontiguousarray(descs, dtype=np.uint8)


def save_akaze_cache(path: Path, pts: np.ndarray, descs: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(str(path), pts=pts.astype(np.float16), descs=descs)


def load_akaze_cache(path: Path) -> Tuple[np.ndarray, np.ndarray]:
    if not path or not path.exists():
        return np.zeros((0, 2), dtype=np.float32), np.zeros((0, 61), dtype=np.uint8)
    try:
        data = np.load(str(path))
        return data["pts"].astype(np.float32), data["descs"].astype(np.uint8)
    except Exception:
        return np.zeros((0, 2), dtype=np.float32), np.zeros((0, 61), dtype=np.uint8)


def verify_akaze_geometry(
    q_pts: np.ndarray,
    q_descs: np.ndarray,
    c_pts: np.ndarray,
    c_descs: np.ndarray,
) -> Dict[str, Any]:
    """
    Perform Lowe Ratio Test + RANSAC Homography geometric verification between query and candidate.
    Returns good_matches, ransac_inliers, inlier_ratio, geometric_ok.
    """
    if q_descs.shape[0] < 12 or c_descs.shape[0] < 12 or q_descs.shape[1] != c_descs.shape[1]:
        return {"good_matches": 0, "inliers": 0, "inlier_ratio": 0.0, "geometric_ok": False}

    bf = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=False)
    try:
        raw_matches = bf.knnMatch(q_descs, c_descs, k=2)
    except Exception:
        return {"good_matches": 0, "inliers": 0, "inlier_ratio": 0.0, "geometric_ok": False}

    good = []
    for pair in raw_matches:
        if len(pair) == 2:
            m, n = pair
            if m.distance < 0.76 * n.distance:
                good.append(m)

    if len(good) < 10:
        return {"good_matches": len(good), "inliers": 0, "inlier_ratio": 0.0, "geometric_ok": False}

    src_pts = np.float32([q_pts[m.queryIdx] for m in good]).reshape(-1, 1, 2)
    dst_pts = np.float32([c_pts[m.trainIdx] for m in good]).reshape(-1, 1, 2)

    H, mask = cv2.findHomography(src_pts, dst_pts, cv2.RANSAC, 5.0, maxIters=1000)
    if H is None or mask is None:
        return {"good_matches": len(good), "inliers": 0, "inlier_ratio": 0.0, "geometric_ok": False}

    inliers = int(mask.ravel().sum())
    inlier_ratio = inliers / float(max(1, len(good)))

    # Validate non-degenerate homography (reject collapsed/singular false transforms)
    det_top = float(np.linalg.det(H[:2, :2]))
    persp_mag = float(abs(H[2, 0]) + abs(H[2, 1]))
    geometric_ok = (0.04 <= abs(det_top) <= 25.0) and (persp_mag < 0.015) and (inliers >= 12)

    # Also verify spatial spread of inlier points (reject points clustered in a single tiny watermark!)
    if geometric_ok and inliers >= 12:
        inlier_mask = mask.ravel().astype(bool)
        inlier_q = src_pts[inlier_mask].reshape(-1, 2)
        spread = float(np.std(inlier_q[:, 0]) + np.std(inlier_q[:, 1]))
        if spread < 18.0:
            geometric_ok = False

    return {
        "good_matches": len(good),
        "inliers": inliers if geometric_ok else 0,
        "inlier_ratio": round(inlier_ratio, 3) if geometric_ok else 0.0,
        "geometric_ok": geometric_ok,
    }


class VisualEngine:
    """Singleton visual feature extractor & live in-memory vectorized index."""

    def __init__(self, feature_cache_dir: Path):
        self.feature_cache_dir = Path(feature_cache_dir)
        self.feature_cache_dir.mkdir(parents=True, exist_ok=True)
        self.cache_path = os.getenv("FASTEMBED_CACHE_PATH", "/app/model_cache")
        self.enable_resnet = os.getenv("ENABLE_RESNET_FUSION", "true").lower() == "true"
        self.enable_akaze = os.getenv("ENABLE_AKAZE_GEOMETRY", "true").lower() == "true"

        self._model_lock = threading.Lock()
        self._clip_vision = None
        self._clip_text = None
        self._resnet = None
        self._models_attempted = False
        self._model_status: Dict[str, Any] = {
            "clip_vision": False,
            "clip_text": False,
            "resnet50": False,
            "akaze": self.enable_akaze,
            "error": "",
        }
        self._cat_prompt_vecs: Optional[np.ndarray] = None
        self._style_prompt_vecs: Optional[np.ndarray] = None

        # In-memory vectorized search index
        self._idx_lock = threading.RLock()
        self._index_version: int = -1
        self._rows: List[Dict[str, Any]] = []
        self._sha_map: Dict[str, List[int]] = {}
        self._phash_mat: Optional[np.ndarray] = None   # (N, 8) uint8
        self._dhash_mat: Optional[np.ndarray] = None   # (N, 8) uint8
        self._whash_mat: Optional[np.ndarray] = None   # (N, 8) uint8
        self._clip_mat: Optional[np.ndarray] = None    # (N, 512) float32
        self._clip_crop_mat: Optional[np.ndarray] = None
        self._clip_valid: Optional[np.ndarray] = None  # (N,) bool
        self._resnet_mat: Optional[np.ndarray] = None  # (N, 2048) float32
        self._resnet_valid: Optional[np.ndarray] = None
        self._color_mat: Optional[np.ndarray] = None   # (N, 128) float32

    def ensure_models(self) -> Dict[str, Any]:
        if self._models_attempted:
            return self._model_status
        with self._model_lock:
            if self._models_attempted:
                return self._model_status
            self._models_attempted = True
            os.makedirs(self.cache_path, exist_ok=True)
            try:
                from fastembed import ImageEmbedding, TextEmbedding
                t0 = time.time()
                self._clip_vision = ImageEmbedding(
                    model_name="Qdrant/clip-ViT-B-32-vision",
                    cache_dir=self.cache_path,
                )
                self._model_status["clip_vision"] = True
                logger.info("Loaded CLIP ViT-B/32 Vision ONNX in %.2fs", time.time() - t0)

                try:
                    t1 = time.time()
                    self._clip_text = TextEmbedding(
                        model_name="Qdrant/clip-ViT-B-32-text",
                        cache_dir=self.cache_path,
                    )
                    self._model_status["clip_text"] = True
                    # Pre-embed jewellery prompt bank
                    cat_texts = [p[1] for p in JEWELLERY_CATEGORY_PROMPTS]
                    style_texts = [p[1] for p in JEWELLERY_STYLE_PROMPTS]
                    cat_embs = [_l2_normalize(v) for v in self._clip_text.embed(cat_texts)]
                    style_embs = [_l2_normalize(v) for v in self._clip_text.embed(style_texts)]
                    self._cat_prompt_vecs = np.vstack(cat_embs).astype(np.float32)
                    self._style_prompt_vecs = np.vstack(style_embs).astype(np.float32)
                    logger.info("Loaded CLIP ViT-B/32 Text ONNX in %.2fs", time.time() - t1)
                except Exception as exc:
                    logger.warning("CLIP text model unavailable (optional): %s", exc)

                if self.enable_resnet:
                    try:
                        t2 = time.time()
                        self._resnet = ImageEmbedding(
                            model_name="Qdrant/resnet50-onnx",
                            cache_dir=self.cache_path,
                        )
                        self._model_status["resnet50"] = True
                        logger.info("Loaded ResNet50 ONNX in %.2fs", time.time() - t2)
                    except Exception as exc:
                        logger.warning("ResNet50 ONNX unavailable (falling back to CLIP+AKAZE+Color): %s", exc)
            except Exception as exc:
                self._model_status["error"] = str(exc)
                logger.warning("FastEmbed models unavailable; running perceptual+AKAZE+color engine: %s", exc)
        return self._model_status

    def get_status(self) -> Dict[str, Any]:
        st = dict(self._model_status)
        with self._idx_lock:
            st["indexed_images"] = len(self._rows)
            st["index_version"] = self._index_version
        return st

    def _embed_clip_pil(self, pil_img: Image.Image) -> Optional[np.ndarray]:
        self.ensure_models()
        if self._clip_vision is None:
            return None
        try:
            vec = next(self._clip_vision.embed([pil_img]))
            return _l2_normalize(vec)
        except Exception as exc:
            logger.warning("CLIP embed failed: %s", exc)
            return None

    def _embed_resnet_pil(self, pil_img: Image.Image) -> Optional[np.ndarray]:
        self.ensure_models()
        if self._resnet is None:
            return None
        try:
            vec = next(self._resnet.embed([pil_img]))
            return _l2_normalize(vec)
        except Exception as exc:
            logger.warning("ResNet embed failed: %s", exc)
            return None

    def embed_text(self, query_text: str) -> Optional[np.ndarray]:
        self.ensure_models()
        if self._clip_text is None or not query_text.strip():
            return None
        try:
            vec = next(self._clip_text.embed([query_text.strip()]))
            return _l2_normalize(vec)
        except Exception:
            return None

    def analyze_jewellery_tags(self, clip_vec: Optional[np.ndarray]) -> Dict[str, Any]:
        """Zero-shot CLIP jewellery classification -> auto-tags & smart web search phrase."""
        if clip_vec is None or self._cat_prompt_vecs is None:
            return {
                "primary_type": "gold jewellery design",
                "style_finish": "yellow gold",
                "tags": [],
                "suggested_query": "Indian gold jewellery design",
            }
        cat_scores = self._cat_prompt_vecs @ clip_vec
        top_cat_idx = np.argsort(-cat_scores)[:3]
        primary_type = JEWELLERY_CATEGORY_PROMPTS[int(top_cat_idx[0])][0]
        tags = [JEWELLERY_CATEGORY_PROMPTS[int(i)][0] for i in top_cat_idx[:2]]

        style_finish = "yellow gold"
        if self._style_prompt_vecs is not None:
            st_scores = self._style_prompt_vecs @ clip_vec
            top_st_idx = np.argsort(-st_scores)[:2]
            style_finish = JEWELLERY_STYLE_PROMPTS[int(top_st_idx[0])][0]
            if float(st_scores[int(top_st_idx[0])]) > 0.21:
                tags.append(style_finish)

        # Build clean human-readable query for internet discovery
        q_parts = []
        if style_finish and style_finish.split()[0].lower() not in primary_type.lower():
            q_parts.append(style_finish.split("/")[0].strip())
        q_parts.append(primary_type)
        q_parts.append("Indian jewellery design")
        suggested_query = " ".join(q_parts).strip()

        return {
            "primary_type": primary_type,
            "style_finish": style_finish,
            "tags": list(dict.fromkeys(tags)),
            "suggested_query": suggested_query,
        }

    def extract_all_features(
        self,
        pil_img: Image.Image,
        image_id: Optional[str] = None,
        save_akaze: bool = False,
    ) -> Dict[str, Any]:
        """Extract complete multi-stage visual fingerprint for indexing or searching."""
        crop_img = detect_foreground_crop(pil_img)
        phash, dhash, whash = compute_perceptual_hashes(pil_img)
        color_vec = compute_color_texture_descriptor(crop_img)
        clip_vec = self._embed_clip_pil(pil_img)
        clip_crop_vec = self._embed_clip_pil(crop_img)
        resnet_vec = self._embed_resnet_pil(crop_img)

        akaze_pts, akaze_descs = (
            extract_akaze_features(pil_img) if self.enable_akaze
            else (np.zeros((0, 2), dtype=np.float32), np.zeros((0, 61), dtype=np.uint8))
        )
        feature_rel = ""
        if save_akaze and image_id and akaze_descs.shape[0] > 0:
            feature_rel = f"features/{image_id}.npz"
            save_akaze_cache(self.feature_cache_dir / f"{image_id}.npz", akaze_pts, akaze_descs)

        analysis = self.analyze_jewellery_tags(clip_crop_vec if clip_crop_vec is not None else clip_vec)

        return {
            "phash": phash,
            "dhash": dhash,
            "whash": whash,
            "clip_vec": clip_vec,
            "clip_crop_vec": clip_crop_vec,
            "resnet_vec": resnet_vec,
            "color_vec": color_vec,
            "akaze_pts": akaze_pts,
            "akaze_descs": akaze_descs,
            "feature_path": feature_rel,
            "analysis": analysis,
        }

    def sync_index_from_db(self, conn, force: bool = False) -> int:
        """Reload vectorized in-memory index whenever DB index_version advances."""
        with conn.cursor() as cur:
            cur.execute("SELECT value FROM app_state WHERE key='index_meta'")
            row = cur.fetchone()
            db_version = int((row[0] or {}).get("version", 0)) if row and isinstance(row[0], dict) else 0

        with self._idx_lock:
            if not force and db_version == self._index_version and self._index_version >= 0:
                return len(self._rows)

        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    di.id, di.design_id, di.is_primary, di.thumb_path, di.stored_path,
                    di.sha256, di.phash, di.dhash, di.whash,
                    di.clip_vec, di.clip_crop_vec, di.resnet_vec, di.color_vec, di.feature_path,
                    d.category_id, d.subcategory_id, d.primary_carat, d.available_carats,
                    d.gross_weight_g, d.net_weight_g, d.metal_color, d.stock_status
                FROM design_images di
                JOIN designs d ON d.id = di.design_id
                ORDER BY di.created_at DESC
                """
            )
            fetched = cur.fetchall()

        rows: List[Dict[str, Any]] = []
        sha_map: Dict[str, List[int]] = {}
        n = len(fetched)
        phash_mat = np.zeros((n, 8), dtype=np.uint8)
        dhash_mat = np.zeros((n, 8), dtype=np.uint8)
        whash_mat = np.zeros((n, 8), dtype=np.uint8)
        clip_mat = np.zeros((n, 512), dtype=np.float32)
        clip_crop_mat = np.zeros((n, 512), dtype=np.float32)
        clip_valid = np.zeros((n,), dtype=bool)
        resnet_mat = np.zeros((n, 2048), dtype=np.float32)
        resnet_valid = np.zeros((n,), dtype=bool)
        color_mat = np.zeros((n, 128), dtype=np.float32)

        for idx, rec in enumerate(fetched):
            (
                img_id, design_id, is_primary, thumb_path, stored_path,
                sha256, phash, dhash, whash,
                c_raw, cc_raw, r_raw, col_raw, feat_path,
                cat_id, subcat_id, p_carat, avail_carats,
                gross_w, net_w, metal_color, stock_status,
            ) = rec

            rows.append({
                "image_id": img_id,
                "design_id": design_id,
                "is_primary": bool(is_primary),
                "thumb_path": thumb_path,
                "stored_path": stored_path,
                "sha256": sha256 or "",
                "feature_path": feat_path or "",
                "category_id": cat_id,
                "subcategory_id": subcat_id,
                "primary_carat": p_carat or "",
                "available_carats": avail_carats if isinstance(avail_carats, list) else [],
                "gross_weight_g": float(gross_w) if gross_w is not None else None,
                "net_weight_g": float(net_w) if net_w is not None else None,
                "metal_color": metal_color or "",
                "stock_status": stock_status or "",
            })
            if sha256:
                sha_map.setdefault(sha256, []).append(idx)
            phash_mat[idx] = hex_to_u8(phash)
            dhash_mat[idx] = hex_to_u8(dhash)
            whash_mat[idx] = hex_to_u8(whash)

            cv = bytes_to_vec(c_raw, 512)
            if cv is not None:
                clip_mat[idx] = cv
                clip_valid[idx] = True
                ccv = bytes_to_vec(cc_raw, 512)
                clip_crop_mat[idx] = ccv if ccv is not None else cv

            rv = bytes_to_vec(r_raw, 2048)
            if rv is not None:
                resnet_mat[idx] = rv
                resnet_valid[idx] = True

            colv = bytes_to_vec(col_raw, 128)
            if colv is not None:
                color_mat[idx] = colv

        with self._idx_lock:
            self._rows = rows
            self._sha_map = sha_map
            self._phash_mat = phash_mat
            self._dhash_mat = dhash_mat
            self._whash_mat = whash_mat
            self._clip_mat = clip_mat
            self._clip_crop_mat = clip_crop_mat
            self._clip_valid = clip_valid
            self._resnet_mat = resnet_mat
            self._resnet_valid = resnet_valid
            self._color_mat = color_mat
            self._index_version = db_version

        return n

    def search_image(
        self,
        raw_bytes: bytes,
        pil_img: Image.Image,
        sha256_hex: str,
        upload_root: Path,
        filters: Optional[Dict[str, Any]] = None,
        limit: int = 60,
        min_score: float = 42.0,
    ) -> Dict[str, Any]:
        """
        Execute 4-Stage Visual Search with Strict Preference #1 for Exact Matches.
        """
        t0 = time.time()
        filters = filters or {}
        qfeat = self.extract_all_features(pil_img, save_akaze=False)

        with self._idx_lock:
            n = len(self._rows)
            if n == 0:
                return {
                    "matches": [],
                    "exact_count": 0,
                    "high_count": 0,
                    "similar_count": 0,
                    "total_indexed": 0,
                    "suggest_internet_search": True,
                    "analysis": qfeat["analysis"],
                    "elapsed_ms": int((time.time() - t0) * 1000),
                }

            rows = list(self._rows)
            sha_exact_indices = set(self._sha_map.get(sha256_hex, []))
            phash_mat = self._phash_mat
            dhash_mat = self._dhash_mat
            whash_mat = self._whash_mat
            clip_mat = self._clip_mat
            clip_crop_mat = self._clip_crop_mat
            clip_valid = self._clip_valid
            resnet_mat = self._resnet_mat
            resnet_valid = self._resnet_valid
            color_mat = self._color_mat

        # Optional pre-filter mask (category, subcategory, carat, weight range)
        mask = np.ones(n, dtype=bool)
        cat_filter = str(filters.get("category_id") or "").strip()
        subcat_filter = str(filters.get("subcategory_id") or "").strip()
        carat_filter = str(filters.get("carat") or "").strip().upper()
        min_w = filters.get("min_weight")
        max_w = filters.get("max_weight")

        if cat_filter or subcat_filter or carat_filter or min_w is not None or max_w is not None:
            for i, r in enumerate(rows):
                if cat_filter and r["category_id"] != cat_filter:
                    mask[i] = False
                    continue
                if subcat_filter and r["subcategory_id"] != subcat_filter:
                    mask[i] = False
                    continue
                if carat_filter:
                    av = [str(c).upper() for c in (r["available_carats"] or [])]
                    if carat_filter != str(r["primary_carat"]).upper() and carat_filter not in av:
                        mask[i] = False
                        continue
                w_val = r["gross_weight_g"] if r["gross_weight_g"] is not None else r["net_weight_g"]
                if min_w is not None and (w_val is None or w_val < float(min_w)):
                    mask[i] = False
                    continue
                if max_w is not None and (w_val is None or w_val > float(max_w)):
                    mask[i] = False
                    continue

        valid_indices = np.where(mask)[0]
        if valid_indices.size == 0:
            return {
                "matches": [],
                "exact_count": 0,
                "high_count": 0,
                "similar_count": 0,
                "total_indexed": n,
                "suggest_internet_search": True,
                "analysis": qfeat["analysis"],
                "elapsed_ms": int((time.time() - t0) * 1000),
            }

        # Stage 2a: Vectorized Multi-Hash Hamming Distance (0..64)
        q_ph = hex_to_u8(qfeat["phash"])
        q_dh = hex_to_u8(qfeat["dhash"])
        q_wh = hex_to_u8(qfeat["whash"])
        ph_dist = _POPCOUNT_LUT[np.bitwise_xor(phash_mat, q_ph)].sum(axis=1).astype(np.float32)
        dh_dist = _POPCOUNT_LUT[np.bitwise_xor(dhash_mat, q_dh)].sum(axis=1).astype(np.float32)
        wh_dist = _POPCOUNT_LUT[np.bitwise_xor(whash_mat, q_wh)].sum(axis=1).astype(np.float32)
        hash_dist = 0.45 * ph_dist + 0.35 * dh_dist + 0.20 * wh_dist
        hash_sim = np.clip(1.0 - (hash_dist / 64.0), 0.0, 1.0)

        # Stage 3: Vectorized Deep Embeddings (CLIP full + crop, ResNet50)
        q_clip = qfeat["clip_vec"]
        q_clip_crop = qfeat["clip_crop_vec"]
        if q_clip is not None:
            s_ff = clip_mat @ q_clip
            s_cc = clip_crop_mat @ (q_clip_crop if q_clip_crop is not None else q_clip)
            s_fc = clip_mat @ (q_clip_crop if q_clip_crop is not None else q_clip)
            s_cf = clip_crop_mat @ q_clip
            clip_sim = np.maximum.reduce([s_ff, s_cc, 0.5 * (s_fc + s_cf)])
            clip_sim = np.clip(clip_sim, 0.0, 1.0)
        else:
            clip_sim = np.zeros(n, dtype=np.float32)

        q_resnet = qfeat["resnet_vec"]
        if q_resnet is not None:
            resnet_sim = np.clip(resnet_mat @ q_resnet, 0.0, 1.0)
        else:
            resnet_sim = np.zeros(n, dtype=np.float32)

        # Stage 4: Colour / Metal-Tone & Edge Texture Similarity
        color_sim = np.clip(color_mat @ qfeat["color_vec"], 0.0, 1.0)

        # Base Fused Visual Score (calibrated cleanly to 0..100 for intuitive jewellery similarity)
        has_clip = (q_clip is not None) & clip_valid
        has_resnet = (q_resnet is not None) & resnet_valid

        # Calibrate raw cosine similarities into human-meaningful 0..1 range
        # CLIP unrelated jewellery pairs sit ~0.50-0.65, similar ~0.76-0.90, identical ~0.95-1.0
        clip_cal = np.clip((clip_sim - 0.42) / 0.58, 0.0, 1.0)
        # ResNet50 unrelated sit ~0.25-0.45, similar ~0.58-0.82, identical ~0.90-1.0
        resnet_cal = np.clip((resnet_sim - 0.20) / 0.80, 0.0, 1.0)

        base_score = np.zeros(n, dtype=np.float32)
        for i in valid_indices:
            if has_clip[i] and has_resnet[i]:
                raw = 0.46 * clip_cal[i] + 0.34 * resnet_cal[i] + 0.12 * color_sim[i] + 0.08 * hash_sim[i]
            elif has_clip[i]:
                raw = 0.68 * clip_cal[i] + 0.18 * color_sim[i] + 0.14 * hash_sim[i]
            elif has_resnet[i]:
                raw = 0.64 * resnet_cal[i] + 0.20 * color_sim[i] + 0.16 * hash_sim[i]
            else:
                raw = 0.50 * hash_sim[i] + 0.50 * color_sim[i]
            base_score[i] = float(np.clip(raw * 100.0, 0.0, 99.0))

        # Select top candidates for Stage 2b OpenCV AKAZE + RANSAC Geometric Verification
        # Union of top base scores + top CLIP + top ResNet + closest perceptual hash
        cand_set = set(int(i) for i in sha_exact_indices if mask[i])
        if valid_indices.size > 0:
            v_base = base_score[valid_indices]
            top_b = valid_indices[np.argsort(-v_base)[:22]]
            top_h = valid_indices[np.argsort(hash_dist[valid_indices])[:10]]
            cand_set.update(int(i) for i in top_b)
            cand_set.update(int(i) for i in top_h)
            if q_clip is not None:
                top_c = valid_indices[np.argsort(-clip_sim[valid_indices])[:12]]
                cand_set.update(int(i) for i in top_c)

        akaze_results: Dict[int, Dict[str, Any]] = {}
        if self.enable_akaze and qfeat["akaze_descs"].shape[0] >= 12:
            # Verify up to 28 unique candidate images
            ordered_cands = sorted(cand_set, key=lambda idx: -base_score[idx])[:28]
            for idx in ordered_cands:
                if idx in sha_exact_indices:
                    continue
                fp = rows[idx]["feature_path"]
                if not fp:
                    continue
                full_fp = upload_root / fp
                c_pts, c_descs = load_akaze_cache(full_fp)
                if c_descs.shape[0] >= 12:
                    akaze_results[idx] = verify_akaze_geometry(
                        qfeat["akaze_pts"], qfeat["akaze_descs"], c_pts, c_descs
                    )

        # Tier Assignment & Strict Preference #1 Exact Match Promotion
        # Aggregate per design_id (keep highest-scoring image for each design)
        best_per_design: Dict[str, Dict[str, Any]] = {}

        for i in valid_indices:
            r = rows[i]
            b_score = float(base_score[i])
            hd = float(hash_dist[i])
            cs = float(clip_sim[i])
            rs = float(resnet_sim[i])
            geo = akaze_results.get(int(i), {"inliers": 0, "good_matches": 0, "inlier_ratio": 0.0, "geometric_ok": False})
            inliers = int(geo["inliers"])

            tier = "similar"
            tier_rank = 1
            reason = "Visually similar design"
            final_score = b_score

            # --- PREFERENCE #1: EXACT MATCH RULES ---
            if int(i) in sha_exact_indices:
                tier = "exact"
                tier_rank = 3
                final_score = 100.0
                reason = "Exact Original Catalog Photo"
            elif hd <= 6.0 and (not has_clip[i] or cs >= 0.87):
                tier = "exact"
                tier_rank = 3
                final_score = round(min(99.6, 97.0 + (6.0 - hd) * 0.42), 1)
                reason = "Exact Match (Re-encoded / WhatsApp Copy)"
            elif geo["geometric_ok"] and (
                (inliers >= 26 and (not has_clip[i] or cs >= 0.72))
                or (inliers >= 18 and (not has_clip[i] or cs >= 0.84))
                or (inliers >= 14 and hd <= 11.0)
            ):
                tier = "exact"
                tier_rank = 3
                final_score = round(min(99.4, 94.5 + min(inliers, 60) * 0.08), 1)
                reason = f"Exact Design Verified ({inliers} geometric keypoints)"
            elif has_clip[i] and cs >= 0.968 and ((has_resnet[i] and rs >= 0.90) or hd <= 10.0):
                tier = "exact"
                tier_rank = 3
                final_score = round(min(99.0, 95.0 + (cs - 0.968) * 120.0), 1)
                reason = "Exact Visual Design Match"
            else:
                # Boost score gently if partial geometric keypoint match exists
                if geo["geometric_ok"] and inliers >= 12:
                    final_score = min(93.5, final_score + min(12.0, inliers * 0.45))

                if final_score >= 76.0:
                    tier = "high"
                    tier_rank = 2
                    reason = "Very Close Design Match"
                elif final_score >= min_score:
                    tier = "similar"
                    tier_rank = 1
                    reason = "Visually Similar Style"
                else:
                    continue

            final_score = round(float(final_score), 1)
            did = r["design_id"]
            existing = best_per_design.get(did)
            cand_entry = {
                "design_id": did,
                "matched_image_id": r["image_id"],
                "matched_thumb_path": r["thumb_path"],
                "match_tier": tier,
                "tier_rank": tier_rank,
                "score": final_score,
                "reason": reason,
                "signals": {
                    "clip": round(cs * 100.0, 1) if has_clip[i] else None,
                    "resnet": round(rs * 100.0, 1) if has_resnet[i] else None,
                    "perceptual_dist": round(hd, 1),
                    "akaze_inliers": inliers,
                },
            }
            if existing is None or (cand_entry["tier_rank"], cand_entry["score"]) > (existing["tier_rank"], existing["score"]):
                best_per_design[did] = cand_entry

        ranked = sorted(
            best_per_design.values(),
            key=lambda x: (-x["tier_rank"], -x["score"]),
        )[:limit]

        exact_count = sum(1 for m in ranked if m["match_tier"] == "exact")
        high_count = sum(1 for m in ranked if m["match_tier"] == "high")
        similar_count = sum(1 for m in ranked if m["match_tier"] == "similar")
        top_score = ranked[0]["score"] if ranked else 0.0

        # Prompt user to search over internet when no exact or strong match exists
        suggest_internet = (exact_count == 0 and (len(ranked) == 0 or top_score < 74.0))

        return {
            "matches": ranked,
            "exact_count": exact_count,
            "high_count": high_count,
            "similar_count": similar_count,
            "total_indexed": n,
            "top_score": top_score,
            "suggest_internet_search": suggest_internet,
            "analysis": qfeat["analysis"],
            "elapsed_ms": int((time.time() - t0) * 1000),
        }

    def search_semantic_text(self, query_text: str, limit: int = 40) -> List[Tuple[str, float]]:
        """CLIP multimodal text-to-image search (e.g., 'antique temple gold bangle')."""
        tvec = self.embed_text(query_text)
        if tvec is None:
            return []
        with self._idx_lock:
            if not self._rows or self._clip_mat is None:
                return []
            scores = np.maximum(self._clip_mat @ tvec, self._clip_crop_mat @ tvec)
            valid = self._clip_valid
            rows = list(self._rows)

        best: Dict[str, float] = {}
        for i, r in enumerate(rows):
            if not valid[i]:
                continue
            sc = float(scores[i])
            if sc < 0.20:
                continue
            did = r["design_id"]
            if did not in best or sc > best[did]:
                best[did] = sc

        ordered = sorted(best.items(), key=lambda kv: -kv[1])[:limit]
        return [(did, round(min(99.0, max(10.0, (sc - 0.18) / 0.18 * 100.0)), 1)) for did, sc in ordered]

    def score_external_image_bytes(self, query_feat: Dict[str, Any], ext_bytes: bytes) -> Optional[float]:
        """Score an external internet candidate image visually against the uploaded query photo."""
        try:
            ext_img, _, _, _ = load_and_normalize_image(ext_bytes, max_edge=768)
            ef = self.extract_all_features(ext_img, save_akaze=False)
            scores = []
            if query_feat.get("clip_vec") is not None and ef.get("clip_vec") is not None:
                c1 = float(np.dot(query_feat["clip_vec"], ef["clip_vec"]))
                c2 = float(np.dot(query_feat["clip_crop_vec"], ef["clip_crop_vec"]))
                cs = max(c1, c2)
                scores.append(0.65 * float(np.clip((cs - 0.42) / 0.58, 0.0, 1.0)))
            if query_feat.get("resnet_vec") is not None and ef.get("resnet_vec") is not None:
                rs = float(np.dot(query_feat["resnet_vec"], ef["resnet_vec"]))
                scores.append(0.35 * float(np.clip((rs - 0.20) / 0.80, 0.0, 1.0)))
            if not scores:
                col_s = float(np.dot(query_feat["color_vec"], ef["color_vec"]))
                return round(float(np.clip(col_s * 100.0, 0.0, 99.0)), 1)
            total_w = (0.65 if query_feat.get("clip_vec") is not None else 0.0) + (
                0.35 if query_feat.get("resnet_vec") is not None else 0.0
            )
            return round(float(np.clip((sum(scores) / max(0.01, total_w)) * 100.0, 0.0, 99.0)), 1)
        except Exception:
            return None
