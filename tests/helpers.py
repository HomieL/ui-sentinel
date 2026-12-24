"""Small builders so tests can create snapshots in one line."""

from ui_sentinel.models import Box, ElementSnapshot

DEFAULT_STYLES = {"color": "rgb(0, 0, 0)", "background-color": "rgba(0, 0, 0, 0)", "font-size": "16px"}


def element(key, box=(0, 0, 100, 20), text="", visible=True, styles=None, attributes=None, truncated=False, tag="div",
            parent=None):
    return ElementSnapshot(
        key=key,
        tag=tag,
        own_text=text,
        box=Box(*box),
        visible=visible,
        styles=dict(DEFAULT_STYLES if styles is None else styles),
        attributes=dict(attributes or {}),
        is_truncated=truncated,
        parent_key=parent,
    )
