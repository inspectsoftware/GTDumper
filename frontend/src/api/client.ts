export interface OverviewData {
  version: string;
  gt_dir: string | null;
  scan_status: {
    telemetry_running: boolean;
    cdn_hunt_running: boolean;
    local_sync_running: boolean;
    last_telemetry_at: number;
    last_cdn_hunt_at: number;
    last_local_sync_at: number;
  };
  telemetry: TelemetrySnapshot | null;
  items: {
    total: number;
    null_placeholders: number;
    custom_renderers: number;
    tiered_immortal: number;
    hit_fx_items: number;
    max_id: number;
    distinct_textures: number;
    latest_snapshot: any;
  };
  prerelease: {
    leaks: LeakCounts;
    cdn_buckets_count: number;
    staging_buckets_count: number;
    gamedata_diffs_count: number;
    recent_unreleased: Leak[];
    buckets: CdnBucket[];
  };
  gamedata_counts: Record<string, number>;
  health: TrackerHealth[];
  events: IntelEvent[];
  ws_clients: number;
}

export interface TrackerHealth {
  key: string;
  label: string;
  status: 'ok' | 'quiet' | 'never' | 'off';
  last_ok_at: number;
  quiet_after_s: number;
  hint: string;
}

export interface LeakCounts {
  total: number;
  unreleased: number;
  particles: number;
  released: number;
  sightings: number;
  by_kind: Record<string, number>;
}

export interface Leak extends Omit<SpriteDiffRecord, 'old_pixels'> {
  kind: string;
  status: 'UNRELEASED' | 'RELEASED';
  status_label: string;
  released_item: { id: number; name: string } | null;
  has_icon: boolean;
  icon_png: string;
  buckets: string[];
  sightings: number;
  reserved_id: number | null;
}

export interface ProbableItem {
  key: string;
  name: string;
  guess: string;
  confidence: number;
  confidence_label: 'high' | 'medium' | 'low';
  evidence: {
    sprite: boolean;
    icon: boolean;
    renderer: string;
    reserved_id: number | null;
    sound: string[];
    text: Record<string, string>;
    effects: number;
    store_art: number;
  };
  cells: Leak[];
  effect_cells: Leak[];
  preview_png: string;
  first_seen_at: number;
}

export interface ArchivedVersion {
  id: number;
  label: string;
  item_count: number;
  version: number;
  created_at: number;
}

export interface ItemsDiffEntry {
  id: number;
  old_name?: string;
  item: ItemFull;
  changes?: Record<string, { old: unknown; new: unknown }>;
}

export type ItemsDiff = Record<'added' | 'un_nulled' | 'renamed' | 'modified' | 'removed', ItemsDiffEntry[]>;

export interface Recap {
  title: string;
  summary: string;
  items: {
    id: number;
    name: string;
    old_name: string;
    type: string;
    price: string;
    leaked_days_before: number | null;
  }[];
  leaks: Leak[];
  gamedata: { file: string; summary: string }[];
  packs: { title: string; price: string }[];
  code: { title: string; summary: string }[];
}

export interface TradeUnlock {
  item_id: number;
  name: string;
  is_immortal: boolean;
  unlock_date: string;
  unlock_iso: string;
  days_left: number;
}

export interface Dossier {
  key: string;
  title: string;
  score: number;
  flags: string[];
  ui_screens: string[];
  cpp_models: string[];
  localization_keys: string[];
  rpcs: string[];
  recent_diffs: string[];
}

export interface SpliceNode {
  id: number;
  name: string;
  rarity: number;
  children: SpliceNode[];
}

export interface SpliceTree {
  is_spliceable: boolean;
  tree: SpliceNode;
  total_steps: number;
  base_ingredients: { name: string; count: number }[];
  used_in: { id: number; name: string }[];
}

export interface ItemDetailData {
  item: ItemFull;
  obtain: { methods: string[]; notes: string[]; price: string };
  release_status: { label: string; projected: string };
  lifecycle: { timeline: { date: string; stage: string; detail: string }[] };
}

export interface StorageReport {
  database: number;
  cdn_copies: number;
  items_archive: number;
  diff_images: number;
  backups: number;
  backup_files: { name: string; size: number; created_at: number }[];
  last_run: { at: number; cdn_freed: number; images_freed: number; telemetry_rows_removed: number } | null;
}

export interface IntelEvent {
  id: number;
  severity: 'LEAK' | 'CRITICAL' | 'FEATURE' | 'UPDATE' | 'INFO' | string;
  category: string;
  title: string;
  summary: string;
  payload: Record<string, any>;
  created_at: number;
}

export interface CdnBucket {
  bucket_id: string;
  base_url: string;
  status: string;
  is_live_installer: boolean;
  installer_size: number;
  installer_last_modified: string;
  anchor_last_modified: string;
  first_seen_at: number;
  last_checked_at: number;
  asset_count: number;
  meta: Record<string, any>;
}

export interface SpriteDiffRecord {
  id: number;
  bucket_id: string;
  sheet_name: string;
  tx: number;
  ty: number;
  cell_size: number;
  classification: string;
  changed_pixels: number;
  old_pixels: number;
  new_pixels: number;
  matched_items: { id: number; name: string; rarity: number; is_null?: boolean }[];
  old_png: string;
  new_png: string;
  diff_png: string;
  side_by_side_png: string;
  created_at: number;
}

export interface GameDataDiffRecord {
  id: number;
  source: string;
  category: string;
  asset_path: string;
  change_type: string;
  summary: string;
  semantic: Record<string, any>;
  unified_diff: string;
  created_at: number;
}

export interface TelemetrySnapshot {
  captured_at?: number;
  created_at?: number;
  server_data: {
    growtopia1: ServerDataEntry;
    growtopia2: ServerDataEntry;
  };
  detail: {
    ok: boolean;
    online_user: number;
    wotd_name: string;
    wotd_url: string;
  };
  stores: {
    windows: any;
    macos: any;
    ios: any;
    android: any;
  };
}

export interface ServerDataEntry {
  ok: boolean;
  server: string;
  port: number;
  loginurl: string;
  meta: string;
  maint_active: boolean;
  maint_message: string;
  betas: { channel: string; label: string; server: string; port: number; loginurl: string }[];
  raw?: string;
}

export interface ItemFull {
  id: number;
  name: string;
  flags: number;
  flag_names: string[];
  action_type: number;
  action_name: string;
  clothing_type: number;
  clothing_name: string;
  collision_type: number;
  collision_name: string;
  rarity: number;
  break_hits: number;
  grow_time: number;
  max_amount: number;
  texture: string;
  texture_x: number;
  texture_y: number;
  spread_type: number;
  extra_file: string;
  renderer_file: string;
  info: string;
  recipe_0: number;
  recipe_1: number;
  hit_fx_name: string;
  hit_fx_duration_ms: number;
  tier: string;
  tier_name: string;
  is_null_placeholder: boolean;
  is_seed: boolean;
  extra_options?: string;
  extra_options2?: string;
  punch_options?: string;
  light_range?: number;
}

export async function apiGet<T = any>(path: string): Promise<T> {
  const res = await fetch(path);
  if (!res.ok) {
    throw new Error(`API ${path} failed (${res.status}): ${await res.text()}`);
  }
  return res.json();
}

const ADMIN_KEY_STORAGE = 'gtdumper_admin_key';

export async function apiPost<T = any>(path: string, body?: any): Promise<T> {
  const isForm = body instanceof FormData;
  const send = () => {
    const key = sessionStorage.getItem(ADMIN_KEY_STORAGE);
    return fetch(path, {
      method: 'POST',
      headers: {
        ...(isForm ? {} : { 'Content-Type': 'application/json' }),
        ...(key ? { Authorization: `Bearer ${key}` } : {}),
      },
      body: isForm ? body : body !== undefined ? JSON.stringify(body) : undefined,
    });
  };
  let res = await send();
  if (res.status === 403) {
    sessionStorage.removeItem(ADMIN_KEY_STORAGE);
    const key = window.prompt('This action needs the admin key (INGEST_KEY):')?.trim();
    if (key) {
      sessionStorage.setItem(ADMIN_KEY_STORAGE, key);
      res = await send();
    }
  }
  if (!res.ok) {
    throw new Error(`POST ${path} failed (${res.status}): ${await res.text()}`);
  }
  return res.json();
}

export function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB'];
  let val = bytes;
  let i = 0;
  while (val >= 1024 && i < units.length - 1) {
    val /= 1024;
    i++;
  }
  return `${val.toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
}

export function timeAgo(ts: number): string {
  if (!ts) return 'never';
  const diff = Math.max(0, Math.floor(Date.now() / 1000 - ts));
  if (diff < 5) return 'just now';
  if (diff < 60) return `${diff}s ago`;
  if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
  return `${Math.floor(diff / 86400)}d ago`;
}

export function connectEventSocket(onMessage: (msg: any) => void, onStatus: (connected: boolean) => void): () => void {
  let ws: WebSocket | null = null;
  let closed = false;
  let timer: number | undefined;

  const connect = () => {
    if (closed) return;
    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    ws = new WebSocket(`${proto}//${window.location.host}/ws/events`);
    ws.onopen = () => onStatus(true);
    ws.onclose = () => {
      onStatus(false);
      if (!closed) {
        timer = window.setTimeout(connect, 3000);
      }
    };
    ws.onerror = () => ws?.close();
    ws.onmessage = (ev) => {
      try {
        onMessage(JSON.parse(ev.data));
      } catch {
        // ignore
      }
    };
  };

  connect();
  return () => {
    closed = true;
    if (timer) window.clearTimeout(timer);
    ws?.close();
  };
}
