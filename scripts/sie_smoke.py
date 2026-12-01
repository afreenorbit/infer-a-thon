"""Phase 0 smoke test: can we reach SIE and do the four calls Heisenhound needs?

    python scripts/sie_smoke.py            # uses SIE_API_KEY or SIE_BASE_URL from env/.env
"""

from __future__ import annotations

import sys
import time

from heisenhound import config
from heisenhound.config import Settings


def main() -> int:
    s = Settings.from_env()
    if not s.has_sie:
        print("No SIE_API_KEY / SIE_BASE_URL set - nothing to smoke-test.")
        return 1
    from sie_sdk import SIEClient
    from sie_sdk.types import Item

    client = SIEClient(base_url=s.sie_base_url or None, api_key=s.sie_api_key or None, timeout_s=900)
    names = {m.get("name") for m in client.list_models()}
    print(f"{len(names)} models available")
    for m in (config.EXTRACT_MODEL, config.CLASSIFY_MODEL, config.EMBED_MODEL, config.RERANK_MODEL):
        print(f"  {'OK ' if m in names else 'MISSING'} {m}")

    log = ("FAILED distributed/tests/test_steal.py::test_steal_twice - "
           "asyncio.exceptions.TimeoutError: Test timeout after 30s.")
    t = time.time()
    r = client.extract(config.EXTRACT_MODEL, Item(text=log), labels=config.FACT_LABELS)
    print("extract", f"{time.time()-t:.1f}s", [(e["label"], e["text"], round(e["score"], 2)) for e in r["entities"]])

    t = time.time()
    r = client.extract(config.CLASSIFY_MODEL, Item(text=log), labels=list(config.CAUSE_LABELS.values()))
    top = sorted(r["classifications"], key=lambda c: -c["score"])[:3]
    print("classify", f"{time.time()-t:.1f}s", [(config.DESCRIPTION_TO_CAUSE.get(c["label"]), round(c["score"], 2)) for c in top])

    t = time.time()
    r = client.encode(config.EMBED_MODEL, [Item(text=log), Item(text="port already in use")])
    print("encode", f"{time.time()-t:.1f}s", r[0]["dense"].shape)

    t = time.time()
    r = client.score(config.RERANK_MODEL, Item(text="test timeout"),
                     [Item(id="0", text="increase gen_cluster timeout"), Item(id="1", text="docs typo")])
    print("score", f"{time.time()-t:.1f}s", [(x["item_id"], round(x["score"], 3)) for x in r["scores"]])
    return 0


if __name__ == "__main__":
    sys.exit(main())
