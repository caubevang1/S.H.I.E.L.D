"""Test-wide defaults.

Never let a developer's real repo-root .env (live API keys) leak into tests.
"""

import os

os.environ.setdefault("SHIELD_DISABLE_DOTENV", "1")
