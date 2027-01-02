"""OA-1b: the pinned Open Web API catalogs, their generator and their watch.

The catalogs come from byte-exact copies of the published specifications
(scripts/api_spec/, PIN.json). The independent reading of the same pin under
tests/helpers/open_web_api_spec.py (S-17) is the reference here: the product
catalog must allow exactly what that reading lists.
"""

from __future__ import annotations

import copy
import functools
import hashlib
import importlib.util
import itertools
import json
import subprocess
import sys
import threading
import types
from dataclasses import fields
from pathlib import Path

import pytest
import yaml

from custom_components.bosch_buderus_heating.access_matrix import (
    ACCESS_MODES,
    MODE_APP,
    MODE_OPEN_WEB_API,
)
from custom_components.bosch_buderus_heating.local_api import _data as local_data
from custom_components.bosch_buderus_heating.local_api import catalog as local_catalog
from custom_components.bosch_buderus_heating.local_api.catalog import (
    CATALOG,
    LOCAL_CATALOG,
    catalog_of,
    request_for_path,
    response_schema,
)
from custom_components.bosch_buderus_heating.local_api.errors import (
    LocalResourceError,
)
from custom_components.bosch_buderus_heating.local_api.schema import matches
from custom_components.bosch_buderus_heating.open_web_api import _spec_catalog
from custom_components.bosch_buderus_heating.open_web_api._spec_catalog import (
    K30_WEB,
    K40_WEB,
    OPEN_WEB_API,
    PLATFORM_BASE_URL,
    WriteLimit,
    async_load_web_catalog,
    is_platform_endpoint,
    load_web_catalog,
    local_only_under,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.sensor import (
    build_sensor_descriptions,
    sensor_unique_suffix,
)
from scripts import spec_watch
from scripts import update_local_api_catalog as generator
from scripts.compare_local_api_spec import profile_of, run
from tests.helpers.open_web_api_spec import load_contract
from tests.helpers.open_web_api_spec import pin as contract_pin

ROOT = Path(__file__).parents[1]
SPEC_DIR = ROOT / "scripts" / "api_spec"
WORKFLOWS = ROOT / ".github" / "workflows"
GATEWAY = "101010101"
# Plan 3.10: the write limits of k40-web v16.00.01 (quota, window in s).
WRITE_LIMITS = {
    "/dhwCircuits/{dhwCircuitId}/charge": (2, 28800),
    "/dhwCircuits/{dhwCircuitId}/chargeDuration": (2, 1800),
    "/dhwCircuits/{dhwCircuitId}/operationMode": (2, 7200),
    "/heatingCircuits/{heatingCircuitId}/cooling/operationMode": (2, 7200),
    "/heatingCircuits/{heatingCircuitId}/manualRoomSetpoint": (10, 9000),
    "/heatingCircuits/{heatingCircuitId}/operationMode": (2, 7200),
    "/heatingCircuits/{heatingCircuitId}/suWiThreshold": (2, 86400),
    "/heatingCircuits/{heatingCircuitId}/suWiSwitchMode": (2, 86400),
    "/heatSources/additionalHeater/operationMode": (1, 3600),
    "/system/awayMode/enabled": (2, 1800),
}
REF_ENUM = {"$ref": "#/components/schemas/RefEnum"}


@functools.cache
def _pinned_reads(profile: str) -> tuple[frozenset[str], frozenset[str]]:
    """Every concrete read path and the folder paths, worked out from the
    pinned copy alone (yaml.safe_load), without the product catalog."""
    spec = yaml.safe_load((SPEC_DIR / f"{profile}.yaml").read_bytes())
    components = spec["components"]["parameters"]
    paths: set[str] = set()
    folders: set[str] = set()
    for template, item in spec["paths"].items():
        if "get" not in item:
            continue
        options = {}
        for parameter in item.get("parameters", []) + item["get"].get("parameters", []):
            parameter = components.get(
                parameter.get("$ref", "").rsplit("/", 1)[-1], parameter
            )
            if parameter["in"] == "path":
                options[parameter["name"]] = parameter["schema"]["enum"]
        names = list(options)
        answer = item["get"]["responses"]["200"]["content"]["application/json"]
        for values in itertools.product(*(options[name] for name in names)):
            path = template.format_map(dict(zip(names, values, strict=True)))
            paths.add(path)
            if answer["schema"] == REF_ENUM:
                folders.add(path)
    return frozenset(paths), frozenset(folders)


def _put_paths() -> set[str]:
    """The 28 concrete PUT paths, written out from plan 3.6."""
    circuits = {
        f"/heatingCircuits/hc{n}/{leaf}"
        for n in range(1, 5)
        for leaf in (
            "cooling/operationMode",
            "manualRoomSetpoint",
            "operationMode",
            "suWiThreshold",
            "suWiSwitchMode",
        )
    }
    hot_water = {
        f"/dhwCircuits/dhw{n}/{leaf}"
        for n in (1, 2)
        for leaf in ("charge", "chargeDuration", "operationMode")
    }
    return (
        circuits
        | hot_water
        | {
            "/heatSources/additionalHeater/operationMode",
            "/system/awayMode/enabled",
        }
    )


def _query(definition) -> dict[str, str]:
    return {
        p.name: "PT1H"
        for p in definition.parameters
        if p.location == "query" and p.required
    }


def test_oa_u_08_write_limits_come_from_the_pin_for_display_only() -> None:
    """OA-U-08: the WriteLimit table holds the 10 templates with the quotas of
    the pin, the same for K40 and K30 and as the independent reading of the
    pin states them; it is data to show, with no booking and no refusal: a
    PUT path stays allowed however often it is asked."""
    for profile in (K40_WEB, K30_WEB):
        catalog = load_web_catalog(profile)
        contract = load_contract(profile)
        assert {
            template: (limit.quota, limit.window)
            for template, limit in catalog.write_limits.items()
        } == WRITE_LIMITS
        for path in _put_paths():
            limit = catalog.write_limit(path)
            assert limit is not None and limit.template in WRITE_LIMITS
            assert (limit.quota, limit.window) == contract.write_limit(path)
        assert catalog.write_limit("/system/basicInfo") is None
        path = "/heatingCircuits/hc1/suWiThreshold"
        assert all(catalog.allows("PUT", path) for _ in range(50))
        assert catalog.write_limit(path) == WriteLimit(
            "/heatingCircuits/{heatingCircuitId}/suWiThreshold", 2, 86400
        )
    # Only the three facts, frozen: nothing to count, book or lock with.
    names = ["template", "quota", "window"]
    assert [item.name for item in fields(WriteLimit)] == names
    assert [n for n in dir(WriteLimit) if not n.startswith("_")] == sorted(names)
    assert WriteLimit.__dataclass_params__.frozen


def test_oa_u_29_positive_list_has_exactly_the_28_put_paths_and_the_pinned_url(
    monkeypatch,
) -> None:
    """OA-U-29: the positive list holds exactly the 28 PUT paths of the 10
    templates (K40 and K30), no other path may be written, and the base URL
    is the one of the pin."""
    for profile in (K40_WEB, K30_WEB):
        catalog = load_web_catalog(profile)
        contract = load_contract(profile)
        assert catalog.put_paths == _put_paths() == set(contract.concrete_paths("put"))
        assert len(catalog.write_limits) == 10
        readable_only = catalog.read_paths - catalog.put_paths
        assert readable_only and not any(
            catalog.allows("PUT", path) for path in readable_only
        )
        assert not catalog.allows("PUT", "/heatingCircuits/hc5/operationMode")
        assert not catalog.allows("DELETE", "/system/awayMode/enabled")
        assert catalog.server_url == contract.server_url
        assert catalog.server_url == (PLATFORM_BASE_URL + "/gateways/{gatewayId}")
        assert catalog.api_key_header == "x-api-key"
        assert catalog.rate_limits == contract.rate_limits
    # A PUT template whose path parameter has no enumeration (a $ref, say)
    # stops the catalog instead of leaving the template unwritable.
    tables = _spec_catalog._tables(K40_WEB)
    puts = copy.deepcopy(tables.PUTS)
    template = next(name for name in puts if "{" in name)
    for parameter in puts[template]["parameters"]:
        parameter["schema"] = {"$ref": "#/components/parameters/Circuit"}
    names = ("INFO_VERSION", "SOURCE_COMMIT", "SOURCE_SHA256", "SERVER_URL")
    names += ("API_KEY_HEADER", "RATE_LIMITS", "OPERATIONS", "SCHEMAS", "LOCAL_ONLY")
    changed = types.SimpleNamespace(PUTS=puts, **{n: getattr(tables, n) for n in names})
    monkeypatch.setattr(local_catalog, "_CATALOGS", dict(local_catalog._CATALOGS))
    with pytest.raises(ValueError, match="no concrete path for PUT"):
        _spec_catalog.WebCatalog(
            "oa-u-29", changed, load_web_catalog(K40_WEB).reads.schemas
        )
    assert is_platform_endpoint("GET", "/gateways")
    assert not is_platform_endpoint("PUT", "/gateways")
    assert not is_platform_endpoint("GET", "/gateways/101010101")


def test_oa_u_09_the_same_path_gives_the_same_unique_id_over_every_access() -> None:
    """OA-U-09: a resource path read over the Open Web API names the same
    resource as over the app cloud and locally: the web catalog keeps the
    canonical path, so the entities get the same unique_id."""
    web = load_web_catalog(K40_WEB)
    local_contract = load_contract("k40-local")
    every, folders = _pinned_reads(K40_WEB)
    paths = sorted(
        path for path in every - folders if not path.startswith("/recordings/")
    )
    assert len(paths) > 1000
    missing = sorted(set(paths) - web.read_paths)
    assert not missing, missing[:5]

    def payload(path: str) -> dict[str, object]:
        return {
            "id": path,
            "type": "floatValue",
            "writeable": 0,
            "value": 21.5,
            "unitOfMeasure": "C",
        }

    app = {path: parse_resource(payload(path)) for path in paths}
    over_web = {}
    for path in paths:
        canonical = web.reads.request_for_path(path).path
        over_web[canonical] = parse_resource(payload(path), path=canonical)
    over_local = {}
    for path in paths:
        if local_contract.match(path) is not None and not path.startswith("/signals"):
            canonical = request_for_path(path).path
            over_local[canonical] = parse_resource(payload(path), path=canonical)
    assert len(over_local) > 1000

    def unique_ids(resources) -> dict[str, str]:
        return {
            item.resource_path + ":" + str(item.value_key): (
                f"{GATEWAY}:{sensor_unique_suffix(item)}"
            )
            for item in build_sensor_descriptions(resources)
        }

    by_app, by_web = unique_ids(app), unique_ids(over_web)
    assert by_web == by_app
    by_local = unique_ids(over_local)
    assert by_local and by_local.items() <= by_app.items()


def test_oa_1b_s01_every_read_template_is_covered_by_its_enumerations() -> None:
    """OA-1b-S01: the read positive list is what the catalog's path check with
    its enumerations accepts, the same paths as the independent reading of
    the pin (1507 for K40, 1498 for K30); every path finds its own template,
    a folder never takes a leaf, and values outside the enumerations are
    refused."""
    for profile, count in ((K40_WEB, 1507), (K30_WEB, 1498)):
        catalog = load_web_catalog(profile)
        assert len(catalog.reads.definitions) == len(load_contract(profile).templates())
        for definition in catalog.reads.definitions:
            for parameter in definition.parameters:
                if parameter.location == "path":
                    assert parameter.options, definition.template
        assert catalog.read_paths == _pinned_reads(profile)[0]
        assert len(catalog.read_paths) == count
        for definition in catalog.reads.definitions:
            values = {
                p.name: str(p.options[0])
                for p in definition.parameters
                if p.location == "path"
            }
            path = definition.template.format_map(values)
            try:
                found = catalog.reads.request_for_path(path, query=_query(definition))
            except LocalResourceError as err:
                pytest.fail(f"{path}: {err}")
            assert found.definition.template == definition.template
            assert found.definition.catalog == profile
        for path in (
            "/heatingCircuits/hc5/operationMode",
            "/zones/zone17/heating/manualRoomSetpoint",
            "/devices/device33/roomtemperature",
            "/heatSources/hs7/numberOfStarts",
            "/heatingCircuits/{heatingCircuitId}/operationMode",
            "/signals/SC.InstallationDate.Day",
            "/gateway/wifi/apList",
        ):
            assert not catalog.allows("GET", path), path


def test_oa_1b_s02_the_pin_and_the_generated_catalogs_are_current(capsys) -> None:
    """OA-1b-S02: the pinned copies have the SHA-256 of PIN.json, which agrees
    with the independent pin of the contract fixtures; the generator verifies
    counts and examples and finds every generated file current; the local
    catalog stays byte for byte as it was (k40-local)."""
    pinned = generator.pin()
    contract = contract_pin()
    assert pinned["commit"] == contract["commit"]
    assert pinned["tag"] == contract["tag"]
    for profile, facts in pinned["profiles"].items():
        raw = (SPEC_DIR / Path(facts["source_file"]).name).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == facts["sha256"]
        assert facts["sha256"] == contract["profiles"][profile]["source_sha256"]
        assert facts["info_version"] == contract["profiles"][profile]["info_version"]
    assert pinned["profiles"]["k40-local"]["sha256"] == local_data.SOURCE_SHA256
    for profile in (K40_WEB, K30_WEB):
        tables = _spec_catalog._tables(profile)
        assert pinned["profiles"][profile]["sha256"] == tables.SOURCE_SHA256
        assert pinned["commit"] == tables.SOURCE_COMMIT
        assert pinned["profiles"][profile]["info_version"] == tables.INFO_VERSION
    if importlib.util.find_spec("ruff") is None:
        # The generator formats with the pinned ruff of the test extra; the jobs
        # of older Home Assistant versions install no ruff, the quality job does.
        pytest.skip("ruff is not installed here; the quality job runs the check")
    assert generator.main(["--check"]) == 0
    assert "Verified k40-local, k40-web, k30-web" in capsys.readouterr().out
    notice = ROOT / "custom_components/bosch_buderus_heating/open_web_api/NOTICE"
    text = notice.read_text(encoding="utf-8")
    assert pinned["commit"] in text and "Apache License 2.0" in text
    for profile in (K40_WEB, K30_WEB):
        assert pinned["profiles"][profile]["sha256"] in text


def _local_probe_paths() -> set[str]:
    """Every local path from the enumerations, plus foreign values and the
    literal segments of other templates in each parameter position."""
    literals: dict[int, set[str]] = {}
    for definition in CATALOG:
        for index, part in enumerate(definition.template.split("/")):
            if not part.startswith("{"):
                literals.setdefault(index, set()).add(part)
    paths: set[str] = set()
    for definition in CATALOG:
        names = [p for p in definition.parameters if p.location == "path"]
        parts = definition.template.split("/")
        position = {part[1:-1]: i for i, part in enumerate(parts) if part[:1] == "{"}
        keys = [p.name for p in names]
        own = [[str(o) for o in p.options] + ["x9", "hc5", "hs7"] for p in names]
        for combo in itertools.product(*own):
            paths.add(
                definition.template.format_map(dict(zip(keys, combo, strict=True)))
            )
        for index, parameter in enumerate(names):
            for value in literals.get(position[parameter.name], ()):
                combo = [pool[0] for pool in own]
                combo[index] = value
                paths.add(
                    definition.template.format_map(dict(zip(keys, combo, strict=True)))
                )
    return paths


def _first_match(templates, path: str) -> tuple[str | None, bool]:
    """The template a path belongs to by the rule of the shared form: the
    first whose enumerations hold its values, else the first that matches
    (which refuses the values)."""
    first = None
    for pattern, item in templates:
        if matched := pattern.fullmatch(path):
            names = [p for p in item.parameters if p.location == "path"]
            held = all(
                not p.options or value in {str(o) for o in p.options}
                for p, value in zip(names, matched.groups(), strict=True)
            )
            if held:
                return item.template, True
            first = first or item.template
    return first, False


def test_oa_1b_s03_the_local_catalog_keeps_its_behaviour_under_the_shared_form(
    monkeypatch,
) -> None:
    """OA-1b-S03: the shared form changes nothing for the local catalog: its
    definitions belong to it and keep their repr (the schema keys of stored
    schedules hash it). Every local path from the enumerations, with foreign
    values and literal segments, goes to the template the rule names: the
    first one whose enumerations hold the values, else the first that
    matches, which refuses them as before (invalid parameter); a path no
    template matches is an invalid path. Two overlapping templates that both
    refuse a value leave the refusal to the first."""
    assert len(CATALOG) == 264
    assert {item.catalog for item in CATALOG} == {LOCAL_CATALOG}
    assert "catalog" not in repr(CATALOG[0])
    asked: list[str] = []
    make_request = local_catalog.ResourceCatalog.make_request

    def recording(self, template, **kwargs):
        asked.append(template)
        return make_request(self, template, **kwargs)

    monkeypatch.setattr(local_catalog.ResourceCatalog, "make_request", recording)
    paths = _local_probe_paths()
    assert len(paths) > 5000
    refused = 0
    for path in sorted(paths):
        expected, held = _first_match(local_catalog._PATTERNS, path)
        asked.clear()
        try:
            request = request_for_path(path)
        except LocalResourceError as error:
            if expected is None:
                assert error.problem == "invalid_path", path
                assert asked == [], path
                continue
            assert asked == [expected], path
            if not held:
                refused += 1
                assert error.problem == "invalid_parameter", path
            continue
        assert held and request.definition.template == expected, path
        # The first template that matches is the path's own one.
        assert (
            next(
                item.template
                for pattern, item in local_catalog._PATTERNS
                if pattern.fullmatch(path)
            )
            == expected
        ), path
    assert refused > 500
    assert (
        request_for_path("/heatSources/hs1/refrigerant/status").definition.template
        == "/heatSources/hs1/refrigerant/status"
    )
    # Two templates take /zones/zn9; neither holds zn9: the first refuses.
    monkeypatch.setattr(local_catalog, "_CATALOGS", dict(local_catalog._CATALOGS))

    def operation(name: str, values: list[str]) -> dict[str, object]:
        schema = {"type": "string", "enum": values}
        parameter = {"name": name, "in": "path", "required": True, "schema": schema}
        return {"group": "zones", "parameters": [parameter], "response": {}}

    overlap = local_catalog.ResourceCatalog(
        "oa-1b-s03",
        {
            "/zones/{zoneId}": operation("zoneId", ["zn1"]),
            "/zones/{area}": operation("area", ["zn2"]),
        },
        {},
    )
    assert overlap.request_for_path("/zones/zn2").definition.template == (
        "/zones/{area}"
    )
    asked.clear()
    with pytest.raises(LocalResourceError, match="invalid_parameter"):
        overlap.request_for_path("/zones/zn9")
    assert asked == ["/zones/{zoneId}"]


def test_oa_1b_s04_shared_schemas_stay_equal() -> None:
    """OA-1b-S04: K40 and K30 share one schema table (K40 adds three of its
    own, K30 none), and every schema the web and the local catalog both name
    is the same."""
    from custom_components.bosch_buderus_heating.open_web_api import _spec_schemas

    k40, k30 = (_spec_catalog._tables(profile) for profile in (K40_WEB, K30_WEB))
    assert set(k40.SCHEMAS) == {
        "UpdateReport",
        "UpdateStatus",
        "UpdateStatusStringValue",
    }
    assert k30.SCHEMAS == {}
    assert not set(_spec_schemas.SCHEMAS) & set(k40.SCHEMAS)
    for profile in (K40_WEB, K30_WEB):
        web = load_web_catalog(profile).reads.schemas
        common = set(web) & set(local_data.SCHEMAS)
        assert len(common) >= 25
        for name in common:
            assert web[name] == local_data.SCHEMAS[name], name


async def test_oa_1b_s05_the_web_catalog_loads_in_the_import_executor(
    hass, monkeypatch
) -> None:
    """OA-1b-S05 (M-62): the generated tables are imported in Home
    Assistant's import executor, never in the event loop, and only once."""
    monkeypatch.setattr(_spec_catalog, "_LOADED", {})
    # The catalog built here registers only for this test.
    monkeypatch.setattr(local_catalog, "_CATALOGS", dict(local_catalog._CATALOGS))
    original = _spec_catalog.load_web_catalog
    threads: list[int] = []

    def recorded(profile: str):
        threads.append(threading.get_ident())
        return original(profile)

    monkeypatch.setattr(_spec_catalog, "load_web_catalog", recorded)
    loop_thread = threading.get_ident()
    catalog = await async_load_web_catalog(hass, K30_WEB)
    assert threads and loop_thread not in threads
    assert catalog.profile == K30_WEB
    assert await async_load_web_catalog(hass, K30_WEB) is catalog
    assert len(threads) == 1


def test_oa_1b_s06_loading_the_integration_leaves_the_web_tables_alone() -> None:
    """OA-1b-S06 (M-62): importing the integration and the catalog module
    imports none of the generated web tables; only load_web_catalog does."""
    code = (
        "import sys\n"
        "import custom_components.bosch_buderus_heating.managed_entry\n"
        "from custom_components.bosch_buderus_heating.open_web_api import "
        "_spec_catalog\n"
        "names = [m for m in sys.modules if '.open_web_api._spec_' in m]\n"
        "print(sorted(names))\n"
        "_spec_catalog.load_web_catalog('k40-web')\n"
        "print(sorted(m for m in sys.modules if '.open_web_api._spec_' in m))\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    before, after = done.stdout.strip().splitlines()[-2:]
    catalog = "custom_components.bosch_buderus_heating.open_web_api._spec_catalog"
    assert before == str([catalog])
    assert "_spec_k40_web" in after and "_spec_schemas" in after
    assert "_spec_k30_web" not in after


def test_oa_1b_s07_local_only_under_an_access() -> None:
    """OA-1b-S07: the reads only the local access delivers: none under the
    app cloud; under the Open Web API (K40) the 13 local templates k40-web
    lacks, among them /signals; a K30 has no local access."""
    assert ACCESS_MODES[MODE_OPEN_WEB_API].cloud == OPEN_WEB_API
    app = ACCESS_MODES[MODE_APP].cloud
    assert app is not None
    k40, k30 = load_web_catalog(K40_WEB), load_web_catalog(K30_WEB)
    assert local_only_under(app, k40) == frozenset()
    only = local_only_under(OPEN_WEB_API, k40)
    assert len(only) == 13
    assert {"/signals", "/signals/{signalId}", "/gateway/wifi/apList"} <= only
    local = load_contract("k40-local")
    assert only <= set(local.templates())
    assert not only & {d.template for d in k40.reads.definitions}
    assert local_only_under(OPEN_WEB_API, k30) == frozenset()
    with pytest.raises(ValueError):
        local_only_under(OPEN_WEB_API)


def test_oa_1b_s08_a_request_keeps_the_contract_of_its_catalog() -> None:
    """OA-1b-S08: a web request is checked against its own catalog (K30 and
    K40 each with theirs, the local one for local requests), and every
    documented answer of both web variants matches its contract with the
    schemas of its variant."""
    fixture = json.loads(
        (ROOT / "tests/fixtures/open_web_api_examples.json").read_text(encoding="utf-8")
    )
    local = request_for_path("/system/basicInfo")
    for profile in (K40_WEB, K30_WEB):
        catalog = load_web_catalog(profile)
        for template in ("/system/basicInfo", "/gateway/query"):
            request = catalog.reads.request_for_path(template)
            assert catalog_of(request) is catalog.reads
            try:
                schema = response_schema(request)
            except LocalResourceError as err:
                pytest.fail(f"{profile} {template}: {err}")
            assert schema is catalog.reads.operations[template]["response"]
        assert catalog.reads.request_for_path("/system/basicInfo") != local
        examples = fixture["profiles"][profile]["examples"]
        assert len(examples) == len(catalog.reads.definitions)
        assert all(row["template"] in catalog.reads.operations for row in examples)
    assert catalog_of(local).name == LOCAL_CATALOG
    assert (
        response_schema(local) is local_data.OPERATIONS["/system/basicInfo"]["response"]
    )
    # A schema only the web variants have resolves in their table alone.
    web = load_web_catalog(K30_WEB).reads
    contract = web.operations["/gateway/query"]["response"]
    assert "Query" in web.schemas and "Query" not in local_data.SCHEMAS
    answer = {"id": "/gateway/query", "type": "query", "writeable": 0, "references": []}
    assert matches(answer, contract, schemas=web.schemas)
    assert not matches(dict(answer, type="refEnum"), contract, schemas=web.schemas)
    with pytest.raises(KeyError):
        matches(answer, contract)


def _web_spec() -> dict:
    return yaml.safe_load((SPEC_DIR / "k40-web.yaml").read_bytes())


def test_oa_1b_s09_the_comparison_rates_write_limits_puts_and_rate_rules() -> None:
    """OA-1b-S09 (NFR-KO-07): the comparison knows the web variants: a
    changed write limit or request quota needs adaptation, a removed PUT
    breaks, a new PUT is compatible, a value removed from a PUT body needs
    adaptation; the variant follows from the server and the title."""
    spec = _web_spec()
    assert profile_of(spec) == K40_WEB
    assert profile_of({"info": {"title": "K 30 RF | MX300 Open Web API"}}) == K30_WEB
    assert profile_of({"servers": [{"url": "https://{gatewayAddress}:9443"}]}) == (
        "k40-local"
    )
    raw = (SPEC_DIR / "k40-web.yaml").read_bytes()
    changes, header = run(spec, raw)
    assert changes == [] and header["identical to the pin"] is True

    changed = copy.deepcopy(spec)
    paths = changed["paths"]
    paths["/heatingCircuits/{heatingCircuitId}/suWiThreshold"]["put"]["x-rate-limits"][
        0
    ]["quota"] = 1
    del paths["/system/awayMode/enabled"]["put"]
    paths["/heatingCircuits/{heatingCircuitId}/heatingType"]["put"] = copy.deepcopy(
        paths["/heatingCircuits/{heatingCircuitId}/operationMode"]["put"]
    )
    body = paths["/dhwCircuits/{dhwCircuitId}/operationMode"]["put"]["requestBody"]
    body["content"]["application/json"]["schema"]["allOf"][1]["properties"]["value"][
        "enum"
    ].remove("eco")
    changed["x-rate-limits"][0]["quota"] = 500
    found = {(c.level, c.area, c.where) for c in run(changed, b"changed", K40_WEB)[0]}
    assert (
        "adapt",
        "write",
        "/heatingCircuits/{heatingCircuitId}/suWiThreshold",
    ) in found
    assert ("breaking", "write", "/system/awayMode/enabled") in found
    assert (
        "compatible",
        "write",
        "/heatingCircuits/{heatingCircuitId}/heatingType",
    ) in found
    assert ("adapt", "write", "/dhwCircuits/{dhwCircuitId}/operationMode") in found
    assert ("adapt", "rate limit", "x-rate-limits") in found


def test_oa_1b_s10_the_watch_reports_only_a_published_difference(
    tmp_path, monkeypatch, capsys
) -> None:
    """OA-1b-S10 (B-045): the weekly watch finds nothing while the published
    files are the pinned ones; a changed or missing file is reported with
    its comparison and the output line changed=true, and so is a file that
    is no YAML (not readable) or one the comparison fails on."""
    for name in ("k40-local.yaml", "k40-web.yaml", "k30-web.yaml"):
        (tmp_path / name).write_bytes((SPEC_DIR / name).read_bytes())
    report = tmp_path / "report.md"
    assert spec_watch.report(tmp_path)[0] == []
    spec = _web_spec()
    spec["paths"]["/system/awayMode/enabled"]["put"]["x-rate-limits"][0]["window"] = (
        3600
    )
    (tmp_path / "k40-web.yaml").write_text(yaml.safe_dump(spec), encoding="utf-8")
    (tmp_path / "k30-web.yaml").unlink()
    changed, text = spec_watch.report(tmp_path, "abc123")
    assert changed == ["k40-web", "k30-web"]
    assert "API specification comparison (k40-web)" in text
    assert "write limit" in text and "abc123" in text
    assert "openapi/k30-web.yaml is not published" in text
    assert spec_watch.main([str(tmp_path), str(report)]) == 0
    assert report.read_text(encoding="utf-8").startswith("The weekly comparison")
    assert capsys.readouterr().out.splitlines()[-1] == "changed=true"
    (tmp_path / "k40-local.yaml").write_bytes(b"openapi: 3.0.3\npaths: [unclosed\n")
    changed, text = spec_watch.report(tmp_path)
    assert changed == ["k40-local", "k40-web", "k30-web"]
    assert "k40-local.yaml is not readable (YAML error in line 3)." in text
    assert "API specification comparison (k40-web)" in text

    def failing(*args, **kwargs):
        raise KeyError("paths")

    monkeypatch.setattr("scripts.compare_local_api_spec.run", failing)
    changed, text = spec_watch.report(tmp_path)
    assert changed == ["k40-local", "k40-web", "k30-web"]
    assert "k40-web.yaml could not be compared (KeyError)." in text
    assert spec_watch.main([str(tmp_path), str(report)]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "changed=true"


def test_oa_1b_s11_the_weekly_watch_only_reads_and_one_job_writes_issues() -> None:
    """OA-1b-S11: the watch runs weekly or by hand, never on a push; the job
    that runs repository code may only read, and the job that opens the
    issue runs no repository code; CI and the release check the pin."""
    workflow = yaml.safe_load(
        (WORKFLOWS / "spec-watch.yml").read_text(encoding="utf-8")
    )
    assert set(workflow[True]) == {"schedule", "workflow_dispatch"}
    assert workflow["permissions"] == {"contents": "read"}
    compare, report = workflow["jobs"]["compare"], workflow["jobs"]["report"]
    assert "permissions" not in compare
    steps = {step.get("id"): step for step in compare["steps"]}
    # A failing comparison fails the run: bash with pipefail before the tee.
    assert "scripts.spec_watch" in steps["compare"]["run"]
    assert steps["compare"]["shell"] == "bash"
    assert steps["compare"]["run"].startswith("set -o pipefail\n")
    # Only a missing file (HTTP 404) counts as not published.
    assert steps["download"]["shell"] == "bash"
    assert "|| rm -f" not in steps["download"]["run"]
    assert 'grep -q "HTTP 404" download-error.txt || exit 1' in steps["download"]["run"]
    assert compare["outputs"]["commit"] == "${{ steps.download.outputs.commit }}"
    # The open issue gets a comment only for a published state it lacks.
    issue = report["steps"][-1]
    assert issue["env"]["COMMIT"] == "${{ needs.compare.outputs.commit }}"
    assert 'grep -qF "api-docs@${COMMIT}"' in issue["run"]
    assert report["permissions"] == {"issues": "write"}
    assert report["if"] == "needs.compare.outputs.changed == 'true'"
    assert not any("checkout" in step.get("uses", "") for step in report["steps"])
    assert not any("python" in step.get("run", "") for step in report["steps"])
    for job in workflow["jobs"].values():
        for step in job["steps"]:
            if "uses" in step:
                assert len(step["uses"].split("@")[1].split()[0]) == 40, step
    command = "python scripts/update_local_api_catalog.py --check"
    ci = yaml.safe_load((WORKFLOWS / "ci.yml").read_text(encoding="utf-8"))["jobs"]
    assert command in [step.get("run") for step in ci["quality-static"]["steps"]]


@pytest.mark.parametrize("profile", ["k40-web", "k30-web"])
def test_the_client_constants_follow_the_pin(profile: str) -> None:
    """OA-1-S06 (pin): the base URL and the key header of the client are those
    of the pinned specification of each web profile, so a change of the pin
    cannot leave the client on an old address or header."""
    from custom_components.bosch_buderus_heating.open_web_api import client

    catalog = load_web_catalog(profile)
    assert catalog.server_url == client.OPEN_WEB_API_BASE_URL + "/gateways/{gatewayId}"
    assert catalog.api_key_header == client.CREDENTIAL_HEADER
