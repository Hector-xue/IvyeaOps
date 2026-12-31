[![IvyeaOps](docs/brand/cover.webp)](https://ivyea.com/ops/?lang=en)

<p align="center">
  <a href="README.md">中文</a> · <strong>English</strong>　<a href="https://ivyea.com/ops/?lang=en">Tour</a> · <a href="https://ivyea.com/deploy.html?lang=en">Setup</a> · <a href="docs/USAGE.md">Guide</a>
</p>

# AI workspace for Amazon sellers

**IvyeaOps** is open source and self-hosted. Work with AI agents to research products, write listings, track Amazon Alexa recommendations and review ad spend.

**[Download](#quick-start)** · [AI shopping](#ai-shopping-monitor) · [Ads](#ad-review) · [Launch](#product-launch)

## AI shopping monitor

**Alexa mentioned my brand. Did it show a card for my ASIN?**

Take a fictional 8 L packing cube on Amazon US. We simulated four answers to each of three questions. Out of 12 valid answers, **nine mention the brand, six show this product and three put it first**.

<a href="docs/demo/ops-shopping.webp"><picture><source media="(max-width: 540px)" srcset="docs/demo/ops-shopping-phone.webp"><img src="docs/demo/ops-shopping.webp" alt="Sample shopping results in v1.14.8. Brand mentioned in 75% of answers, product shown in 50%, listed first in 25%."></picture></a>

The cube appears in all four answers about weekend trips. Ask which cubes keep shoes separate from clothes and it disappears from all four, even though two answers still mention the brand. Open that question to see which products Alexa picked and why. Check whether your own product actually has a shoe compartment before revising the listing.

- **Compare products.** As an administrator, open the AI shopping monitor under All tools and add an ASIN. Reuse suitable questions in bulk for products in the same marketplace, brand and category. Switch products to see their separate histories.
- **Retest a listing.** Record when your changes went live and repeat the original questions. Compare results within one task version and mode. Natural shopping and controlled tests have separate scores. Product-specific Q&A checks product facts.

> The v1.14.8 dashboard uses synthetic answers. Simulated recommendations cannot measure actual exposure or sales. Collection uses Pangolinfo credits. The daily budget starts at zero and scheduling is off. Saving a task does not start collection. [Setup, costs and metrics](docs/shopping.md)

## Ad review

**The two stores have a combined ACOS of 17.6%. Why look at this packing cube?**

The dashboard shows roughly $217,744 in sales across two sample stores over 30 days. Switch to the last seven days and break the numbers down by campaign.

<picture><source media="(max-width: 540px)" srcset="docs/demo/ops-phone.webp"><img src="docs/demo/ops-bi.webp" alt="Business dashboard with 30 days of sales and order trends for two fictional stores"></picture>

The automatic campaign drew 246 clicks and seven attributed orders. Spending $168 on $279.93 in ad sales puts **advertising cost of sales (ACOS) at 60.0%**. At a 28% target, the same sales would imply **$78.38** in spend over seven days. Check margin, promotions and attribution lag before changing a daily budget.

> **Ask the ads specialist**　Review US packing cube ads for the last seven days. List spend and attributed orders by campaign. Flag costly search terms with no orders and identify missing reports. Analysis only. Leave campaigns unchanged.

[Watch the 28-second demo](https://ivyea.com/ivyea-v31/ops/a3c0ad0445146baeb79b/media/ops-demo.mp4) · [Inspect the campaign](docs/demo/ops-campaigns.webp) · [Try a different ACOS target](https://ivyea.com/ops/?lang=en#workflow)

## Product launch

**Is a separate shoe compartment worth adding?**

Open the launch workflow under Digital employees in the Bot console. Enter a category or a reference ASIN and estimate Sorftime credits. Ask the research specialist to review keywords, competitor complaints and prices. Have the listing specialist identify the measurements and photos a buyer would need.

![Digital employees and the launch workflow from market research to listing](docs/demo/ops-launch.webp)

1. **Turn a discussion into a work order.** Invite at least two available agents. A discussion uses model credits and produces text. Convert it to a work order and check assignments, deliverables and acceptance criteria. [Agent handbook](docs/DIGITAL-EMPLOYEES.md)
2. **Verify the sample.** Check the divider, capacity and package contents. Start a [Listing project](docs/listing-visual-studio.md) with photos you can use, then draft the title, bullets and A+ storyboard. Open Image history under New work order to download saved images or [continue editing](https://ivyea.com/deploy.html?lang=en#history).
3. **Hand off files and check results.** Drag a ZIP into the task console and copy its path to a terminal on the same host. An original file may be stored without the model reading it. Inspect tool calls, output files and platform responses. Save recurring checks as Skills.

The dashboard, launch screen and video come from v1.14.1. Stores, products, staff availability and ad proposals are examples. The video stops at budget review without changing a live campaign.

## Quick start

**Host a workspace**　[Windows x64](https://github.com/Hector-xue/IvyeaOps/releases/download/v1.14.8/IvyeaOps-Windows-x64-v1.14.8.zip) · [macOS on Apple Silicon](https://github.com/Hector-xue/IvyeaOps/releases/download/v1.14.8/IvyeaOps-macOS-v1.14.8.zip) · [Linux](#linux) · [v1.14.8 release notes](https://github.com/Hector-xue/IvyeaOps/releases/tag/v1.14.8)

**Join a workspace**　Open your team’s URL in a browser or [download the Android and Windows clients](https://github.com/Hector-xue/IvyeaOps/releases/tag/v1.14.3) to connect to a running workspace.

### First run

Choose a package for your computer or server, verify [SHA256SUMS.txt](https://github.com/Hector-xue/IvyeaOps/releases/download/v1.14.8/SHA256SUMS.txt) and extract the entire archive into an empty folder. Windows and Mac packages include the runtime.

- **Windows x64**　Launch `IvyeaOpsServer.exe`. Minimize the control window to keep the server running. Closing that window stops the service.
- **Apple Silicon Mac**　Open `IvyeaOps.app` and check the source when prompted. Closing the window keeps the server running. Click its Dock icon to reopen or press ⌘Q to quit.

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

Set an administrator password in the terminal or press Enter to generate one and save it securely. This example connects directly to GitHub. Set `IVYEA_CN=0` to disable automatic mirror selection. [Server and HTTPS](docs/INSTALL.md)

### Sign in and run a query

1. On a new desktop installation, save the credentials shown in the one-time dialog. Open the URL shown by the launcher, normally `http://127.0.0.1:8001`. Sign in as `admin`. Change the password under System settings → More settings → Account security.
2. Go to All tools → Local warehouse → Demo. Run the first query and repeat it. Both results should show **7,654** with **one** simulated web query. This offline exercise needs no store account or model key.
3. To enable AI, configure the global agent under System settings → Connections. Reopen Getting started from the account menu. [Illustrated setup](https://ivyea.com/deploy.html?lang=en) · [Troubleshooting](docs/TROUBLESHOOTING.md)

The website has an English guide. The recorded interface and detailed repository manuals are in Chinese.

<details>
<summary>Upgrade an existing workspace</summary>

Wait for active tasks to finish and back up the whole installation and configuration. Follow the [upgrade guide](docs/UPGRADE.md). Compatible Windows x64 servers can check for updates from the account menu. If local import is available, download the matching ZIP and signed manifest from the [official update page](https://ivyea.com/updates/ivyeaops/) to update offline.

If GitHub rate limits affect v1.14.4 or v1.14.5, stop the service, back up the original directory and run `更新 IvyeaOps Windows x64.bat` from a separately extracted new package. For earlier versions, check [Windows setup and upgrades](docs/windows-install.md). Keep your original directory intact. [All releases](https://github.com/Hector-xue/IvyeaOps/releases)

</details>

<details>
<summary>Mobile alerts, multiple workspaces and remote queries</summary>

The [Android](apps/android/README.md) and [Windows Workspace](apps/desktop/README.md) apps can sign in to multiple workspaces independently. Each host must be online and reachable. Android supports paired task alerts. Battery settings can delay background checks. [Device guide](docs/decisions/0143-companion.md)

The [Windows warehouse helper](https://github.com/Hector-xue/IvyeaOps/releases/download/v1.14.1/Ivyea-Windows-Local.zip) and [warehouse guide](https://github.com/Hector-xue/IvyeaOps/releases/download/v1.14.1/Ivyea-Warehouse-Guide.pdf) support optional read-only queries across computers. You can authorize accounts directly in the workspace.

</details>

## Data and permissions

Check stored records first. Verify the store, marketplace, date range and original collection time. You can import campaign and promotion details as CSV or XLSX in their respective views. [Warehouse and imports](docs/DATA-GATEWAY.md) · [Configuration](docs/CONFIG.md)

<details>
<summary>Lingxing, SellerSprite, Helium 10, Sorftime and Amazon access</summary>

Website sign-in and browser queries require administrator access and permission from the site. Reused records keep their original timestamps. On-demand queries and scheduled refreshes are separate. Analytics may queue a fetch for missing or stale data.

- **Lingxing ERP** supports OpenAPI application credentials or a separately authorized browser session for reading and exporting reports. Site verification, subscription limits and page changes can interrupt collection. Each source has separate records and sync settings.
- **SellerSprite** supports an API key or an authorized website account for competitor and traffic research, depending on the tool. **Helium 10** has separate OAuth and web membership flows. Available queries depend on the account.
- **Sorftime** uses an API key for market, keyword, category and review research. Check credits first. Agents can call tools such as **SIF** through MCP. Each service still requires its own authorization.
- **Amazon APIs** require seller authorization through a configured agent or the relevant advertising integration. Web membership alone confers no API access. Check provider subscriptions, quotas, model charges and actual tool results before relying on any integration.

[Lingxing setup](docs/lingxing-erp-guide.md)

</details>

### What can change a live store?

- Data collection, suggestions and local tickets leave campaigns unchanged. Before online review, verify the store, marketplace, object and current value. Controlled API writes depend on separate switches, store allowlists, reviews and approvals. Lingxing writes default to off.
- [Ad rules](docs/AD-RULES.md) can qualify for automatic execution with per-store authorization, consecutive reconciliations, rule eligibility and independent reviews. **Some operations can run without a fresh human click.** Saving or submitting on a live website can take effect immediately. Check the platform before retrying an uncertain request.
- Databases, uploads, settings and authorized sessions are primarily held on the host. Remote sign-in passes through that server. Model providers, external agents, MCP servers and APIs may receive prompts, selected documents, business fields, tool inputs and results. Test with redacted samples and grant minimal access.

Administrators approve registrations, assign module access by role and review audit logs. The built-in terminal can access host files. Limit admin privileges. Keep `server/.env`, `data/` and credentials out of Git. Retain the previous version before upgrading. For migration, use a password-protected backup, preserve `data/.master.key` and settings, and copy important media separately. See [operations](docs/OPERATIONS.md) and [security reporting](SECURITY.md).

<details>
<summary>Development, architecture and agent integrations</summary>

![Architecture overview of local components and optional external services](docs/brand/architecture.svg)

React, TypeScript and Vite power the client. FastAPI serves the built client and business APIs. The distribution bundles [IvyeaAgent](https://github.com/Hector-xue/ivyea-agent) v1.17.2. Organize team references in the knowledge base, manage Skills and MCP tools in the marketplace and connect external CLIs as needed. Engines differ in tool, approval and session support. [DeepSeek Harness setup](docs/decisions/0142-dsh-acp.md) explains how to use persistent conversations in a shared DSH directory.

Follow [CONTRIBUTING](CONTRIBUTING.md) to set up an isolated environment and install client and server dependencies before running `bash scripts/dev.sh`. For containers, check the [Dockerfile](Dockerfile) and [Compose](docker-compose.yml) ports, environment file and persistent volume. See [AGENTS.md](AGENTS.md) and [design decisions](docs/decisions/).

</details>

## Community and support

After troubleshooting, [open an issue](https://github.com/Hector-xue/IvyeaOps/issues) with the version, reproduction steps and a diagnostic bundle you have reviewed and redacted. This project is maintained individually with no guaranteed response time. For private deployments, ERP integrations, custom reports and workflows, development support or one-to-one help, message the WeChat official account with “商业合作”, your needs and environment.

**WeChat group “Ivyea 的精神股东们” and official account** · If the group code expires, request a new one through the official account.

<img src="docs/assets/wechat-group-qr.png" width="158" alt="Ivyea WeChat group"> <img src="docs/assets/wechat-official-account-qr.jpg" width="158" alt="Ivyea official account">

[Buy the maintainer a coffee via WeChat Pay](docs/assets/wechat-pay-qr.png)

**License and credits** · [AGPL-3.0](LICENSE) · [Changelog](CHANGELOG.md). If users interact with a modified version over a network, offer them the corresponding source under section 13. The external agent UI adapts [CloudCLI UI](https://github.com/siteboon/claudecodeui) (AGPL-3.0) with local changes. [Hermes Agent](https://github.com/NousResearch/hermes-agent) by NousResearch runs as an optional separate program. Its source is not bundled. Thanks to the FastAPI, React, Vite and xterm.js communities.

**More from Ivyea** · [CLI agent](https://agent.ivyea.com/?lang=en) · [Qianmian](https://qianmian.ivyea.com/en) · [Seller simulation](https://ivyea.com/sandbox/?lang=en) · [Mendao](https://ivyea.com/mendao/?lang=en) · [All products](https://ivyea.com/?lang=en)
