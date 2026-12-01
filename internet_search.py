"""
Swarnshilp Internet Reverse-Image Search Engine.

Supports:
  1. SerpAPI Google Lens (exact_matches + visual_matches — best exact web photo matching!)
  2. Serper.dev Google Lens (fast JSON visual matches, generous free credits)
  3. SearchApi.io Google Lens (exact + visual matches)
  4. Microsoft Bing Visual Search API (direct binary upload — works without public image URL!)
  5. Built-in Zero-API-Key Visual Discovery Mode:
       Uses local CLIP zero-shot jewellery classifier -> fetches live web jewellery photos
       -> visually re-ranks every candidate with local CLIP+ResNet50+Color against the uploaded photo!
  6. Direct One-Tap External Visual Search Links (Google Lens, Bing Visual, Yandex, Pinterest)
"""

import base64
import concurrent.futures
import io
import ipaddress
import logging
import socket
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

import requests
from PIL import Image

logger = logging.getLogger("swarnshilp.internet")

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def is_safe_public_url(url: str) -> bool:
    """Block SSRF against loopback, LAN, link-local, and cloud metadata addresses."""
    try:
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return False
        host = parsed.hostname
        if not host:
            return False
        if host.lower() in ("localhost", "localhost.localdomain"):
            return False
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
        for info in infos:
            ip_str = info[4][0]
            ip_obj = ipaddress.ip_address(ip_str)
            if (
                ip_obj.is_private
                or ip_obj.is_loopback
                or ip_obj.is_link_local
                or ip_obj.is_multicast
                or ip_obj.is_reserved
                or ip_obj.is_unspecified
            ):
                return False
        return True
    except Exception:
        return False


def fetch_remote_image_safely(url: str, max_bytes: int = 10 * 1024 * 1024, timeout: int = 8) -> Tuple[Optional[bytes], str]:
    """Download an image from a verified public HTTP(S) URL safely."""
    if not is_safe_public_url(url):
        return None, ""
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": USER_AGENT, "Accept": "image/*,*/*;q=0.8"},
            timeout=timeout,
            stream=True,
            allow_redirects=True,
        )
        if resp.status_code != 200:
            return None, ""
        # Re-check final redirected URL
        if resp.url and resp.url != url and not is_safe_public_url(resp.url):
            return None, ""
        ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        chunks = []
        total = 0
        for chunk in resp.iter_content(chunk_size=32768):
            if not chunk:
                continue
            total += len(chunk)
            if total > max_bytes:
                return None, ""
            chunks.append(chunk)
        data = b"".join(chunks)
        if len(data) < 256:
            return None, ""
        return data, ctype or "image/jpeg"
    except Exception:
        return None, ""


def prepare_jpeg_for_lens(pil_img: Image.Image, max_edge: int = 1024, quality: int = 86) -> bytes:
    img = pil_img.copy()
    if max(img.size) > max_edge:
        img.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=True)
    return buf.getvalue()


def upload_ephemeral_image(jpeg_bytes: bytes, config: Dict[str, Any], local_public_url: str = "") -> Tuple[str, str]:
    """
    Obtain a temporary public HTTPS image URL so Google Lens APIs can inspect the query photo.
    Order of preference:
      1. Server's own PUBLIC_BASE_URL signed short-lived link (stays on user's server!)
      2. ImgBB API with 5-minute auto-expiration (if IMGBB_API_KEY configured)
      3. Litterbox 1-hour ephemeral anonymous upload (if allow_ephemeral_upload is True)
    Returns (public_url, method_used).
    """
    if local_public_url:
        return local_public_url, "self_public_url"

    imgbb_key = str(config.get("imgbb_api_key") or "").strip()
    if imgbb_key:
        try:
            b64 = base64.b64encode(jpeg_bytes).decode("ascii")
            resp = requests.post(
                "https://api.imgbb.com/1/upload",
                data={"key": imgbb_key, "image": b64, "expiration": "300"},
                timeout=15,
            )
            if resp.ok:
                j = resp.json()
                u = (j.get("data") or {}).get("url") or (j.get("data") or {}).get("display_url")
                if u:
                    return u, "imgbb_5min"
        except Exception as exc:
            logger.warning("ImgBB ephemeral upload failed: %s", exc)

    if config.get("allow_ephemeral_upload", True):
        try:
            resp = requests.post(
                "https://litterbox.catbox.moe/resources/internals/api.php",
                data={"reqtype": "fileupload", "time": "1h"},
                files={"fileToUpload": ("query.jpg", jpeg_bytes, "image/jpeg")},
                headers={"User-Agent": USER_AGENT},
                timeout=18,
            )
            text = (resp.text or "").strip()
            if resp.ok and text.startswith("https://"):
                return text, "litterbox_1h"
        except Exception as exc:
            logger.warning("Litterbox ephemeral upload failed: %s", exc)

        # Secondary ephemeral fallback: tmpfiles.org (60-minute auto-delete)
        try:
            resp = requests.post(
                "https://tmpfiles.org/api/v1/upload",
                files={"file": ("query.jpg", jpeg_bytes, "image/jpeg")},
                headers={"User-Agent": USER_AGENT},
                timeout=18,
            )
            if resp.ok:
                raw_url = (resp.json().get("data") or {}).get("url", "")
                if raw_url.startswith("http"):
                    direct = raw_url.replace("tmpfiles.org/", "tmpfiles.org/dl/", 1).replace("http://", "https://", 1)
                    return direct, "tmpfiles_1h"
        except Exception as exc:
            logger.warning("tmpfiles ephemeral upload failed: %s", exc)

    return "", ""


def _normalize_item(item: Dict[str, Any], tier: str = "visual", provider: str = "") -> Optional[Dict[str, Any]]:
    img_url = str(
        item.get("image")
        or item.get("thumbnail")
        or item.get("imageUrl")
        or item.get("thumbnailUrl")
        or item.get("contentUrl")
        or ""
    ).strip()
    page_url = str(item.get("link") or item.get("url") or item.get("hostPageUrl") or img_url).strip()
    if not img_url and not page_url:
        return None

    price_raw = item.get("price")
    price_str = ""
    if isinstance(price_raw, dict):
        val = price_raw.get("value") or price_raw.get("extracted_value") or ""
        cur = price_raw.get("currency") or ""
        price_str = f"{cur}{val}".strip() if cur and not str(val).startswith(str(cur)) else str(val).strip()
    elif isinstance(price_raw, str):
        price_str = price_raw.strip()

    source = str(item.get("source") or item.get("domain") or "").strip()
    if not source and page_url:
        try:
            source = urllib.parse.urlparse(page_url).hostname or ""
            source = source.removeprefix("www.")
        except Exception:
            source = ""

    return {
        "title": str(item.get("title") or item.get("name") or "Matching Jewellery Design").strip()[:180],
        "image_url": img_url,
        "thumbnail_url": str(item.get("thumbnail") or item.get("thumbnailUrl") or img_url).strip(),
        "page_url": page_url,
        "source": source,
        "price": price_str,
        "match_tier": tier,  # "exact" or "visual"
        "visual_score": None,
        "provider": provider,
    }


def _search_serpapi(image_url: str, api_key: str, gl: str = "in") -> Dict[str, Any]:
    exact_items: List[Dict[str, Any]] = []
    visual_items: List[Dict[str, Any]] = []
    seen = set()

    # 1. Exact matches first (Preference #1)
    try:
        r_ex = requests.get(
            "https://serpapi.com/search.json",
            params={"engine": "google_lens", "type": "exact_matches", "url": image_url, "country": gl, "hl": "en", "api_key": api_key},
            timeout=25,
        )
        if r_ex.ok:
            data = r_ex.json()
            for raw in data.get("exact_matches") or data.get("visual_matches") or []:
                norm = _normalize_item(raw, tier="exact", provider="SerpAPI Google Lens")
                if norm and norm["image_url"] not in seen:
                    seen.add(norm["image_url"])
                    exact_items.append(norm)
    except Exception as exc:
        logger.warning("SerpAPI exact_matches call failed: %s", exc)

    # 2. Visual matches
    r_vis = requests.get(
        "https://serpapi.com/search.json",
        params={"engine": "google_lens", "type": "visual_matches", "url": image_url, "country": gl, "hl": "en", "api_key": api_key},
        timeout=25,
    )
    if not r_vis.ok:
        raise RuntimeError(f"SerpAPI error ({r_vis.status_code}): {r_vis.text[:200]}")
    data_vis = r_vis.json()
    if data_vis.get("error"):
        raise RuntimeError(str(data_vis["error"]))
    for raw in data_vis.get("visual_matches") or []:
        norm = _normalize_item(raw, tier="visual", provider="SerpAPI Google Lens")
        if norm and norm["image_url"] not in seen:
            seen.add(norm["image_url"])
            visual_items.append(norm)

    return {"exact_matches": exact_items, "visual_matches": visual_items, "provider": "SerpAPI Google Lens"}


def _search_serper(image_url: str, api_key: str, gl: str = "in") -> Dict[str, Any]:
    resp = requests.post(
        "https://google.serper.dev/lens",
        headers={"X-API-KEY": api_key, "Content-Type": "application/json"},
        json={"url": image_url, "gl": gl, "hl": "en"},
        timeout=25,
    )
    if not resp.ok:
        raise RuntimeError(f"Serper.dev Lens error ({resp.status_code}): {resp.text[:200]}")
    data = resp.json()
    visual_items = []
    seen = set()
    for raw in data.get("organic") or data.get("visual_matches") or data.get("visualMatches") or []:
        norm = _normalize_item(raw, tier="visual", provider="Serper Google Lens")
        if norm and norm["image_url"] not in seen:
            seen.add(norm["image_url"])
            visual_items.append(norm)
    return {"exact_matches": [], "visual_matches": visual_items, "provider": "Serper Google Lens"}


def _search_searchapi(image_url: str, api_key: str, gl: str = "in") -> Dict[str, Any]:
    exact_items: List[Dict[str, Any]] = []
    visual_items: List[Dict[str, Any]] = []
    seen = set()

    for stype, tier in (("exact_matches", "exact"), ("visual_matches", "visual")):
        resp = requests.get(
            "https://www.searchapi.io/api/v1/search",
            params={"engine": "google_lens", "search_type": stype, "url": image_url, "country": gl, "hl": "en", "api_key": api_key},
            timeout=25,
        )
        if not resp.ok:
            if stype == "visual_matches" and not exact_items:
                raise RuntimeError(f"SearchApi error ({resp.status_code}): {resp.text[:200]}")
            continue
        data = resp.json()
        key = "exact_matches" if stype == "exact_matches" else "visual_matches"
        for raw in data.get(key) or []:
            norm = _normalize_item(raw, tier=tier, provider="SearchApi Google Lens")
            if norm and norm["image_url"] not in seen:
                seen.add(norm["image_url"])
                (exact_items if tier == "exact" else visual_items).append(norm)

    return {"exact_matches": exact_items, "visual_matches": visual_items, "provider": "SearchApi Google Lens"}


def _search_bing_visual(jpeg_bytes: bytes, api_key: str) -> Dict[str, Any]:
    resp = requests.post(
        "https://api.bing.microsoft.com/v7.0/images/visualsearch",
        headers={"Ocp-Apim-Subscription-Key": api_key},
        files={"image": ("jewellery.jpg", jpeg_bytes, "image/jpeg")},
        timeout=25,
    )
    if not resp.ok:
        raise RuntimeError(f"Bing Visual Search error ({resp.status_code}): {resp.text[:200]}")
    data = resp.json()
    exact_items: List[Dict[str, Any]] = []
    visual_items: List[Dict[str, Any]] = []
    seen = set()

    for tag in data.get("tags") or []:
        for action in tag.get("actions") or []:
            atype = str(action.get("actionType") or "")
            items = ((action.get("data") or {}).get("value")) or []
            tier = "exact" if atype in ("PagesIncluding",) else "visual"
            if atype in ("PagesIncluding", "VisualSearch", "ProductVisualSearch"):
                for raw in items:
                    norm = _normalize_item(raw, tier=tier, provider="Bing Visual Search")
                    if norm and norm["image_url"] not in seen:
                        seen.add(norm["image_url"])
                        (exact_items if tier == "exact" else visual_items).append(norm)

    return {"exact_matches": exact_items, "visual_matches": visual_items, "provider": "Bing Visual Search"}


def _search_free_visual_discovery(
    query_text: str,
    visual_engine: Any,
    query_feat: Dict[str, Any],
    max_candidates: int = 24,
) -> Dict[str, Any]:
    """
    Zero-API-Key Visual Web Discovery:
    Uses CLIP-detected jewellery style phrase -> fetches live web jewellery photos
    -> downloads & visually re-ranks them using our local AI engine (CLIP + ResNet50)
    against the user's exact uploaded photo!
    """
    raw_items: List[Dict[str, Any]] = []
    try:
        try:
            from ddgs import DDGS
        except ImportError:
            from duckduckgo_search import DDGS
        with DDGS() as ddgs:
            results = list(ddgs.images(query_text, region="in-en", safesearch="moderate", max_results=max_candidates))
        for r in results:
            norm = _normalize_item(
                {
                    "title": r.get("title"),
                    "image": r.get("image"),
                    "thumbnail": r.get("thumbnail") or r.get("image"),
                    "link": r.get("url") or r.get("image"),
                    "source": r.get("source"),
                },
                tier="visual",
                provider="AI Visual Web Discovery",
            )
            if norm:
                raw_items.append(norm)
    except Exception as exc:
        logger.warning("Free web discovery search failed: %s", exc)
        return {
            "exact_matches": [],
            "visual_matches": [],
            "provider": "AI Visual Web Discovery",
            "warning": f"Live web discovery could not reach external search ({exc}). Use the one-tap Google Lens / Bing / Yandex buttons below or add a free Serper/SerpAPI key in Settings.",
        }

    # Concurrently fetch thumbnails & compute real visual similarity against uploaded jewellery!
    def _score_one(item: Dict[str, Any]) -> Dict[str, Any]:
        target_u = item["thumbnail_url"] or item["image_url"]
        img_bytes, _ = fetch_remote_image_safely(target_u, max_bytes=4 * 1024 * 1024, timeout=5)
        if img_bytes and visual_engine is not None:
            sc = visual_engine.score_external_image_bytes(query_feat, img_bytes)
            item["visual_score"] = sc
            if sc is not None and sc >= 88.0:
                item["match_tier"] = "exact"
        return item

    scored: List[Dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        futs = [pool.submit(_score_one, it) for it in raw_items[:20]]
        for f in concurrent.futures.as_completed(futs):
            try:
                scored.append(f.result())
            except Exception:
                pass

    scored.sort(key=lambda x: (x["visual_score"] is None, -(x["visual_score"] or 0.0)))
    exact = [x for x in scored if x["match_tier"] == "exact"]
    visual = [x for x in scored if x["match_tier"] != "exact"]
    return {
        "exact_matches": exact,
        "visual_matches": visual,
        "provider": "AI Visual Web Discovery (CLIP + Re-Ranked)",
    }


def build_external_engine_links(public_image_url: str, suggested_query: str) -> List[Dict[str, str]]:
    """Generate direct one-tap external reverse-image search URLs."""
    links = []
    if public_image_url:
        enc = urllib.parse.quote(public_image_url, safe="")
        links.append({
            "name": "Google Lens (Exact Image)",
            "url": f"https://lens.google.com/uploadbyurl?url={enc}",
            "mode": "image",
        })
        links.append({
            "name": "Bing Visual Search",
            "url": f"https://www.bing.com/images/search?view=detailv2&iss=sbi&form=SBIVSP&q=imgurl:{enc}",
            "mode": "image",
        })
        links.append({
            "name": "Yandex Visual Match",
            "url": f"https://yandex.com/images/search?rpt=imageview&url={enc}",
            "mode": "image",
        })
    else:
        links.append({
            "name": "Google Lens",
            "url": "https://lens.google.com/",
            "mode": "manual",
        })
        links.append({
            "name": "Bing Visual Search",
            "url": "https://www.bing.com/visualsearch",
            "mode": "manual",
        })

    if suggested_query:
        q = urllib.parse.quote_plus(suggested_query)
        links.append({
            "name": "Google Images",
            "url": f"https://www.google.com/search?tbm=isch&q={q}",
            "mode": "query",
        })
        links.append({
            "name": "Pinterest Jewellery",
            "url": f"https://www.pinterest.com/search/pins/?q={q}",
            "mode": "query",
        })
    return links


def run_internet_visual_search(
    pil_img: Image.Image,
    visual_engine: Any,
    config: Dict[str, Any],
    local_public_url: str = "",
    custom_query: str = "",
    preferred_provider: str = "",
) -> Dict[str, Any]:
    """
    Unified Internet Reverse-Image Search orchestrator.
    Automatically picks the strongest configured exact visual search provider,
    falls back cleanly to built-in AI Visual Web Discovery, and always returns
    one-tap Google Lens / Bing / Yandex visual links!
    """
    jpeg_bytes = prepare_jpeg_for_lens(pil_img)
    qfeat = visual_engine.extract_all_features(pil_img, save_akaze=False)
    analysis = qfeat["analysis"]
    effective_query = (custom_query or "").strip() or analysis.get("suggested_query") or "Indian gold jewellery design"

    gl = str(config.get("country_gl") or "in").strip().lower() or "in"
    pref = (preferred_provider or config.get("provider") or "auto").strip().lower()
    serpapi_key = str(config.get("serpapi_api_key") or "").strip()
    serper_key = str(config.get("serper_api_key") or "").strip()
    searchapi_key = str(config.get("searchapi_api_key") or "").strip()
    bing_key = str(config.get("bing_visual_search_key") or "").strip()

    # Determine provider order
    order: List[str] = []
    if pref != "auto" and pref in ("serpapi", "serper", "searchapi", "bing", "free_visual"):
        order.append(pref)
    for cand in ("serpapi", "searchapi", "serper", "bing", "free_visual"):
        if cand not in order:
            order.append(cand)

    public_url = ""
    host_method = ""
    lens_providers_need_url = {"serpapi", "serper", "searchapi"}

    result: Optional[Dict[str, Any]] = None
    errors: List[str] = []

    for prov in order:
        try:
            if prov == "serpapi" and serpapi_key:
                if not public_url:
                    public_url, host_method = upload_ephemeral_image(jpeg_bytes, config, local_public_url)
                if not public_url:
                    errors.append("SerpAPI needs a temporary public image URL (enable ephemeral upload or set PUBLIC_BASE_URL/ImgBB key).")
                    continue
                result = _search_serpapi(public_url, serpapi_key, gl=gl)
                break
            elif prov == "searchapi" and searchapi_key:
                if not public_url:
                    public_url, host_method = upload_ephemeral_image(jpeg_bytes, config, local_public_url)
                if not public_url:
                    errors.append("SearchApi needs a temporary public image URL.")
                    continue
                result = _search_searchapi(public_url, searchapi_key, gl=gl)
                break
            elif prov == "serper" and serper_key:
                if not public_url:
                    public_url, host_method = upload_ephemeral_image(jpeg_bytes, config, local_public_url)
                if not public_url:
                    errors.append("Serper.dev Lens needs a temporary public image URL.")
                    continue
                result = _search_serper(public_url, serper_key, gl=gl)
                break
            elif prov == "bing" and bing_key:
                result = _search_bing_visual(jpeg_bytes, bing_key)
                break
            elif prov == "free_visual":
                # Also try preparing an ephemeral URL so one-tap Google Lens / Yandex buttons open directly with the image!
                if not public_url and config.get("allow_ephemeral_upload", True):
                    public_url, host_method = upload_ephemeral_image(jpeg_bytes, config, local_public_url)
                result = _search_free_visual_discovery(effective_query, visual_engine, qfeat)
                break
        except Exception as exc:
            logger.warning("Internet search provider %s failed: %s", prov, exc)
            errors.append(f"{prov}: {exc}")

    if result is None:
        result = {"exact_matches": [], "visual_matches": [], "provider": "Direct Visual Links"}

    # Visually score Lens results with our local AI engine when fast & helpful (top 12)
    if result.get("provider", "").endswith("Lens") or result.get("provider") == "Bing Visual Search":
        all_lens = (result.get("exact_matches") or [])[:8] + (result.get("visual_matches") or [])[:12]

        def _score_lens(item: Dict[str, Any]) -> None:
            img_b, _ = fetch_remote_image_safely(item["thumbnail_url"] or item["image_url"], max_bytes=3 * 1024 * 1024, timeout=4)
            if img_b:
                item["visual_score"] = visual_engine.score_external_image_bytes(qfeat, img_b)

        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(_score_lens, all_lens))

    has_exact_api = bool(serpapi_key or serper_key or searchapi_key or bing_key)
    notice = result.get("warning") or ""
    if not has_exact_api and not notice:
        notice = (
            "Running in Built-In Free AI Visual Discovery mode (no API key needed). "
            "For 100% live Google Lens exact reverse-image matching across the web, add a free Serper.dev or SerpAPI key in Settings → Internet Visual Search, or tap Google Lens below."
        )

    return {
        "provider": result.get("provider", ""),
        "exact_api_configured": has_exact_api,
        "detected_style": analysis.get("primary_type", ""),
        "detected_finish": analysis.get("style_finish", ""),
        "query_used": effective_query,
        "exact_matches": result.get("exact_matches", []),
        "visual_matches": result.get("visual_matches", []),
        "external_links": build_external_engine_links(public_url, effective_query),
        "ephemeral_host_used": host_method,
        "notice": notice,
        "errors": errors,
    }
