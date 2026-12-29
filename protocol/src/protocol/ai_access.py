"""Review warnings for a protocol's ``aiAccess`` section.

A warning names a gap in how a study confirms (or fails to confirm) that a
condition did or did not use AI. It is an advisory for the researcher; it never
blocks a protocol and never claims that non-use was verified.
"""

# AI-use routes that IDE telemetry is not expected to observe. Task 8 replaces
# this with the measured result and a citation comment.
UNVERIFIED_ROUTES: tuple[str, ...] = (
    "text pasted from a chatbot",
    "text retyped from another screen",
    "agents that keep no log",
)

# Where UNVERIFIED_ROUTES comes from. "design" means the routes follow from what
# the capture is built to observe, with no measurement behind them; Task 8 sets
# "calibration" once a calibration run backs the list. Only the exact value
# "calibration" may be worded as a measured result.
UNVERIFIED_ROUTES_SOURCE: str = "design"

# Channels that can confirm non-use (verification), and means that prevent use
# in the first place (enforcement). Anything else rests on self-report or on
# telemetry that misses the routes above.
_CONFIRMING_VERIFICATION = frozenset({"screen-recording", "proctor"})
_PREVENTING_ENFORCEMENT = frozenset(
    {"locked-environment", "screen-recording", "proctor"}
)


def _warning(
    code: str,
    message: str,
    suggestions: list[str],
    *,
    condition: str | None = None,
    routes: list[str] | None = None,
) -> dict:
    return {
        "code": code,
        "condition": condition,
        "message": message,
        "unverifiableRoutes": routes or [],
        "suggestions": suggestions,
    }


def _channels(policy: dict, field: str) -> set[str] | None:
    """The channel names in ``policy[field]``; None unless a list of strings."""
    value = policy.get(field)
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return set(value)
    return None


def _unverifiable(policy: object) -> bool:
    """True for a well-formed policy that disallows AI with no way to confirm."""
    if not isinstance(policy, dict) or policy.get("aiAllowed") is not False:
        return False
    verification = _channels(policy, "verification")
    enforcement = _channels(policy, "enforcement")
    if verification is None or enforcement is None:
        return False
    return not (_CONFIRMING_VERIFICATION & verification) and not (
        _PREVENTING_ENFORCEMENT & enforcement
    )


def _screen_recorded(protocol: dict) -> bool:
    """StudyGaze records the study, and with it always a video of the screen."""
    instruments = protocol.get("instruments")
    return bool(isinstance(instruments, dict) and instruments.get("recorders"))


def _unverifiable_message(name: str) -> str:
    routes = ", ".join(UNVERIFIED_ROUTES)
    head = f"Nothing planned for “{name}” can show that nobody used AI. "
    if UNVERIFIED_ROUTES_SOURCE == "calibration":
        return (
            head + f"In StudyLoop’s calibration, the editor recording missed: {routes}."
        )
    return head + f"StudyLoop’s editor recording isn’t made to see: {routes}."


def ai_access_warnings(protocol: dict) -> list[dict]:
    """Review warnings for ``protocol``; empty when nothing needs attention.

    ``protocol`` may be an unvalidated draft. Malformed ``aiAccess`` content is
    skipped without a warning or an exception: schema validation reports it.
    """
    if not isinstance(protocol, dict):
        return []
    ai_access = protocol.get("aiAccess")
    if ai_access is None or ai_access == {}:
        if not protocol.get("controlConditions") or _screen_recorded(protocol):
            return []
        return [
            _warning(
                "ai-access-undeclared",
                "This protocol has a condition without AI, but it doesn’t say "
                "which AI tools each condition may use or how that is checked.",
                ["Fill in the AI rules before recruiting."],
            )
        ]
    if not isinstance(ai_access, dict):
        return []

    warnings = []
    conditions = ai_access.get("conditions")
    for name, policy in (conditions if isinstance(conditions, dict) else {}).items():
        if _unverifiable(policy) and not _screen_recorded(protocol):
            warnings.append(
                _warning(
                    "ai-access-unverifiable",
                    _unverifiable_message(str(name)),
                    [
                        "Lock the environment or record the screen for this condition.",
                        "Analyse everyone in the condition they were given.",
                    ],
                    condition=str(name),
                    routes=list(UNVERIFIED_ROUTES),
                )
            )

    strategy = ai_access.get("deviationStrategy")
    if (
        isinstance(strategy, str)
        and strategy != "itt"
        and ai_access.get("sensitivityAnalysis") is not True
    ):
        warnings.append(
            _warning(
                "deviation-without-sensitivity",
                "What happens to the data of someone who breaks the rules can "
                "change the result, and nothing planned shows by how much.",
                ["Also analyse everyone in the condition they were given."],
            )
        )
    return warnings
