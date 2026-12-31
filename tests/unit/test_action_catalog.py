import pytest

from lco.ai.catalog import ActionAliasResolver, ActionCapabilityCatalog, ActionPromptBuilder


def test_catalog_schema_and_prompt() -> None:
    catalog = ActionCapabilityCatalog()
    assert catalog.version == "lco.actions.v1"
    assert set(catalog.actions) == {"create_folder", "open_data_folder", "run_diagnostics", "show_status", "export_report"}
    assert "create_folder" in ActionPromptBuilder(catalog).build("inspect")
    assert catalog.as_dict()["version"] == catalog.version


def test_explicit_alias_and_unknown_block() -> None:
    resolver = ActionAliasResolver()
    assert resolver.resolve("get_status") == "show_status"
    with pytest.raises(ValueError):
        resolver.resolve("unknown")
