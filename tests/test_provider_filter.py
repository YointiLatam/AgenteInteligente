from app.integrations.settings import IntegrationsSettings
from app.tools.registry import build_default_registry


def _names(**settings):
    registry = build_default_registry(settings=IntegrationsSettings(_env_file=None, **settings))
    return {tool.name for tool in registry.tools()}


def test_x_is_off_by_default_and_instagram_is_on():
    names = _names()

    assert "instagram_publish_photo" in names and "meta_publish_page_post" in names
    assert not any(name.startswith("x_") for name in names)


def test_x_can_be_turned_back_on_by_configuration():
    names = _names(enabled_providers="meta,x")

    assert "x_publish_post" in names and "whatsapp_send_message" not in names


def test_tools_without_a_provider_are_always_available():
    assert "get_order_status" in _names(enabled_providers="")
