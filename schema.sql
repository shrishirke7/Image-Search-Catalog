CREATE TABLE IF NOT EXISTS app_state (
  key text PRIMARY KEY,
  value jsonb NOT NULL DEFAULT '{}'::jsonb,
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS users (
  id text PRIMARY KEY,
  username text UNIQUE NOT NULL,
  full_name text NOT NULL,
  email text NOT NULL DEFAULT '',
  phone text NOT NULL DEFAULT '',
  role text NOT NULL DEFAULT 'Sales' CHECK (role IN ('Administrator', 'Catalog Manager', 'Sales')),
  password_hash text NOT NULL,
  recovery_hashes jsonb NOT NULL DEFAULT '[]'::jsonb,
  auth_version integer NOT NULL DEFAULT 0,
  enabled boolean NOT NULL DEFAULT true,
  preferences jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS user_sessions (
  sid text PRIMARY KEY,
  username text NOT NULL,
  auth_version integer NOT NULL DEFAULT 0,
  created_at timestamptz NOT NULL DEFAULT now(),
  last_seen_at timestamptz NOT NULL DEFAULT now(),
  client_ip text NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS user_sessions_user_idx ON user_sessions(username);

CREATE TABLE IF NOT EXISTS login_attempts (
  client_ip inet PRIMARY KEY,
  failures integer NOT NULL DEFAULT 0,
  blocked_until timestamptz
);

CREATE TABLE IF NOT EXISTS recovery_attempts (
  client_ip inet NOT NULL,
  username_hash text NOT NULL,
  failures integer NOT NULL DEFAULT 0,
  blocked_until timestamptz,
  PRIMARY KEY (client_ip, username_hash)
);

CREATE TABLE IF NOT EXISTS categories (
  id text PRIMARY KEY,
  name text NOT NULL,
  slug text UNIQUE NOT NULL,
  code_prefix text NOT NULL DEFAULT '',
  icon text NOT NULL DEFAULT '✦',
  description text NOT NULL DEFAULT '',
  cover_image text NOT NULL DEFAULT '',
  sort_order integer NOT NULL DEFAULT 0,
  is_active boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS categories_sort_idx ON categories(sort_order, name);

CREATE TABLE IF NOT EXISTS subcategories (
  id text PRIMARY KEY,
  category_id text NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
  name text NOT NULL,
  slug text NOT NULL,
  code_prefix text NOT NULL DEFAULT '',
  description text NOT NULL DEFAULT '',
  cover_image text NOT NULL DEFAULT '',
  sort_order integer NOT NULL DEFAULT 0,
  is_active boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(category_id, slug)
);
CREATE INDEX IF NOT EXISTS subcategories_cat_idx ON subcategories(category_id, sort_order, name);

CREATE TABLE IF NOT EXISTS designs (
  id text PRIMARY KEY,
  category_id text NOT NULL REFERENCES categories(id) ON DELETE RESTRICT,
  subcategory_id text REFERENCES subcategories(id) ON DELETE SET NULL,
  name text NOT NULL,
  design_code text UNIQUE NOT NULL,
  bom_code text NOT NULL DEFAULT '',
  sku_code text NOT NULL DEFAULT '',
  mold_no text NOT NULL DEFAULT '',
  primary_carat text NOT NULL DEFAULT '22K',
  available_carats jsonb NOT NULL DEFAULT '["22K"]'::jsonb,
  metal_type text NOT NULL DEFAULT 'Gold',
  metal_color text NOT NULL DEFAULT 'Yellow Gold',
  finish text NOT NULL DEFAULT 'High Polish',
  making_style text NOT NULL DEFAULT '',
  gross_weight_g numeric(10,3),
  net_weight_g numeric(10,3),
  min_weight_g numeric(10,3),
  max_weight_g numeric(10,3),
  stone_weight_ct numeric(10,3),
  length_value text NOT NULL DEFAULT '',
  width_mm text NOT NULL DEFAULT '',
  thickness_mm text NOT NULL DEFAULT '',
  size_value text NOT NULL DEFAULT '',
  lock_type text NOT NULL DEFAULT '',
  stone_details text NOT NULL DEFAULT '',
  hallmark text NOT NULL DEFAULT 'BIS 916 HUID',
  wastage_pct numeric(6,2),
  making_charge text NOT NULL DEFAULT '',
  lead_time_days integer,
  moq integer DEFAULT 1,
  gender text NOT NULL DEFAULT 'Unisex',
  collection text NOT NULL DEFAULT '',
  stock_status text NOT NULL DEFAULT 'In Stock',
  tags jsonb NOT NULL DEFAULT '[]'::jsonb,
  extra_specs jsonb NOT NULL DEFAULT '{}'::jsonb,
  notes text NOT NULL DEFAULT '',
  is_featured boolean NOT NULL DEFAULT false,
  created_by text NOT NULL DEFAULT '',
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS designs_category_idx ON designs(category_id);
CREATE INDEX IF NOT EXISTS designs_subcategory_idx ON designs(subcategory_id);
CREATE INDEX IF NOT EXISTS designs_code_idx ON designs(lower(design_code));
CREATE INDEX IF NOT EXISTS designs_bom_idx ON designs(lower(bom_code));
CREATE INDEX IF NOT EXISTS designs_created_idx ON designs(created_at DESC);

CREATE TABLE IF NOT EXISTS design_images (
  id text PRIMARY KEY,
  design_id text NOT NULL REFERENCES designs(id) ON DELETE CASCADE,
  is_primary boolean NOT NULL DEFAULT false,
  sort_order integer NOT NULL DEFAULT 0,
  original_filename text NOT NULL DEFAULT '',
  stored_path text NOT NULL,
  thumb_path text NOT NULL,
  mime_type text NOT NULL DEFAULT 'image/jpeg',
  file_size bigint NOT NULL DEFAULT 0,
  width integer NOT NULL DEFAULT 0,
  height integer NOT NULL DEFAULT 0,
  sha256 text NOT NULL,
  phash text NOT NULL DEFAULT '',
  dhash text NOT NULL DEFAULT '',
  whash text NOT NULL DEFAULT '',
  clip_vec bytea,
  clip_crop_vec bytea,
  resnet_vec bytea,
  color_vec bytea,
  feature_path text NOT NULL DEFAULT '',
  auto_tags jsonb NOT NULL DEFAULT '[]'::jsonb,
  indexed_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS design_images_design_idx ON design_images(design_id, is_primary DESC, sort_order);
CREATE INDEX IF NOT EXISTS design_images_sha256_idx ON design_images(sha256);
CREATE INDEX IF NOT EXISTS design_images_phash_idx ON design_images(phash);

CREATE TABLE IF NOT EXISTS search_history (
  id text PRIMARY KEY,
  username text NOT NULL DEFAULT '',
  query_thumb text NOT NULL DEFAULT '',
  detected_style text NOT NULL DEFAULT '',
  top_match_design_id text,
  top_match_tier text NOT NULL DEFAULT 'none',
  top_score numeric(5,2) DEFAULT 0,
  result_count integer NOT NULL DEFAULT 0,
  used_internet_search boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS search_history_created_idx ON search_history(created_at DESC);
