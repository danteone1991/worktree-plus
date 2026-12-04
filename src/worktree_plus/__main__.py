"""``python -m worktree_plus`` entry point (same function as the ``wktree`` script)."""

import sys

from .wktree import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
