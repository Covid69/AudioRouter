"""
Main window UI for the Multi-Output Audio Router.
No source selector — capture is fully automatic.
"""

import platform

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from audio_engine import SYSTEM, AudioRouter, get_output_devices


class OutputDeviceWidget(QFrame):
    """Widget for a single output device with volume slider and mute toggle."""

    removed = Signal(int)

    def __init__(self, device_index, device_name, router: AudioRouter, parent=None):
        super().__init__(parent)
        self.device_index = device_index
        self.device_name = device_name
        self.router = router

        self.setFrameShape(QFrame.StyledPanel)
        self.setStyleSheet(
            "OutputDeviceWidget { background: #2d2d2d; border-radius: 6px; padding: 4px; }"
        )

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 6)

        # Device name
        name_label = QLabel(device_name)
        name_label.setFixedWidth(260)
        name_label.setToolTip(device_name)
        name_label.setStyleSheet("color: #e0e0e0; font-size: 13px;")
        layout.addWidget(name_label)

        # Volume slider
        self.volume_slider = QSlider(Qt.Horizontal)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(100)
        self.volume_slider.setFixedWidth(200)
        self.volume_slider.valueChanged.connect(self._on_volume_changed)
        layout.addWidget(self.volume_slider)

        # Volume percentage label
        self.volume_label = QLabel("100%")
        self.volume_label.setFixedWidth(40)
        self.volume_label.setAlignment(Qt.AlignCenter)
        self.volume_label.setStyleSheet("color: #aaa; font-size: 12px;")
        layout.addWidget(self.volume_label)

        # Mute checkbox
        self.mute_cb = QCheckBox("Mute")
        self.mute_cb.setStyleSheet("color: #e0e0e0;")
        self.mute_cb.toggled.connect(self._on_mute_toggled)
        layout.addWidget(self.mute_cb)

        # Remove button
        remove_btn = QPushButton("✕")
        remove_btn.setFixedSize(28, 28)
        remove_btn.setStyleSheet(
            "QPushButton { background: #c0392b; color: white; border-radius: 14px; font-weight: bold; }"
            "QPushButton:hover { background: #e74c3c; }"
        )
        remove_btn.clicked.connect(lambda: self.removed.emit(self.device_index))
        layout.addWidget(remove_btn)

    def _on_volume_changed(self, value):
        self.volume_label.setText(f"{value}%")
        self.router.set_output_volume(self.device_index, value / 100.0)

    def _on_mute_toggled(self, muted):
        self.router.set_output_mute(self.device_index, muted)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Multi-Output Audio Router")
        self.setMinimumSize(700, 500)
        self.router = AudioRouter()
        self._output_widgets: dict[int, OutputDeviceWidget] = {}

        self._build_ui()
        self._do_setup()

        # Timer for VU meter updates
        self._vu_timer = QTimer()
        self._vu_timer.timeout.connect(self._update_vu)
        self._vu_timer.start(50)

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setSpacing(12)
        main_layout.setContentsMargins(16, 16, 16, 16)

        # ── Capture status ──
        cap_group = QGroupBox("System Audio Capture")
        cap_group.setStyleSheet(
            "QGroupBox { font-weight: bold; font-size: 14px; color: #e0e0e0; }"
        )
        cap_layout = QVBoxLayout(cap_group)

        self.cap_label = QLabel("Initializing…")
        self.cap_label.setWordWrap(True)
        self.cap_label.setStyleSheet("color: #a6adc8; font-size: 12px;")
        cap_layout.addWidget(self.cap_label)

        # VU meter
        vu_row = QHBoxLayout()
        vu_row.addWidget(QLabel("Level:"))
        self.vu_bar = QProgressBar()
        self.vu_bar.setRange(0, 100)
        self.vu_bar.setValue(0)
        self.vu_bar.setTextVisible(False)
        self.vu_bar.setFixedHeight(16)
        self.vu_bar.setStyleSheet(
            "QProgressBar { background: #1a1a2e; border-radius: 4px; }"
            "QProgressBar::chunk { background: qlineargradient("
            "x1:0, y1:0, x2:1, y2:0,"
            "stop:0 #2ecc71, stop:0.7 #f1c40f, stop:1 #e74c3c); border-radius: 4px; }"
        )
        vu_row.addWidget(self.vu_bar, 1)
        cap_layout.addLayout(vu_row)

        main_layout.addWidget(cap_group)

        # ── Output devices section ──
        output_group = QGroupBox("Output Devices — play system audio on all of these")
        output_group.setStyleSheet(
            "QGroupBox { font-weight: bold; font-size: 14px; color: #e0e0e0; }"
        )
        output_layout = QVBoxLayout(output_group)

        # Add output row
        add_row = QHBoxLayout()
        self.output_combo = QComboBox()
        self.output_combo.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.output_combo.setMinimumWidth(350)
        add_row.addWidget(self.output_combo, 1)

        add_btn = QPushButton("+ Add Output")
        add_btn.setStyleSheet(
            "QPushButton { background: #27ae60; color: white; padding: 6px 16px; border-radius: 4px; font-weight: bold; }"
            "QPushButton:hover { background: #2ecc71; }"
        )
        add_btn.clicked.connect(self._add_output)
        add_row.addWidget(add_btn)
        output_layout.addLayout(add_row)

        # Scrollable list of active outputs
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumHeight(150)
        scroll_widget = QWidget()
        self.outputs_layout = QVBoxLayout(scroll_widget)
        self.outputs_layout.setAlignment(Qt.AlignTop)
        self.outputs_layout.setSpacing(6)
        scroll.setWidget(scroll_widget)
        output_layout.addWidget(scroll)

        main_layout.addWidget(output_group, 1)

        # ── Transport controls ──
        ctrl_row = QHBoxLayout()
        ctrl_row.addStretch()

        self.start_btn = QPushButton("▶  Start")
        self.start_btn.setFixedSize(140, 40)
        self.start_btn.setStyleSheet(
            "QPushButton { background: #2980b9; color: white; border-radius: 6px; font-size: 15px; font-weight: bold; }"
            "QPushButton:hover { background: #3498db; }"
        )
        self.start_btn.clicked.connect(self._toggle_routing)
        ctrl_row.addWidget(self.start_btn)

        self.refresh_btn = QPushButton("⟳ Refresh Devices")
        self.refresh_btn.setFixedSize(160, 40)
        self.refresh_btn.setStyleSheet(
            "QPushButton { background: #585b70; color: white; border-radius: 6px; font-size: 13px; font-weight: bold; }"
            "QPushButton:hover { background: #6c7086; }"
            "QPushButton:pressed { background: #45475a; }"
        )
        self.refresh_btn.clicked.connect(self._refresh_all)
        ctrl_row.addWidget(self.refresh_btn)

        ctrl_row.addStretch()
        main_layout.addLayout(ctrl_row)

        # ── Status bar ──
        self.statusBar().showMessage("Ready")

        # Apply dark theme
        self.setStyleSheet(
            """
            QMainWindow, QWidget { background: #1e1e2e; color: #cdd6f4; }
            QComboBox { background: #313244; color: #cdd6f4; padding: 4px 8px; border-radius: 4px; min-height: 24px; }
            QComboBox QAbstractItemView { background: #313244; color: #cdd6f4; selection-background-color: #585b70; }
            QLabel { color: #cdd6f4; }
            QSlider::groove:horizontal { background: #45475a; height: 6px; border-radius: 3px; }
            QSlider::handle:horizontal { background: #89b4fa; width: 14px; margin: -4px 0; border-radius: 7px; }
            QSlider::sub-page:horizontal { background: #89b4fa; border-radius: 3px; }
            QStatusBar { background: #181825; color: #a6adc8; }
            QScrollArea { border: none; background: transparent; }
            QGroupBox { border: 1px solid #45475a; border-radius: 8px; margin-top: 12px; padding-top: 18px; }
            QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 6px; }
            """
        )

    # -- setup -------------------------------------------------------------

    def _do_setup(self):
        """Run platform-specific capture setup and populate the output list."""
        try:
            self.router.setup()
            name = self.router.capture_device_name

            if SYSTEM == "Windows":
                self.cap_label.setText(
                    f"✔  Capturing via WASAPI loopback: {name}\n"
                    f"Audio still plays on \"{name}\" normally. "
                    f"Add your other output devices below."
                )
            else:
                self.cap_label.setText(
                    "✔  Virtual sink \"Audio Router\" created and set as default.\n"
                    "All system audio is routed through this app. "
                    "Add your real speakers / headphones below."
                )
            self.cap_label.setStyleSheet("color: #a6e3a1; font-size: 12px;")
            self._refresh_output_combo()

        except Exception as e:
            self.cap_label.setText(f"⚠  Setup failed: {e}")
            self.cap_label.setStyleSheet("color: #f9e2af; font-size: 12px;")
            self.start_btn.setEnabled(False)

    def _refresh_output_combo(self):
        self.output_combo.clear()
        for idx, name, ch in get_output_devices(self.router.exclude_indices):
            self.output_combo.addItem(
                f"{name}  ({ch}ch)", userData=(idx, name, ch)
            )

    def _refresh_all(self):
        was_running = self.router.is_running
        if was_running:
            self.router.stop()

        # Re-detect capture source (picks up changed default device)
        try:
            self.router.refresh_source()
            name = self.router.capture_device_name
            if SYSTEM == "Windows":
                self.cap_label.setText(
                    f"\u2714  Capturing via WASAPI loopback: {name}\n"
                    f'Audio still plays on "{name}" normally. '
                    f"Add your other output devices below."
                )
            else:
                self.cap_label.setText(
                    '\u2714  Virtual sink "Audio Router" created and set as default.\n'
                    "All system audio is routed through this app. "
                    "Add your real speakers / headphones below."
                )
            self.cap_label.setStyleSheet("color: #a6e3a1; font-size: 12px;")
            self.start_btn.setEnabled(True)
        except Exception as e:
            self.cap_label.setText(f"\u26a0  Refresh failed: {e}")
            self.cap_label.setStyleSheet("color: #f9e2af; font-size: 12px;")

        self._refresh_output_combo()

        if was_running:
            try:
                self.router.start()
            except Exception:
                pass
        self.statusBar().showMessage("Source & devices refreshed")

    # -- output management -------------------------------------------------

    def _add_output(self):
        data = self.output_combo.currentData()
        if data is None:
            return
        idx, name, ch = data

        if idx in self._output_widgets:
            self.statusBar().showMessage(f"'{name}' already added")
            return

        self.router.add_output(idx, name, channels=min(ch, 2))

        widget = OutputDeviceWidget(idx, name, self.router)
        widget.removed.connect(self._remove_output)
        self.outputs_layout.addWidget(widget)
        self._output_widgets[idx] = widget

        self.statusBar().showMessage(f"Added output: {name}")

    def _remove_output(self, device_index):
        widget = self._output_widgets.pop(device_index, None)
        if widget:
            self.router.remove_output(device_index)
            self.outputs_layout.removeWidget(widget)
            widget.deleteLater()
            self.statusBar().showMessage("Output removed")

    # -- transport ---------------------------------------------------------

    def _toggle_routing(self):
        if self.router.is_running:
            self.router.stop()
            self.start_btn.setText("▶  Start")
            self.start_btn.setStyleSheet(
                "QPushButton { background: #2980b9; color: white; border-radius: 6px; font-size: 15px; font-weight: bold; }"
                "QPushButton:hover { background: #3498db; }"
            )
            self.statusBar().showMessage("Stopped")
        else:
            if not self.router.is_setup:
                QMessageBox.warning(
                    self, "Not Ready", "Audio capture could not be set up."
                )
                return
            if not self._output_widgets:
                QMessageBox.warning(
                    self, "No Outputs", "Add at least one output device."
                )
                return

            try:
                self.router.start()
            except Exception as e:
                QMessageBox.critical(
                    self, "Error", f"Failed to start routing:\n{e}"
                )
                return

            self.start_btn.setText("■  Stop")
            self.start_btn.setStyleSheet(
                "QPushButton { background: #c0392b; color: white; border-radius: 6px; font-size: 15px; font-weight: bold; }"
                "QPushButton:hover { background: #e74c3c; }"
            )
            self.statusBar().showMessage("Routing system audio to all outputs…")

    # -- VU meter ----------------------------------------------------------

    def _update_vu(self):
        if self.router.is_running:
            value = int(min(self.router.peak_level * 100, 100))
            self.vu_bar.setValue(value)
        else:
            self.vu_bar.setValue(0)

    def closeEvent(self, event):
        self.router.cleanup()
        event.accept()
