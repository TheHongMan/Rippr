"""Entry point for PyInstaller builds (see Rippr.spec). Run from source with
`python -m rippr`."""

import sys

from rippr.main import main

if __name__ == "__main__":
    sys.exit(main())
