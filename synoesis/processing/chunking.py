"""Chunking adapted to news: a short summary is a single chunk; long texts are split on
paragraph boundaries with a small overlap. Every chunk is prefixed by the title."""

from __future__ import annotations

VERSION = "c1"  # written on each passage: raise it when the cutting changes
SINGLE_CHUNK_MAX = 1200
TARGET = 1000
OVERLAP = 150


def chunk_document(title: str, body: str) -> list[str]:
    body = body.strip()
    if not body or body == title:
        return [title]
    if len(body) <= SINGLE_CHUNK_MAX:
        return [f"{title}\n{body}"]
    paragraphs = [p.strip() for p in body.split("\n") if p.strip()]
    chunks: list[str] = []
    current = ""
    for paragraph in paragraphs:
        while len(paragraph) > TARGET:  # very long paragraph: hard split
            head, paragraph = paragraph[:TARGET], paragraph[TARGET - OVERLAP :]
            if current:
                chunks.append(current)
                current = ""
            chunks.append(head)
        if current and len(current) + len(paragraph) + 1 > TARGET:
            chunks.append(current)
            current = current[-OVERLAP:] + "\n" + paragraph
        else:
            current = f"{current}\n{paragraph}" if current else paragraph
    if current:
        chunks.append(current)
    return [f"{title}\n{chunk}" for chunk in chunks]
