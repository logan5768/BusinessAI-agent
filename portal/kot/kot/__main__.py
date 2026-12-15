import asyncio
import logging

from . import connectors
from .config import load
from .house import House
from .portal import Portal
from .worker import Kot


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = load()
    house = House(cfg.house)
    kot = Kot(Portal(cfg.portal_url, cfg.token), house, connectors.load(house.root / "secrets"), cfg.max_parallel)
    await kot.run_forever()


if __name__ == "__main__":
    asyncio.run(main())
