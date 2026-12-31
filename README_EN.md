[![IvyeaOps](docs/brand/cover.webp)](https://ivyea.com/ops/?lang=en)

[简体中文](README.md) · **English**　　[Install](https://ivyea.com/deploy.html?lang=en) · [Watch the 28-second demo](https://ivyea.com/ivyea-v31/ops/a3c0ad0445146baeb79b/media/ops-demo.mp4) · [User guide (中文)](docs/USAGE.md)

# IvyeaOps · AI workspace for Amazon sellers

[Get the mobile and desktop clients](https://github.com/Hector-xue/IvyeaOps/releases/tag/v1.14.3) · [Device Center](docs/decisions/0143-companion.md) · [Android](apps/android/README.md) · [Desktop](apps/desktop/README.md). Android and Windows x64 open workspaces in the app. Connect to one or more running workspaces. Android also supports a unified activity inbox and optional background checks. Guides are in Chinese.

**Open source and self-hosted.** Review store performance on your own computer or server. Ask an agent to investigate a change, trace its tool calls back to the reports and decide which changes your team should make.

[Windows x64](https://github.com/Hector-xue/IvyeaOps/releases/download/v1.14.8/IvyeaOps-Windows-x64-v1.14.8.zip) · [macOS on Apple Silicon](https://github.com/Hector-xue/IvyeaOps/releases/download/v1.14.8/IvyeaOps-macOS-v1.14.8.zip) · [Linux](#linux) · [v1.14.8 release notes](https://github.com/Hector-xue/IvyeaOps/releases/tag/v1.14.8) · [AGPL-3.0](LICENSE)

<a href="https://ivyea.com/ivyea-v31/ops/a3c0ad0445146baeb79b/media/ops-demo.mp4"><picture><source media="(max-width: 540px)" srcset="docs/demo/ops-phone.webp"><img alt="30-day sales trends in the business dashboard" src="docs/demo/ops-bi.webp"></picture></a>

[Full desktop image](docs/demo/ops-bi.webp) · [Mobile view](docs/demo/ops-phone.webp) · [Try the ACOS calculator](https://ivyea.com/ops/?lang=en#workflow)

> Recorded in v1.14.1 with 180 days of synthetic data for 12 products across two fictional stores. The dashboard queries a real local database. Store connections, staff availability and ad recommendations use sample responses. The recording stops at budget review. No live seller account, paid model call or ad change was involved.

## Find the campaign behind a spike in spend

**“Ad spend jumped yesterday. Orders didn't. Where should I look first?”**

Give the agent a store, marketplace, date range and target. Ask for analysis only. Compare periods in the dashboard, then have the ads specialist break down spend, clicks and attributed orders by campaign. If a search term report is available, flag costly queries with no orders. Check for missing reports and attribution lag before ruling out sales.

[![Campaign breakdown for a packing cube](docs/demo/ops-campaigns.webp)](docs/demo/ops-campaigns.webp)

Over seven days the two stores spent **17.6%** of attributed sales on ads. One automatic campaign for an 8 L packing cube drew 246 clicks and seven attributed orders. It spent USD 168 on USD 279.93 of ad sales. Its advertising cost of sales (ACOS) was **168 ÷ 279.93 ≈ 60.0%**.

At a 28% target, the same sales would imply $78.38 in spend over seven days. The daily budget is a separate decision. Before cutting it from USD 30 to USD 25.50, check margin, conversion and promotions. You might keep the budget, adjust bids or propose negative keywords.

![Daily budget change awaiting review](docs/demo/ops-ticket.webp)

**Hand off** a diagnosis with supporting figures, gaps and a draft for each campaign. [Local tickets and online review](docs/DATA-GATEWAY.md) have separate permissions. Check the platform response and subsequent results after any change.

## Take a product idea through launch

**“Should we sample an 8 L packing cube for the US? Which specs matter?”**

1. Open the new product launch flow under digital employees in the Bot console. Enter a category or reference ASIN and estimate Sorftime credits. Have the research specialist compare market samples, competing prices, keywords and critical reviews. Turn the findings into a brief. Test claims about water resistance or zippers on your own sample.
2. Approve the specs and start a separate Listing project. Your team handles samples, purchasing and shipping. Add photos you have rights to use, verify dimensions and package contents, then draft a title, five bullets, description and search terms with the listing specialist.
3. Check main images, A+ storyboards and marketplace translations in the [Listing workspace](docs/listing-visual-studio.md). Review each image against the product, check compliance and stock, then decide whether to submit. Follow tasks, deliverables, submission receipts and initial ads on the same [work order](docs/DIGITAL-EMPLOYEES.md).

![Starting a launch and tracking its stages](docs/demo/ops-launch.webp)

[AI shopping monitoring](docs/shopping.md) compares Amazon Alexa recommendations across shopping questions. Inspect the original answers and product cards, then repeat the same questions after editing a listing. Collection uses Pangolinfo credits. Scheduled collection is off by default.

## Assign the morning review

**“Our two stores sold $217,744.04 in 30 days. Which ASINs need attention today?”**

Compare sales, traffic, advertising and estimated gross profit with the prior period by store and ASIN. Cross-check inventory snapshots, lead times and promotions. Export the details. Ask the data specialist to check freshness, the ads specialist to review spend, and the research and listing specialists to flag market or page changes.

![Four specialists in the Bot console](docs/demo/ops-staff.webp)

See the [mobile ads view](docs/demo/ops-phone-ads.webp). Invite at least two available specialists to a discussion. Review the moderator’s summary and disagreements. Discussions consume model credits and produce text only. Convert the discussion into a work order, check assignments and acceptance criteria, then inspect tool calls, files and results in the task console. Save repeatable checks as Skills. Verify one store’s metrics before scheduling automation.

## First run

Download [v1.14.8](https://github.com/Hector-xue/IvyeaOps/releases/tag/v1.14.8), verify [SHA256SUMS.txt](https://github.com/Hector-xue/IvyeaOps/releases/download/v1.14.8/SHA256SUMS.txt) and extract the entire archive. On Windows x64, launch `IvyeaOpsServer.exe` and minimize the window to keep the service running. Closing the window stops the service. On an Apple Silicon Mac, open `IvyeaOps.app` and check the source when prompted. Closing the window keeps the service running. Click the Dock icon to reopen it or press ⌘Q to quit. The desktop bundles include the runtime.

### Linux

Start in an empty directory with Python 3.9+ (3.12 recommended), venv, curl, unzip and sha256sum. Installing dependencies requires internet access.

```bash
base=https://github.com/Hector-xue/IvyeaOps/releases/download/v1.14.8
curl -fL "$base/IvyeaOps-v1.14.8.zip" -o IvyeaOps-v1.14.8.zip &&
curl -fL "$base/SHA256SUMS.txt" -o SHA256SUMS.txt &&
grep -F '  IvyeaOps-v1.14.8.zip' SHA256SUMS.txt | sha256sum -c - &&
unzip IvyeaOps-v1.14.8.zip &&
cd IvyeaOps &&
IVYEA_GH_PROXY=none bash scripts/install.sh &&
bash scripts/start.sh
```

Set the admin password in the terminal, or press Enter to generate one and save it securely. The example sets `IVYEA_GH_PROXY=none` to connect directly to GitHub. You can also set `IVYEA_CN=0` to disable automatic mirror selection.

### Sign in and run a query

Open `http://127.0.0.1:8001` and sign in as `admin` with the installation password. For a new Windows x64 or macOS desktop setup, save the initial password shown once in the dialog and change it after signing in. Back up existing installations and read the [upgrade guide](docs/UPGRADE.md) first. Compatible Windows x64 servers check for updates from the account menu. If the menu offers local import, you can also select the matching ZIP and signed JSON manifest from the [official download page](https://ivyea.com/updates/ivyeaops/) to update offline. For v1.14.2 through v1.14.5, the [offline upgrade script](docs/windows-install.md) in a separately extracted v1.14.8 package also works when GitHub limits API requests.

Open **Getting started** from the account menu, or use **All tools → Local warehouse → Demo**. Run the first search and repeat it to see how results are reused offline. Configure a model endpoint, model name and key when needed. The [Windows helper](https://github.com/Hector-xue/IvyeaOps/releases/download/v1.14.1/Ivyea-Windows-Local.zip) and [warehouse guide](https://github.com/Hector-xue/IvyeaOps/releases/download/v1.14.1/Ivyea-Warehouse-Guide.pdf) are for optional read-only queries across computers. You can authorize accounts directly in the workspace.

Open **Bot console → New work order → Image history** for your retained requests. Download your images before the provider’s links expire. [Illustrated guide](https://ivyea.com/deploy.html?lang=en#create)

[Deployment guide](https://ivyea.com/deploy.html?lang=en) · [Windows setup](docs/windows-install.md) · [Server and HTTPS](docs/INSTALL.md) · [Troubleshooting](docs/TROUBLESHOOTING.md) · [Other releases](https://github.com/Hector-xue/IvyeaOps/releases)

The website has an English guide. Detailed repository manuals and the recorded interface are in Chinese.

## Where the data comes from

[![Connecting sources in the local warehouse](docs/demo/ops-warehouse.webp)](docs/DATA-GATEWAY.md)

**Check local records first.** Website sign-in and browser-based queries require an administrator and permission from the site for automated access. Verify the marketplace, account, collection time and date range. Reused records keep the original timestamp. On-demand queries and scheduled refreshes are separate. Business analytics may queue a fetch for missing or stale data. You can also import campaign and promotion details as CSV or XLSX in their respective views.

- **Lingxing ERP** supports OpenAPI application credentials or a separately authorized browser session for reading and exporting reports. Site verification, subscription limits and page changes can interrupt collection. Each source has separate records and sync settings.
- **SellerSprite** supports an API key or an authorized website account for competitor and traffic research, depending on the tool. **Helium 10** has separate OAuth and web membership flows. Available queries depend on the account.
- **Sorftime** uses an API key for market, keyword, category and review research. Check credits first. Agents can call tools such as **SIF** through MCP. Each service still requires its own authorization.
- **Amazon APIs** require seller authorization through a configured agent or the relevant advertising integration. Web membership alone confers no API access. Check provider subscriptions, quotas, model charges and actual tool results before relying on any integration.

[Warehouse and imports](docs/DATA-GATEWAY.md) · [Lingxing setup](docs/lingxing-erp-guide.md) · [Configuration](docs/CONFIG.md)

## What can change a live store?

- Data collection, suggestions and local tickets leave campaigns unchanged. Before online review, verify the store, marketplace, object and current value. Controlled API writes depend on separate switches, store allowlists, reviews and approvals. Lingxing writes default to off.
- [Ad rules](docs/AD-RULES.md) can qualify for automatic execution with per-store authorization, consecutive reconciliations, rule eligibility and independent reviews. **Some operations can run without a fresh human click.** Saving or submitting on a live website can take effect immediately. Check the platform before retrying an uncertain request.
- Databases, uploads, settings and authorized sessions are primarily held on the host. Remote sign-in passes through that server. Model providers, external agents, MCP servers and APIs may receive prompts, selected documents, business fields, tool inputs and results. Test with redacted samples and grant minimal access.

Administrators approve registrations, assign module access by role and review audit logs. The built-in terminal can access host files. Limit admin privileges. Keep `server/.env`, `data/` and credentials out of Git. Retain the previous version before upgrading. For migration, use a password-protected backup, preserve `data/.master.key` and settings, and copy important media separately. See [operations](docs/OPERATIONS.md) and [security reporting](SECURITY.md).

## For developers

![Architecture overview of local components and optional external services](docs/brand/architecture.svg)

React, TypeScript and Vite power the client. FastAPI serves the built client and business APIs. The distribution bundles [IvyeaAgent](https://github.com/Hector-xue/ivyea-agent) v1.17.2. Organize team references in the knowledge base, manage Skills and MCP tools in the marketplace and connect external CLIs as needed. Engines differ in tool, approval and session support.

Follow [CONTRIBUTING](CONTRIBUTING.md) to set up an isolated environment and install client and server dependencies before running `bash scripts/dev.sh`. For containers, check the [Dockerfile](Dockerfile) and [Compose](docker-compose.yml) ports, environment file and persistent volume. See [AGENTS.md](AGENTS.md) and [design decisions](docs/decisions/).

## Community and support

After troubleshooting, [open an issue](https://github.com/Hector-xue/IvyeaOps/issues) with the version, reproduction steps and a diagnostic bundle you have reviewed and redacted. This project is maintained individually with no guaranteed response time. For private deployments, ERP integrations, custom reports and workflows, development support or one-to-one help, message the WeChat official account with “商业合作”, your needs and environment.

**WeChat group “Ivyea 的精神股东们” and official account** · If the group code expires, request a new one through the official account.

<img src="docs/assets/wechat-group-qr.png" width="158" alt="Ivyea WeChat group"> <img src="docs/assets/wechat-official-account-qr.jpg" width="158" alt="Ivyea official account">

[Buy the maintainer a coffee via WeChat Pay](docs/assets/wechat-pay-qr.png)

**License and credits** · [AGPL-3.0](LICENSE) · [Changelog](CHANGELOG.md). If users interact with a modified version over a network, offer them the corresponding source under section 13. The external agent UI adapts [CloudCLI UI](https://github.com/siteboon/claudecodeui) (AGPL-3.0) with local changes. [Hermes Agent](https://github.com/NousResearch/hermes-agent) by NousResearch runs as an optional separate program. Its source is not bundled. Thanks to the FastAPI, React, Vite and xterm.js communities.

**More from Ivyea** · [CLI agent](https://agent.ivyea.com/?lang=en) · [Qianmian](https://qianmian.ivyea.com/en) · [Seller simulation](https://ivyea.com/sandbox/?lang=en) · [Mendao](https://ivyea.com/mendao/?lang=en) · [All products](https://ivyea.com/?lang=en)
