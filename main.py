"""Compatibility entrypoint for the supplied Dockerfile."""

import asyncio

from bot_app.__main__ import main

if __name__ == "__main__":
    asyncio.run(main())
