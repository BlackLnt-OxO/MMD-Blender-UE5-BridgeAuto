"""Qt palette, local SVGs and shared workbench components."""
from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
from .core import resource_root


def icon(name):
    return G.QIcon(str(resource_root()/'assets'/f'desk-{name}.svg'))


def panel(name, title):
    widget = W.QFrame()
    widget.setObjectName('deskPanel')
    fields = W.QFormLayout(widget)
    fields.setContentsMargins(18,14,18,16)
    fields.setSpacing(12)
    fields.setFieldGrowthPolicy(W.QFormLayout.AllNonFixedFieldsGrow)
    heading = W.QHBoxLayout()
    image = W.QLabel()
    image.setPixmap(icon(name).pixmap(19,19))
    heading.addWidget(image)
    caption = W.QLabel(title)
    caption.setObjectName('panelTitle')
    heading.addWidget(caption)
    heading.addStretch()
    fields.addRow(heading)
    return widget, fields, heading


def dialog_heading(layout, text, symbol):
    layout.setContentsMargins(18,16,18,16)
    layout.setSpacing(10)
    row = W.QHBoxLayout()
    image = W.QLabel()
    image.setPixmap(icon(symbol).pixmap(20,20))
    row.addWidget(image)
    title = W.QLabel(text)
    title.setObjectName('panelTitle')
    row.addWidget(title,1)
    layout.addLayout(row)


def install_theme(app):
    app.setStyle("Fusion")
    palette = app.palette()
    for role,color in ((G.QPalette.Window,'#17191E'),(G.QPalette.Base,'#242831'),
                       (G.QPalette.Button,'#2B313D'),(G.QPalette.WindowText,'#EDF1F7'),
                       (G.QPalette.Text,'#EDF1F7'),(G.QPalette.ButtonText,'#EDF1F7'),
                       (G.QPalette.Highlight,'#39C6E8'),(G.QPalette.HighlightedText,'#10232C'),
                       (G.QPalette.AlternateBase,'#25262a'),(G.QPalette.ToolTipBase,'#2B313D'),
                       (G.QPalette.ToolTipText,'#EDF1F7'),(G.QPalette.PlaceholderText,'#A1ABBC'),
                       (G.QPalette.Link,'#c5c8d2'),(G.QPalette.Light,'#53565f'),
                       (G.QPalette.Mid,'#363E4D'),(G.QPalette.Dark,'#17191E')):
        palette.setColor(role,G.QColor(color))
    for role in (G.QPalette.WindowText,G.QPalette.Text,G.QPalette.ButtonText):
        palette.setColor(G.QPalette.Disabled,role,G.QColor('#858891'))
    app.setPalette(palette)
    app.setStyleSheet("""
        QWidget { background:#17191E; color:#EDF1F7; font-family:'Microsoft YaHei UI'; font-size:13px; }
        QWidget#appShell,QWidget#appHeader { background:#1D2027; }
        QLabel#appBrand { background:transparent; font-size:18px; font-weight:600; }
        QWidget#operationArea { background:#17191E; border:1px solid #2B313D; border-radius:12px; }
        QWidget#operationActions { background:#17191E; }
        QWidget:disabled { color:#858891; }
        QDialog,QMessageBox,QFileDialog,QInputDialog { background:#17191E; }
        QToolTip,QLabel#appTooltip { background:#2B313D; color:#EDF1F7; border:1px solid #53565f; border-radius:10px; padding:10px 14px; }
        QLabel#pageTitle { font-size:23px; font-weight:600; padding-bottom:4px; }
        QLineEdit,QComboBox,QSpinBox,QDoubleSpinBox,QPlainTextEdit { background:#242831; border:1px solid #363E4D; padding:8px; border-radius:6px; selection-background-color:#39C6E8; selection-color:#10232C; }
        QLineEdit:focus,QComboBox:focus,QSpinBox:focus,QDoubleSpinBox:focus,QPlainTextEdit:focus { border-color:#39C6E8; }
        QComboBox { padding-right:32px; }
        QComboBox::drop-down { subcontrol-origin:border; subcontrol-position:top right; width:28px; border:0; }
        QComboBox::down-arrow { image:url("__ASSETS__/chevron-down.svg"); width:12px; height:8px; }
        QComboBox QAbstractItemView { background:#242831; color:#EDF1F7; border:1px solid #53565f; border-radius:8px; padding:6px; outline:0; selection-background-color:#444750; selection-color:#ffffff; }
        QComboBox QAbstractItemView::item { min-height:32px; padding:4px 12px; border-radius:4px; }
        QComboBox QAbstractItemView::item:hover { background:#373940; }
        QComboBox QAbstractItemView::item:selected { background:#444750; color:#ffffff; }
        QSpinBox,QDoubleSpinBox { padding-right:24px; }
        QSpinBox::up-button,QDoubleSpinBox::up-button { subcontrol-origin:border; subcontrol-position:top right; width:22px; border-left:1px solid #363E4D; }
        QSpinBox::down-button,QDoubleSpinBox::down-button { subcontrol-origin:border; subcontrol-position:bottom right; width:22px; border-left:1px solid #363E4D; }
        QSpinBox::up-arrow,QDoubleSpinBox::up-arrow { image:url("__ASSETS__/chevron-up.svg"); width:12px; height:8px; }
        QSpinBox::down-arrow,QDoubleSpinBox::down-arrow { image:url("__ASSETS__/chevron-down.svg"); width:12px; height:8px; }
        QPushButton { background:#2B313D; border:1px solid #404958; border-radius:6px; padding:8px 13px; }
        QPushButton:hover { background:#3b3d44; border-color:#7e818d; }
        QPushButton:disabled { background:#242831; border-color:#2B313D; color:#858891; }
        QPushButton:focus { border-color:#39C6E8; }
        QPushButton:default { background:#39C6E8; color:#10232C; border-color:#39C6E8; }
        QToolButton { background:#2B313D; border:1px solid #363E4D; border-radius:5px; padding:6px; }
        QToolButton:hover { background:#3b3d44; border-color:#7e818d; }
        QCheckBox,QRadioButton { spacing:8px; }
        QCheckBox::indicator { width:16px; height:16px; border:1px solid #686b75; border-radius:4px; background:#242831; }
        QCheckBox::indicator:hover { border-color:#39C6E8; }
        QCheckBox::indicator:checked { background:#39C6E8; border-color:#39C6E8; image:url("__ASSETS__/check.svg"); }
        QCheckBox::indicator:indeterminate { background:#92959f; }
        QCheckBox::indicator:disabled { border-color:#363E4D; background:#2B313D; }
        QRadioButton::indicator { width:16px; height:16px; border:1px solid #686b75; border-radius:9px; background:#242831; }
        QRadioButton::indicator:checked { background:#39C6E8; border:4px solid #53565f; width:10px; height:10px; }
        QAbstractItemView { background:#242831; alternate-background-color:#25262a; border:1px solid #363E4D; border-radius:6px; selection-background-color:#444750; selection-color:#ffffff; outline:0; }
        QAbstractItemView::item { padding:6px; }
        QAbstractItemView::item:selected { background:#444750; color:#ffffff; }
        QAbstractItemView::item:hover { background:#373940; }
        QHeaderView::section { background:#2B313D; color:#B6C2D0; border:0; border-right:1px solid #363E4D; border-bottom:1px solid #363E4D; padding:8px; }
        QTableCornerButton::section { background:#2B313D; border:1px solid #363E4D; }
        QGroupBox { border:1px solid #363E4D; border-radius:6px; margin-top:12px; padding:12px; }
        QGroupBox::title { subcontrol-origin:margin; left:12px; padding:0 5px; color:#B6C2D0; }
        QMenu { background:#242831; border:1px solid #53565f; border-radius:8px; padding:6px; }
        QMenu::item { padding:8px 24px; border-radius:4px; }
        QMenu::item:selected { background:#444750; }
        QMenu::separator { height:1px; background:#363E4D; margin:5px 8px; }
        QProgressBar { border:1px solid #363E4D; border-radius:5px; background:#242831; text-align:center; min-height:18px; }
        QProgressBar::chunk { background:#219EC2; border-radius:4px; }
        QPushButton#primary { background:#39C6E8; border-color:#39C6E8; color:#10232C; font-weight:600; }
        QPushButton#primary:hover { background:#68D8F2; border-color:#68D8F2; }
        QPushButton#primary:disabled { background:#4c4e57; border-color:#5b5e68; color:#B6C2D0; }
        QPushButton#workflow[emphasis="true"] { background:#39C6E8; border-color:#39C6E8; color:#10232C; font-weight:600; }
        QPushButton#workflow[emphasis="true"]:hover { background:#68D8F2; border-color:#68D8F2; }
        QPushButton#workflow[emphasis="true"]:disabled { background:#373940; border-color:#404958; color:#92959e; }
        QListWidget#navigation { background:#1D2027; border:0; border-radius:0; padding:8px; outline:0; }
        QListWidget#navigation::item { border-radius:6px; padding:6px 10px; margin:3px 0; color:#B6C2D0; }
        QListWidget#navigation::item:hover { background:#33353c; }
        QListWidget#navigation::item:selected { background:#19394A; color:#39C6E8; }
        QWidget#navigationGroup { background:#1D2027; }
        QLabel#taskPhase { color:#39C6E8; background:#19394A; border-radius:5px; padding:5px 10px; }
        QLabel#navigationGroupTitle { background:transparent; color:#A1ABBC; font-size:12px; }
        QFrame#navigationDivider { background:#363E4D; border:0; min-height:1px; max-height:1px; }
        QToolButton#sectionToggle { text-align:left; background:#1D2027; border:1px solid #363E4D; border-radius:6px; padding:10px; font-weight:600; }
        QToolButton#sectionToggle:hover { border-color:#7e818d; }
        QTabWidget::pane { border:0; }
        QTabBar::tab { padding:10px 24px; background:#1D2027; } QTabBar::tab:selected { background:#19394A; }
        QScrollArea { border:0; }
        QScrollBar:vertical { background:transparent; width:6px; margin:0; }
        QScrollBar::handle:vertical { background:#737782; border-radius:3px; min-height:30px; }
        QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical { height:0; }
        QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical { background:none; }
        QScrollBar:horizontal { background:#17191E; height:10px; margin:0; }
        QScrollBar::handle:horizontal { background:#404958; border-radius:4px; min-width:30px; }
        QScrollBar::add-line:horizontal,QScrollBar::sub-line:horizontal { width:0; }
        QScrollBar::add-page:horizontal,QScrollBar::sub-page:horizontal { background:none; }
        QSplitter::handle { background:#363E4D; }
        QFrame#deskPanel { background:#1D2027; border:1px solid #303744; border-radius:12px; }
        QFrame#deskPanel QWidget[panelBody="true"], QLabel, QCheckBox { background:transparent; }
        QLabel#panelTitle { font-size:15px; font-weight:600; color:#EDF1F7; }
        QLabel#secondary, QLabel#scopeText { color:#A1ABBC; }
        QLabel#scopeText { font-size:13px; }
        QPushButton#projectNav { border:0; color:#CDD8E5; background:#242831; padding:7px 14px; }
        QPushButton#projectNav:hover { color:#39C6E8; }
        QPushButton:checked { color:#5CDBFF; background:#19394A; border:1px solid #299ABB; }
        QPushButton:focus,QToolButton:focus { border:1px solid #39C6E8; }
        QPushButton#danger { color:#FF959A; border:1px solid #82414B; background:#381F29; }
        QPushButton#danger:hover { background:#582A33; }
        QLabel#checkSummary { background:#1D2027; border-radius:8px; padding:12px; color:#B6C2D0; }
        QTreeWidget, QTableWidget, QListWidget { background:#1D2027; border:1px solid #363E4D; border-radius:8px; }
        QTreeWidget::item, QListWidget::item { padding:5px; }
        QHeaderView::section { background:#242831; color:#B6C2D0; padding:6px; border:0; }
        QDialog { background:#17191E; }
        QDialog QGroupBox { border:1px solid #363E4D; padding:14px 8px 8px; margin-top:10px; border-radius:9px; }
        QDialog QGroupBox::title { subcontrol-origin:margin; color:#8EDFF4; left:12px; }
        QDialogButtonBox QPushButton:default { background:#39C6E8; color:#10232C; }
        QWidget#operationActions { border-top:1px solid #303744; }
    """.replace('__ASSETS__',(resource_root()/'assets').as_posix()))
