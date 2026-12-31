// Listing 工作台 Shell：项目栏 + 五步流程导航 + 各步内容。
// 全面重做版：长任务后台化（SSE 进度 + 刷新恢复）、自动保存、toast 通知、
// 每个动作独立 busy —— 详见 useListingProject。
import { Link, useSearchParams } from "react-router-dom";
import Icon from "../../../components/Icon";
import { Card, CopyCode, EmptyState, MetaItem, PageHeader } from "../../../components/ds";
import { useMemo, useState } from "react";
import { Loader2 } from "lucide-react";
import "./listing.css";
import CopyStep from "./CopyStep";
import DeliveryStep from "./DeliveryStep";
import PublishStep from "./PublishStep";
import { useAuth } from "../../../App";
import ProductStep from "./ProductStep";
import ProjectRail from "./ProjectRail";
import { ToastProvider, useToast } from "./toast";
import { useListingProject } from "./useListingProject";
import VisualStep from "./VisualStep";
import Flag from "../../../components/Flag";

type StepKey = "product" | "copy" | "visual" | "delivery" | "publish";

const STEPS: { key: StepKey; label: string }[] = [
  { key: "product", label: "素材与洞察" },
  { key: "copy", label: "Listing 文案" },
  { key: "visual", label: "视觉套图" },
  { key: "delivery", label: "交付" },
  { key: "publish", label: "发布" },
];

const STEP_JOBS: Record<StepKey, string[]> = {
  product: ["scrape", "analyze"],
  copy: ["copy"],
  visual: ["plan", "render_set", "review_set"],
  delivery: [], publish: [],
};

function WorkbenchInner() {
  const notify = useToast();
  const state = useListingProject(notify);
  const admin = useAuth().role === "admin";
  const [params] = useSearchParams();
  const flow = params.get("flow") || "";
  const [step, setStep] = useState<StepKey>(() => admin && new URLSearchParams(window.location.search).get("step") === "publish" ? "publish" : "product");
  const [published, setPublished] = useState<Record<string,string>>({});
  const publishState = published[state.activeId || ""] || "";
  const {
    projects, activeId, project, projectLoading, scrape, analysis,
    copyResult, creativeSets, jobs, renderJobs,
  } = state;

  const stepDone: Record<StepKey, boolean> = useMemo(() => {
    const gallery = creativeSets.gallery;
    const galleryDone = Boolean(gallery?.images?.length
      && gallery.images.every((i) => i.final_url && i.render_qa?.ready));
    return {
      product: Boolean(scrape.summary.title && analysis.text),
      copy: Boolean(copyResult?.titles?.length),
      visual: galleryDone,
      publish: publishState === "verified",
      delivery: galleryDone && Boolean(copyResult?.titles?.length),
    };
  }, [scrape, analysis, copyResult, creativeSets, publishState]);

  // 做到一半：有进展但没完成。以前这种情况也写「待开始」——采集完、只差分析的项目看着像什么都没做
  const stepStarted: Record<StepKey, boolean> = useMemo(() => {
    const gallery = creativeSets.gallery;
    return {
      product: Boolean(scrape.summary.title || analysis.text),
      copy: false,
      visual: Boolean(gallery?.images?.length),
      publish: !!publishState,
      delivery: Boolean(gallery?.images?.some((i) => i.final_url) || copyResult?.titles?.length),
    };
  }, [scrape, analysis, copyResult, creativeSets, publishState]);

  const stepRunning: Record<StepKey, boolean> = useMemo(() => {
    const anyRender = Object.values(renderJobs).some((j) => j.status === "running");
    return {
      product: STEP_JOBS.product.some((k) => jobs[k]?.status === "running"),
      copy: STEP_JOBS.copy.some((k) => jobs[k]?.status === "running"),
      visual: STEP_JOBS.visual.some((k) => jobs[k]?.status === "running") || anyRender,
      delivery: false,
      publish: ["sending","accepted","processing","queued"].includes(publishState),
    };
  }, [jobs, renderJobs, publishState]);

  return (
    <div className="lsx dsx-enter">
      <PageHeader title="Listing 工作台"
        meta={<MetaItem>从产品事实到文案、套图和交付，任务在后台跑，可以随时离开</MetaItem>}
        actions={project && (
          <div className="lsx-ctx">
            <Flag code={project.marketplace || "US"} />
            <CopyCode text={project.asin} />
            {admin && ["US","JP"].includes(project.marketplace) && <Link className="dsx-btn sm" to={"/shopping?"+new URLSearchParams({site:project.marketplace,asin:project.asin})}>AI 推荐监测</Link>}
          </div>
        )} />

      <div className="listing-layout lst-layout">
        <ProjectRail
          projects={projects}
          activeId={activeId}
          onSelect={state.setActiveId}
          onCreate={state.createProject}
          onDelete={state.removeProject}
        />

        <div className="listing-main">
          {admin && /^m[a-f0-9]{10}$/.test(flow) && <Link className="cmx-link bw-staff-back" to={"/bots/"+flow}>返回新品工作单</Link>}
          {!activeId ? (
            <Card>
              <EmptyState icon="listing" title="开始一个 Listing 项目"
                desc="在左侧输入 ASIN 新建项目。采集、AI 分析、文案与整套视觉都会围绕这个项目沉淀，全部后台执行、随时恢复。" />
            </Card>
          ) : projectLoading || !project ? (
            <div className="card wb-enter lst-loading" aria-busy="true" aria-live="polite">
              <div className="skeleton" style={{ height: 32, marginBottom: 12 }} />
              <div className="skeleton line lg" />
              <div className="skeleton line md" />
              <div className="skeleton line lg" />
              <div className="skeleton line sm" />
            </div>
          ) : (
            <div className="wb-enter" key={activeId}>
              <nav data-tour="listing-tabs" className={"lsx-steps" + (admin ? " lsx-publish" : "")} aria-label="Listing 流程">
                {STEPS.filter(s => admin || s.key !== "publish").map(({ key, label }, i) => {
                  const st = stepRunning[key] ? "run" : stepDone[key] ? "done" : stepStarted[key] ? "part" : "todo";
                  return (
                    <button key={key} className={"lsx-step " + st + (step === key ? " on" : "")} onClick={() => setStep(key)}
                            aria-current={step === key ? "step" : undefined}>
                      <span className="lsx-step-dot">
                        {st === "run" ? <Loader2 size={13} className="spin" /> : st === "done" ? <Icon name="step-ok" size={13} /> : <span className="dsx-num">{i + 1}</span>}
                      </span>
                      <span className="lsx-step-text">
                        <span className="lsx-step-label">{label}</span>
                        <span className="lsx-step-state">{st === "run" ? "进行中" : st === "done" ? "已完成" : st === "part" ? "未完成" : "待开始"}</span>
                      </span>
                    </button>
                  );
                })}
              </nav>

              <div key={step} className="wb-enter">
                {step === "product" && <ProductStep state={state} />}
                {step === "copy" && <CopyStep state={state} />}
                {step === "visual" && <VisualStep state={state} />}
                {step === "delivery" && <DeliveryStep state={state} />}
                {step === "publish" && admin && <PublishStep id={activeId} onStatus={status =>
                  setPublished(prev => prev[activeId] === status ? prev : { ...prev, [activeId]: status })} />}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

export default function ListingWorkbench() {
  return (
    <ToastProvider>
      <WorkbenchInner />
    </ToastProvider>
  );
}
