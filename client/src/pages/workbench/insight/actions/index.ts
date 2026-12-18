/* 报告头上「接着做」的按钮，按报告类型登记。JobView 只查这张表，不认识具体类型；
   加一种报告的后续动作 = 在这里登记一个组件，JobView 不用改。 */
import type { ComponentType } from "react";
import type { InsightJob } from "../../../../api/insight";
import SpecToListing from "./SpecToListing";

export type JobAction = ComponentType<{ job: InsightJob }>;

export const JOB_ACTIONS: Readonly<Record<string, JobAction>> = {
  deep_spec: SpecToListing,
};
