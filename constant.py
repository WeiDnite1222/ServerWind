from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    import tomli as tomllib


_pyproject_path = Path(__file__).resolve().with_name("pyproject.toml")
with _pyproject_path.open("rb") as _pyproject_file:
    PROJECT_VERSION = tomllib.load(_pyproject_file)["project"]["version"]

WHEEL_PLUGIN_API_VERSION = "0.0.4"