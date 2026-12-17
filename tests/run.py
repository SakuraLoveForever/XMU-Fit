"""Run the public offline tests from any working directory.

Examples (from the repository root)
    python tests/run.py
    python tests/run.py test_booking test_desktop_bridge -v
"""
import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / 'tests'
IMPORT_PATHS = [str(TESTS), str(ROOT / 'backend'), str(ROOT)]

# Subprocess tests must resolve the same modules as this process.
sys.path[:0] = IMPORT_PATHS
os.environ['PYTHONPATH'] = os.pathsep.join(
    IMPORT_PATHS + [p for p in os.environ.get('PYTHONPATH', '').split(os.pathsep) if p]
)
os.chdir(ROOT)

# These private local tests require unpublished captures or replay helpers.
# Keep them available for explicit local runs while excluding them from the
# portable public suite, including when they exist in a developer checkout.
PRIVATE_TESTS = {
    'test_auto_integration', 'test_ocr_samples', 'test_ocr_process',
    'test_replay', 'test_replay_desktop',
}


if __name__ == '__main__':
    names = [p.stem for p in sorted(TESTS.glob('test_*.py')) if p.stem not in PRIVATE_TESTS]

    class PublicTests(unittest.TestProgram):
        def _do_discovery(self, argv, Loader=None):
            # unittest invokes discovery when module=None and no names were
            # supplied, even if defaultTest is set. Use our explicit public
            # module list so local private fixtures never enter this suite.
            self.testNames = names
            self.createTests()

    PublicTests(module=None)
