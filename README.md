# Azure Customer Inquiry Manager and AI Inventory Tracker

This Function App keeps the original customer inquiry API and adds a timer-driven inventory scan.

- **Inquiry API:** classifies a customer message, stores the ticket in Azure SQL, and alerts on High priority through a Consumption Logic App.
- **Inventory tracker:** every 5 minutes, finds low-stock items, asks Azure OpenAI when they will stock out, and logs the JSON prediction to Application Insights.

Both features call Azure OpenAI with the `openai` Python package and a user-assigned managed identity. If Azure OpenAI is missing or a call fails, the inquiry path uses keyword matching and the inventory path uses `days = stock / rate`.

The Bicep infrastructure is unchanged: Function App, Azure SQL, Azure OpenAI, managed identity, and supporting resources still deploy together in one resource group.

## Architecture

```mermaid
flowchart LR
  Client["Client POST /api/inquiries"] --> Func["Function App<br/>Python 3.11"]
  Timer["Timer trigger<br/>every 5 minutes"] --> Func
  Func --> OpenAI["Azure OpenAI"]
  Func --> InquiryFallback["Keyword mock fallback"]
  Func --> InventoryFallback["Math fallback<br/>stock / rate"]
  Func --> SQL["Azure SQL Database"]
  SQL --> Tickets["dbo.CustomerInquiries"]
  SQL --> Inventory["dbo.Inventory"]
  Func --> Logic["Logic App Consumption<br/>HTTP trigger"]
  Logic -->|"priority = High"| Mail["Urgent Office 365 email"]
  Logic -->|"priority = Low or Med"| Skip["No email"]
  Func --> Logs["Application Insights<br/>inventory prediction JSON"]
```

### Inquiry flow

1. A client posts `{"customer_email": "test@test.com", "message": "..."}` to `/api/inquiries`.
2. The Function classifies **priority** (`High` / `Med` / `Low`) and **category** (`Billing` / `Tech` / `Sales`).
3. The ticket is inserted into `dbo.CustomerInquiries` with `pyodbc` and a Microsoft Entra access token.
4. The Function POSTs the ticket to the Logic App HTTP webhook.
5. The Logic App sends an urgent email only when priority is `High`. `Low` and `Med` take no mail action.

### Inventory flow

1. `inventory_tracker` runs every 5 minutes.
2. It queries `dbo.Inventory` for rows where `CurrentStock <= ReorderLevel`.
3. For each low-stock item it sends Azure OpenAI this prompt: `Item [Name] has [Stock] units left and sells [Rate] per day. Predict the exact day it will stock out and recommend a reorder quantity. Return ONLY valid JSON: {"item": "...", "days_until_stockout": X, "recommended_reorder": Y}`.
4. If OpenAI fails, the Function computes `days_until_stockout = CurrentStock / DailySalesRate` and a simple reorder quantity.
5. Each prediction JSON is logged to Application Insights.

## Repository layout

| Path | Purpose |
| --- | --- |
| `bicep/main.bicep` | Unchanged infrastructure: SQL, OpenAI, Function App, Logic App, identity, roles |
| `src/function_app.py` | HTTP inquiry triggers plus the 5-minute inventory timer |
| `src/inquiry_service.py` | Inquiry classification, SQL insert, Logic App notify, keyword fallback |
| `src/inventory_service.py` | Low-stock query, OpenAI forecast, math fallback, Application Insights logging |
| `src/requirements.txt` | Function dependencies |
| `sql/schema.sql` | Keep `CustomerInquiries`, add `Inventory`, insert mock rows, grant table access |
| `scripts/deploy.sh` | End-to-end Azure deploy |
| `scripts/demo_local.py` | Local inquiry demo with keyword mock and SQLite |
| `scripts/demo_inventory.py` | Local inventory demo with math fallback and SQLite |

## SQL schema

`dbo.CustomerInquiries` is unchanged from the original inquiry app.

`dbo.Inventory`:

| Column | Type |
| --- | --- |
| `ItemId` | `INT IDENTITY` |
| `ItemName` | `NVARCHAR(200)` |
| `CurrentStock` | `INT` |
| `DailySalesRate` | `FLOAT` |
| `ReorderLevel` | `INT` |

Bootstrap inserts five mock inventory rows, including Wireless Mouse with stock `12` and sales rate `4.0`.

## Identity and access

The Function App uses a user-assigned managed identity. App settings contain endpoints and resource names only.

| Principal | Role / grant | Scope | Why |
| --- | --- | --- | --- |
| Function identity | Cognitive Services OpenAI User | Azure OpenAI account | Inference calls without API keys |
| Function identity | SQL DB Contributor | SQL database | Control-plane role on the database |
| Function identity | `INSERT` on `dbo.CustomerInquiries` | SQL database user | Inquiry tickets |
| Function identity | `SELECT` on `dbo.Inventory` | SQL database user | Low-stock scan |
| Function identity | Storage Blob Data Owner / Contributor, Queue Data Contributor, Table Data Contributor | Function storage account | Flex Consumption host and deployment package, shared-key access disabled |
| Function identity | Monitoring Metrics Publisher | Application Insights | Telemetry with local auth disabled |

SQL authentication is Microsoft Entra-only. OpenAI local key auth is disabled (`disableLocalAuth: true`).

`SQL DB Contributor` does not grant query rights. After Bicep deploy, run the SQL bootstrap so the identity can write tickets and read inventory.

## Local demo without Azure

Python 3.11+ is enough for the mock paths. Azure OpenAI, SQL, and a Logic App are optional.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r src/requirements.txt -r requirements-dev.txt
python scripts/demo_local.py
python scripts/demo_inventory.py
pytest
```

The inquiry demo classifies sample messages with keyword matching. The inventory demo seeds five mock items, selects rows at or below reorder level, and prints the fallback JSON.

To run the Function locally with Azure Functions Core Tools:

```bash
cp src/local.settings.json.example src/local.settings.json
cd src
func start
```

`FORCE_MOCK_AI=true` keeps both features on their local fallbacks. Leave `AZURE_SQL_SERVER` empty to use SQLite.

Example inquiry request:

```bash
curl -sS -X POST "http://localhost:7071/api/inquiries" \
  -H "Content-Type: application/json" \
  -d '{"customer_email":"test@test.com","message":"My account is locked and I cannot login."}'
```

## Azure prerequisites

- Azure subscription with permission to create resources and role assignments
- Azure CLI (`az login`)
- Azure Functions Core Tools v4 (optional; zip deploy is used if `func` is missing)
- `sqlcmd` with Microsoft Entra authentication (`-G`)
- Azure OpenAI access in the target region. If the subscription has no quota, deploy with `DEPLOY_OPENAI_MODEL=false` and keep the local fallbacks
- An Office 365 mailbox to authorize the Logic App email connection

Python 3.11 Function Apps include **ODBC Driver 18 for SQL Server**.

## Deploy

```bash
chmod +x scripts/deploy.sh scripts/bootstrap_sql.sh
./scripts/deploy.sh rg-inquiry-demo eastus alerts@contoso.com
```

Manual equivalent:

```bash
az group create --name rg-inquiry-demo --location eastus

ENTRA_ID=$(az ad signed-in-user show --query id -o tsv)
ENTRA_UPN=$(az ad signed-in-user show --query userPrincipalName -o tsv)

az deployment group create \
  --resource-group rg-inquiry-demo \
  --name main \
  --template-file bicep/main.bicep \
  --parameters \
    entraAdminObjectId="$ENTRA_ID" \
    entraAdminLogin="$ENTRA_UPN" \
    entraAdminPrincipalType=User \
    alertEmail=alerts@contoso.com \
    deployOpenAiModel=true

# If Azure OpenAI quota is unavailable:
#   deployOpenAiModel=false

FUNCTION_APP=$(az deployment group show -g rg-inquiry-demo -n main --query properties.outputs.functionAppName.value -o tsv)
cd src
func azure functionapp publish "$FUNCTION_APP"
cd ..
./scripts/bootstrap_sql.sh rg-inquiry-demo
```

If you deploy as a service principal, set `entraAdminPrincipalType=Application` and assign the SQL server a managed identity with Microsoft Graph directory read rights so `CREATE USER ... FROM EXTERNAL PROVIDER` can resolve the Function identity.

### Authorize Logic App email

Bicep creates the Office 365 connection, but Outlook still requires a one-time interactive consent:

1. Open the resource group in the Azure portal.
2. Open the API connection `office365-inquiry`.
3. Select **Edit API connection**, sign in, and authorize.

Until that consent is granted, High-priority Logic App runs fail on the email action. Ticket intake and SQL storage still succeed.

### Call the inquiry API

```bash
HOST=$(az deployment group show -g rg-inquiry-demo -n main --query properties.outputs.functionAppHostName.value -o tsv)
KEY=$(az functionapp keys list -g rg-inquiry-demo -n "$(az deployment group show -g rg-inquiry-demo -n main --query properties.outputs.functionAppName.value -o tsv)" --query functionKeys.default -o tsv)

curl -sS -X POST "https://${HOST}/api/inquiries?code=${KEY}" \
  -H "Content-Type: application/json" \
  -d '{"customer_email":"test@test.com","message":"My account is locked and I cannot login."}'
```

Health check (no key):

```bash
curl -sS "https://${HOST}/api/health"
```

### Watch inventory predictions

After the next timer run, open Application Insights for the Function App and search traces for `Inventory prediction`.

## Configuration

| Setting | Purpose |
| --- | --- |
| `AZURE_OPENAI_ENDPOINT` | Azure OpenAI endpoint. Empty value forces the local fallbacks |
| `AZURE_OPENAI_DEPLOYMENT` | Model deployment name, default `gpt-4o-mini` |
| `FORCE_MOCK_AI` | `true` skips Azure OpenAI even when an endpoint is set |
| `AZURE_SQL_SERVER` / `AZURE_SQL_DATABASE` | Azure SQL target. Empty locally uses SQLite |
| `AZURE_CLIENT_ID` | User-assigned managed identity client ID |
| `LOGIC_APP_TRIGGER_URL` | Logic App HTTP callback URL, injected by Bicep |
| `ALLOW_LOCAL_STORE` | Local SQLite fallback when SQL is not configured |

## Cleanup

```bash
az group delete --name rg-inquiry-demo --yes --no-wait
```
