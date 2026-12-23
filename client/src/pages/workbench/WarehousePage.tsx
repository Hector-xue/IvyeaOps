import { useSearchParams } from "react-router-dom";
import { useAuth } from "../../App";
import { MetaItem, PageHeader } from "../../components/ds";
import DataGateway from "./settings/DataGateway";
import { WarehouseHelp } from "./settings/WarehouseHelp";

export default function WarehousePage() {
  const {role} = useAuth();
  const [params] = useSearchParams();
  const admin = role === "admin";
  return <div className="hs-page dsx-enter gw-page">
    <PageHeader title="本机数据仓" meta={<MetaItem>{admin?"查单条数据，管理授权与复用记录":"使用说明与离线演示"}</MetaItem>}/>
    {admin ? <DataGateway key={params.toString()} initialShop={params.get("type")==="lingxing_item"}
      initialHelp={params.get("tab")==="help"} initialRecords={params.get("tab")==="records"}/> :
      <div className="cmx gw-panel">
        <p className="gw-hint">此账号可查看说明和体验演示。实际查询、店铺记录和授权由工作台管理员管理。</p>
        <WarehouseHelp/>
      </div>}
  </div>;
}
