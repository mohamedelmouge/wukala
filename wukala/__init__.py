"""wukala - a multi-agent scrum software company that runs on local models.

Agents mapped to Scrum roles (PO, Scrum Master, researcher, architect,
developers, reviewer, QA, DevOps) take a client idea and carry it through
research, planning, building, review and testing to a deliverable.

Runtime is standard library only: it talks to any OpenAI-compatible
endpoint (Ollama by default) over the local network, and the model used
per role is config-driven so a small model works today and a bigger one
drops in later by editing one JSON file.
"""

__version__ = "0.1.0"
