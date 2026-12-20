"""Small A2A 0.3 agent with no dependency on CostraMesh."""

import socket
from contextlib import contextmanager
from threading import Thread
from time import monotonic, sleep

import uvicorn
from a2a.server.agent_execution import AgentExecutor
from a2a.server.apps import A2AStarletteApplication
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.tasks import InMemoryTaskStore
from a2a.types import AgentCapabilities, AgentCard, AgentSkill
from a2a.utils import new_agent_text_message


class Reviewer(AgentExecutor):
    def __init__(self):
        self.received: list[str] = []

    async def execute(self, context, event_queue):
        text = context.get_user_input()
        self.received.append(text)
        missing = [
            word
            for word in ("date", "location", "contact")
            if word not in text.casefold()
        ]
        reply = (
            "Please include " + ", ".join(missing) + "."
            if missing
            else "Ready to publish. Date, location and contact are included."
        )
        await event_queue.enqueue_event(
            new_agent_text_message(reply, context_id=context.context_id)
        )

    async def cancel(self, context, event_queue):
        raise NotImplementedError("This agent returns a single immediate message.")


@contextmanager
def serve():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}/"
        agent = Reviewer()
        card = AgentCard(
            name="Notice reviewer",
            description="Checks community notices for required fields",
            url=url,
            version="1.0",
            capabilities=AgentCapabilities(),
            default_input_modes=["text/plain"],
            default_output_modes=["text/plain"],
            skills=[
                AgentSkill(
                    id="review",
                    name="Review",
                    description="Check date, location and contact labels",
                    tags=["editing"],
                )
            ],
        )
        handler = DefaultRequestHandler(
            agent_executor=agent, task_store=InMemoryTaskStore()
        )
        app = A2AStarletteApplication(agent_card=card, http_handler=handler).build()
        server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = monotonic() + 10
            while not server.started:
                if not thread.is_alive() or monotonic() > deadline:
                    raise RuntimeError("Reviewer failed to start")
                sleep(0.02)
            yield url, agent
        finally:
            server.should_exit = True
            thread.join(5)
