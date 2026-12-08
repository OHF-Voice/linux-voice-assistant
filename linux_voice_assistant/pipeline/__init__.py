"""
Voice pipelines of LVA: everything that belongs to a conversation with Home Assistant, from its start to its end.

``interface.py`` defines what the satellite uses of a pipeline. The variants, each a complete
pipeline in its own module:

- ``standard.py``: the standard pipeline, the one LVA uses.
- ``wake_word_verification.py``: wake word verification with the Voice support app (PR #549), placeholder.
- ``voice_incubator.py``: the voice incubator, placeholder.
"""

from .interface import MessageSender, VoicePipeline
from .standard import StandardPipeline

__all__ = ["MessageSender", "StandardPipeline", "VoicePipeline"]
