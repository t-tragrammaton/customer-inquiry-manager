#!/usr/bin/env bash
set -euo pipefail

# Keeps CustomerInquiries, adds Inventory mock rows, and grants INSERT/SELECT to the Function App managed identity.
# Requires: az login, sqlcmd, and Microsoft Entra admin rights on the SQL server.

RESOURCE_GROUP="${1:-}"
if [[ -z "${RESOURCE_GROUP}" ]]; then
  echo "Usage: $0 <resource-group>"
  exit 1
fi

if ! command -v az >/dev/null 2>&1; then
  echo "Azure CLI (az) is required."
  exit 1
fi

if ! command -v sqlcmd >/dev/null 2>&1; then
  echo "sqlcmd is required. Install mssql-tools18 and retry."
  exit 1
fi

DEPLOYMENT_NAME="${DEPLOYMENT_NAME:-main}"
SQL_SERVER="$(az deployment group show -g "${RESOURCE_GROUP}" -n "${DEPLOYMENT_NAME}" --query properties.outputs.sqlServerFqdn.value -o tsv)"
SQL_DATABASE="$(az deployment group show -g "${RESOURCE_GROUP}" -n "${DEPLOYMENT_NAME}" --query properties.outputs.sqlDatabaseName.value -o tsv)"
IDENTITY_NAME="$(az deployment group show -g "${RESOURCE_GROUP}" -n "${DEPLOYMENT_NAME}" --query properties.outputs.managedIdentityName.value -o tsv)"

if [[ -z "${SQL_SERVER}" || -z "${SQL_DATABASE}" || -z "${IDENTITY_NAME}" ]]; then
  echo "Could not read deployment outputs. Deploy bicep/main.bicep first."
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TMP_SQL="$(mktemp)"
trap 'rm -f "${TMP_SQL}"' EXIT

sed "s/{{MANAGED_IDENTITY_NAME}}/${IDENTITY_NAME}/g" "${SCRIPT_DIR}/../sql/schema.sql" > "${TMP_SQL}"

echo "Bootstrapping ${SQL_DATABASE} on ${SQL_SERVER} for identity ${IDENTITY_NAME}..."
sqlcmd -S "${SQL_SERVER}" -d "${SQL_DATABASE}" -G -i "${TMP_SQL}"
echo "SQL bootstrap complete."
