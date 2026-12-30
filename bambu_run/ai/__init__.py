"""What AI apps can see and do: the tools, the MCP address, and the chat page."""


class ToolError(Exception):
    """A tool can't do what was asked. The message is for the AI, so say what to do instead."""


class ServiceError(Exception):
    """An AI service can't be used. The message is for the user."""
