"""Self-host configuration panel: registry, API, persistence, hot apply.

The panel exposes live Settings fields with technical bounds, recommended
values and risk zones. Overrides persist in app_state (one JSON blob under
``cfg_overrides``), survive a restart via load_overrides(), and apply hot via
setattr on the settings singleton (plus re-init hooks for the two boot-frozen
archive.org knobs). The hosted service ships with the panel disabled.
"""
import json

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

import db as dbmod
from config import settings
from services import archive_rate, runtime_config


@pytest_asyncio.fixture(autouse=True)
async def _reset(tmp_path):
    await dbmod.init_db(str(tmp_path / "t.db"))
    saved = {k: getattr(settings, k) for k in runtime_config.TUNABLES}
    saved_panel = settings.config_panel_enabled
    settings.config_panel_enabled = True
    runtime_config.reset_state_for_tests()
    yield
    for k, v in saved.items():
        setattr(settings, k, v)
    settings.config_panel_enabled = saved_panel
    runtime_config.reset_state_for_tests()
    archive_rate.reset()


@pytest_asyncio.fixture()
async def client():
    from main import app
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


def test_registry_matches_settings_fields():
    for key, spec in runtime_config.TUNABLES.items():
        assert hasattr(settings, key), f"unknown settings field: {key}"
        assert spec.group in {"instance", "archive", "commoncrawl", "selection", "queue", "advanced"}
        if spec.type in {"int", "float"}:
            assert spec.min is not None and spec.max is not None
            assert spec.min <= spec.recommended <= spec.max


def test_coerce_multichoice_categories():
    from services.extractor.finalize import ALL_CATEGORIES
    good = [ALL_CATEGORIES[2], ALL_CATEGORIES[0]]
    out = runtime_config.coerce("default_categories", good)
    # returned in canonical ALL_CATEGORIES order, de-duplicated
    assert out == [ALL_CATEGORIES[0], ALL_CATEGORIES[2]]
    assert runtime_config.coerce("default_categories", []) == []
    with pytest.raises(ValueError):
        runtime_config.coerce("default_categories", ["not_a_category"])
    with pytest.raises(ValueError):
        runtime_config.coerce("default_categories", "endpoints")  # not a list


def test_coerce_instance_strings_and_theme():
    assert runtime_config.coerce("instance_name", "  My Lab  ") == "My Lab"
    assert runtime_config.coerce("operator_contact", "ops@x.io") == "ops@x.io"
    assert runtime_config.coerce("default_theme", "") == ""
    assert runtime_config.coerce("default_theme", "terminal") == "terminal"
    with pytest.raises(ValueError):
        runtime_config.coerce("default_theme", "nonexistent-preset")


@pytest.mark.asyncio
async def test_get_config_lists_effective_values(client):
    r = await client.get("/api/config")
    assert r.status_code == 200
    d = r.json()
    assert d["enabled"] is True
    flat = {s["key"]: s for g in d["groups"] for s in g["settings"]}
    assert flat["max_concurrent_scrapes"]["value"] == settings.max_concurrent_scrapes
    assert flat["max_concurrent_scrapes"]["overridden"] is False
    assert flat["archive_rate_max"]["risk"]["red"] == 105
    assert flat["log_level"]["restart"] is True
    assert flat["log_level"]["choices"] == ["DEBUG", "INFO", "WARNING", "ERROR"]


@pytest.mark.asyncio
async def test_put_applies_hot_and_marks_overridden(client):
    r = await client.put("/api/config", json={"scrape_delay_min": 0.8})
    assert r.status_code == 200
    assert settings.scrape_delay_min == 0.8
    d = (await client.get("/api/config")).json()
    flat = {s["key"]: s for g in d["groups"] for s in g["settings"]}
    assert flat["scrape_delay_min"]["value"] == 0.8
    assert flat["scrape_delay_min"]["overridden"] is True


@pytest.mark.asyncio
async def test_put_persists_and_reloads_after_restart(client):
    await client.put("/api/config", json={"max_concurrent_scrapes": 9})
    raw = await dbmod.get_app_state("cfg_overrides")
    assert json.loads(raw)["max_concurrent_scrapes"] == 9
    # Simulate a restart: settings back to boot value, then reload overrides.
    settings.max_concurrent_scrapes = 4
    runtime_config.reset_state_for_tests()
    await runtime_config.load_overrides()
    assert settings.max_concurrent_scrapes == 9


@pytest.mark.asyncio
async def test_put_rejects_bad_type_and_out_of_bounds(client):
    r = await client.put("/api/config", json={"max_concurrent_scrapes": "abc"})
    assert r.status_code == 400
    r = await client.put("/api/config", json={"archive_request_timeout": 1})
    assert r.status_code == 400
    assert settings.archive_request_timeout != 1
    r = await client.put("/api/config", json={"log_level": "VERBOSE"})
    assert r.status_code == 400
    r = await client.put("/api/config", json={"nope_unknown": 1})
    assert r.status_code == 400


@pytest.mark.asyncio
async def test_put_reports_restart_required(client):
    r = await client.put("/api/config", json={"log_level": "DEBUG", "scrape_max_retries": 5})
    assert r.status_code == 200
    d = r.json()
    assert "log_level" in d["restart_required"]
    assert "scrape_max_retries" not in d["restart_required"]


@pytest.mark.asyncio
async def test_reset_single_key_restores_boot_value(client):
    boot = settings.scan_retention_days
    await client.put("/api/config", json={"scan_retention_days": 3})
    assert settings.scan_retention_days == 3
    r = await client.post("/api/config/reset", json={"keys": ["scan_retention_days"]})
    assert r.status_code == 200
    assert settings.scan_retention_days == boot
    raw = await dbmod.get_app_state("cfg_overrides")
    assert "scan_retention_days" not in json.loads(raw or "{}")


@pytest.mark.asyncio
async def test_reset_all_restores_everything(client):
    boot_delay = settings.scrape_delay_max
    boot_queue = settings.max_queue_total
    await client.put("/api/config", json={"scrape_delay_max": 4.0, "max_queue_total": 7})
    r = await client.post("/api/config/reset", json={})
    assert r.status_code == 200
    assert settings.scrape_delay_max == boot_delay
    assert settings.max_queue_total == boot_queue
    assert json.loads(await dbmod.get_app_state("cfg_overrides") or "{}") == {}


@pytest.mark.asyncio
async def test_service_status_advertises_panel(client):
    d = (await client.get("/api/service-status")).json()
    assert d["service"]["config_panel"] is True
    settings.config_panel_enabled = False
    d = (await client.get("/api/service-status")).json()
    assert d["service"]["config_panel"] is False


@pytest.mark.asyncio
async def test_panel_disabled_returns_404(client):
    settings.config_panel_enabled = False
    assert (await client.get("/api/config")).status_code == 404
    assert (await client.put("/api/config", json={"max_queue_total": 5})).status_code == 404
    assert (await client.post("/api/config/reset", json={})).status_code == 404
    assert (await client.post("/api/config/restart", json={})).status_code == 404


def test_example_scan_domain_not_in_panel():
    # It was removed once the homepage example gave way to the scan history.
    assert "example_scan_domain" not in runtime_config.TUNABLES


@pytest.mark.asyncio
async def test_retention_zero_is_accepted_and_infinite(client):
    from store import retention_timedelta
    r = await client.put("/api/config", json={"scan_retention_days": 0})
    assert r.status_code == 200
    assert settings.scan_retention_days == 0
    # 0 days must mean "keep forever", i.e. a very long horizon, never < a year.
    assert retention_timedelta().days > 3650
    d = (await client.get("/api/config")).json()
    flat = {s["key"]: s for g in d["groups"] for s in g["settings"]}
    assert flat["scan_retention_days"]["infinite_at"] == 0


# --- settings the panel cannot apply are not offered ---------------------------
# main.py builds the application at import, before the stored overrides are
# loaded, and reads these three right there. The panel listed them: the value
# was saved, flagged "restart required", and never applied, by a restart or
# otherwise.

_ENV_ONLY = {
    "cors_origins": "https://other.example",
    "expose_api_docs": True,
    "max_request_body_bytes": 5_000_000,
}


@pytest.mark.asyncio
@pytest.mark.parametrize("key, value", sorted(_ENV_ONLY.items()))
async def test_settings_read_at_import_are_not_in_the_panel(client, key, value):
    assert key not in runtime_config.TUNABLES
    flat = {s["key"] for g in (await client.get("/api/config")).json()["groups"]
            for s in g["settings"]}
    assert key not in flat
    before = getattr(settings, key)
    r = await client.put("/api/config", json={key: value})
    assert r.status_code == 400
    assert getattr(settings, key) == before
    assert key not in json.loads(await dbmod.get_app_state("cfg_overrides") or "{}")


@pytest.mark.parametrize("key, value", sorted(_ENV_ONLY.items()))
def test_they_are_still_set_through_the_environment(monkeypatch, key, value):
    from config import Settings
    monkeypatch.setenv(key.upper(), "1" if value is True else str(value))
    assert getattr(Settings(_env_file=None), key) == value


@pytest.mark.asyncio
async def test_a_value_saved_for_them_by_an_older_version_is_dropped_at_boot():
    # The other overrides of the same blob still apply.
    stored = dict(_ENV_ONLY, max_concurrent_scrapes=9)
    await dbmod.set_app_state("cfg_overrides", json.dumps(stored))
    before = {k: getattr(settings, k) for k in _ENV_ONLY}
    await runtime_config.load_overrides()
    assert settings.max_concurrent_scrapes == 9
    assert {k: getattr(settings, k) for k in _ENV_ONLY} == before
    assert runtime_config.overrides() == {"max_concurrent_scrapes": 9}


@pytest.mark.asyncio
async def test_the_snapshot_ceiling_can_be_set_to_no_ceiling(client):
    # 0 means no ceiling. The panel now says so, with the same "unlimited"
    # control as the retention: before, 0 was one number among others.
    d = (await client.get("/api/config")).json()
    flat = {s["key"]: s for g in d["groups"] for s in g["settings"]}
    assert flat["hosted_snapshot_ceiling"]["infinite_at"] == 0
    r = await client.put("/api/config", json={"hosted_snapshot_ceiling": 0})
    assert r.status_code == 200
    assert settings.hosted_snapshot_ceiling == 0
    status = (await client.get("/api/service-status")).json()
    assert status["service"]["snapshot_ceiling"] == 0


# --- a settings change never lifts a pause archive.org asked for ---------------
# Saving the starting rate or the burst, or resetting them, used to rebuild the
# rate governor, which forgot the pause in progress with it.

@pytest.mark.asyncio
@pytest.mark.parametrize("change", [
    lambda c: c.put("/api/config", json={"archive_rate_per_minute": 42}),
    lambda c: c.put("/api/config", json={"archive_rate_burst": 4}),
    lambda c: c.post("/api/config/reset", json={"keys": ["archive_rate_burst"]}),
    lambda c: c.post("/api/config/reset", json={}),
], ids=["save-rate", "save-burst", "reset-one", "reset-all"])
async def test_a_settings_change_keeps_a_pause_in_progress(client, change):
    await client.put("/api/config", json={"archive_rate_burst": 5})
    archive_rate.hold(300)
    r = await change(client)
    assert r.status_code == 200
    assert 299 < archive_rate.hold_remaining() <= 300
    # No burst at the end of the pause: a bucket first used during it starts
    # empty too.
    assert archive_rate._get_bucket()._tokens == 0.0


@pytest.mark.asyncio
async def test_the_rate_after_the_pause_is_the_reduced_one(client):
    archive_rate.hold(300)
    r = await client.put("/api/config", json={"archive_rate_per_minute": 42})
    assert r.status_code == 200
    # The new starting rate, cut as the refusal behind the pause had cut the
    # old one. Without a pause it applies whole (next test).
    assert archive_rate.current_rate_per_minute() == 21.0


@pytest.mark.asyncio
async def test_rate_governor_hook_applies_new_start_rate(client):
    r = await client.put("/api/config", json={"archive_rate_per_minute": 42,
                                              "archive_rate_min": 30})
    assert r.status_code == 200
    assert archive_rate.current_rate_per_minute() == 42.0


@pytest.mark.asyncio
async def test_a_setting_that_no_longer_exists_is_forgotten(client):
    # SNAPSHOT_CAP_MULTIPLIER was on the page, in orange and red zones, and
    # nothing read it any more.
    await dbmod.set_app_state("cfg_overrides", json.dumps({"snapshot_cap_multiplier": 5.0, "max_queue_total": 9}))
    await runtime_config.load_overrides()
    assert settings.max_queue_total == 9
    assert json.loads(await dbmod.get_app_state("cfg_overrides")) == {"max_queue_total": 9}
    shown = {s["key"] for g in (await client.get("/api/config")).json()["groups"] for s in g["settings"]}
    assert "snapshot_cap_multiplier" not in shown


# --- malformed requests are refused, not crashed on ----------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize("method,path", [("PUT", "/api/config"), ("POST", "/api/config/reset")])
async def test_a_body_that_is_not_json_is_a_400(client, method, path):
    for body in (b"not json", b"", b"\xff\xfe"):
        r = await client.request(method, path, content=body,
                                 headers={"Content-Type": "application/json"})
        assert r.status_code == 400, (body, r.status_code)


@pytest.mark.asyncio
@pytest.mark.parametrize("keys", [[{}], [["scan_retention_days"]], [1], "scan_retention_days",
                                  {"scan_retention_days": 1}])
async def test_reset_refuses_keys_that_are_not_setting_names(client, keys):
    await client.put("/api/config", json={"scan_retention_days": 3})
    r = await client.post("/api/config/reset", json={"keys": keys})
    assert r.status_code == 400
    assert settings.scan_retention_days == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("key", ["operator_contact", "instance_name"])
async def test_text_settings_take_one_line_of_reasonable_length(client, key):
    before = getattr(settings, key)
    for bad in ("a@b.c\nCanonical: https://evil.example/", "tab\there", "nul\x00", "x" * 501):
        r = await client.put("/api/config", json={key: bad})
        assert r.status_code == 400, repr(bad)
        assert getattr(settings, key) == before
    r = await client.put("/api/config", json={key: "Équipe sécurité <sec@example.org>"})
    assert r.status_code == 200


@pytest.mark.asyncio
async def test_a_value_equal_to_the_one_at_start_is_not_saved(client):
    """The first-run wizard sends its four fields even left empty. Saved,
    they went on winning over .env: OPERATOR_CONTACT set there afterwards
    had no effect, and security.txt answered 404."""
    settings.operator_contact = settings.instance_name = ""
    runtime_config.reset_state_for_tests()
    r = await client.put("/api/config", json={"instance_name": "", "operator_contact": "",
                                              "default_theme": "", "default_categories": []})
    assert r.status_code == 200
    assert json.loads(await dbmod.get_app_state("cfg_overrides")) == {}
    # The next start, with .env filled in.
    settings.operator_contact, settings.instance_name = "ops@example.org", "Lab"
    runtime_config.reset_state_for_tests()
    await runtime_config.load_overrides()
    assert (settings.operator_contact, settings.instance_name) == ("ops@example.org", "Lab")
    # A value that differs is an override, and going back to the start value drops it.
    await client.put("/api/config", json={"instance_name": "Other"})
    assert runtime_config.overrides() == {"instance_name": "Other"}
    await client.put("/api/config", json={"instance_name": "Lab"})
    assert runtime_config.overrides() == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("body", [b'{"archive_rate_increase_interval": NaN}',
                                  b'{"archive_rate_per_minute": 1e999}',
                                  b'{"archive_rate_per_minute": -1e999}',
                                  b'{"archive_rate_per_minute": 1' + b'0' * 400 + b'}'])
async def test_a_number_that_is_not_finite_is_refused(client, body):
    """NaN was saved and the page failed to load, after a restart too; an
    infinite value failed with a 500."""
    r = await client.put("/api/config", content=body, headers={"Content-Type": "application/json"})
    assert r.status_code == 400
    assert runtime_config.overrides() == {}
    assert (await client.get("/api/config")).status_code == 200


@pytest.mark.asyncio
async def test_common_crawl_has_a_group_of_its_own_with_its_switch_first(client):
    """Its eleven lines were under the pace asked of archive.org, and the
    switch that makes them do anything was the last line of the page."""
    groups = {g["key"]: [s["key"] for s in g["settings"]] for g in (await client.get("/api/config")).json()["groups"]}
    cc = groups["commoncrawl"]
    assert cc[0] == "commoncrawl_enabled" and len(cc) == 12
    assert all(key.startswith("cc_") for key in cc[1:])
    assert not [key for keys in groups.values() if keys is not cc for key in keys if key.startswith(("cc_", "commoncrawl"))]


@pytest.mark.asyncio
async def test_index_retries_go_no_higher_than_they_act(client):
    """Offered up to 10, three at most change anything (routers/scan.py)."""
    assert (await client.put("/api/config", json={"archive_retry_count": 3})).status_code == 200
    assert (await client.put("/api/config", json={"archive_retry_count": 4})).status_code == 400
