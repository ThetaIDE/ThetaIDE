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
    from PyQt6.QtGui import QColor, QFontInfo
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication, QLabel, QPushButton
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    from frontend.app import Window
    from frontend.config_panel.controls import ParameterLabel, TitleLabel, _parameter_title
    from frontend.config_panel.sections.problems import mark_fields
    from frontend.settings import SettingsManager
    from frontend.theme import GREEK_THEMES, stylesheet
    from frontend.theme_gallery import ThemeCard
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

    def test_typography_preview_is_live_reversible_and_persisted(self):
        self.window.show_settings("appearance")
        toggle = self.window.settings_view.typography_preview_toggle
        parameter = ParameterLabel("learning_rate")
        parameter.setToolTip("Inherited from defaults.yaml")
        parameter.setParent(self.window)
        heading = _parameter_title("Methods")
        heading.setParent(self.window)
        title = TitleLabel("experiment_with_a_long_name_for_the_narrow_pane", self.window)
        title.setProperty("typographyRole", "document")
        group = TitleLabel("Group / nested", self.window)
        group.setProperty("typographyRole", "breadcrumb")
        for widget in (parameter, heading, title, group):
            widget.ensurePolished()
        self.assertFalse(toggle.isChecked())
        self.assertEqual(heading.font().pixelSize(), 23)
        standard_title_family = QFontInfo(title.font()).family()
        standard_parameter_family = QFontInfo(parameter.font()).family()

        QTest.keyClick(toggle, Qt.Key.Key_Space)
        self.assertTrue(SettingsManager(None).typography_preview)
        self.assertEqual(parameter.text(), "Learning rate")
        self.assertEqual(parameter.toolTip(), "learning_rate\nInherited from defaults.yaml")
        self.assertEqual(heading.font().pixelSize(), 16)
        self.assertEqual(QFontInfo(title.font()).family(), "Manrope")
        self.assertEqual(QFontInfo(group.font()).family(), "Manrope")
        self.assertEqual(QFontInfo(heading.font()).family(), "Manrope")
        self.assertEqual(QFontInfo(parameter.font()).family(), "IBM Plex Sans")
        self.assertEqual(QFontInfo(self.window.results_view.inspector.table.font()).family(), "JetBrains Mono")
        font_picker = self.window.settings_view.typography_font
        self.assertEqual(font_picker.itemText(0), "IBM Plex Sans (default)")
        self.assertEqual([font_picker.itemText(i) for i in range(1, 4)], ["IBM Plex Sans", "JetBrains Mono", "Manrope"])
        self.assertLess(title.minimumSizeHint().width(), title.sizeHint().width())
        self.assertEqual(group.font().pixelSize(), title.font().pixelSize())
        self.assertEqual(group.font().weight(), title.font().weight())
        self.assertEqual(group.palette().color(group.foregroundRole()), title.palette().color(title.foregroundRole()))
        self.assertFalse(group.elideTitle)
        self.assertTrue(self.window.config_tree.tree.compactTypography)
        self.assertTrue(self.window.results_view.inspector.table.comparisonTypography)

        parameter.setProperty("parameterIdentity", '["learning_rate"]')
        form = SimpleNamespace(container=self.window, problems=[
            {"path": ["learning_rate"], "message": "Enter a positive number."}
        ])
        mark_fields(form)
        self.assertEqual(parameter.toolTip(), "learning_rate\nEnter a positive number.")
        form.problems.clear()
        mark_fields(form)
        self.assertEqual(parameter.toolTip(), "learning_rate\nInherited from defaults.yaml")

        self.switch_to_another_theme()
        self.window.set_zoom(1.25, persist=False)
        self.assertEqual(heading.font().pixelSize(), 20)
        self.assertEqual(parameter.text(), "Learning rate")

        QTest.keyClick(toggle, Qt.Key.Key_Space)
        self.assertFalse(SettingsManager(None).typography_preview)
        self.assertEqual(parameter.text(), "learning_rate")
        self.assertEqual(parameter.toolTip(), "Inherited from defaults.yaml")
        self.assertEqual(heading.font().pixelSize(), 23)
        self.assertEqual(QFontInfo(title.font()).family(), standard_title_family)
        self.assertEqual(QFontInfo(parameter.font()).family(), standard_parameter_family)
        self.assertFalse(title.elideTitle)
        self.assertFalse(self.window.config_tree.tree.compactTypography)
        self.assertFalse(self.window.results_view.inspector.table.comparisonTypography)

    def test_typography_font_and_size_are_saved_per_style(self):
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
        self.assertEqual(group.font().pixelSize(), 23)

        QTest.keyClick(view.typography_preview_toggle, Qt.Key.Key_Space)
        self.assertEqual(group.font().family(), family)
        self.assertEqual(group.font().pixelSize(), 27)
        self.assertEqual(title.font().pixelSize(), 23)
        self.assertEqual(heading.font().pixelSize(), 16)
        self.assertEqual(SettingsManager(None).typography["breadcrumb"], {"family": family, "size": 27})

        role.setCurrentIndex(role.findData("section"))
        self.assertEqual(size.value(), 16)
        size.setValue(19)
        self.assertEqual(heading.font().pixelSize(), 19)
        self.assertEqual(group.font().pixelSize(), 27)
        self.window.set_zoom(1.25)
        self.assertEqual(group.font().pixelSize(), 34)
        self.assertEqual(heading.font().pixelSize(), 24)

        QTest.keyClick(view.typography_preview_toggle, Qt.Key.Key_Space)
        self.assertEqual(group.font().pixelSize(), 29)
        self.assertEqual(size.value(), 19)
        QTest.keyClick(view.typography_preview_toggle, Qt.Key.Key_Space)
        role.setCurrentIndex(role.findData("breadcrumb"))
        self.assertEqual(fonts.currentData(), family)
        self.assertEqual(size.value(), 27)

        reset = next(button for button in view.findChildren(QPushButton)
                     if button.text() == "Reset selected text style")
        reset.click()
        self.assertEqual(size.value(), 23)
        self.assertEqual(fonts.currentData(), "")
        self.assertEqual(group.font().pixelSize(), 29)
        self.assertEqual(heading.font().pixelSize(), 24)

    def test_view_menu_opens_gallery_with_greek_themes_first(self):
        self.window.show_settings("hotkeys")
        view_menu = next(action.menu() for action in self.window.menuBar().actions() if action.text() == "View")
        next(action for action in view_menu.actions() if action.text() == "Themes…").trigger()
        view = self.window.settings_view
        self.assertEqual(view.active_tab_id, "appearance")
        gallery = view.theme_gallery
        self.assertEqual([label.text() for label in gallery.findChildren(QLabel)],
                         ["Greek themes", "Other built-in themes"])
        self.assertEqual([card.name for card in gallery.findChildren(ThemeCard)][:len(GREEK_THEMES)],
                         list(GREEK_THEMES))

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
        self.assertEqual(gallery.findChildren(QLabel)[-1].text(), "Custom themes")
        [card] = [card for card in gallery.findChildren(ThemeCard) if card.name == theme["name"]]
        self.assertTrue(card.isChecked())
        self.assertEqual(card.accessibleName(), theme["name"])
        theme["colors"]["accent"] = "#123456"
        self.manager.commit(theme)
        self.assertEqual(card.colors["accent"], "#123456")
        self.assertTrue(card.isChecked())


if __name__ == "__main__":
    unittest.main()
