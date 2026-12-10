#!/usr/bin/env python3
"""
scripts/sync_azure_env.py
=========================
Safely syncs endpoints/keys from Azure resource group `rg-housing-advocacy` into
gitignored `/home/sk/dev/theyownwhat/.env` and `/home/sk/dev/tenant-toolkit/.env.local`
without echoing secret values to stdout. Also finishes deploying `gpt-4o-mini`
on `aoai-housing-advocacy` once CognitiveServices finishes creating.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Dict

RG = os.environ.get("AZURE_RESOURCE_GROUP", "rg-housing-advocacy")
TOW_ENV = Path("/home/sk/dev/theyownwhat/.env")
TT_ENV = Path("/home/sk/dev/tenant-toolkit/.env.local")


def _az(args) -> subprocess.CompletedProcess:
    cmd = [
        "docker",
        "run",
        "--rm",
        "-u",
        f"{os.getuid()}:{os.getgid()}",
        "-e",
        "AZURE_CONFIG_DIR=/azure",
        "-e",
        "AZURE_EXTENSION_DIR=/azure/cliextensions",
        "-v",
        f"{Path.home() / '.azure'}:/azure",
        "mcr.microsoft.com/azure-cli",
        "az",
        *args,
    ]
    return subprocess.run(cmd, text=True, capture_output=True)


def upsert_env_file(path: Path, updates: Dict[str, str], chmod_mode: int = 0o600) -> int:
    clean_updates = {k: v for k, v in updates.items() if v}
    if not clean_updates:
        return 0
    existing_lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    seen = set()
    out_lines = []
    for line in existing_lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            out_lines.append(line)
            continue
        k = stripped.split("=", 1)[0].strip()
        if k in clean_updates:
            out_lines.append(f"{k}={clean_updates[k]}")
            seen.add(k)
        else:
            out_lines.append(line)
    for k, v in clean_updates.items():
        if k not in seen:
            out_lines.append(f"{k}={v}")
    path.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    os.chmod(path, chmod_mode)
    return len(clean_updates)


def sync_from_azure() -> int:
    # Run everything in ONE container to avoid cold-starting Python CLI repeatedly
    script = r'''
import json, os, subprocess

RG = os.environ.get("RG", "rg-housing-advocacy")
def az(args, check=True):
    r = subprocess.run(["az"] + args, text=True, capture_output=True)
    if check and r.returncode != 0:
        raise RuntimeError(r.stderr.strip())
    return r

def state_of(acct):
    return az(["cognitiveservices", "account", "show", "-n", acct, "-g", RG, "--query", "properties.provisioningState", "-o", "tsv"], check=False).stdout.strip()

di_st = state_of("di-housing-advocacy")
aoai_st = state_of("aoai-housing-advocacy")
aoai_deploy = ""
if aoai_st == "Succeeded":
    existing = az(["cognitiveservices", "account", "deployment", "list", "-n", "aoai-housing-advocacy", "-g", RG, "--query", "[0].name", "-o", "tsv"], check=False).stdout.strip()
    if existing:
        aoai_deploy = existing
    else:
        for sku, cap in [("GlobalStandard", "30"), ("Standard", "10")]:
            d = az([
                "cognitiveservices", "account", "deployment", "create",
                "-n", "aoai-housing-advocacy", "-g", RG,
                "--deployment-name", "gpt-4o-mini",
                "--model-name", "gpt-4o-mini", "--model-version", "2024-07-18", "--model-format", "OpenAI",
                "--sku-name", sku, "--sku-capacity", cap, "-o", "none"
            ], check=False)
            if d.returncode == 0:
                aoai_deploy = "gpt-4o-mini"
                break

di_ep, di_key = "", ""
if di_st == "Succeeded":
    di_ep = az(["cognitiveservices", "account", "show", "-n", "di-housing-advocacy", "-g", RG, "--query", "properties.endpoint", "-o", "tsv"]).stdout.strip()
    di_key = az(["cognitiveservices", "account", "keys", "list", "-n", "di-housing-advocacy", "-g", RG, "--query", "key1", "-o", "tsv"]).stdout.strip()

aoai_ep, aoai_key = "", ""
if aoai_st == "Succeeded":
    aoai_ep = az(["cognitiveservices", "account", "show", "-n", "aoai-housing-advocacy", "-g", RG, "--query", "properties.endpoint", "-o", "tsv"]).stdout.strip()
    aoai_key = az(["cognitiveservices", "account", "keys", "list", "-n", "aoai-housing-advocacy", "-g", RG, "--query", "key1", "-o", "tsv"]).stdout.strip()

st_conn = az(["storage", "account", "show-connection-string", "-n", "sthousingadv5dfc02", "-g", RG, "--query", "connectionString", "-o", "tsv"]).stdout.strip()
tr_ep = az(["cognitiveservices", "account", "show", "-n", "tr-housing-advocacy", "-g", RG, "--query", "properties.endpoint", "-o", "tsv"]).stdout.strip()
tr_key = az(["cognitiveservices", "account", "keys", "list", "-n", "tr-housing-advocacy", "-g", RG, "--query", "key1", "-o", "tsv"]).stdout.strip()
tr_loc = az(["cognitiveservices", "account", "show", "-n", "tr-housing-advocacy", "-g", RG, "--query", "location", "-o", "tsv"]).stdout.strip()
acs_conn = az(["communication", "list-key", "-n", "acs-renter-help", "-g", RG, "--query", "primaryConnectionString", "-o", "tsv"]).stdout.strip()
mail_from = az(["communication", "email", "domain", "show", "--domain-name", "AzureManagedDomain", "--email-service-name", "ecs-renter-help", "-g", RG, "--query", "mailFromSenderDomain", "-o", "tsv"]).stdout.strip()

data = {
    "meta": {"di_state": di_st, "aoai_state": aoai_st, "aoai_deployed": bool(aoai_deploy)},
    "secrets": {
        "AZURE_RESOURCE_GROUP": RG,
        "AZURE_LOCATION": "eastus2",
        "AZURE_STORAGE_ACCOUNT": "sthousingadv5dfc02",
        "AZURE_STORAGE_CONNECTION_STRING": st_conn,
        "AZURE_BACKUP_CONTAINER": "db-backups",
        "AZURE_DOC_INTEL_ENDPOINT": di_ep,
        "AZURE_DOC_INTEL_KEY": di_key,
        "AZURE_TRANSLATOR_ENDPOINT": tr_ep or "https://api.cognitive.microsofttranslator.com",
        "AZURE_TRANSLATOR_KEY": tr_key,
        "AZURE_TRANSLATOR_REGION": tr_loc or "eastus2",
        "AZURE_OPENAI_ENDPOINT": aoai_ep,
        "AZURE_OPENAI_KEY": aoai_key,
        "AZURE_OPENAI_DEPLOYMENT": aoai_deploy,
        "AZURE_OPENAI_API_VERSION": "2024-10-21",
        "AZURE_ACS_CONNECTION_STRING": acs_conn,
        "AZURE_ACS_SENDER_ADDRESS": f"DoNotReply@{mail_from}",
    }
}
with open("/azure/provision_secrets.json", "w", encoding="utf-8") as fh:
    json.dump(data["secrets"], fh, indent=2)
os.chmod("/azure/provision_secrets.json", 0o600)
print(json.dumps(data["meta"]))
'''
    res = subprocess.run(
        [
            "docker", "run", "--rm",
            "-u", f"{os.getuid()}:{os.getgid()}",
            "-e", "AZURE_CONFIG_DIR=/azure",
            "-e", "AZURE_EXTENSION_DIR=/azure/cliextensions",
            "-e", f"RG={RG}",
            "-v", f"{Path.home() / '.azure'}:/azure",
            "--entrypoint", "python3",
            "mcr.microsoft.com/azure-cli",
            "-c", script,
        ],
        text=True,
        capture_output=True,
    )
    if res.returncode != 0:
        print(f"Azure sync failed: {res.stderr.strip()}", file=sys.stderr)
        return 1
    meta = res.stdout.strip()
    import json
    secrets_file = Path.home() / ".azure" / "provision_secrets.json"
    secrets = json.loads(secrets_file.read_text(encoding="utf-8"))
    secrets_file.unlink(missing_ok=True)

    tow_keys = {
        k: secrets.get(k, "")
        for k in (
            "AZURE_RESOURCE_GROUP",
            "AZURE_LOCATION",
            "AZURE_STORAGE_ACCOUNT",
            "AZURE_STORAGE_CONNECTION_STRING",
            "AZURE_BACKUP_CONTAINER",
            "AZURE_OPENAI_ENDPOINT",
            "AZURE_OPENAI_KEY",
            "AZURE_OPENAI_DEPLOYMENT",
            "AZURE_OPENAI_API_VERSION",
        )
    }
    tt_keys = {
        k: secrets.get(k, "")
        for k in (
            "AZURE_DOC_INTEL_ENDPOINT",
            "AZURE_DOC_INTEL_KEY",
            "AZURE_TRANSLATOR_ENDPOINT",
            "AZURE_TRANSLATOR_KEY",
            "AZURE_TRANSLATOR_REGION",
            "AZURE_OPENAI_ENDPOINT",
            "AZURE_OPENAI_KEY",
            "AZURE_OPENAI_DEPLOYMENT",
            "AZURE_OPENAI_API_VERSION",
            "AZURE_ACS_CONNECTION_STRING",
            "AZURE_ACS_SENDER_ADDRESS",
        )
    }
    n1 = upsert_env_file(TOW_ENV, tow_keys)
    n2 = upsert_env_file(TT_ENV, tt_keys)
    print(f"Synced {n1} keys to {TOW_ENV} and {n2} keys to {TT_ENV}. Status: {meta}")
    return 0


if __name__ == "__main__":
    raise SystemExit(sync_from_azure())
