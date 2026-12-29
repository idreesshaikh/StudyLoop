"""A test double for the language model behind the design conversation.

The conversation asks a model for three things: to note what a message says, to fill in
the parts the researcher left open, and to word the reply
(:mod:`middleware.design_dialogue`). :class:`Model` answers each from a script.
:func:`plausible` hears a whole plan while there is none, and nothing new after that.
"""

from __future__ import annotations

import json
import urllib.error

from middleware import assistant, design_dialogue

#: What a message can say, in the form :func:`design_dialogue.understand` returns.
HEARD = {
    "goal": "Does an AI assistant change how long developers take to finish "
    "maintenance tasks?",
    "conditions": ["ai-assisted", "unassisted"],
    "comparison": "same people",
    "who": "Professional developers",
    "people": 12,
    "minutes": 60,
    "tasks": [
        {
            "title": "Billing module",
            "description": "Fix two reported bugs in the billing module of a service.",
            "minutes": 20,
        },
        {
            "title": "Booking module",
            "description": "Fix two reported bugs in the booking module of a service.",
            "minutes": 20,
        },
    ],
    "measures": ["E1", "S8"],
    "title": "AI assistance on maintenance tasks",
    "search": "developers trust AI code assistants",
}

#: What the model fills in where nobody decided.
SUGGESTED = {
    "title": "AI assistance on maintenance tasks",
    "researchQuestions": [
        "Do developers finish maintenance tasks faster with an AI assistant than "
        "without one?"
    ],
    "conditions": ["ai-assisted", "unassisted"],
    "participantDescription": "Professional developers",
    "tasks": HEARD["tasks"],
    "measures": {"ids": ["E1"], "questions": []},
}


def job(body: dict) -> str:
    """Which of the three things a request asks for."""
    system = body["messages"][0]["content"]
    if system in (design_dialogue._UNDERSTAND, design_dialogue._FOR_ONE):
        return "understand"
    return "suggest" if system == design_dialogue._SUGGEST else "say"


class Model(assistant.ChatProvider):
    """Answers in order from ``hears`` and ``says``, repeating the last of each. An
    exception in either is raised, a function gets the prompt, and a text is sent as
    it is."""

    def __init__(self, hears=(), says=("Noted.",), suggests=None):
        super().__init__("test-key", post=self._post, stream=self._stream)
        self.hears = [hears] if isinstance(hears, dict) else list(hears) or [{}]
        self.says = [says] if isinstance(says, str) else list(says)
        self.suggests = SUGGESTED if suggests is None else suggests
        self.bodies: list[dict] = []

    def asked(self, name: str) -> list[str]:
        """The prompts of one job, in order."""
        return [
            body["messages"][-1]["content"] for body in self.bodies if job(body) == name
        ]

    def _answer(self, body: dict) -> str:
        self.bodies.append(body)
        name = job(body)
        if name == "suggest":
            return json.dumps(
                {
                    part: {"value": value, "why": "It fits what you said."}
                    for part, value in self.suggests.items()
                }
            )
        script = self.hears if name == "understand" else self.says
        reply = script[min(len(self.asked(name)), len(script)) - 1]
        if isinstance(reply, Exception):
            raise reply
        if callable(reply):
            reply = reply(body["messages"][-1]["content"])
        return reply if isinstance(reply, str) else json.dumps(reply)

    def _post(self, url, body, headers):
        return {"choices": [{"message": {"content": self._answer(body)}}]}

    def _stream(self, url, body, headers):
        text = self._answer(body)
        yield from (text[i : i + 7] for i in range(0, len(text), 7))


def plausible(**changes) -> Model:
    """Hears a whole plan, with ``changes``, in a study that has none yet."""

    def hears(prompt: str) -> dict:
        return {**HEARD, **changes} if "Still open: goal" in prompt else {}

    return Model([hears], "Here is a plan to react to.")


def outage() -> Model:
    """A configured provider that fails on every call."""
    return Model([TimeoutError("simulated provider outage")])


def rejected_key() -> Model:
    """A configured provider that refuses the credential."""
    refused = urllib.error.HTTPError(
        "https://example.invalid", 401, "Unauthorized", {}, None
    )
    return Model([refused])
