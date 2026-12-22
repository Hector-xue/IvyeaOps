/* 产品定义 → Listing 工作台：建一个 Listing 项目（参照商品 = 样本里月销最高的那个），
   把定义书的定位、规格、功能、外观、目标价、卖点写进「产品信息」，然后跳过去接着做文案和主图。
   交接内容由服务端在跑报告时一并算好（result.listing_handoff，见 server/app/services/insight/spec/report.py），
   这里只负责建项目、写信息、跳转；任何一步失败都把原因摆出来，不静默。 */
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useAuth } from "../../../../App";
import { Button } from "../../../../components/ds";
import { createProject, saveProductInfo } from "../../../../api/listing";
import { insightError, type InsightJob } from "../../../../api/insight";

type Handoff = {
  asin: string; marketplace: string; product_name: string; description: string;
  selling_points: string; target_audience: string;
};

export default function SpecToListing({ job }: { job: InsightJob }) {
  const navigate = useNavigate();
  const admin = useAuth().role === "admin";
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const h = (job.result as { listing_handoff?: Handoff | null } | null)?.listing_handoff;
  if (!h || !h.asin) return null;          // 定义书没写成：没有可交接的东西

  const go = async () => {
    setBusy(true);
    setError("");
    try {
      const { id } = await createProject(h.asin, h.marketplace);
      await saveProductInfo(id, {
        product_name: h.product_name, description: h.description,
        selling_points: h.selling_points, target_audience: h.target_audience,
      });
      navigate(`/listing?project=${encodeURIComponent(id)}`);
    } catch (e) {
      setError(insightError(e, "没建成 Listing 项目"));
      setBusy(false);
    }
  };
  return (
    <>
      <Button kind="secondary" icon="listing" onClick={go} disabled={busy}
              title={`建一个 Listing 项目（参照商品 ${h.asin}），把这份定义书写进产品信息`}>
        {busy ? "正在建项目…" : "交给 Listing 工作台"}
      </Button>
      {admin && <Button kind="secondary" onClick={() => navigate("/bots?tab=employees&report=" + encodeURIComponent(job.id))}>
        用这份报告开新品工作单
      </Button>}
      {error && <span className="sel-muted ins-act-err" role="alert">{error}</span>}
    </>
  );
}
