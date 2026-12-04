"""Test subpackage.

Also puts ``src/`` on ``sys.path`` so the documented command
``python -m unittest discover -s tests -p 'test_*.py'`` works from a source
checkout without an editable install (this project uses the src layout).
"""

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
while os.path.dirname(_HERE) != _HERE and not os.path.isdir(os.path.join(_HERE, "src")):
    _HERE = os.path.dirname(_HERE)
_SRC = os.path.join(_HERE, "src")
if os.path.isdir(_SRC) and _SRC not in sys.path:
    sys.path.insert(0, _SRC)
