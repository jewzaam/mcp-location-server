"""Tests for hardening fixes from the deep review."""

import importlib.util
import json
import logging
import os
import re
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest

from mcp_location_server.geocoding import NominatimGeocodingService

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "update_cursor_config.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("update_cursor_config", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestUpdateCursorConfig:
    @pytest.fixture
    def script(self, tmp_path, monkeypatch):
        module = _load_script()
        config = tmp_path / ".cursor" / "mcp.json"
        monkeypatch.setattr(module, "find_cursor_config", lambda: config)
        return module, config

    def test_invalid_json_is_saved_before_replacing(self, script, capsys):
        module, config = script
        config.parent.mkdir()
        config.write_text("{not json", encoding="utf-8")

        module.update_cursor_config("py", "/cwd")

        assert not list(config.parent.glob("mcp.json.bad-*"))
        saved = Path(re.search(r"saved as (.+)", capsys.readouterr().out).group(1))
        assert saved.parent == Path(tempfile.gettempdir())
        assert saved.read_text(encoding="utf-8") == "{not json"
        saved.unlink()
        assert (
            "location" in json.loads(config.read_text(encoding="utf-8"))["mcpServers"]
        )

    @pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")
    def test_saved_copy_is_owner_only(self, script, capsys):
        module, config = script
        config.parent.mkdir()
        config.write_text("{not json", encoding="utf-8")
        os.chmod(config, 0o644)

        module.update_cursor_config("py", "/cwd")

        saved = Path(re.search(r"saved as (.+)", capsys.readouterr().out).group(1))
        assert saved.stat().st_mode & 0o077 == 0
        saved.unlink()

    def test_non_object_config_is_saved_before_replacing(self, script, capsys):
        module, config = script
        config.parent.mkdir()
        config.write_text("[1, 2]", encoding="utf-8")

        module.update_cursor_config("py", "/cwd")

        saved = Path(re.search(r"saved as (.+)", capsys.readouterr().out).group(1))
        assert saved.read_text(encoding="utf-8") == "[1, 2]"
        assert not list(config.parent.glob("mcp.json.bad-*"))
        saved.unlink()

    def test_valid_config_keeps_other_servers(self, script):
        module, config = script
        config.parent.mkdir()
        config.write_text('{"mcpServers": {"other": {}}}', encoding="utf-8")

        module.update_cursor_config("py", "/cwd")

        servers = json.loads(config.read_text(encoding="utf-8"))["mcpServers"]
        assert set(servers) == {"other", "location"}
        assert not list(config.parent.glob("mcp.json.bad-*"))


@pytest.mark.asyncio
async def test_reverse_geocode_logs_upstream_error(caplog):
    with patch.object(httpx.AsyncClient, "get") as mock_get:
        response = MagicMock()
        response.json.return_value = {"error": "Unable to geocode"}
        mock_get.return_value = response
        with caplog.at_level(logging.WARNING):
            result = await NominatimGeocodingService().reverse_geocode(0.0, 0.0)
    assert result is None
    assert "Unable to geocode" in caplog.text
