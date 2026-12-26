"""Scripted offline demonstration of the Keystone practice API."""
import argparse
import asyncio
import json
from dataclasses import asdict

from keystone.practice.visual import practice

ANSWERS = {
    "text": ("fill", "PEAR"),
    "choice": ("choose", 2),
    "slider": ("slide", 6),
    "rotation": ("rotate", 3),
}


class Scripted:
    async def propose(self, kind: str, png: bytes) -> str:
        operation, value = ANSWERS[kind]
        return json.dumps({"do": operation, "value": value})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("kind", choices=ANSWERS)
    parser.add_argument("--authorize-mock", action="store_true")
    args = parser.parse_args()
    result = asyncio.run(practice(args.kind, Scripted(), authorized=args.authorize_mock))
    print(json.dumps(asdict(result)))
    raise SystemExit({"verified": 0, "denied": 2, "handoff": 3}[result.status])
