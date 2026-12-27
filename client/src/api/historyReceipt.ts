interface Receipt {
  id: string;
  version: string;
  status: "created" | "updated" | "replayed";
}

async function checked(r: Response) {
  if (!r.ok) {
    const error = await r.json().catch(() => null);
    throw new Error(typeof error?.detail === "string" ? error.detail : `HTTP ${r.status}`);
  }
  return r.json();
}

export async function saved(r: Response): Promise<Receipt> {
  const result = await checked(r);
  if (typeof result?.id !== "string" || !result.id || typeof result.version !== "string" ||
      !result.version || !["created", "updated", "replayed"].includes(result.status)) {
    throw new Error("保存回执不完整，请检查服务版本");
  }
  return result;
}

export async function removed(r: Response) {
  if ((await checked(r))?.ok !== true) throw new Error("删除回执不完整");
}
