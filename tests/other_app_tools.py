"""The tools of a pretend app beside Bambu-Run."""

PREFIX = "weather"


def outside_now() -> dict:
    """Temperature outside right now."""
    return {"temperature": 21.5}


def broken() -> dict:
    """Always fails."""
    raise RuntimeError("password=hunter2")


READ = [outside_now, broken]
