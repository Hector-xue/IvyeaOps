"""模型配置搬家（一次性）：把以前几个重叠的槽收成三个——主脑、看图、生图。

下线的：全局兜底大模型、文本 / 视觉降级链、DeepSeek 专用 key、OpenAI 视觉 key、生图的 Apimart 默认档、
Hermes 主备模型。老用户可能正好只配了其中某一个在用，所以**先搬到新槽再下线**；旧值原样留在配置文件里
不删，回退版本还读得到。
"""
from __future__ import annotations

import logging
from typing import Any, Dict

logger = logging.getLogger("ivyea.core.settings_migrate")

FLAG = "models_migrated"


def _s(c: Dict[str, Any], k: str) -> str:
    return str(c.get(k) or "").strip()


def plan(c: Dict[str, Any]) -> Dict[str, Any]:
    """要写的新值。纯函数，方便测。不动主脑：主脑可能是在 IvyeaAgent 那边配的，见 adopt_brain。"""
    out: Dict[str, Any] = {}
    # 生图：没填自定义接口的，一直走的是 Apimart
    if not _s(c, "image_base_url"):
        if _s(c, "image_api_key") or _s(c, "apimart_key"):
            out["image_base_url"] = _s(c, "apimart_base") or "https://api.apimart.ai/v1"
            out["image_api_key"] = _s(c, "image_api_key") or _s(c, "apimart_key")
            out["image_model"] = _s(c, "image_model") or "gpt-image-2"
    elif not _s(c, "image_api_key") and _s(c, "apimart_key"):
        out["image_api_key"] = _s(c, "apimart_key")
    # 看图：独立槽空着的，以前依次退到兜底槽的视觉模型、OpenAI key、兜底槽的文本模型
    if not (_s(c, "vision_api_key") and _s(c, "vision_model")):
        if _s(c, "assistant_api_key") and _s(c, "assistant_vision_model"):
            out.update(vision_provider=_s(c, "assistant_provider"), vision_api_key=_s(c, "assistant_api_key"),
                       vision_base_url=_s(c, "assistant_base_url"), vision_model=_s(c, "assistant_vision_model"))
        elif _s(c, "openai_api_key"):
            out.update(vision_provider="openai", vision_api_key=_s(c, "openai_api_key"), vision_base_url="", vision_model="gpt-4o")
        elif (_s(c, "assistant_api_key") and _s(c, "assistant_model") and _s(c, "assistant_provider") != "deepseek"
              and (_s(c, "assistant_provider"), _s(c, "assistant_model")) != (_s(c, "ivyea_agent_provider"), _s(c, "ivyea_agent_model"))):
            # 兜底槽的文本模型以前也被推给 agent 当看图模型；DeepSeek 的文本接口不收图，搬过去没意义
            out.update(vision_provider=_s(c, "assistant_provider"), vision_api_key=_s(c, "assistant_api_key"),
                       vision_base_url=_s(c, "assistant_base_url"), vision_model=_s(c, "assistant_model"))
    return out


def brain_candidate(c: Dict[str, Any]) -> Dict[str, Any]:
    """主脑还没配时，老的文本账号里哪一套能顶上。"""
    if _s(c, "ivyea_agent_provider") or _s(c, "ivyea_agent_api_key"):
        return {}
    if _s(c, "assistant_provider") and _s(c, "assistant_api_key"):
        return {"ivyea_agent_provider": _s(c, "assistant_provider"), "ivyea_agent_api_key": _s(c, "assistant_api_key"),
                "ivyea_agent_model": _s(c, "assistant_model"), "ivyea_agent_base_url": _s(c, "assistant_base_url")}
    if _s(c, "deepseek_api_key"):
        return {"ivyea_agent_provider": "deepseek", "ivyea_agent_api_key": _s(c, "deepseek_api_key"),
                "ivyea_agent_model": "deepseek-flash", "ivyea_agent_base_url": ""}
    return {}


def run() -> None:
    from app.core import hub_settings as hs
    try:
        if hs.load().get(FLAG):
            return
        c = {**hs.legacy(), **hs.load()}
        new = plan(c)
        hs.save({**new, FLAG: True})
        if new:
            logger.info("模型配置已搬到新槽：%s", "、".join(sorted(new)))
    except Exception:  # noqa: BLE001 —— 搬家失败不能让服务起不来，下次启动再试
        logger.warning("模型配置搬家失败，下次启动再试", exc_info=True)


def adopt_brain(agent_ready: bool) -> bool:
    """主脑空着、agent 自己也没有可用模型时，把老的文本账号补给主脑。

    要等 agent 在线才判断：它可能早就在命令行里配好了（订阅登录、别的厂商），这时候补上去
    等于把用户的主脑换掉。
    """
    if agent_ready:
        return False
    from app.core import hub_settings as hs
    new = brain_candidate({**hs.legacy(), **hs.load()})
    if not new:
        return False
    hs.save(new)
    logger.info("主脑空着，用原来的文本账号补上了：%s", new["ivyea_agent_provider"])
    return True
