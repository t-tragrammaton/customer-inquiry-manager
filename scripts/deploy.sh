#!/usr/bin/env bash
set -euo pipefail

# Deploys infrastructure, publishes the Function App, and bootstraps Azure SQL.
# Usage:
#   ./scripts/deploy.sh <resource-group> <location> <alert-email>

RESOURCE_GROUP="${1:-}"
LOCATION="${2:-eastus}"
ALERT_EMAIL="${3:-}"

if [[ -z "${RESOURCE_GROUP}" || -z "${ALERT_EMAIL}" ]]; then
  echo "Usage: $0 <resource-group> <location> <alert-email>"
  exit 1
fi

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEPLOY_OPENAI_MODEL="${DEPLOY_OPENAI_MODEL:-true}"

az group create --name "${RESOURCE_GROUP}" --location "${LOCATION}" --output none

PRINCIPAL_TYPE="User"
if ENTRA_ADMIN_OBJECT_ID="$(az ad signed-in-user show --query id -o tsv 2>/dev/null)"; then
  ENTRA_ADMIN_LOGIN="$(az ad signed-in-user show --query userPrincipalName -o tsv)"
else
  PRINCIPAL_TYPE="Application"
  ENTRA_ADMIN_OBJECT_ID="$(az account show --query user.name -o tsv)"
  ENTRA_ADMIN_LOGIN="${ENTRA_ADMIN_LOGIN:-${ENTRA_ADMIN_OBJECT_ID}}"
fi

echo "Deploying Bicep to ${RESOURCE_GROUP}..."
az deployment group create \
  --resource-group "${RESOURCE_GROUP}" \
  --name main \
  --template-file "${ROOT_DIR}/bicep/main.bicep" \
  --parameters \
    location="${LOCATION}" \
    entraAdminObjectId="${ENTRA_ADMIN_OBJECT_ID}" \
    entraAdminLogin="${ENTRA_ADMIN_LOGIN}" \
    entraAdminPrincipalType="${PRINCIPAL_TYPE}" \
    alertEmail="${ALERT_EMAIL}" \
    deployOpenAiModel="${DEPLOY_OPENAI_MODEL}" \
  --output none

FUNCTION_APP="$(az deployment group show -g "${RESOURCE_GROUP}" -n main --query properties.outputs.functionAppName.value -o tsv)"

echo "Publishing Function App ${FUNCTION_APP}..."
pushd "${ROOT_DIR}/src" >/dev/null
if command -v func >/dev/null 2>&1; then
  func azure functionapp publish "${FUNCTION_APP}"
else
  echo "Azure Functions Core Tools (func) not found. Zip-deploying instead."
  ZIP_PATH="$(mktemp --suffix=.zip)"
  zip -r "${ZIP_PATH}" . -x ".venv/*" "__pycache__/*" "local.settings.json" "local_inquiries.db" "local_inventory.db"
  az functionapp deployment source config-zip --resource-group "${RESOURCE_GROUP}" --name "${FUNCTION_APP}" --src "${ZIP_PATH}"
  rm -f "${ZIP_PATH}"
fi
popd >/dev/null

echo "Bootstrapping Azure SQL..."
"${ROOT_DIR}/scripts/bootstrap_sql.sh" "${RESOURCE_GROUP}"

echo
echo "Authorize the Office 365 connection before High-priority alerts can send mail:"
echo "  Azure Portal -> ${RESOURCE_GROUP} -> office365-inquiry -> Edit API connection -> Authorize"
echo
echo "Function host: https://$(az deployment group show -g "${RESOURCE_GROUP}" -n main --query properties.outputs.functionAppHostName.value -o tsv)"
echo "POST /api/inquiries with a function key."
echo "Inventory timer runs every 5 minutes. Search Application Insights traces for: Inventory prediction"
