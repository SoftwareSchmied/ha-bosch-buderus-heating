"""OA-1: the package open_web_api stands without Home Assistant (R-15),
cloud_http loads first (RV-W2) and one privacy rule holds for every source.
"""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

from custom_components.bosch_buderus_heating.resource_privacy import is_private_path

PACKAGE = Path(__file__).parents[1] / "custom_components" / "bosch_buderus_heating"
OPEN_WEB_API = PACKAGE / "open_web_api"

# The package without its __init__ (which sets up the integration), with the
# named top-level modules refused.
_PRELUDE = """
import importlib.abc, sys, types
refused = tuple(sys.argv[4].split(","))

class Refuse(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in refused:
            raise ImportError("refused " + name)
        return None

sys.meta_path.insert(0, Refuse())
for name, path in (("custom_components", sys.argv[1]), (sys.argv[2], sys.argv[3])):
    module = types.ModuleType(name)
    module.__path__ = [path]
    sys.modules[name] = module
"""


def run_alone(
    body: str, refused: str = "homeassistant"
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-c",
            _PRELUDE + body,
            str(PACKAGE.parent),
            "custom_components.bosch_buderus_heating",
            str(PACKAGE),
            refused,
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def test_ar15_open_web_api_imports_no_home_assistant() -> None:
    """AR-15 (R-15): no module of open_web_api/ and not cloud_http.py imports
    Home Assistant, also not through the modules it imports (loaded with
    Home Assistant refused)."""
    modules = sorted(OPEN_WEB_API.glob("*.py"))
    assert {path.name for path in modules} >= {
        "client.py",
        "errors.py",
        "headers.py",
        "key_format.py",
        "values.py",
    }
    # the shared transport as well, also imports inside its functions
    for path in [*modules, PACKAGE / "cloud_http.py"]:
        tree = ast.parse(path.read_text("utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import | ast.ImportFrom):
                names = [getattr(node, "module", None) or ""]
                names.extend(alias.name for alias in node.names)
                assert not any(name.startswith("homeassistant") for name in names), path
    imports = "".join(
        f"import custom_components.bosch_buderus_heating.open_web_api.{path.stem}\n"
        for path in modules
        if path.stem != "__init__"
    )
    result = run_alone(imports)
    assert result.returncode == 0, result.stderr[-2000:]


def test_open_web_api_imports_no_http_library_itself() -> None:
    """AR-15 (R-3): the package leaves HTTP to the shared transport: no
    module of open_web_api/ imports aiohttp itself."""
    for path in sorted(OPEN_WEB_API.glob("*.py")):
        tree = ast.parse(path.read_text("utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import | ast.ImportFrom):
                names = [getattr(node, "module", None) or ""]
                names.extend(alias.name for alias in node.names)
                assert not any(name.startswith("aiohttp") for name in names), path


@pytest.mark.parametrize(
    "first", ["cloud_http", "open_web_api.client", "open_web_api.errors"]
)
def test_cloud_http_loads_as_the_first_module(first: str) -> None:
    """OA-1-S03 (RV-W2): cloud_http and the client load as the first module
    of the package; the import cycle with pointt is gone."""
    result = run_alone(
        f"import custom_components.bosch_buderus_heating.{first}\n"
        "from custom_components.bosch_buderus_heating.cloud_http import "
        "CloudHttpTransport, TransportRules\n"
        "assert TransportRules.__dataclass_fields__['error_factory']\n"
    )
    assert result.returncode == 0, result.stderr[-2000:]


@pytest.mark.parametrize(
    "path",
    [
        "/gateway/eth/mac",
        "/gateway/eth/ip/ipv4",
        "/gateway/wifi/ssid",
        "/gateway/uuid",
        "/gateway/serialnumber",
    ],
)
def test_private_paths_are_private_for_every_source(path: str) -> None:
    """OA-1-S04 (Plan 3.19): one privacy rule for the paths of every source
    (local, app cloud, Open Web API): addresses, network names and
    identifiers are private."""
    assert is_private_path(path)


@pytest.mark.parametrize(
    "path",
    [
        "/heatingCircuits/hc1/operationMode",
        "/system/sensors/temperatures/outdoor_t1",
        "/heatSources/hs1/pumpVolumeFlow",
    ],
)
def test_readings_are_not_private(path: str) -> None:
    """OA-1-S04: readings and settings stay readable in the diagnostics."""
    assert not is_private_path(path)
