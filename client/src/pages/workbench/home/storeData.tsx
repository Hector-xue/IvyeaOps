import { useMemo, type ReactNode } from "react";
import { shopBoard, type ShopBoardKind, type AdDetailScope, type CampaignScope } from "../../../api/dataSources";
import { fetchInventory, fetchProfit, type InventoryResult, type ProfitResult } from "../../../api/insights";
import { fetchAdsBoard, fetchPromotions, type AdsBoard, type PromoBoard } from "../../../api/cockpit";
import { useLingXing } from "./lingxingContext";
import WarehouseRefresh from "./WarehouseRefresh";

const live = { fetchInventory, fetchProfit, fetchAdsBoard, fetchPromotions };

// 两个读取器共用看板契约。本机模式只读已授权快照，不通过 OpenAPI 回退。
function warehouseReads(revision:string):typeof live {
  function read<T>(kind:ShopBoardKind, params:object):Promise<T> {
    return shopBoard<T>(kind,revision,params);
  }
  return {
    fetchInventory: (o={})=>read<InventoryResult>("inventory",{target_days:o.targetDays,warn_days:o.warnDays}),
    fetchProfit: ()=>read<ProfitResult>("profit",{}),
    fetchAdsBoard: (o={})=>read<AdsBoard>("ads",{sid:o.sids||undefined, report:o.report,days:o.days}),
    fetchPromotions: (o={})=>read<PromoBoard>("promo",{
      include_ended:o.includeEnded, zone:Intl.DateTimeFormat().resolvedOptions().timeZone,
    }),
  };
}

export function useStoreReads() {
  const {warehouse} = useLingXing();
  const revision = warehouse?.revision;
  const reads = useMemo(()=>revision === undefined ? live : warehouseReads(revision),[revision,warehouse?.version]);
  return {reads, warehouse};
}

export function StoreRefresh({children, scope="settlement"}:{children:ReactNode;scope?:"settlement"|"fba"|"promotion_calendar"|CampaignScope|AdDetailScope}) {
  const {warehouse, reload} = useLingXing();
  if (!warehouse) return <>{children}</>;
  if (warehouse.historyOnly) return null;
  if (!warehouse.builtin) return <span>需在本机登录领星才能刷新网页报表</span>;
  return <WarehouseRefresh key={warehouse.revision+scope} revision={warehouse.revision} scope={scope}
    reload={()=>{warehouse.updated();void reload();}}/>;
}
