"""No button of the settings page erases scans at one press.

- "Back to safe values" wrote every recommended value at once, without a
  question: a retention of 0 (keep for ever) went back to 14 days, and the
  scans older than that left at the next clean-up. It also wrote over the
  choices made in .env. Each line has its own Reset: the button is gone.
- "No limit" saved at the first press, beside Save: a click beside it kept
  every scan for ever, or read a domain whole for hours. It writes the value
  that means it into the field, and Save confirms it.
- "Run setup again" read as a restart of the server. Renamed "Open the
  wizard again", it was a second way to the two settings the wizard holds,
  the contact and the name, which are on this page: the button is gone.
"""
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
APP = (FRONTEND / "app.js").read_text(encoding="utf-8")
INDEX = (FRONTEND / "index.html").read_text(encoding="utf-8")


def test_there_is_no_button_that_writes_every_recommended_value():
    assert "configSafeValues" not in APP and "configSafeValues" not in INDEX
    assert "'config.safe'" not in APP and 'data-i18n="config.safe"' not in INDEX


def test_no_limit_fills_the_field_and_waits_for_save():
    draw = APP[APP.index("function _cfgDraw()"):]
    handler = draw[draw.index("querySelectorAll('.config-inf')"):]
    handler = handler[:handler.index("}));")]
    assert "_cfgSave" not in handler
    assert ".value = String(spec.infinite_at)" in handler and "_cfgRefreshRow(row)" in handler


def test_no_second_way_to_the_contact_and_the_name():
    page = INDEX[INDEX.index('<div id="view-config"'):INDEX.index('<div id="view-setup"')]
    assert "#/setup" not in page and "config.runsetup" not in page and "config.runsetup" not in APP
    assert 'id="config-groups"' in page      # where the two are, with every other setting
