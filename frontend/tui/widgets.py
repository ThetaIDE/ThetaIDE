"""Small helpers shared by the views."""
from __future__ import annotations

from rich.style import Style
from rich.text import Span, Text
from textual.widgets import OptionList, Static
from textual.widgets.option_list import Option, OptionDoesNotExist


def set_text(widget: Static, content) -> None:
    """Show `content` in a fixed-size Static, skipping the repaint when it is what is already shown. Static's own
    update lays the whole screen out again, which is what made the Monitor's clock flicker."""
    key = (content.plain, str(content.style), repr(content.spans)) if isinstance(content, Text) else repr(content)
    if getattr(widget, "_shown_key", None) == key:
        return
    widget._shown_key = key
    widget.update(content, layout=False)


def without_colors(text: Text) -> Text:
    """`text` with its colours and dimming taken out, keeping bold, italic and underline: on a highlighted row
    it then takes the cursor's foreground, which the theme picks to read on the cursor's background."""
    def plain(style) -> Style:
        style = Style.parse(style) if isinstance(style, str) else style
        return Style(bold=style.bold, italic=style.italic, underline=style.underline)

    copy = text.copy()
    copy.style = plain(text.style)
    copy.spans = [Span(span.start, span.end, plain(span.style)) for span in text.spans]
    return copy


class LegibleHighlight(OptionList):
    """An OptionList whose highlighted option stays readable. Textual lays the cursor's background under a
    prompt's own colours, and those win over the cursor's foreground: a light cursor under cyan, yellow or dimmed
    text left it unreadable. The highlighted option shows its prompt without colours; the others keep theirs."""

    _plain: tuple[str, object] | None = None  # (option id, its own prompt) while that option is highlighted

    def plain_prompt(self, option: Option) -> object | None:
        """The option's prompt without colours, or None to leave it as it is. A list whose prompts are not plain
        Text (a grid, say) overrides this to build its own."""
        return without_colors(option.prompt) if isinstance(option.prompt, Text) else None

    def watch_highlighted(self, highlighted: int | None) -> None:
        if self._plain is not None:
            option_id, prompt = self._plain
            self._plain = None
            try:
                self.replace_option_prompt(option_id, prompt)
            except OptionDoesNotExist:
                pass  # the options were replaced (a new filter or run): nothing to restore
        if highlighted is not None and 0 <= highlighted < self.option_count:
            option = self.get_option_at_index(highlighted)
            plain = self.plain_prompt(option) if option.id is not None else None
            if plain is not None:
                self._plain = (option.id, option.prompt)
                self.replace_option_prompt(option.id, plain)
        super().watch_highlighted(highlighted)
