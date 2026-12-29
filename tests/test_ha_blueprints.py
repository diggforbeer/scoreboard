"""The Home Assistant blueprints in ``docs/`` must send text the board accepts."""

import re
from pathlib import Path

from scoreboard.alerts import TEXT_CHARS, clean_text, parse_message

BLUEPRINTS = Path(__file__).parent.parent / "docs" / "home-assistant"


def test_print_name_cleanup_leaves_only_drawable_text():
    source = (BLUEPRINTS / "bambu_print_alerts.yaml").read_text()
    pattern = re.search(r'regex_replace\("(.+?)", " "\)', source).group(1)
    name = "Gridfinity_Battery_(AAA) [v2] ~ é.3mf".upper()

    cleaned = clean_text(re.sub(pattern, " ", name))[:22].rstrip()

    assert set(cleaned) <= TEXT_CHARS
    assert parse_message({"profile": "success", "text": cleaned}).text == cleaned
    # Nothing the board can draw is thrown away.
    assert re.sub(pattern, " ", "".join(sorted(TEXT_CHARS))) == "".join(sorted(TEXT_CHARS))
