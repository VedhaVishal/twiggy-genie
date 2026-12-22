"""Repo-wide test setup.

psycopg's async mode can't run on Windows' default ProactorEventLoop, so local runs on
Windows use the selector loop. Vercel (Linux) is unaffected.
"""

import asyncio
import sys

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
