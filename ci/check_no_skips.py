"""Run the unittest suite and fail if any test was skipped: a skipped test is a missing dependency in CI."""
import sys
import unittest

suite = unittest.defaultTestLoader.discover("tests")
result = unittest.TextTestRunner(verbosity=1).run(suite)
if result.skipped:
    print(f"\n{len(result.skipped)} tests were skipped (missing dependency?):", file=sys.stderr)
    for test, reason in result.skipped:
        print(f"  {test}: {reason}", file=sys.stderr)
    sys.exit(1)
sys.exit(0 if result.wasSuccessful() else 1)
