import sys
from pathlib import Path

# Lets the tests import "core" and "analysis" from the phishing/ folder.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
