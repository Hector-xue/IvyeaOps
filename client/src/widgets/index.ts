/* 全局小部件的登记处：各自声明自己挂在哪儿、给谁看。外壳和悬浮球都不认识它们（见 lib/fabAccessories）。
   main.tsx import 一次即可。 */
import { registerFabAccessory } from "../lib/fabAccessories";
import { lazyRetry } from "../lib/lazyRetry";

// 额度接口只有管理员能读（routers/monitor 的 require_admin）
registerFabAccessory({
  id: "quota", order: 10, visible: (ctx) => ctx.isAdmin,
  Component: lazyRetry(() => import("../components/quota/QuotaFab")),
});
