"""A plugin whose panel starts hidden, as a seldom-used plugin panel does."""
from src.app.api.desktop import Plugin, label


class SidePanelPlugin(Plugin):
    def activate(self, context):
        self.context = context
        self.panel = label("Side panel")
        context.add_sidebar_tab("side_panel", self.panel, "Side Panel", short_label="Side", visible=False)

    def deactivate(self):
        self.panel.deleteLater()
