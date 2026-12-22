"""Stable text keys for candidate and narration comparison."""

def key(text):
    return " ".join(str(text).casefold().split())
