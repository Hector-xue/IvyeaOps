// DEP-01. checks/web.py --suite node 自动收集。仅合成数据，无网络和用户状态。
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import axios from "axios";
import i18next from "i18next";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import ReactMarkdown from "react-markdown";
import { matchRoutes } from "react-router-dom";
import { PrismLight } from "react-syntax-highlighter";
import python from "react-syntax-highlighter/dist/cjs/languages/prism/python.js";
import rehypeKatex from "rehype-katex";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import ts from "typescript";

const read = file => readFileSync(new URL("../" + file, import.meta.url), "utf8");

test("DEP-01-lock 公共源、完整性、当前平台安装与安全修订下界", () => {
  // 记录本次修复的分支下界。不能代替在线审计，React Router 剩余公告仍由 npm audit 阻断。
  const floors = {
    "@babel/core": "7.29.1", "@remix-run/router": "1.23.3", axios: "1.22.0",
    "baseline-browser-mapping": "2.11.0", browserslist: "4.28.7", esbuild: "0.25.0",
    "follow-redirects": "1.16.2", "form-data": "4.0.6", i18next: "26.3.4",
    "js-yaml": "3.15.2", katex: "0.18.2", nanoid: "3.3.18", parse5: "8.1.1",
    postcss: "8.5.23", "postcss-selector-parser": "6.1.6", prismjs: "1.30.0",
    "react-router-dom": "6.30.6", "react-router": "6.30.6", semver: "6.3.2",
    "source-map-js": "1.2.2", vite: "6.4.6",
  };
  const packages = JSON.parse(read("package-lock.json")).packages;
  for (const [path, entry] of Object.entries(packages)) {
    if (!path) continue;
    assert.match(entry.resolved, /^https:\/\/registry\.npmjs\.org\//, path);
    assert.match(entry.integrity, /^sha512-/, path);
    const name = path.split("node_modules/").at(-1);
    if (!Object.hasOwn(floors, name)) continue;
    assert.match(entry.version, /^\d+\.\d+\.\d+$/, path);
    assert.ok(entry.version.localeCompare(floors[name], "en", { numeric: true }) >= 0, path);
    assert.equal(JSON.parse(read(path + "/package.json")).version, entry.version, path);
  }
});

test("DEP-01-http 真实上下文拦截器保留凭据和隔离头，失效后拒绝发送", async () => {
  const source = ts.transpile(read("src/api/sessionContext.ts"), {
    module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2020,
  });
  const ctx = await import("data:text/javascript;base64," + Buffer.from(source).toString("base64"));
  let sent = 0;
  const api = axios.create({
    baseURL: "/api", withCredentials: true, timeout: 30000,
    adapter: async config => {
      sent++;
      return { config, status: 200, headers: {}, data: config.headers.get("X-Ops-Context") };
    },
  });
  ctx.protectContext(api, /^\/bi\//);
  ctx.bindContext("synthetic");
  const result = await api.post("/bi/check", { amount: "0.10" });
  assert.equal(result.data, "synthetic");
  assert.equal(result.config.withCredentials, true);
  assert.equal(result.config.timeout, 30000);
  assert.equal(result.config.method, "post");
  assert.equal(JSON.parse(result.config.data).amount, "0.10");
  assert.equal((await api.get("/auth/me")).data, undefined);
  globalThis.window = new EventTarget();
  try {
    ctx.bindContext("another");
    await assert.rejects(api.get("/bi/check"), /登录状态已变化/);
    assert.equal(sent, 2);
  } finally { delete globalThis.window; }
});

test("DEP-01-markdown 公式、表格、纯文本 HTML 与代码高亮", () => {
  const html = renderToStaticMarkup(React.createElement(ReactMarkdown, {
    remarkPlugins: [remarkGfm, remarkMath], rehypePlugins: [rehypeKatex],
  }, "$x^2$\n\n| 名称 | 金额 |\n| --- | --- |\n| A | 0.10 |\n\n<b>text</b>"));
  assert.match(html, /class="katex"/);
  assert.match(html, /<td>0\.10<\/td>/);
  assert.match(html, /&lt;b&gt;text&lt;\/b&gt;/);
  PrismLight.registerLanguage("python", python.default ?? python);
  const code = renderToStaticMarkup(React.createElement(PrismLight, {
    language: "python", useInlineStyles: false,
  }, "print(42)"));
  assert.match(code, /class="token number">42</);
});

test("DEP-01-locale 追加语言包与回退，路由保留编码参数", async () => {
  const instance = i18next.createInstance();
  await instance.init({ lng: "zh-CN", fallbackLng: "en", resources: {
    en: { common: { amount: "Amount" } }, "zh-CN": { common: { label: "标签" } },
  }, defaultNS: "common" });
  assert.equal(instance.t("label"), "标签");
  instance.addResourceBundle("ja", "common", { label: "ラベル" }, true, true);
  await instance.changeLanguage("ja");
  assert.equal(instance.t("label"), "ラベル");
  assert.equal(instance.t("amount"), "Amount");
  const route = matchRoutes([{ path: "/bots/:id" }], "/bots/%E6%B5%8B%E8%AF%95?tab=x");
  assert.equal(route[0].params.id, "测试");
});
