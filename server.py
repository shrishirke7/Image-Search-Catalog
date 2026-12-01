"""
Swarnshilp Jewellery Visual Catalog & AI Design Finder — Production Backend.

Features:
  - PostgreSQL + Gunicorn + Nginx Docker architecture
  - First-run Setup Wizard + Role-Based Accounts (Administrator, Catalog Manager, Sales)
  - Dynamic Categories -> Subcategories (Sub-styles) -> Jewellery Designs with complete parameters
  - Multi-stage AI Visual Item Search (Preference #1 Exact Match -> High -> Similar Designs)
  - Internet Reverse-Image Search (SerpAPI/Serper/SearchApi Google Lens, Bing Visual, Built-in AI Web Discovery)
  - Bulk Photo Ingestion, 1-Click Import from Internet, CSV Export, Atomic Backup & Restore
  - Android & iOS PWA Support + LAN Root CA Certificate Download
"""

import base64
import csv
import hashlib
import hmac
import io
import json
import logging
import mimetypes
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.parse
import uuid
from datetime import datetime, timedelta, timezone
from functools import wraps
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import psycopg
from PIL import Image
from cryptography.fernet import Fernet, InvalidToken
from flask import Flask, Response, abort, jsonify, redirect, request, send_file, send_from_directory, session
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

from internet_search import fetch_remote_image_safely, run_internet_visual_search
from visual_engine import (
    VisualEngine,
    load_and_normalize_image,
    make_thumbnail_bytes,
    vec_to_bytes,
)

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("swarnshilp.server")

ROOT = Path(__file__).resolve().parent
UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", ROOT / "uploads"))
ORIGINALS_DIR = UPLOAD_DIR / "originals"
THUMBS_DIR = UPLOAD_DIR / "thumbs"
FEATURES_DIR = UPLOAD_DIR / "features"
TEMP_LENS_DIR = UPLOAD_DIR / "temp_lens"
HISTORY_THUMBS_DIR = UPLOAD_DIR / "history_thumbs"
BRAND_DIR = UPLOAD_DIR / "branding"
BACKUP_DIR = Path(os.getenv("BACKUP_DIR", "/backups"))
RESTORE_LOCK_PATH = Path("/tmp/swarnshilp-restore-in-progress")

for d in (UPLOAD_DIR, ORIGINALS_DIR, THUMBS_DIR, FEATURES_DIR, TEMP_LENS_DIR, HISTORY_THUMBS_DIR, BRAND_DIR):
    d.mkdir(parents=True, exist_ok=True)

APP_SECRET = os.getenv("APP_SECRET", "")
if len(APP_SECRET) < 32:
    raise RuntimeError("APP_SECRET must be set to a random secret of at least 32 characters")

DATABASE_URL = os.environ["DATABASE_URL"]
SESSION_IDLE_MINUTES = max(15, int(os.getenv("SESSION_IDLE_MINUTES", "720")))
SESSION_MAX_HOURS = max(1, int(os.getenv("SESSION_MAX_HOURS", "168")))  # 7 days for mobile PWA convenience

app = Flask(__name__, static_folder=None)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
app.secret_key = APP_SECRET
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=os.getenv("COOKIE_SECURE", "false").lower() == "true",
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_REFRESH_EACH_REQUEST=False,
    MAX_CONTENT_LENGTH=128 * 1024 * 1024,
    PERMANENT_SESSION_LIFETIME=timedelta(hours=SESSION_MAX_HOURS),
)

visual_engine = VisualEngine(FEATURES_DIR)

RECOVERY_QUESTIONS = ("Favourite gemstone or metal", "Favourite city", "Favourite food")
LOGIN_DUMMY_HASH = generate_password_hash("dummy-login-password-constant-time")
RECOVERY_DUMMY_HASH = generate_password_hash("dummy-recovery-answer-constant-time")

DEFAULT_SEED_CATALOG = [
    {
        "name": "Chains",
        "code_prefix": "CH",
        "icon": "⛓",
        "description": "Gold chains across hand-made, machine-made, hollow, and Indo-Italian styles",
        "subcategories": [
            ("Nawabi Chain", "NAW"),
            ("Indo-Italian Chain", "IND"),
            ("Lotus Chain", "LOT"),
            ("Rope Chain", "ROP"),
            ("Box Chain", "BOX"),
            ("Figaro Chain", "FIG"),
            ("Franco Chain", "FRN"),
            ("Machine Chain", "MCH"),
            ("Hollow / Popcorn", "HLW"),
            ("Hand-Made Classic", "HMD"),
        ],
    },
    {
        "name": "Kada",
        "code_prefix": "KD",
        "icon": "◎",
        "description": "Solid, pipe, screw-lock, CNC, and antique nakshi gold kadas",
        "subcategories": [
            ("Gents Solid Kada", "GSL"),
            ("Ladies Designer Kada", "LDS"),
            ("CNC Diamond Cut Kada", "CNC"),
            ("Antique Nakshi Kada", "ANT"),
            ("Screw Lock Kada", "SCR"),
            ("Hollow Pipe Kada", "PIP"),
        ],
    },
    {
        "name": "Bangle",
        "code_prefix": "BG",
        "icon": "◯",
        "description": "Daily wear, bridal, temple, meenakari, and diamond/CZ bangles",
        "subcategories": [
            ("Daily Wear Bangle", "DLY"),
            ("CNC / Laser Cut", "CNC"),
            ("Antique Temple", "TMP"),
            ("Meenakari Enamel", "MNK"),
            ("Diamond / CZ Studded", "DMD"),
            ("Patla / Chudi Set", "PTL"),
        ],
    },
    {
        "name": "Rings",
        "code_prefix": "RG",
        "icon": "◇",
        "description": "Casting, solitaire, cocktail, couple bands, and gents rings",
        "subcategories": [
            ("Gents Casting Ring", "GNT"),
            ("Ladies Fancy Ring", "LDY"),
            ("Solitaire / Engagement", "SOL"),
            ("Couple Band", "CPL"),
            ("Signet / Gemstone", "SGN"),
        ],
    },
    {
        "name": "Mangalsutra",
        "code_prefix": "MS",
        "icon": "❖",
        "description": "Short modern, long traditional, vati, and diamond pendant mangalsutras",
        "subcategories": [
            ("Short Daily Wear MS", "SHT"),
            ("Long Traditional MS", "LNG"),
            ("Vati Mangalsutra", "VAT"),
            ("Diamond Pendant MS", "DMD"),
            ("Fancy Designer MS", "FNC"),
        ],
    },
    {
        "name": "Necklace & Sets",
        "code_prefix": "NK",
        "icon": "✧",
        "description": "Bridal haar, chokers, antique temple sets, and lightweight necklaces",
        "subcategories": [
            ("Bridal Haar", "BRD"),
            ("Choker Set", "CHK"),
            ("Antique Temple Set", "TMP"),
            ("Lightweight Fancy", "LWT"),
        ],
    },
    {
        "name": "Earrings",
        "code_prefix": "ER",
        "icon": "✦",
        "description": "Jhumkas, studs, chandbalis, balis, and drops",
        "subcategories": [
            ("Jhumka", "JHM"),
            ("Studs / Tops", "STD"),
            ("Chandbali", "CHB"),
            ("Bali / Hoops", "BAL"),
            ("Sui-Dhaga / Drops", "DRP"),
        ],
    },
    {
        "name": "Bracelets",
        "code_prefix": "BR",
        "icon": "◈",
        "description": "Gents lucky bracelets, ladies tennis bracelets, and fancy links",
        "subcategories": [
            ("Gents Lucky Bracelet", "LCK"),
            ("Ladies Fancy Bracelet", "LDY"),
            ("Tennis / Diamond", "TNS"),
            ("Hollow Link", "HLW"),
        ],
    },
]

_REINDEX_LOCK = threading.Lock()
_REINDEX_STATE: Dict[str, Any] = {
    "running": False,
    "processed": 0,
    "total": 0,
    "errors": 0,
    "started_at": None,
    "finished_at": None,
    "message": "Idle",
}


# ---------------------------------------------------------------------------
# Crypto & DB Helpers
# ---------------------------------------------------------------------------

def _fernet() -> Fernet:
    key_bytes = hashlib.sha256((APP_SECRET + "|swarnshilp-fernet-v1").encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(key_bytes))


def encrypt_secret(plain: str) -> str:
    if not plain:
        return ""
    return "enc:" + _fernet().encrypt(plain.encode("utf-8")).decode("ascii")


def decrypt_secret(val: str) -> str:
    if not val:
        return ""
    if not val.startswith("enc:"):
        return val
    try:
        return _fernet().decrypt(val[4:].encode("ascii")).decode("utf-8")
    except InvalidToken:
        return ""


def mask_secret(val: str) -> str:
    plain = decrypt_secret(val)
    if not plain:
        return ""
    if len(plain) <= 6:
        return "••••••"
    return plain[:3] + "••••••••" + plain[-3:]


def sign_token(payload: str) -> str:
    return hmac.new(APP_SECRET.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()[:32]


def db():
    return psycopg.connect(DATABASE_URL, connect_timeout=10)


def slugify(text: str, fallback: str = "item") -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(text or "").strip().lower()).strip("-")[:60]
    return s or fallback


def get_client_ip() -> str:
    fwd = (request.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
    return fwd or (request.remote_addr or "127.0.0.1")


def bump_index_version(conn) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT value FROM app_state WHERE key='index_meta' FOR UPDATE")
        row = cur.fetchone()
        meta = dict(row[0]) if row and isinstance(row[0], dict) else {}
        meta["version"] = int(meta.get("version", 0)) + 1
        meta["updated_at"] = datetime.now(timezone.utc).isoformat()
        cur.execute(
            """
            INSERT INTO app_state(key, value, updated_at) VALUES('index_meta', %s::jsonb, now())
            ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value, updated_at=now()
            """,
            (json.dumps(meta),),
        )
        return meta["version"]


def get_app_state(conn, key: str, default: Any = None) -> Any:
    with conn.cursor() as cur:
        cur.execute("SELECT value FROM app_state WHERE key=%s", (key,))
        row = cur.fetchone()
        return row[0] if row else (default if default is not None else {})


def set_app_state(conn, key: str, val: Any) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO app_state(key, value, updated_at) VALUES(%s, %s::jsonb, now())
            ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value, updated_at=now()
            """,
            (key, json.dumps(val)),
        )


def init_db() -> None:
    schema_sql = (ROOT / "schema.sql").read_text(encoding="utf-8")
    for attempt in range(20):
        try:
            with db() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT pg_advisory_lock(77190421)")
                    try:
                        cur.execute(schema_sql)
                        conn.commit()
                    finally:
                        cur.execute("SELECT pg_advisory_unlock(77190421)")
                visual_engine.sync_index_from_db(conn, force=True)
            logger.info("Database schema initialized & visual index synced.")
            return
        except Exception as exc:
            logger.warning("Waiting for PostgreSQL (attempt %d/20): %s", attempt + 1, exc)
            time.sleep(1.5)
    raise RuntimeError("Could not initialize PostgreSQL database after 20 attempts")


def seed_default_categories(conn) -> None:
    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM categories")
        if cur.fetchone()[0] > 0:
            return
        for idx, cat in enumerate(DEFAULT_SEED_CATALOG):
            cid = f"cat_{uuid.uuid4().hex[:10]}"
            cur.execute(
                """
                INSERT INTO categories(id, name, slug, code_prefix, icon, description, sort_order)
                VALUES(%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT(slug) DO NOTHING
                """,
                (cid, cat["name"], slugify(cat["name"]), cat["code_prefix"], cat["icon"], cat["description"], idx * 10),
            )
            for sidx, (sname, sprefix) in enumerate(cat["subcategories"]):
                sid = f"sub_{uuid.uuid4().hex[:10]}"
                cur.execute(
                    """
                    INSERT INTO subcategories(id, category_id, name, slug, code_prefix, sort_order)
                    VALUES(%s, %s, %s, %s, %s, %s)
                    ON CONFLICT(category_id, slug) DO NOTHING
                    """,
                    (sid, cid, sname, slugify(sname), sprefix, sidx * 10),
                )


def is_configured(conn) -> bool:
    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM users WHERE role='Administrator' AND enabled=true")
        return cur.fetchone()[0] > 0


def get_company_settings(conn) -> Dict[str, Any]:
    raw = get_app_state(conn, "company_settings", {})
    if not isinstance(raw, dict):
        raw = {}
    return {
        "company_name": raw.get("company_name") or "Swarnshilp",
        "brand_tagline": raw.get("brand_tagline") or "Jewellery Visual Catalog & AI Design Finder",
        "site_name": raw.get("site_name") or os.getenv("SITE_NAME", "jewellery.local"),
        "default_code_prefix": raw.get("default_code_prefix") or "SS",
        "showroom_public_mode": bool(raw.get("showroom_public_mode", False)),
        "hide_bom_for_sales": bool(raw.get("hide_bom_for_sales", False)),
        "min_similarity_threshold": float(raw.get("min_similarity_threshold", 42.0)),
    }


def get_internet_settings(conn, include_secrets: bool = False) -> Dict[str, Any]:
    raw = get_app_state(conn, "internet_search_settings", {})
    if not isinstance(raw, dict):
        raw = {}

    def _resolve(key_name: str, env_name: str) -> str:
        db_val = decrypt_secret(str(raw.get(key_name) or ""))
        if db_val:
            return db_val
        return os.getenv(env_name, "").strip()

    serpapi = _resolve("serpapi_api_key", "SERPAPI_API_KEY")
    serper = _resolve("serper_api_key", "SERPER_API_KEY")
    searchapi = _resolve("searchapi_api_key", "SEARCHAPI_API_KEY")
    bing = _resolve("bing_visual_search_key", "BING_VISUAL_SEARCH_KEY")
    imgbb = _resolve("imgbb_api_key", "IMGBB_API_KEY")
    public_base = (str(raw.get("public_base_url") or "").strip() or os.getenv("PUBLIC_BASE_URL", "").strip()).rstrip("/")

    out = {
        "provider": raw.get("provider") or "auto",
        "country_gl": raw.get("country_gl") or "in",
        "public_base_url": public_base,
        "allow_ephemeral_upload": bool(raw.get("allow_ephemeral_upload", True)),
        "configured_providers": {
            "serpapi": bool(serpapi),
            "serper": bool(serper),
            "searchapi": bool(searchapi),
            "bing": bool(bing),
            "imgbb": bool(imgbb),
        },
    }
    if include_secrets:
        out.update({
            "serpapi_api_key": serpapi,
            "serper_api_key": serper,
            "searchapi_api_key": searchapi,
            "bing_visual_search_key": bing,
            "imgbb_api_key": imgbb,
        })
    else:
        out.update({
            "serpapi_api_key_masked": mask_secret(serpapi),
            "serper_api_key_masked": mask_secret(serper),
            "searchapi_api_key_masked": mask_secret(searchapi),
            "bing_visual_search_key_masked": mask_secret(bing),
            "imgbb_api_key_masked": mask_secret(imgbb),
        })
    return out


# ---------------------------------------------------------------------------
# Auth & Access Control
# ---------------------------------------------------------------------------

def get_current_user(conn) -> Optional[Dict[str, Any]]:
    sid = session.get("sid")
    if not sid:
        return None
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT u.id, u.username, u.full_name, u.email, u.phone, u.role,
                   u.auth_version, u.enabled, u.preferences, s.auth_version, s.last_seen_at
            FROM user_sessions s
            JOIN users u ON lower(u.username) = lower(s.username)
            WHERE s.sid = %s
            """,
            (sid,),
        )
        row = cur.fetchone()
        if not row:
            session.clear()
            return None
        uid, uname, fname, email, phone, role, u_av, enabled, prefs, s_av, last_seen = row
        now = datetime.now(timezone.utc)
        if not enabled or u_av != s_av or (last_seen and (now - last_seen) > timedelta(minutes=SESSION_IDLE_MINUTES)):
            cur.execute("DELETE FROM user_sessions WHERE sid=%s", (sid,))
            conn.commit()
            session.clear()
            return None
        if not last_seen or (now - last_seen) > timedelta(minutes=3):
            cur.execute("UPDATE user_sessions SET last_seen_at=now() WHERE sid=%s", (sid,))
            conn.commit()
        return {
            "id": uid,
            "username": uname,
            "full_name": fname,
            "email": email,
            "phone": phone,
            "role": role,
            "preferences": prefs if isinstance(prefs, dict) else {},
        }


def require_csrf():
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        hdr = request.headers.get("X-Requested-With", "")
        if hdr == "SwarnshilpCatalog":
            return
        # Defense-in-depth same-origin check (OWASP Origin / Fetch Metadata) so stale cached PWA JS never locks out users
        origin = (request.headers.get("Origin") or "").strip()
        sec_site = (request.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if sec_site == "same-origin" and (not origin or urllib.parse.urlparse(origin).netloc == request.host):
            return
        if origin and urllib.parse.urlparse(origin).netloc == request.host:
            return
        abort(403, description="Missing CSRF header")


def require_auth(roles: Optional[Tuple[str, ...]] = None, allow_public_showroom: bool = False):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if request.method in ("POST", "PUT", "PATCH", "DELETE"):
                require_csrf()
            with db() as conn:
                user = get_current_user(conn)
                if not user:
                    if allow_public_showroom and get_company_settings(conn).get("showroom_public_mode"):
                        request.current_user = {"id": "public", "username": "showroom", "full_name": "Showroom Guest", "role": "Sales", "is_public": True}
                        return fn(*args, **kwargs)
                    return jsonify(error="Authentication required"), 401
                if roles and user["role"] not in roles:
                    return jsonify(error="Insufficient permissions for this action"), 403
                request.current_user = user
            return fn(*args, **kwargs)
        return wrapper
    return decorator


@app.before_request
def guard_restore_and_limits():
    if request.path == "/api/backups/restore":
        request.max_content_length = 2 * 1024 * 1024 * 1024
    elif request.path == "/api/designs/bulk-upload":
        request.max_content_length = 512 * 1024 * 1024
    if request.path.startswith("/api/") and RESTORE_LOCK_PATH.exists():
        return jsonify(error="Backup restore is in progress. Please retry in a few seconds."), 503


@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(413)
@app.errorhandler(500)
def handle_api_http_errors(err):
    code = getattr(err, "code", 500) or 500
    desc = getattr(err, "description", "Server error") or "Server error"
    if request.path.startswith("/api/"):
        return jsonify(error=str(desc)), code
    return err


# ---------------------------------------------------------------------------
# Static, PWA & HTML Entrypoints
# ---------------------------------------------------------------------------

@app.route("/")
def serve_home():
    with db() as conn:
        if not is_configured(conn):
            return redirect("/setup")
    resp = send_from_directory(ROOT / "templates", "index.html")
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return resp


@app.route("/setup")
def serve_setup():
    with db() as conn:
        if is_configured(conn):
            return redirect("/")
    resp = send_from_directory(ROOT / "templates", "setup.html")
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return resp


@app.route("/manifest.json")
def serve_manifest():
    manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
    try:
        with db() as conn:
            cfg = get_company_settings(conn)
            cname = cfg["company_name"]
            manifest["name"] = f"{cname} · Jewellery Visual Catalog"
            manifest["short_name"] = cname[:14]
    except Exception:
        pass
    resp = Response(json.dumps(manifest), mimetype="application/manifest+json")
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.route("/sw.js")
def serve_sw():
    resp = send_from_directory(ROOT, "sw.js", mimetype="application/javascript")
    resp.headers["Cache-Control"] = "no-cache"
    resp.headers["Service-Worker-Allowed"] = "/"
    return resp


@app.route("/apple-touch-icon.png")
def serve_apple_icon():
    return send_from_directory(ROOT, "apple-touch-icon.png")


@app.route("/favicon.ico")
def serve_favicon():
    return send_from_directory(ROOT, "favicon.ico")


@app.route("/static/<path:filename>")
def serve_static(filename):
    resp = send_from_directory(ROOT / "static", filename)
    if filename.endswith((".js", ".css")):
        resp.headers["Cache-Control"] = "no-cache, must-revalidate"
    return resp


@app.route("/api/ca-cert")
def download_ca_cert():
    for candidate in (ROOT / "secrets" / "ca.crt", ROOT / "secrets" / "nginx.crt"):
        if candidate.exists() and candidate.stat().st_size > 0:
            return send_file(
                candidate,
                mimetype="application/x-x509-ca-cert",
                as_attachment=True,
                download_name="swarnshilp-server-ca.crt",
            )
    return jsonify(error="No local CA certificate found on server"), 404


@app.route("/api/health")
def api_health():
    try:
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
            configured = is_configured(conn)
        return jsonify(ok=True, configured=configured, visual_engine=visual_engine.get_status())
    except Exception as exc:
        return jsonify(ok=False, error=str(exc)), 503


# ---------------------------------------------------------------------------
# First-Run Setup & Auth APIs
# ---------------------------------------------------------------------------

@app.route("/api/setup/status")
def api_setup_status():
    with db() as conn:
        cfg = get_company_settings(conn)
        return jsonify(
            configured=is_configured(conn),
            company_name=cfg["company_name"],
            brand_tagline=cfg["brand_tagline"],
            showroom_public_mode=cfg["showroom_public_mode"],
        )


@app.route("/api/setup", methods=["POST"])
def api_setup():
    require_csrf()
    data = request.get_json(silent=True) or {}
    company = str(data.get("company") or "Swarnshilp").strip()[:120] or "Swarnshilp"
    tagline = str(data.get("tagline") or "Jewellery Visual Catalog & AI Design Finder").strip()[:160]
    site_name = str(data.get("site_name") or "").strip()[:120]
    full_name = str(data.get("full_name") or "").strip()[:120]
    username = str(data.get("username") or "").strip()[:80]
    password = str(data.get("password") or "")
    recovery_answers = data.get("recovery_answers") or []
    seed_defaults = bool(data.get("seed_defaults", True))

    if not full_name or not re.fullmatch(r"[A-Za-z0-9._@-]{3,80}", username):
        return jsonify(error="Provide a valid full name and username (3-80 chars, letters/digits/._@-)."), 400
    if len(password) < 8 or len(password) > 1024:
        return jsonify(error="Password must be at least 8 characters."), 400
    if not isinstance(recovery_answers, list) or len(recovery_answers) != 3 or any(len(str(a).strip()) < 2 for a in recovery_answers):
        return jsonify(error="Please answer all 3 recovery questions."), 400

    with db() as conn:
        if is_configured(conn):
            return jsonify(error="Application is already configured."), 409
        uid = f"usr_{uuid.uuid4().hex[:12]}"
        rec_hashes = [generate_password_hash(str(a).strip().casefold()) for a in recovery_answers]
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO users(id, username, full_name, role, password_hash, recovery_hashes)
                VALUES(%s, %s, %s, 'Administrator', %s, %s::jsonb)
                """,
                (uid, username, full_name, generate_password_hash(password), json.dumps(rec_hashes)),
            )
        set_app_state(conn, "company_settings", {
            "company_name": company,
            "brand_tagline": tagline,
            "site_name": site_name or os.getenv("SITE_NAME", "jewellery.local"),
            "default_code_prefix": re.sub(r"[^A-Z0-9]", "", company.upper())[:3] or "SS",
            "showroom_public_mode": False,
            "hide_bom_for_sales": False,
            "min_similarity_threshold": 42.0,
        })
        if seed_defaults:
            seed_default_categories(conn)
        conn.commit()
    return jsonify(ok=True, username=username)


@app.route("/api/auth/login", methods=["POST"])
def api_login():
    require_csrf()
    data = request.get_json(silent=True) or {}
    username = str(data.get("username") or "").strip()
    password = str(data.get("password") or "")
    ip = get_client_ip()

    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT failures, blocked_until FROM login_attempts WHERE client_ip=%s::inet", (ip,))
            att = cur.fetchone()
            if att and att[1] and att[1] > datetime.now(timezone.utc):
                return jsonify(error="Too many failed login attempts. Please wait a few minutes."), 429

            cur.execute(
                "SELECT id, username, full_name, role, password_hash, auth_version, enabled FROM users WHERE lower(username)=lower(%s)",
                (username,),
            )
            row = cur.fetchone()
            pw_hash = row[4] if row else LOGIN_DUMMY_HASH
            valid = check_password_hash(pw_hash, password) and bool(row) and bool(row[6])

            if not valid:
                fails = (att[0] if att else 0) + 1
                blocked = datetime.now(timezone.utc) + timedelta(minutes=10) if fails >= 8 else None
                cur.execute(
                    """
                    INSERT INTO login_attempts(client_ip, failures, blocked_until) VALUES(%s::inet, %s, %s)
                    ON CONFLICT(client_ip) DO UPDATE SET failures=EXCLUDED.failures, blocked_until=EXCLUDED.blocked_until
                    """,
                    (ip, fails, blocked),
                )
                conn.commit()
                return jsonify(error="Invalid username or password."), 401

            cur.execute("DELETE FROM login_attempts WHERE client_ip=%s::inet", (ip,))
            sid = secrets.token_urlsafe(36)
            cur.execute(
                "INSERT INTO user_sessions(sid, username, auth_version, client_ip) VALUES(%s, %s, %s, %s)",
                (sid, row[1], row[5], ip),
            )
            conn.commit()
        session.clear()
        session["sid"] = sid
        session.permanent = True
        return jsonify(
            ok=True,
            user={"id": row[0], "username": row[1], "full_name": row[2], "role": row[3]},
        )


@app.route("/api/auth/logout", methods=["POST"])
def api_logout():
    require_csrf()
    sid = session.get("sid")
    if sid:
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM user_sessions WHERE sid=%s", (sid,))
            conn.commit()
    session.clear()
    return jsonify(ok=True)


@app.route("/api/auth/me")
def api_me():
    with db() as conn:
        cfg = get_company_settings(conn)
        user = get_current_user(conn)
        if not user and cfg["showroom_public_mode"]:
            user = {"id": "public", "username": "showroom", "full_name": "Showroom Guest", "role": "Sales", "is_public": True}
        return jsonify(
            authenticated=user is not None and not user.get("is_public"),
            user=user,
            company=cfg,
            visual_engine=visual_engine.get_status(),
            recovery_questions=list(RECOVERY_QUESTIONS),
        )


@app.route("/api/auth/recover", methods=["POST"])
def api_recover():
    require_csrf()
    data = request.get_json(silent=True) or {}
    username = str(data.get("username") or "").strip()
    answers = data.get("answers") or []
    new_pw = str(data.get("new_password") or "")
    if len(new_pw) < 8 or not isinstance(answers, list) or len(answers) != 3:
        return jsonify(error="Provide username, all 3 recovery answers, and a new password (8+ chars)."), 400
    ip = get_client_ip()
    u_hash = hashlib.sha256(username.casefold().encode("utf-8")).hexdigest()
    generic = "If the username and recovery answers match, the password has been reset."
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT failures, blocked_until FROM recovery_attempts WHERE client_ip=%s::inet AND username_hash=%s", (ip, u_hash))
            att = cur.fetchone()
            if att and att[1] and att[1] > datetime.now(timezone.utc):
                return jsonify(error="Recovery temporarily locked. Try again later."), 429
            cur.execute("SELECT id, recovery_hashes FROM users WHERE lower(username)=lower(%s) AND enabled=true", (username,))
            row = cur.fetchone()
            hashes_list = (row[1] if row and isinstance(row[1], list) and len(row[1]) == 3 else [RECOVERY_DUMMY_HASH] * 3)
            ok = bool(row) and all(check_password_hash(h, str(a).strip().casefold()) for h, a in zip(hashes_list, answers))
            if ok:
                cur.execute(
                    "UPDATE users SET password_hash=%s, auth_version=auth_version+1, updated_at=now() WHERE id=%s",
                    (generate_password_hash(new_pw), row[0]),
                )
                cur.execute("DELETE FROM recovery_attempts WHERE client_ip=%s::inet AND username_hash=%s", (ip, u_hash))
            else:
                fails = (att[0] if att else 0) + 1
                blocked = datetime.now(timezone.utc) + timedelta(minutes=20) if fails >= 5 else None
                cur.execute(
                    """
                    INSERT INTO recovery_attempts(client_ip, username_hash, failures, blocked_until) VALUES(%s::inet, %s, %s, %s)
                    ON CONFLICT(client_ip, username_hash) DO UPDATE SET failures=EXCLUDED.failures, blocked_until=EXCLUDED.blocked_until
                    """,
                    (ip, u_hash, fails, blocked),
                )
            conn.commit()
    return jsonify(ok=True, message=generic)


@app.route("/api/auth/change-password", methods=["POST"])
@require_auth()
def api_change_password():
    data = request.get_json(silent=True) or {}
    cur_pw = str(data.get("current_password") or "")
    new_pw = str(data.get("new_password") or "")
    if len(new_pw) < 8:
        return jsonify(error="New password must be at least 8 characters."), 400
    uid = request.current_user["id"]
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT password_hash FROM users WHERE id=%s", (uid,))
            row = cur.fetchone()
            if not row or not check_password_hash(row[0], cur_pw):
                return jsonify(error="Current password is incorrect."), 400
            cur.execute(
                "UPDATE users SET password_hash=%s, auth_version=auth_version+1, updated_at=now() WHERE id=%s RETURNING auth_version",
                (generate_password_hash(new_pw), uid),
            )
            new_av = cur.fetchone()[0]
            cur.execute("UPDATE user_sessions SET auth_version=%s WHERE sid=%s", (new_av, session.get("sid")))
        conn.commit()
    return jsonify(ok=True)


# ---------------------------------------------------------------------------
# Categories & Subcategories API
# ---------------------------------------------------------------------------

def _fetch_category_tree(conn) -> List[Dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT c.id, c.name, c.slug, c.code_prefix, c.icon, c.description, c.cover_image, c.sort_order,
                   (SELECT COUNT(*) FROM designs d WHERE d.category_id = c.id) AS design_count
            FROM categories c
            WHERE c.is_active = true
            ORDER BY c.sort_order ASC, c.name ASC
            """
        )
        cats = []
        cat_map = {}
        for row in cur.fetchall():
            item = {
                "id": row[0],
                "name": row[1],
                "slug": row[2],
                "code_prefix": row[3],
                "icon": row[4] or "✦",
                "description": row[5],
                "cover_image": row[6],
                "sort_order": row[7],
                "design_count": int(row[8]),
                "subcategories": [],
            }
            cats.append(item)
            cat_map[row[0]] = item

        cur.execute(
            """
            SELECT s.id, s.category_id, s.name, s.slug, s.code_prefix, s.description, s.cover_image, s.sort_order,
                   (SELECT COUNT(*) FROM designs d WHERE d.subcategory_id = s.id) AS design_count
            FROM subcategories s
            WHERE s.is_active = true
            ORDER BY s.sort_order ASC, s.name ASC
            """
        )
        for row in cur.fetchall():
            parent = cat_map.get(row[1])
            if parent is not None:
                parent["subcategories"].append({
                    "id": row[0],
                    "category_id": row[1],
                    "name": row[2],
                    "slug": row[3],
                    "code_prefix": row[4],
                    "description": row[5],
                    "cover_image": row[6],
                    "sort_order": row[7],
                    "design_count": int(row[8]),
                })
    return cats


@app.route("/api/categories", methods=["GET"])
@require_auth(allow_public_showroom=True)
def api_list_categories():
    with db() as conn:
        return jsonify(categories=_fetch_category_tree(conn))


@app.route("/api/categories", methods=["POST"])
@require_auth(roles=("Administrator", "Catalog Manager"))
def api_create_category():
    data = request.get_json(silent=True) or {}
    name = str(data.get("name") or "").strip()[:80]
    if not name:
        return jsonify(error="Category name is required."), 400
    prefix = re.sub(r"[^A-Z0-9]", "", str(data.get("code_prefix") or name[:2]).upper())[:6] or "JW"
    icon = str(data.get("icon") or "✦").strip()[:8] or "✦"
    desc = str(data.get("description") or "").strip()[:300]
    sort_order = int(data.get("sort_order") or 100)
    cid = f"cat_{uuid.uuid4().hex[:10]}"
    slug = slugify(name)
    with db() as conn:
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO categories(id, name, slug, code_prefix, icon, description, sort_order)
                    VALUES(%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (cid, name, slug, prefix, icon, desc, sort_order),
                )
            conn.commit()
        except psycopg.errors.UniqueViolation:
            return jsonify(error=f"Category '{name}' already exists."), 409
        return jsonify(ok=True, id=cid, categories=_fetch_category_tree(conn))


@app.route("/api/categories/<cat_id>", methods=["PUT"])
@require_auth(roles=("Administrator", "Catalog Manager"))
def api_update_category(cat_id: str):
    data = request.get_json(silent=True) or {}
    name = str(data.get("name") or "").strip()[:80]
    if not name:
        return jsonify(error="Category name is required."), 400
    prefix = re.sub(r"[^A-Z0-9]", "", str(data.get("code_prefix") or "").upper())[:6]
    icon = str(data.get("icon") or "✦").strip()[:8] or "✦"
    desc = str(data.get("description") or "").strip()[:300]
    sort_order = int(data.get("sort_order") or 0)
    with db() as conn:
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE categories
                    SET name=%s, slug=%s, code_prefix=%s, icon=%s, description=%s, sort_order=%s, updated_at=now()
                    WHERE id=%s
                    """,
                    (name, slugify(name), prefix, icon, desc, sort_order, cat_id),
                )
            conn.commit()
        except psycopg.errors.UniqueViolation:
            return jsonify(error="Another category already uses this name."), 409
        return jsonify(ok=True, categories=_fetch_category_tree(conn))


@app.route("/api/categories/<cat_id>", methods=["DELETE"])
@require_auth(roles=("Administrator", "Catalog Manager"))
def api_delete_category(cat_id: str):
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM designs WHERE category_id=%s", (cat_id,))
            cnt = cur.fetchone()[0]
            if cnt > 0:
                return jsonify(error=f"Cannot delete category: {cnt} design(s) are still inside it. Move or delete those designs first."), 400
            cur.execute("DELETE FROM categories WHERE id=%s", (cat_id,))
        conn.commit()
        return jsonify(ok=True, categories=_fetch_category_tree(conn))


@app.route("/api/categories/<cat_id>/subcategories", methods=["POST"])
@require_auth(roles=("Administrator", "Catalog Manager"))
def api_create_subcategory(cat_id: str):
    data = request.get_json(silent=True) or {}
    name = str(data.get("name") or "").strip()[:80]
    if not name:
        return jsonify(error="Subcategory / sub-style name is required."), 400
    prefix = re.sub(r"[^A-Z0-9]", "", str(data.get("code_prefix") or name[:3]).upper())[:6]
    desc = str(data.get("description") or "").strip()[:300]
    sort_order = int(data.get("sort_order") or 100)
    sid = f"sub_{uuid.uuid4().hex[:10]}"
    with db() as conn:
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO subcategories(id, category_id, name, slug, code_prefix, description, sort_order)
                    VALUES(%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (sid, cat_id, name, slugify(name), prefix, desc, sort_order),
                )
            conn.commit()
        except psycopg.errors.UniqueViolation:
            return jsonify(error=f"Sub-style '{name}' already exists in this category."), 409
        return jsonify(ok=True, id=sid, categories=_fetch_category_tree(conn))


@app.route("/api/subcategories/<sub_id>", methods=["PUT"])
@require_auth(roles=("Administrator", "Catalog Manager"))
def api_update_subcategory(sub_id: str):
    data = request.get_json(silent=True) or {}
    name = str(data.get("name") or "").strip()[:80]
    if not name:
        return jsonify(error="Sub-style name is required."), 400
    prefix = re.sub(r"[^A-Z0-9]", "", str(data.get("code_prefix") or "").upper())[:6]
    desc = str(data.get("description") or "").strip()[:300]
    sort_order = int(data.get("sort_order") or 0)
    with db() as conn:
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE subcategories
                    SET name=%s, slug=%s, code_prefix=%s, description=%s, sort_order=%s, updated_at=now()
                    WHERE id=%s
                    """,
                    (name, slugify(name), prefix, desc, sort_order, sub_id),
                )
            conn.commit()
        except psycopg.errors.UniqueViolation:
            return jsonify(error="Another sub-style in this category already has that name."), 409
        return jsonify(ok=True, categories=_fetch_category_tree(conn))


@app.route("/api/subcategories/<sub_id>", methods=["DELETE"])
@require_auth(roles=("Administrator", "Catalog Manager"))
def api_delete_subcategory(sub_id: str):
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM subcategories WHERE id=%s", (sub_id,))
        conn.commit()
        return jsonify(ok=True, categories=_fetch_category_tree(conn))


# ---------------------------------------------------------------------------
# Design Image Persistence & Hydration Helpers
# ---------------------------------------------------------------------------

def _safe_num(val: Any) -> Optional[float]:
    if val is None or str(val).strip() == "":
        return None
    try:
        return round(float(str(val).strip()), 3)
    except Exception:
        return None


def _safe_int(val: Any) -> Optional[int]:
    if val is None or str(val).strip() == "":
        return None
    try:
        return int(float(str(val).strip()))
    except Exception:
        return None


def _generate_design_code(conn, category_id: str, subcategory_id: Optional[str]) -> str:
    cfg = get_company_settings(conn)
    brand_pfx = cfg.get("default_code_prefix") or "SS"
    cat_pfx = "JW"
    sub_pfx = ""
    with conn.cursor() as cur:
        cur.execute("SELECT code_prefix FROM categories WHERE id=%s", (category_id,))
        r = cur.fetchone()
        if r and r[0]:
            cat_pfx = r[0]
        if subcategory_id:
            cur.execute("SELECT code_prefix FROM subcategories WHERE id=%s", (subcategory_id,))
            sr = cur.fetchone()
            if sr and sr[0]:
                sub_pfx = sr[0]
        prefix = f"{brand_pfx}-{cat_pfx}" + (f"-{sub_pfx}" if sub_pfx else "")
        cur.execute("SELECT COUNT(*) FROM designs WHERE design_code LIKE %s", (prefix + "-%",))
        seq = int(cur.fetchone()[0]) + 1
        while True:
            code = f"{prefix}-{seq:04d}"
            cur.execute("SELECT 1 FROM designs WHERE lower(design_code)=lower(%s)", (code,))
            if not cur.fetchone():
                return code
            seq += 1


def _store_and_index_design_image(
    conn,
    design_id: str,
    raw_bytes: bytes,
    original_filename: str,
    is_primary: bool = False,
    sort_order: int = 0,
) -> Dict[str, Any]:
    pil_img, w, h, sha256_hex = load_and_normalize_image(raw_bytes)
    img_id = f"img_{uuid.uuid4().hex[:14]}"

    ext = Path(original_filename or "photo.jpg").suffix.lower()
    if ext not in (".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".bmp", ".tif", ".tiff"):
        ext = ".jpg"
    # Store EXACT original bytes lossless so original photo is never degraded
    stored_rel = f"originals/{img_id}{ext}"
    (UPLOAD_DIR / stored_rel).write_bytes(raw_bytes)

    # Generate fast crisp WebP thumbnail
    thumb_bytes = make_thumbnail_bytes(pil_img, max_size=560, quality=86)
    thumb_rel = f"thumbs/{img_id}.webp"
    (UPLOAD_DIR / thumb_rel).write_bytes(thumb_bytes)

    mime_type = mimetypes.guess_type(original_filename)[0] or "image/jpeg"
    feats = visual_engine.extract_all_features(pil_img, image_id=img_id, save_akaze=True)

    with conn.cursor() as cur:
        if is_primary:
            cur.execute("UPDATE design_images SET is_primary=false WHERE design_id=%s", (design_id,))
        cur.execute(
            """
            INSERT INTO design_images(
                id, design_id, is_primary, sort_order, original_filename,
                stored_path, thumb_path, mime_type, file_size, width, height,
                sha256, phash, dhash, whash,
                clip_vec, clip_crop_vec, resnet_vec, color_vec, feature_path, auto_tags, indexed_at
            )
            VALUES(
                %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s::jsonb, now()
            )
            """,
            (
                img_id, design_id, is_primary, sort_order, original_filename[:200],
                stored_rel, thumb_rel, mime_type, len(raw_bytes), w, h,
                sha256_hex, feats["phash"], feats["dhash"], feats["whash"],
                vec_to_bytes(feats["clip_vec"]),
                vec_to_bytes(feats["clip_crop_vec"]),
                vec_to_bytes(feats["resnet_vec"]),
                vec_to_bytes(feats["color_vec"]),
                feats["feature_path"],
                json.dumps(feats["analysis"].get("tags", [])),
            ),
        )
    return {
        "id": img_id,
        "design_id": design_id,
        "is_primary": is_primary,
        "width": w,
        "height": h,
        "file_size": len(raw_bytes),
        "thumb_url": f"/api/media/thumb/{img_id}",
        "original_url": f"/api/media/original/{img_id}",
        "auto_tags": feats["analysis"].get("tags", []),
    }


def _hydrate_designs(conn, design_ids: List[str], hide_internal: bool = False) -> Dict[str, Dict[str, Any]]:
    if not design_ids:
        return {}
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT
                d.id, d.category_id, c.name AS category_name, c.icon AS category_icon,
                d.subcategory_id, s.name AS subcategory_name,
                d.name, d.design_code, d.bom_code, d.sku_code, d.mold_no,
                d.primary_carat, d.available_carats, d.metal_type, d.metal_color,
                d.finish, d.making_style,
                d.gross_weight_g, d.net_weight_g, d.min_weight_g, d.max_weight_g, d.stone_weight_ct,
                d.length_value, d.width_mm, d.thickness_mm, d.size_value,
                d.lock_type, d.stone_details, d.hallmark,
                d.wastage_pct, d.making_charge, d.lead_time_days, d.moq,
                d.gender, d.collection, d.stock_status,
                d.tags, d.extra_specs, d.notes, d.is_featured, d.created_by, d.created_at, d.updated_at
            FROM designs d
            JOIN categories c ON c.id = d.category_id
            LEFT JOIN subcategories s ON s.id = d.subcategory_id
            WHERE d.id = ANY(%s)
            """,
            (design_ids,),
        )
        out: Dict[str, Dict[str, Any]] = {}
        for r in cur.fetchall():
            did = r[0]
            out[did] = {
                "id": did,
                "category_id": r[1],
                "category_name": r[2],
                "category_icon": r[3] or "✦",
                "subcategory_id": r[4] or "",
                "subcategory_name": r[5] or "",
                "name": r[6],
                "design_code": r[7],
                "bom_code": "" if hide_internal else (r[8] or ""),
                "sku_code": r[9] or "",
                "mold_no": "" if hide_internal else (r[10] or ""),
                "primary_carat": r[11] or "22K",
                "available_carats": r[12] if isinstance(r[12], list) else ["22K"],
                "metal_type": r[13] or "Gold",
                "metal_color": r[14] or "Yellow Gold",
                "finish": r[15] or "",
                "making_style": r[16] or "",
                "gross_weight_g": float(r[17]) if r[17] is not None else None,
                "net_weight_g": float(r[18]) if r[18] is not None else None,
                "min_weight_g": float(r[19]) if r[19] is not None else None,
                "max_weight_g": float(r[20]) if r[20] is not None else None,
                "stone_weight_ct": float(r[21]) if r[21] is not None else None,
                "length_value": r[22] or "",
                "width_mm": r[23] or "",
                "thickness_mm": r[24] or "",
                "size_value": r[25] or "",
                "lock_type": r[26] or "",
                "stone_details": r[27] or "",
                "hallmark": r[28] or "",
                "wastage_pct": None if hide_internal else (float(r[29]) if r[29] is not None else None),
                "making_charge": "" if hide_internal else (r[30] or ""),
                "lead_time_days": r[31],
                "moq": r[32],
                "gender": r[33] or "Unisex",
                "collection": r[34] or "",
                "stock_status": r[35] or "In Stock",
                "tags": r[36] if isinstance(r[36], list) else [],
                "extra_specs": r[37] if isinstance(r[37], dict) else {},
                "notes": r[38] or "",
                "is_featured": bool(r[39]),
                "created_by": r[40] or "",
                "created_at": r[41].isoformat() if r[41] else "",
                "updated_at": r[42].isoformat() if r[42] else "",
                "images": [],
                "primary_thumb_url": "",
                "primary_original_url": "",
            }

        cur.execute(
            """
            SELECT id, design_id, is_primary, sort_order, original_filename, width, height, file_size, auto_tags
            FROM design_images
            WHERE design_id = ANY(%s)
            ORDER BY is_primary DESC, sort_order ASC, created_at ASC
            """,
            (design_ids,),
        )
        for img in cur.fetchall():
            did = img[1]
            if did not in out:
                continue
            entry = {
                "id": img[0],
                "is_primary": bool(img[2]),
                "sort_order": img[3],
                "original_filename": img[4] or "",
                "width": img[5],
                "height": img[6],
                "file_size": img[7],
                "auto_tags": img[8] if isinstance(img[8], list) else [],
                "thumb_url": f"/api/media/thumb/{img[0]}",
                "original_url": f"/api/media/original/{img[0]}",
            }
            out[did]["images"].append(entry)
            if not out[did]["primary_thumb_url"]:
                out[did]["primary_thumb_url"] = entry["thumb_url"]
                out[did]["primary_original_url"] = entry["original_url"]
    return out


def _should_hide_internal(conn, user: Dict[str, Any]) -> bool:
    if user.get("role") in ("Administrator", "Catalog Manager"):
        return False
    cfg = get_company_settings(conn)
    return bool(user.get("is_public") or cfg.get("hide_bom_for_sales"))


# ---------------------------------------------------------------------------
# Designs Catalog CRUD, Bulk Upload & CSV Export
# ---------------------------------------------------------------------------

@app.route("/api/designs", methods=["GET"])
@require_auth(allow_public_showroom=True)
def api_list_designs():
    category_id = (request.args.get("category_id") or "").strip()
    subcategory_id = (request.args.get("subcategory_id") or "").strip()
    carat = (request.args.get("carat") or "").strip()
    metal_color = (request.args.get("metal_color") or "").strip()
    making_style = (request.args.get("making_style") or "").strip()
    stock_status = (request.args.get("stock_status") or "").strip()
    gender = (request.args.get("gender") or "").strip()
    min_w = _safe_num(request.args.get("min_weight"))
    max_w = _safe_num(request.args.get("max_weight"))
    q = (request.args.get("q") or "").strip()
    semantic = (request.args.get("semantic") or "").lower() in ("1", "true", "yes")
    sort = (request.args.get("sort") or "newest").strip()
    page = max(1, _safe_int(request.args.get("page")) or 1)
    per_page = min(100, max(6, _safe_int(request.args.get("per_page")) or 36))

    clauses = ["1=1"]
    params: List[Any] = []

    if category_id:
        clauses.append("d.category_id = %s")
        params.append(category_id)
    if subcategory_id:
        clauses.append("d.subcategory_id = %s")
        params.append(subcategory_id)
    if carat:
        clauses.append("(upper(d.primary_carat) = upper(%s) OR d.available_carats @> %s::jsonb)")
        params.extend([carat, json.dumps([carat])])
    if metal_color:
        clauses.append("lower(d.metal_color) = lower(%s)")
        params.append(metal_color)
    if making_style:
        clauses.append("lower(d.making_style) = lower(%s)")
        params.append(making_style)
    if stock_status:
        clauses.append("lower(d.stock_status) = lower(%s)")
        params.append(stock_status)
    if gender:
        clauses.append("lower(d.gender) = lower(%s)")
        params.append(gender)
    if min_w is not None:
        clauses.append("COALESCE(d.gross_weight_g, d.net_weight_g, d.min_weight_g) >= %s")
        params.append(min_w)
    if max_w is not None:
        clauses.append("COALESCE(d.gross_weight_g, d.net_weight_g, d.max_weight_g) <= %s")
        params.append(max_w)

    semantic_scores: Dict[str, float] = {}
    if q and not semantic:
        like = f"%{q}%"
        clauses.append(
            """
            (
                d.name ILIKE %s OR d.design_code ILIKE %s OR d.bom_code ILIKE %s
                OR d.sku_code ILIKE %s OR d.mold_no ILIKE %s OR d.notes ILIKE %s
                OR d.making_style ILIKE %s OR d.collection ILIKE %s OR d.tags::text ILIKE %s
                OR c.name ILIKE %s OR COALESCE(s.name, '') ILIKE %s
            )
            """
        )
        params.extend([like] * 11)

    order_sql = {
        "newest": "d.created_at DESC",
        "oldest": "d.created_at ASC",
        "code": "d.design_code ASC",
        "weight_asc": "COALESCE(d.gross_weight_g, d.net_weight_g, 999999) ASC",
        "weight_desc": "COALESCE(d.gross_weight_g, d.net_weight_g, -1) DESC",
        "name": "d.name ASC",
        "featured": "d.is_featured DESC, d.created_at DESC",
    }.get(sort, "d.created_at DESC")

    with db() as conn:
        hide_internal = _should_hide_internal(conn, request.current_user)
        if q and semantic:
            visual_engine.sync_index_from_db(conn)
            sem_pairs = visual_engine.search_semantic_text(q, limit=120)
            if sem_pairs:
                sem_ids = [p[0] for p in sem_pairs]
                semantic_scores = dict(sem_pairs)
                clauses.append("d.id = ANY(%s)")
                params.append(sem_ids)
            else:
                # Fallback to standard keyword search if semantic index has no hits
                like = f"%{q}%"
                clauses.append("(d.name ILIKE %s OR d.design_code ILIKE %s OR d.bom_code ILIKE %s OR d.tags::text ILIKE %s)")
                params.extend([like] * 4)

        where_sql = " AND ".join(clauses)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT COUNT(*)
                FROM designs d
                JOIN categories c ON c.id = d.category_id
                LEFT JOIN subcategories s ON s.id = d.subcategory_id
                WHERE {where_sql}
                """,
                params,
            )
            total = int(cur.fetchone()[0])

            offset = (page - 1) * per_page
            cur.execute(
                f"""
                SELECT d.id
                FROM designs d
                JOIN categories c ON c.id = d.category_id
                LEFT JOIN subcategories s ON s.id = d.subcategory_id
                WHERE {where_sql}
                ORDER BY {order_sql}
                LIMIT %s OFFSET %s
                """,
                params + [per_page, offset],
            )
            ids = [r[0] for r in cur.fetchall()]

        hydrated = _hydrate_designs(conn, ids, hide_internal=hide_internal)
        items = [hydrated[i] for i in ids if i in hydrated]
        if semantic_scores:
            for it in items:
                it["semantic_score"] = semantic_scores.get(it["id"])
            items.sort(key=lambda x: -(x.get("semantic_score") or 0.0))

        # Summary stats
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM designs")
            total_catalog = int(cur.fetchone()[0])
            cur.execute("SELECT COUNT(*) FROM design_images")
            total_images = int(cur.fetchone()[0])

        return jsonify(
            items=items,
            total=total,
            page=page,
            per_page=per_page,
            pages=max(1, (total + per_page - 1) // per_page),
            stats={"total_designs": total_catalog, "total_images": total_images},
        )


@app.route("/api/designs/next-code", methods=["GET"])
@require_auth(roles=("Administrator", "Catalog Manager"))
def api_next_design_code():
    category_id = (request.args.get("category_id") or "").strip()
    subcategory_id = (request.args.get("subcategory_id") or "").strip() or None
    if not category_id:
        return jsonify(code="")
    with db() as conn:
        return jsonify(code=_generate_design_code(conn, category_id, subcategory_id))


@app.route("/api/designs/<design_id>", methods=["GET"])
@require_auth(allow_public_showroom=True)
def api_get_design(design_id: str):
    with db() as conn:
        hide_internal = _should_hide_internal(conn, request.current_user)
        hydrated = _hydrate_designs(conn, [design_id], hide_internal=hide_internal)
        item = hydrated.get(design_id)
        if not item:
            return jsonify(error="Design not found"), 404
        return jsonify(design=item)


def _parse_design_payload() -> Tuple[Dict[str, Any], List[Any]]:
    """Supports both multipart/form-data (with photos) and application/json."""
    if request.content_type and "multipart/form-data" in request.content_type:
        raw_meta = request.form.get("metadata")
        if raw_meta:
            data = json.loads(raw_meta)
        else:
            data = dict(request.form)
            for jkey in ("available_carats", "tags", "extra_specs"):
                if isinstance(data.get(jkey), str) and data[jkey].strip():
                    try:
                        data[jkey] = json.loads(data[jkey])
                    except Exception:
                        pass
        files = request.files.getlist("photos") or request.files.getlist("photo")
        return data, [f for f in files if f and f.filename]
    return (request.get_json(silent=True) or {}), []


@app.route("/api/designs", methods=["POST"])
@require_auth(roles=("Administrator", "Catalog Manager"))
def api_create_design():
    data, files = _parse_design_payload()
    category_id = str(data.get("category_id") or "").strip()
    subcategory_id = str(data.get("subcategory_id") or "").strip() or None
    name = str(data.get("name") or "").strip()[:160]

    if not category_id or not name:
        return jsonify(error="Design name and category are required."), 400

    avail_carats = data.get("available_carats")
    if isinstance(avail_carats, str):
        avail_carats = [c.strip() for c in avail_carats.split(",") if c.strip()]
    if not isinstance(avail_carats, list) or not avail_carats:
        avail_carats = [str(data.get("primary_carat") or "22K").strip() or "22K"]
    primary_carat = str(data.get("primary_carat") or avail_carats[0]).strip() or "22K"
    if primary_carat not in avail_carats:
        avail_carats.insert(0, primary_carat)

    tags = data.get("tags")
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]
    if not isinstance(tags, list):
        tags = []

    extra_specs = data.get("extra_specs")
    if not isinstance(extra_specs, dict):
        extra_specs = {}

    did = f"dsn_{uuid.uuid4().hex[:12]}"
    with db() as conn:
        design_code = str(data.get("design_code") or "").strip().upper()[:60]
        if not design_code:
            design_code = _generate_design_code(conn, category_id, subcategory_id)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO designs(
                        id, category_id, subcategory_id, name, design_code, bom_code, sku_code, mold_no,
                        primary_carat, available_carats, metal_type, metal_color, finish, making_style,
                        gross_weight_g, net_weight_g, min_weight_g, max_weight_g, stone_weight_ct,
                        length_value, width_mm, thickness_mm, size_value,
                        lock_type, stone_details, hallmark,
                        wastage_pct, making_charge, lead_time_days, moq,
                        gender, collection, stock_status, tags, extra_specs, notes, is_featured, created_by
                    )
                    VALUES(
                        %s, %s, %s, %s, %s, %s, %s, %s,
                        %s, %s::jsonb, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s,
                        %s, %s, %s, %s,
                        %s, %s, %s,
                        %s, %s, %s, %s,
                        %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s, %s
                    )
                    """,
                    (
                        did, category_id, subcategory_id, name, design_code,
                        str(data.get("bom_code") or "").strip()[:80],
                        str(data.get("sku_code") or "").strip()[:80],
                        str(data.get("mold_no") or "").strip()[:80],
                        primary_carat[:30], json.dumps(avail_carats[:12]),
                        str(data.get("metal_type") or "Gold").strip()[:40],
                        str(data.get("metal_color") or "Yellow Gold").strip()[:60],
                        str(data.get("finish") or "High Polish").strip()[:60],
                        str(data.get("making_style") or "").strip()[:80],
                        _safe_num(data.get("gross_weight_g")),
                        _safe_num(data.get("net_weight_g")),
                        _safe_num(data.get("min_weight_g")),
                        _safe_num(data.get("max_weight_g")),
                        _safe_num(data.get("stone_weight_ct")),
                        str(data.get("length_value") or "").strip()[:80],
                        str(data.get("width_mm") or "").strip()[:60],
                        str(data.get("thickness_mm") or "").strip()[:60],
                        str(data.get("size_value") or "").strip()[:80],
                        str(data.get("lock_type") or "").strip()[:60],
                        str(data.get("stone_details") or "").strip()[:160],
                        str(data.get("hallmark") or "BIS 916 HUID").strip()[:80],
                        _safe_num(data.get("wastage_pct")),
                        str(data.get("making_charge") or "").strip()[:80],
                        _safe_int(data.get("lead_time_days")),
                        _safe_int(data.get("moq")) or 1,
                        str(data.get("gender") or "Unisex").strip()[:40],
                        str(data.get("collection") or "").strip()[:80],
                        str(data.get("stock_status") or "In Stock").strip()[:40],
                        json.dumps(tags[:30]),
                        json.dumps(extra_specs),
                        str(data.get("notes") or "").strip()[:2000],
                        bool(data.get("is_featured", False)),
                        request.current_user["username"],
                    ),
                )
        except psycopg.errors.UniqueViolation:
            return jsonify(error=f"Design code '{design_code}' already exists. Please use a unique code."), 409

        # Store & visually index uploaded photos
        for idx, f in enumerate(files):
            raw = f.read()
            if not raw:
                continue
            _store_and_index_design_image(conn, did, raw, f.filename, is_primary=(idx == 0), sort_order=idx)

        bump_index_version(conn)
        conn.commit()
        visual_engine.sync_index_from_db(conn)
        hydrated = _hydrate_designs(conn, [did])
        return jsonify(ok=True, design=hydrated[did]), 201


@app.route("/api/designs/<design_id>", methods=["PUT"])
@require_auth(roles=("Administrator", "Catalog Manager"))
def api_update_design(design_id: str):
    data, files = _parse_design_payload()
    category_id = str(data.get("category_id") or "").strip()
    subcategory_id = str(data.get("subcategory_id") or "").strip() or None
    name = str(data.get("name") or "").strip()[:160]
    design_code = str(data.get("design_code") or "").strip().upper()[:60]
    if not category_id or not name or not design_code:
        return jsonify(error="Name, category, and design code are required."), 400

    avail_carats = data.get("available_carats")
    if isinstance(avail_carats, str):
        avail_carats = [c.strip() for c in avail_carats.split(",") if c.strip()]
    if not isinstance(avail_carats, list) or not avail_carats:
        avail_carats = [str(data.get("primary_carat") or "22K").strip() or "22K"]
    primary_carat = str(data.get("primary_carat") or avail_carats[0]).strip() or "22K"
    if primary_carat not in avail_carats:
        avail_carats.insert(0, primary_carat)

    tags = data.get("tags")
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]
    if not isinstance(tags, list):
        tags = []

    extra_specs = data.get("extra_specs") if isinstance(data.get("extra_specs"), dict) else {}

    with db() as conn:
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE designs SET
                        category_id=%s, subcategory_id=%s, name=%s, design_code=%s,
                        bom_code=%s, sku_code=%s, mold_no=%s,
                        primary_carat=%s, available_carats=%s::jsonb,
                        metal_type=%s, metal_color=%s, finish=%s, making_style=%s,
                        gross_weight_g=%s, net_weight_g=%s, min_weight_g=%s, max_weight_g=%s, stone_weight_ct=%s,
                        length_value=%s, width_mm=%s, thickness_mm=%s, size_value=%s,
                        lock_type=%s, stone_details=%s, hallmark=%s,
                        wastage_pct=%s, making_charge=%s, lead_time_days=%s, moq=%s,
                        gender=%s, collection=%s, stock_status=%s,
                        tags=%s::jsonb, extra_specs=%s::jsonb, notes=%s, is_featured=%s, updated_at=now()
                    WHERE id=%s
                    """,
                    (
                        category_id, subcategory_id, name, design_code,
                        str(data.get("bom_code") or "").strip()[:80],
                        str(data.get("sku_code") or "").strip()[:80],
                        str(data.get("mold_no") or "").strip()[:80],
                        primary_carat[:30], json.dumps(avail_carats[:12]),
                        str(data.get("metal_type") or "Gold").strip()[:40],
                        str(data.get("metal_color") or "Yellow Gold").strip()[:60],
                        str(data.get("finish") or "High Polish").strip()[:60],
                        str(data.get("making_style") or "").strip()[:80],
                        _safe_num(data.get("gross_weight_g")),
                        _safe_num(data.get("net_weight_g")),
                        _safe_num(data.get("min_weight_g")),
                        _safe_num(data.get("max_weight_g")),
                        _safe_num(data.get("stone_weight_ct")),
                        str(data.get("length_value") or "").strip()[:80],
                        str(data.get("width_mm") or "").strip()[:60],
                        str(data.get("thickness_mm") or "").strip()[:60],
                        str(data.get("size_value") or "").strip()[:80],
                        str(data.get("lock_type") or "").strip()[:60],
                        str(data.get("stone_details") or "").strip()[:160],
                        str(data.get("hallmark") or "").strip()[:80],
                        _safe_num(data.get("wastage_pct")),
                        str(data.get("making_charge") or "").strip()[:80],
                        _safe_int(data.get("lead_time_days")),
                        _safe_int(data.get("moq")) or 1,
                        str(data.get("gender") or "Unisex").strip()[:40],
                        str(data.get("collection") or "").strip()[:80],
                        str(data.get("stock_status") or "In Stock").strip()[:40],
                        json.dumps(tags[:30]),
                        json.dumps(extra_specs),
                        str(data.get("notes") or "").strip()[:2000],
                        bool(data.get("is_featured", False)),
                        design_id,
                    ),
                )
        except psycopg.errors.UniqueViolation:
            return jsonify(error=f"Design code '{design_code}' is already used by another design."), 409

        if files:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM design_images WHERE design_id=%s", (design_id,))
                existing_cnt = int(cur.fetchone()[0])
            for idx, f in enumerate(files):
                raw = f.read()
                if not raw:
                    continue
                _store_and_index_design_image(
                    conn, design_id, raw, f.filename,
                    is_primary=(existing_cnt == 0 and idx == 0),
                    sort_order=existing_cnt + idx,
                )

        bump_index_version(conn)
        conn.commit()
        visual_engine.sync_index_from_db(conn)
        return jsonify(ok=True, design=_hydrate_designs(conn, [design_id])[design_id])


@app.route("/api/designs/<design_id>", methods=["DELETE"])
@require_auth(roles=("Administrator", "Catalog Manager"))
def api_delete_design(design_id: str):
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT stored_path, thumb_path, feature_path FROM design_images WHERE design_id=%s", (design_id,))
            paths = cur.fetchall()
            cur.execute("DELETE FROM designs WHERE id=%s", (design_id,))
        bump_index_version(conn)
        conn.commit()
        visual_engine.sync_index_from_db(conn)

    for sp, tp, fp in paths:
        for rel in (sp, tp, fp):
            if rel:
                try:
                    (UPLOAD_DIR / rel).unlink(missing_ok=True)
                except Exception:
                    pass
    return jsonify(ok=True)


@app.route("/api/designs/<design_id>/images/<img_id>", methods=["DELETE"])
@require_auth(roles=("Administrator", "Catalog Manager"))
def api_delete_design_image(design_id: str, img_id: str):
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM design_images WHERE id=%s AND design_id=%s RETURNING stored_path, thumb_path, feature_path, is_primary",
                (img_id, design_id),
            )
            row = cur.fetchone()
            if not row:
                return jsonify(error="Image not found"), 404
            if row[3]:
                cur.execute(
                    """
                    UPDATE design_images SET is_primary=true
                    WHERE id = (SELECT id FROM design_images WHERE design_id=%s ORDER BY sort_order ASC, created_at ASC LIMIT 1)
                    """,
                    (design_id,),
                )
        bump_index_version(conn)
        conn.commit()
        visual_engine.sync_index_from_db(conn)
    for rel in row[:3]:
        if rel:
            try:
                (UPLOAD_DIR / rel).unlink(missing_ok=True)
            except Exception:
                pass
    return jsonify(ok=True, design=_hydrate_designs(conn, [design_id]).get(design_id))


@app.route("/api/designs/<design_id>/images/<img_id>/primary", methods=["POST"])
@require_auth(roles=("Administrator", "Catalog Manager"))
def api_set_primary_image(design_id: str, img_id: str):
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE design_images SET is_primary=false WHERE design_id=%s", (design_id,))
            cur.execute("UPDATE design_images SET is_primary=true WHERE id=%s AND design_id=%s", (img_id, design_id))
        conn.commit()
        return jsonify(ok=True, design=_hydrate_designs(conn, [design_id]).get(design_id))


@app.route("/api/designs/bulk-upload", methods=["POST"])
@require_auth(roles=("Administrator", "Catalog Manager"))
def api_bulk_upload():
    """Rapidly add dozens/hundreds of jewellery photos into a category & sub-style with instant AI indexing."""
    category_id = str(request.form.get("category_id") or "").strip()
    subcategory_id = str(request.form.get("subcategory_id") or "").strip() or None
    primary_carat = str(request.form.get("primary_carat") or "22K").strip() or "22K"
    avail_raw = request.form.get("available_carats") or ""
    try:
        available_carats = json.loads(avail_raw) if avail_raw.startswith("[") else [c.strip() for c in avail_raw.split(",") if c.strip()]
    except Exception:
        available_carats = [primary_carat]
    if not available_carats:
        available_carats = [primary_carat]
    metal_color = str(request.form.get("metal_color") or "Yellow Gold").strip()
    making_style = str(request.form.get("making_style") or "").strip()
    hallmark = str(request.form.get("hallmark") or "BIS 916 HUID").strip()
    bom_prefix = str(request.form.get("bom_prefix") or "").strip().upper()
    files = request.files.getlist("photos")

    if not category_id or not files:
        return jsonify(error="Select a category and at least one photo."), 400

    created = []
    errors = []
    with db() as conn:
        for f in files:
            if not f or not f.filename:
                continue
            raw = f.read()
            if not raw:
                continue
            try:
                stem = Path(f.filename).stem
                clean_name = re.sub(r"[_\-]+", " ", stem).strip().title()[:120] or "Jewellery Design"
                did = f"dsn_{uuid.uuid4().hex[:12]}"
                code = _generate_design_code(conn, category_id, subcategory_id)
                bom_code = f"{bom_prefix}-{code.split('-')[-1]}" if bom_prefix else ""
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO designs(
                            id, category_id, subcategory_id, name, design_code, bom_code,
                            primary_carat, available_carats, metal_type, metal_color, making_style,
                            hallmark, stock_status, created_by
                        )
                        VALUES(%s, %s, %s, %s, %s, %s, %s, %s::jsonb, 'Gold', %s, %s, %s, 'In Stock', %s)
                        """,
                        (
                            did, category_id, subcategory_id, clean_name, code, bom_code,
                            primary_carat, json.dumps(available_carats), metal_color, making_style,
                            hallmark, request.current_user["username"],
                        ),
                    )
                img_info = _store_and_index_design_image(conn, did, raw, f.filename, is_primary=True, sort_order=0)
                created.append({"id": did, "name": clean_name, "design_code": code, "thumb_url": img_info["thumb_url"]})
            except Exception as exc:
                errors.append({"file": f.filename, "error": str(exc)})
        if created:
            bump_index_version(conn)
            conn.commit()
            visual_engine.sync_index_from_db(conn)
    return jsonify(ok=True, created_count=len(created), created=created, errors=errors)


@app.route("/api/designs/import-from-url", methods=["POST"])
@require_auth(roles=("Administrator", "Catalog Manager"))
def api_import_from_url():
    """1-click save an Internet Visual Search result directly into the user's jewellery catalog."""
    data = request.get_json(silent=True) or {}
    image_url = str(data.get("image_url") or "").strip()
    category_id = str(data.get("category_id") or "").strip()
    subcategory_id = str(data.get("subcategory_id") or "").strip() or None
    name = str(data.get("name") or "Imported Reference Design").strip()[:160]
    source_url = str(data.get("source_url") or "").strip()[:500]
    primary_carat = str(data.get("primary_carat") or "22K").strip() or "22K"

    if not image_url or not category_id:
        return jsonify(error="Image URL and Category are required."), 400

    raw, ctype = fetch_remote_image_safely(image_url, max_bytes=12 * 1024 * 1024, timeout=12)
    if not raw:
        return jsonify(error="Could not download the reference image safely from that source."), 400

    ext = ".png" if "png" in ctype else (".webp" if "webp" in ctype else ".jpg")
    did = f"dsn_{uuid.uuid4().hex[:12]}"
    with db() as conn:
        code = _generate_design_code(conn, category_id, subcategory_id)
        notes = f"Imported from web reference: {source_url}" if source_url else "Imported from internet visual search"
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO designs(
                    id, category_id, subcategory_id, name, design_code,
                    primary_carat, available_carats, metal_type, metal_color,
                    stock_status, notes, created_by
                )
                VALUES(%s, %s, %s, %s, %s, %s, %s::jsonb, 'Gold', 'Yellow Gold', 'Made to Order', %s, %s)
                """,
                (did, category_id, subcategory_id, name, code, primary_carat, json.dumps([primary_carat]), notes, request.current_user["username"]),
            )
        _store_and_index_design_image(conn, did, raw, f"imported{ext}", is_primary=True, sort_order=0)
        bump_index_version(conn)
        conn.commit()
        visual_engine.sync_index_from_db(conn)
        return jsonify(ok=True, design=_hydrate_designs(conn, [did])[did]), 201


@app.route("/api/catalog/export-csv")
@require_auth(roles=("Administrator", "Catalog Manager"))
def api_export_csv():
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM designs ORDER BY created_at DESC")
            ids = [r[0] for r in cur.fetchall()]
        hydrated = _hydrate_designs(conn, ids, hide_internal=False)

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "Design Code", "BOM Code", "SKU", "Mold No", "Name", "Category", "Sub-Style",
        "Primary Carat", "Available Carats", "Metal Type", "Metal Color", "Finish", "Making Style",
        "Gross Weight (g)", "Net Weight (g)", "Min Weight (g)", "Max Weight (g)", "Stone Weight (ct)",
        "Length", "Width (mm)", "Thickness (mm)", "Size", "Lock Type", "Stone Details", "Hallmark",
        "Wastage %", "Making Charge", "Lead Time (Days)", "MOQ", "Gender", "Collection", "Stock Status", "Tags", "Notes",
    ])
    for i in ids:
        d = hydrated.get(i)
        if not d:
            continue
        writer.writerow([
            d["design_code"], d["bom_code"], d["sku_code"], d["mold_no"], d["name"],
            d["category_name"], d["subcategory_name"], d["primary_carat"],
            ", ".join(d["available_carats"]), d["metal_type"], d["metal_color"], d["finish"],
            d["making_style"], d["gross_weight_g"] or "", d["net_weight_g"] or "",
            d["min_weight_g"] or "", d["max_weight_g"] or "", d["stone_weight_ct"] or "",
            d["length_value"], d["width_mm"], d["thickness_mm"], d["size_value"],
            d["lock_type"], d["stone_details"], d["hallmark"], d["wastage_pct"] or "",
            d["making_charge"], d["lead_time_days"] or "", d["moq"] or "",
            d["gender"], d["collection"], d["stock_status"], ", ".join(d["tags"]), d["notes"],
        ])
    resp = Response(buf.getvalue(), mimetype="text/csv; charset=utf-8")
    resp.headers["Content-Disposition"] = f'attachment; filename="swarnshilp-catalog-{datetime.now().strftime("%Y%m%d")}.csv"'
    return resp


# ---------------------------------------------------------------------------
# Visual Item Search (Core Magic) & Internet Reverse-Image Search
# ---------------------------------------------------------------------------

def _cleanup_old_temp_queries():
    cutoff = time.time() - 7200  # 2 hours
    try:
        for p in TEMP_LENS_DIR.glob("*.jpg"):
            if p.stat().st_mtime < cutoff:
                p.unlink(missing_ok=True)
    except Exception:
        pass


def _extract_uploaded_query_bytes() -> Tuple[bytes, Optional[Tuple[float, float, float, float]]]:
    """Read uploaded photo bytes (file or base64) and optional normalized crop box."""
    raw = b""
    if "photo" in request.files and request.files["photo"]:
        raw = request.files["photo"].read()
    elif request.is_json:
        b64 = str((request.get_json(silent=True) or {}).get("image_base64") or "")
        if "," in b64:
            b64 = b64.split(",", 1)[1]
        if b64:
            raw = base64.b64decode(b64)
    crop = None
    src = request.form if request.form else (request.get_json(silent=True) or {})
    try:
        cx, cy, cw, ch = float(src.get("crop_x")), float(src.get("crop_y")), float(src.get("crop_w")), float(src.get("crop_h"))
        if 0.0 <= cx < 1.0 and 0.0 <= cy < 1.0 and cw > 0.05 and ch > 0.05:
            crop = (cx, cy, min(1.0 - cx, cw), min(1.0 - cy, ch))
    except Exception:
        pass
    return raw, crop


@app.route("/api/search/visual", methods=["POST"])
@require_auth(allow_public_showroom=True)
def api_visual_search():
    """
    Upload any customer photo -> finds exact same design FIRST (Preference #1),
    followed by visually similar ('miltya jultya') designs, with instant filters
    and a seamless query_id for 1-click Internet Reverse-Image Search!
    """
    raw_bytes, crop = _extract_uploaded_query_bytes()
    if not raw_bytes or len(raw_bytes) < 128:
        return jsonify(error="Please upload or capture a jewellery photo to search."), 400

    try:
        pil_img, w, h, sha256_hex = load_and_normalize_image(raw_bytes)
    except Exception as exc:
        return jsonify(error=f"Unsupported or corrupted image file: {exc}"), 400

    if crop:
        cx, cy, cw, ch = crop
        pil_img = pil_img.crop((int(cx * w), int(cy * h), int((cx + cw) * w), int((cy + ch) * h)))
        # Re-hash cropped image bytes while keeping original sha256 only if full frame
        sha256_hex = hashlib.sha256(pil_img.tobytes()).hexdigest()

    src = request.form if request.form else (request.get_json(silent=True) or {})
    filters = {
        "category_id": src.get("category_id"),
        "subcategory_id": src.get("subcategory_id"),
        "carat": src.get("carat"),
        "min_weight": _safe_num(src.get("min_weight")),
        "max_weight": _safe_num(src.get("max_weight")),
    }
    limit = min(100, max(10, _safe_int(src.get("limit")) or 60))

    with db() as conn:
        cfg = get_company_settings(conn)
        hide_internal = _should_hide_internal(conn, request.current_user)
        min_score = float(_safe_num(src.get("min_score")) or cfg.get("min_similarity_threshold", 42.0))
        visual_engine.sync_index_from_db(conn)
        res = visual_engine.search_image(
            raw_bytes=raw_bytes,
            pil_img=pil_img,
            sha256_hex=sha256_hex,
            upload_root=UPLOAD_DIR,
            filters=filters,
            limit=limit,
            min_score=min_score,
        )

        # Hydrate matched designs
        match_ids = [m["design_id"] for m in res["matches"]]
        hydrated = _hydrate_designs(conn, match_ids, hide_internal=hide_internal)
        enriched_matches = []
        for m in res["matches"]:
            d = hydrated.get(m["design_id"])
            if not d:
                continue
            item = dict(d)
            item["match"] = {
                "tier": m["match_tier"],
                "score": m["score"],
                "reason": m["reason"],
                "matched_image_id": m["matched_image_id"],
                "matched_thumb_url": f"/api/media/thumb/{m['matched_image_id']}",
                "signals": m["signals"],
            }
            enriched_matches.append(item)

        # Save temporary query JPEG so "Search Over Internet" works in 1 tap without re-upload
        _cleanup_old_temp_queries()
        query_id = secrets.token_urlsafe(16)
        q_jpeg_path = TEMP_LENS_DIR / f"{query_id}.jpg"
        q_copy = pil_img.copy()
        q_copy.thumbnail((1280, 1280), Image.Resampling.LANCZOS)
        q_copy.save(q_jpeg_path, format="JPEG", quality=88)

        # Save tiny search history thumb
        hist_thumb_rel = ""
        try:
            ht = make_thumbnail_bytes(pil_img, max_size=180, quality=78)
            hist_id = f"sh_{uuid.uuid4().hex[:12]}"
            hist_thumb_rel = f"history_thumbs/{hist_id}.webp"
            (UPLOAD_DIR / hist_thumb_rel).write_bytes(ht)
            top_m = res["matches"][0] if res["matches"] else None
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO search_history(
                        id, username, query_thumb, detected_style,
                        top_match_design_id, top_match_tier, top_score, result_count
                    )
                    VALUES(%s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        hist_id,
                        request.current_user["username"],
                        hist_thumb_rel,
                        res["analysis"].get("primary_type", ""),
                        top_m["design_id"] if top_m else None,
                        top_m["match_tier"] if top_m else "none",
                        top_m["score"] if top_m else 0.0,
                        len(enriched_matches),
                    ),
                )
            conn.commit()
        except Exception as exc:
            logger.warning("Could not save search history: %s", exc)

        return jsonify(
            ok=True,
            query_id=query_id,
            matches=enriched_matches,
            exact_count=res["exact_count"],
            high_count=res["high_count"],
            similar_count=res["similar_count"],
            total_indexed=res["total_indexed"],
            top_score=res["top_score"],
            suggest_internet_search=res["suggest_internet_search"],
            analysis=res["analysis"],
            elapsed_ms=res["elapsed_ms"],
        )


@app.route("/api/designs/<design_id>/similar", methods=["GET"])
@require_auth(allow_public_showroom=True)
def api_design_similar(design_id: str):
    """Find visually similar designs to an existing catalog item."""
    with db() as conn:
        hide_internal = _should_hide_internal(conn, request.current_user)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT stored_path FROM design_images WHERE design_id=%s ORDER BY is_primary DESC, sort_order ASC LIMIT 1",
                (design_id,),
            )
            row = cur.fetchone()
        if not row:
            return jsonify(matches=[])
        img_path = UPLOAD_DIR / row[0]
        if not img_path.exists():
            return jsonify(matches=[])
        raw = img_path.read_bytes()
        pil_img, _, _, sha = load_and_normalize_image(raw)
        visual_engine.sync_index_from_db(conn)
        res = visual_engine.search_image(raw, pil_img, sha, UPLOAD_DIR, limit=25, min_score=40.0)
        other_matches = [m for m in res["matches"] if m["design_id"] != design_id][:18]
        hydrated = _hydrate_designs(conn, [m["design_id"] for m in other_matches], hide_internal=hide_internal)
        out = []
        for m in other_matches:
            d = hydrated.get(m["design_id"])
            if d:
                it = dict(d)
                it["match"] = {"tier": m["match_tier"], "score": m["score"], "reason": m["reason"]}
                out.append(it)
        return jsonify(matches=out, elapsed_ms=res["elapsed_ms"])


@app.route("/api/search/internet", methods=["POST"])
@require_auth(allow_public_showroom=True)
def api_internet_search():
    """Search over the internet for exact matching jewellery design photos."""
    src = request.form if request.form else (request.get_json(silent=True) or {})
    query_id = re.sub(r"[^A-Za-z0-9_-]", "", str(src.get("query_id") or ""))
    custom_query = str(src.get("custom_query") or "").strip()[:180]
    preferred_provider = str(src.get("provider") or "").strip().lower()

    pil_img = None
    if query_id:
        qpath = TEMP_LENS_DIR / f"{query_id}.jpg"
        if qpath.exists():
            pil_img, _, _, _ = load_and_normalize_image(qpath.read_bytes())

    if pil_img is None:
        raw_bytes, crop = _extract_uploaded_query_bytes()
        if not raw_bytes:
            return jsonify(error="Upload a photo or run a visual search first."), 400
        pil_img, w, h, _ = load_and_normalize_image(raw_bytes)
        if crop:
            cx, cy, cw, ch = crop
            pil_img = pil_img.crop((int(cx * w), int(cy * h), int((cx + cw) * w), int((cy + ch) * h)))
        query_id = secrets.token_urlsafe(16)
        q_copy = pil_img.copy()
        q_copy.thumbnail((1280, 1280), Image.Resampling.LANCZOS)
        q_copy.save(TEMP_LENS_DIR / f"{query_id}.jpg", format="JPEG", quality=88)

    with db() as conn:
        inet_cfg = get_internet_settings(conn, include_secrets=True)

    # Build self-hosted public temp image URL if PUBLIC_BASE_URL is set
    local_public_url = ""
    if inet_cfg.get("public_base_url") and query_id:
        sig = sign_token(f"lens:{query_id}")
        local_public_url = f"{inet_cfg['public_base_url']}/api/temp-lens/{query_id}.jpg?sig={sig}"

    res = run_internet_visual_search(
        pil_img=pil_img,
        visual_engine=visual_engine,
        config=inet_cfg,
        local_public_url=local_public_url,
        custom_query=custom_query,
        preferred_provider=preferred_provider,
    )

    # Attach signed safe proxy URL for each web thumbnail so images load cleanly on iOS/Android Safari
    def _attach_proxy(items: List[Dict[str, Any]]) -> None:
        for it in items:
            raw_u = it.get("thumbnail_url") or it.get("image_url") or ""
            if raw_u.startswith("http"):
                sig = sign_token(f"proxy:{raw_u}")
                it["proxy_thumb_url"] = f"/api/proxy-image?u={urllib.parse.quote(raw_u, safe='')}&sig={sig}"
            else:
                it["proxy_thumb_url"] = ""

    _attach_proxy(res["exact_matches"])
    _attach_proxy(res["visual_matches"])

    return jsonify(ok=True, query_id=query_id, **res)


@app.route("/api/search/history")
@require_auth(allow_public_showroom=True)
def api_search_history():
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT sh.id, sh.query_thumb, sh.detected_style, sh.top_match_design_id,
                       sh.top_match_tier, sh.top_score, sh.result_count, sh.created_at,
                       d.name, d.design_code
                FROM search_history sh
                LEFT JOIN designs d ON d.id = sh.top_match_design_id
                ORDER BY sh.created_at DESC
                LIMIT 16
                """
            )
            items = []
            for r in cur.fetchall():
                items.append({
                    "id": r[0],
                    "thumb_url": f"/api/media/history/{r[0]}" if r[1] else "",
                    "detected_style": r[2],
                    "top_match_design_id": r[3],
                    "top_match_tier": r[4],
                    "top_score": float(r[5] or 0),
                    "result_count": int(r[6] or 0),
                    "created_at": r[7].isoformat() if r[7] else "",
                    "top_design_name": r[8] or "",
                    "top_design_code": r[9] or "",
                })
        return jsonify(history=items)


# ---------------------------------------------------------------------------
# Media Serving & Safe Image Proxy
# ---------------------------------------------------------------------------

@app.route("/api/media/thumb/<img_id>")
@require_auth(allow_public_showroom=True)
def serve_thumb(img_id: str):
    safe_id = re.sub(r"[^A-Za-z0-9_-]", "", img_id)
    path = THUMBS_DIR / f"{safe_id}.webp"
    if not path.exists():
        abort(404)
    resp = send_file(path, mimetype="image/webp")
    resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return resp


@app.route("/api/media/original/<img_id>")
@require_auth(allow_public_showroom=True)
def serve_original(img_id: str):
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT stored_path, mime_type, original_filename FROM design_images WHERE id=%s", (img_id,))
            row = cur.fetchone()
    if not row:
        abort(404)
    full = (UPLOAD_DIR / row[0]).resolve()
    if not str(full).startswith(str(UPLOAD_DIR.resolve())) or not full.exists():
        abort(404)
    download = request.args.get("download") in ("1", "true")
    resp = send_file(
        full,
        mimetype=row[1] or "image/jpeg",
        as_attachment=download,
        download_name=row[2] or full.name,
    )
    resp.headers["Cache-Control"] = "private, max-age=86400"
    return resp


@app.route("/api/media/history/<hist_id>")
@require_auth(allow_public_showroom=True)
def serve_history_thumb(hist_id: str):
    safe_id = re.sub(r"[^A-Za-z0-9_-]", "", hist_id)
    path = HISTORY_THUMBS_DIR / f"{safe_id}.webp"
    if not path.exists():
        abort(404)
    return send_file(path, mimetype="image/webp")


@app.route("/api/temp-lens/<query_id>.jpg")
def serve_temp_lens(query_id: str):
    safe_id = re.sub(r"[^A-Za-z0-9_-]", "", query_id)
    sig = request.args.get("sig", "")
    if not hmac.compare_digest(sig, sign_token(f"lens:{safe_id}")):
        abort(403)
    path = TEMP_LENS_DIR / f"{safe_id}.jpg"
    if not path.exists() or (time.time() - path.stat().st_mtime) > 900:
        abort(404)
    return send_file(path, mimetype="image/jpeg")


@app.route("/api/proxy-image")
@require_auth(allow_public_showroom=True)
def api_proxy_image():
    url = request.args.get("u", "")
    sig = request.args.get("sig", "")
    if not url or not hmac.compare_digest(sig, sign_token(f"proxy:{url}")):
        abort(403)
    data, ctype = fetch_remote_image_safely(url, max_bytes=4 * 1024 * 1024, timeout=6)
    if not data:
        abort(404)
    resp = Response(data, mimetype=ctype if ctype.startswith("image/") else "image/jpeg")
    resp.headers["Cache-Control"] = "private, max-age=3600"
    return resp


# ---------------------------------------------------------------------------
# Settings, Users, Re-Index, and Backup / Restore
# ---------------------------------------------------------------------------

@app.route("/api/settings", methods=["GET"])
@require_auth(roles=("Administrator",))
def api_get_settings():
    with db() as conn:
        return jsonify(
            company=get_company_settings(conn),
            internet=get_internet_settings(conn, include_secrets=False),
            visual_engine=visual_engine.get_status(),
            reindex=_REINDEX_STATE,
        )


@app.route("/api/settings", methods=["PUT"])
@require_auth(roles=("Administrator",))
def api_update_settings():
    data = request.get_json(silent=True) or {}
    with db() as conn:
        if isinstance(data.get("company"), dict):
            cur_c = get_company_settings(conn)
            upd = data["company"]
            cur_c["company_name"] = str(upd.get("company_name") or cur_c["company_name"]).strip()[:120]
            cur_c["brand_tagline"] = str(upd.get("brand_tagline") or cur_c["brand_tagline"]).strip()[:160]
            cur_c["site_name"] = str(upd.get("site_name") or cur_c["site_name"]).strip()[:120]
            cur_c["default_code_prefix"] = re.sub(r"[^A-Z0-9]", "", str(upd.get("default_code_prefix") or cur_c["default_code_prefix"]).upper())[:6] or "SS"
            cur_c["showroom_public_mode"] = bool(upd.get("showroom_public_mode", cur_c["showroom_public_mode"]))
            cur_c["hide_bom_for_sales"] = bool(upd.get("hide_bom_for_sales", cur_c["hide_bom_for_sales"]))
            cur_c["min_similarity_threshold"] = min(85.0, max(20.0, float(upd.get("min_similarity_threshold") or cur_c["min_similarity_threshold"])))
            set_app_state(conn, "company_settings", cur_c)

        if isinstance(data.get("internet"), dict):
            raw = get_app_state(conn, "internet_search_settings", {})
            if not isinstance(raw, dict):
                raw = {}
            iu = data["internet"]
            raw["provider"] = str(iu.get("provider") or raw.get("provider") or "auto").strip().lower()
            raw["country_gl"] = str(iu.get("country_gl") or raw.get("country_gl") or "in").strip().lower()[:5]
            raw["public_base_url"] = str(iu.get("public_base_url") if "public_base_url" in iu else raw.get("public_base_url", "")).strip().rstrip("/")
            raw["allow_ephemeral_upload"] = bool(iu.get("allow_ephemeral_upload", raw.get("allow_ephemeral_upload", True)))

            for secret_key in ("serpapi_api_key", "serper_api_key", "searchapi_api_key", "bing_visual_search_key", "imgbb_api_key"):
                if secret_key in iu:
                    val = str(iu.get(secret_key) or "").strip()
                    if val == "__CLEAR__":
                        raw[secret_key] = ""
                    elif val and not val.startswith("••••"):
                        raw[secret_key] = encrypt_secret(val)
            set_app_state(conn, "internet_search_settings", raw)

        conn.commit()
        return jsonify(
            ok=True,
            company=get_company_settings(conn),
            internet=get_internet_settings(conn, include_secrets=False),
        )


def _run_reindex_worker():
    global _REINDEX_STATE
    try:
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id, stored_path FROM design_images ORDER BY created_at DESC")
                rows = cur.fetchall()
            _REINDEX_STATE.update({"total": len(rows), "processed": 0, "errors": 0, "message": f"Indexing 0 / {len(rows)} photos..."})
            for idx, (img_id, stored_rel) in enumerate(rows, 1):
                try:
                    full = UPLOAD_DIR / stored_rel
                    if not full.exists():
                        _REINDEX_STATE["errors"] += 1
                        continue
                    pil_img, _, _, _ = load_and_normalize_image(full.read_bytes())
                    feats = visual_engine.extract_all_features(pil_img, image_id=img_id, save_akaze=True)
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            UPDATE design_images SET
                                phash=%s, dhash=%s, whash=%s,
                                clip_vec=%s, clip_crop_vec=%s, resnet_vec=%s, color_vec=%s,
                                feature_path=%s, auto_tags=%s::jsonb, indexed_at=now()
                            WHERE id=%s
                            """,
                            (
                                feats["phash"], feats["dhash"], feats["whash"],
                                vec_to_bytes(feats["clip_vec"]),
                                vec_to_bytes(feats["clip_crop_vec"]),
                                vec_to_bytes(feats["resnet_vec"]),
                                vec_to_bytes(feats["color_vec"]),
                                feats["feature_path"],
                                json.dumps(feats["analysis"].get("tags", [])),
                                img_id,
                            ),
                        )
                    if idx % 10 == 0:
                        conn.commit()
                except Exception as exc:
                    logger.warning("Reindex error for %s: %s", img_id, exc)
                    _REINDEX_STATE["errors"] += 1
                _REINDEX_STATE["processed"] = idx
                _REINDEX_STATE["message"] = f"Indexed {idx} / {len(rows)} photos..."
            bump_index_version(conn)
            conn.commit()
            visual_engine.sync_index_from_db(conn, force=True)
        _REINDEX_STATE["message"] = f"Completed: {_REINDEX_STATE['processed']} photos indexed ({_REINDEX_STATE['errors']} errors)."
    except Exception as exc:
        _REINDEX_STATE["message"] = f"Re-index failed: {exc}"
    finally:
        _REINDEX_STATE["running"] = False
        _REINDEX_STATE["finished_at"] = datetime.now(timezone.utc).isoformat()


@app.route("/api/admin/reindex", methods=["POST"])
@require_auth(roles=("Administrator",))
def api_trigger_reindex():
    with _REINDEX_LOCK:
        if _REINDEX_STATE["running"]:
            return jsonify(ok=True, status=_REINDEX_STATE)
        _REINDEX_STATE.update({
            "running": True,
            "processed": 0,
            "total": 0,
            "errors": 0,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "finished_at": None,
            "message": "Starting AI visual re-index...",
        })
        threading.Thread(target=_run_reindex_worker, daemon=True).start()
    return jsonify(ok=True, status=_REINDEX_STATE)


@app.route("/api/admin/reindex-status")
@require_auth(roles=("Administrator",))
def api_reindex_status():
    return jsonify(status=_REINDEX_STATE, visual_engine=visual_engine.get_status())


# --- Users Management ---

@app.route("/api/users", methods=["GET"])
@require_auth(roles=("Administrator",))
def api_list_users():
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id, username, full_name, email, phone, role, enabled, created_at FROM users ORDER BY created_at ASC")
            users = [
                {
                    "id": r[0], "username": r[1], "full_name": r[2], "email": r[3],
                    "phone": r[4], "role": r[5], "enabled": bool(r[6]),
                    "created_at": r[7].isoformat() if r[7] else "",
                }
                for r in cur.fetchall()
            ]
    return jsonify(users=users)


@app.route("/api/users", methods=["POST"])
@require_auth(roles=("Administrator",))
def api_create_user():
    data = request.get_json(silent=True) or {}
    username = str(data.get("username") or "").strip()[:80]
    full_name = str(data.get("full_name") or "").strip()[:120]
    role = str(data.get("role") or "Sales").strip()
    password = str(data.get("password") or "")
    if not re.fullmatch(r"[A-Za-z0-9._@-]{3,80}", username) or not full_name:
        return jsonify(error="Valid username and full name are required."), 400
    if role not in ("Administrator", "Catalog Manager", "Sales"):
        return jsonify(error="Invalid role."), 400
    if len(password) < 8:
        return jsonify(error="Password must be at least 8 characters."), 400
    uid = f"usr_{uuid.uuid4().hex[:12]}"
    with db() as conn:
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO users(id, username, full_name, email, phone, role, password_hash)
                    VALUES(%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        uid, username, full_name,
                        str(data.get("email") or "").strip()[:120],
                        str(data.get("phone") or "").strip()[:40],
                        role, generate_password_hash(password),
                    ),
                )
            conn.commit()
        except psycopg.errors.UniqueViolation:
            return jsonify(error="Username already exists."), 409
    return jsonify(ok=True, id=uid), 201


@app.route("/api/users/<user_id>", methods=["PUT"])
@require_auth(roles=("Administrator",))
def api_update_user(user_id: str):
    data = request.get_json(silent=True) or {}
    full_name = str(data.get("full_name") or "").strip()[:120]
    role = str(data.get("role") or "Sales").strip()
    enabled = bool(data.get("enabled", True))
    new_pw = str(data.get("password") or "")
    if role not in ("Administrator", "Catalog Manager", "Sales"):
        return jsonify(error="Invalid role."), 400
    if user_id == request.current_user["id"] and (not enabled or role != "Administrator"):
        return jsonify(error="You cannot disable or demote your own administrator account."), 400
    with db() as conn:
        with conn.cursor() as cur:
            if new_pw:
                if len(new_pw) < 8:
                    return jsonify(error="Password must be at least 8 characters."), 400
                cur.execute(
                    """
                    UPDATE users SET full_name=%s, email=%s, phone=%s, role=%s, enabled=%s,
                        password_hash=%s, auth_version=auth_version+1, updated_at=now()
                    WHERE id=%s
                    """,
                    (
                        full_name, str(data.get("email") or "").strip()[:120],
                        str(data.get("phone") or "").strip()[:40], role, enabled,
                        generate_password_hash(new_pw), user_id,
                    ),
                )
            else:
                cur.execute(
                    """
                    UPDATE users SET full_name=%s, email=%s, phone=%s, role=%s, enabled=%s, updated_at=now()
                    WHERE id=%s
                    """,
                    (
                        full_name, str(data.get("email") or "").strip()[:120],
                        str(data.get("phone") or "").strip()[:40], role, enabled, user_id,
                    ),
                )
        conn.commit()
    return jsonify(ok=True)


@app.route("/api/users/<user_id>", methods=["DELETE"])
@require_auth(roles=("Administrator",))
def api_delete_user(user_id: str):
    if user_id == request.current_user["id"]:
        return jsonify(error="You cannot delete your own account."), 400
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM users WHERE id=%s", (user_id,))
        conn.commit()
    return jsonify(ok=True)


# --- Backup & Restore ---

@app.route("/api/backups", methods=["GET"])
@require_auth(roles=("Administrator",))
def api_list_backups():
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    files = []
    for p in sorted(BACKUP_DIR.glob("swarnshilp-*.tar.gz"), key=lambda x: x.stat().st_mtime, reverse=True):
        st = p.stat()
        files.append({
            "name": p.name,
            "size_bytes": st.st_size,
            "created_at": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
        })
    return jsonify(backups=files)


@app.route("/api/backups/create", methods=["POST"])
@require_auth(roles=("Administrator",))
def api_create_backup():
    from backup import create_backup
    try:
        path = create_backup("manual")
        return jsonify(ok=True, filename=path.name, size_bytes=path.stat().st_size)
    except Exception as exc:
        return jsonify(error=f"Backup failed: {exc}"), 500


@app.route("/api/backups/download/<filename>")
@require_auth(roles=("Administrator",))
def api_download_backup(filename: str):
    if not re.fullmatch(r"swarnshilp-[a-z]+-\d{8}T\d{6}\.tar\.gz", filename):
        abort(400)
    target = BACKUP_DIR / filename
    if not target.exists():
        abort(404)
    return send_file(target, as_attachment=True, download_name=filename)


@app.route("/api/backups/restore", methods=["POST"])
@require_auth(roles=("Administrator",))
def api_restore_backup():
    confirm = str(request.form.get("confirm") or "").strip()
    if confirm != "RESTORE":
        return jsonify(error="Type RESTORE to confirm archive restoration."), 400
    f = request.files.get("archive")
    if not f or not f.filename:
        return jsonify(error="Upload a Swarnshilp backup .tar.gz file."), 400

    from backup import create_backup
    try:
        RESTORE_LOCK_PATH.write_text("restoring", encoding="utf-8")
        create_backup("manual")
        with tempfile.TemporaryDirectory(prefix="swarnshilp-restore-") as tmp:
            arch = Path(tmp) / "upload.tar.gz"
            extract_dir = Path(tmp) / "extracted"
            f.save(arch)
            subprocess.run(["python3", str(ROOT / "restore_archive.py"), str(arch), str(extract_dir)], check=True, timeout=300)
            subprocess.run(
                ["pg_restore", "--clean", "--if-exists", "--no-owner", "--dbname", DATABASE_URL, str(extract_dir / "database.dump")],
                check=True,
                timeout=600,
            )
            # Replace uploads cleanly
            src_up = extract_dir / "uploads"
            for child in list(UPLOAD_DIR.iterdir()):
                if child.name == "temp_lens":
                    continue
                if child.is_dir():
                    shutil.rmtree(child, ignore_errors=True)
                else:
                    child.unlink(missing_ok=True)
            if src_up.exists():
                for child in src_up.iterdir():
                    dst = UPLOAD_DIR / child.name
                    if child.is_dir():
                        shutil.copytree(child, dst, dirs_exist_ok=True)
                    else:
                        shutil.copy2(child, dst)
        with db() as conn:
            visual_engine.sync_index_from_db(conn, force=True)
        return jsonify(ok=True, message="Backup restored successfully. Please refresh.")
    except Exception as exc:
        return jsonify(error=f"Restore failed: {exc}"), 500
    finally:
        RESTORE_LOCK_PATH.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# Boot Initialization
# ---------------------------------------------------------------------------

def _bg_preload_models():
    try:
        visual_engine.ensure_models()
    except Exception as exc:
        logger.warning("Background model preload note: %s", exc)


init_db()
threading.Thread(target=_bg_preload_models, daemon=True).start()


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000, debug=False)
