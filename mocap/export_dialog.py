"""One save sheet for the settings that only affect the FBX file: name, folder, coordinate space."""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QButtonGroup, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QVBoxLayout)

from . import theme

SPACES = (('global', 'Global', 'Keeps the path through space. May drift on long clips.'),
          ('camera', 'Camera', 'Relative to the camera. Depth may jitter.'))
SPACE_ICONS = {'global': 'globe', 'camera': 'camera'}


def caption(text, name='muted'):
    widget = QLabel(text)
    widget.setObjectName(name)
    widget.setWordWrap(True)
    return widget


class ExportDialog(QDialog):
    def __init__(self, parent, default, space, summary):
        super().__init__(parent)
        self.setWindowTitle('Save as FBX')
        self.setFixedWidth(420)
        theme.dark_caption(self)
        self.folder = Path(default).parent
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(10)
        title = caption('Save as FBX', 'sheet')
        title.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(title)
        details = caption(summary, 'sub')
        details.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(details)
        layout.addSpacing(4)

        self.name = QLineEdit(Path(default).name)
        self.name.setAccessibleName('File name')
        self.name.setToolTip('File name')
        self.name.addAction(theme.icon('doc', theme.TEXT_3), QLineEdit.ActionPosition.LeadingPosition)
        layout.addWidget(self.name)

        field = QFrame()
        field.setObjectName('field')
        row = QHBoxLayout(field)
        row.setContentsMargins(12, 4, 5, 4)
        row.setSpacing(10)
        folder_icon = QLabel()
        folder_icon.setPixmap(theme.icon('folder', theme.TEXT_3).pixmap(16, 16))
        row.addWidget(folder_icon)
        self.folder_label = QLabel()
        self.folder_label.setObjectName('muted')
        row.addWidget(self.folder_label, 1)
        change = QPushButton('Change')
        change.setObjectName('mini')
        change.setToolTip('Choose the folder')
        change.clicked.connect(self._choose_folder)
        row.addWidget(change)
        layout.addWidget(field)
        self._show_folder()

        segment = QFrame()
        segment.setObjectName('segment')
        choices = QHBoxLayout(segment)
        choices.setContentsMargins(2, 2, 2, 2)
        choices.setSpacing(0)
        self.group = QButtonGroup(self)
        self.spaces = {}
        for value, title_text, _ in SPACES:
            choice = QPushButton(title_text)
            choice.setObjectName('seg')
            choice.setCheckable(True)
            choice.setIcon(theme.icon(SPACE_ICONS[value], theme.TEXT_2))
            choice.setToolTip(f'Coordinate space: {title_text}')
            choice.setChecked(value == space)
            self.group.addButton(choice)
            self.spaces[value] = choice
            choices.addWidget(choice)
        if not any(choice.isChecked() for choice in self.spaces.values()):
            self.spaces['global'].setChecked(True)
        layout.addSpacing(4)
        layout.addWidget(segment)
        self.description = caption('', 'sub')
        layout.addWidget(self.description)
        self.group.buttonToggled.connect(lambda *_: self._show_space())
        self._show_space()

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        cancel = QPushButton('Cancel')
        cancel.clicked.connect(self.reject)
        save = QPushButton('Save')
        save.setObjectName('primary')
        save.setDefault(True)
        save.clicked.connect(self.accept)
        for widget in (cancel, save):
            buttons.addWidget(widget, 1)
        layout.addSpacing(6)
        layout.addLayout(buttons)
        self.name.setFocus()
        self.name.selectAll()

    def _show_folder(self):
        text = str(self.folder)
        self.folder_label.setToolTip(text)
        self.folder_label.setText(self.folder_label.fontMetrics().elidedText(text, Qt.TextElideMode.ElideMiddle, 260))

    def _show_space(self):
        self.description.setText(next(text for value, _, text in SPACES if self.spaces[value].isChecked()))

    def _choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, 'Folder', str(self.folder))
        if folder:
            self.folder = Path(folder)
            self._show_folder()

    def path(self):
        name = self.name.text().strip()
        return self.folder / (name if name.lower().endswith('.fbx') else name + '.fbx')

    def space(self):
        return next(value for value, choice in self.spaces.items() if choice.isChecked())

    def accept(self):
        if not self.name.text().strip():
            self.name.setFocus()
            return
        if self.path().exists():
            answer = QMessageBox.question(self, 'Overwrite file', f'Overwrite {self.path().name}?')
            if answer != QMessageBox.StandardButton.Yes:
                return
        super().accept()
