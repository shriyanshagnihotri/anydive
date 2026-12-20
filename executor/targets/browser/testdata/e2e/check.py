"""Check the recorded dom readback of the form-fill run (A-4 acceptance)."""

import json
import sys


def walk(nodes):
    for n in nodes:
        yield n
        yield from walk(n.get("children", []))


def main(path: str) -> int:
    with open(path, encoding="utf-8") as f:
        raw = f.read()
    if "never-read-back-pw" in raw.replace('"text": "never-read-back-pw"', "").replace(
        '"text":"never-read-back-pw"', ""
    ):
        print("FAIL: the password appears outside the text command that typed it")
        return 1
    readback = None
    for line in raw.splitlines():
        msg = json.loads(line)
        m = msg.get("msg", msg)
        if m.get("type") == "readback" and m["body"]["id"] == "i2":
            readback = m["body"]
    if readback is None:
        print("FAIL: no dom readback for i2")
        return 1
    nodes = list(walk(readback["payload"]["nodes"]))
    by_ref = {n.get("ref"): n for n in nodes}
    want = {
        "#confirmation": "Order confirmed",
        "#summary-name": "Ada Lovelace",
        "#summary-email": "ada@example.test",
        "#summary-plan": "Pro",
        "#summary-quantity": "2",
        "#summary-contact": "phone",
        "#summary-newsletter": "yes",
        "#summary-notes": "Ring after six",
    }
    got = {r: by_ref.get(r, {}).get("name") for r in want}
    bad = {r: n for r, n in got.items() if n != want[r]}
    if bad:
        print(f"FAIL: unexpected confirmation values {bad}")
        return 1
    b = by_ref["#confirmation"]["bounds"]
    if not (b["width"] > 0 and b["height"] > 0 and b["x"] >= 0 and b["y"] >= 0):
        print(f"FAIL: confirmation bounds {b}")
        return 1
    ref = by_ref.get("#confirmation-id", {}).get("name", "")
    print(f"PASS form filled over the wire; confirmation {ref} read back through dom")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
