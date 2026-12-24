"""Monthly cost estimate from the checked-in table, data/idp-prices.yaml.

Each price names its source, the day it was read and whether it was confirmed
for the region in use. An item with no price is listed as unpriced and never
counted as zero.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from math import prod

import yaml

from .. import config

PRICES_FILE = config.DATA_DIR / "idp-prices.yaml"
OLD_AFTER_DAYS = 90


@lru_cache(maxsize=1)
def table() -> dict:
    return yaml.safe_load(PRICES_FILE.read_text(encoding="utf-8"))


@dataclass(frozen=True)
class Estimate:
    low_usd: float
    high_usd: float
    lines: tuple[str, ...]
    unpriced: tuple[str, ...]
    notes: tuple[str, ...]
    unconfirmed: bool

    def text(self) -> str:
        if self.low_usd == self.high_usd:
            total = f"about ${self.high_usd:.2f} a month"
        else:
            total = f"about ${self.low_usd:.2f} (idle) to ${self.high_usd:.2f} (always busy) a month"
        unsure = " It includes unconfirmed prices." if self.unconfirmed else ""
        out = [f"Estimated cost: {total}, before the unpriced items below.{unsure}"]
        out += [f"- {line}" for line in self.lines]
        out += [f"- Unpriced: {item}" for item in self.unpriced]
        return "\n".join(out + list(self.notes))


def estimate(cloud: str, capability: str, size: str, today: date | None = None) -> Estimate:
    data = table()
    workload = data["workloads"][cloud][capability]
    low = high = 0.0
    lines, read, unconfirmed = [], [], False
    for item in workload["common"] + workload[size]:
        price = data["prices"][item["price"]]
        cost = price["usd"] * prod(item["quantity"])
        high += cost
        low += 0 if item.get("only_when_busy") else cost
        read.append(price["read"])
        unconfirmed |= price["confidence"] != "confirmed"
        unsure = "" if price["confidence"] == "confirmed" else ", unconfirmed estimate"
        lines.append(f"{item['label']}: ${cost:.2f}{' when always busy' if item.get('only_when_busy') else ''}"
                     f" (${price['usd']:.9f}".rstrip("0") + f" per {price['unit']}{unsure}, "
                     f"{price['source']}, read {price['read']})")
    notes = ["List prices without free allowances, discounts or tax. This is not a bill or a cap."]
    if ((today or date.today()) - min(read)).days > OLD_AFTER_DAYS:
        notes.append(f"These prices are more than {OLD_AFTER_DAYS} days old and need to be read again.")
    return Estimate(round(low, 2), round(high, 2), tuple(lines), tuple(workload["unpriced"]), tuple(notes),
                    unconfirmed)
