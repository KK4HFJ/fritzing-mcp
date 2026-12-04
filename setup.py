# Only here to keep the repo's test scripts (run_tests.py, test_*.py beside server.py) out of the wheel.
# Everything else is in pyproject.toml.
from setuptools import setup
from setuptools.command.build_py import build_py


class BuildPy(build_py):
    def find_package_modules(self, package, package_dir):
        return [m for m in super().find_package_modules(package, package_dir)
                if m[1] != 'run_tests' and not m[1].startswith('test_')]


setup(cmdclass={'build_py': BuildPy})
