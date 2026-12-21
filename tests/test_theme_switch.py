"""Switching themes restyles the whole window immediately, not only icons and Settings.

Zoom puts the theme stylesheet on the main window itself, and a widget's own stylesheet
overrides the application's, so a theme change used to leave most of the window in the old
colors until restart.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ["QT_QPA_PLATFORM"] = "offscreen"

try:
    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QColor, QFont, QFontInfo
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication, QLabel, QLineEdit, QPushButton
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    from frontend.app import Window
    from frontend.config_panel.controls import ParameterLabel, TitleLabel, _parameter_title, configure_editor
    from frontend.config_panel.sections.problems import mark_fields
    from frontend.settings import SettingsManager
    from frontend.theme import GREEK_THEMES, stylesheet
    from frontend.theme_gallery import ThemeCard, ThemeStrip
    from frontend.tree_tools import group_heading_font
    HAS_PYQT6 = True
except ImportError:
    HAS_PYQT6 = False


@unittest.skipIf(not HAS_PYQT6, "PyQt6 not installed in current environment")
class TestThemeSwitchRestylesWindow(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.window = Window(Path(self.temp_dir.name))
        self.window.resize(1200, 800)
        self.window.show()
        app.processEvents()
        self.manager = self.window.theme_manager

    def tearDown(self):
        self.window.close()
        self.temp_dir.cleanup()

    def switch_to_another_theme(self):
        current = self.manager.active["name"]
        name = next(n for n in self.manager.themes() if n != current
                    and self.manager.themes()[n]["colors"]["panel"] != self.manager.active["colors"]["panel"])
        self.window.select_theme(self.manager.themes()[name])
        app.processEvents()
        return self.manager.themes()[name]

    def test_window_stylesheet_follows_the_new_theme(self):
        theme = self.switch_to_another_theme()
        self.assertEqual(self.window.styleSheet(), stylesheet(theme, zoom=self.manager.zoom))

    def test_panel_background_is_repainted_in_the_new_color(self):
        theme = self.switch_to_another_theme()
        panel = self.window.config_panel
        self.window.tabs.setCurrentWidget(panel)
        app.processEvents()
        corner = panel.grab().toImage().pixelColor(2, panel.height() - 3)
        self.assertEqual(corner.name(), QColor(theme["colors"]["panel"]).name())

    def test_zoom_after_a_theme_change_keeps_the_new_theme(self):
        theme = self.switch_to_another_theme()
        self.window.set_zoom(1.2, persist=False)
        app.processEvents()
        self.assertEqual(self.window.styleSheet(), stylesheet(theme, zoom=1.2))

    def choose_typography(self, key):
        card = self.window.settings_view.typography_gallery.cards[key]
        QTest.mouseClick(card, Qt.MouseButton.LeftButton)
        app.processEvents()
        self.assertTrue(card.isChecked())
        self.assertEqual(SettingsManager(None).typography_theme, key)

    def explorer_trees(self):
        return {"experiments": self.window.config_tree.tree, "workflows": self.window.workflows_panel.tree.tree,
                "results": self.window.results_view.explorer.tree, "discussion": self.window.discussion_panel.tree.tree}

    def test_typography_themes_restyle_the_window_live_and_persist(self):
        self.window.show_settings("appearance")
        cards = self.window.settings_view.typography_gallery.cards
        self.assertEqual(list(cards), ["theta", "editorial", "terminal"])
        parameter = ParameterLabel("learning_rate")
        parameter.setToolTip("Inherited from defaults.yaml")
        parameter.setParent(self.window)
        single_word = ParameterLabel("dueling")
        single_word.setParent(self.window)
        value = QLineEdit("0.0003", self.window)
        configure_editor(value)
        heading = _parameter_title("Methods")
        heading.setParent(self.window)
        title = TitleLabel("experiment_with_a_long_name_for_the_narrow_pane", self.window)
        title.setProperty("typographyRole", "document")
        group = TitleLabel("Group / nested", self.window)
        group.setProperty("typographyRole", "breadcrumb")
        for widget in (parameter, single_word, value, heading, title, group):
            widget.ensurePolished()
        table = self.window.results_view.inspector.table
        self.assertTrue(cards["theta"].isChecked())
        self.assertEqual(heading.font().pixelSize(), 23)
        standard_title_family = QFontInfo(title.font()).family()
        standard_parameter_family = QFontInfo(parameter.font()).family()
        standard_groups = {name: group_heading_font(tree) for name, tree in self.explorer_trees().items()}
        for font in standard_groups.values():
            self.assertEqual(font.weight(), QFont.Weight.Bold)
        rows = [self.window.config_tree.tree.topLevelItem(i) for i in range(self.window.config_tree.tree.topLevelItemCount())]
        self.assertTrue(any((row.data(0, Qt.ItemDataRole.UserRole) or {}).get("is_group") for row in rows))
        self.assertTrue(all(row.data(0, Qt.ItemDataRole.FontRole) is None for row in rows))  # The delegate chooses it

        self.choose_typography("editorial")
        self.assertEqual(parameter.text(), "Learning rate")
        self.assertEqual(parameter.toolTip(), "learning_rate\nInherited from defaults.yaml")
        self.assertEqual(heading.font().pixelSize(), 19)
        for widget in (title, group, heading):
            self.assertEqual(QFontInfo(widget.font()).family(), "Source Serif 4")
        self.assertEqual(title.font().weight(), 400)
        self.assertEqual(QFontInfo(parameter.font()).family(), "DM Sans")
        self.assertEqual(single_word.text(), "Dueling")
        self.assertEqual(QFontInfo(value.font()).family(), "JetBrains Mono")
        self.assertEqual(QFontInfo(table.font()).family(), "DM Sans")
        for name, tree in self.explorer_trees().items():
            self.assertTrue(tree.compactTypography, name)
            self.assertEqual(QFontInfo(tree.font()).family(), "DM Sans", name)
            font = group_heading_font(tree)
            self.assertEqual(QFontInfo(font).family(), "Source Serif 4", name)
            self.assertEqual((font.pixelSize(), font.weight()), (18, 500), name)
        font_picker = self.window.settings_view.typography_font
        self.assertEqual(font_picker.itemText(0), "DM Sans (default)")
        self.assertEqual([font_picker.itemText(i) for i in range(1, 7)],
                         ["DM Sans", "IBM Plex Sans", "JetBrains Mono", "Manrope", "Source Serif 4", "VT323"])
        self.assertLess(title.minimumSizeHint().width(), title.sizeHint().width())
        self.assertEqual(group.font().pixelSize(), title.font().pixelSize())
        self.assertEqual(group.font().weight(), title.font().weight())
        self.assertEqual(group.palette().color(group.foregroundRole()), title.palette().color(title.foregroundRole()))
        self.assertFalse(group.elideTitle)
        self.assertTrue(self.window.config_tree.tree.compactTypography)
        self.assertTrue(table.comparisonTypography)

        parameter.setProperty("parameterIdentity", '["learning_rate"]')
        form = SimpleNamespace(container=self.window, problems=[
            {"path": ["learning_rate"], "message": "Enter a positive number."}
        ])
        mark_fields(form)
        self.assertEqual(parameter.toolTip(), "learning_rate\nEnter a positive number.")
        form.problems.clear()
        mark_fields(form)
        self.assertEqual(parameter.toolTip(), "learning_rate\nInherited from defaults.yaml")

        self.choose_typography("terminal")
        self.assertFalse(cards["editorial"].isChecked())
        self.assertEqual(parameter.text(), "learning_rate")
        self.assertEqual(parameter.toolTip(), "Inherited from defaults.yaml")
        self.assertEqual(QFontInfo(title.font()).family(), "VT323")
        self.assertEqual(QFontInfo(heading.font()).family(), "VT323")
        self.assertEqual(QFontInfo(parameter.font()).family(), "JetBrains Mono")
        self.assertEqual(QFontInfo(table.font()).family(), "JetBrains Mono")
        self.assertEqual(heading.font().pixelSize(), 24)
        self.assertEqual(single_word.text(), "dueling")
        self.assertEqual(QFontInfo(group_heading_font(self.window.workflows_panel.tree.tree)).family(), "VT323")
        self.assertEqual(font_picker.itemText(0), "JetBrains Mono (default)")

        self.switch_to_another_theme()
        self.window.set_zoom(1.25)
        self.assertEqual(heading.font().pixelSize(), 30)
        self.assertEqual(QFontInfo(title.font()).family(), "VT323")

        self.choose_typography("theta")
        self.assertEqual(parameter.text(), "learning_rate")
        self.assertEqual(heading.font().pixelSize(), 29)
        self.assertEqual(QFontInfo(title.font()).family(), standard_title_family)
        self.assertEqual(QFontInfo(parameter.font()).family(), standard_parameter_family)
        self.assertFalse(title.elideTitle)
        self.assertFalse(self.window.config_tree.tree.compactTypography)
        self.assertFalse(table.comparisonTypography)
        # Theta's group headings return to its own, larger bold sans, at the new zoom.
        for name, tree in self.explorer_trees().items():
            font = group_heading_font(tree)
            self.assertEqual(QFontInfo(font).family(), QFontInfo(standard_groups[name]).family(), name)
            self.assertEqual(font.weight(), QFont.Weight.Bold, name)

    def test_typography_choices_are_saved_per_theme_and_style(self):
        self.window.show_settings("appearance")
        view = self.window.settings_view
        title = TitleLabel("Experiment name", self.window)
        group = TitleLabel("Group / nested", self.window)
        group.setProperty("typographyRole", "breadcrumb")
        heading = _parameter_title("Methods")
        heading.setParent(self.window)
        for widget in (title, group, heading):
            widget.ensurePolished()

        role, fonts, size = view.typography_role, view.typography_font, view.typography_size
        role.setCurrentIndex(role.findData("breadcrumb"))
        self.assertEqual(size.value(), 23)
        index = next(i for i in range(1, fonts.count()) if fonts.itemData(i) != group.font().family())
        family = fonts.itemData(index)
        fonts.setCurrentIndex(index)
        fonts.activated.emit(index)
        size.setValue(27)
        self.assertEqual(group.font().family(), family)
        self.assertEqual(group.font().pixelSize(), 27)
        self.assertEqual(title.font().pixelSize(), 23)
        self.assertEqual(heading.font().pixelSize(), 23)
        self.assertEqual(SettingsManager(None).typography["theta"]["breadcrumb"], {"family": family, "size": 27})

        self.choose_typography("editorial")
        self.assertEqual(group.font().pixelSize(), 26)
        self.assertEqual(QFontInfo(group.font()).family(), "Source Serif 4")
        self.assertEqual(size.value(), 26)
        self.assertEqual(fonts.currentData(), "")
        role.setCurrentIndex(role.findData("section"))
        self.assertEqual(size.value(), 19)
        size.setValue(21)
        self.assertEqual(heading.font().pixelSize(), 21)
        self.window.set_zoom(1.25)
        self.assertEqual(heading.font().pixelSize(), 26)
        self.assertEqual(group.font().pixelSize(), 32)

        self.choose_typography("theta")
        self.assertEqual(group.font().pixelSize(), 34)
        self.assertEqual(size.value(), 16)
        role.setCurrentIndex(role.findData("breadcrumb"))
        self.assertEqual(fonts.currentData(), family)
        self.assertEqual(size.value(), 27)

        reset = next(button for button in view.findChildren(QPushButton) if button.text() == "Reset theme")
        reset.click()
        self.assertEqual(size.value(), 23)
        self.assertEqual(fonts.currentData(), "")
        self.assertEqual(group.font().pixelSize(), 29)
        self.assertEqual(SettingsManager(None).typography["theta"], {})

        self.choose_typography("editorial")
        self.assertEqual(heading.font().pixelSize(), 26)
        reset.click()
        self.assertEqual(heading.font().pixelSize(), 24)
        self.assertEqual(SettingsManager(None).typography["editorial"], {})

    def test_view_menu_opens_gallery_with_scrollable_theme_rows(self):
        self.window.show_settings("hotkeys")
        view_menu = next(action.menu() for action in self.window.menuBar().actions() if action.text() == "View")
        next(action for action in view_menu.actions() if action.text() == "Themes…").trigger()
        view = self.window.settings_view
        self.assertEqual(view.active_tab_id, "appearance")
        gallery = view.theme_gallery
        self.assertFalse(gallery.findChildren(QLabel))
        basic, greek, other = gallery.findChildren(ThemeStrip)
        self.assertEqual([card.name for card in basic.findChildren(ThemeCard)], ["Theta Light", "Theta Dark"])
        self.assertEqual([card.name for card in greek.findChildren(ThemeCard)], list(GREEK_THEMES))
        self.assertTrue(all(card.image is not None for card in greek.findChildren(ThemeCard)))
        self.assertTrue(all(card.image is None for card in basic.findChildren(ThemeCard) + other.findChildren(ThemeCard)))
        self.assertIn("Dracula", [card.name for card in other.findChildren(ThemeCard)])
        app.processEvents()
        self.assertEqual(len({card.y() for card in other.findChildren(ThemeCard)}), 1)
        self.assertGreater(other.horizontalScrollBar().maximum(), 0)
        self.assertEqual(other.verticalScrollBar().maximum(), 0)

    def test_gallery_selection_applies_persists_and_follows_settings(self):
        self.window.show_settings("appearance")
        gallery = self.window.settings_view.theme_gallery
        cards = {card.name: card for card in gallery.findChildren(ThemeCard)}
        QTest.keyClick(cards["Apollo"], Qt.Key.Key_Space)
        self.assertEqual(self.manager.active, GREEK_THEMES["Apollo"])
        self.assertEqual(self.window.settings_manager.theme, "Apollo")
        self.assertIn('theme = "Apollo"', self.window.settings_manager.settings_path.read_text())
        self.assertTrue(cards["Apollo"].isChecked())
        self.window.settings_manager.set("appearance", "theme", "Nord")
        self.assertEqual([name for name, card in cards.items() if card.isChecked()], ["Nord"])

    def test_gallery_adds_and_refreshes_a_theme_saved_in_the_builder(self):
        self.window.show_settings("appearance")
        gallery = self.window.settings_view.theme_gallery
        theme = {"name": "Marble & Ink", "colors": dict(GREEK_THEMES["Athena"]["colors"])}
        self.manager.commit(theme)
        self.assertEqual(len(gallery.findChildren(ThemeStrip)), 4)
        [card] = [card for card in gallery.findChildren(ThemeCard) if card.name == theme["name"]]
        self.assertTrue(card.isChecked())
        self.assertEqual(card.accessibleName(), theme["name"])
        theme["colors"]["accent"] = "#123456"
        self.manager.commit(theme)
        self.assertEqual(card.colors["accent"], "#123456")
        self.assertTrue(card.isChecked())


if __name__ == "__main__":
    unittest.main()
