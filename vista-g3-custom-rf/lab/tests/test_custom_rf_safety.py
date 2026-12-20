import ast
import inspect
from pathlib import Path

import pytest

import v1lab.custom_rf as custom_rf
from v1lab.custom_rf.interlock import (
    DENY_NO_TX_BACKEND,
    REQUESTED_MAX_TX_POWER_MW,
    REQUESTED_POWER_LABEL,
    REQUESTED_STOCK_POWER_LEVEL,
    REQUESTED_TEST_MODE,
    request_transmit,
)


_ALLOWED_IMPORT_ROOTS = {
    "__future__",
    "dataclasses",
    "math",
    "numpy",
    "struct",
    "zlib",
}
_FORBIDDEN_NAME_FRAGMENTS = (
    "socket",
    "serial",
    "usb",
    "soapy",
    "gnuradio",
    "hackrf",
    "sink",
    "backend",
)
_FORBIDDEN_PATH_MARKERS = (
    "/dev",
    "/proc/",
    "/sys/",
)


def _source_files(package_dir: Path) -> list[Path]:
    return sorted(path for path in package_dir.rglob("*.py") if path.is_file())


def _call_name(node: ast.Call) -> str:
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return ""


def _assert_package_is_offline(package_dir: Path) -> None:
    """Enforce the package's reviewable offline-only source policy."""
    for source_path in _source_files(package_dir):
        tree = ast.parse(source_path.read_text(encoding="utf-8"), filename=str(source_path))
        imported_roots = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported_roots.update(alias.name.split(".", 1)[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                imported_roots.add(node.module.split(".", 1)[0])
            elif isinstance(node, ast.Call) and _call_name(node) in {
                "__import__",
                "import_module",
            }:
                raise AssertionError(f"dynamic import in {source_path}")
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                normalized = node.value.lower().replace("\\", "/")
                if any(marker in normalized for marker in _FORBIDDEN_PATH_MARKERS):
                    raise AssertionError(f"device path in {source_path}")

        assert imported_roots <= _ALLOWED_IMPORT_ROOTS, (
            f"prohibited import roots in {source_path}: "
            f"{sorted(imported_roots - _ALLOWED_IMPORT_ROOTS)}"
        )
        defined_names = {
            node.name.lower()
            for node in ast.walk(tree)
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        }
        assert not any(
            fragment in defined_name
            for defined_name in defined_names
            for fragment in _FORBIDDEN_NAME_FRAGMENTS
        ), f"prohibited device/backend definition in {source_path}"


def test_tx_interlock_always_denies_without_examining_request():
    requests = (
        ((), {}),
        ((object(),), {}),
        ((), {"samples": [1 + 2j], "frequency_hz": 5_800_000_000}),
    )
    for args, kwargs in requests:
        decision = request_transmit(*args, **kwargs)
        assert decision.allowed is False
        assert decision.reason == DENY_NO_TX_BACKEND


def test_requested_faraday_beacon_ceiling_is_data_only_and_still_denied():
    assert REQUESTED_MAX_TX_POWER_MW == 25.0
    assert REQUESTED_STOCK_POWER_LEVEL == 1
    assert REQUESTED_POWER_LABEL == "nominal-25mW-unverified"
    assert REQUESTED_TEST_MODE == "faraday-room-one-shot-beacon"
    for requested_power_mw in (0.1, 25.0, 25.1):
        decision = request_transmit(
            purpose=REQUESTED_TEST_MODE,
            requested_power_mw=requested_power_mw,
            sample_count=1,
        )
        assert decision.allowed is False
        assert decision.reason == DENY_NO_TX_BACKEND


def test_public_api_exposes_no_sink_or_backend():
    public_callables = {
        name.lower()
        for name in custom_rf.__all__
        if callable(getattr(custom_rf, name))
    }
    assert not any("sink" in name or "backend" in name for name in public_callables)
    assert not any(name.startswith(("send", "write", "open")) for name in public_callables)


def test_package_descendants_follow_offline_only_source_policy():
    package_dir = Path(inspect.getfile(custom_rf)).parent
    _assert_package_is_offline(package_dir)


@pytest.mark.parametrize(
    ("source", "message"),
    (
        (
            'def load_transport():\n    return __import__("socket")\n',
            "dynamic import",
        ),
        (
            'DEVICE = "/dev/ttyUSB0"\n',
            "device path",
        ),
        (
            'import socket\nclass Transport:\n    pass\n',
            "prohibited import roots",
        ),
    ),
)
def test_nested_backend_negative_fixtures_are_rejected(tmp_path, source, message):
    package_dir = tmp_path / "package"
    nested_dir = package_dir / "plugins" / "radio"
    nested_dir.mkdir(parents=True)
    (nested_dir / "backend.py").write_text(source, encoding="utf-8")

    with pytest.raises(AssertionError, match=message):
        _assert_package_is_offline(package_dir)
