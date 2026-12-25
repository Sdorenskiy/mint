"""Render untrusted Markdown without automatic image loads. Downloads stay intact."""


def safe_markdown(text):
    # Inline images and reference images both start with ![. Keep the link clickable.
    return text.replace("![", "&#33;[")
