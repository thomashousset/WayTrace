"""A message at the foot of the screen lasts long enough to be read.

It went after two seconds whatever its length, and the timer of a previous
message cut the next one short: a second message shown 1.5 s after a first
one stayed half a second. The error line had the same defect over 8 s.

The page's own code runs under Node, on tests/fake_page.js, with a clock of
its own.
"""
import json

from tests.node_page import FRONTEND, PAGE, needs_node, run_node


def _shown_for(calls: str) -> dict:
    """calls: JavaScript run at given times; returns when the class went."""
    script = f"""
const timers = []; let now = 0;
const page = require({json.dumps(str(PAGE))}).load({json.dumps(str(FRONTEND / 'app.js'))}, {{}});
page.win.setTimeout = (f, ms) => {{ timers.push({{ at: now + (ms || 0), f }}); return timers.length; }};
page.win.clearTimeout = (id) => {{ if (id) timers[id - 1].f = null; }};
const gone = {{}};
const at = (ms) => {{ timers.sort((a, b) => a.at - b.at); while (timers.length && timers[0].at <= ms) {{ const t = timers.shift(); now = t.at; if (t.f) t.f(); }} now = ms; }};
const watch = (id, cls) => {{ const el = page.el(id); const rm = el.classList.remove.bind(el.classList);
  el.classList.remove = (c) => {{ if (c === cls && el.classList.contains(c)) gone[id] = now; rm(c); }}; }};
watch('toast', 'show'); watch('error-scope', 'visible');
{calls}
at(60000);
page.done(gone);
"""
    return run_node(script)


@needs_node
def test_a_long_message_stays_longer_than_a_short_one():
    long = "x" * 170
    out = _shown_for(f"page.run('showToast({json.dumps(long)})');")
    assert out["toast"] == 170 * 60


@needs_node
def test_a_message_is_not_cut_short_by_the_one_before():
    out = _shown_for("page.run(\"showToast('One')\"); at(1500); page.run(\"showToast('Two')\");")
    assert out["toast"] == 1500 + 2000


@needs_node
def test_an_error_is_not_cut_short_by_the_one_before():
    out = _shown_for("page.run(\"showError('error-scope', 'One')\"); at(7000); page.run(\"showError('error-scope', 'Two')\");")
    assert out["error-scope"] == 7000 + 8000
