# Azure Customer Inquiry Manager

HTTP API that classifies customer inquiries, stores each ticket in Azure SQL, and alerts on High priority through a Consumption Logic App.

The Function App calls Azure OpenAI with the `openai` Python package and a user-assigned managed identity. If Azure OpenAI is missing or the call fails, a keyword mock classifier runs so you can demo the flow without an OpenAI endpoint.

## Architecture

```mermaid
flowchart LR
  Client["Client POST /api/inquiries"] --> Func["Function App<br/>Python 3.11"]
  Func --> OpenAI["Azure OpenAI<br/>gpt-4o-mini"]
  Func --> Mock["Keyword mock fallback"]
  OpenAI --> Func
  Mock --> Func
  Func --> SQL["Azure SQL Database<br/>dbo.CustomerInquiries"]
  Func --> Logic["Logic App Consumption<br/>HTTP trigger"]
  Logic -->|"priority = High"| Mail["Urgent Office 365 email"]
  Logic -->|"priority = Low or Med"| Skip["No email"]
```

Request flow:

1. A client posts `{"customer_email": "test@test.com", "message": "..."}` to the Function App.
2. The Function classifies **priority** (`High` / `Med` / `Low`) and **category** (`Billing` / `Tech` / `Sales`).
3. The ticket is inserted into Azure SQL with `pyodbc` and a Microsoft Entra access token. No SQL password is stored.
4. The Function POSTs the ticket to the Logic App HTTP webhook.
5. The Logic App sends an urgent email only when priority is `High`. `Low` and `Med` take no mail action.

All resources are created in one resource group.

## Repository layout

| Path | Purpose |
| --- | --- |
| `bicep/main.bicep` | Resource group deployment: SQL, OpenAI, Function App, Logic App, identity, roles |
| `src/function_app.py` | HTTP triggers |
| `src/inquiry_service.py` | Classification, SQL insert, Logic App notify, mock fallback |
| `src/requirements.txt` | Function dependencies |
| `sql/schema.sql` | Table definition and least-privilege `INSERT` grant |
| `scripts/deploy.sh` | End-to-end Azure deploy |
| `scripts/demo_local.py` | Local demo with mock AI and SQLite |

## Identity and access

The Function App uses a user-assigned managed identity. App settings contain endpoints and resource names only.

| Principal | Role / grant | Scope | Why |
| --- | --- | --- | --- |
| Function identity | Cognitive Services OpenAI User | Azure OpenAI account | Inference calls without API keys |
| Function identity | SQL DB Contributor | SQL database | Requested control-plane role on the database |
| Function identity | `INSERT` on `dbo.CustomerInquiries` | SQL database user | Data-plane write. SQL DB Contributor cannot insert rows |
| Function identity | Storage Blob Data Owner / Contributor, Queue Data Contributor, Table Data Contributor | Function storage account | Flex Consumption host and deployment package, shared-key access disabled |
| Function identity | Monitoring Metrics Publisher | Application Insights | Telemetry with local auth disabled |

SQL authentication is Microsoft Entra-only. OpenAI local key auth is disabled (`disableLocalAuth: true`).

`SQL DB Contributor` does not grant query rights. After Bicep deploy, run the SQL bootstrap so the identity can `INSERT` tickets.

## Local demo without Azure

Python 3.11+ is enough for the mock path. Azure OpenAI, SQL, and a Logic App are optional.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r src/requirements.txt -r requirements-dev.txt
python scripts/demo_local.py
pytest
```

The demo classifies sample messages with keyword matching:

- `locked` / `urgent` / `outage` → **High**
- invoice / payment language → **Billing**
- thanks / hours → **Low**
- demo / pricing → **Sales**

Tickets are written to `local_inquiries.db`.

To run the Function locally with Azure Functions Core Tools:

```bash
cp src/local.settings.json.example src/local.settings.json
cd src
func start
```

`FORCE_MOCK_AI=true` keeps classification on the keyword fallback. Leave `AZURE_SQL_SERVER` empty to use SQLite.

Example request:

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
- Azure OpenAI access in the target region. If the subscription has no quota, deploy with `DEPLOY_OPENAI_MODEL=false` and keep the mock classifier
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

### Call the deployed API

```bash
HOST=$(az deployment group show -g rg-inquiry-demo -n main --query properties.outputs.functionAppHostName.value -o tsv)
KEY=$(az functionapp keys list -g rg-inquiry-demo -n "$(az deployment group show -g rg-inquiry-demo -n main --query properties.outputs.functionAppName.value -o tsv)" --query functionKeys.default -o tsv)

curl -sS -X POST "https://${HOST}/api/inquiries?code=${KEY}" \
  -H "Content-Type: application/json" \
  -d '{"customer_email":"test@test.com","message":"My account is locked and I cannot login."}'
```

Expected result: HTTP 201 with `priority`, `category`, `ticket_id`, and `classifier` (`azure-openai` or `mock-keywords`). A High ticket starts a Logic App run that sends the urgent email.

Health check (no key):

```bash
curl -sS "https://${HOST}/api/health"
```

## Configuration

| Setting | Purpose |
| --- | --- |
| `AZURE_OPENAI_ENDPOINT` | Azure OpenAI endpoint. Empty value forces the mock classifier |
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
