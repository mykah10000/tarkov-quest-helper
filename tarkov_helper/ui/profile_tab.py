"""Profile tab: level, roubles, trader loyalty levels, owned keys, OCR buttons."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QCompleter, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from tarkov_helper.ui.common import RefreshMixin

TRADERS = ["prapor", "therapist", "fence", "skier", "peacekeeper", "mechanic", "ragman", "jaeger", "ref",
           "lightkeeper"]


class ProfileTab(QWidget, RefreshMixin):
    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self._init_refresh()

        self.level = QSpinBox()
        self.level.setRange(1, 79)
        self.roubles = QSpinBox()
        self.roubles.setRange(0, 2_000_000_000)
        self.roubles.setSingleStep(10_000)
        self.roubles.setGroupSeparatorShown(True)
        self.roubles.setSuffix(" ₽")
        self.dollars = QSpinBox()
        self.dollars.setRange(0, 2_000_000_000)
        self.dollars.setGroupSeparatorShown(True)
        self.dollars.setSuffix(" $")
        self.euros = QSpinBox()
        self.euros.setRange(0, 2_000_000_000)
        self.euros.setGroupSeparatorShown(True)
        self.euros.setSuffix(" €")
        self.locked_label = QLabel("")
        self.locked_label.setObjectName("dim")
        self.locked_label.setWordWrap(True)
        self.traders: dict[str, QSpinBox] = {}
        form = QFormLayout()
        form.addRow("PMC level", self.level)
        form.addRow("Roubles", self.roubles)
        form.addRow("Dollars", self.dollars)
        form.addRow("Euros", self.euros)
        for t in TRADERS:
            sp = QSpinBox()
            sp.setRange(1, 4)
            self.traders[t] = sp
            form.addRow(f"{t.capitalize()} loyalty level", sp)
        form.addRow("Locked traders", self.locked_label)
        box = QGroupBox("Player")
        box.setLayout(form)

        self.apply_btn = QPushButton("Save profile")
        self.apply_btn.setObjectName("primary")
        self.ocr_profile_btn = QPushButton("Read Traders screen")
        self.ocr_file_btn = QPushButton("From image file…")
        self.ocr_clip_btn = QPushButton("From clipboard")
        self.ocr_calibrated_btn = QPushButton("Read calibrated regions")
        self.ocr_trader_btn = QPushButton("Read trader Tasks screen")
        self.ocr_cal_btn = QPushButton("Calibrate OCR regions")
        ocr = QVBoxLayout()
        ocr.addWidget(self.apply_btn)
        ocr.addSpacing(10)
        hint = QLabel("Open the Traders screen in game (the one with all trader portraits), "
                      "then press Ctrl+Shift+P.")
        hint.setObjectName("dim")
        hint.setWordWrap(True)
        ocr.addWidget(hint)
        ocr.addWidget(self.ocr_profile_btn)
        ocr.addWidget(self.ocr_file_btn)
        ocr.addWidget(self.ocr_clip_btn)
        ocr.addWidget(self.ocr_calibrated_btn)
        ocr.addWidget(self.ocr_trader_btn)
        ocr.addWidget(self.ocr_cal_btn)
        note = QLabel("OCR reads a screenshot of your own screen only. It never touches the game.")
        note.setObjectName("dim")
        note.setWordWrap(True)
        ocr.addWidget(note)
        ocr.addStretch(1)
        left = QVBoxLayout()
        left.addWidget(box)
        left.addLayout(ocr)

        self.key_combo = QComboBox()
        self.key_combo.setEditable(True)
        self.key_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.key_combo.lineEdit().setPlaceholderText("Search keys…")
        self.add_key_btn = QPushButton("Add key")
        self.remove_key_btn = QPushButton("Remove selected")
        self.keys_list = QListWidget()
        keys = QVBoxLayout()
        keys.addWidget(QLabel("Owned keys"))
        row = QHBoxLayout()
        row.addWidget(self.key_combo, 1)
        row.addWidget(self.add_key_btn)
        keys.addLayout(row)
        keys.addWidget(self.keys_list, 1)
        keys.addWidget(self.remove_key_btn)

        lay = QHBoxLayout(self)
        lay.addLayout(left, 1)
        lay.addLayout(keys, 1)

        self.apply_btn.clicked.connect(self.apply)
        self.add_key_btn.clicked.connect(self.add_key)
        self.remove_key_btn.clicked.connect(self.remove_selected_keys)
        self.ocr_profile_btn.clicked.connect(lambda: state.request("ocr_profile"))
        self.ocr_file_btn.clicked.connect(lambda: self._hook("ocr_traders_file"))
        self.ocr_clip_btn.clicked.connect(lambda: self._hook("ocr_traders_clipboard"))
        self.ocr_calibrated_btn.clicked.connect(lambda: self._hook("ocr_profile_calibrated"))
        self.ocr_trader_btn.clicked.connect(lambda: state.request("ocr_trader"))
        self.ocr_cal_btn.clicked.connect(lambda: state.request("ocr_calibrate"))
        state.data_changed.connect(self.schedule_refresh)
        state.progress_changed.connect(self.schedule_refresh)
        self._key_count = -1
        self.refresh()

    def _hook(self, name: str) -> None:
        """Call an OCR hook the integration layer registered in state.hooks."""
        fn = self.state.hooks.get(name)
        if fn is None:
            self.state.message.emit(f"No handler is connected for '{name}' yet")
            return
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            self.state.message.emit(f"{name} failed: {exc}")

    def _key_items(self):
        return sorted((i for i in self.state.snapshot.items if "keys" in i.types), key=lambda i: i.name)

    def refresh(self) -> None:
        p = self.state.profile
        self.level.setValue(p.level)
        self.roubles.setValue(p.roubles)
        self.dollars.setValue(p.dollars)
        self.euros.setValue(p.euros)
        self.locked_label.setText(", ".join(t.capitalize() for t in sorted(p.locked_traders)) or "none known")
        for t, sp in self.traders.items():
            sp.setValue(p.trader_level(t))
        keys = self._key_items()
        if len(keys) != self._key_count:
            self._key_count = len(keys)
            self.key_combo.clear()
            for i in keys:
                self.key_combo.addItem(i.name, i.id)
            self.key_combo.setCurrentIndex(-1)
            comp = QCompleter([i.name for i in keys], self.key_combo)
            comp.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
            comp.setFilterMode(Qt.MatchFlag.MatchContains)
            self.key_combo.setCompleter(comp)
        names = self.state.snapshot.item_by_id()
        self.keys_list.clear()
        for iid in sorted(p.owned_keys, key=lambda i: names[i].name if i in names else i):
            it = QListWidgetItem(names[iid].name if iid in names else iid)
            it.setData(Qt.ItemDataRole.UserRole, iid)
            self.keys_list.addItem(it)

    def apply(self) -> None:
        levels = dict(self.state.profile.trader_levels)
        levels.update({t: sp.value() for t, sp in self.traders.items()})
        self.state.update_profile(level=self.level.value(), roubles=self.roubles.value(),
                                  dollars=self.dollars.value(), euros=self.euros.value(),
                                  trader_levels=levels)

    def add_key(self) -> None:
        text = self.key_combo.currentText().strip().lower()
        if not text:
            return
        keys = self._key_items()
        match = next((k for k in keys if k.name.lower() == text), None) or \
            next((k for k in keys if text in k.name.lower() or text in k.short_name.lower()), None)
        if match is None:
            self.state.message.emit(f"No key matches '{text}'")
            return
        self.state.update_profile(owned_keys=set(self.state.profile.owned_keys) | {match.id})

    def remove_selected_keys(self) -> None:
        ids = {it.data(Qt.ItemDataRole.UserRole) for it in self.keys_list.selectedItems()}
        if ids:
            self.state.update_profile(owned_keys=set(self.state.profile.owned_keys) - ids)
