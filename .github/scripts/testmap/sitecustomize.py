"""Starts the recorder in every Python process that finds this folder on PYTHONPATH (recorder.py)."""
import os

if os.environ.get("TESTMAP_DIR"):
    import sys

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    try:
        import recorder

        recorder.start()
    except Exception:  # a recording problem never fails a test
        pass
    finally:
        sys.path.remove(os.path.dirname(os.path.abspath(__file__)))
