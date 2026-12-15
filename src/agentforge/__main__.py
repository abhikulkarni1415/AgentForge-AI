"""Allow `python -m agentforge ...` when the `agentforge` script is not on PATH (common on Windows)."""

import sys

from .cli import main

sys.exit(main())
