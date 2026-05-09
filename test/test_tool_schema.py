import unittest
from pathlib import Path

from domain.domain import Tool, ToolCallContext
from infrstructure.config import ToolConfig
from tools import console_tools
from tools import file_tools
from tools.tool_manager import ToolManager
from tools.tool_schema import build_tool_from_callable, map_annotation_to_tool_type, parse_tool_docstring


def sample_tool(path: str, limit: int = 10, enabled: bool = False, note: str | None = None):
    """Summarize a file for the service.
    Args:
        path: File path to inspect.
        limit: Maximum number of lines to include.
        enabled: Whether the feature is enabled.
        note: Optional note attached to the request.
    """
class ToolSchemaTests(unittest.TestCase):
    def test_map_annotation_to_tool_type_handles_common_python_types(self):
        self.assertEqual(map_annotation_to_tool_type(str), 'string')
        self.assertEqual(map_annotation_to_tool_type(Path), 'string')
        self.assertEqual(map_annotation_to_tool_type(int), 'integer')
        self.assertEqual(map_annotation_to_tool_type(float), 'number')
        self.assertEqual(map_annotation_to_tool_type(bool), 'boolean')
        self.assertEqual(map_annotation_to_tool_type(list[str]), 'array')
        self.assertEqual(map_annotation_to_tool_type(dict[str, str]), 'object')
    def test_parse_tool_docstring_extracts_summary_and_parameter_descriptions(self):
        summary, param_descriptions = parse_tool_docstring(sample_tool)
        self.assertEqual(summary, 'Summarize a file for the service.')
        self.assertEqual(param_descriptions['path'], 'File path to inspect.')
        self.assertEqual(param_descriptions['limit'], 'Maximum number of lines to include.')
        self.assertEqual(param_descriptions['enabled'], 'Whether the feature is enabled.')
        self.assertEqual(param_descriptions['note'], 'Optional note attached to the request.')
    def test_build_tool_from_callable_uses_signature_defaults_for_required_flags(self):
        tool = build_tool_from_callable(sample_tool)
        self.assertIsInstance(tool, Tool)
        self.assertEqual(tool.name, 'sample_tool')
        self.assertEqual(tool.description, 'Summarize a file for the service.')
        self.assertEqual(
            [(parameter.name, parameter.type, parameter.required) for parameter in tool.parameters],
            [
                ('path', 'string', True),
                ('limit', 'integer', False),
                ('enabled', 'boolean', False),
                ('note', 'string', False),
            ]
        )
    def test_tool_manager_add_function_tool_can_build_schema_automatically(self):
        manager = ToolManager(ToolConfig(enabled_tools=['read_file']))
        manager.add_function_tool(file_tools.read_file)
        binding = manager.function_tools['read_file']
        self.assertEqual(binding.definition.description, 'Read a file and return selected physical lines without trailing line endings.')
        self.assertEqual(
            [(parameter.name, parameter.type, parameter.required) for parameter in binding.definition.parameters],
            [
                ('path', 'string', True),
                ('start_line', 'integer', False),
                ('end_line', 'integer', False),
                ('encoding', 'string', False),
            ]
        )
        openai_tool_block = binding.definition.to_openai_tool_block()
        self.assertEqual(openai_tool_block['function']['name'], 'read_file')
        self.assertEqual(openai_tool_block['function']['parameters']['required'], ['path'])

    def test_tool_manager_injects_hidden_workspace_context(self):
        manager = ToolManager(ToolConfig(enabled_tools=['sample_tool']))

        def workspace_echo(path: str, *, _tool_call_context: ToolCallContext | None = None) -> str:
            return f'{_tool_call_context.workspace}:{path}'

        manager.add_function_tool(workspace_echo)

        result = manager.call_function_tool(
            'workspace_echo',
            {'path': 'a.txt'},
            tool_call_context=ToolCallContext(session_id='s1', workspace='workspace-root'),
        )

        self.assertEqual(result, 'workspace-root:a.txt')

    def test_build_tool_from_callable_supports_list_files(self):
        tool = build_tool_from_callable(file_tools.list_files)

        self.assertEqual(tool.name, 'list_files')
        self.assertEqual(tool.description, 'List files and directories under a directory in a deterministic order.')
        self.assertEqual(
            [(parameter.name, parameter.type, parameter.required) for parameter in tool.parameters],
            [
                ('path', 'string', True),
                ('recursive', 'boolean', False),
            ]
        )

    def test_internal_tool_call_context_parameter_is_hidden_from_generated_schema(self):
        read_file_tool = build_tool_from_callable(file_tools.read_file)
        execute_command_tool = build_tool_from_callable(console_tools.execute_command)

        self.assertEqual([parameter.name for parameter in read_file_tool.parameters], ['path', 'start_line', 'end_line', 'encoding'])
        self.assertEqual([parameter.name for parameter in execute_command_tool.parameters], ['command', 'shell', 'cwd', 'reason'])

    def test_console_tool_docstrings_are_schema_friendly(self):
        tool = build_tool_from_callable(console_tools.execute_command)

        self.assertEqual(tool.description, 'Start a command as a managed background process and return its metadata.')
        self.assertEqual(
            [(parameter.name, parameter.description, parameter.required) for parameter in tool.parameters],
            [
                ('command', 'Shell command to execute.', True),
                ('shell', 'Shell executable used to run the command.', False),
                ('cwd', 'Working directory for the new process. Defaults to the current directory.', False),
                ('reason', 'Optional human-readable reason for starting the command.', False),
            ]
        )


if __name__ == '__main__':
    unittest.main()
