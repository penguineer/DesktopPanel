"""Utilities for changing paint order without changing widget layout order."""


def render_children_last(parent, *children):
    """Move child canvases to the end of their parent's draw sequence.

    Unlike remove_widget/add_widget, this preserves the widget's parent,
    layout position, Kivy children order, focus and touch dispatch order.
    Use for visual chrome that must be painted after scroll-view stencils.
    """
    for child in children:
        parent.canvas.remove(child.canvas)
        parent.canvas.add(child.canvas)
