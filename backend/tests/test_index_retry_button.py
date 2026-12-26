"""The button that reads the index again after a failure.

The server does not ask archive.org again for a minute or two and answers at
once with the same failure. The button said nothing of it: pressed meanwhile,
it showed an index that fails every time."""
import pytest

from tests.node_page import needs_node, page

_BODY = """
const set = [], was = global.setInterval;
page.win.__btn = {textContent: page.run("t('Try reading the index again')"), disabled: false, isConnected: true};
page.run(`(function () {
  window.__now = 1000000; window.__ticks = [];
  const realNow = Date.now, realSet = setInterval;
  Date.now = () => window.__now;
  setInterval = (f) => { window.__ticks.push(f); return 1; };
  try { _retryCountdown(window.__btn, SECONDS);
    window.__out = [[window.__btn.textContent, window.__btn.disabled]];
    for (const at of [18000, 60001]) { window.__now = 1000000 + at; window.__ticks.forEach(f => f());
      window.__out.push([window.__btn.textContent, window.__btn.disabled]); }
  } finally { Date.now = realNow; setInterval = realSet; }
})()`);
out = page.win.__out;
"""


@needs_node
@pytest.mark.parametrize("lang, label, wait", [
    ("en", "Try reading the index again", "Try again in {} s"),
    ("fr", "Réessayer de lire l'index", "Réessayer dans {} s"),
])
def test_it_counts_down_then_works_again(lang, label, wait):
    assert page(_BODY.replace("SECONDS", "60"), lang=lang) == [
        [wait.format(60), True], [wait.format(42), True], [label, False]]


@needs_node
def test_it_works_at_once_when_the_server_gives_no_wait():
    assert page(_BODY.replace("SECONDS", "0"))[0] == ["Try reading the index again", False]
