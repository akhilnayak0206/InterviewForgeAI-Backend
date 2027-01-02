"""Small helpers shared by the tests."""

import json


def events(response) -> list[dict]:
    """The events of a streamed reply, in order."""
    assert response.status_code == 200, response.text
    return [
        json.loads(line.removeprefix("data: "))
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]


class FakeProvider:
    """Streams a fixed chat reply and remembers what it was asked."""

    def __init__(self, *tokens: str, error: Exception | None = None):
        self.tokens, self.error, self.messages = tokens, error, []

    async def stream(self, messages):
        self.messages = messages
        for token in self.tokens:
            yield token
        if self.error:
            raise self.error
