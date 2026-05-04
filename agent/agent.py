from typing import List

from client.litellm_client import LiteLLMClient
from config import AgentConfig
from domain import domain, events
from domain.domain import LLMRequest, Session


class Agent:
    session_id: str = None
    session: domain.Session

    def __init__(self, session_id: str,
                 session: domain.Session,
                 client: LiteLLMClient,
                 tools: List[domain.Tool],
                 agent_config: AgentConfig):
        self.session_id = session_id
        self.session = session
        self.config = agent_config
        self.running = False
        self.client = client
        self.tools = tools
        self.model = self.config.default_model

    def stop_running(self):
        pass

    async def prompt(self, user_input):
        if self.running:
            self.stop_running()

        self.session.messages.append(domain.Message(role="user", content=user_input))

        for i in range(self.config.max_step):
            request = LLMRequest(self.session.messages, self.tools, self.model)
            response = await self.client.generate(request)
