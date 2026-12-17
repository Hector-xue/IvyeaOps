/**
 * 把 IvyeaAgent 的主脑（默认用哪家的哪个模型）写成全局默认：写 ops 的系统配置，再由后端下推给 agent。
 *
 * 任务台模型选择器的「设为默认」和能力市场的「设为主脑」共用这一份 —— 两处各写一遍，迟早一处漏了
 * 下面这条：**换服务商时必须把 ops 存的那把 key 和地址一起清空**。后端 sync_model_settings 会把
 * `ivyea_agent_api_key` 推成**新服务商**对应的环境变量：拿 A 家的 key 覆盖 B 家的，B 家原本配好的
 * key 就这么没了，而且毫无征兆。清空只是「不再下推」，agent 自己 .env 里各家已有的 key 一个都不动。
 */
import { getSettings, patchSettings } from "../api/settings";

export async function setBrainDefault(provider: string, model: string): Promise<void> {
  if (!provider || !model) throw new Error("服务商和模型都要有");
  const cur = await getSettings();
  const changingProvider = String(cur?.settings?.ivyea_agent_provider || "") !== provider;
  await patchSettings({
    ivyea_agent_provider: provider,
    ivyea_agent_model: model,
    ...(changingProvider ? { ivyea_agent_api_key: "", ivyea_agent_base_url: "" } : {}),
  });
}
