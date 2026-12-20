import {
  chmodSync,
  closeSync,
  cpSync,
  existsSync,
  lstatSync,
  mkdirSync,
  openSync,
  readFileSync,
  readdirSync,
  renameSync,
  rmSync,
  statSync,
  unlinkSync,
  writeFileSync,
} from "node:fs";
import { DatabaseSync } from "node:sqlite";
import { createCipheriv, createDecipheriv, createHash, pbkdf2Sync, randomBytes } from "node:crypto";
import { deflateRawSync, inflateRawSync } from "node:zlib";
import { basename, dirname, extname, join, relative, resolve, sep } from "node:path";
import { encryptMapping, isSecretKey, readSettingsFile } from "./config.mjs";
import { resolveDataDir } from "./sqlite.mjs";

export const BACKUP_MANIFEST = "manifest.json";
export const BACKUP_FORMAT_VERSION = 1;
export const BACKUP_LOCK_FILENAME = ".ivyea-backup.lock";
export const BACKUP_DEFAULT_DIR_SUFFIX = "-backups";
export const BACKUP_MAX_BYTES = 512 * 1024 * 1024;

const SKIP_SUFFIXES = [".sqlite3-wal", ".sqlite3-shm", ".db-wal", ".db-shm", ".log", ".tmp"];
const SKIP_DIRS = new Set(["backups", "logs", "imagegen-jobs", "image_workspace", "listing_images", "listing_copy_images"]);
const KEEP_WITHOUT_KEY = new Set([".master.key"]);
const KNOWN_SCHEMA_VERSIONS = new Map([
  ["users.sqlite3", 0],
  ["ivyea_runtime.sqlite3", 2],
  ["ivyea_knowledge.sqlite3", 1],
  ["ivyea_mcp.sqlite3", 1],
  ["ivyea_business.sqlite3", 1],
  ["ivyea_settings_effects.sqlite3", 1],
  ["mcp_tokens.sqlite3", 0],
]);
const SENSITIVE_PATH = /(master\.key|hub_settings\.json|token|secret|credential|password|cookie|authorization|mcp_oauth)/i;
const SQLITE_EXTENSIONS = new Set([".sqlite3", ".db"]);
const SQLITE_MAGIC = Buffer.from("SQLite format 3\0", "ascii");
const PBKDF2_ROUNDS = 240_000;

function text(value, max = 240) {
  return String(value ?? "").replace(/[\u0000-\u001f\u007f]/g, "").slice(0, max);
}

function hash(value) {
  return createHash("sha256").update(value).digest("hex");
}

function isWithin(root, candidate) {
  const rootPath = resolve(root);
  const candidatePath = resolve(candidate);
  const rel = relative(rootPath, candidatePath);
  return rel === "" || (rel !== ".." && !rel.startsWith(`..${sep}`) && !rel.startsWith(sep));
}

function safeArchivePath(value) {
  const name = text(value, 500);
  if (!name || name.startsWith("/") || name.includes("\\") || name.split("/").some((part) => !part || part === "." || part === "..")) {
    throw new BackupError("backup archive path is unsafe", "path_traversal", 400);
  }
  if (!name.startsWith("db/") && !name.startsWith("files/") && name !== BACKUP_MANIFEST && name !== "secrets/master.key.enc") {
    throw new BackupError("backup archive contains an unsupported path", "unexpected_archive_path", 400);
  }
  return name;
}

function sensitivePath(path) {
  return SENSITIVE_PATH.test(String(path || ""));
}

function crc32(value) {
  let crc = 0xffffffff;
  for (const byte of value) {
    crc ^= byte;
    for (let bit = 0; bit < 8; bit += 1) crc = (crc >>> 1) ^ (crc & 1 ? 0xedb88320 : 0);
  }
  return (crc ^ 0xffffffff) >>> 0;
}

function zipWrite(entries) {
  const locals = [];
  const centrals = [];
  let offset = 0;
  for (const entry of entries) {
    const nameBytes = Buffer.from(entry.name, "utf8");
    const raw = Buffer.isBuffer(entry.data) ? entry.data : Buffer.from(entry.data);
    const compressed = deflateRawSync(raw, { level: 6 });
    const crc = crc32(raw);
    const local = Buffer.alloc(30 + nameBytes.length + compressed.length);
    local.writeUInt32LE(0x04034b50, 0);
    local.writeUInt16LE(20, 4);
    local.writeUInt16LE(0, 6);
    local.writeUInt16LE(8, 8);
    local.writeUInt32LE(crc, 14);
    local.writeUInt32LE(compressed.length, 18);
    local.writeUInt32LE(raw.length, 22);
    local.writeUInt16LE(nameBytes.length, 26);
    nameBytes.copy(local, 30);
    compressed.copy(local, 30 + nameBytes.length);
    locals.push(local);

    const central = Buffer.alloc(46 + nameBytes.length);
    central.writeUInt32LE(0x02014b50, 0);
    central.writeUInt16LE(20, 4);
    central.writeUInt16LE(20, 6);
    central.writeUInt16LE(0, 8);
    central.writeUInt16LE(8, 10);
    central.writeUInt32LE(crc, 16);
    central.writeUInt32LE(compressed.length, 20);
    central.writeUInt32LE(raw.length, 24);
    central.writeUInt16LE(nameBytes.length, 28);
    central.writeUInt32LE(offset, 42);
    nameBytes.copy(central, 46);
    centrals.push(central);
    offset += local.length;
  }
  const directory = Buffer.concat(centrals);
  const end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50, 0);
  end.writeUInt16LE(0, 8);
  end.writeUInt16LE(entries.length, 10);
  end.writeUInt32LE(directory.length, 12);
  end.writeUInt32LE(offset, 16);
  return Buffer.concat([...locals, directory, end]);
}

function zipRead(buffer) {
  if (!Buffer.isBuffer(buffer) || buffer.length > BACKUP_MAX_BYTES) throw new BackupError("backup archive is too large", "archive_too_large", 413);
  let end = -1;
  for (let i = buffer.length - 22; i >= Math.max(0, buffer.length - 65_557); i -= 1) {
    if (buffer.readUInt32LE(i) === 0x06054b50) { end = i; break; }
  }
  if (end < 0) throw new BackupError("backup archive is not a valid ZIP", "invalid_archive", 400);
  const count = buffer.readUInt16LE(end + 10);
  const directorySize = buffer.readUInt32LE(end + 12);
  const directoryOffset = buffer.readUInt32LE(end + 16);
  if (directoryOffset + directorySize > end || count > 10_000) throw new BackupError("backup ZIP directory is invalid", "invalid_archive", 400);
  const entries = new Map();
  let cursor = directoryOffset;
  for (let index = 0; index < count; index += 1) {
    if (buffer.readUInt32LE(cursor) !== 0x02014b50) throw new BackupError("backup ZIP entry is invalid", "invalid_archive", 400);
    const method = buffer.readUInt16LE(cursor + 10);
    const compressedSize = buffer.readUInt32LE(cursor + 20);
    const size = buffer.readUInt32LE(cursor + 24);
    const nameLength = buffer.readUInt16LE(cursor + 28);
    const extraLength = buffer.readUInt16LE(cursor + 30);
    const commentLength = buffer.readUInt16LE(cursor + 32);
    const localOffset = buffer.readUInt32LE(cursor + 42);
    const name = safeArchivePath(buffer.subarray(cursor + 46, cursor + 46 + nameLength).toString("utf8"));
    if (entries.has(name)) throw new BackupError("backup ZIP contains duplicate entries", "duplicate_archive_path", 400);
    if (localOffset + 30 > buffer.length || buffer.readUInt32LE(localOffset) !== 0x04034b50) throw new BackupError("backup ZIP local entry is invalid", "invalid_archive", 400);
    const localNameLength = buffer.readUInt16LE(localOffset + 26);
    const localExtraLength = buffer.readUInt16LE(localOffset + 28);
    const dataStart = localOffset + 30 + localNameLength + localExtraLength;
    const dataEnd = dataStart + compressedSize;
    if (dataEnd > buffer.length) throw new BackupError("backup ZIP entry is truncated", "invalid_archive", 400);
    let data;
    if (method === 0) data = buffer.subarray(dataStart, dataEnd);
    else if (method === 8) data = inflateRawSync(buffer.subarray(dataStart, dataEnd));
    else throw new BackupError("backup ZIP compression is unsupported", "unsupported_compression", 400);
    if (data.length !== size || crc32(data) !== buffer.readUInt32LE(cursor + 16)) throw new BackupError("backup ZIP entry checksum is invalid", "archive_checksum_invalid", 400);
    entries.set(name, Buffer.from(data));
    cursor += 46 + nameLength + extraLength + commentLength;
  }
  return entries;
}

function deriveKey(passphrase, salt) {
  return pbkdf2Sync(String(passphrase), salt, PBKDF2_ROUNDS, 32, "sha256");
}

function seal(passphrase, value) {
  const salt = randomBytes(16);
  const nonce = randomBytes(12);
  const cipher = createCipheriv("aes-256-gcm", deriveKey(passphrase, salt), nonce);
  const body = Buffer.concat([cipher.update(value), cipher.final(), cipher.getAuthTag()]);
  return Buffer.concat([salt, nonce, body]).toString("base64url");
}

function unseal(passphrase, encoded) {
  const raw = Buffer.from(String(encoded), "base64url");
  if (raw.length < 16 + 12 + 16) throw new Error("sealed master key is invalid");
  const key = deriveKey(passphrase, raw.subarray(0, 16));
  const nonce = raw.subarray(16, 28);
  const body = raw.subarray(28, raw.length - 16);
  const tag = raw.subarray(raw.length - 16);
  const decipher = createDecipheriv("aes-256-gcm", key, nonce);
  decipher.setAuthTag(tag);
  return Buffer.concat([decipher.update(body), decipher.final()]);
}

function mode(path) {
  try { return statSync(path).mode & 0o777; } catch { return 0; }
}

function sqliteSchema(path) {
  let db;
  try {
    db = new DatabaseSync(path);
    const row = db.prepare("PRAGMA user_version").get();
    return Number(row?.user_version || 0);
  } finally {
    try { db?.close(); } catch {}
  }
}

function sqliteSnapshot(path, destination) {
  let source;
  let snapshot;
  try {
    source = new DatabaseSync(path);
    source.exec("PRAGMA busy_timeout=10000; PRAGMA wal_checkpoint(PASSIVE);");
    const escaped = String(destination).replaceAll("'", "''");
    source.exec(`VACUUM INTO '${escaped}'`);
    snapshot = readFileSync(destination);
  } catch (error) {
    throw new BackupError("unable to snapshot SQLite database", "sqlite_snapshot_failed", 503, { cause: error });
  } finally {
    try { source?.close(); } catch {}
    try { unlinkSync(destination); } catch {}
  }
  return snapshot;
}

function shouldSkip(name, relativePath, includeMedia) {
  // The master key is handled separately and is never archived in plaintext.
  if (name === ".master.key") return true;
  if (SKIP_SUFFIXES.some((suffix) => name.endsWith(suffix))) return true;
  const first = relativePath.split("/")[0];
  if (SKIP_DIRS.has(first) && !includeMedia) return true;
  if (first === "backups") return true;
  return false;
}

function collectFiles(root, includeMedia) {
  const files = [];
  const walk = (directory, prefix = "") => {
    for (const entry of readdirSync(directory, { withFileTypes: true }).sort((a, b) => a.name.localeCompare(b.name))) {
      const path = join(directory, entry.name);
      const relativePath = prefix ? `${prefix}/${entry.name}` : entry.name;
      if (shouldSkip(entry.name, relativePath, includeMedia)) continue;
      if (entry.isSymbolicLink()) continue;
      if (entry.isDirectory()) {
        walk(path, relativePath);
      } else if (entry.isFile()) {
        files.push({ path, relativePath });
      }
    }
  };
  walk(root);
  return files;
}

function resolveBackupDir(dataDir, explicit = undefined) {
  const source = resolveDataDir(dataDir);
  const configured = explicit ?? process.env.IVYEA_OPS_BACKUP_DIR;
  const output = resolve(String(configured || join(dirname(source), `${basename(source)}${BACKUP_DEFAULT_DIR_SUFFIX}`)));
  if (isWithin(source, output)) throw new BackupError("backup directory must be outside the data directory", "backup_dir_inside_data", 400);
  return output;
}

export function backupDirectory(dataDir, explicit = undefined) {
  return resolveBackupDir(dataDir, explicit);
}

function lockPath(directory) {
  return join(directory, BACKUP_LOCK_FILENAME);
}

function acquireLock(directory) {
  mkdirSync(directory, { recursive: true });
  const path = lockPath(directory);
  let fd;
  try {
    fd = openSync(path, "wx", 0o600);
    chmodSync(path, 0o600);
    return () => {
      try { closeSync(fd); } catch {}
      try { unlinkSync(path); } catch {}
    };
  } catch (error) {
    if (error?.code === "EEXIST") throw new BackupError("backup or restore is already running", "backup_in_progress", 409);
    throw error;
  }
}

export class BackupError extends Error {
  constructor(message, code = "backup_error", status = 503, options = {}) {
    super(message, options);
    this.name = "BackupError";
    this.code = code;
    this.status = status;
  }
}

function settingsPayload(path, dataDir) {
  const raw = readSettingsFile(dataDir);
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) throw new BackupError("hub_settings.json is invalid", "settings_corrupt", 503);
  let payload;
  try {
    payload = encryptMapping(raw, { dataDir });
  } catch (error) {
    throw new BackupError("hub_settings.json cannot be protected for backup", "settings_secret_protection_failed", 503, { cause: error });
  }
  for (const [key, value] of Object.entries(payload)) {
    if (isSecretKey(key) && typeof value === "string" && value && !value.startsWith("enc:v1:")) {
      throw new BackupError("hub_settings.json contains an unprotected secret", "settings_secret_unprotected", 503);
    }
  }
  void path;
  return Buffer.from(JSON.stringify(payload, null, 2), "utf8");
}

function sourceEntries(dataDir, includeMedia, temporaryDirectory) {
  const entries = [];
  for (const item of collectFiles(dataDir, includeMedia)) {
    const archivePath = item.relativePath === "hub_settings.json" ? "files/hub_settings.json"
      : SQLITE_EXTENSIONS.has(extname(item.relativePath).toLowerCase()) ? `db/${item.relativePath}`
        : `files/${item.relativePath}`;
    let payload;
    if (item.relativePath === "hub_settings.json") payload = settingsPayload(item.path, dataDir);
    else if (SQLITE_EXTENSIONS.has(extname(item.relativePath).toLowerCase())) {
      const staged = join(temporaryDirectory, `${entries.length}-${basename(item.path)}`);
      payload = sqliteSnapshot(item.path, staged);
    } else payload = readFileSync(item.path);
    entries.push({
      name: archivePath,
      data: payload,
      metadata: {
        path: archivePath,
        bytes: payload.length,
        sha256: hash(payload),
        mode: mode(item.path) || 0o600,
        sensitive: sensitivePath(item.relativePath),
        kind: SQLITE_EXTENSIONS.has(extname(item.relativePath).toLowerCase()) ? "sqlite" : "file",
        schema_version: SQLITE_EXTENSIONS.has(extname(item.relativePath).toLowerCase()) ? sqliteSchema(item.path) : null,
      },
    });
  }
  return entries;
}

function currentMasterKey(dataDir) {
  const path = join(dataDir, ".master.key");
  return existsSync(path) ? readFileSync(path) : null;
}

function createInternal({ dataDir, backupDir, passphrase = "", includeMedia = false, prefix = "ivyea-ops-backup", lock = true } = {}) {
  const source = resolveDataDir(dataDir);
  const outputDir = resolveBackupDir(source, backupDir);
  mkdirSync(source, { recursive: true });
  mkdirSync(outputDir, { recursive: true });
  const release = lock ? acquireLock(outputDir) : () => {};
  const temporaryDirectory = join(outputDir, `.staging-${randomBytes(8).toString("hex")}`);
  mkdirSync(temporaryDirectory, { recursive: true, mode: 0o700 });
  const stamp = new Date().toISOString().replace(/[-:]/g, "").replace(/\.\d{3}Z$/, "Z");
  const name = `${prefix}-${stamp}-${randomBytes(4).toString("hex")}.zip`;
  const destination = join(outputDir, name);
  const temporaryArchive = `${destination}.tmp`;
  try {
    const payloadEntries = sourceEntries(source, includeMedia, temporaryDirectory);
    const masterKey = currentMasterKey(source);
    const archiveEntries = payloadEntries.map((entry) => ({ name: entry.name, data: entry.data }));
    const manifestEntries = payloadEntries.map((entry) => entry.metadata);
    let masterKeyIncluded = false;
    if (passphrase && masterKey) {
      archiveEntries.push({ name: "secrets/master.key.enc", data: Buffer.from(seal(passphrase, masterKey), "ascii") });
      masterKeyIncluded = true;
    }
    const manifest = {
      format: BACKUP_FORMAT_VERSION,
      source: "node-native",
      created_at: new Date().toISOString(),
      include_media: Boolean(includeMedia),
      master_key_included: masterKeyIncluded,
      permissions: { data_dir: mode(source) || 0o700, master_key: masterKey ? mode(join(source, ".master.key")) || 0o600 : null },
      entries: manifestEntries,
      total_bytes: manifestEntries.reduce((total, entry) => total + entry.bytes, 0),
      omitted: ["*.sqlite3-wal", "*.sqlite3-shm", "*.db-wal", "*.db-shm", "logs", "backups", ...(includeMedia ? [] : ["image_workspace", "listing_images", "listing_copy_images"])],
    };
    archiveEntries.push({ name: BACKUP_MANIFEST, data: Buffer.from(JSON.stringify(manifest, null, 2), "utf8") });
    writeFileSync(temporaryArchive, zipWrite(archiveEntries), { mode: 0o600 });
    chmodSync(temporaryArchive, 0o600);
    renameSync(temporaryArchive, destination);
    return { path: destination, name, manifest, bytes: statSync(destination).size };
  } finally {
    try { rmSync(temporaryDirectory, { recursive: true, force: true }); } catch {}
    try { unlinkSync(temporaryArchive); } catch {}
    release();
  }
}

export function createBackup(options = {}) {
  return createInternal(options);
}

function inspectBuffer(buffer, archivePath = "") {
  const report = { ok: false, path: text(archivePath, 500), problems: [], warnings: [] };
  let entries;
  try { entries = zipRead(buffer); } catch (error) {
    report.problems.push(error?.code || "invalid_archive");
    return report;
  }
  if (!entries.has(BACKUP_MANIFEST)) {
    report.problems.push("missing_manifest");
    return report;
  }
  let manifest;
  try {
    manifest = JSON.parse(entries.get(BACKUP_MANIFEST).toString("utf8"));
  } catch {
    report.problems.push("invalid_manifest");
    return report;
  }
  report.manifest = manifest;
  if (Number(manifest?.format || 0) !== BACKUP_FORMAT_VERSION) report.problems.push("unsupported_format_version");
  if (!Array.isArray(manifest?.entries)) report.problems.push("invalid_manifest_entries");
  const declared = new Set();
  if (Array.isArray(manifest?.entries)) {
    for (const item of manifest.entries) {
      try { safeArchivePath(item.path); } catch { report.problems.push("path_traversal"); continue; }
      if (declared.has(item.path)) report.problems.push("duplicate_manifest_path");
      declared.add(item.path);
      const payload = entries.get(item.path);
      if (!payload) report.problems.push(`missing:${item.path}`);
      else if (hash(payload) !== item.sha256) report.problems.push(`checksum:${item.path}`);
      if (!Number.isInteger(item.bytes) || item.bytes !== payload?.length) report.problems.push(`size:${item.path}`);
      if (item.kind === "sqlite" && Number(item.schema_version || 0) > Number(KNOWN_SCHEMA_VERSIONS.get(basename(item.path)) ?? Number.MAX_SAFE_INTEGER)) report.problems.push(`schema:${item.path}`);
    }
  }
  const allowed = new Set([BACKUP_MANIFEST, "secrets/master.key.enc", ...declared]);
  for (const name of entries.keys()) if (!allowed.has(name)) report.problems.push(`extra:${name}`);
  if (manifest?.master_key_included && !entries.has("secrets/master.key.enc")) report.problems.push("missing:secrets/master.key.enc");
  if (!manifest?.master_key_included) report.warnings.push("master_key_not_included");
  report.ok = report.problems.length === 0;
  report.entries = [...entries.keys()].filter((name) => name !== BACKUP_MANIFEST && name !== "secrets/master.key.enc");
  return report;
}

export function inspectBackup(path) {
  try {
    const file = resolve(String(path));
    return inspectBuffer(readFileSync(file), file);
  } catch (error) {
    return { ok: false, path: text(path, 500), problems: [error?.code === "ENOENT" ? "backup_not_found" : "backup_unreadable"], warnings: [] };
  }
}

function destinationFor(target, archivePath) {
  const safe = safeArchivePath(archivePath);
  let relativePath;
  if (safe.startsWith("db/")) relativePath = safe.slice(3);
  else if (safe.startsWith("files/")) relativePath = safe.slice(6);
  else return null;
  const destination = resolve(target, relativePath);
  if (!isWithin(target, destination)) throw new BackupError("backup path escapes data directory", "path_traversal", 400);
  return destination;
}

function healthCheck(directory, manifest) {
  const problems = [];
  for (const entry of manifest.entries || []) {
    const destination = destinationFor(directory, entry.path);
    if (!destination || !existsSync(destination)) { problems.push(`missing:${entry.path}`); continue; }
    const payload = readFileSync(destination);
    if (hash(payload) !== entry.sha256) problems.push(`checksum:${entry.path}`);
  }
  for (const entry of manifest.entries || []) {
    if (entry.kind !== "sqlite") continue;
    const destination = destinationFor(directory, entry.path);
    let db;
    try {
      db = new DatabaseSync(destination);
      const integrity = db.prepare("PRAGMA integrity_check").get();
      if (String(integrity?.integrity_check || "").toLowerCase() !== "ok") problems.push(`integrity:${entry.path}`);
    } catch {
      problems.push(`sqlite:${entry.path}`);
    } finally { try { db?.close(); } catch {} }
  }
  for (const name of ["hub_settings.json", "connections_state.json"]) {
    const path = join(directory, name);
    if (existsSync(path)) {
      try { JSON.parse(readFileSync(path, "utf8")); } catch { problems.push(`json:${name}`); }
    }
  }
  return problems;
}

function extractToStage(entries, manifest, stage) {
  for (const entry of manifest.entries || []) {
    const destination = destinationFor(stage, entry.path);
    if (!destination) continue;
    mkdirSync(dirname(destination), { recursive: true, mode: 0o700 });
    writeFileSync(destination, entries.get(entry.path), { mode: Number(entry.mode) || 0o600 });
    chmodSync(destination, Number(entry.mode) || 0o600);
  }
  if (entries.has("secrets/master.key.enc")) return entries.get("secrets/master.key.enc");
  return null;
}

export function restoreBackup({ path, dataDir, passphrase = "", dryRun = true, backupDir, confirm = false } = {}) {
  const target = resolveDataDir(dataDir);
  const archivePath = resolve(String(path || ""));
  const report = inspectBackup(archivePath);
  report.dry_run = Boolean(dryRun);
  report.data_dir = target;
  if (!report.ok) return report;
  if (!dryRun && !confirm) {
    report.ok = false;
    report.problems.push("confirmation_required");
    return report;
  }
  let entries;
  try { entries = zipRead(readFileSync(archivePath)); } catch { report.ok = false; report.problems.push("invalid_archive"); return report; }
  if (report.manifest.master_key_included) {
    if (!passphrase) { report.ok = false; report.problems.push("passphrase_required"); return report; }
    try { unseal(passphrase, entries.get("secrets/master.key.enc").toString("ascii")); }
    catch { report.ok = false; report.problems.push("passphrase_invalid"); return report; }
  }
  report.will_overwrite = (report.manifest.entries || []).map((entry) => entry.path).filter((name) => existsSync(destinationFor(target, name)));
  if (dryRun) { report.restored = 0; return report; }

  const outputDir = resolveBackupDir(target, backupDir);
  mkdirSync(dirname(target), { recursive: true });
  const release = acquireLock(outputDir);
  const stage = join(dirname(target), `.ivyea-restore-${randomBytes(8).toString("hex")}`);
  const oldTarget = `${target}.pre-restore-${randomBytes(8).toString("hex")}`;
  let swapped = false;
  let preRestore;
  try {
    mkdirSync(stage, { recursive: true, mode: 0o700 });
    if (existsSync(target)) {
      if (!lstatSync(target).isDirectory()) throw new BackupError("restore target is not a directory", "invalid_restore_target", 400);
      cpSync(target, stage, { recursive: true, force: true, errorOnExist: false, preserveTimestamps: true });
    }
    const sealedKey = extractToStage(entries, report.manifest, stage);
    if (sealedKey) {
      const keyPath = join(stage, ".master.key");
      const key = unseal(passphrase, sealedKey.toString("ascii"));
      writeFileSync(keyPath, key, { mode: 0o600 });
      chmodSync(keyPath, 0o600);
    }
    const pre = createInternal({ dataDir: target, backupDir: outputDir, passphrase, includeMedia: true, prefix: "ivyea-ops-pre-restore", lock: false });
    preRestore = basename(pre.path);
    if (existsSync(target)) renameSync(target, oldTarget);
    renameSync(stage, target);
    swapped = true;
    const problems = healthCheck(target, report.manifest);
    if (problems.length) throw new BackupError("restored data failed health check", "restore_health_failed", 503);
    if (existsSync(oldTarget)) rmSync(oldTarget, { recursive: true, force: true });
    report.restored = report.manifest.entries.length;
    report.pre_restore_snapshot = preRestore;
    report.health = { ok: true, problems: [] };
    return report;
  } catch (error) {
    if (swapped) {
      try {
        rmSync(target, { recursive: true, force: true });
        if (existsSync(oldTarget)) renameSync(oldTarget, target);
      } catch {
        report.problems.push("rollback_failed");
      }
    } else if (existsSync(oldTarget) && !existsSync(target)) {
      try { renameSync(oldTarget, target); } catch { report.problems.push("rollback_failed"); }
    }
    report.ok = false;
    report.problems.push(error?.code || "restore_failed");
    report.pre_restore_snapshot = preRestore || null;
    return report;
  } finally {
    try { rmSync(stage, { recursive: true, force: true }); } catch {}
    try { rmSync(oldTarget, { recursive: true, force: true }); } catch {}
    release();
  }
}

export function listBackups({ dataDir, backupDir } = {}) {
  const folder = resolveBackupDir(dataDir, backupDir);
  if (!existsSync(folder)) return [];
  return readdirSync(folder).filter((name) => name.endsWith(".zip") && name.startsWith("ivyea-ops-")).sort().reverse().map((name) => {
    const path = join(folder, name);
    const report = inspectBackup(path);
    return { name, path, bytes: statSync(path).size, ok: report.ok, master_key_included: Boolean(report.manifest?.master_key_included), created_at: text(report.manifest?.created_at, 80), warnings: report.warnings || [] };
  });
}

export function backupCapabilities() {
  return {
    format: BACKUP_FORMAT_VERSION,
    node_native: true,
    source: "IVYEA_OPS_DATA_DIR",
    output: "outside_data_directory",
    sqlite: "snapshot_without_wal_or_shm",
    restore: "staging_atomic_swap_with_pre_restore_snapshot_and_health_check",
    sensitive_fields: "encrypted_or_marked; never returned",
  };
}
