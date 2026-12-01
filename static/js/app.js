/* Swarnshilp Jewellery Visual Catalog & AI Design Finder — SPA Client */
'use strict';

const state = {
  user: null,
  company: { company_name: 'Swarnshilp', brand_tagline: 'Jewellery Visual Catalog & AI Design Finder' },
  categories: [],
  currentView: 'home',
  customerMode: false,

  // Catalog pagination & filters
  catSelectedCategory: '',
  catSelectedSubcategory: '',
  catPage: 1,
  catDesigns: [],
  catTotal: 0,

  // Visual Search
  vsFile: null,
  vsPreviewUrl: '',
  vsQueryId: '',
  vsCropActive: false,
  vsCrop: null, // {x, y, w, h} normalized 0..1
  vsLastResult: null,

  // Design Detail & Form
  activeDesign: null,
  editingDesign: null,
  newDesignFiles: [],
  bulkFiles: [],
  lastInetItems: [],
  usersList: [],

  // PWA
  deferredInstallPrompt: null,
};

const CSRF_HEADER = { 'X-Requested-With': 'SwarnshilpCatalog' };

// ---------------------------------------------------------------------------
// Core Helpers
// ---------------------------------------------------------------------------

function $(id) { return document.getElementById(id); }

function esc(str) {
  return String(str == null ? '' : str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function toast(msg, ms = 3200) {
  const el = $('toast');
  if (!el) return;
  el.textContent = msg;
  el.classList.add('show');
  clearTimeout(toast._t);
  toast._t = setTimeout(() => el.classList.remove('show'), ms);
}

async function api(url, opts = {}) {
  const mergedHeaders = Object.assign({}, CSRF_HEADER, opts.headers || {});
  const fetchOpts = Object.assign({ credentials: 'same-origin' }, opts, { headers: mergedHeaders });
  const res = await fetch(url, fetchOpts);
  let body = null;
  const ct = res.headers.get('content-type') || '';
  if (ct.includes('application/json')) {
    body = await res.json();
  } else {
    body = { error: await res.text() };
  }
  if (!res.ok) {
    if (res.status === 401 && url !== '/api/auth/login') {
      showAuthGate();
    }
    throw new Error((body && body.error) || `Request failed (${res.status})`);
  }
  return body;
}

function fmtWeight(d) {
  const parts = [];
  if (d.gross_weight_g != null) parts.push(`${Number(d.gross_weight_g).toFixed(2)}g`);
  else if (d.net_weight_g != null) parts.push(`${Number(d.net_weight_g).toFixed(2)}g net`);
  if (d.min_weight_g != null || d.max_weight_g != null) {
    parts.push(`${d.min_weight_g ?? '—'}–${d.max_weight_g ?? '—'}g`);
  }
  return parts[0] || '—';
}

function fmtBytes(bytes) {
  if (!bytes) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB'];
  let i = 0; let v = bytes;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return `${v.toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
}

function stockClass(status) {
  const s = String(status || '').toLowerCase();
  if (s.includes('out') || s.includes('discontinued')) return 'oos';
  if (s.includes('made') || s.includes('order')) return 'mto';
  return '';
}

function canEdit() {
  return state.user && (state.user.role === 'Administrator' || state.user.role === 'Catalog Manager');
}

function isAdmin() {
  return state.user && state.user.role === 'Administrator';
}

function openModal(id) {
  const el = $(id);
  if (el) el.classList.add('open');
}

function closeModal(id) {
  const el = $(id);
  if (el) el.classList.remove('open');
}

// ---------------------------------------------------------------------------
// Boot, Auth & Role Setup
// ---------------------------------------------------------------------------

async function initApp() {
  initPwaSupport();
  bindGlobalEvents();

  try {
    const me = await api('/api/auth/me');
    if (me.company) applyBranding(me.company);
    if (me.visual_engine) updateEngineStatusBadges(me.visual_engine);

    if (!me.user) {
      showAuthGate();
      return;
    }
    state.user = me.user;
    enterAppShell();
  } catch (err) {
    showAuthGate();
  }
}

function applyBranding(cfg) {
  state.company = cfg || state.company;
  const name = state.company.company_name || 'Swarnshilp';
  const tag = state.company.brand_tagline || 'Jewellery Visual Catalog & AI Design Finder';
  document.title = `${name} · ${tag}`;
  if ($('authBrandName')) $('authBrandName').textContent = name;
  if ($('authBrandSub')) $('authBrandSub').textContent = tag;
  if ($('sidebarBrandName')) $('sidebarBrandName').textContent = name;
  if ($('sidebarBrandTag')) $('sidebarBrandTag').textContent = tag;
  if ($('pwaBannerTitle')) $('pwaBannerTitle').textContent = `Install ${name} Mobile App`;
}

function showAuthGate() {
  $('appShell').style.display = 'none';
  $('mobileBottomNav').style.display = 'none';
  $('authGate').classList.add('open');
}

async function enterAppShell() {
  $('authGate').classList.remove('open');
  $('appShell').style.display = 'flex';
  $('mobileBottomNav').style.display = '';

  document.body.classList.remove('role-sales', 'role-manager', 'role-admin');
  if (state.user.role === 'Administrator') document.body.classList.add('role-admin');
  else if (state.user.role === 'Catalog Manager') document.body.classList.add('role-manager');
  else document.body.classList.add('role-sales');

  $('userNameDisplay').textContent = state.user.full_name || state.user.username;
  $('userRoleDisplay').textContent = state.user.is_public ? 'Showroom Guest' : state.user.role;
  $('userAvatar').textContent = (state.user.full_name || state.user.username || 'U')[0].toUpperCase();

  await Promise.all([loadCategories(), loadCatalogStatsAndHistory()]);

  // Handle PWA shortcut deep links (?view=catalog / add / categories)
  const params = new URLSearchParams(location.search);
  const startView = params.get('view') || 'home';
  if (startView === 'add' && canEdit()) openNewDesignView();
  else if (['home', 'catalog', 'categories', 'bulk', 'settings', 'users'].includes(startView)) {
    switchView(startView);
  } else {
    switchView('home');
  }
}

function bindGlobalEvents() {
  // Login
  $('loginForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    $('loginErr').textContent = '';
    const fd = new FormData(e.target);
    $('loginBtn').disabled = true;
    try {
      await api('/api/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username: fd.get('username'), password: fd.get('password') }),
      });
      const me = await api('/api/auth/me');
      state.user = me.user;
      if (me.company) applyBranding(me.company);
      enterAppShell();
    } catch (err) {
      $('loginErr').textContent = err.message;
    } finally {
      $('loginBtn').disabled = false;
    }
  });

  // Recover password
  $('recoverForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    $('recMsg').textContent = '';
    try {
      const res = await api('/api/auth/recover', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          username: $('recUser').value.trim(),
          answers: [$('recA1').value, $('recA2').value, $('recA3').value],
          new_password: $('recNewPw').value,
        }),
      });
      toast(res.message || 'Recovery processed.');
      closeModal('recoverModal');
    } catch (err) {
      $('recMsg').textContent = err.message;
    }
  });

  // Visual Search file inputs
  $('vsCameraInput').addEventListener('change', (e) => {
    if (e.target.files && e.target.files[0]) handleVisualFilePicked(e.target.files[0]);
    e.target.value = '';
  });
  $('vsFileInput').addEventListener('change', (e) => {
    if (e.target.files && e.target.files[0]) handleVisualFilePicked(e.target.files[0]);
    e.target.value = '';
  });

  // Drag & drop on visual search dropzone
  const dz = $('vsDropzone');
  dz.addEventListener('click', (e) => {
    if (!state.vsFile && !e.target.closest('button')) $('vsFileInput').click();
  });
  dz.addEventListener('dragover', (e) => { e.preventDefault(); dz.classList.add('dragover'); });
  dz.addEventListener('dragleave', () => dz.classList.remove('dragover'));
  dz.addEventListener('drop', (e) => {
    e.preventDefault();
    dz.classList.remove('dragover');
    const file = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
    if (file && file.type.startsWith('image/')) handleVisualFilePicked(file);
  });

  // Global Ctrl+V / Cmd+V paste image right onto Visual Search!
  window.addEventListener('paste', (e) => {
    if (state.currentView !== 'home' || !state.user) return;
    if (document.activeElement && ['INPUT', 'TEXTAREA'].includes(document.activeElement.tagName)) return;
    const items = e.clipboardData && e.clipboardData.items;
    if (!items) return;
    for (const item of items) {
      if (item.type && item.type.startsWith('image/')) {
        const f = item.getAsFile();
        if (f) {
          e.preventDefault();
          toast('Pasted image from clipboard — scanning catalog…');
          handleVisualFilePicked(f);
          break;
        }
      }
    }
  });

  // Interactive cropper pointer events
  bindCropperEvents();

  // Design form submit
  $('designForm').addEventListener('submit', submitDesignForm);
  $('catModalForm').addEventListener('submit', submitCategoryModal);
  $('bulkForm').addEventListener('submit', submitBulkUpload);
  $('importWebForm').addEventListener('submit', submitImportWebDesign);
  $('userModalForm').addEventListener('submit', submitUserModal);

  // ESC closes open modals / lightbox
  window.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      closeLightbox();
      document.querySelectorAll('.modal-backdrop.open').forEach((m) => m.classList.remove('open'));
    }
  });
}

async function logoutUser() {
  try { await api('/api/auth/logout', { method: 'POST' }); } catch (_) {}
  state.user = null;
  showAuthGate();
}

function openRecoverModal() { openModal('recoverModal'); }
function openPwaGuideModal() { openModal('pwaGuideModal'); }

// ---------------------------------------------------------------------------
// Navigation, Theme & Mobile Drawer
// ---------------------------------------------------------------------------

const VIEW_TITLES = {
  home: 'Visual Photo Search',
  catalog: 'Jewellery Catalog',
  categories: 'Categories & Sub-Styles',
  add: 'Add / Edit Design',
  bulk: 'Bulk Photo Upload',
  settings: 'Settings & Internet API',
  users: 'Users & Backups',
};

function switchView(viewName) {
  if ((viewName === 'add' || viewName === 'bulk') && !canEdit()) {
    toast('Catalog editing requires Catalog Manager or Administrator access.');
    return;
  }
  if ((viewName === 'settings' || viewName === 'users') && !isAdmin()) {
    toast('Administrator permission required.');
    return;
  }
  state.currentView = viewName;
  document.querySelectorAll('.view').forEach((v) => v.classList.remove('active'));
  const target = $(`view-${viewName}`);
  if (target) target.classList.add('active');

  document.querySelectorAll('.nav-btn, .mb-btn').forEach((b) => {
    b.classList.toggle('active', b.dataset.view === viewName);
  });
  $('topbarTitle').textContent = VIEW_TITLES[viewName] || 'Swarnshilp';
  closeMobileDrawer();
  window.scrollTo({ top: 0, behavior: 'instant' });

  if (viewName === 'catalog') loadCatalog(state.catPage);
  else if (viewName === 'categories') renderCategoryManager();
  else if (viewName === 'bulk') populateBulkCategorySelect();
  else if (viewName === 'settings') loadSettingsView();
  else if (viewName === 'users') loadUsersAndBackups();
  else if (viewName === 'home') loadCatalogStatsAndHistory();
}

function openMobileDrawer() {
  $('sidebar').classList.add('open');
  $('mobileBackdrop').classList.add('active');
}

function closeMobileDrawer() {
  $('sidebar').classList.remove('open');
  $('mobileBackdrop').classList.remove('active');
}

function toggleTheme() {
  const cur = document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light';
  const next = cur === 'dark' ? 'light' : 'dark';
  document.documentElement.dataset.theme = next;
  try { localStorage.setItem('swarnshilp-theme', next); } catch (_) {}
}

function toggleCustomerMode() {
  state.customerMode = !state.customerMode;
  document.body.classList.toggle('customer-mode', state.customerMode);
  $('customerModeBtn').classList.toggle('active', state.customerMode);
  toast(state.customerMode ? 'Showroom Mode ON — BOM & cost hidden' : 'Showroom Mode OFF — All internal details visible');
}

function runGlobalQuickSearch() {
  const q = $('globalQuickSearch').value.trim();
  $('catSearchInput').value = q;
  state.catSelectedCategory = '';
  state.catSelectedSubcategory = '';
  switchView('catalog');
  loadCatalog(1);
}

// ---------------------------------------------------------------------------
// Android & iOS PWA Support
// ---------------------------------------------------------------------------

function initPwaSupport() {
  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.register('/sw.js', { scope: '/' }).catch(() => {});
  }
  const isStandalone = window.matchMedia('(display-mode: standalone)').matches || window.navigator.standalone === true;
  if (isStandalone) return;

  window.addEventListener('beforeinstallprompt', (e) => {
    e.preventDefault();
    state.deferredInstallPrompt = e;
    if (!localStorage.getItem('swarnshilp-pwa-dismissed')) {
      $('pwaBanner').style.display = 'flex';
    }
  });

  // iOS Safari detection -> show gentle install banner
  const ua = navigator.userAgent || '';
  const isIOS = /iPad|iPhone|iPod/.test(ua) && !window.MSStream;
  if (isIOS && !localStorage.getItem('swarnshilp-pwa-dismissed')) {
    $('pwaBannerDesc').textContent = 'On iPhone/iPad: tap Share (⎋) → Add to Home Screen for full-screen mobile app.';
    $('pwaInstallBtn').textContent = 'How to Install';
    $('pwaBanner').style.display = 'flex';
  }
}

async function handlePwaInstall() {
  if (state.deferredInstallPrompt) {
    state.deferredInstallPrompt.prompt();
    const res = await state.deferredInstallPrompt.userChoice;
    state.deferredInstallPrompt = null;
    if (res && res.outcome === 'accepted') {
      $('pwaBanner').style.display = 'none';
      closeModal('pwaGuideModal');
      toast('App installed to your Home Screen!');
    }
  } else {
    openPwaGuideModal();
  }
}

function dismissPwaBanner() {
  $('pwaBanner').style.display = 'none';
  try { localStorage.setItem('swarnshilp-pwa-dismissed', '1'); } catch (_) {}
}

// ---------------------------------------------------------------------------
// Categories Loading & Synchronization
// ---------------------------------------------------------------------------

async function loadCategories() {
  const data = await api('/api/categories');
  state.categories = data.categories || [];
  populateCategorySelects();
  renderHomeCategories();
  renderCatalogCategoryPills();
  if (state.currentView === 'categories') renderCategoryManager();
}

function populateCategorySelects() {
  const catOpts = ['<option value="">All Categories</option>']
    .concat(state.categories.map((c) => `<option value="${esc(c.id)}">${esc(c.icon)} ${esc(c.name)} (${c.design_count})</option>`))
    .join('');

  if ($('vsFilterCategory')) {
    const prev = $('vsFilterCategory').value;
    $('vsFilterCategory').innerHTML = catOpts;
    $('vsFilterCategory').value = prev;
  }

  const reqOpts = state.categories.map((c) => `<option value="${esc(c.id)}">${esc(c.icon)} ${esc(c.name)}</option>`).join('');
  ['dfCategory', 'bulkCategory', 'iwCategory'].forEach((id) => {
    const el = $(id);
    if (!el) return;
    const prev = el.value;
    el.innerHTML = reqOpts || '<option value="">Create a category first</option>';
    if (prev && state.categories.some((c) => c.id === prev)) el.value = prev;
  });

  onVsCategoryChange(false);
  onDesignFormCategoryChange(false);
  onBulkCategoryChange();
  onIwCatChange();
}

function fillSubcatSelect(catId, selectEl, includeAllLabel = '') {
  if (!selectEl) return;
  const cat = state.categories.find((c) => c.id === catId);
  const subs = cat ? (cat.subcategories || []) : [];
  let html = includeAllLabel ? `<option value="">${esc(includeAllLabel)}</option>` : '<option value="">— No Sub-Style —</option>';
  html += subs.map((s) => `<option value="${esc(s.id)}">${esc(s.name)} (${s.design_count})</option>`).join('');
  const prev = selectEl.value;
  selectEl.innerHTML = html;
  if (prev && subs.some((s) => s.id === prev)) selectEl.value = prev;
}

function onVsCategoryChange(triggerSearch = true) {
  fillSubcatSelect($('vsFilterCategory').value, $('vsFilterSubcategory'), 'All Sub-Styles');
  if (triggerSearch && state.vsFile) runVisualSearch();
}

function onBulkCategoryChange() {
  fillSubcatSelect($('bulkCategory')?.value || '', $('bulkSubcategory'), '— Optional Sub-Style —');
}

function onIwCatChange() {
  fillSubcatSelect($('iwCategory')?.value || '', $('iwSubcategory'), '— Optional Sub-Style —');
}

function renderHomeCategories() {
  const grid = $('homeCategoryGrid');
  if (!grid) return;
  if (!state.categories.length) {
    grid.innerHTML = '<div class="muted">No categories created yet. Go to Categories & Styles to add Chains, Kada, Bangle, Rings, Mangalsutra.</div>';
    return;
  }
  grid.innerHTML = state.categories.map((c) => {
    const subNames = (c.subcategories || []).slice(0, 4).map((s) => s.name).join(' · ') || 'Click to explore';
    return `
      <div class="cat-tile" onclick="openCategoryInCatalog('${esc(c.id)}')">
        <div class="ct-top">
          <div class="ct-ico">${esc(c.icon || '✦')}</div>
          <span class="ct-cnt">${c.design_count} designs</span>
        </div>
        <div class="ct-name">${esc(c.name)}</div>
        <div class="ct-subs">${esc(subNames)}</div>
      </div>
    `;
  }).join('');
}

function openCategoryInCatalog(catId, subId = '') {
  state.catSelectedCategory = catId;
  state.catSelectedSubcategory = subId;
  state.catPage = 1;
  renderCatalogCategoryPills();
  switchView('catalog');
}

// ---------------------------------------------------------------------------
// HOMEPAGE VISUAL ITEM SEARCH (THE CORE MAGIC!)
// ---------------------------------------------------------------------------

function handleVisualFilePicked(file) {
  state.vsFile = file;
  state.vsQueryId = '';
  state.vsCrop = null;
  state.vsCropActive = false;
  $('vsCropBox').style.display = 'none';
  $('vsToggleCropBtn').textContent = '✂ Crop Jewellery';
  $('inetResultsPanel').style.display = 'none';

  if (state.vsPreviewUrl) URL.revokeObjectURL(state.vsPreviewUrl);
  state.vsPreviewUrl = URL.createObjectURL(file);

  $('vsPreviewImg').src = state.vsPreviewUrl;
  $('vsDropPlaceholder').style.display = 'none';
  $('vsPreviewStage').style.display = 'block';
  $('vsPreviewMeta').textContent = `${file.name} (${fmtBytes(file.size)})`;

  // Immediately run visual search on upload for magical zero-click speed!
  runVisualSearch();
}

function clearVisualSearch() {
  state.vsFile = null;
  state.vsQueryId = '';
  state.vsCrop = null;
  state.vsCropActive = false;
  state.vsLastResult = null;
  if (state.vsPreviewUrl) URL.revokeObjectURL(state.vsPreviewUrl);
  state.vsPreviewUrl = '';
  $('vsPreviewStage').style.display = 'none';
  $('vsDropPlaceholder').style.display = 'block';
  $('vsResultsArea').style.display = 'none';
  $('inetResultsPanel').style.display = 'none';
  $('vsCropBox').style.display = 'none';
}

function toggleCropMode() {
  state.vsCropActive = !state.vsCropActive;
  const box = $('vsCropBox');
  if (state.vsCropActive) {
    $('vsToggleCropBtn').textContent = '✓ Apply Crop';
    // Initialize comfortable center crop box
    state.vsCrop = state.vsCrop || { x: 0.15, y: 0.15, w: 0.70, h: 0.70 };
    renderCropBox();
    box.style.display = 'block';
    toast('Drag over the jewellery piece to crop tightly, then tap Apply Crop');
  } else {
    $('vsToggleCropBtn').textContent = state.vsCrop ? '✂ Adjust Crop' : '✂ Crop Jewellery';
    runVisualSearch();
  }
}

function renderCropBox() {
  if (!state.vsCrop) return;
  const box = $('vsCropBox');
  box.style.left = `${state.vsCrop.x * 100}%`;
  box.style.top = `${state.vsCrop.y * 100}%`;
  box.style.width = `${state.vsCrop.w * 100}%`;
  box.style.height = `${state.vsCrop.h * 100}%`;
}

function bindCropperEvents() {
  const container = $('vsCropContainer');
  let drawing = false;
  let sx = 0, sy = 0;

  function relPoint(e) {
    const r = container.getBoundingClientRect();
    const clientX = e.touches ? e.touches[0].clientX : e.clientX;
    const clientY = e.touches ? e.touches[0].clientY : e.clientY;
    return {
      x: Math.max(0, Math.min(1, (clientX - r.left) / Math.max(1, r.width))),
      y: Math.max(0, Math.min(1, (clientY - r.top) / Math.max(1, r.height))),
    };
  }

  function start(e) {
    if (!state.vsCropActive) return;
    e.preventDefault();
    const p = relPoint(e);
    drawing = true;
    sx = p.x; sy = p.y;
    state.vsCrop = { x: sx, y: sy, w: 0.05, h: 0.05 };
    renderCropBox();
  }

  function move(e) {
    if (!drawing || !state.vsCropActive) return;
    e.preventDefault();
    const p = relPoint(e);
    const x = Math.min(sx, p.x);
    const y = Math.min(sy, p.y);
    const w = Math.max(0.08, Math.abs(p.x - sx));
    const h = Math.max(0.08, Math.abs(p.y - sy));
    state.vsCrop = { x, y, w: Math.min(1 - x, w), h: Math.min(1 - y, h) };
    renderCropBox();
  }

  function end() {
    if (!drawing) return;
    drawing = false;
  }

  container.addEventListener('mousedown', start);
  window.addEventListener('mousemove', move);
  window.addEventListener('mouseup', end);
  container.addEventListener('touchstart', start, { passive: false });
  window.addEventListener('touchmove', move, { passive: false });
  window.addEventListener('touchend', end);
}

async function runVisualSearch() {
  if (!state.vsFile) {
    toast('Upload or capture a jewellery photo first.');
    return;
  }
  $('vsLoading').style.display = 'flex';
  $('vsResultsArea').style.display = 'none';
  $('vsScanNowBtn').disabled = true;

  const fd = new FormData();
  fd.append('photo', state.vsFile);
  if (state.vsCrop) {
    fd.append('crop_x', String(state.vsCrop.x));
    fd.append('crop_y', String(state.vsCrop.y));
    fd.append('crop_w', String(state.vsCrop.w));
    fd.append('crop_h', String(state.vsCrop.h));
  }
  const cat = $('vsFilterCategory').value;
  const sub = $('vsFilterSubcategory').value;
  const carat = $('vsFilterCarat').value;
  const minW = $('vsFilterMinW').value;
  const maxW = $('vsFilterMaxW').value;
  if (cat) fd.append('category_id', cat);
  if (sub) fd.append('subcategory_id', sub);
  if (carat) fd.append('carat', carat);
  if (minW) fd.append('min_weight', minW);
  if (maxW) fd.append('max_weight', maxW);

  try {
    const res = await api('/api/search/visual', { method: 'POST', body: fd });
    state.vsQueryId = res.query_id || '';
    state.vsLastResult = res;
    renderVisualSearchResults(res);
    loadCatalogStatsAndHistory();
  } catch (err) {
    toast(err.message);
  } finally {
    $('vsLoading').style.display = 'none';
    $('vsScanNowBtn').disabled = false;
  }
}

function renderVisualSearchResults(res) {
  $('vsResultsArea').style.display = 'block';
  const matches = res.matches || [];
  const exactMatches = matches.filter((m) => m.match && m.match.tier === 'exact');
  const otherMatches = matches.filter((m) => !m.match || m.match.tier !== 'exact');

  const detected = res.analysis && res.analysis.primary_type ? `Detected: ${res.analysis.primary_type}` : '';
  $('vsResultHeadline').textContent = exactMatches.length
    ? `★ Exact Design Found in Your Catalog (${matches.length} total matches)`
    : matches.length
      ? `${matches.length} Visually Matching Designs Found`
      : 'No Local Catalog Matches Found';

  $('vsResultSummary').textContent = [
    `Scanned ${res.total_indexed || 0} catalog photos in ${res.elapsed_ms || 0} ms`,
    detected,
    exactMatches.length ? `${exactMatches.length} exact (Preference #1)` : '',
    otherMatches.length ? `${otherMatches.length} similar` : '',
  ].filter(Boolean).join(' · ');

  // Suggest Internet Search prominently when no exact or close match found
  $('vsInetPromptBanner').style.display = res.suggest_internet_search ? 'flex' : 'none';
  if (res.analysis && res.analysis.suggested_query) {
    $('inetCustomQuery').value = res.analysis.suggested_query;
  }

  // Tier 1: Exact Match Spotlight Cards (Preference #1)
  if (exactMatches.length) {
    $('vsExactSection').style.display = 'block';
    $('vsExactGrid').innerHTML = exactMatches.map((d) => {
      const m = d.match || {};
      const carats = (d.available_carats || [d.primary_carat]).join(' / ');
      return `
        <div class="exact-card" onclick="openDesignDetail('${esc(d.id)}')">
          <div class="exact-thumb-wrap">
            <img src="${esc(m.matched_thumb_url || d.primary_thumb_url)}" alt="${esc(d.name)}">
          </div>
          <div class="exact-info">
            <span class="match-badge exact">★ ${m.score}% EXACT MATCH · ${esc(m.reason || 'Exact Match')}</span>
            <div class="dc-cat">${esc(d.category_name)}${d.subcategory_name ? ' › ' + esc(d.subcategory_name) : ''}</div>
            <h2 style="margin:0">${esc(d.name)}</h2>
            <div class="exact-specs-strip">
              <span class="spec-pill">Code: <b>${esc(d.design_code)}</b></span>
              ${d.bom_code ? `<span class="spec-pill internal-only">BOM: <b>${esc(d.bom_code)}</b></span>` : ''}
              <span class="spec-pill">Carat: <b>${esc(carats)}</b></span>
              <span class="spec-pill">Weight: <b>${esc(fmtWeight(d))}</b></span>
              ${d.length_value ? `<span class="spec-pill">Length: <b>${esc(d.length_value)}</b></span>` : ''}
              ${d.size_value ? `<span class="spec-pill">Size: <b>${esc(d.size_value)}</b></span>` : ''}
            </div>
            <div class="muted">${esc(d.metal_color || '')}${d.making_style ? ' · ' + esc(d.making_style) : ''}${d.hallmark ? ' · ' + esc(d.hallmark) : ''}</div>
            <div style="display:flex;gap:8px;margin-top:6px;flex-wrap:wrap">
              <button type="button" class="btn primary btn-sm" onclick="event.stopPropagation(); openDesignDetail('${esc(d.id)}')">View Full Details & Original Photo</button>
              <button type="button" class="btn btn-sm" onclick="event.stopPropagation(); openDesignDetail('${esc(d.id)}', true)">↗ Share Spec</button>
            </div>
          </div>
        </div>
      `;
    }).join('');
  } else {
    $('vsExactSection').style.display = 'none';
  }

  // Tier 2 & 3: Visually Similar Designs
  if (otherMatches.length) {
    $('vsSimilarSection').style.display = 'block';
    $('vsSimilarHeading').textContent = exactMatches.length
      ? `✦ Other Visually Similar Designs (${otherMatches.length})`
      : `✦ Visually Similar Designs in Your Catalog (${otherMatches.length})`;
    $('vsSimilarGrid').innerHTML = otherMatches.map((d) => renderDesignCard(d, true)).join('');
  } else {
    $('vsSimilarSection').style.display = 'none';
  }

  $('vsEmptyLocal').style.display = matches.length === 0 ? 'block' : 'none';
  $('vsResultsArea').scrollIntoView({ behavior: 'smooth', block: 'start' });
}

// ---------------------------------------------------------------------------
// INTERNET REVERSE-IMAGE SEARCH ("Search Over Internet")
// ---------------------------------------------------------------------------

async function runInternetSearch(useCustomQuery = false) {
  if (!state.vsQueryId && !state.vsFile) {
    toast('Upload a jewellery photo first to search over the internet.');
    return;
  }
  const panel = $('inetResultsPanel');
  panel.style.display = 'block';
  $('inetLoading').style.display = 'flex';
  $('inetExactWrap').style.display = 'none';
  $('inetVisualWrap').style.display = 'none';
  $('inetNotice').style.display = 'none';
  panel.scrollIntoView({ behavior: 'smooth', block: 'start' });

  const fd = new FormData();
  if (state.vsQueryId) fd.append('query_id', state.vsQueryId);
  else if (state.vsFile) fd.append('photo', state.vsFile);
  if (useCustomQuery && $('inetCustomQuery').value.trim()) {
    fd.append('custom_query', $('inetCustomQuery').value.trim());
  }

  try {
    const res = await api('/api/search/internet', { method: 'POST', body: fd });
    if (res.query_id) state.vsQueryId = res.query_id;
    renderInternetResults(res);
  } catch (err) {
    $('inetNotice').style.display = 'block';
    $('inetNotice').textContent = `Internet search error: ${err.message}`;
  } finally {
    $('inetLoading').style.display = 'none';
  }
}

function renderInternetResults(res) {
  const exact = res.exact_matches || [];
  const visual = res.visual_matches || [];
  const total = exact.length + visual.length;

  $('inetHeadline').textContent = total
    ? `Found ${total} Matching Design Photos on the Internet`
    : 'Direct Internet Visual Search Ready';
  $('inetMeta').textContent = `Engine: ${res.provider || 'Visual Web'} · Style detected: ${res.detected_style || 'Jewellery'} (${res.detected_finish || 'Gold'})`;

  if (res.query_used && !$('inetCustomQuery').value) {
    $('inetCustomQuery').value = res.query_used;
  }

  if (res.notice) {
    $('inetNotice').style.display = 'block';
    $('inetNotice').textContent = res.notice;
  }

  // Direct 1-tap external visual search engine buttons
  $('inetExternalLinks').innerHTML = (res.external_links || []).map((l) => `
    <a class="btn btn-sm ${l.mode === 'image' ? 'gold' : ''}" href="${esc(l.url)}" target="_blank" rel="noopener noreferrer">
      ↗ ${esc(l.name)}
    </a>
  `).join('');

  state.lastInetItems = [];
  const renderInetCard = (it) => {
    const idx = state.lastInetItems.length;
    state.lastInetItems.push(it);
    const thumb = it.proxy_thumb_url || it.thumbnail_url || it.image_url;
    const scoreBadge = it.visual_score != null
      ? `<span class="match-badge ${it.match_tier === 'exact' ? 'exact' : 'high'}">${it.visual_score}% match</span>`
      : (it.match_tier === 'exact' ? `<span class="match-badge exact">★ Exact Web Match</span>` : '');
    const safeTitle = esc(it.title || 'Matching Jewellery Design');
    return `
      <div class="inet-card">
        <div class="inet-thumb" onclick="openInetLightbox(${idx})">
          <img src="${esc(thumb)}" alt="${safeTitle}" loading="lazy" onerror="this.src='/static/icons/icon-192.png'">
          <div class="dc-top-badges">${scoreBadge}</div>
        </div>
        <div class="inet-body">
          <div class="inet-title">${safeTitle}</div>
          <div class="inet-source">${esc(it.source || 'Web Source')}${it.price ? ' · <b>' + esc(it.price) + '</b>' : ''}</div>
          <div class="inet-actions">
            <a class="btn btn-sm" href="${esc(it.page_url || it.image_url)}" target="_blank" rel="noopener noreferrer">Source ↗</a>
            ${canEdit() ? `<button type="button" class="btn gold btn-sm" onclick="openImportWebModalByIdx(${idx})">＋ Import</button>` : ''}
          </div>
        </div>
      </div>
    `;
  };

  if (exact.length) {
    $('inetExactWrap').style.display = 'block';
    $('inetExactGrid').innerHTML = exact.map(renderInetCard).join('');
  }
  if (visual.length) {
    $('inetVisualWrap').style.display = 'block';
    $('inetVisualGrid').innerHTML = visual.map(renderInetCard).join('');
  }
}

function openInetLightbox(idx) {
  const it = state.lastInetItems[idx];
  if (!it) return;
  const thumb = it.proxy_thumb_url || it.thumbnail_url || it.image_url;
  openLightbox(thumb, it.title || 'Matching Jewellery Design', it.image_url || thumb);
}

function openImportWebModalByIdx(idx) {
  const it = state.lastInetItems[idx];
  if (!it) return;
  const thumb = it.proxy_thumb_url || it.thumbnail_url || it.image_url;
  $('iwImgUrl').value = it.image_url || it.thumbnail_url || '';
  $('iwSourceUrl').value = it.page_url || '';
  $('iwPreview').src = thumb;
  $('iwName').value = it.title || 'Imported Reference Design';
  $('iwErr').textContent = '';
  populateCategorySelects();
  openModal('importWebModal');
}

async function submitImportWebDesign(e) {
  e.preventDefault();
  $('iwErr').textContent = '';
  $('iwSubmitBtn').disabled = true;
  try {
    const res = await api('/api/designs/import-from-url', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        image_url: $('iwImgUrl').value,
        source_url: $('iwSourceUrl').value,
        name: $('iwName').value.trim(),
        category_id: $('iwCategory').value,
        subcategory_id: $('iwSubcategory').value || null,
        primary_carat: $('iwCarat').value,
      }),
    });
    closeModal('importWebModal');
    toast(`Imported "${res.design.name}" (${res.design.design_code}) into your catalog!`);
    loadCategories();
    loadCatalogStatsAndHistory();
  } catch (err) {
    $('iwErr').textContent = err.message;
  } finally {
    $('iwSubmitBtn').disabled = false;
  }
}

// ---------------------------------------------------------------------------
// CATALOG EXPLORER & DESIGN CARD RENDERING
// ---------------------------------------------------------------------------

function renderDesignCard(d, showMatchBadge = false) {
  const thumb = (d.match && d.match.matched_thumb_url) || d.primary_thumb_url || '/static/icons/icon-192.png';
  const carats = (d.available_carats && d.available_carats.length) ? d.available_carats.join(' · ') : (d.primary_carat || '22K');
  let matchHtml = '';
  if (showMatchBadge && d.match) {
    const t = d.match.tier;
    const label = t === 'exact' ? `★ ${d.match.score}% EXACT` : t === 'high' ? `${d.match.score}% Close` : `${d.match.score}% Similar`;
    matchHtml = `<span class="match-badge ${t}">${label}</span>`;
  } else if (d.semantic_score) {
    matchHtml = `<span class="match-badge high">✦ ${d.semantic_score}% AI</span>`;
  }
  return `
    <article class="design-card" onclick="openDesignDetail('${esc(d.id)}')">
      <div class="dc-img-wrap">
        <img src="${esc(thumb)}" alt="${esc(d.name)}" loading="lazy">
        <div class="dc-top-badges">
          <span class="carat-tag">${esc(carats)}</span>
          ${matchHtml}
        </div>
      </div>
      <div class="dc-body">
        <div class="dc-cat">${esc(d.category_name)}${d.subcategory_name ? ' › ' + esc(d.subcategory_name) : ''}</div>
        <div class="dc-title">${esc(d.name)}</div>
        <div class="dc-codes">
          <code>${esc(d.design_code)}</code>
          ${d.bom_code ? `<code class="internal-only">BOM: ${esc(d.bom_code)}</code>` : ''}
        </div>
        <div class="dc-metrics">
          <span>${esc(fmtWeight(d))}${d.length_value ? ' · ' + esc(d.length_value) : ''}</span>
          <span class="stock-dot ${stockClass(d.stock_status)}">${esc(d.stock_status || 'In Stock')}</span>
        </div>
      </div>
    </article>
  `;
}

function renderCatalogCategoryPills() {
  const rail = $('catFilterRail');
  const subRail = $('subcatFilterRail');
  if (!rail) return;

  rail.innerHTML = [
    `<button type="button" class="pill-btn ${!state.catSelectedCategory ? 'active' : ''}" onclick="selectCatalogCategory('')">✦ All Jewellery</button>`,
    ...state.categories.map((c) => `
      <button type="button" class="pill-btn ${state.catSelectedCategory === c.id ? 'active' : ''}" onclick="selectCatalogCategory('${esc(c.id)}')">
        ${esc(c.icon)} ${esc(c.name)} <small>(${c.design_count})</small>
      </button>
    `),
  ].join('');

  const activeCat = state.categories.find((c) => c.id === state.catSelectedCategory);
  if (activeCat && activeCat.subcategories && activeCat.subcategories.length) {
    subRail.style.display = 'flex';
    subRail.innerHTML = [
      `<button type="button" class="pill-btn ${!state.catSelectedSubcategory ? 'active' : ''}" onclick="selectCatalogSubcategory('')">All ${esc(activeCat.name)}</button>`,
      ...activeCat.subcategories.map((s) => `
        <button type="button" class="pill-btn ${state.catSelectedSubcategory === s.id ? 'active' : ''}" onclick="selectCatalogSubcategory('${esc(s.id)}')">
          ${esc(s.name)} <small>(${s.design_count})</small>
        </button>
      `),
    ].join('');
  } else {
    subRail.style.display = 'none';
  }
}

function selectCatalogCategory(catId) {
  state.catSelectedCategory = catId;
  state.catSelectedSubcategory = '';
  renderCatalogCategoryPills();
  loadCatalog(1);
}

function selectCatalogSubcategory(subId) {
  state.catSelectedSubcategory = subId;
  renderCatalogCategoryPills();
  loadCatalog(1);
}

let _catDebounce = null;
function debouncedLoadCatalog() {
  clearTimeout(_catDebounce);
  _catDebounce = setTimeout(() => loadCatalog(1), 260);
}

async function loadCatalog(page = 1) {
  state.catPage = page;
  const qs = new URLSearchParams();
  qs.set('page', String(page));
  qs.set('per_page', '36');
  if (state.catSelectedCategory) qs.set('category_id', state.catSelectedCategory);
  if (state.catSelectedSubcategory) qs.set('subcategory_id', state.catSelectedSubcategory);
  const q = $('catSearchInput').value.trim();
  if (q) qs.set('q', q);
  if ($('catSemanticCheck').checked && q) qs.set('semantic', '1');
  if ($('catFilterCarat').value) qs.set('carat', $('catFilterCarat').value);
  if ($('catFilterMetal').value) qs.set('metal_color', $('catFilterMetal').value);
  if ($('catFilterStock').value) qs.set('stock_status', $('catFilterStock').value);
  if ($('catFilterMinW').value) qs.set('min_weight', $('catFilterMinW').value);
  if ($('catFilterMaxW').value) qs.set('max_weight', $('catFilterMaxW').value);
  qs.set('sort', $('catSortSelect').value || 'newest');

  try {
    const data = await api(`/api/designs?${qs.toString()}`);
    state.catDesigns = data.items || [];
    state.catTotal = data.total || 0;
    updateCatalogStats(data.stats);

    $('catalogSubtitle').textContent = `Showing ${state.catDesigns.length} of ${data.total} matching designs (${data.stats?.total_designs || 0} total in catalog)`;
    const grid = $('catalogGrid');
    if (!state.catDesigns.length) {
      grid.innerHTML = '';
      $('catalogEmpty').style.display = 'block';
    } else {
      $('catalogEmpty').style.display = 'none';
      grid.innerHTML = state.catDesigns.map((d) => renderDesignCard(d, false)).join('');
    }
    renderPagination(data.page, data.pages);
  } catch (err) {
    toast(err.message);
  }
}

function renderPagination(page, pages) {
  const bar = $('catalogPagination');
  if (pages <= 1) { bar.innerHTML = ''; return; }
  let html = `<button type="button" class="btn btn-sm" ${page <= 1 ? 'disabled' : ''} onclick="loadCatalog(${page - 1})">← Prev</button>`;
  const start = Math.max(1, page - 2);
  const end = Math.min(pages, page + 2);
  for (let p = start; p <= end; p++) {
    html += `<button type="button" class="btn btn-sm ${p === page ? 'primary' : ''}" onclick="loadCatalog(${p})">${p}</button>`;
  }
  html += `<button type="button" class="btn btn-sm" ${page >= pages ? 'disabled' : ''} onclick="loadCatalog(${page + 1})">Next →</button>`;
  bar.innerHTML = html;
}

function updateCatalogStats(stats) {
  if (!stats) return;
  if ($('navDesignCount')) $('navDesignCount').textContent = stats.total_designs || 0;
  if ($('homeStatDesigns')) $('homeStatDesigns').textContent = stats.total_designs || 0;
  if ($('homeStatImages')) $('homeStatImages').textContent = `${stats.total_images || 0} AI-fingerprinted photos`;
}

async function loadCatalogStatsAndHistory() {
  try {
    const [catData, histData] = await Promise.all([
      api('/api/designs?per_page=6&page=1'),
      api('/api/search/history'),
    ]);
    updateCatalogStats(catData.stats);
    const hist = histData.history || [];
    if (hist.length) {
      $('recentSearchSection').style.display = 'block';
      $('recentSearchStrip').innerHTML = hist.map((h) => `
        <div class="hist-card" onclick="${h.top_match_design_id ? `openDesignDetail('${esc(h.top_match_design_id)}')` : ''}">
          <img src="${esc(h.thumb_url || '/static/icons/icon-192.png')}" alt="Recent query">
          <div class="hist-info">
            <b>${esc(h.top_design_name || h.detected_style || 'Photo Search')}</b>
            <span class="muted">${h.top_match_tier === 'exact' ? '★ Exact Match' : `${h.result_count} matches`} · ${h.top_score ? h.top_score + '%' : ''}</span>
          </div>
        </div>
      `).join('');
    } else {
      $('recentSearchSection').style.display = 'none';
    }
  } catch (_) {}
}

function exportCatalogCsv() {
  window.location.href = '/api/catalog/export-csv';
}

// ---------------------------------------------------------------------------
// DESIGN DETAIL MODAL (ORIGINAL PHOTO + FULL SPECS + SIMILAR + SHARE)
// ---------------------------------------------------------------------------

async function openDesignDetail(designId, autoShare = false) {
  try {
    const data = await api(`/api/designs/${encodeURIComponent(designId)}`);
    const d = data.design;
    state.activeDesign = d;
    $('ddBreadcrumb').textContent = `${d.category_name}${d.subcategory_name ? '  ›  ' + d.subcategory_name : ''}  ·  ${d.design_code}`;
    $('ddTitle').textContent = d.name;

    const images = d.images || [];
    const mainImg = images[0] || { original_url: '/static/icons/icon-192.png', thumb_url: '/static/icons/icon-192.png' };

    const specs = [
      ['Design Code', d.design_code, false],
      ['BOM Code', d.bom_code, true],
      ['Available Carats', (d.available_carats || [d.primary_carat]).join(', '), false],
      ['Primary Carat', d.primary_carat, false],
      ['Metal & Tone', `${d.metal_type} · ${d.metal_color}`, false],
      ['Finish & Technique', [d.finish, d.making_style].filter(Boolean).join(' · '), false],
      ['Gross Weight', d.gross_weight_g != null ? `${d.gross_weight_g} g` : '', false],
      ['Net Weight', d.net_weight_g != null ? `${d.net_weight_g} g` : '', false],
      ['Weight Range', (d.min_weight_g != null || d.max_weight_g != null) ? `${d.min_weight_g ?? '—'} g to ${d.max_weight_g ?? '—'} g` : '', false],
      ['Length', d.length_value, false],
      ['Width / Thickness', [d.width_mm, d.thickness_mm].filter(Boolean).join(' × '), false],
      ['Size', d.size_value, false],
      ['Lock / Clasp', d.lock_type, false],
      ['Stones / Diamonds', [d.stone_details, d.stone_weight_ct ? `${d.stone_weight_ct} ct` : ''].filter(Boolean).join(' · '), false],
      ['Hallmark', d.hallmark, false],
      ['SKU / Mold No.', [d.sku_code, d.mold_no].filter(Boolean).join(' / '), true],
      ['Wastage %', d.wastage_pct != null ? `${d.wastage_pct}%` : '', true],
      ['Making Charge', d.making_charge, true],
      ['Lead Time / MOQ', [d.lead_time_days ? `${d.lead_time_days} days` : '', d.moq ? `MOQ ${d.moq}` : ''].filter(Boolean).join(' · '), false],
      ['Segment / Collection', [d.gender, d.collection].filter(Boolean).join(' · '), false],
      ['Stock Status', d.stock_status, false],
    ];

    // Append custom extra_specs key/values
    if (d.extra_specs && typeof d.extra_specs === 'object') {
      Object.entries(d.extra_specs).forEach(([k, v]) => {
        if (k && v != null && String(v).trim() !== '') specs.push([k, String(v), false]);
      });
    }

    const specCardsHtml = specs
      .filter((s) => s[1] && String(s[1]).trim() !== '')
      .map(([k, v, internal]) => `
        <div class="dd-spec-item ${internal ? 'internal-only' : ''}">
          <span>${esc(k)}</span>
          <b>${esc(v)}</b>
        </div>
      `).join('');

    const thumbsHtml = images.length > 1
      ? `<div class="dd-thumbs">${images.map((im, idx) => `
          <img src="${esc(im.thumb_url)}" class="${idx === 0 ? 'active' : ''}" onclick="switchDetailPhoto('${esc(im.original_url)}', this)">
        `).join('')}</div>`
      : '';

    $('ddBody').innerHTML = `
      <div>
        <div class="dd-main-photo" onclick="openActiveDesignLightbox()">
          <img id="ddMainImg" src="${esc(mainImg.original_url)}" alt="${esc(d.name)}">
          <span class="dd-zoom-hint">🔍 Tap for Original HD</span>
        </div>
        ${thumbsHtml}
        <div style="margin-top:12px;display:flex;gap:8px;flex-wrap:wrap">
          ${images[0] ? `<a class="btn btn-sm" href="${esc(mainImg.original_url)}?download=1" download>⬇ Original Photo</a>` : ''}
          <button type="button" class="btn gold btn-sm" onclick="searchActiveDesignOnInternet()">🌐 Search Web for This</button>
        </div>
      </div>

      <div>
        <div class="dd-spec-grid">${specCardsHtml}</div>
        ${d.tags && d.tags.length ? `<div style="display:flex;flex-wrap:wrap;gap:6px;margin:10px 0">${d.tags.map((t) => `<span class="badge">#${esc(t)}</span>`).join('')}</div>` : ''}
        ${d.notes ? `<div class="guide-box" style="margin-top:10px"><b>Notes & Remarks</b><p style="margin-bottom:0">${esc(d.notes)}</p></div>` : ''}

        <div class="dd-actions-row">
          ${canEdit() ? `<button type="button" class="btn primary btn-sm" onclick="editDesignFromDetail()">✎ Edit Design</button>` : ''}
          ${canEdit() ? `<button type="button" class="btn danger btn-sm" onclick="deleteDesignFromDetail()">🗑 Delete</button>` : ''}
        </div>

        <div style="margin-top:18px">
          <div class="eyebrow">✦ Visually Similar in Your Catalog</div>
          <div class="dd-similar-strip" id="ddSimilarStrip"><span class="muted">Finding visually similar designs…</span></div>
        </div>
      </div>
    `;

    openModal('designDetailModal');
    if (autoShare) shareDesignWhatsApp();

    // Load visually similar designs asynchronously
    api(`/api/designs/${encodeURIComponent(designId)}/similar`).then((sim) => {
      const strip = $('ddSimilarStrip');
      if (!strip) return;
      const items = sim.matches || [];
      if (!items.length) {
        strip.innerHTML = '<span class="muted">No close visual siblings in catalog yet.</span>';
        return;
      }
      strip.innerHTML = items.map((s) => `
        <div class="dd-sim-item" onclick="openDesignDetail('${esc(s.id)}')">
          <img src="${esc(s.primary_thumb_url || '/static/icons/icon-192.png')}" alt="${esc(s.name)}">
          <div>${esc(s.name)}</div>
          <small class="muted">${esc(s.design_code)} · ${s.match?.score || ''}%</small>
        </div>
      `).join('');
    }).catch(() => {});
  } catch (err) {
    toast(err.message);
  }
}

function switchDetailPhoto(url, thumbEl) {
  $('ddMainImg').src = url;
  thumbEl.parentElement.querySelectorAll('img').forEach((im) => im.classList.remove('active'));
  thumbEl.classList.add('active');
}

function openActiveDesignLightbox() {
  const d = state.activeDesign;
  const imgEl = $('ddMainImg');
  if (!d || !imgEl) return;
  openLightbox(imgEl.src, `${d.name} · ${d.design_code}`, `${imgEl.src}?download=1`);
}

function searchActiveDesignOnInternet() {
  const imgEl = $('ddMainImg');
  if (!imgEl) return;
  searchThisDesignOnInternet(imgEl.src);
}

function openLightbox(src, caption = '', downloadUrl = '') {
  $('lightboxImg').src = src;
  $('lightboxCaption').textContent = caption;
  const dl = $('lightboxDownload');
  if (downloadUrl) { dl.href = downloadUrl; dl.style.display = 'inline-flex'; }
  else { dl.style.display = 'none'; }
  $('photoLightbox').classList.add('open');
}

function closeLightbox() {
  $('photoLightbox').classList.remove('open');
}

function printDesignSpec() {
  window.print();
}

async function shareDesignWhatsApp() {
  const d = state.activeDesign;
  if (!d) return;
  const lines = [
    `*${state.company.company_name || 'Swarnshilp'} — Jewellery Design*`,
    `Design: *${d.name}*`,
    `Code: ${d.design_code}`,
    (!state.customerMode && d.bom_code) ? `BOM: ${d.bom_code}` : '',
    `Category: ${d.category_name}${d.subcategory_name ? ' / ' + d.subcategory_name : ''}`,
    `Carat Options: ${(d.available_carats || [d.primary_carat]).join(', ')}`,
    d.gross_weight_g != null ? `Gross Weight: ${d.gross_weight_g}g` : '',
    d.net_weight_g != null ? `Net Weight: ${d.net_weight_g}g` : '',
    d.length_value ? `Length: ${d.length_value}` : '',
    d.size_value ? `Size: ${d.size_value}` : '',
    d.metal_color ? `Metal: ${d.metal_color} (${d.finish || 'High Polish'})` : '',
    d.hallmark ? `Hallmark: ${d.hallmark}` : '',
  ].filter(Boolean).join('\n');

  if (navigator.share) {
    try {
      await navigator.share({ title: d.name, text: lines });
      return;
    } catch (_) {}
  }
  try {
    await navigator.clipboard.writeText(lines);
    toast('Design spec copied! Opening WhatsApp…');
  } catch (_) {}
  window.open(`https://wa.me/?text=${encodeURIComponent(lines)}`, '_blank', 'noopener');
}

async function searchThisDesignOnInternet(originalUrl) {
  try {
    toast('Preparing photo for Internet Reverse Search…');
    const resp = await fetch(originalUrl, { credentials: 'same-origin' });
    const blob = await resp.blob();
    const file = new File([blob], 'catalog-design.jpg', { type: blob.type || 'image/jpeg' });
    closeModal('designDetailModal');
    switchView('home');
    handleVisualFilePicked(file);
    setTimeout(() => runInternetSearch(), 450);
  } catch (err) {
    toast('Could not load photo for internet search.');
  }
}

function editDesignFromDetail() {
  const d = state.activeDesign;
  if (!d) return;
  closeModal('designDetailModal');
  openEditDesignView(d);
}

async function deleteDesignFromDetail() {
  const d = state.activeDesign;
  if (!d || !confirm(`Permanently delete design "${d.name}" (${d.design_code}) and all its photos?`)) return;
  try {
    await api(`/api/designs/${encodeURIComponent(d.id)}`, { method: 'DELETE' });
    closeModal('designDetailModal');
    toast('Design deleted.');
    loadCategories();
    loadCatalog(state.catPage);
  } catch (err) {
    toast(err.message);
  }
}

// ---------------------------------------------------------------------------
// ADD / EDIT DESIGN STUDIO
// ---------------------------------------------------------------------------

function openNewDesignView() {
  state.editingDesign = null;
  state.newDesignFiles = [];
  $('designForm').reset();
  $('dfId').value = '';
  $('designFormTitle').textContent = 'Add Jewellery Design';
  $('dfSubmitBtn').textContent = '✦ Save Design & Index for Visual Search';
  $('dfExistingPhotos').innerHTML = '';
  $('dfNewPhotoPreviews').innerHTML = '';
  $('dfExtraSpecsList').innerHTML = '';
  $('dfError').textContent = '';

  // Reset carat checkboxes (22K checked default)
  $('dfCaratChips').querySelectorAll('input[type=checkbox]').forEach((cb) => {
    cb.checked = cb.value === '22K';
  });

  populateCategorySelects();
  if (state.catSelectedCategory) $('dfCategory').value = state.catSelectedCategory;
  onDesignFormCategoryChange(true);
  switchView('add');
}

function openEditDesignView(d) {
  state.editingDesign = d;
  state.newDesignFiles = [];
  $('designForm').reset();
  $('dfId').value = d.id;
  $('designFormTitle').textContent = `Edit Design · ${d.design_code}`;
  $('dfSubmitBtn').textContent = 'Save Changes & Re-Index';
  $('dfError').textContent = '';

  populateCategorySelects();
  $('dfCategory').value = d.category_id;
  onDesignFormCategoryChange(false);
  $('dfSubcategory').value = d.subcategory_id || '';

  $('dfName').value = d.name || '';
  $('dfCode').value = d.design_code || '';
  $('dfBom').value = d.bom_code || '';
  $('dfSku').value = d.sku_code || '';
  $('dfMold').value = d.mold_no || '';
  $('dfPrimaryCarat').value = d.primary_carat || '22K';
  $('dfMetalType').value = d.metal_type || 'Gold';
  $('dfMetalColor').value = d.metal_color || 'Yellow Gold';
  $('dfFinish').value = d.finish || '';
  $('dfMakingStyle').value = d.making_style || '';
  $('dfGrossW').value = d.gross_weight_g ?? '';
  $('dfNetW').value = d.net_weight_g ?? '';
  $('dfMinW').value = d.min_weight_g ?? '';
  $('dfMaxW').value = d.max_weight_g ?? '';
  $('dfStoneW').value = d.stone_weight_ct ?? '';
  $('dfLength').value = d.length_value || '';
  $('dfWidth').value = d.width_mm || '';
  $('dfThickness').value = d.thickness_mm || '';
  $('dfSize').value = d.size_value || '';
  $('dfLockType').value = d.lock_type || '';
  $('dfStoneDetails').value = d.stone_details || '';
  $('dfHallmark').value = d.hallmark || '';
  $('dfWastage').value = d.wastage_pct ?? '';
  $('dfMakingCharge').value = d.making_charge || '';
  $('dfLeadTime').value = d.lead_time_days ?? '';
  $('dfMoq').value = d.moq ?? 1;
  $('dfGender').value = d.gender || 'Unisex';
  $('dfCollection').value = d.collection || '';
  $('dfStockStatus').value = d.stock_status || 'In Stock';
  $('dfTags').value = (d.tags || []).join(', ');
  $('dfNotes').value = d.notes || '';
  $('dfFeatured').checked = !!d.is_featured;

  const availSet = new Set(d.available_carats || [d.primary_carat]);
  $('dfCaratChips').querySelectorAll('input[type=checkbox]').forEach((cb) => {
    cb.checked = availSet.has(cb.value);
  });

  $('dfExtraSpecsList').innerHTML = '';
  if (d.extra_specs && typeof d.extra_specs === 'object') {
    Object.entries(d.extra_specs).forEach(([k, v]) => addExtraSpecRow(k, v));
  }

  renderExistingDesignPhotos(d);
  $('dfNewPhotoPreviews').innerHTML = '';
  switchView('add');
}

function renderExistingDesignPhotos(d) {
  const wrap = $('dfExistingPhotos');
  const imgs = d.images || [];
  wrap.innerHTML = imgs.map((im) => `
    <div class="photo-thumb-item ${im.is_primary ? 'primary' : ''}">
      <img src="${esc(im.thumb_url)}" alt="Design photo" onclick="setExistingPrimary('${esc(d.id)}','${esc(im.id)}')" title="Click to set as primary photo">
      ${im.is_primary ? '<span class="pti-badge">PRIMARY</span>' : ''}
      <button type="button" class="pti-del" onclick="deleteExistingPhoto('${esc(d.id)}','${esc(im.id)}')" title="Remove photo">✕</button>
    </div>
  `).join('');
}

async function setExistingPrimary(designId, imgId) {
  try {
    const res = await api(`/api/designs/${encodeURIComponent(designId)}/images/${encodeURIComponent(imgId)}/primary`, { method: 'POST' });
    state.editingDesign = res.design;
    renderExistingDesignPhotos(res.design);
    toast('Primary photo updated.');
  } catch (err) { toast(err.message); }
}

async function deleteExistingPhoto(designId, imgId) {
  if (!confirm('Remove this photo from the design?')) return;
  try {
    const res = await api(`/api/designs/${encodeURIComponent(designId)}/images/${encodeURIComponent(imgId)}`, { method: 'DELETE' });
    state.editingDesign = res.design;
    renderExistingDesignPhotos(res.design);
    toast('Photo removed.');
  } catch (err) { toast(err.message); }
}

function onDesignFilesSelected(fileList) {
  const arr = Array.from(fileList || []);
  state.newDesignFiles.push(...arr);
  renderNewPhotoPreviews();
}

function renderNewPhotoPreviews() {
  const wrap = $('dfNewPhotoPreviews');
  wrap.innerHTML = state.newDesignFiles.map((f, idx) => {
    const url = URL.createObjectURL(f);
    return `
      <div class="photo-thumb-item ${idx === 0 && !state.editingDesign ? 'primary' : ''}">
        <img src="${url}" alt="${esc(f.name)}">
        <button type="button" class="pti-del" onclick="removeNewPhoto(${idx})">✕</button>
      </div>
    `;
  }).join('');
}

function removeNewPhoto(idx) {
  state.newDesignFiles.splice(idx, 1);
  renderNewPhotoPreviews();
}

function onDesignFormCategoryChange(autoCode = true) {
  fillSubcatSelect($('dfCategory').value, $('dfSubcategory'), '— Optional Sub-Style —');
  if (autoCode) autoFillNextCodeIfEmpty();
}

function autoFillNextCodeIfEmpty() {
  if (!$('dfId').value && !$('dfCode').dataset.manual) {
    fetchNextDesignCode();
  }
}

async function fetchNextDesignCode() {
  const catId = $('dfCategory').value;
  if (!catId) return;
  const subId = $('dfSubcategory').value || '';
  try {
    const res = await api(`/api/designs/next-code?category_id=${encodeURIComponent(catId)}&subcategory_id=${encodeURIComponent(subId)}`);
    if (res.code) $('dfCode').value = res.code;
  } catch (_) {}
}

function addExtraSpecRow(k = '', v = '') {
  const row = document.createElement('div');
  row.className = 'extra-spec-row';
  row.innerHTML = `
    <input type="text" class="es-key" placeholder="Parameter (e.g. Kadi Count / Gauge)" value="${esc(k)}">
    <input type="text" class="es-val" placeholder="Value (e.g. 24 Links / Heavy)" value="${esc(v)}">
    <button type="button" class="icon-btn-sm" onclick="this.parentElement.remove()">✕</button>
  `;
  $('dfExtraSpecsList').appendChild(row);
}

async function quickAddCategoryFromForm() {
  const name = prompt('New Category Name (e.g. Necklace, Anklet, Pendant):');
  if (!name || !name.trim()) return;
  try {
    const res = await api('/api/categories', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: name.trim() }),
    });
    state.categories = res.categories || [];
    populateCategorySelects();
    $('dfCategory').value = res.id;
    onDesignFormCategoryChange(true);
    toast(`Category "${name.trim()}" created!`);
  } catch (err) { toast(err.message); }
}

async function quickAddSubcatFromForm() {
  const catId = $('dfCategory').value;
  if (!catId) { toast('Select a category first.'); return; }
  const name = prompt('New Sub-Style Name (e.g. Turkish Chain, Peacock Kada):');
  if (!name || !name.trim()) return;
  try {
    const res = await api(`/api/categories/${encodeURIComponent(catId)}/subcategories`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: name.trim() }),
    });
    state.categories = res.categories || [];
    populateCategorySelects();
    $('dfCategory').value = catId;
    onDesignFormCategoryChange(false);
    $('dfSubcategory').value = res.id;
    fetchNextDesignCode();
    toast(`Sub-style "${name.trim()}" added!`);
  } catch (err) { toast(err.message); }
}

async function submitDesignForm(e) {
  e.preventDefault();
  $('dfError').textContent = '';

  const designId = $('dfId').value.trim();
  const availCarats = Array.from($('dfCaratChips').querySelectorAll('input[type=checkbox]:checked')).map((c) => c.value);
  const extraSpecs = {};
  $('dfExtraSpecsList').querySelectorAll('.extra-spec-row').forEach((r) => {
    const k = r.querySelector('.es-key').value.trim();
    const v = r.querySelector('.es-val').value.trim();
    if (k && v) extraSpecs[k] = v;
  });

  const payload = {
    category_id: $('dfCategory').value,
    subcategory_id: $('dfSubcategory').value || null,
    name: $('dfName').value.trim(),
    design_code: $('dfCode').value.trim(),
    bom_code: $('dfBom').value.trim(),
    sku_code: $('dfSku').value.trim(),
    mold_no: $('dfMold').value.trim(),
    primary_carat: $('dfPrimaryCarat').value,
    available_carats: availCarats.length ? availCarats : [$('dfPrimaryCarat').value],
    metal_type: $('dfMetalType').value,
    metal_color: $('dfMetalColor').value,
    finish: $('dfFinish').value.trim(),
    making_style: $('dfMakingStyle').value.trim(),
    gross_weight_g: $('dfGrossW').value,
    net_weight_g: $('dfNetW').value,
    min_weight_g: $('dfMinW').value,
    max_weight_g: $('dfMaxW').value,
    stone_weight_ct: $('dfStoneW').value,
    length_value: $('dfLength').value.trim(),
    width_mm: $('dfWidth').value.trim(),
    thickness_mm: $('dfThickness').value.trim(),
    size_value: $('dfSize').value.trim(),
    lock_type: $('dfLockType').value.trim(),
    stone_details: $('dfStoneDetails').value.trim(),
    hallmark: $('dfHallmark').value.trim(),
    wastage_pct: $('dfWastage').value,
    making_charge: $('dfMakingCharge').value.trim(),
    lead_time_days: $('dfLeadTime').value,
    moq: $('dfMoq').value,
    gender: $('dfGender').value,
    collection: $('dfCollection').value.trim(),
    stock_status: $('dfStockStatus').value,
    tags: $('dfTags').value.split(',').map((t) => t.trim()).filter(Boolean),
    extra_specs: extraSpecs,
    notes: $('dfNotes').value.trim(),
    is_featured: $('dfFeatured').checked,
  };

  if (!designId && !state.newDesignFiles.length) {
    if (!confirm('Save this design without any photo? (Photos are needed for visual search)')) return;
  }

  const fd = new FormData();
  fd.append('metadata', JSON.stringify(payload));
  state.newDesignFiles.forEach((f) => fd.append('photos', f));

  $('dfSubmitBtn').disabled = true;
  $('dfSubmitBtn').textContent = 'Saving & Extracting Visual AI Fingerprints…';
  try {
    const url = designId ? `/api/designs/${encodeURIComponent(designId)}` : '/api/designs';
    const method = designId ? 'PUT' : 'POST';
    const res = await api(url, { method, body: fd });
    toast(`Saved "${res.design.name}" (${res.design.design_code}) & AI-indexed!`);
    await loadCategories();
    switchView('catalog');
  } catch (err) {
    $('dfError').textContent = err.message;
  } finally {
    $('dfSubmitBtn').disabled = false;
    $('dfSubmitBtn').textContent = designId ? 'Save Changes & Re-Index' : '✦ Save Design & Index for Visual Search';
  }
}

// ---------------------------------------------------------------------------
// BULK MULTI-PHOTO UPLOAD
// ---------------------------------------------------------------------------

function populateBulkCategorySelect() {
  populateCategorySelects();
}

function onBulkFilesSelected(files) {
  state.bulkFiles = Array.from(files || []);
  $('bulkFileSummary').textContent = state.bulkFiles.length
    ? `${state.bulkFiles.length} photo(s) selected — ready to batch import & AI index!`
    : 'Select multiple photos to import.';
}

async function submitBulkUpload(e) {
  e.preventDefault();
  $('bulkErr').textContent = '';
  if (!state.bulkFiles.length) {
    $('bulkErr').textContent = 'Please select one or more jewellery photos first.';
    return;
  }

  const batchSize = 15;
  const total = state.bulkFiles.length;
  let uploaded = 0;
  const allCreated = [];

  $('bulkSubmitBtn').disabled = true;
  $('bulkProgress').style.display = 'block';
  $('bulkResultGrid').innerHTML = '';

  try {
    for (let i = 0; i < total; i += batchSize) {
      const slice = state.bulkFiles.slice(i, i + batchSize);
      const fd = new FormData();
      fd.append('category_id', $('bulkCategory').value);
      if ($('bulkSubcategory').value) fd.append('subcategory_id', $('bulkSubcategory').value);
      fd.append('primary_carat', $('bulkCarat').value);
      fd.append('available_carats', $('bulkAvailCarats').value);
      fd.append('metal_color', $('bulkMetalColor').value);
      fd.append('bom_prefix', $('bulkBomPrefix').value);
      slice.forEach((f) => fd.append('photos', f));

      $('bulkProgressText').textContent = `Uploading & AI-indexing batch ${Math.floor(i / batchSize) + 1} (${uploaded}/${total})…`;
      const res = await api('/api/designs/bulk-upload', { method: 'POST', body: fd });
      uploaded += slice.length;
      allCreated.push(...(res.created || []));
      $('bulkProgressFill').style.width = `${Math.round((uploaded / total) * 100)}%`;
    }

    $('bulkProgressText').textContent = `✓ Done! ${allCreated.length} designs created and indexed for visual search.`;
    toast(`Bulk imported ${allCreated.length} jewellery designs!`);
    state.bulkFiles = [];
    $('bulkPhotoInput').value = '';
    $('bulkFileSummary').textContent = 'Select more photos for another batch.';
    $('bulkResultGrid').innerHTML = allCreated.map((c) => `
      <div class="design-card" onclick="openDesignDetail('${esc(c.id)}')">
        <div class="dc-img-wrap"><img src="${esc(c.thumb_url)}" alt="${esc(c.name)}"></div>
        <div class="dc-body">
          <div class="dc-title">${esc(c.name)}</div>
          <div class="dc-codes"><code>${esc(c.design_code)}</code></div>
        </div>
      </div>
    `).join('');
    loadCategories();
    loadCatalogStatsAndHistory();
  } catch (err) {
    $('bulkErr').textContent = err.message;
  } finally {
    $('bulkSubmitBtn').disabled = false;
  }
}

// ---------------------------------------------------------------------------
// CATEGORY & SUB-STYLE MANAGER
// ---------------------------------------------------------------------------

function renderCategoryManager() {
  const list = $('catManagerList');
  if (!list) return;
  if (!state.categories.length) {
    list.innerHTML = '<div class="empty-card"><h3>No categories yet</h3><p>Click "+ New Category" to add Chains, Kada, Bangle, Rings, Mangalsutra.</p></div>';
    return;
  }
  list.innerHTML = state.categories.map((c) => `
    <div class="cat-mgr-card">
      <div class="cat-mgr-head">
        <div class="ct-ico">${esc(c.icon || '✦')}</div>
        <div>
          <b style="font-size:16px">${esc(c.name)}</b>
          <span class="badge" style="margin-left:6px">${esc(c.code_prefix || 'JW')}</span>
          <span class="muted" style="margin-left:6px">${c.design_count} designs</span>
          <div class="muted">${esc(c.description || '')}</div>
        </div>
        <div class="cat-mgr-actions">
          <button type="button" class="btn btn-sm" onclick="openCategoryInCatalog('${esc(c.id)}')">View Designs</button>
          ${canEdit() ? `<button type="button" class="btn gold btn-sm" onclick="openSubcatModal('${esc(c.id)}')">＋ Add Sub-Style</button>` : ''}
          ${canEdit() ? `<button type="button" class="btn btn-sm" onclick="openCategoryModal('${esc(c.id)}')">✎ Edit</button>` : ''}
          ${canEdit() ? `<button type="button" class="btn btn-sm" onclick="deleteCategory('${esc(c.id)}')">🗑</button>` : ''}
        </div>
      </div>
      <div class="subcat-chip-grid">
        ${(c.subcategories || []).length ? c.subcategories.map((s) => `
          <div class="subcat-chip">
            <span style="cursor:pointer" onclick="openCategoryInCatalog('${esc(c.id)}','${esc(s.id)}')">
              <b>${esc(s.name)}</b> <small class="muted">(${esc(s.code_prefix || '—')} · ${s.design_count})</small>
            </span>
            ${canEdit() ? `<button type="button" onclick="openSubcatModal('${esc(c.id)}','${esc(s.id)}')" title="Edit">✎</button>` : ''}
            ${canEdit() ? `<button type="button" onclick="deleteSubcat('${esc(s.id)}')" title="Delete">✕</button>` : ''}
          </div>
        `).join('') : '<span class="muted">No sub-styles yet — click "+ Add Sub-Style" to organize styles inside this category.</span>'}
      </div>
    </div>
  `).join('');
}

function openCategoryModal(catId = '') {
  $('cmType').value = 'category';
  $('cmId').value = catId;
  $('cmParentId').value = '';
  $('cmIconField').style.display = 'grid';
  $('cmErr').textContent = '';

  const cat = catId ? state.categories.find((c) => c.id === catId) : null;
  $('catModalTitle').textContent = cat ? `Edit Category · ${cat.name}` : 'New Jewellery Category';
  $('cmName').value = cat ? cat.name : '';
  $('cmPrefix').value = cat ? cat.code_prefix : '';
  $('cmIcon').value = cat ? (cat.icon || '✦') : '✦';
  $('cmDesc').value = cat ? (cat.description || '') : '';
  $('cmSort').value = cat ? (cat.sort_order || 0) : (state.categories.length + 1) * 10;
  openModal('catModal');
}

function openSubcatModal(catId, subId = '') {
  const cat = state.categories.find((c) => c.id === catId);
  const sub = cat && subId ? (cat.subcategories || []).find((s) => s.id === subId) : null;
  $('cmType').value = 'subcategory';
  $('cmId').value = subId;
  $('cmParentId').value = catId;
  $('cmIconField').style.display = 'none';
  $('cmErr').textContent = '';

  $('catModalTitle').textContent = sub ? `Edit Sub-Style · ${sub.name}` : `New Sub-Style in ${cat ? cat.name : ''}`;
  $('cmName').value = sub ? sub.name : '';
  $('cmPrefix').value = sub ? sub.code_prefix : '';
  $('cmDesc').value = sub ? (sub.description || '') : '';
  $('cmSort').value = sub ? (sub.sort_order || 0) : 100;
  openModal('catModal');
}

async function submitCategoryModal(e) {
  e.preventDefault();
  $('cmErr').textContent = '';
  const type = $('cmType').value;
  const id = $('cmId').value;
  const parentId = $('cmParentId').value;
  const payload = {
    name: $('cmName').value.trim(),
    code_prefix: $('cmPrefix').value.trim(),
    icon: $('cmIcon').value.trim() || '✦',
    description: $('cmDesc').value.trim(),
    sort_order: Number($('cmSort').value || 0),
  };

  try {
    let url, method;
    if (type === 'category') {
      url = id ? `/api/categories/${encodeURIComponent(id)}` : '/api/categories';
      method = id ? 'PUT' : 'POST';
    } else {
      url = id ? `/api/subcategories/${encodeURIComponent(id)}` : `/api/categories/${encodeURIComponent(parentId)}/subcategories`;
      method = id ? 'PUT' : 'POST';
    }
    const res = await api(url, {
      method,
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    state.categories = res.categories || [];
    populateCategorySelects();
    renderHomeCategories();
    renderCatalogCategoryPills();
    renderCategoryManager();
    closeModal('catModal');
    toast('Saved successfully.');
  } catch (err) {
    $('cmErr').textContent = err.message;
  }
}

async function deleteCategory(catId) {
  const cat = state.categories.find((c) => c.id === catId);
  if (!confirm(`Delete category "${cat ? cat.name : catId}"?`)) return;
  try {
    const res = await api(`/api/categories/${encodeURIComponent(catId)}`, { method: 'DELETE' });
    state.categories = res.categories || [];
    populateCategorySelects();
    renderHomeCategories();
    renderCatalogCategoryPills();
    renderCategoryManager();
    toast('Category deleted.');
  } catch (err) { toast(err.message); }
}

async function deleteSubcat(subId) {
  let subName = subId;
  for (const c of state.categories) {
    const s = (c.subcategories || []).find((x) => x.id === subId);
    if (s) { subName = s.name; break; }
  }
  if (!confirm(`Delete sub-style "${subName}"? Designs inside will remain in their main category.`)) return;
  try {
    const res = await api(`/api/subcategories/${encodeURIComponent(subId)}`, { method: 'DELETE' });
    state.categories = res.categories || [];
    populateCategorySelects();
    renderHomeCategories();
    renderCatalogCategoryPills();
    renderCategoryManager();
    toast('Sub-style deleted.');
  } catch (err) { toast(err.message); }
}

// ---------------------------------------------------------------------------
// SETTINGS, AI ENGINE & INTERNET API CONFIGURATION
// ---------------------------------------------------------------------------

function updateEngineStatusBadges(ve) {
  if (!ve) return;
  const el = $('settingsEngineBadges');
  if (el) {
    el.innerHTML = [
      `<span class="badge ${ve.clip_vision ? 'ok' : ''}">CLIP ViT-B/32 Vision: ${ve.clip_vision ? 'Active' : 'Warming/Off'}</span>`,
      `<span class="badge ${ve.clip_text ? 'ok' : ''}">CLIP Text AI: ${ve.clip_text ? 'Active' : 'Off'}</span>`,
      `<span class="badge ${ve.resnet50 ? 'ok' : ''}">ResNet50 Texture: ${ve.resnet50 ? 'Active' : 'Off'}</span>`,
      `<span class="badge ${ve.akaze ? 'ok' : ''}">AKAZE Exact Geometry: ${ve.akaze ? 'Active' : 'Off'}</span>`,
      `<span class="badge ok">Indexed Photos: ${ve.indexed_images || 0}</span>`,
    ].join('');
  }
}

async function loadSettingsView() {
  try {
    const data = await api('/api/settings');
    const c = data.company || {};
    const i = data.internet || {};
    $('setCompanyName').value = c.company_name || 'Swarnshilp';
    $('setTagline').value = c.brand_tagline || '';
    $('setCodePrefix').value = c.default_code_prefix || 'SS';
    $('setMinSim').value = c.min_similarity_threshold || 42;
    $('setPublicShowroom').checked = !!c.showroom_public_mode;
    $('setHideBomSales').checked = !!c.hide_bom_for_sales;

    $('setInetProvider').value = i.provider || 'auto';
    $('setInetGl').value = i.country_gl || 'in';
    $('setPublicBase').value = i.public_base_url || '';
    $('setAllowEphemeral').checked = i.allow_ephemeral_upload !== false;

    $('lblSerpapi').textContent = i.serpapi_api_key_masked ? `(Saved: ${i.serpapi_api_key_masked})` : '(Not set)';
    $('lblSerper').textContent = i.serper_api_key_masked ? `(Saved: ${i.serper_api_key_masked})` : '(Not set)';
    $('lblSearchapi').textContent = i.searchapi_api_key_masked ? `(Saved: ${i.searchapi_api_key_masked})` : '(Not set)';
    $('lblBing').textContent = i.bing_visual_search_key_masked ? `(Saved: ${i.bing_visual_search_key_masked})` : '(Not set)';
    $('lblImgbb').textContent = i.imgbb_api_key_masked ? `(Saved: ${i.imgbb_api_key_masked})` : '(Not set)';

    ['setSerpapiKey', 'setSerperKey', 'setSearchapiKey', 'setBingKey', 'setImgbbKey'].forEach((k) => { $(k).value = ''; });
    updateEngineStatusBadges(data.visual_engine);
    if (data.reindex) $('reindexStatusBox').textContent = `Status: ${data.reindex.message || 'Ready'}`;
  } catch (err) { toast(err.message); }
}

async function saveSettings() {
  const internet = {
    provider: $('setInetProvider').value,
    country_gl: $('setInetGl').value.trim() || 'in',
    public_base_url: $('setPublicBase').value.trim(),
    allow_ephemeral_upload: $('setAllowEphemeral').checked,
  };
  if ($('setSerpapiKey').value.trim()) internet.serpapi_api_key = $('setSerpapiKey').value.trim();
  if ($('setSerperKey').value.trim()) internet.serper_api_key = $('setSerperKey').value.trim();
  if ($('setSearchapiKey').value.trim()) internet.searchapi_api_key = $('setSearchapiKey').value.trim();
  if ($('setBingKey').value.trim()) internet.bing_visual_search_key = $('setBingKey').value.trim();
  if ($('setImgbbKey').value.trim()) internet.imgbb_api_key = $('setImgbbKey').value.trim();

  try {
    const res = await api('/api/settings', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        company: {
          company_name: $('setCompanyName').value.trim(),
          brand_tagline: $('setTagline').value.trim(),
          default_code_prefix: $('setCodePrefix').value.trim(),
          min_similarity_threshold: Number($('setMinSim').value || 42),
          showroom_public_mode: $('setPublicShowroom').checked,
          hide_bom_for_sales: $('setHideBomSales').checked,
        },
        internet,
      }),
    });
    applyBranding(res.company);
    toast('Settings saved & API keys encrypted!');
    loadSettingsView();
  } catch (err) { toast(err.message); }
}

async function triggerReindex() {
  try {
    const res = await api('/api/admin/reindex', { method: 'POST' });
    $('reindexStatusBox').textContent = `Status: ${res.status.message}`;
    pollReindexStatus();
  } catch (err) { toast(err.message); }
}

function pollReindexStatus() {
  clearTimeout(pollReindexStatus._t);
  pollReindexStatus._t = setTimeout(async () => {
    try {
      const res = await api('/api/admin/reindex-status');
      $('reindexStatusBox').textContent = `Status: ${res.status.message}`;
      updateEngineStatusBadges(res.visual_engine);
      if (res.status.running) pollReindexStatus();
      else toast('AI Visual Re-Index complete!');
    } catch (_) {}
  }, 1500);
}

// ---------------------------------------------------------------------------
// USERS & ATOMIC BACKUPS
// ---------------------------------------------------------------------------

async function loadUsersAndBackups() {
  try {
    const [uData, bData] = await Promise.all([api('/api/users'), api('/api/backups')]);
    const users = uData.users || [];
    state.usersList = users;
    $('usersTableBody').innerHTML = users.map((u) => `
      <tr>
        <td><b>${esc(u.full_name)}</b></td>
        <td><code>${esc(u.username)}</code></td>
        <td><span class="badge">${esc(u.role)}</span></td>
        <td>${u.enabled ? '<span class="stock-dot">Enabled</span>' : '<span class="stock-dot oos">Disabled</span>'}</td>
        <td>
          <button type="button" class="btn btn-sm" onclick="openUserModalById('${esc(u.id)}')">Edit</button>
          ${u.id !== state.user.id ? `<button type="button" class="btn btn-sm" onclick="deleteUser('${esc(u.id)}')">Delete</button>` : ''}
        </td>
      </tr>
    `).join('');

    const backups = bData.backups || [];
    $('backupsList').innerHTML = backups.length
      ? backups.map((b) => `
          <div class="backup-row">
            <div>
              <b>${esc(b.name)}</b>
              <div class="muted">${fmtBytes(b.size_bytes)} · ${new Date(b.created_at).toLocaleString()}</div>
            </div>
            <a class="btn btn-sm" href="/api/backups/download/${encodeURIComponent(b.name)}" download>⬇ Download</a>
          </div>
        `).join('')
      : '<span class="muted">No backups yet. Click "Create Backup Now" to snapshot database + photos.</span>';
  } catch (err) { toast(err.message); }
}

function openUserModalById(id) {
  const u = state.usersList.find((x) => x.id === id) || null;
  openUserModal(u);
}

function openUserModal(u = null) {
  $('umId').value = u ? u.id : '';
  $('umTitle').textContent = u ? `Edit Account · ${u.username}` : 'Add Team User';
  $('umFullName').value = u ? u.full_name : '';
  $('umUsername').value = u ? u.username : '';
  $('umUsername').disabled = !!u;
  $('umRole').value = u ? u.role : 'Sales';
  $('umPassword').value = '';
  $('umPassword').required = !u;
  $('umPwHint').textContent = u ? '(leave blank to keep unchanged)' : '(min 8 chars)';
  $('umEnabled').checked = u ? !!u.enabled : true;
  $('umErr').textContent = '';
  openModal('userModal');
}

async function submitUserModal(e) {
  e.preventDefault();
  $('umErr').textContent = '';
  const id = $('umId').value;
  const payload = {
    full_name: $('umFullName').value.trim(),
    username: $('umUsername').value.trim(),
    role: $('umRole').value,
    password: $('umPassword').value,
    enabled: $('umEnabled').checked,
  };
  try {
    await api(id ? `/api/users/${encodeURIComponent(id)}` : '/api/users', {
      method: id ? 'PUT' : 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    closeModal('userModal');
    toast('User account saved.');
    loadUsersAndBackups();
  } catch (err) { $('umErr').textContent = err.message; }
}

async function deleteUser(id) {
  const u = state.usersList.find((x) => x.id === id);
  if (!confirm(`Delete user "${u ? u.username : id}"?`)) return;
  try {
    await api(`/api/users/${encodeURIComponent(id)}`, { method: 'DELETE' });
    toast('User deleted.');
    loadUsersAndBackups();
  } catch (err) { toast(err.message); }
}

async function createBackupNow() {
  toast('Creating database + photos backup…');
  try {
    const res = await api('/api/backups/create', { method: 'POST' });
    toast(`Backup created: ${res.filename}`);
    loadUsersAndBackups();
  } catch (err) { toast(err.message); }
}

async function runBackupRestore() {
  const file = $('restoreFile').files[0];
  const conf = $('restoreConfirm').value.trim();
  if (!file) { toast('Select a backup .tar.gz file first.'); return; }
  if (conf !== 'RESTORE') { toast('Type RESTORE in capital letters to confirm.'); return; }
  const fd = new FormData();
  fd.append('archive', file);
  fd.append('confirm', conf);
  toast('Restoring backup… do not close this tab.');
  try {
    const res = await api('/api/backups/restore', { method: 'POST', body: fd });
    toast(res.message || 'Restore complete!');
    setTimeout(() => location.reload(), 1200);
  } catch (err) { toast(err.message); }
}

// Track manual Design Code edits so auto-generator respects user overrides
document.addEventListener('input', (e) => {
  if (e.target && e.target.id === 'dfCode') {
    e.target.dataset.manual = e.target.value.trim() ? '1' : '';
  }
});

// Boot application
document.addEventListener('DOMContentLoaded', initApp);
