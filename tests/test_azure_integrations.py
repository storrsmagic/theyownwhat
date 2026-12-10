#!/usr/bin/env python3
"""Unit tests for Azure Blob backup, Azure OpenAI client, and Spot ETL helpers."""

import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from api import azure_openai_client
from scripts import backup_db_to_azure_blob as blob_mod


class TestAzureIntegrations(unittest.TestCase):
    def test_parse_connection_string_and_shared_key_signing(self):
        conn = (
            "DefaultEndpointsProtocol=https;"
            "AccountName=sthousingadv5dfc02;"
            "AccountKey=dGVzdGtleQ==;"
            "EndpointSuffix=core.windows.net"
        )
        parts = blob_mod.parse_connection_string(conn)
        self.assertEqual(parts["AccountName"], "sthousingadv5dfc02")
        self.assertEqual(parts["EndpointSuffix"], "core.windows.net")

        headers = blob_mod.build_shared_key_headers(
            method="PUT",
            account_name="sthousingadv5dfc02",
            account_key_b64="dGVzdGtleQ==",
            container="db-backups",
            blob_name="postgres/test.sql.gz",
            content_length=12,
            content_type="application/gzip",
            extra_ms_headers={"x-ms-blob-type": "BlockBlob"},
            x_ms_date="Wed, 09 Dec 2026 20:00:00 GMT",
        )
        self.assertEqual(headers["x-ms-version"], blob_mod.API_VERSION)
        self.assertTrue(headers["Authorization"].startswith("SharedKey sthousingadv5dfc02:"))
        self.assertEqual(headers["Content-Length"], "12")

    def test_block_list_xml_construction(self):
        xml_bytes = blob_mod.build_block_list_xml(["YmxrLTAwMDAwMDAw", "YmxrLTAwMDAwMDAx"])
        self.assertEqual(
            xml_bytes.decode("utf-8"),
            '<?xml version="1.0" encoding="utf-8"?><BlockList><Latest>YmxrLTAwMDAwMDAw</Latest><Latest>YmxrLTAwMDAwMDAx</Latest></BlockList>',
        )

    def test_backup_dry_run_skips_upload(self):
        env = {
            "AZURE_STORAGE_CONNECTION_STRING": (
                "DefaultEndpointsProtocol=https;AccountName=testacct;"
                "AccountKey=dGVzdGtleQ==;EndpointSuffix=core.windows.net"
            ),
            "AZURE_BACKUP_CONTAINER": "db-backups",
        }
        with mock.patch.dict(os.environ, env, clear=False):
            with mock.patch.object(blob_mod, "load_dotenv_fallback", return_value=None):
                rc = blob_mod.main(["--dry-run", "--verify-connectivity"])
                self.assertEqual(rc, 0)

    def test_azure_openai_unconfigured_fails_closed(self):
        env = {
            "AZURE_OPENAI_ENDPOINT": "",
            "AZURE_OPENAI_KEY": "",
            "AZURE_OPENAI_DEPLOYMENT": "",
        }
        with mock.patch.dict(os.environ, env, clear=False):
            with mock.patch.object(azure_openai_client, "_load_dotenv_fallback", return_value=None):
                self.assertFalse(azure_openai_client.is_configured())
                self.assertIsNone(azure_openai_client.chat_completion("sys", "user"))

    def test_azure_openai_url_builder(self):
        url = azure_openai_client.build_chat_url(
            {
                "endpoint": "https://aoai-housing-5dfc02.openai.azure.com",
                "deployment": "gpt-4o-mini",
                "api_version": "2024-10-21",
            }
        )
        self.assertEqual(
            url,
            "https://aoai-housing-5dfc02.openai.azure.com/openai/deployments/gpt-4o-mini/chat/completions?api-version=2024-10-21",
        )

    def test_spot_etl_shell_script_syntax(self):
        script = Path(__file__).resolve().parents[1] / "scripts" / "azure_spot_etl.sh"
        self.assertTrue(script.is_file())
        res = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)


if __name__ == "__main__":
    unittest.main()
