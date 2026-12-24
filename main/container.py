from layers.config import Settings
from layers.rout import Router 
from layers.security import InputSanitizer, Validator, PIIDetector

from .Agent_CODE import build_graph,CodeClass
from .Agent_Graph import Research


class Platform:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.research = Research()  # confirm Research.__init__ signature
        self.sanitizer = InputSanitizer()
        self.validator = Validator()
        self.pii = PIIDetector()
        self.router = Router(settings)
        self.graphs = {
            "coding": build_graph(CodeClass()),
            "research": self.research.builgGraph(),  # fix typo & call on instance if needed
        }

    async def aclose(self):
        for attr in ("router", "research"):
            client = getattr(self, attr, None)
            if client is not None and hasattr(client, "aclose"):
                await client.aclose()