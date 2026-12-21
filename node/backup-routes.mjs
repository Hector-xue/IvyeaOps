import { AuthError, readJson, writeJson } from "./auth.mjs";
import {
  BackupError,
  backupCapabilities,
  backupDirectory,
  createBackup,
  listBackups,
  restoreBackup,
} from "./backup.mjs";
import { relative, resolve, sep } from "node:path";

const BACKUP_PATH = "/api/admin/backup";
const BACKUPS_PATH = "/api/admin/backups";
const RESTORE_PATH = "/api/admin/restore";

function isWithin(root, candidate) {
  const rel = relative(resolve(root), resolve(candidate));
  return rel === "" || (rel !== ".." && !rel.startsWith(`..${sep}`) && !rel.startsWith(sep));
}

function errorPayload(error) {
  return {
    detail: error?.detail || error?.message || "Node backup service error",
    ...(error?.code ? { code: String(error.code).slice(0, 80) } : {}),
  };
}

function sendError(response, error) {
  if (error instanceof AuthError || error instanceof BackupError || Number.isInteger(error?.status)) {
    writeJson(response, error.status || 400, errorPayload(error));
  } else if (!response.headersSent) {
    writeJson(response, 500, { detail: "Node backup service internal error" });
  } else {
    response.destroy(error);
  }
}

function requirePath(body) {
  const path = String(body?.path || "").trim();
  if (!path || path.length > 1024) throw new AuthError(422, "path 必须有效");
  return path;
}

export async function handleBackupRoute(request, response, pathname, { authService, dataDir, backupDir } = {}) {
  const isCreate = pathname === BACKUP_PATH && request.method === "POST";
  const isList = pathname === BACKUPS_PATH && request.method === "GET";
  const isRestore = pathname === RESTORE_PATH && request.method === "POST";
  if (!isCreate && !isList && !isRestore) return false;
  try {
    if (isCreate || isRestore) authService.ensureOrigin(request);
    authService.requireAdmin(request);
    const outputDir = backupDirectory(dataDir, backupDir);
    if (isList) {
      writeJson(response, 200, { total: listBackups({ dataDir, backupDir }).length, items: listBackups({ dataDir, backupDir }) });
      return true;
    }
    const body = await readJson(request);
    if (isCreate) {
      const passphrase = body?.passphrase === undefined ? "" : String(body.passphrase);
      const result = createBackup({
        dataDir,
        backupDir,
        passphrase,
        includeMedia: body?.include_media === true,
      });
      writeJson(response, 200, {
        ok: true,
        path: result.path,
        name: result.name,
        bytes: result.bytes,
        master_key_included: Boolean(result.manifest.master_key_included),
        warnings: result.manifest.master_key_included ? [] : ["master_key_not_included"],
        capabilities: backupCapabilities(),
      });
      return true;
    }
    const archivePath = resolve(requirePath(body));
    if (!isWithin(outputDir, archivePath)) throw new BackupError("restore archive must be in the backup directory", "backup_path_not_allowed", 400);
    if (body?.dry_run !== false && body?.dry_run !== true && body?.dry_run !== undefined) {
      throw new AuthError(422, "dry_run 必须是布尔值");
    }
    const dryRun = body?.dry_run !== false;
    if (!dryRun && body?.confirm !== true) throw new AuthError(400, "恢复会覆盖现有数据：请先看干跑报告，再带 confirm=true 执行");
    const report = restoreBackup({
      path: archivePath,
      dataDir,
      backupDir,
      passphrase: body?.passphrase === undefined ? "" : String(body.passphrase),
      dryRun,
      confirm: body?.confirm === true,
    });
    writeJson(response, 200, report);
    return true;
  } catch (error) {
    sendError(response, error);
    return true;
  }
}
