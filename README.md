# AI Inventory Tracker

Timer-driven Azure Function that finds low-stock items in Azure SQL, asks Azure OpenAI when each item will stock out, and writes the JSON prediction to Application Insights.

The Function App calls Azure OpenAI with the `openai` Python package and a user-assigned managed identity. If Azure OpenAI is missing or the call fails, a math fallback uses `days = stock / rate`.

The Bicep infrastructure is unchanged from the original Customer Inquiry project: Function App, Azure SQL, Azure OpenAI, managed identity, and supporting resources still deploy together in one resource group.

## Architecture

```mermaid
flowchart LR
  Timer["Timer trigger<br/>every 5 minutes"] --> Func["Function App<br/>Python 3.11"]
  Func --> SQL["Azure SQL Database<br/>dbo.Inventory"]
  SQL -->|"CurrentStock &lt;= ReorderLevel"| Func
  Func --> OpenAI["Azure OpenAI<br/>stockout forecast"]
  Func --> Fallback["Math fallback<br/>stock / rate"]
  OpenAI --> Logs["Application Insights<br/>prediction JSON"]
  Fallback --> Logs
```

Scan flow:

1. The Function runs every 5 minutes.
2. It queries `dbo.Inventory` for rows where `CurrentStock <= ReorderLevel`.
3. For each low-stock item it sends Azure OpenAI this prompt: `Item [Name] has [Stock] units left and sells [Rate] per day. Predict the exact day it will stock out and recommend a reorder quantity. Return ONLY valid JSON: {"item": "...", "days_until_stockout": X, "recommended_reorder": Y}`.
4. If OpenAI fails, the Function computes `days_until_stockout = CurrentStock / DailySalesRate` and a simple reorder quantity.
5. Each prediction JSON is logged to Application Insights.

## Repository layout

| Path | Purpose |
| --- | --- |
| `bicep/main.bicep` | Unchanged infrastructure: SQL, OpenAI, Function App, Logic App, identity, roles |
| `src/function_app.py` | Timer trigger (`0 */5 * * * *`) |
| `src/inventory_service.py` | SQL query, OpenAI forecast, math fallback, Application Insights logging |
| `src/requirements.txt` | Function dependencies |
| `sql/schema.sql` | Drop old tables, create `Inventory`, insert mock rows, grant `SELECT` |
| `scripts/deploy.sh` | End-to-end Azure deploy |
| `scripts/demo_local.py` | Local demo with mock inventory and math fallback |

## Inventory schema

`dbo.Inventory`:

| Column | Type |
| --- | --- |
| `ItemId` | `INT IDENTITY` |
| `ItemName` | `NVARCHAR(200)` |
| `CurrentStock` | `INT` |
| `DailySalesRate` | `FLOAT` |
| `ReorderLevel` | `INT` |

Bootstrap inserts five mock rows, including Wireless Mouse with stock `12` and sales rate `4.0`.

## Identity and access

The Function App uses a user-assigned managed identity. App settings contain endpoints and resource names only.

| Principal | Role / grant | Scope | Why |
| --- | --- | --- | --- |
| Function identity | Cognitive Services OpenAI User | Azure OpenAI account | Inference calls without API keys |
| Function identity | SQL DB Contributor | SQL database | Control-plane role on the database |
| Function identity | `SELECT` on `dbo.Inventory` | SQL database user | Data-plane read. SQL DB Contributor cannot query rows |
| Function identity | Storage Blob Data Owner / Contributor, Queue Data Contributor, Table Data Contributor | Function storage account | Flex Consumption host and deployment package, shared-key access disabled |
| Function identity | Monitoring Metrics Publisher | Application Insights | Telemetry with local auth disabled |

SQL authentication is Microsoft Entra-only. OpenAI local key auth is disabled (`disableLocalAuth: true`).

`SQL DB Contributor` does not grant query rights. After Bicep deploy, run the SQL bootstrap so the identity can `SELECT` inventory rows.

## Local demo without Azure

Python 3.11+ is enough for the math fallback path. Azure OpenAI and SQL are optional.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r src/requirements.txt -r requirements-dev.txt
python scripts/demo_local.py
pytest
```

The demo seeds the five mock items in SQLite, selects rows at or below reorder level, and prints the fallback JSON.

To run the Function locally with Azure Functions Core Tools:

```bash
cp src/local.settings.json.example src/local.settings.json
cd src
func start
```

`FORCE_MOCK_AI=true` keeps forecasting on the math fallback. Leave `AZURE_SQL_SERVER` empty to use SQLite.

## Azure prerequisites

- Azure subscription with permission to create resources and role assignments
- Azure CLI (`az login`)
- Azure Functions Core Tools v4 (optional; zip deploy is used if `func` is missing)
- `sqlcmd` with Microsoft Entra authentication (`-G`)
- Azure OpenAI access in the target region. If the subscription has no quota, deploy with `DEPLOY_OPENAI_MODEL=false` and keep the math fallback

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

The Bicep template still creates the original Logic App and Office 365 connection. The inventory timer does not call that Logic App.

### Watch predictions

After the next timer run, open Application Insights for the Function App and search traces for `Inventory prediction`.

## Configuration

| Setting | Purpose |
| --- | --- |
| `AZURE_OPENAI_ENDPOINT` | Azure OpenAI endpoint. Empty value forces the math fallback |
| `AZURE_OPENAI_DEPLOYMENT` | Model deployment name, default `gpt-4o-mini` |
| `FORCE_MOCK_AI` | `true` skips Azure OpenAI even when an endpoint is set |
| `AZURE_SQL_SERVER` / `AZURE_SQL_DATABASE` | Azure SQL target. Empty locally uses SQLite |
| `AZURE_CLIENT_ID` | User-assigned managed identity client ID |
| `ALLOW_LOCAL_STORE` | Local SQLite fallback when SQL is not configured |

## Cleanup

```bash
az group delete --name rg-inquiry-demo --yes --no-wait
```
