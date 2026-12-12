import importlib
import pkgutil

from app.integrations.settings import IntegrationsSettings, get_integrations_settings
from app.tools import catalog
from app.tools.audit import AuditSink, ToolStatus
from app.tools.base import BaseTool, ToolError, ToolErrorInfo, ToolResult
from app.tools.catalog.orders import GetOrderStatus, OrderRepository


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, BaseTool] = {}

    def register(self, tool: BaseTool) -> None:
        if tool.name in self._tools:
            raise ValueError(f"La herramienta '{tool.name}' ya está registrada")
        tool.declaration()  # falla al registrar, no en mitad de una conversación
        self._tools[tool.name] = tool

    def get(self, name: str) -> BaseTool | None:
        return self._tools.get(name)

    def tools(self) -> list[BaseTool]:
        return list(self._tools.values())

    def declarations(self) -> list[dict]:
        """Lista lista para `tools=[{"function_declarations": ...}]` de Gemini."""
        return [tool.declaration() for tool in self._tools.values()]

    async def call(self, name: str, args: dict, **options) -> ToolResult:
        tool = self.get(name)
        if tool is None:
            error = ToolError("unknown_tool", f"No existe la herramienta '{name}'")
            info = ToolErrorInfo(code=error.code, message=error.message)
            return ToolResult(status=ToolStatus.FAILED, error=info)
        return await tool.run(args, **options)


def build_default_registry(
    audit: AuditSink | None = None,
    settings: IntegrationsSettings | None = None,
    orders_repository: OrderRepository | None = None,
) -> ToolRegistry:
    """Registra todas las herramientas de `app/tools/catalog` (cada módulo expone `TOOLS`)."""
    enabled = {
        name.strip().lower()
        for name in (settings or get_integrations_settings()).enabled_providers.split(",")
    }
    registry = ToolRegistry()
    for module in pkgutil.iter_modules(catalog.__path__):
        for tool_class in importlib.import_module(f"{catalog.__name__}.{module.name}").TOOLS:
            if tool_class.provider is not None and tool_class.provider.value not in enabled:
                continue
            extra = {}
            if tool_class is GetOrderStatus and orders_repository is not None:
                extra["repository"] = orders_repository
            registry.register(tool_class(audit=audit, settings=settings, **extra))
    return registry
