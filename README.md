# Swarnshilp · Jewellery Visual Catalog & AI Design Finder

A self-hosted, Docker-based **Mobile PWA (Android & iOS compatible) + Luxury Web Catalog** with a **4-Stage AI Visual Item Search Engine** and **Internet Reverse-Image Search** built specifically for jewellery manufacturers, wholesalers, and showrooms.

---

## Key Features

### 1. Hierarchical Jewellery Catalog
- **Unlimited Dynamic Categories** — Pre-loaded with **Chains, Kada, Bangle, Rings, Mangalsutra, Necklace & Sets, Earrings, Bracelets**, and editable/extensible anytime.
- **Unlimited Subcategories / Sub-Styles** — e.g. under *Chains*: Nawabi, Indo-Italian, Lotus, Rope, Box, Figaro, Franco, Machine Chain, Hollow/Popcorn, Hand-Made.
- **Complete Jewellery Specifications**:
  - Exact lossless **Original High-Resolution Photos** (+ multiple angle photos & crisp auto-thumbnails, including iPhone `.heic` support)
  - **Design Code** (auto-generated from Category + Sub-style prefix or custom), **BOM Code**, **SKU**, **Mold / Die No.**
  - **Carat / Purity Options** (`14K`, `18K`, `20K`, `22K`, `24K`, `925 Silver`, `Platinum` — multi-select!)
  - **Gross Weight, Net Weight, Weight Range (Min–Max g), Stone Weight (ct)**
  - **Length, Width/Gauge (mm), Thickness (mm), Size (Bangle/Ring/Kada)**
  - **Metal Color/Tone, Surface Finish, Making Style/Technique, Lock/Clasp Type, Stones/Diamonds, BIS Hallmark**
  - **Wastage %, Making Charge, Lead Time, MOQ, Gender, Collection, Stock Status, Tags, Notes, and unlimited Custom Key-Value Parameters**
- **Bulk Multi-Photo Upload** — Upload 50–200 photos in batches to rapidly index thousands of designs.
- **Showroom Mode Toggle** — 1-tap hides internal BOM codes, wastage %, and making charges while presenting designs to a customer on mobile/tablet.
- **WhatsApp Share & Print Spec Sheet** + **CSV Export**.

### 2. AI Visual Item Search (Homepage — Preference #1 Exact Match!)
Upload a customer photo (camera capture on mobile, gallery upload, drag & drop, or `Ctrl+V` clipboard paste from WhatsApp Web) with optional interactive cropping:
1. **Stage 1 — SHA-256 Exact File Match** (`100%` instant hit)
2. **Stage 2 — Perceptual Multi-Hash (`pHash + dHash + wHash`) + OpenCV AKAZE Local Keypoint RANSAC Homography** (proves an exact catalog design even if forwarded on WhatsApp, resized, cropped, rotated, or screenshotted!)
3. **Stage 3 — Dual ONNX Neural Embeddings (`CLIP ViT-B/32` Full + Foreground Crop + `ResNet50`)** running fast on CPU (~250ms across 10,000+ designs!)
4. **Stage 4 — Jewellery Lab/HSV Metal-Tone & Edge-Texture Descriptor**
- **Strict Preference #1**: If the exact design already exists in your catalog, it ALWAYS ranks **#1** in a highlighted **Exact Match** spotlight card, followed by visually similar (*miltya jultya*) designs filterable by Category, Sub-style, Carat, and Weight!

### 3. Search Over Internet (Reverse Visual Search)
When an uploaded customer design is not present in your catalog (or anytime you tap **Search Over Internet**):
- **Works Out of the Box (Zero API Key)**: Uses local CLIP zero-shot jewellery analysis + live web image discovery + **local AI visual re-ranking** against your uploaded photo, plus 1-tap **Google Lens / Bing Visual / Yandex Visual / Pinterest** buttons.
- **Live In-App Google Lens Exact Match (Recommended)**: Paste a free API key from **Serper.dev** (2,500 free searches), **SerpAPI**, **SearchApi.io**, or **Microsoft Bing Visual Search** in **Settings → Internet Visual Search** (encrypted in PostgreSQL!) to display exact matching internet photos directly inside the app!
- **1-Click Import to Catalog**: Import any matching web photo directly into any Category & Sub-style.

### 4. Mobile PWA (Android & iPhone / iPad)
- Full `manifest.json` + Service Worker (`sw.js`) + iOS `apple-touch-icon` + Android maskable icons + bottom mobile tab navigation + direct rear camera capture (`capture="environment"`).
- **Android (Chrome/Edge)**: Tap the **Install App** banner or `⋮ → Install app`.
- **iPhone / iPad (Safari)**: Tap **Share (`⎋`) → Add to Home Screen**.
- **LAN HTTPS Root CA**: Download `swarnshilp-server-ca.crt` right from the app's **📱 Mobile App** guide to trust self-signed LAN HTTPS on phones.

---

## Install on Ubuntu Server (Docker — Same as Northstar)

Copy this folder onto Ubuntu Server 22.04 or 24.04 and run:

```bash
sudo bash install.sh
```

- Installs Docker Engine & Compose if not present.
- Deploys to `/opt/swarnshilp-catalog` on default ports **8948 (HTTP)** and **8949 (HTTPS)** (safely coexists alongside Northstar on 8898/8899/8848/8849!).
- Generates private `.env` secrets and a local Root CA + SAN HTTPS certificate.
- Pre-caches the ONNX Visual AI models inside the Docker image during build.
- Enables automatic daily, weekly, and monthly systemd backups.

Override domain or ports if desired:

```bash
sudo env APP_FQDN=catalog.yourcompany.com HTTP_PORT=8948 HTTPS_PORT=8949 bash install.sh
```

### Remote Access (Cloudflare Tunnel — Optional)
To access the PWA from Android/iPhone anywhere on 4G/5G with automatic trusted HTTPS:
1. Add `CLOUDFLARE_TUNNEL_TOKEN=...` (and `PUBLIC_BASE_URL=https://catalog.yourcompany.com`) to `/opt/swarnshilp-catalog/.env`.
2. Run:
   ```bash
   cd /opt/swarnshilp-catalog
   sudo docker compose --profile tunnel up -d
   ```

---

## Maintenance Commands

```bash
# Update code without losing database, photos, or .env
sudo bash update.sh

# View container status & logs
cd /opt/swarnshilp-catalog
sudo docker compose ps
sudo docker compose logs -f app web

# Manual backup & CLI restore
sudo /opt/swarnshilp-catalog/backup.sh manual
sudo /opt/swarnshilp-catalog/restore.sh /opt/swarnshilp-catalog/backups/<file.tar.gz>

# Reset Administrator password via CLI
sudo docker exec -it swarnshilp-catalog-app-1 python reset_admin_password.py
```
