import sys

from core.updates import activate_wheels

activate_wheels()

from core.main import main

if __name__ == "__main__":
    sys.exit(main())
