import pytest

from app.main import IndexedMessage, MessageIndex, _tokenize


def test_tokenize_basic():
    assert _tokenize("Hello, World!") == ["hello", "world"]
    assert _tokenize("123 test") == ["123", "test"]


def test_search_ranks_and_filters():
    idx = MessageIndex()
    idx._messages = [  # noqa: SLF001 - internal preload for testing
        IndexedMessage(
            payload={
                "id": "1",
                "user_name": "Alice",
                "message": "Hello from Wonderland",
                "timestamp": "2023-01-01T00:00:00Z",
            },
            tokens=set(_tokenize("Alice Hello from Wonderland")),
        ),
        IndexedMessage(
            payload={
                "id": "2",
                "user_name": "Bob",
                "message": "Wonderland says hello again",
                "timestamp": "2023-02-01T00:00:00Z",
            },
            tokens=set(_tokenize("Bob Wonderland says hello again")),
        ),
    ]

    total, items = idx.search("wonderland hello", limit=5)
    assert total == 2
    assert items[0]["id"] == "2"  # newer message scores slightly higher
    assert items[1]["id"] == "1"

    total, items = idx.search("bob", limit=5)
    assert total == 1
    assert items[0]["id"] == "2"
