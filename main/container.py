from layers.config import Settings
from layers.security import InputSanitizer, Validator, PIIDetector
from .Agent_Graph import Research


class Platform:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.research = Research()
        self.sanitizer = InputSanitizer()
        self.validator = Validator()
        self.pii = PIIDetector()
        # self.router = Router(settings)
        # self.graphs = {
        #     "coding":   coding_agent,      # har ek object ek baar bana hua
        #     "research": research_agent,
        #     "writing":  writing_agent,
        #     "chat":     chat_agent,
        # }
    async def aclose(self):
        pass