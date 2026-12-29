"""The names StudyCode had in study files and recordings before, so these still open."""

STUDYCODE = "studycode"
EARLIER = ("tern", "kite", "cognitive-overlay")


def source(name: str) -> str:
    """What sent an event, under its name today."""
    return STUDYCODE if name in EARLIER else name


def current(protocol: dict) -> dict:
    """The protocol with StudyCode under its name today."""
    instruments = protocol.get("instruments")
    if isinstance(instruments, dict):
        instruments = {source(name): value for name, value in instruments.items()}
        protocol = {**protocol, "instruments": instruments}
    capture = protocol.get("capture")
    if isinstance(capture, dict) and isinstance(capture.get("requiredProducers"), list):
        required = [source(name) for name in capture["requiredProducers"]]
        protocol = {**protocol, "capture": {**capture, "requiredProducers": required}}
    return protocol
