"""Engine registry. To add an engine: subclass base.Engine and list it here."""
from .base import Delivery, Engine
from .chatterbox import Chatterbox
from .kokoro import Kokoro
from .pocket import Pocket
from .supertonic import Supertonic

ENGINES: dict[str, type[Engine]] = {e.id: e for e in (Kokoro, Supertonic, Pocket, Chatterbox)}
