from typing import Callable, Any, List, Dict, Optional

from infrstructure.config import ToolConfig
from domain.domain import Tool

class ToolBinding:
    def __init__(self, name:str, definition:Tool, handler:Callable[[Dict[str, Any]], Any]):
        self.name = name
        self.definition = definition
        self.handler = handler


class ToolManager:
    def __init__(self, config: ToolConfig):
        self.config = config
        self.function_tools: Dict[str, ToolBinding] = {}

    def add_function_tool(
            self,
            handler: Callable[[Dict[str, Any]], Any],
            tool: Tool
    ):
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

    def call_function_tool(self, tool_name, args: Dict[str, Any]):
        handler = self.function_tools[tool_name].handler
        return handler(**args)

def register_internal_tools():
    pass
