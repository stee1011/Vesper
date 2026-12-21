# Vesper

Vesper is a full-stack AI chat workstation built with React, TypeScript, FastAPI, SQLite, and NVIDIA hosted inference.

## Product tour screenshots

These screenshots show Vesper workflows captured from the local application; no credentials are shown.

<table>
  <tr>
    <td><strong>Landing page</strong><br><img src="./docs/screenshots/01-landing.png" width="480" alt="Vesper landing page with its 3D hero" /></td>
    <td><strong>Product capabilities</strong><br><img src="./docs/screenshots/02-capabilities.png" width="480" alt="Vesper capabilities section" /></td>
  </tr>
  <tr>
    <td><strong>Account creation</strong><br><img src="./docs/screenshots/03-create-account.png" width="480" alt="Create a Vesper account dialog" /></td>
    <td><strong>Chat workspace</strong><br><img src="./docs/screenshots/04-workspace.png" width="480" alt="Vesper signed-in chat workspace" /></td>
  </tr>
  <tr>
    <td><strong>Model picker</strong><br><img src="./docs/screenshots/05-model-picker.png" width="480" alt="Model selection menu in the chat composer" /></td>
    <td><strong>Attachments</strong><br><img src="./docs/screenshots/06-attachments.png" width="480" alt="Supported attachment types in the composer" /></td>
  </tr>
  <tr>
    <td><strong>Dark appearance</strong><br><img src="./docs/screenshots/07-dark-theme.png" width="480" alt="Vesper workspace using the dark theme" /></td>
    <td><strong>Browser and saved-login controls</strong><br><img src="./docs/screenshots/08-browser-controls.png" width="480" alt="Browser mode and per-message saved-login consent controls" /></td>
  </tr>
  <tr>
    <td><strong>Approved local origins</strong><br><img src="./docs/screenshots/09-browser-settings.png" width="480" alt="Settings showing an approved localhost origin" /></td>
    <td><strong>Saved site credentials</strong><br><img src="./docs/screenshots/10-saved-credentials.png" width="480" alt="Saved site credential form with empty fields" /></td>
  </tr>
</table>

### AI-assisted data modeling

Vesper can explain analytics concepts and render diagrams inline in chat, as in this star-schema example.

<p align="center">
  <img src="./docs/screenshots/11-ai-star-schema.png" width="760" alt="Vesper explains a sales star schema and displays a diagram connecting date, product, and store dimensions to a sales fact table" />
</p>

## System architecture

Vesper has a browser client, a FastAPI orchestration service, hosted model providers, isolated worker environments, and a standalone Drizby BI service. The diagrams show the Compose deployment, Drizby OAuth/MCP connection, and the path of a typical chat request. The model never connects directly to Docker or a worker; FastAPI validates and dispatches each requested tool.

### Services, networks, and storage

```mermaid
flowchart TB
  User["User"]

  subgraph Client["User browser"]
    SPA["React + TypeScript SPA<br/>chat, settings, developer tools, uploads"]
  end

  subgraph Compose["Docker Compose application"]
    Nginx["Frontend container<br/>Nginx serves the SPA and proxies API traffic"]
    API["FastAPI backend<br/>authentication, conversations, model and tool orchestration"]
    DB[("SQLite database<br/>users, settings, conversations, messages,<br/>execution history, browser actions, asset metadata")]
    Docs[("Persistent document files<br/>backend/data/documents")]
    ToolRouter["Allow-listed tool dispatcher"]
    BrowserManager["BrowserManager"]
    DocumentRuntime["Document runtime"]
    GISRuntime["GIS runtime"]
    KernelManager["PythonKernelManager"]

    subgraph AppNetwork["vesper Compose network"]
      BrowserWorker["Browser worker<br/>Playwright with separate conversation contexts"]
    end

    subgraph DocumentNetwork["document-internal network"]
      DocumentWorker["Document worker<br/>generation and LibreOffice conversion"]
    end

    subgraph GISNetwork["gis-internal network"]
      GISWorker["QGIS worker<br/>geospatial inspection and map rendering"]
    end

    subgraph DrizbyNetwork["drizby Compose network"]
      Drizby["Standalone Drizby BI<br/>OAuth provider + read-only MCP and scoped dashboard API"]
    end
    DrizbyData[("Drizby persistent data volume<br/>separate from Vesper SQLite")]
  end

  subgraph Host["Single Docker Engine (Linux or WSL Ubuntu)"]
    Socket["Docker Engine API socket"]
    ImageBuilder["kernel-image build service<br/>build-only; not a runtime service"]
    subgraph KernelNet["Private bridge per conversation"]
      Kernel["Isolated kernel container<br/>persistent Python ipykernel + R IRkernel<br/>Linux terminal"]
    end
    Uploads[("Per-conversation Docker volume<br/>read-only /uploads in the kernel")]
  end

  Provider["Configured hosted model API<br/>NVIDIA, Gemini, or registered OpenAI-compatible provider"]
  Websites["Public websites<br/>or exact user-approved localhost origins"]
  User --> SPA
  Nginx -->|"built HTML, CSS, JS"| SPA
  SPA -->|"REST API, chat POST/SSE,<br/>authenticated Python WebSocket"| Nginx
  Nginx -->|"API proxy and WebSocket upgrade"| API
  API -->|"SSE chat response and<br/>Python workspace events"| Nginx

  API -->|"SQL reads and writes"| DB
  API -->|"document asset reads and writes"| Docs
  API <-->|"streamed HTTPS request and response"| Provider
  API --> ToolRouter
  ToolRouter --> BrowserManager
  ToolRouter --> DocumentRuntime
  ToolRouter --> GISRuntime
  ToolRouter --> KernelManager

  BrowserManager -->|"HTTP + worker token"| BrowserWorker
  BrowserWorker <-->|"browser navigation and page results"| Websites
  BrowserWorker -->|"download payload returned to backend"| BrowserManager
  BrowserManager -->|"validated download saved as /uploads"| KernelManager

  DocumentRuntime -->|"authenticated HTTP on document-internal"| DocumentWorker
  DocumentWorker -->|"generated or converted file"| DocumentRuntime
  GISRuntime -->|"authenticated HTTP on gis-internal"| GISWorker
  GISWorker -->|"metadata or rendered map"| GISRuntime
  DocumentRuntime --> Docs
  GISRuntime --> Docs
  API <-->|"OAuth tokens and MCP tools/list + tools/call<br/>(mcp:read)"| Drizby
  API -->|"Confirmed dashboard save<br/>(dashboards:write)"| Drizby
  API -->|"validated PKCE authorization URL<br/>and HttpOnly state cookie"| Nginx
  Nginx -->|"redirect browser to Drizby for sign-in and consent"| SPA
  Drizby -->|"authorization code and state<br/>redirect to Vesper callback"| Nginx
  Drizby -->|"persists its own database and app state"| DrizbyData

  KernelManager -->|"Docker API via mounted socket"| Socket
  ImageBuilder -.->|"produces kernel image"| Socket
  Socket -->|"starts one isolated container per conversation"| Kernel
  KernelManager <-->|"Jupyter messages over private bridge"| Kernel
  KernelManager -->|"mounts volume read-only"| Uploads
  Kernel -->|"reads CSV/Excel uploads and browser downloads"| Uploads
  SPA -->|"Python panel CSV/Excel upload"| Nginx
  KernelManager -.->|"temporary upload helper writes into volume"| Uploads
```

### Chat request and tool-execution flow

```mermaid
flowchart TD
  Start["User sends a message<br/>optionally with images or document IDs"]
  Client["React sends the conversation request<br/>with the signed-in user's JWT"]
  Validate["FastAPI verifies the user, conversation access,<br/>model access, and attachment ownership"]
  Persist["Save the user message and assistant-response record<br/>in SQLite"]
  Context["Build model context from conversation history,<br/>settings, supported images, documents, and enabled skills"]
  Model["Call the selected hosted model<br/>using its server-side provider key"]
  Decision{"Model response"}
  Text["Stream text, reasoning when supported,<br/>and activity updates to the chat using SSE"]
  Final["Save the completed assistant response<br/>and send the done event"]
  ValidateTool["Validate tool name, JSON arguments,<br/>size limits, and user permissions"]
  Dispatch{"Requested tool"}
  PythonR["Python or R execution"]
  Browser["Browser action"]
  Documents["Document generation or conversion"]
  GIS["Geospatial inspection or rendering"]
  Drizby["Drizby read-only MCP analytics"]
  DashboardDraft["Create pending dashboard draft"]
  ConfirmCard["Stream review card with chart list"]
  UserConfirm["User explicitly confirms Save"]
  AutoSave{"User opted into<br/>account-level auto-save?"}
  SaveDashboard["Check write scope and save dashboard"]
  Skill["Load a developer-managed shared skill"]
  Kernel["Reuse or create this conversation's<br/>isolated kernel container"]
  Jupyter["Execute in Python ipykernel<br/>or R IRkernel via Jupyter protocol"]
  Capture["Capture stdout, stderr, rich outputs,<br/>errors, and tracebacks"]
  SaveExecution["Persist code and outputs<br/>in execution history"]
  BrowserWorker["Run the action in the isolated<br/>Playwright browser worker"]
  BrowserResult["Record the action; return page text,<br/>screenshots, PDFs, or download metadata"]
  DocWorker["Run generation or conversion<br/>in the isolated document worker"]
  GISWorker["Inspect or render with QGIS<br/>in the isolated GIS worker"]
  StoreAsset["Save output files and metadata<br/>as conversation document assets"]
  ReadSkill["Read skill instructions from SQLite"]
  ToolResult["Append the tool result to model context"]
  WS["Independently stream kernel status and outputs<br/>over the authenticated workspace WebSocket"]
  Manage["Workspace WebSocket also carries owner-only<br/>terminal, interrupt, restart, cleanup, and network controls"]

  Start --> Client --> Validate --> Persist --> Context --> Model --> Decision
  Decision -->|"No tool call"| Text --> Final
  Decision -->|"Function/tool call"| ValidateTool --> Dispatch
  Dispatch -->|"execute_python or execute_r"| PythonR --> Kernel --> Jupyter --> Capture
  Capture --> SaveExecution --> ToolResult
  Capture -.-> WS
  Dispatch -->|"browser_action"| Browser --> BrowserWorker --> BrowserResult --> ToolResult
  BrowserResult -->|"downloaded file, if requested"| Kernel
  Dispatch -->|"generate_document or convert_document"| Documents --> DocWorker --> StoreAsset --> ToolResult
  Dispatch -->|"qgis_geospatial"| GIS --> GISWorker --> StoreAsset
  Dispatch -->|"namespaced MCP tools"| Drizby --> ToolResult
  Dispatch -->|"drizby_create_dashboard"| DashboardDraft --> AutoSave
  AutoSave -->|"No"| ConfirmCard -->|"explicit click"| UserConfirm --> SaveDashboard
  AutoSave -->|"Yes"| SaveDashboard
  SaveDashboard --> Drizby
  DashboardDraft --> ToolResult
  StoreAsset --> ToolResult
  Dispatch -->|"read_skill"| Skill --> ReadSkill --> ToolResult
  ToolResult -->|"model inspects results and may call another tool"| Model
  WS -.-> Manage
  Manage -.-> Kernel
```

### Drizby authorization and analytics flow

```mermaid
sequenceDiagram
  actor User
  participant Browser as User browser
  participant Frontend as Vesper SPA and Nginx
  participant API as FastAPI backend
  participant DB as Vesper SQLite
  participant Drizby as Standalone Drizby BI

  User->>Browser: Choose Connect Drizby in Vesper Settings
  Browser->>Frontend: POST /api/drizby/connect with Vesper JWT
  Frontend->>API: Proxy the authenticated request
  API->>Drizby: Discover OAuth endpoints and register client
  Drizby-->>API: OAuth metadata and client ID
  API-->>Frontend: PKCE authorization URL and HttpOnly state cookie
  Frontend-->>Browser: Redirect to Drizby
  Browser->>Drizby: Sign in and approve mcp:read + dashboards:write
  Drizby-->>Browser: Redirect with authorization code and state
  Browser->>Frontend: Callback with code, state, and cookie
  Frontend->>API: Proxy /api/drizby/oauth/callback
  API->>Drizby: Exchange code and PKCE verifier
  Drizby-->>API: Access and refresh tokens
  API->>DB: Store encrypted tokens for this Vesper user

  Note over API,Drizby: Drizby MCP calls remain read-only. Dashboard writes use a separate scope and never happen during model tool execution.
  API->>Drizby: tools/list and tools/call using mcp:read
  Drizby-->>API: Return analytics results
  API-->>Browser: Stream the assistant response
  alt Account auto-save is enabled
    API->>API: Check account preference and dashboards:write scope
    API->>Drizby: POST dashboard API with scoped access token
    Drizby-->>API: Saved dashboard ID
    API->>DB: Mark dashboard record as saved
    API-->>Browser: Stream saved status
  else Manual confirmation
    API->>DB: Store validated dashboard draft as pending
    API-->>Browser: Stream review card and chart list
    User->>Browser: Review and click Save to Drizby
    Browser->>API: POST /api/drizby/dashboard-drafts/{id}/confirm
    API->>API: Check ownership, expiry, pending state, and dashboards:write
    API->>Drizby: POST dashboard API with scoped access token
    Drizby-->>API: Saved dashboard ID
    API-->>Browser: Mark the draft as saved
  end
```

#### Boundaries and persistence

- **Authentication and authorization:** the browser sends a JWT to FastAPI. The backend checks conversation ownership/access before reading or changing conversation data. The workspace WebSocket authenticates the same way; only the owner can manage a shared kernel session.
- **Model calls:** provider keys stay on the backend (registered keys are encrypted at rest). The provider returns streamed content and structured function calls; FastAPI validates those calls and runs only its known tools.
- **Python and R:** each conversation gets one container with two persistent, separate kernels and a shared working directory. Kernel containers have a read-only root filesystem, no Linux capabilities, resource limits, and no internet by default. The backend reaches Jupyter only over that conversation's private Docker bridge. The conversation owner can enable kernel/terminal egress from the Terminal tab.
- **Browser:** the worker is separate from the user's desktop browser. It can reach public websites; private/local destinations are blocked unless the exact localhost origin was approved in Settings. Saved credentials are user-scoped, encrypted, and only made available for an explicitly authorized login.
- **Document and GIS workers:** these workers are reachable from the backend on separate internal Docker networks and do not publish host ports. Their outputs are saved as conversation assets; their temporary processing stays inside each worker.
- **Drizby BI:** the standalone Drizby app uses its own database, login, and persistent volume. Vesper reaches it over the dedicated Compose network and uses per-user OAuth with `mcp:read` and `dashboards:write`; access and refresh tokens are encrypted at rest and never sent to the model. Drizby's MCP tools remain read-only. Dashboard writes are protected by the separate scope; each Vesper user may choose manual confirmation or account-level auto-save in Settings. Auto-save applies only to that user's explicitly requested dashboards. The backend validates OAuth endpoints against the configured Drizby public origin before returning an authorization URL to the browser.
- **Files and records:** SQLite is persisted under `backend/data/vesper.db`; document bytes are stored under `backend/data/documents`. Python uploads and explicitly requested browser downloads share a per-conversation Docker volume mounted read-only at `/uploads`. The kernel's `/workspace` and `/tmp` are bounded temporary filesystems, not the host project directory.
- **Lifecycle:** the backend periodically cleans up idle browser and kernel sessions. Deleting a conversation also removes its associated stored assets and kernel resources.

## Requirements

- Python 3.10 or newer
- Node.js 20.19 or newer (or 22.12 or newer) and npm
- An NVIDIA API key for model inference
- Docker Engine or Docker Desktop, running and accessible to the backend

## Run the full application with Docker Compose

Docker Compose is the recommended way to run Vesper. It builds the FastAPI backend, production React/Nginx frontend, isolated Python/R kernel image, Playwright browser worker, LibreOffice document worker, and headless QGIS map worker. It also starts the separate Drizby BI application. The default Compose file uses Drizby's published image; use `compose.local.yaml` to build the local sibling `../drizby` checkout with the dashboard-write scope changes.

### Install Docker for your platform

- **Linux:** Install Docker Engine and the Compose plugin for your distribution using the [Docker Engine guide](https://docs.docker.com/engine/install/) and [Compose plugin guide](https://docs.docker.com/compose/install/linux/). Confirm `docker compose version` works.
- **Windows:** Install and start [Docker Desktop](https://docs.docker.com/desktop/setup/install/windows-install/) with its WSL 2 engine enabled. Compose commands below work in PowerShell.
- **WSL 2:** Either use Docker Desktop's [WSL integration](https://docs.docker.com/desktop/features/wsl/) and enable your Ubuntu distribution in Docker Desktop settings, or install Docker Engine inside WSL. With a native WSL engine, run Docker commands in that same distribution and enable/start the service with `sudo systemctl enable --now docker`. Do not mix a Windows-hosted backend with a Docker socket that exists only inside WSL.

### Configure and start

Create `backend/.env` from the example without overwriting an existing file, then set `NVIDIA_API_KEY` or `NEMOTRON_API_KEY`, a strong `JWT_SECRET`, `DEVELOPER_EMAIL`, and a unique random `BROWSER_WORKER_TOKEN` (for example, generate one with `python -c "import secrets; print(secrets.token_urlsafe(48))"`). Also create the root `.env` from `.env.example` and set different random values for `DRIZBY_OAUTH_JWT_SECRET` and `DRIZBY_ENCRYPTION_SECRET` (each can be generated with `python -c "import secrets; print(secrets.token_hex(32))"`). These Drizby secrets must remain stable across restarts; changing them can invalidate sessions or make saved connection credentials unreadable. Set persistent `MODEL_KEY_ENCRYPTION_KEY` and `BROWSER_CREDENTIAL_ENCRYPTION_KEY` values before saving provider keys or browser credentials; changing either key later makes values encrypted with it unreadable. A Fernet key can be generated with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. Keep both `.env` files private.

Linux or WSL 2 (Bash, from the repository root):

```bash
test -e backend/.env || cp backend/.env.example backend/.env
test -e .env || cp .env.example .env
${EDITOR:-nano} backend/.env
${EDITOR:-nano} .env
docker compose up --build -d
curl -fsS http://localhost:5173/api/health
```

For the local dashboard-write implementation, ensure the modified Drizby source checkout is next to the Vesper folder at `../drizby`, then use both Compose files:

```bash
docker compose -f compose.yaml -f compose.local.yaml up --build -d
curl -fsS http://localhost:5173/api/health
```

This override changes only the Drizby image build. It retains the existing `drizby-data` named volume; do not remove that volume when rebuilding.

Windows (PowerShell, from the repository root):

```powershell
if (-not (Test-Path backend\.env)) { Copy-Item backend\.env.example backend\.env }
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
notepad backend\.env
notepad .env
docker compose up --build -d
(Invoke-WebRequest http://localhost:5173/api/health -UseBasicParsing).StatusCode
```

To build the local dashboard-write version in PowerShell, use:

```powershell
docker compose -f compose.yaml -f compose.local.yaml up --build -d
(Invoke-WebRequest http://localhost:5173/api/health -UseBasicParsing).StatusCode
```

Open `http://localhost:5173`. Nginx serves the built React app and proxies API requests, streaming responses, and WebSockets to FastAPI. The SQLite database is persisted at `backend/data/vesper.db`; Python uploads remain in per-conversation Docker volumes. Drizby BI is available at `http://localhost:3461`; its first-run setup creates a separate Drizby administrator account.

The **Drizby** composer button opens Vesper's lightweight, conversation-scoped analytics dashboard. The adjacent **Drizby BI** button opens the full [upstream Drizby BI app](https://github.com/cliftonc/drizby) in a new tab. Drizby BI has its own login, settings, database connections, and persistent `drizby-data` volume; it does not automatically access Vesper's internal database or share Vesper credentials. Add data sources and configure any optional AI provider inside Drizby. The app is published only on the host loopback interface by default. Docker volumes are local to each Docker Engine, so a fresh Drizby service on a different engine starts with a separate empty volume unless data is migrated explicitly.

To let Vesper's assistant use Drizby, complete Drizby's first-run admin setup, add at least one data connection, and enable MCP in **Drizby → Settings → Server Features**. Then sign in to Vesper and choose **Settings → Drizby BI connection → Connect Drizby**. With the local Drizby build, OAuth authorization-code flow with PKCE requests `mcp:read` and `dashboards:write`; the connection is scoped to the current Vesper user. The assistant discovers Drizby's read-only analytics tools when a connected user sends a message and can inspect results or retry through additional tool calls. The backend never receives the Drizby password.

Use the same browser hostname from the start of authorization through the callback. The local default is `http://localhost:5173`; switching between `localhost` and `127.0.0.1` during the flow can prevent the browser from sending the host-scoped OAuth state cookie. For non-default Vesper hosts or ports, set `DRIZBY_OAUTH_REDIRECT_URI` to the exact public callback URL (`/api/drizby/oauth/callback`) and `DRIZBY_VESPER_URL` to the Vesper origin. For a remote HTTPS deployment, also set `DRIZBY_APP_URL` and `VITE_DRIZBY_URL` to the public Drizby address before building; do not expose the unauthenticated first-run setup to the public internet.

To ask Vesper to create a dashboard based on Drizby's configured dataset, try: “Use Drizby BI to inspect the configured dataset and its schema. Validate each chart query, then create a clear executive dashboard with useful trends and breakdowns supported by actual fields. Do not invent missing fields or modify source data.” By default, Vesper shows a draft for review and requires **Save to Drizby**. To save dashboards automatically for your account, enable **Automatically save Drizby dashboards** in Settings. This does not bypass Drizby's `dashboards:write` authorization. The **Enable dashboard writes** action starts OAuth again if the existing connection has only read access.

With Docker Engine installed directly in WSL, the WSL distribution must remain running for its Docker daemon and containers to stay available. Run all Compose services, including Vesper and Drizby, through that same Ubuntu Docker Engine; Docker networks and volumes are not shared with Docker Desktop. Closing the distro or running `wsl --shutdown` stops the local app. Docker Desktop with WSL integration is recommended if you want the engine to be managed independently of an interactive WSL session.

### Connect AdventureWorks to Drizby BI and build a dashboard

The **Drizby BI** button opens a separate BI application. Database connections, schema files, cubes, and dashboards for this walkthrough are created in Drizby BI; they are not added to Vesper's SQLite database or the conversation-scoped **Drizby** Python workspace. Complete Drizby's first-run administrator setup before continuing.

#### 1. Make PostgreSQL reachable from Drizby

The database must be reachable from the Drizby container. If PostgreSQL runs in another container, `localhost` is not the right host: it refers to the current container. The standard connection URL is:

```text
postgresql://<username>:<URL-encoded-password>@<host>:5432/Adventureworks
```

For example, if the PostgreSQL container is attached to Drizby's Docker network with the alias `postgres`:

```text
postgresql://analytics_reader:<URL-encoded-password>@postgres:5432/Adventureworks
```

In the default Vesper Compose setup, Drizby is on a dedicated network. Find its actual name with `docker network ls`, then attach the database container and assign the `postgres` alias:

```bash
docker network connect --alias postgres <drizby-network-name> <postgres-container-name>
```

This manual network connection lasts only until the database container is recreated. For a durable setup, configure the database's Compose service to join Drizby's network. Do not publish PostgreSQL's port just to connect containers on the same Docker network. If PostgreSQL runs on the host instead, `host.docker.internal` may work; on native Linux or WSL Docker Engine, host-gateway configuration may be needed. Use a host that resolves and is reachable from inside Drizby.

URL-encode special characters in the username or password (`@` becomes `%40`, `:` becomes `%3A`). Prefer a dedicated read-only database account with `USAGE` on the required schemas and `SELECT` on the required tables/views. Do not use a database superuser for routine dashboard queries. Keep passwords out of source control and use a stable `DRIZBY_ENCRYPTION_SECRET` in the Vesper root `.env` so Drizby can encrypt stored connection credentials across restarts.

#### 2. Add and test the connection

1. Open **Drizby BI** at `http://localhost:3461` and sign in as its administrator.
2. Open **Connections** or the connection setup action in **Schema Editor**, then choose **Add Connection**.
3. Select **PostgreSQL** and the **PostgreSQL (postgres.js)** provider.
4. Name the connection (for example, `Adventureworks`) and enter the connection URL from step 1.
5. Select **Test Connection**. Save only after the test succeeds.

A successful connection test confirms that Drizby can reach the database; it does not pull a schema or create dashboard measures. Keep track of which connection is selected in later steps.

#### 3. Pull and compile the schema

1. Open **Schema Editor** and select the `Adventureworks` connection.
2. Choose **Pull from DB** or **Pull Schema from Database**.
3. Select the required tables from schemas such as `sales`, `production`, `person`, `humanresources`, and `purchasing`, then choose **Save Schema**.
4. Select the newly saved schema file and choose **Compile**.

Schema files are stored by Drizby against the selected connection; they are not automatically written to a local `.ts` file. Use the exact saved filename and exported table names shown in the editor. If a previous pull is missing schemas or has type errors, pull again with a Drizby build that supports the database's non-public PostgreSQL schemas and custom types; older saved files are not retroactively updated.

Only import the tables needed for the analysis. Avoid exposing password, payment-card, or other sensitive columns through analytics cubes. Schema imports describe the database structure; they do not copy source data.

#### 4. Create and compile the sales cube

A schema is the physical table/column model. A **cube** is the semantic model that makes fields available to Drizby's analysis builder and dashboards. Create a cube definition for the same connection. In this example, replace `./schema-3` with the basename of the schema file you saved, and use the exact exported table variables from that file:

```ts
import { defineCube } from 'drizzle-cube/server'
import type { QueryContext, BaseQueryDefinition, Cube } from 'drizzle-cube/server'
import { salesorderheaderInSales, salesorderdetailInSales } from './schema-3'

export const adventureWorksSalesCube = defineCube('AdventureWorksSales', {
  title: 'AdventureWorks Sales',
  description: 'Order revenue, volume, timing, and sales channel metrics.',

  sql: (_ctx: QueryContext): BaseQueryDefinition => ({
    from: salesorderheaderInSales,
  }),

  joins: {
    AdventureWorksOrderLines: {
      targetCube: 'AdventureWorksOrderLines',
      relationship: 'hasMany',
      on: [
        {
          source: salesorderheaderInSales.salesorderid,
          target: salesorderdetailInSales.salesorderid,
        },
      ],
    },
  },

  dimensions: {
    salesOrderId: {
      name: 'salesOrderId',
      title: 'Sales Order ID',
      type: 'number',
      sql: salesorderheaderInSales.salesorderid,
      primaryKey: true,
    },
    orderDate: {
      name: 'orderDate',
      title: 'Order Date',
      type: 'time',
      sql: salesorderheaderInSales.orderdate,
    },
    status: {
      name: 'status',
      title: 'Order Status',
      type: 'number',
      sql: salesorderheaderInSales.status,
    },
    onlineOrder: {
      name: 'onlineOrder',
      title: 'Online Order',
      type: 'boolean',
      sql: salesorderheaderInSales.onlineorderflag,
    },
    customerId: {
      name: 'customerId',
      title: 'Customer ID',
      type: 'number',
      sql: salesorderheaderInSales.customerid,
    },
    territoryId: {
      name: 'territoryId',
      title: 'Territory ID',
      type: 'number',
      sql: salesorderheaderInSales.territoryid,
    },
  },

  measures: {
    orderCount: {
      name: 'orderCount',
      title: 'Orders',
      type: 'countDistinct',
      sql: salesorderheaderInSales.salesorderid,
    },
    subtotalRevenue: {
      name: 'subtotalRevenue',
      title: 'Revenue (before tax and freight)',
      type: 'sum',
      sql: salesorderheaderInSales.subtotal,
    },
    averageOrderValue: {
      name: 'averageOrderValue',
      title: 'Average Order Subtotal',
      type: 'avg',
      sql: salesorderheaderInSales.subtotal,
    },
    taxTotal: {
      name: 'taxTotal',
      title: 'Tax',
      type: 'sum',
      sql: salesorderheaderInSales.taxamt,
    },
    freightTotal: {
      name: 'freightTotal',
      title: 'Freight',
      type: 'sum',
      sql: salesorderheaderInSales.freight,
    },
    totalDue: {
      name: 'totalDue',
      title: 'Total Due',
      type: 'sum',
      sql: salesorderheaderInSales.totaldue,
    },
  },
}) as Cube
```

Save this cube and choose **Compile**. Fix any errors before using it. Common causes are importing the wrong schema filename, not selecting the referenced table during the schema pull, or using a property name that differs from the generated schema.

#### 5. Add the related order-lines cube

Create a second cube definition on the same connection. Its name must match the `targetCube` in the sales cube's `joins` section:

```ts
import { defineCube } from 'drizzle-cube/server'
import type { QueryContext, BaseQueryDefinition, Cube } from 'drizzle-cube/server'
import { salesorderdetailInSales } from './schema-3'

export const adventureWorksOrderLinesCube = defineCube('AdventureWorksOrderLines', {
  title: 'AdventureWorks Order Lines',
  description: 'Products, quantities, and revenue for each sales order line.',

  sql: (_ctx: QueryContext): BaseQueryDefinition => ({
    from: salesorderdetailInSales,
  }),

  dimensions: {
    salesOrderDetailId: {
      name: 'salesOrderDetailId',
      title: 'Sales Order Detail ID',
      type: 'number',
      sql: salesorderdetailInSales.salesorderdetailid,
      primaryKey: true,
    },
    salesOrderId: {
      name: 'salesOrderId',
      title: 'Sales Order ID',
      type: 'number',
      sql: salesorderdetailInSales.salesorderid,
    },
    productId: {
      name: 'productId',
      title: 'Product ID',
      type: 'number',
      sql: salesorderdetailInSales.productid,
    },
  },

  measures: {
    lineCount: {
      name: 'lineCount',
      title: 'Order Lines',
      type: 'countDistinct',
      sql: salesorderdetailInSales.salesorderdetailid,
    },
    unitsSold: {
      name: 'unitsSold',
      title: 'Units Sold',
      type: 'sum',
      sql: salesorderdetailInSales.orderqty,
    },
    lineRevenue: {
      name: 'lineRevenue',
      title: 'Line Revenue',
      type: 'sum',
      sql: salesorderdetailInSales.linetotal,
    },
  },
}) as Cube
```

Save and **Compile** the second cube too. The relationship lets analyses combine order-level and line-level fields. Be careful with aggregation grain: an order header appears once per order but can join to many detail rows. Do not sum header `subtotal` after joining to order lines, or order revenue will be double-counted. Use `lineRevenue` for line-level revenue and `subtotalRevenue` for order-header revenue.

#### 6. Build and save a dashboard

1. Open **Analysis Builder** or create a dashboard in Drizby BI.
2. Select `AdventureWorksSales` for order-level measures such as **Orders**, **Revenue (before tax and freight)**, and **Average Order Subtotal**.
3. Use **Order Date** for a time series and **Online Order**, **Territory ID**, or **Customer ID** for supported filters or groupings.
4. Use `AdventureWorksOrderLines` for **Units Sold** and **Line Revenue**. Add product names or categories only after pulling the relevant tables and defining valid cube relationships.
5. Save the analysis and add it to a dashboard.

Compare totals with the source database after adding joins. The example exposes customer, territory, and product IDs; readable labels require pulling those dimension tables and modeling their relationships.

#### Troubleshooting

| Symptom | Check |
|---|---|
| Connection test fails | Confirm the hostname resolves from Drizby, the port is reachable, and the connection URL uses the correct database and URL-encoded credentials. |
| Connection succeeds but schema pull finds no tables | Check schema `USAGE` and table `SELECT` permissions, selected connection, and whether the Drizby build supports non-public PostgreSQL schemas. |
| Cube import cannot find `./schema-3` | Replace it with the actual saved schema file basename, without `.ts`. |
| Cube compilation reports an unknown column | Use the exact exported table variable and property name from the selected schema file. |
| Revenue increases after adding the order-lines join | Do not sum header-level measures over a one-to-many join; use line-level measures for line analysis. |

The backend container uses the Docker Engine socket to create isolated Python kernel containers and their private, network-disabled bridges. This grants the backend control over the local Docker Engine, so only run this Compose setup on a trusted machine and do not expose the Docker socket or Vesper to untrusted users. Kernel containers remain isolated from the internet; the backend joins each kernel's private bridge only to communicate with that kernel.

The Playwright browser worker runs in its own resource-limited container and keeps a separate browser context for each conversation. It can visit public HTTP(S) pages, click controls, fill fields, take screenshots, generate PDFs, and download a file when explicitly requested. Browser downloads are limited to 128 MB and saved in that conversation's shared Python/R upload volume; the returned `/uploads/...` path is available to both kernels and the terminal, and the chat provides a download button. Python CSV/Excel uploads and browser downloads share a 128 MB total per-conversation storage cap. Downloaded files are untrusted data and are never executed automatically. By default, private/local destinations are blocked. Users can approve exact `http://localhost:<port>` origins in Settings; those approvals do not allow other LAN, intranet, or private-network destinations. The Compose browser worker maps approved loopback origins to the host using `host.docker.internal`. Python and R run in the same isolated kernel container; internet access is disabled by default, and the conversation owner can enable it from the Terminal tab, separately from browser origin approvals. WebSockets are disabled, and screenshots/PDFs have size limits. DNS is resolved again by Chromium after validation, so DNS rebinding remains a possible SSRF risk; this is not a hard network boundary. Keep Vesper on a trusted machine and use an egress proxy/network policy before exposing browser automation to untrusted users. The worker is reachable by the backend on the Compose network and is also bound to `127.0.0.1:8765` for local development; set `BROWSER_WORKER_PORT` (for PowerShell, `$env:BROWSER_WORKER_PORT = "8768"`) if that host port is occupied. This changes only the host mapping, not the backend's internal worker URL. Website automation is not a security scanner and should only be used on sites you are authorized to interact with.

The model can also preview one explicitly requested HTML or image file from the conversation's `/workspace` with `open_workspace_file`. FastAPI reads only that path and transfers at most 8 MB to the browser worker; the workspace is never mounted into the browser container. HTML previews should be self-contained, permit inline resources only, and block network requests; browser actions on a preview remain confined to that temporary file.

Saved website credentials are encrypted at rest with `BROWSER_CREDENTIAL_ENCRYPTION_KEY` (or a strong persistent `JWT_SECRET` when the dedicated key is unset). They are user-scoped, tied to one exact origin, and never included in model prompts or browser results. Add them in **Settings → Browser access**. Public credential origins must use HTTPS; local credentials may use an approved localhost origin over HTTP. For each login, explicitly request the login and enable **Saved login** for that message. The model can select a username/password field, but never receives the credential values. After filling credentials, page text is redacted and screenshots, PDFs, and workspace previews are disabled for that browser session. Do not use saved logins for payments, purchases, or other sensitive actions.

To use it, sign in and click the **Browser** button beside the Python control in the composer before sending a website request. This explicitly routes the request through the isolated browser; public website requests can also be made directly in text. To access a local app, add its exact origin (for example, `http://localhost:5000`) under **Settings → Browser access**, save Settings, then request the page. To preview a kernel output, ask Vesper to open its exact `/workspace/...` HTML or image path in the browser; this transfers only that file. To use a stored login, save it for that origin and enable **Saved login** on a message that explicitly asks Vesper to sign in. To analyze a dataset, ask Vesper to download it; the file appears in the chat and is available at its returned `/uploads/...` path in Python and the terminal. Browser steps and screenshots appear in the chat, and PDF actions provide a download.

To create conversation-scoped analytics, click **Drizby** in the message composer, describe the analysis, and ask Vesper to create it. Drizby uses the existing isolated Python workspace, renders generated charts and report outputs, and saves the work with that conversation. Use **Upload CSV or Excel** in Drizby to add a dataset before analysis.

Choose **Light** or **Dark** under **Settings → Appearance**; the preference is saved with the signed-in user's settings.

Useful commands (Linux, WSL, or PowerShell):

```text
docker compose ps
docker compose logs -f backend
docker compose down
```

`docker compose down` stops the services but preserves the database and kernel upload volumes. To use a different frontend port, set `VESPER_PORT` in the root Compose `.env` file and include that origin in `CORS_ORIGINS`.

Vesper's model settings default to **16,384 maximum tokens** and **medium reasoning effort**. The earlier 4,096-token settings limit rejected attempts to save a 16,384-token budget with HTTP 422, leaving the old smaller budget in place. Since reasoning consumes part of the output budget, short budgets could end with `finish_reason=length`. Live tests of the configured NVIDIA endpoint succeeded with 16,384 tokens and medium effort; the specific historical generic provider failure could not be reproduced. Provider HTTP statuses and request IDs are now logged to help diagnose future failures.

## Professional document generation and conversion

Use the paperclip menu in chat to attach DOCX, XLSX, PPTX, or PDF files, then ask Vesper to convert them. Office files can be exported to PDF; PDF-to-DOCX is best-effort and may lose layout and formatting. Vesper can also generate professionally formatted DOCX, XLSX, PPTX, and PDF files from the conversation, with downloadable artifacts shown in expandable chat cards.

Generated documents support five coordinated themes: ocean, forest, violet, sunset, and slate. Ask for charts as well as narrative: DOCX/PDF reports can include bar, line, and pie figures; XLSX workbooks include a themed Visuals sheet with chart data and graphics; PPTX slides can each include a chart alongside their summary. PDF output is converted from the same styled DOCX layout.

Uploads are limited to 20 MB per file, four files and 40 MB per message, and 100 MB per conversation. Macro-enabled Office files are rejected. Deleting a conversation removes its stored documents. Generated spreadsheet rows are written as values, not formulas.

LibreOffice and the document generators run in a separate non-root container with a read-only filesystem, a bounded temporary filesystem, CPU/memory/process limits, and no outbound network access. The worker is reachable only from the backend on a private internal Docker network; it has no published host port. Document parsing still has inherent risk; keep the service on a trusted machine. For Compose deployments, set a unique `DOCUMENT_WORKER_TOKEN` in the shell or repository-root `.env` if you replace the local-development default.

To rebuild the document path after changing its Dockerfile, worker code, or requirements:

```bash
docker compose up --build -d backend browser-worker document-worker frontend
```

When running FastAPI directly in the same WSL distribution as Docker, start the worker with `docker compose up --build -d document-worker`, then set `DOCUMENT_WORKER_URL` in `backend/.env` to the worker's private container IP on port `8766`. Find that IP with `docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$(docker compose ps -q document-worker)"`. The IP can change when the worker is recreated, so Docker Compose for both backend and worker is recommended.

## Headless QGIS maps

Attach GeoJSON, GeoPackage, zipped Shapefile (`.shp`, `.shx`, and `.dbf` together), coordinate CSV, or GeoTIFF files from the paperclip menu. Ask Vesper to inspect the fields and render a map; the LLM calls the isolated QGIS tools to inspect the dataset, choose a field and style, then return a downloadable PNG map preview in chat. Numeric fields can be mapped as quantile choropleths, categorical fields as categorized maps, and CSV point maps use the longitude/latitude columns you specify.

The QGIS worker uses Debian's headless `python3-qgis` and GDAL provider packages (QGIS 3.40 LTR), with NumPy and Pandas for analysis. It does not install the QGIS desktop application or an X server. It runs non-root, read-only, with bounded temporary storage, CPU/memory/process limits, and no outbound network access. The worker is reachable only from the backend on a private internal Docker network. It does not fetch basemaps or geocode locations; maps use the uploaded dataset only.

GIS uploads share the document limits: 20 MB per file, four files and 40 MB per message, and 100 MB per conversation. Shapefile components must be in one ZIP archive. To use QGIS with a host-run backend, start `gis-worker` through Compose and configure `GIS_WORKER_URL` to the worker container's private IP on port `8767` and `GIS_WORKER_TOKEN` to the same token provided to the worker. As with other workers, using Compose for both backend and GIS worker is recommended.

## Run locally (Windows PowerShell)

Open a PowerShell terminal at the repository root.

### 1. Configure and start the backend

```powershell
cd backend
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
docker build --file Dockerfile.kernel --tag vesper-python-kernel:latest .
Copy-Item .env.example .env
notepad .env
```

In `backend/.env`, set `NVIDIA_API_KEY` and replace `JWT_SECRET` with a long, random value. To use the built-in Google premium models, set `GEMINI_API_KEY` from Google AI Studio; Vesper uses Google's OpenAI-compatible chat-completions endpoint and the same key for Gemini 3.5 Flash-Lite, Gemini 4 Hydrogen, Neon, Carbon, Helium, and the Gemma 4 26B A4B and 31B chat models returned by the configured API. These models accept image input and support Vesper's tool calls. Gemma requests omit Gemini-only reasoning controls. To use GPT-OSS 120B, set `GROQ_API_KEY`; it uses Groq's OpenAI-compatible endpoint and is text-only. Availability and billing depend on each provider account. To use Nemotron 3.5 Super VL, set `NEMOTRON_API_KEY` (or use the shared NVIDIA key). `PREMIUM_ACCESS_CODE` is optional and enables the premium-model unlock code. Keep these values private and do not commit `.env`.

After signing in with the address configured in `DEVELOPER_EMAIL`, open **Developer** in the sidebar to register models system-wide or manage shared skills. Add an OpenAI-compatible chat-completions URL, model ID, API key, access tier, and optional vision support. Registered keys are encrypted in the system database and never returned by its API; set a persistent `MODEL_KEY_ENCRYPTION_KEY` (generate one with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`). When unset, Vesper derives the encryption key from `JWT_SECRET`, so changing that secret will make saved provider keys unreadable. Registering the built-in Nemotron ID there lets you manage its key in the Developer page instead of `NEMOTRON_API_KEY`. In **Shared skills**, add reusable Markdown playbooks up to 40,000 characters and enable them for all models; models receive a concise skill catalog and load relevant instructions on demand. Chat activity labels report actions such as running Python or browsing, not private chain-of-thought; provider-supplied reasoning is shown separately when available.

The Python/R execution feature uses the locally built `vesper-python-kernel:latest` image, which includes IPython, IRkernel, R, nbformat, NumPy, pandas, SciPy, scikit-learn, seaborn, statsmodels, Matplotlib, and Plotly. It runs one isolated kernel container per conversation with persistent Python and R sessions, separate language state, and shared `/workspace` and read-only `/uploads` files. Click images in chat—including browser screenshots, kernel plots, maps, and attachments—to open the zoom/pan viewer. Internet access is disabled by default; the conversation owner can enable it with the switch in the Terminal tab, which attaches a Docker bridge network to that conversation's container and gives both kernels and terminal commands network access until disabled. The container has a read-only root filesystem, dropped Linux capabilities, and memory, CPU, process-count, scratch-space, output-size, and execution-time limits. The workspace panel also provides an owner-only Linux command console in the same container; commands run as the unprivileged kernel user, are limited to 30 seconds and 64 KB of output, and can write only to bounded scratch space. CSV/Excel uploads (up to 128 MB per file, 128 MB total per conversation) and explicitly requested browser downloads are mounted read-only at `/uploads`, where both kernels and the terminal can read them. Persistent `cd` commands change directories only within `/workspace`, `/uploads`, and `/tmp`. The owner can download regular files under `/workspace`, `/uploads`, or `/tmp` through the terminal panel, up to 128 MB per file; paths resolving outside those locations are rejected, and final-component symlinks are not followed. Uploaded files and browser downloads live in a per-conversation Docker volume; scratch files are limited to a 128 MB temporary filesystem. Build the image whenever its Dockerfile or `terminal_runner.py` changes. If Docker is unavailable, code execution returns an explicit error and never falls back to running code in the FastAPI process.

Browser automation uses the Compose `browser-worker` service. When running FastAPI directly on the host for development, start it with `docker compose up --build -d browser-worker` and set `BROWSER_WORKER_URL=http://127.0.0.1:8765` in `backend/.env`; the worker token must match the value shared with the container. Browser sessions are isolated by conversation, limited by `BROWSER_MAX_SESSIONS`, and expire after `BROWSER_SESSION_IDLE_MINUTES`. The browser does not reuse your desktop browser profile or its logins. Localhost access requires the worker to run in Docker with host-gateway support.

Document generation and conversion use the Compose `document-worker` service. In a host-run FastAPI setup, point `DOCUMENT_WORKER_URL` at the worker container IP as described above; uploaded and generated files are persisted under `DOCUMENT_STORAGE_DIR`.

QGIS map inspection and rendering use the Compose `gis-worker` service. Host-run FastAPI must point `GIS_WORKER_URL` at the worker container IP and use the matching `GIS_WORKER_TOKEN`; maps are stored alongside other conversation document assets.

Kernel containers and upload volumes persist across backend restarts without sharing host application files with Python or R. CSV and Excel uploads are limited to 128 MB per file and 128 MB per conversation. The default maximum is 8 concurrent kernel containers, configurable with `PYTHON_MAX_SESSIONS`. Sessions are removed when a conversation is deleted, when explicitly deleted in the Python panel, or after the configured idle timeout.

For a trusted, local Vesper instance, set `SHARE_CONVERSATIONS_ACROSS_USERS=true` in `backend/.env` to make every conversation, message, and Python output visible to all signed-in accounts and allow them to chat. Conversation owners retain control of renaming, deletion, model selection, message editing, uploads, and kernel lifecycle actions. Leave this disabled on public or untrusted deployments. CORS remains restricted; configured localhost origins also permit `127.0.0.1` and `[::1]` on the same port. Jupyter ports remain private.

Start the API in that terminal:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8001
```

The SQLite database is created automatically at the path configured by `DATABASE_URL` (the example uses `backend/data/vesper.db`).

### 2. Start the frontend

Open a second PowerShell terminal at the repository root:

```powershell
cd frontend
npm ci
npm run dev
```

Open `http://localhost:5173` in your browser. Keep both terminals running while using Vesper; the frontend proxies API requests to `http://127.0.0.1:8001`.

### Local development with Docker Engine in WSL

Run the backend in the same WSL distribution as Docker Engine so the Docker SDK can use its Unix socket. Build the kernel image from the WSL-mounted `backend` directory, then start Uvicorn there on port `8001`; the Windows Vite frontend can use `http://localhost:5173` through WSL localhost forwarding. A Windows-hosted backend expects Docker Desktop's Docker endpoint and cannot use the WSL Unix socket directly.

### Run checks

```powershell
cd backend
.\.venv\Scripts\python.exe -m unittest discover -s tests

cd ..\frontend
npm run build
npm run lint
```

## Security

The NVIDIA API key belongs only in `backend/.env`. Never add it to Vite variables or frontend code. Do not commit `backend/.env` or share its contents.

Python code runs only in the isolated kernel containers; the API process never evaluates submitted code. The backend requires a trusted Docker Engine because it creates and manages those containers. Do not expose the Docker daemon to untrusted users.

Office and PDF parsing runs only in the isolated document worker; the FastAPI process never opens uploaded document contents. The document worker has no outbound network access and is not published beyond the local host.

Geospatial parsing and map rendering run in the isolated QGIS worker. Uploaded archives are checked for traversal paths, symlinks, expansion limits, and required Shapefile components before processing. The GIS worker has no outbound network access and accepts only bounded file uploads and declarative map parameters; it never runs LLM-provided Python code.

stee1011
