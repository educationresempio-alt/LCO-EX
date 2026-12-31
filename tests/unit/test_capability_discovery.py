from unittest.mock import patch

from lco.providers import CapabilityDiscovery


def test_missing_clients_are_reported_without_secrets() -> None:
    with patch("lco.providers.discovery.shutil.which", return_value=None):
        report = CapabilityDiscovery("http://127.0.0.1:1").discover()
    assert all(not item.installed for item in report.tools)
    assert all("token" not in str(item).casefold() for item in report.as_dict().values())


def test_hardware_profile_is_available() -> None:
    profile = CapabilityDiscovery().discover().hardware
    assert profile.cpu_count > 0 and profile.platform
