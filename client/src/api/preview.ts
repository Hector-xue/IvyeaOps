import { api } from "./client";

/** 对话里的一张表存成真 xlsx（服务端 openpyxl 生成，数字格子写成数字）。第一行是表头。 */
export async function tableToXlsx(rows: string[][], name: string): Promise<Blob> {
  const { data } = await api.post("/preview/xlsx", { rows, name }, { responseType: "blob" });
  return data as Blob;
}
