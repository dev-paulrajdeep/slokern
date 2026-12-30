"""
Purpose: Enable `python -m slokern` invocation.
Owner: Rajdeep
"""

import sys

from slokern.cli.main import main

if __name__ == "__main__":
    sys.exit(main())
