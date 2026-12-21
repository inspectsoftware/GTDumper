import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gtdumper.alerts.discord_bot import CODE, INFO, LEAKS, STATUS, chunk_lines, code_block, event_channel


def ev(severity, category, title="t"):
    return {"severity": severity, "category": category, "title": title}


assert event_channel(ev("LEAK", "PRE_RELEASE_ITEM")) == LEAKS
assert event_channel(ev("FEATURE", "GAMEDATA")) is None
assert event_channel(ev("UPDATE", "SERVER", "server_data.php `meta` Token Rotated")) is None
assert event_channel(ev("FEATURE", "BINARY")) == CODE
assert event_channel(ev("CRITICAL", "STORE_RELEASE")) == INFO
assert event_channel(ev("CRITICAL", "SERVER", "Maintenance started")) == STATUS
assert event_channel(ev("INFO", "WOTD")) == STATUS

block, truncated = code_block("diff", "+a\n" * 2000, 500)
assert truncated and len(block) <= 500 and block.startswith("```diff\n") and block.endswith("\n```")
block, truncated = code_block("diff", "has ``` fence", 500)
assert not truncated and block.count("```") == 2

chunks = chunk_lines([f"+ #{i} item" for i in range(400)], 300)
assert all(sum(len(l) + 1 for l in c) <= 300 for c in chunks)
assert sum(len(c) for c in chunks) == 400
print("PASS: discord feed routing and formatting")
