#!/usr/bin/env bash
# scripts/azure_spot_etl.sh
# On-demand 64 GiB Spot VM helper for heavy state ingests / geocoding / clustering.
# Idle cost = $0/mo (resources are deleted completely on `down`).

set -euo pipefail

RG="${AZURE_RESOURCE_GROUP:-rg-housing-advocacy}"
LOCATION="${AZURE_LOCATION:-eastus2}"
VM_NAME="${AZURE_SPOT_VM_NAME:-vm-tow-spot-etl}"
VM_SIZE="${AZURE_SPOT_VM_SIZE:-Standard_E8s_v5}"  # 8 vCPU, 64 GiB RAM
IMAGE="${AZURE_SPOT_IMAGE:-Ubuntu2404}"
ADMIN_USER="${AZURE_SPOT_USER:-azureuser}"

AZ_CMD=(
  docker run --rm
  -u "$(id -u):$(id -g)"
  -e AZURE_CONFIG_DIR=/azure
  -e AZURE_EXTENSION_DIR=/azure/cliextensions
  -v "${HOME}/.azure:/azure"
  mcr.microsoft.com/azure-cli az
)

usage() {
  cat <<'EOF'
Usage: scripts/azure_spot_etl.sh <up|status|ssh|down>

Commands:
  up      Provision a Spot VM (Standard_E8s_v5, 64 GiB RAM) with 02:00 EST auto-shutdown
  status  Show Spot VM provisioning/power state and public IP
  ssh     SSH into the Spot VM as azureuser
  down    Delete VM, OS disk, NIC, NSG, and public IP so ongoing cost drops to $0
EOF
}

cmd="${1:-}"
case "$cmd" in
  up)
    echo "Creating Spot VM ${VM_NAME} (${VM_SIZE}) in ${RG} (${LOCATION})..."
    "${AZ_CMD[@]}" vm create \
      --resource-group "$RG" \
      --name "$VM_NAME" \
      --location "$LOCATION" \
      --image "$IMAGE" \
      --size "$VM_SIZE" \
      --priority Spot \
      --eviction-policy Delete \
      --max-price -1 \
      --admin-username "$ADMIN_USER" \
      --generate-ssh-keys \
      --public-ip-sku Standard \
      --os-disk-size-gb 256 \
      --output table
    # Safety net: configure daily auto-shutdown at 07:00 UTC (02:00 EST) in case user forgets `down`.
    "${AZ_CMD[@]}" vm auto-shutdown \
      --resource-group "$RG" \
      --name "$VM_NAME" \
      --time 0700 \
      --output none || true
    echo "Spot VM ready. Remember to run '$0 down' when finished."
    ;;
  status)
    "${AZ_CMD[@]}" vm show \
      --resource-group "$RG" \
      --name "$VM_NAME" \
      --show-details \
      --query "{name:name,powerState:powerState,publicIp:publicIps,size:hardwareProfile.vmSize}" \
      --output table
    ;;
  ssh)
    ip="$("${AZ_CMD[@]}" vm show --resource-group "$RG" --name "$VM_NAME" --show-details --query "publicIps" -o tsv)"
    if [[ -z "$ip" ]]; then
      echo "No public IP found for ${VM_NAME}." >&2
      exit 1
    fi
    exec ssh "${ADMIN_USER}@${ip}"
    ;;
  down)
    echo "Deleting Spot VM ${VM_NAME} and associated network/disk resources in ${RG}..."
    "${AZ_CMD[@]}" vm delete \
      --resource-group "$RG" \
      --name "$VM_NAME" \
      --yes \
      --force-deletion yes || true
    # Clean up leftover NIC/PIP/Disk/NSG created by `az vm create`
    for res_id in $("${AZ_CMD[@]}" resource list --resource-group "$RG" --query "[?contains(name, '${VM_NAME}')].id" -o tsv); do
      "${AZ_CMD[@]}" resource delete --ids "$res_id" || true
    done
    echo "Spot VM cleanup complete ($0/mo idle)."
    ;;
  *)
    usage
    exit 1
    ;;
esac
