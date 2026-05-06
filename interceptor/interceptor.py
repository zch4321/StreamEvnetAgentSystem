from domain.events import SessionStartEvent, EventType
from domain.domain import Message
from infrstructure.config import SystemConfig
from infrstructure.event_bus import EventBus


def system_prompt_interceptor(event_bus:EventBus, system_config: SystemConfig):
    def interceptor(event: SessionStartEvent):
        messages = event.session.messages
        if not messages or messages[0].role != "system":
            working_dir = system_config.system_workspace
            file_name = system_config.system_prompt_file_name
            file_path = f"{working_dir}/{file_name}"
            try:
                with open(file_path, 'r') as f:
                    system_prompt = f.read()
            except Exception as e:
                system_prompt = "You are a helpful assistant."
                print(f"Failed to read system prompt file: {e}, using default prompt.")
            messages.insert(0, Message(role="system", content=system_prompt))
        return event

    event_bus.hook(EventType.session_start, interceptor, priority=100)
