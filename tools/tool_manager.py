import inspect
from typing import Callable, Any, List, Dict, Optional

from infrstructure.config import ToolConfig
from domain.domain import Tool, ToolCallContext
from tools.tool_schema import build_tool_from_callable


INTERNAL_TOOL_NAMES = [
    "read_file",
    "list_files",
    "patch_file",
    "insert_file",
    "delete_file",
    "execute_command",
    "read_process_output",
    "send_input_to_process",
    "terminate_process",
]


def available_internal_tool_names() -> List[str]:
    return list(INTERNAL_TOOL_NAMES)

class ToolBinding:
    def __init__(self, name:str, definition:Tool, handler:Callable[..., Any]):
        self.name = name
        self.definition = definition
        self.handler = handler
        self.accepts_tool_call_context = "_tool_call_context" in inspect.signature(handler).parameters


class ToolManager:
    def __init__(self, config: ToolConfig):
        self.config = config
        self.function_tools: Dict[str, ToolBinding] = {}

    def add_function_tool(
            self,
            handler: Callable[..., Any],
            tool: Optional[Tool] = None
    ):
        if tool is None:
            tool = build_tool_from_callable(handler)
        tool_name = tool.name
        self.function_tools[tool_name] = ToolBinding(tool_name, tool, handler)

    def list_tools(self, tool_names: Optional[List[str]] = None):
        tools:List[Tool] =  []
        if tool_names is None:
            tool_names = self.function_tools.keys()
        for tool_name in tool_names:
            tool = self.function_tools[tool_name].definition
            tools.append(tool)
        return tools

    def call_function_tool(
            self,
            tool_name: str,
            args: Dict[str, Any],
            tool_call_context: Optional[ToolCallContext] = None,
    ):
        binding = self.function_tools[tool_name]
        if binding.accepts_tool_call_context and tool_call_context is not None:
            return binding.handler(**args, _tool_call_context=tool_call_context)
        return binding.handler(**args)

def register_internal_tools(manager: Optional[ToolManager] = None, config: Optional[ToolConfig] = None) -> ToolManager:
    if manager is None:
        manager = ToolManager(config or ToolConfig())

    from tools import console_tools, file_tools

    for handler in (
        file_tools.read_file,
        file_tools.list_files,
        file_tools.patch_file,
        file_tools.insert_file,
        file_tools.delete_file,
        console_tools.execute_command,
        console_tools.read_process_output,
        console_tools.send_input_to_process,
        console_tools.terminate_process,
    ):
        manager.add_function_tool(handler)
    return manager
