APP_STYLESHEET = """
QMainWindow {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                                stop:0 #f8fbf9,
                                stop:0.5 #eef6f3,
                                stop:1 #f6f2eb);
    color: #1f2a36;
    font-family: "Segoe UI Variable", "Microsoft YaHei UI", "PingFang SC";
    font-size: 13px;
}
QWidget#Panel {
    background: rgba(255, 255, 255, 0.86);
    border: 1px solid #d9e8e1;
    border-radius: 14px;
}
QGroupBox {
    border: 1px solid #d1e3db;
    border-radius: 12px;
    margin-top: 14px;
    background: rgba(255, 255, 255, 0.9);
    font-weight: 600;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 8px;
    color: #29424d;
}
QLabel#TitleLabel {
    font-size: 20px;
    font-weight: 700;
    color: #214f57;
}
QLabel#HintLabel {
    color: #557078;
}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {
    border: 1px solid #c8d9d1;
    border-radius: 8px;
    padding: 6px 8px;
    background: #ffffff;
    selection-background-color: #2f7d71;
}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {
    border: 1px solid #2f7d71;
}
QTabWidget::pane {
    border: 1px solid #d1e3db;
    border-radius: 12px;
    background: rgba(255, 255, 255, 0.7);
    margin-top: 8px;
}
QTabBar::tab {
    background: #deece7;
    color: #2b4850;
    border: 1px solid #c9ddd5;
    border-bottom: none;
    border-top-left-radius: 10px;
    border-top-right-radius: 10px;
    padding: 8px 14px;
    margin-right: 6px;
    font-weight: 600;
}
QTabBar::tab:selected {
    background: #f7fbfa;
    color: #214f57;
}
QScrollArea {
    border: none;
    background: transparent;
}
QToolBox {
    border: 1px solid #cfe1da;
    border-radius: 10px;
    background: rgba(255, 255, 255, 0.82);
}
QToolBox::tab {
    background: #e5f0ec;
    color: #2b4a52;
    border: 1px solid #d0e1db;
    border-bottom: none;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    padding: 8px 10px;
    font-weight: 600;
}
QToolBox::tab:selected {
    background: #f4faf8;
    color: #1f4d56;
}
QProgressBar {
    border: 1px solid #c9ddd5;
    border-radius: 8px;
    text-align: center;
    background: #f3faf7;
    color: #2b4951;
    min-height: 18px;
}
QProgressBar::chunk {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                                stop:0 #2f7d71,
                                stop:1 #55a292);
    border-radius: 7px;
}
QPushButton {
    border-radius: 10px;
    border: none;
    padding: 8px 14px;
    font-weight: 600;
    background: #2f7d71;
    color: #f7fffd;
}
QPushButton:hover {
    background: #2a6f65;
}
QPushButton:pressed {
    background: #245e56;
}
QPushButton#SecondaryButton {
    background: #dbeae4;
    color: #27414a;
}
QPushButton#DangerButton {
    background: #b24f44;
}
QCheckBox {
    spacing: 8px;
}
QTableWidget {
    border: 1px solid #d0dfd8;
    border-radius: 10px;
    gridline-color: #ebf1ef;
    background: #ffffff;
    alternate-background-color: #f8fcfb;
}
QHeaderView::section {
    background: #e8f3ef;
    border: none;
    border-right: 1px solid #d0e2dc;
    border-bottom: 1px solid #d0e2dc;
    padding: 6px;
    font-weight: 600;
    color: #2e4e56;
}
QPlainTextEdit {
    border: 1px solid #d0dfd8;
    border-radius: 10px;
    background: #f7fbfa;
    color: #203039;
    padding: 8px;
    font-family: "Consolas", "Cascadia Mono", "Microsoft YaHei UI";
    font-size: 12px;
}
QScrollBar:vertical {
    width: 10px;
    background: transparent;
}
QScrollBar::handle:vertical {
    background: #b8cec5;
    border-radius: 5px;
}
"""
