"""
Pre-downloads ONNX visual search models during Docker build so container startup
and first visual search are instantaneous (even on offline/restricted LANs).
"""
import os
import sys

CACHE_DIR = os.getenv("FASTEMBED_CACHE_PATH", "/app/model_cache")
os.makedirs(CACHE_DIR, exist_ok=True)


def main():
    from fastembed import ImageEmbedding, TextEmbedding

    models = [
        ("CLIP ViT-B/32 Vision", lambda: ImageEmbedding("Qdrant/clip-ViT-B-32-vision", cache_dir=CACHE_DIR)),
        ("CLIP ViT-B/32 Text", lambda: TextEmbedding("Qdrant/clip-ViT-B-32-text", cache_dir=CACHE_DIR)),
        ("ResNet50 ONNX", lambda: ImageEmbedding("Qdrant/resnet50-onnx", cache_dir=CACHE_DIR)),
    ]
    for label, loader in models:
        print(f"[warmup] Caching {label} into {CACHE_DIR}...", flush=True)
        try:
            loader()
            print(f"[warmup] Cached {label} OK.", flush=True)
        except Exception as exc:
            print(f"[warmup] Warning: could not pre-cache {label}: {exc}", file=sys.stderr, flush=True)


if __name__ == "__main__":
    main()
