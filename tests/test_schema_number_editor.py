import pytest
from PyQt6.QtWidgets import QApplication, QLineEdit

from frontend.config_viewer import ConfigViewer


def test_schema_number_editor_preserves_precision_and_null():
    app = QApplication.instance() or QApplication([])
    viewer = ConfigViewer()
    values = []
    editor = viewer._schema_widget(None, {"type": "number"}, values.append)
    assert isinstance(editor, QLineEdit)
    assert editor.text() == ""
    editor.setText("1e-9")
    editor.editingFinished.emit()
    assert values == [1e-9]
    editor.setText("invalid")
    editor.editingFinished.emit()
    assert values == [1e-9]  # unreadable text never reaches the document
    assert editor.property("parameterInvalid")
    assert app is not None


@pytest.mark.parametrize("kind, text, expected", [("number", "2.5", 2.5), ("integer", "3", 3)])
def test_nullable_schema_numbers_clear_to_null(kind, text, expected):
    app = QApplication.instance() or QApplication([])
    viewer = ConfigViewer()
    values = []
    editor = viewer._schema_widget(1, {"type": [kind, "null"]}, values.append)
    assert isinstance(editor, QLineEdit)
    editor.setText(text)
    editor.editingFinished.emit()
    editor.clear()
    editor.editingFinished.emit()
    assert values == [expected, None]
    assert app is not None


def test_schema_number_editor_shows_the_documents_refusal():
    """The editor parses; the document asks the verifier and the field shows its answer."""
    from frontend.config_panel.document import EditResult
    from src.app.verifier.verify import value_problem
    app = QApplication.instance() or QApplication([])
    viewer = ConfigViewer()
    schema = {"type": "number", "minimum": 0, "maximum": 1}
    values = []

    def write(value):
        error = value_problem(value, schema)
        if not error:
            values.append(value)
        return EditResult(("x",), changed=not error, error=error)
    editor = viewer._schema_widget(0.5, schema, write)
    editor.setText("2")
    editor.editingFinished.emit()
    assert values == []
    assert editor.property("parameterInvalid") and "maximum" in editor.accessibleDescription()
    editor.setText("0.25")
    editor.editingFinished.emit()
    assert values == [0.25] and not editor.property("parameterInvalid")
    assert app is not None
