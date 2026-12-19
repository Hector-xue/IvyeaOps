import { mkdirSync } from "node:fs";
import { join, resolve } from "node:path";
import { DatabaseSync } from "node:sqlite";

export const SQLITE_BUSY_TIMEOUT_MS = 10_000;
export const USERS_DB_FILENAME = "users.sqlite3";

export function resolveDataDir(value = process.env.IVYEA_OPS_DATA_DIR) {
  return resolve(String(value || join(process.cwd(), "data")));
}

export function configureDatabase(database) {
  // Keep these pragmas in one boundary so auth and later migrations cannot
  // silently diverge on locking or journal behavior.
  database.exec(`PRAGMA journal_mode=WAL; PRAGMA busy_timeout=${SQLITE_BUSY_TIMEOUT_MS};`);
  return database;
}

export function ensureUsersSchema(database) {
  database.exec(`
    CREATE TABLE IF NOT EXISTS users (
      id            INTEGER PRIMARY KEY AUTOINCREMENT,
      email         TEXT UNIQUE NOT NULL,
      password_hash TEXT NOT NULL,
      role          TEXT NOT NULL DEFAULT 'user',
      status        TEXT NOT NULL DEFAULT 'pending',
      created_at    INTEGER NOT NULL,
      approved_at   INTEGER,
      position      TEXT NOT NULL DEFAULT '',
      permissions   TEXT NOT NULL DEFAULT '[]'
    )
  `);
  for (const [column, definition] of [["position", "TEXT NOT NULL DEFAULT ''"], ["permissions", "TEXT NOT NULL DEFAULT '[]'"]]) {
    try {
      database.exec(`ALTER TABLE users ADD COLUMN ${column} ${definition}`);
    } catch (error) {
      if (!String(error?.message || error).toLowerCase().includes("duplicate column")) throw error;
    }
  }
  return database;
}

export function openDatabase({ dataDir = resolveDataDir(), filename, initializeUsers = false } = {}) {
  const directory = resolveDataDir(dataDir);
  mkdirSync(directory, { recursive: true });
  const database = configureDatabase(new DatabaseSync(join(directory, filename || USERS_DB_FILENAME)));
  if (initializeUsers) ensureUsersSchema(database);
  return database;
}

export function openUsersDatabase(options = {}) {
  return openDatabase({ ...options, filename: USERS_DB_FILENAME, initializeUsers: true });
}

export function transaction(database, callback) {
  database.exec("BEGIN IMMEDIATE");
  try {
    const result = callback(database);
    database.exec("COMMIT");
    return result;
  } catch (error) {
    try {
      database.exec("ROLLBACK");
    } catch {
      // Preserve the original transaction error.
    }
    throw error;
  }
}
