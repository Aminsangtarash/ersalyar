# -*- coding: utf-8 -*-
"""Native Qt desktop interface for EitaaSender. PySide6 on Windows."""
from __future__ import annotations

import base64
import importlib.util
import json
import os
import re
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

try:
    from PySide6.QtCore import Qt, QTimer, QSize, QLockFile, QUrl, Signal
    from PySide6.QtGui import QFont, QFontDatabase, QIcon, QPixmap, QColor, QTextOption, QDesktopServices
    from PySide6.QtWidgets import (QApplication,QMainWindow,QWidget,QFrame,QVBoxLayout,QHBoxLayout,QGridLayout,QLabel,QPushButton,QComboBox,QSpinBox,QPlainTextEdit,QListWidget,QListWidgetItem,QTableWidget,QTableWidgetItem,QHeaderView,QAbstractItemView,QFileDialog,QInputDialog,QMessageBox,QScrollArea,QSizePolicy,QButtonGroup,QRadioButton,QLineEdit,QProgressBar,QDialog,QCheckBox,QStackedWidget)
    QT_API = "PySide6"
except ImportError:
    # Compatibility fallback used for local Linux UI validation; Windows setup installs PySide6.
    from PySide2.QtCore import Qt, QTimer, QSize, QLockFile, QUrl, Signal
    from PySide2.QtGui import QFont, QFontDatabase, QIcon, QPixmap, QColor, QTextOption, QDesktopServices
    from PySide2.QtWidgets import (QApplication,QMainWindow,QWidget,QFrame,QVBoxLayout,QHBoxLayout,QGridLayout,QLabel,QPushButton,QComboBox,QSpinBox,QPlainTextEdit,QListWidget,QListWidgetItem,QTableWidget,QTableWidgetItem,QHeaderView,QAbstractItemView,QFileDialog,QInputDialog,QMessageBox,QScrollArea,QSizePolicy,QButtonGroup,QRadioButton,QLineEdit,QProgressBar,QDialog,QCheckBox,QStackedWidget)
    QT_API = "PySide2"

from accounts import AccountStore
from core import (
    APP,
    EITAA_CHANNEL_SUBSCRIBER_LIMIT_NOTE,
    DEFAULT_OPT_OUT_TOKEN,
    MAX_RANGE_SIZE,
    MAX_RANGE_END,
    PAGE_SIZE,
    MAX_IMAGE,
    MAX_MEDIA,
    MEDIA_LABELS,
    media_info,
    OPT_OUT_FOOTER_JOIN,
    opt_out_footer_suffix,
    read_json,
    DuplicateRecipientsError,
    format_jalali_date,
    format_date_range_filter,
)
from licensing.client import LicenseAPIError, LicenseClient, LicenseOfflineError
from licensing.user_messages import explain_license_error, license_banner_for_state, license_offline_banner
from licensing.config import API_BASE

RESOURCES = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))

# Bundled UI font (OFL). Kadobin-style apps often use IRANSansX; if that family is installed on
# the PC we prefer it (user license); otherwise Vazirmatn FD with Persian digits.
UI_FONT_FAMILY = "Vazirmatn FD"
UI_FONT_FILES = (
    "Vazirmatn-FD-Regular.ttf",
    "Vazirmatn-FD-Medium.ttf",
    "Vazirmatn-FD-SemiBold.ttf",
    "Vazirmatn-FD-Bold.ttf",
)
SYSTEM_UI_FONT_CANDIDATES = ("IRANSansXFaNum", "IRANSansX", "IRANSans")

# Win32/Qt: several extensions in one filter use «;» — default shows both xlsx and csv.
PHONE_LIST_FILE_FILTERS = [
    "Excel و CSV (*.xlsx;*.csv;*.xlsm)",
    "Excel (*.xlsx;*.xlsm)",
    "CSV (*.csv)",
]
STATUS_LABEL = {"pending":"در انتظار", "sending":"در حال ارسال", "submitted":"ثبت ارسال", "unknown":"نامشخص", "cancelled":"لغو شده"}
STATUS_COLOR = {"pending":"#64748b", "sending":"#a16207", "submitted":"#147d58", "unknown":"#b45309", "cancelled":"#87919f"}
DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def _looks_like_license_issue(text: str) -> bool:
    keys = ("لایسنس", "توکن", "فعال‌سازی", "شناسه حساب ایتا", "کلید", "سرور لایسنس", "اتصال لایسنس")
    return any(k in text for k in keys)


PHONE_LIST_DISCLAIMER = (
    "ارسال پیام به شماره‌های ناشناس و افزودن مخاطب از طریق خودکارسازی ممکن است "
    "با سیاست‌های ایتا ناسازگار باشد و به محدودیت یا مسدود شدن حساب منجر شود. "
    "مسئولیت کامل استفاده از این قابلیت و هرگونه عواقب آن، از جمله بسته شدن اکانت، "
    "بر عهدهٔ مالک حساب ایتا است."
)

def fa(value):
    return str(value).translate(DIGITS)

STYLE = """
QMainWindow, QWidget#root, QWidget#content, QScrollArea { background: #edf1f6; }
QWidget { color: #172231; font-size: 14px; }
QLabel { background: transparent; }
QLabel#brandTitle { font-size: 24px; font-weight: 700; color:#ffffff; }
QLabel#brandSub { color:#b9c9dc; font-size:13px; }
QLabel#sectionHint { color:#65778a; font-size:13px; }
QFrame#header { background:#17304b; border:1px solid #17304b; border-radius:14px; }
QFrame#header QPushButton { color:#ffffff; background:#294760; border:1px solid #476078; }
QFrame#header QPushButton:hover { background:#3a5771; }
QLabel#sectionTitle { font-size: 16px; font-weight: 700; color: #233244; }
QLabel#empty { background: #f7f9fc; border: 1px solid #e6ecf2; border-radius: 9px; color: #728093; padding: 18px 10px; }
QLabel#muted { color: #687484; font-size: 13px; }
QLabel#metricValue { font-size: 24px; font-weight: 700; }
QLabel#metricLabel { font-size: 12px; color: #64748b; }
QLabel#statusPill { background: #fff0e2; color: #a64b13; border-radius: 12px; padding: 6px 12px; }
QLabel#error { background: #fff1ef; border: 1px solid #ffc9c1; color: #a93c2b; padding: 8px; border-radius: 7px; }
QLabel#note { background: #fff5e9; border: 1px solid #f3ddc2; color: #80511c; padding: 8px; border-radius: 8px; }
QFrame#card { background: white; border: 1px solid #dfe6ee; border-radius: 12px; }
QFrame#manualCard { background: #fffaf3; border: 1px solid #edcda9; border-radius: 14px; }
QFrame#metric { background: #f4f6f9; border-radius: 10px; }
QFrame#metric[metric="sent"] { background: #e9f7ef; }
QFrame#metric[metric="pending"] { background: #fff3e5; }
QLabel#metricValue[metric="sent"] { color: #16835d; }
QLabel#metricValue[metric="pending"] { color: #ce6814; }
QPushButton { background: #ffffff; border: 1px solid #d5dce5; border-radius: 8px; padding: 6px 12px; min-height: 20px; font-weight: 600; }
QPushButton:hover { background: #f3f6fa; }
QPushButton:pressed { background: #e7eef5; }
QPushButton:disabled { color: #9da7b4; background: #f4f5f7; border-color: #e4e8ec; }
QPushButton[variant="primary"] { background: #d66312; border-color: #d66312; color: #ffffff; }
QPushButton[variant="primary"]:hover { background: #bf5107; }
QPushButton[variant="primary"]:disabled { background: #e9b38d; border-color: #e9b38d; color: white; }
QPushButton[variant="danger"] { color: #b42318; border-color: #f0c5bf; }
QPushButton[variant="danger"]:disabled { color: #bda9a7; border-color: #e9dddd; }
QPlainTextEdit, QListWidget, QTableWidget, QComboBox, QSpinBox, QLineEdit { background: white; border: 1px solid #d8dfe8; border-radius: 8px; padding: 4px; selection-background-color: #ffe8d2; selection-color: #70350e; }
QPlainTextEdit:focus, QListWidget:focus, QComboBox:focus, QSpinBox:focus, QLineEdit:focus { border-color: #ed8b3c; }
QPlainTextEdit#log { background: #f6f8fa; color: #455365; font-size: 13px; }
QListWidget::item { padding: 5px 5px; border-bottom:1px solid #edf1f6; }
QProgressBar { border:0; border-radius:7px; background:#e9eef4; color:#17304b; text-align:center; min-height:16px; }
QProgressBar::chunk { background:#1b916e; border-radius:7px; }
QListWidget::item:selected { background: #fff0e1; color: #70350e; }
QTableWidget { gridline-color: #edf0f4; }
QHeaderView::section { background: #f4f6f9; padding: 6px; border: 0; color: #687484; font-weight: 700; }
QRadioButton { spacing: 6px; }
QScrollArea { border: 0; }
QScrollBar:vertical { width: 10px; background: transparent; margin: 2px; }
QScrollBar::handle:vertical { background: #cdd5df; border-radius: 4px; min-height: 24px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QFrame#onboardCard { background: white; border: 1px solid #dfe6ee; border-radius: 14px; min-width: 480px; max-width: 560px; }
QWidget#onboardRoot { background: #edf1f6; }
QFrame#navSidebar { background: #152a42; border: none; border-radius: 12px; }
QLabel#navTitle { color: #ffffff; font-size: 15px; font-weight: 700; padding: 2px 4px 8px 4px; }
QListWidget#navMenu { background: transparent; border: none; border-radius: 0; padding: 4px 2px; color: #eef3f9; outline: 0; }
QListWidget#navMenu::item { padding: 11px 14px; border-radius: 8px; border: none; margin: 3px 0; color: #eef3f9; }
QListWidget#navMenu::item:hover { background: #1f3d5c; }
QListWidget#navMenu::item:selected { background: #d66312; color: #ffffff; font-weight: 700; }
QListWidget#navMenu::item:disabled { color: #5c6d82; background: transparent; }
QListWidget#navMenu:disabled { background: #122538; }
QListWidget#navMenu:disabled::item { color: #5c6d82; }
QComboBox, QSpinBox, QLineEdit { min-height: 34px; padding: 6px 10px; }
QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: left center; width: 28px; border-left: 1px solid #d8dfe8; border-top-right-radius: 0; border-bottom-right-radius: 0; background: #f4f6f9; }
QComboBox::drop-down:hover { background: #e9eef4; }
QComboBox QAbstractItemView { background: white; border: 1px solid #d8dfe8; selection-background-color: #fff0e1; selection-color: #70350e; padding: 4px; outline: 0; }
QSpinBox::up-button, QSpinBox::down-button { width: 22px; background: #f4f6f9; border: 1px solid #d8dfe8; }
QSpinBox::up-button:hover, QSpinBox::down-button:hover { background: #e9eef4; }
QSpinBox::up-arrow, QSpinBox::down-arrow { width: 8px; height: 8px; }
"""

SEND_MODES = (
    ("send_all", "ارسال به همه پیوی‌ها"),
    ("range", "ارسال به بازه"),
    ("channel", "ارسال به اعضای کانال"),
    ("phone_list", "ارسال با لیست شماره"),
    ("by_date", "ارسال با تاریخ"),
)
SEND_MODE_INDEX = {m[0]: i for i, m in enumerate(SEND_MODES)}
APP_PHASE_INDEX = {"license": 0, "login": 1, "main": 2}


def label(text="", name=None, wrap=False):
    w=QLabel(text)
    if name: w.setObjectName(name)
    w.setWordWrap(wrap)
    return w


def button(text, variant=None):
    w=QPushButton(text)
    if variant: w.setProperty("variant", variant)
    return w


def card(name="card"):
    w=QFrame();w.setObjectName(name)
    lay=QVBoxLayout(w);lay.setContentsMargins(17,15,17,15);lay.setSpacing(10)
    return w,lay


def hrow(*widgets):
    lay=QHBoxLayout();lay.setSpacing(8)
    for w in widgets: lay.addWidget(w)
    return lay


def field_height(w, h=36):
    w.setMinimumHeight(h)
    return w


def _jdatetime_spec_ok() -> bool:
    try:
        return importlib.util.find_spec("jdatetime") is not None
    except Exception:
        return False


def _jdt():
    import jdatetime as jdt

    return jdt


JALALI_MONTH_NAMES = (
    "فروردین",
    "اردیبهشت",
    "خرداد",
    "تیر",
    "مرداد",
    "شهریور",
    "مهر",
    "آبان",
    "آذر",
    "دی",
    "بهمن",
    "اسفند",
)


def _jalali_days_in_month(year: int, month: int) -> int:
    if month <= 6:
        return 31
    if month <= 11:
        return 30
    try:
        return 30 if _jdt().date.isleap(year) else 29
    except ImportError:
        return 30


def _current_jalali_year() -> int:
    try:
        return int(_jdt().date.today().year)
    except ImportError:
        g = date.today()
        y = g.year - 621
        if g.month > 3 or (g.month == 3 and g.day >= 21):
            y += 1
        return y


class JalaliDateSelector(QWidget):
    """Jalali (Shamsi) date as three dropdowns: day, month, year."""

    value_changed = Signal()

    def __init__(self, parent=None, *, year_min: int = 1395, year_max: int | None = None):
        super().__init__(parent)
        self._block = False
        year_max = year_max if year_max is not None else _current_jalali_year()
        if year_max < year_min:
            year_max = year_min

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        self.day_cb = field_height(QComboBox())
        self.day_cb.setMinimumWidth(72)
        self.month_cb = field_height(QComboBox())
        self.month_cb.setMinimumWidth(148)
        self.year_cb = field_height(QComboBox())
        self.year_cb.setMinimumWidth(92)

        for month in range(1, 13):
            self.month_cb.addItem(f"{fa(f'{month:02d}')} {JALALI_MONTH_NAMES[month - 1]}", month)
        for year in range(year_max, year_min - 1, -1):
            self.year_cb.addItem(fa(year), year)

        lay.addWidget(label("روز"))
        lay.addWidget(self.day_cb)
        lay.addWidget(label("ماه"))
        lay.addWidget(self.month_cb)
        lay.addWidget(label("سال"))
        lay.addWidget(self.year_cb)

        self.day_cb.currentIndexChanged.connect(self._on_part_changed)
        self.month_cb.currentIndexChanged.connect(self._on_month_year_changed)
        self.year_cb.currentIndexChanged.connect(self._on_month_year_changed)

        self._jdatetime_missing = not _jdatetime_spec_ok()
        if self._jdatetime_missing:
            self.set_jalali(_current_jalali_year(), 1, 1)
        else:
            self.set_gregorian(date.today())

    def _emit(self):
        if not self._block:
            self.value_changed.emit()

    def _on_part_changed(self, *_args):
        self._emit()

    def _on_month_year_changed(self, *_args):
        self._rebuild_days()
        self._emit()

    def _rebuild_days(self):
        year = self.year_cb.currentData()
        month = self.month_cb.currentData()
        if year is None or month is None:
            return
        max_day = _jalali_days_in_month(int(year), int(month))
        prev_day = self.day_cb.currentData() or 1
        self.day_cb.blockSignals(True)
        self.day_cb.clear()
        for day in range(1, max_day + 1):
            self.day_cb.addItem(fa(f"{day:02d}"), day)
        want = min(int(prev_day), max_day)
        idx = self.day_cb.findData(want)
        self.day_cb.setCurrentIndex(idx if idx >= 0 else 0)
        self.day_cb.blockSignals(False)

    def set_gregorian(self, value: date):
        j = _jdt().date.fromgregorian(date=value)
        self.set_jalali(j.year, j.month, j.day)

    def set_jalali(self, year: int, month: int, day: int):
        self._block = True
        y_idx = self.year_cb.findData(int(year))
        m_idx = self.month_cb.findData(int(month))
        if y_idx >= 0:
            self.year_cb.setCurrentIndex(y_idx)
        if m_idx >= 0:
            self.month_cb.setCurrentIndex(m_idx)
        self._rebuild_days()
        d_idx = self.day_cb.findData(int(day))
        if d_idx >= 0:
            self.day_cb.setCurrentIndex(d_idx)
        self._block = False

    def to_gregorian(self) -> date:
        if self._jdatetime_missing:
            raise ValueError(
                "ماژول jdatetime نصب نیست. در پوشهٔ برنامه اجرا کنید: pip install jdatetime "
                "یا فایل requirements.txt را نصب کنید."
            )
        year = int(self.year_cb.currentData())
        month = int(self.month_cb.currentData())
        day = int(self.day_cb.currentData())
        try:
            return _jdt().date(year, month, day).togregorian()
        except ValueError as exc:
            raise ValueError("تاریخ شمسی انتخاب‌شده نامعتبر است.") from exc


class Window(QMainWindow):
    def __init__(self, store, license_client: LicenseClient | None = None):
        super().__init__()
        self.store = store
        self.license = license_client or LicenseClient()
        self.active_account_id = store.current
        self.preview_token=None; self.preview_items=[];self.checked_ids=set();self.preview_page=0;self.status_page=0;self.rendered_preview_page=None;self.last_state_json=None;self.last_logs=None
        self.media_file=None;self.media_kind=None;self.view_cache={};self.close_when_idle=False
        self.current_send_mode="send_all"
        self._app_phase="main"
        self.rebuild_engine()
        self.setWindowTitle("ارسال‌یار ایتا | نسخه جدید")
        self.setWindowIcon(QIcon(str(RESOURCES/"app.ico")))
        self.setLayoutDirection(Qt.RightToLeft)
        self.resize(1250,890);self.setMinimumSize(850,640)
        self.build()
        self._app_phase = self._resolve_app_phase()
        self.app_stack.setCurrentIndex(APP_PHASE_INDEX[self._app_phase])
        self.reload_accounts()
        self.sync_opt_out_from_engine()
        self.run_license_validate()
        self.refresh()
        self.timer=QTimer(self);self.timer.timeout.connect(self.refresh);self.timer.start(550)

    def _on_license_bound(self, subject, license_id):
        self.store.set_license_meta(
            self.active_account_id,
            license_id=license_id,
            license_status="allowed",
            bound_eitaa_subject=subject,
        )
        self.store.clear_pending_license_token(self.active_account_id)
        self.license.clear_pending_token()
        self.license.account_states[str(self.active_account_id)] = "allowed"
        self.rebuild_engine()
        self.run_license_validate()
        self.fail("")

    def _license_token_provider(self):
        stored = self.store.get_pending_license_token(self.active_account_id)
        if stored:
            return stored
        return self.license.peek_pending_token()

    def _save_license_token_from_redeem(self, account_id: str, result: dict) -> None:
        token = result.get("license_token")
        if isinstance(token, str) and token.strip():
            self.store.set_pending_license_token(account_id, token.strip())
            self.license._pending_token = token.strip()

    def rebuild_engine(self):
        self.engine = self.store.engine(
            self.active_account_id,
            license_client=self.license,
            on_license_bound=self._on_license_bound,
            license_token_provider=self._license_token_provider,
            on_login_finished=self._on_login_finished,
        )

    def _on_login_finished(self, bind_ok: bool, err: BaseException | None, session_saved: bool = False):
        if bind_ok:
            self._fail_login_onboard("")
        elif err is not None:
            self._fail_login_onboard(err)
        elif session_saved:
            self._fail_login_onboard(
                "نشست مرورگر ذخیره شد ولی اتصال لایسنس کامل نشد؛ دوباره «ورود به حساب» را بزنید."
            )
        self.rebuild_engine()
        if session_saved and not bind_ok:
            with self.engine.mutex:
                self.engine.login_ready = True
        self.run_license_validate()

    def _active_account_row(self) -> dict:
        return self.store.row(self.active_account_id)

    def license_allows_operations(self):
        if not self.license.enforce:
            return True
        if self.license.offline:
            return False
        return self.license.operations_allowed(
            self.active_account_id, local_row=self._active_account_row(),
        )

    def run_license_validate(self):
        try:
            self.license.validate_startup(self.store.list())
            for row in self.store.list():
                state = self.license.current_state(row["id"], local_row=row)
                if state and state != "offline":
                    self.store.set_license_meta(row["id"], license_status=state)
        except Exception as exc:
            self.fail(exc)
        self.update_license_banner()
        self.update_license_action_hint()
        self._apply_app_phase()
        self.update_controls()

    @staticmethod
    def _is_license_action_hint(text: str) -> bool:
        t = (text or "").strip()
        if not t:
            return False
        if t.startswith("【"):
            return True
        return t.startswith("گام بعد:") or "اتصال لایسنس" in t

    def update_license_action_hint(self):
        """کوتاه‌راهنمای پایین صفحه وقتی لایسنس مانع کار است."""
        if getattr(self, "_app_phase", "main") != "main":
            return
        if not self.license.enforce or self.license.offline:
            return
        row = self._active_account_row()
        state = self.license.current_state(self.active_account_id, local_row=row)
        if state == "allowed":
            if self._is_license_action_hint(self.error.text()):
                self.fail("")
            return
        if self.engine.view(self.preview_page, self.status_page, PAGE_SIZE).get("busy"):
            return
        short = {
            "need_key": "گام بعد: «فعال‌سازی کلید» را بزنید.",
            "need_bind": (
                "گام بعد: «ورود به حساب (ذخیره شده)» را دوباره بزنید."
                if self.view_cache.get("login_ready")
                else "گام بعد: «ورود به حساب» را بزنید و در مرورگر وارد ایتا شوید."
            ),
            "identity_mismatch": "اکانت مرورگر با لایسنس یکی نیست؛ کلید جدید یا همان اکانت قبلی.",
            "revoked": "لایسنس باطل شده؛ با پشتیبانی تماس بگیرید.",
        }.get(state, "")
        if short and not self.error.isVisible():
            self.fail(short)

    def update_license_banner(self):
        phase = getattr(self, "_app_phase", "main")
        row = self._active_account_row()
        login_ready = bool(self.view_cache.get("login_ready")) if hasattr(self, "view_cache") else False
        if not self.license.enforce:
            if hasattr(self, "license_banner"):
                self.license_banner.hide()
            if hasattr(self, "login_onboard_banner"):
                self.login_onboard_banner.hide()
            return
        text = ""
        if self.license.offline:
            extra = self.license.last_connect_error or self.license.api_base
            text = license_offline_banner(api_base=self.license.api_base, extra=extra)
        else:
            state = self.license.current_state(self.active_account_id, local_row=row)
            text = license_banner_for_state(state, login_ready=login_ready)
        if phase == "login" and hasattr(self, "login_onboard_banner"):
            if text:
                self.login_onboard_banner.setText(text)
                self.login_onboard_banner.show()
            else:
                self.login_onboard_banner.hide()
            if hasattr(self, "license_banner"):
                self.license_banner.hide()
            if hasattr(self, "license_onboard_retry"):
                self.license_onboard_retry.setVisible(bool(self.license.offline))
            return
        if phase == "license" and hasattr(self, "license_onboard_retry"):
            self.license_onboard_retry.setVisible(bool(self.license.offline))
            return
        if not hasattr(self, "license_banner"):
            return
        if text:
            self.license_banner.setText(text)
            self.license_banner.show()
        else:
            self.license_banner.hide()

    def prompt_activation_code(self) -> str | None:
        code, ok = QInputDialog.getText(self, "فعال‌سازی", "کلید یکبارمصرف را وارد کنید:")
        if not ok:
            return None
        code = (code or "").strip()
        if not code:
            self.fail("کلید فعال‌سازی خالی است.")
            return None
        return code

    def activate_current_account(self):
        if self.engine.view(self.preview_page, self.status_page, PAGE_SIZE)["busy"]:
            return
        code = self.prompt_activation_code()
        if not code:
            return
        try:
            result = self.license.redeem(code)
            license_id = result.get("license_id")
            if not license_id:
                raise LicenseAPIError("پاسخ سرور نامعتبر است.")
            self.store.attach_license(self.active_account_id, license_id, result.get("status", "pending_bind"))
            self._save_license_token_from_redeem(self.active_account_id, result)
            self.rebuild_engine()
            self.run_license_validate()
            self.fail("")
            QMessageBox.information(
                self,
                "فعال‌سازی",
                "کلید ثبت شد.\n\n"
                "مرحله بعد:\n"
                "۱) «ورود به حساب» را بزنید.\n"
                "۲) در مرورگر همان اکانت ایتا را باز کنید.\n"
                "۳) صبر کنید تا در گزارش بنویسد «ورود و اتصال لایسنس تکمیل شد».",
            )
        except LicenseOfflineError as exc:
            self.license.offline = True
            self.run_license_validate()
            self.fail(exc)
        except Exception as exc:
            self.fail(exc)

    def _account_allowed(self, row: dict) -> bool:
        state = self.license.current_state(row["id"], local_row=row)
        if state == "allowed":
            return True
        if (row.get("bound_eitaa_subject") or "").strip():
            return True
        return (row.get("license_status") or "").strip().lower() == "allowed"

    def _any_account_has_license(self) -> bool:
        if not self.license.enforce:
            return True
        return any((r.get("license_id") or "").strip() for r in self.store.list())

    def _any_account_allowed(self) -> bool:
        return any(self._account_allowed(r) for r in self.store.list())

    def _resolve_app_phase(self) -> str:
        if not self._any_account_has_license():
            return "license"
        if not self.license.enforce:
            return "main"
        if not self._any_account_allowed():
            return "login"
        return "main"

    def _prepare_login_target_account(self):
        for row in self.store.list():
            if (row.get("license_id") or "").strip() and not self._account_allowed(row):
                if row["id"] != self.active_account_id:
                    self.switch_to(row["id"])
                return
        if not self._account_allowed(self._active_account_row()):
            for row in self.store.list():
                if (row.get("license_id") or "").strip():
                    if row["id"] != self.active_account_id:
                        self.switch_to(row["id"])
                    return

    def _reload_login_onboard_accounts(self):
        if not hasattr(self, "login_onboard_accounts"):
            return
        self.login_onboard_accounts.blockSignals(True)
        self.login_onboard_accounts.clear()
        for row in self.store.list():
            if (row.get("license_id") or "").strip():
                self.login_onboard_accounts.addItem(row["name"], row["id"])
        idx = self.login_onboard_accounts.findData(self.active_account_id)
        if idx >= 0:
            self.login_onboard_accounts.setCurrentIndex(idx)
        self.login_onboard_accounts.blockSignals(False)
        self.login_onboard_accounts.setVisible(self.login_onboard_accounts.count() > 1)

    def _apply_app_phase(self):
        if self.engine.view(self.preview_page, self.status_page, PAGE_SIZE).get("busy"):
            return
        phase = self._resolve_app_phase()
        if phase == "login":
            self._prepare_login_target_account()
            self._reload_login_onboard_accounts()
        if phase == self._app_phase:
            return
        self._app_phase = phase
        self.app_stack.setCurrentIndex(APP_PHASE_INDEX[phase])
        if phase == "license":
            self.fail("")
        if phase == "login":
            self._reload_login_onboard_accounts()

    def _clear_preview_for_mode_switch(self):
        with self.engine.mutex:
            if not self.engine.busy:
                self.engine.preview = []
                self.engine.preview_token = None
                self.engine.preview_source = "personal"
        self.preview_token = None
        self.preview_items = []
        self.checked_ids.clear()
        self.preview_page = 0
        self.rendered_preview_page = None
        self.render_preview([])

    def _select_send_mode(self, mode: str, *, clear_preview: bool = True):
        if mode not in SEND_MODE_INDEX:
            return
        if mode == self.current_send_mode:
            self.send_mode_stack.setCurrentIndex(SEND_MODE_INDEX[mode])
            return
        if self.engine.view(self.preview_page, self.status_page, PAGE_SIZE).get("busy"):
            return
        self.current_send_mode = mode
        self.nav_menu.blockSignals(True)
        self.nav_menu.setCurrentRow(SEND_MODE_INDEX[mode])
        self.nav_menu.blockSignals(False)
        self.send_mode_stack.setCurrentIndex(SEND_MODE_INDEX[mode])
        if clear_preview:
            self._clear_preview_for_mode_switch()
        self.update_controls()

    def _on_nav_mode_changed(self, row: int):
        if row < 0:
            return
        item = self.nav_menu.item(row)
        if not item or not item.flags() & Qt.ItemIsEnabled:
            return
        mode = item.data(Qt.UserRole)
        if mode == self.current_send_mode:
            return
        if self.engine.view(self.preview_page, self.status_page, PAGE_SIZE).get("busy"):
            self.nav_menu.blockSignals(True)
            self.nav_menu.setCurrentRow(SEND_MODE_INDEX.get(self.current_send_mode, 0))
            self.nav_menu.blockSignals(False)
            return
        self.current_send_mode = mode
        self.send_mode_stack.setCurrentIndex(SEND_MODE_INDEX[mode])
        self._clear_preview_for_mode_switch()
        self.update_controls()

    def _set_nav_mode_from_preview(self):
        if not hasattr(self, "nav_menu"):
            return
        v = self.view_cache
        src = v.get("preview_source")
        state = (v.get("state") or {})
        if state.get("source") == "channel_subscribers" or src == "admin_channels":
            mode = "channel"
        elif src == "phone_list":
            mode = "phone_list"
        elif src in ("consent_csv", "personal_date_range"):
            mode = "by_date"
        else:
            mode = self.current_send_mode
        if mode == self.current_send_mode:
            return
        if self.engine.view(self.preview_page, self.status_page, PAGE_SIZE).get("busy"):
            return
        self.current_send_mode = mode
        self.nav_menu.blockSignals(True)
        self.nav_menu.setCurrentRow(SEND_MODE_INDEX.get(mode, 0))
        self.nav_menu.blockSignals(False)
        self.send_mode_stack.setCurrentIndex(SEND_MODE_INDEX.get(mode, 0))

    def submit_license_onboarding(self):
        code = (self.license_key_input.text() or "").strip()
        if not code:
            self._fail_license_onboard("کلید فعال‌سازی خالی است.")
            return
        if self.engine.view(self.preview_page, self.status_page, PAGE_SIZE)["busy"]:
            return
        try:
            result = self.license.redeem(code)
            license_id = result.get("license_id")
            if not license_id:
                raise LicenseAPIError("پاسخ سرور نامعتبر است.")
            self.store.attach_license(self.active_account_id, license_id, result.get("status", "pending_bind"))
            self._save_license_token_from_redeem(self.active_account_id, result)
            self.rebuild_engine()
            self.run_license_validate()
            self._fail_license_onboard("")
            self.license_key_input.clear()
            self._apply_app_phase()
        except LicenseOfflineError as exc:
            self.license.offline = True
            self.run_license_validate()
            self._fail_license_onboard(exc)
        except Exception as exc:
            self._fail_license_onboard(exc)

    def _fail_license_onboard(self, message):
        w = getattr(self, "license_onboard_error", None)
        if w is None:
            self.fail(message)
            return
        if message in (None, ""):
            w.setText("")
            w.hide()
            return
        if isinstance(message, (LicenseAPIError, LicenseOfflineError)):
            text = explain_license_error(message)
        else:
            raw = str(message)
            text = explain_license_error(raw) if _looks_like_license_issue(raw) else raw
        w.setText(text)
        w.setVisible(bool(text))

    def _fail_login_onboard(self, message):
        w = getattr(self, "login_onboard_error", None)
        if w is None:
            self.fail(message)
            return
        if message in (None, ""):
            w.setText("")
            w.hide()
            return
        text = str(message)
        if isinstance(message, (LicenseAPIError, LicenseOfflineError)):
            text = explain_license_error(message)
        w.setText(text)
        w.setVisible(bool(text))

    def change_login_onboard_account(self, index):
        if index < 0:
            return
        account_id = self.login_onboard_accounts.itemData(index)
        if account_id == self.active_account_id:
            return
        if self.engine.view(self.preview_page, self.status_page, PAGE_SIZE)["busy"]:
            self._reload_login_onboard_accounts()
            return
        self.switch_to(account_id)

    def build(self):
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.app_stack = QStackedWidget()
        outer.addWidget(self.app_stack, 1)

        self.app_stack.addWidget(self._build_phase_license())
        self.app_stack.addWidget(self._build_phase_login())
        self.app_stack.addWidget(self._build_phase_main())

    def _onboard_page(self, title: str, subtitle: str):
        page = QWidget()
        page.setObjectName("onboardRoot")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(24, 24, 24, 24)
        top = QHBoxLayout()
        top.addStretch(1)
        exit_ob = button("خروج")
        exit_ob.clicked.connect(self.close)
        top.addWidget(exit_ob)
        lay.addLayout(top)
        lay.addStretch(2)
        row = QHBoxLayout()
        row.addStretch(1)
        card_f, cl = card("onboardCard")
        card_f.setObjectName("onboardCard")
        card_f.setMinimumWidth(520)
        card_f.setMaximumWidth(560)
        icon = QLabel()
        icon.setPixmap(QIcon(str(RESOURCES / "app.ico")).pixmap(52, 52))
        icon.setAlignment(Qt.AlignCenter)
        cl.addWidget(icon, 0, Qt.AlignCenter)
        cl.addWidget(label(title, "sectionTitle"), 0, Qt.AlignCenter)
        cl.addWidget(label(subtitle, "sectionHint", True), 0, Qt.AlignCenter)
        row.addWidget(card_f)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addStretch(3)
        return page, cl, card_f

    def _build_phase_license(self):
        page, cl, _ = self._onboard_page("فعال‌سازی لایسنس", "کلید یکبارمصرف را وارد کنید تا استفاده از برنامه آغاز شود.")
        cl.addWidget(label("کلید فعال‌سازی", "muted"))
        self.license_key_input = field_height(QLineEdit())
        self.license_key_input.setMinimumWidth(440)
        self.license_key_input.setPlaceholderText("کلید را اینجا وارد کنید…")
        self.license_key_input.setLayoutDirection(Qt.LeftToRight)
        self.license_key_input.returnPressed.connect(self.submit_license_onboarding)
        cl.addWidget(self.license_key_input)
        self.license_onboard_error = label("", "error", True)
        self.license_onboard_error.hide()
        cl.addWidget(self.license_onboard_error)
        btn_row = QHBoxLayout()
        self.license_onboard_retry = button("تلاش مجدد")
        self.license_onboard_retry.clicked.connect(self.run_license_validate)
        self.license_onboard_submit = button("فعال‌سازی", "primary")
        self.license_onboard_submit.clicked.connect(self.submit_license_onboarding)
        btn_row.addWidget(self.license_onboard_retry)
        btn_row.addStretch(1)
        btn_row.addWidget(self.license_onboard_submit)
        cl.addLayout(btn_row)
        self.activate_btn = self.license_onboard_submit
        self.retry_license_btn = self.license_onboard_retry
        return page

    def _build_phase_login(self):
        page, cl, _ = self._onboard_page(
            "ورود به حساب ایتا",
            "در مرورگر همان اکانت ایتا را باز کنید؛ پس از اتصال به ناحیه کاربری می‌روید.",
        )
        self.login_onboard_accounts = field_height(QComboBox())
        self.login_onboard_accounts.currentIndexChanged.connect(self.change_login_onboard_account)
        cl.addWidget(self.login_onboard_accounts)
        self.login_onboard_banner = label("", "error", True)
        self.login_onboard_banner.setWordWrap(True)
        self.login_onboard_banner.hide()
        cl.addWidget(self.login_onboard_banner)
        self.login_btn = button("ورود به حساب", "primary")
        self.login_btn.setMinimumHeight(40)
        self.login_btn.clicked.connect(self.login)
        cl.addWidget(self.login_btn, 0, Qt.AlignCenter)
        self.login_onboard_error = label("", "error", True)
        self.login_onboard_error.hide()
        cl.addWidget(self.login_onboard_error)
        hint = label(
            "۱) دکمه ورود را بزنید.\n۲) در مرورگر وارد ایتا شوید (همان اکانت لایسنس).\n۳) منتظر بمانید تا اتصال کامل شود.",
            "sectionHint",
            True,
        )
        cl.addWidget(hint)
        return page

    def _build_phase_main(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(18, 13, 18, 12)
        lay.setSpacing(10)

        header, hl = card("header")
        hl.setContentsMargins(16, 8, 16, 8)
        header.setMaximumHeight(74)
        h = QHBoxLayout()
        h.setSpacing(12)
        icon = QLabel()
        icon.setPixmap(QIcon(str(RESOURCES / "app.ico")).pixmap(40, 40))
        icon.setFixedSize(40, 40)
        h.addWidget(icon)
        h.addWidget(label("ارسال‌یار ایتا", "brandTitle"))
        h.addStretch(1)
        self.phase = label("آماده", "statusPill")
        self.phase.setAlignment(Qt.AlignCenter)
        h.addWidget(self.phase)
        self.exit_btn = button("خروج")
        self.exit_btn.clicked.connect(self.close)
        h.addWidget(self.exit_btn)
        hl.addLayout(h)
        lay.addWidget(header)

        self.license_banner = label("", "error", True)
        self.license_banner.setWordWrap(True)
        self.license_banner.hide()
        lay.addWidget(self.license_banner)

        acc, al = card()
        al.setContentsMargins(16, 7, 16, 7)
        acc.setMaximumHeight(61)
        arow = QHBoxLayout()
        arow.setSpacing(10)
        arow.addWidget(label("حساب ایتا"))
        self.accounts = field_height(QComboBox())
        self.accounts.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.accounts.currentIndexChanged.connect(self.change_account)
        arow.addWidget(self.accounts, 1)
        self.add_account_btn = button("افزودن حساب")
        self.add_account_btn.clicked.connect(self.add_account)
        arow.addWidget(self.add_account_btn)
        self.login_btn_main = button("ورود به حساب", "primary")
        self.login_btn_main.clicked.connect(self.login)
        arow.addWidget(self.login_btn_main)
        self.inspect_btn = button("مشاهده حساب")
        self.inspect_btn.clicked.connect(self.inspect_account)
        arow.addWidget(self.inspect_btn)
        al.addLayout(arow)
        lay.addWidget(acc)

        body = QHBoxLayout()
        body.setSpacing(13)
        compose_col = QVBoxLayout()
        compose_col.setSpacing(12)

        manual, ml = card("manualCard")
        self.manual_card = manual
        self.manual_title = label("مرحله ارسال پیوست", "sectionTitle")
        ml.addWidget(self.manual_title)
        self.manual_name = label("", None, True)
        ml.addWidget(self.manual_name)
        self.manual_attach_status = label("", "note", True)
        ml.addWidget(self.manual_attach_status)
        self.manual_instruction = label(
            "پیش‌نمایش را بررسی کنید؛ سپس در ایتا ارسال کنید و نتیجه را در برنامه ثبت کنید.",
            "muted",
            True,
        )
        ml.addWidget(self.manual_instruction)
        self.manual_path = label("", None, True)
        self.manual_path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.manual_path.setLayoutDirection(Qt.LeftToRight)
        ml.addWidget(self.manual_path)
        self.copy_path_btn = button("کپی مسیر فایل")
        self.copy_path_btn.clicked.connect(lambda: self.copy_manual("path"))
        self.copy_caption_btn = button("کپی کپشن")
        self.copy_caption_btn.clicked.connect(lambda: self.copy_manual("caption"))
        ml.addLayout(hrow(self.copy_path_btn, self.copy_caption_btn))
        self.manual_sent = button("فایل ارسال شد", "primary")
        self.manual_sent.clicked.connect(lambda: self.manual_result("sent"))
        self.manual_not = button("ارسال نکردم")
        self.manual_not.clicked.connect(lambda: self.manual_result("not-sent"))
        ml.addLayout(hrow(self.manual_sent, self.manual_not))
        manual.hide()
        compose_col.addWidget(manual)

        compose, cl = card()
        cl.addWidget(label("پیام", "sectionTitle"))
        self.mode_combo = field_height(QComboBox())
        self.mode_combo.addItem("پیام متنی", "text")
        self.mode_combo.addItem("تصویر", "image")
        self.mode_combo.addItem("ویدیو", "video")
        self.mode_combo.addItem("فایل صوتی / ویس", "audio")
        self.mode_combo.setMinimumWidth(142)
        mode_row = hrow(label("نوع پیام"), self.mode_combo)
        mode_row.addStretch(1)
        mode_row.addWidget(label("کلید ارسال"))
        self.send_key_combo = field_height(QComboBox())
        self.send_key_combo.addItem("Enter", "Enter")
        self.send_key_combo.addItem("Ctrl + Enter", "Control+Enter")
        self.send_key_combo.setLayoutDirection(Qt.LeftToRight)
        self.send_key_combo.setMinimumWidth(112)
        self.send_key_combo.currentIndexChanged.connect(self.change_send_key)
        mode_row.addWidget(self.send_key_combo)
        cl.addLayout(mode_row)
        self.media_box = QWidget()
        media_l = QVBoxLayout(self.media_box)
        media_l.setContentsMargins(0, 0, 0, 0)
        media_l.setSpacing(7)
        self.pick_media_btn = button("انتخاب فایل…")
        self.pick_media_btn.clicked.connect(self.pick_media)
        self.file_label = label("فایلی انتخاب نشده است", "muted", True)
        media_l.addLayout(hrow(self.pick_media_btn, self.file_label))
        self.image_preview = QLabel()
        self.image_preview.setAlignment(Qt.AlignCenter)
        self.image_preview.setMaximumHeight(135)
        self.image_preview.hide()
        media_l.addWidget(self.image_preview)
        self.media_note = label("فایل به‌صورت خودکار در ایتا پیوست و ارسال می‌شود.", "note", True)
        media_l.addWidget(self.media_note)
        cl.addWidget(self.media_box)
        self.media_box.hide()
        self.mode_combo.currentIndexChanged.connect(self.mode_changed)
        self.message_label = label("متن پیام")
        cl.addWidget(self.message_label)
        self.message = QPlainTextEdit()
        opt = QTextOption()
        opt.setAlignment(Qt.AlignRight)
        opt.setTextDirection(Qt.RightToLeft)
        self.message.document().setDefaultTextOption(opt)
        self.message.setPlaceholderText("متن پیام را وارد کنید…")
        self.message.setMinimumHeight(96)
        self.message.setMaximumHeight(120)
        self.message.textChanged.connect(self.text_changed)
        cl.addWidget(self.message)
        self.char_count = label("۰ / ۴۰۰۰", "muted")
        cl.addWidget(self.char_count)
        self.opt_out_footer_cb = QCheckBox("افزودن متن لغو به انتهای پیام هنگام ارسال")
        self.opt_out_footer_cb.setChecked(True)
        self.opt_out_footer_cb.toggled.connect(self.apply_opt_out_footer)
        cl.addWidget(self.opt_out_footer_cb)
        self.opt_out_footer_hint = label("", "sectionHint", True)
        cl.addWidget(self.opt_out_footer_hint)
        compose_col.addWidget(compose)

        filter_card, fl = card()
        fl.addWidget(label("فیلتر مخاطب (سراسری)", "sectionTitle"))
        fl.addWidget(
            label(
                f"پیش‌فرض: اگر مخاطب فقط عدد «{DEFAULT_OPT_OUT_TOKEN}» (یا کد دلخواه شما) را در چت بفرستد، دیگر پیام نمی‌گیرد.",
                "sectionHint",
                True,
            )
        )
        opt_row = QHBoxLayout()
        opt_row.setSpacing(8)
        opt_row.addWidget(label("کد لغو"))
        self.opt_out_input = field_height(QLineEdit())
        self.opt_out_input.setPlaceholderText(f"پیش‌فرض {DEFAULT_OPT_OUT_TOKEN}")
        self.opt_out_input.setMaximumWidth(112)
        self.opt_out_input.setLayoutDirection(Qt.LeftToRight)
        self.opt_out_input.editingFinished.connect(self.apply_opt_out)
        self.opt_out_input.returnPressed.connect(self.apply_opt_out)
        opt_row.addWidget(self.opt_out_input)
        self.blocked_list_btn = button("لیست مسدودی‌ها")
        self.blocked_list_btn.clicked.connect(self.manage_blocked)
        opt_row.addWidget(self.blocked_list_btn)
        self.blocked_count = label("۰ مسدود", "muted")
        opt_row.addWidget(self.blocked_count)
        opt_row.addStretch(1)
        fl.addLayout(opt_row)
        compose_col.addWidget(filter_card)
        compose_col.addStretch(1)

        center_col = QVBoxLayout()
        center_col.setSpacing(10)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        center_w = QWidget()
        center_w.setObjectName("content")
        center_inner = QVBoxLayout(center_w)
        center_inner.setContentsMargins(0, 0, 0, 0)
        center_inner.setSpacing(10)

        self.send_mode_stack = QStackedWidget()

        pg_all = QWidget()
        pl = QVBoxLayout(pg_all)
        pl.setContentsMargins(0, 0, 0, 0)
        all_card, al2 = card()
        al2.addWidget(label("ارسال به همه پیوی‌ها", "sectionTitle"))
        al2.addWidget(
            label(
                "پیام سمت چپ را بنویسید؛ سپس دکمه ارسال را بزنید. همه گفتگوهای شخصی واجد شرایط، از بالا تا پایین فهرست، ارسال می‌شوند.",
                "sectionHint",
                True,
            )
        )
        self.send_all_hint = label("", "note", True)
        al2.addWidget(self.send_all_hint)
        pl.addWidget(all_card)
        pl.addStretch(1)
        self.send_mode_stack.addWidget(pg_all)

        pg_range = QWidget()
        rl_range = QVBoxLayout(pg_range)
        rl_range.setContentsMargins(0, 0, 0, 0)
        rc, rcl = card()
        rcl.addWidget(label("بازه گیرندگان", "sectionTitle"))
        self.source_hint = label(
            "شماره آغاز و پایان بر اساس ترتیب فهرست شخصی در زمان دریافت است.",
            "sectionHint",
            True,
        )
        rcl.addWidget(self.source_hint)
        range_row = QHBoxLayout()
        range_row.setSpacing(8)
        self.first = field_height(QSpinBox())
        self.first.setRange(1, MAX_RANGE_END)
        self.first.setValue(1)
        self.first.setMinimumWidth(88)
        self.last = field_height(QSpinBox())
        self.last.setRange(1, MAX_RANGE_END)
        self.last.setValue(16)
        self.last.setMinimumWidth(88)
        range_row.addWidget(label("از شماره"))
        range_row.addWidget(self.first)
        range_row.addWidget(label("تا شماره"))
        range_row.addWidget(self.last)
        range_row.addStretch(1)
        self.range_count = label("۱۶ ردیف", "muted")
        range_row.addWidget(self.range_count)
        rcl.addLayout(range_row)
        self.first.valueChanged.connect(self.range_changed)
        self.last.valueChanged.connect(self.range_changed)
        prow = QHBoxLayout()
        prow.addStretch(1)
        self.preview_btn = button("دریافت بازه", "primary")
        self.preview_btn.clicked.connect(self.request_preview)
        prow.addWidget(self.preview_btn)
        rcl.addLayout(prow)
        rl_range.addWidget(rc)
        self.send_mode_stack.addWidget(pg_range)

        pg_ch = QWidget()
        chl = QVBoxLayout(pg_ch)
        chl.setContentsMargins(0, 0, 0, 0)
        ch_card, chcl = card()
        chcl.addWidget(label("اعضای کانال", "sectionTitle"))
        self.admin_channels_btn = button("دریافت کانال‌های مدیر")
        self.admin_channels_btn.clicked.connect(self.request_admin_channels)
        chcl.addWidget(self.admin_channels_btn)
        self.channel_hint = label(
            "تب «مدیر» ایتا: کانال را تیک بزنید و «شروع ارسال» را بزنید. "
            "محدودیت ایتا: فقط حدود ۱۰۰ مشترک (معمولاً جدیدترین‌ها) در فهرست مدیر دیده می‌شود؛ "
            "بقیه از این مسیر در دسترس نیستند.",
            "note",
            True,
        )
        chcl.addWidget(self.channel_hint)
        chl.addWidget(ch_card)
        self.send_mode_stack.addWidget(pg_ch)

        pg_phone = QWidget()
        phl = QVBoxLayout(pg_phone)
        phl.setContentsMargins(0, 0, 0, 0)
        ph_card, phcl = card()
        phcl.addWidget(label("لیست شماره", "sectionTitle"))
        phone_row = QHBoxLayout()
        self.phone_sample_btn = button("فایل نمونه (اکسل)")
        self.phone_sample_btn.clicked.connect(self.open_phone_template)
        self.phone_import_btn = button("بارگذاری لیست شماره")
        self.phone_import_btn.clicked.connect(self.import_phone_list_csv)
        phone_row.addWidget(self.phone_sample_btn)
        phone_row.addWidget(self.phone_import_btn, 1)
        phcl.addLayout(phone_row)
        self.phone_csv_hint = label(
            "Excel (.xlsx) یا CSV UTF-8 — ستون phone؛ first_name، last_name و index اختیاری.",
            "sectionHint",
            True,
        )
        phcl.addWidget(self.phone_csv_hint)
        self.phone_disclaimer = label(PHONE_LIST_DISCLAIMER, "note", True)
        phcl.addWidget(self.phone_disclaimer)
        phl.addWidget(ph_card)
        self.send_mode_stack.addWidget(pg_phone)

        pg_date = QWidget()
        dtl = QVBoxLayout(pg_date)
        dtl.setContentsMargins(0, 0, 0, 0)
        d_card, dcl = card()
        dcl.addWidget(label("بازه تاریخ آخرین پیام", "sectionTitle"))
        dcl.addWidget(
            label(
                "تاریخ آخرین پیام در لیست پیوی (مثل ۱۴۰۴/۰۶/۱۷). حداقل یکی از «از» یا «تا» را فعال کنید؛ "
                "فقط از: همان روز به بعد · فقط تا: همان روز و قبل‌تر · هر دو: بازهٔ بسته.",
                "sectionHint",
                True,
            )
        )
        from_row = QHBoxLayout()
        from_row.setSpacing(8)
        self.date_use_from = QCheckBox("از تاریخ")
        self.date_use_from.setChecked(True)
        self.date_range_from = JalaliDateSelector()
        from_row.addWidget(self.date_use_from)
        from_row.addWidget(self.date_range_from, 1)
        dcl.addLayout(from_row)
        to_row = QHBoxLayout()
        to_row.setSpacing(8)
        self.date_use_to = QCheckBox("تا تاریخ")
        self.date_use_to.setChecked(False)
        self.date_range_to = JalaliDateSelector()
        to_row.addWidget(self.date_use_to)
        to_row.addWidget(self.date_range_to, 1)
        dcl.addLayout(to_row)
        today = date.today()
        if _jdatetime_spec_ok():
            self.date_range_from.set_gregorian(today - timedelta(days=14))
            self.date_range_to.set_gregorian(today)
        self.date_use_from.toggled.connect(self._on_date_filter_toggled)
        self.date_use_to.toggled.connect(self._on_date_filter_toggled)
        self._on_date_filter_toggled()
        self.date_jdatetime_warning = label(
            "برای تاریخ شمسی بسته jdatetime لازم است: pip install -r requirements.txt",
            "error",
            True,
        )
        self.date_jdatetime_warning.setVisible(not _jdatetime_spec_ok())
        dcl.addWidget(self.date_jdatetime_warning)
        self.date_range_from.value_changed.connect(self.update_controls)
        self.date_range_to.value_changed.connect(self.update_controls)
        self.date_range_hint = label("", "muted", True)
        dcl.addWidget(self.date_range_hint)
        prow = QHBoxLayout()
        prow.addStretch(1)
        self.date_range_preview_btn = button("دریافت گیرندگان", "primary")
        self.date_range_preview_btn.clicked.connect(self.request_date_range_preview)
        prow.addWidget(self.date_range_preview_btn)
        dcl.addLayout(prow)
        dtl.addWidget(d_card)
        dtl.addStretch(1)
        self.send_mode_stack.addWidget(pg_date)

        center_inner.addWidget(self.send_mode_stack)

        rec_shared, rsl = card()
        rsl.addWidget(label("فهرست گیرندگان", "sectionTitle"))
        self.review_note = label("", "note", True)
        rsl.addWidget(self.review_note)
        search_row = QHBoxLayout()
        self.search_people = field_height(QLineEdit())
        self.search_people.setPlaceholderText("جست‌وجو در صفحه فعلی…")
        self.search_people.textChanged.connect(self.filter_people)
        search_row.addWidget(self.search_people, 1)
        rsl.addLayout(search_row)
        select_row = QHBoxLayout()
        self.selection_count = label("۰ گیرنده انتخاب شده", "sectionHint")
        select_row.addWidget(self.selection_count, 1)
        self.select_all_btn = button("انتخاب همه")
        self.select_all_btn.clicked.connect(self.select_all_range)
        select_row.addWidget(self.select_all_btn)
        self.clear_selection = button("پاک‌کردن انتخاب")
        self.clear_selection.clicked.connect(self.unselect_all)
        select_row.addWidget(self.clear_selection)
        rsl.addLayout(select_row)
        self.block_selected_btn = button("مسدود کردن انتخاب‌شده")
        block_sel_row = QHBoxLayout()
        block_sel_row.addStretch(1)
        block_sel_row.addWidget(self.block_selected_btn)
        rsl.addLayout(block_sel_row)
        self.people = QListWidget()
        self.people.setMinimumHeight(160)
        self.people.setMaximumHeight(220)
        self.people.setAlternatingRowColors(True)
        self.people.itemChanged.connect(self.selection_changed)
        rsl.addWidget(self.people)
        self.people.hide()
        self.preview_pager = QWidget()
        pr = QHBoxLayout(self.preview_pager)
        pr.setContentsMargins(0, 0, 0, 0)
        self.preview_prev = button("قبلی")
        self.preview_next = button("بعدی")
        self.preview_page_label = label("", "muted")
        self.preview_page_label.setAlignment(Qt.AlignCenter)
        self.preview_prev.clicked.connect(lambda: self.change_preview_page(-1))
        self.preview_next.clicked.connect(lambda: self.change_preview_page(1))
        pr.addWidget(self.preview_prev)
        pr.addWidget(self.preview_page_label, 1)
        pr.addWidget(self.preview_next)
        rsl.addWidget(self.preview_pager)
        self.preview_pager.hide()
        self.empty_hint = label("بازه را مشخص کنید و «دریافت بازه» را بزنید.", "empty", True)
        self.empty_hint.setAlignment(Qt.AlignCenter)
        rsl.addWidget(self.empty_hint)
        self.recipients_shared = rec_shared
        center_inner.addWidget(rec_shared)

        status, sl = card()
        row = QHBoxLayout()
        row.addWidget(label("وضعیت ارسال", "sectionTitle"))
        row.addStretch(1)
        self.campaign_status = label("بدون عملیات", "statusPill")
        row.addWidget(self.campaign_status)
        sl.addLayout(row)
        metric_row = QHBoxLayout()
        self.metrics = []
        for title, kind in (("گیرنده", "total"), ("ثبت ارسال", "sent"), ("در انتظار", "pending")):
            metric = QFrame()
            metric.setObjectName("metric")
            metric.setProperty("metric", kind)
            layout = QVBoxLayout(metric)
            layout.setContentsMargins(8, 9, 8, 9)
            layout.setSpacing(1)
            n = label("۰", "metricValue")
            n.setProperty("metric", kind)
            n.setAlignment(Qt.AlignCenter)
            cap = label(title, "metricLabel")
            cap.setAlignment(Qt.AlignCenter)
            layout.addWidget(n)
            layout.addWidget(cap)
            metric_row.addWidget(metric)
            self.metrics.append(n)
        sl.addLayout(metric_row)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        sl.addWidget(self.progress)
        self.progress_text = label("هنوز ارسال آغاز نشده است.", "sectionHint")
        sl.addWidget(self.progress_text)
        self.status_table = QTableWidget(0, 2)
        self.status_table.setHorizontalHeaderLabels(["مخاطب", "وضعیت"])
        self.status_table.verticalHeader().hide()
        self.status_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.status_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.status_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.status_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.status_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.status_table.setMinimumHeight(100)
        self.status_table.setMaximumHeight(150)
        self.status_table.itemSelectionChanged.connect(self.update_controls)
        sl.addWidget(self.status_table)
        self.status_table.hide()
        self.status_pager = QWidget()
        sr = QHBoxLayout(self.status_pager)
        sr.setContentsMargins(0, 0, 0, 0)
        self.status_prev = button("قبلی")
        self.status_next = button("بعدی")
        self.status_unknown = button("نامشخص")
        self.status_page_label = label("", "muted")
        self.status_page_label.setAlignment(Qt.AlignCenter)
        self.status_prev.clicked.connect(lambda: self.change_status_page(-1))
        self.status_next.clicked.connect(lambda: self.change_status_page(1))
        self.status_unknown.clicked.connect(self.jump_unknown)
        sr.addWidget(self.status_prev)
        sr.addWidget(self.status_page_label, 1)
        sr.addWidget(self.status_next)
        sr.addWidget(self.status_unknown)
        sl.addWidget(self.status_pager)
        self.status_pager.hide()
        self.empty_status = label("هنوز عملیاتی شروع نشده است.", "empty", True)
        self.empty_status.setAlignment(Qt.AlignCenter)
        sl.addWidget(self.empty_status)
        self.pause_reason = label("", "error", True)
        self.pause_reason.hide()
        sl.addWidget(self.pause_reason)
        self.stop_btn = button("توقف", "danger")
        self.stop_btn.clicked.connect(self.stop)
        self.close_browser_btn = button("بستن مرورگر")
        self.close_browser_btn.clicked.connect(lambda: self.perform(self.engine.close_browser))
        self.resume_btn = button("ادامه پس از رفع مشکل")
        self.resume_btn.clicked.connect(self.resume)
        self.resume_btn.hide()
        self.cancel_btn = button("لغو باقیمانده")
        self.cancel_btn.clicked.connect(self.cancel)
        self.cancel_btn.hide()
        center_inner.addWidget(status)

        report, rep = card()
        rep.addWidget(label("گزارش عملیات", "sectionTitle"))
        self.log = QPlainTextEdit()
        opt = QTextOption()
        opt.setAlignment(Qt.AlignRight)
        opt.setTextDirection(Qt.RightToLeft)
        self.log.document().setDefaultTextOption(opt)
        self.log.setObjectName("log")
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(80)
        self.log.setMaximumHeight(120)
        self.log.setPlainText("آماده برای دریافت فهرست")
        rep.addWidget(self.log)
        center_inner.addWidget(report)

        scroll.setWidget(center_w)
        center_col.addWidget(scroll, 1)

        nav_col = QVBoxLayout()
        nav_col.setContentsMargins(0, 0, 0, 0)
        self.nav_sidebar = QFrame()
        self.nav_sidebar.setObjectName("navSidebar")
        nav_inner = QVBoxLayout(self.nav_sidebar)
        nav_inner.setContentsMargins(14, 16, 14, 14)
        nav_inner.setSpacing(8)
        nav_title = label("نوع ارسال", "navTitle")
        nav_inner.addWidget(nav_title)
        self.nav_menu = QListWidget()
        self.nav_menu.setObjectName("navMenu")
        self.nav_menu.setSpacing(2)
        self.nav_menu.setMinimumWidth(200)
        for mode_id, title in SEND_MODES:
            item = QListWidgetItem(title)
            item.setData(Qt.UserRole, mode_id)
            self.nav_menu.addItem(item)
        self.nav_menu.setCurrentRow(0)
        self.nav_menu.currentRowChanged.connect(self._on_nav_mode_changed)
        nav_inner.addWidget(self.nav_menu, 1)
        nav_col.addWidget(self.nav_sidebar, 1)

        # RTL: اولین ستون راست، آخرین چپ — سایدبار راست، پیام چپ
        body.addLayout(nav_col, 3)
        body.addLayout(center_col, 7)
        body.addLayout(compose_col, 4)

        lay.addLayout(body, 1)

        footer, fl = card()
        fl.setContentsMargins(12, 7, 12, 7)
        self.error = label("", "error", True)
        self.error.hide()
        fl.addWidget(self.error)
        fr = QHBoxLayout()
        self.footer_state = label("ابتدا پیام را بنویسید.", "muted", True)
        fr.addWidget(self.footer_state, 1)
        self.main_retry_license_btn = button("تلاش مجدد")
        self.main_retry_license_btn.clicked.connect(self.run_license_validate)
        fr.addWidget(self.main_retry_license_btn)
        self.send_all_btn = button("ارسال به همه پیوی‌ها")
        self.send_all_btn.setMinimumHeight(36)
        self.send_all_btn.clicked.connect(self.send_all)
        self.send_date_range_all_btn = button("ارسال به همه گیرندگان این بازه")
        self.send_date_range_all_btn.setMinimumHeight(36)
        self.send_date_range_all_btn.clicked.connect(self.send_date_range_all)
        self.send_btn = button("شروع ارسال", "primary")
        self.send_btn.setMinimumHeight(36)
        self.send_btn.clicked.connect(self.send)
        fr.addWidget(self.stop_btn)
        fr.addWidget(self.close_browser_btn)
        fr.addWidget(self.cancel_btn)
        fr.addWidget(self.resume_btn)
        fr.addWidget(self.send_all_btn)
        fr.addWidget(self.send_date_range_all_btn)
        fr.addWidget(self.send_btn)
        fl.addLayout(fr)
        lay.addWidget(footer)

        self.send_mode_stack.setCurrentIndex(0)
        return page

    def fail(self, message):
        phase = getattr(self, "_app_phase", "main")
        if phase == "license":
            self._fail_license_onboard(message)
            return
        if phase == "login":
            self._fail_login_onboard(message)
            return
        if not hasattr(self, "error"):
            return
        if message in (None, ""):
            self.error.setText("")
            self.error.setVisible(False)
            return
        if isinstance(message, (LicenseAPIError, LicenseOfflineError)):
            text = explain_license_error(message)
        else:
            raw = str(message)
            text = explain_license_error(raw) if _looks_like_license_issue(raw) else raw
        self.error.setText(text)
        self.error.setVisible(bool(text))

    def perform(self, function):
        self.fail("")
        try: function()
        except Exception as exc: self.fail(exc)
        self.refresh()

    def reload_accounts(self):
        if hasattr(self, "accounts"):
            self.accounts.blockSignals(True)
            self.accounts.clear()
            for r in self.store.list():
                self.accounts.addItem(r["name"], r["id"])
            self.accounts.setCurrentIndex(self.accounts.findData(self.store.current))
            self.accounts.blockSignals(False)
        self._reload_login_onboard_accounts()
        if hasattr(self, "send_key_combo"):
            self.send_key_combo.blockSignals(True)
            self.send_key_combo.setCurrentIndex(self.send_key_combo.findData(self.store.send_key()))
            self.send_key_combo.blockSignals(False)

    def change_send_key(self,index):
        if index < 0:return
        if self.engine.view(self.preview_page,self.status_page,PAGE_SIZE)["busy"]:
            self.reload_accounts();return
        try:
            key=self.send_key_combo.itemData(index);self.store.set_send_key(key);self.engine.send_key=key;self.fail("")
        except Exception as exc:
            self.fail(exc);self.reload_accounts()

    def reset_composer(self):
        self.message.clear();self.clear_media();self.mode_combo.setCurrentIndex(0);self.people.clear();self.people.hide();self.empty_hint.show();self.preview_token=None;self.preview_items=[];self.checked_ids.clear();self.preview_page=0;self.status_page=0;self.rendered_preview_page=None;self.last_state_json=None;self.last_logs=None;self.fail("")

    def change_account(self,index):
        if index < 0:return
        account_id=self.accounts.itemData(index)
        if account_id==self.active_account_id:return
        if self.engine.view(self.preview_page,self.status_page,PAGE_SIZE)["busy"]:
            self.reload_accounts();return
        if (self.message.toPlainText().strip() or self.media_file) and QMessageBox.question(self,"تغییر حساب","پیش‌نویس این فرم با تغییر حساب پاک می‌شود. گزارش ذخیره‌شده حساب فعلی باقی می‌ماند. ادامه می‌دهید؟")!=QMessageBox.Yes:
            self.reload_accounts();return
        self.switch_to(account_id)

    def switch_to(self,account_id):
        old=self.active_account_id
        try:
            self.store.select(account_id)
        except Exception as exc:
            self.store.select(old); self.reload_accounts();self.fail(exc);return
        self.active_account_id = account_id
        self.rebuild_engine()
        self.reset_composer()
        self.reload_accounts()
        self.run_license_validate()
        self.sync_opt_out_from_engine()
        self.refresh()

    def add_account(self):
        if self.engine.view(self.preview_page,self.status_page,PAGE_SIZE)["busy"]:return
        if self.license.enforce and self.license.offline:
            self.fail("برای افزودن حساب اینترنت را وصل کنید.")
            return
        code=self.prompt_activation_code()
        if not code:return
        name,ok=QInputDialog.getText(self,"حساب جدید","نام محلی حساب (برای تشخیص آن در برنامه):")
        if not ok:return
        if (self.message.toPlainText().strip() or self.media_file) and QMessageBox.question(self,"حساب جدید","پیش‌نویس این فرم پاک می‌شود. ادامه می‌دهید؟")!=QMessageBox.Yes:return
        try:
            result=self.license.redeem(code)
            license_id=result.get("license_id")
            if not license_id:
                raise LicenseAPIError("پاسخ سرور نامعتبر است.")
            account_id=self.store.add(name, license_id, result.get("status", "pending_bind"))
            self._save_license_token_from_redeem(account_id, result)
            self.active_account_id=account_id
            self.store.select(account_id)
            self.rebuild_engine()
            self.reset_composer()
            self.reload_accounts()
            self.run_license_validate()
            if self.active_account_id==account_id:
                self.login()
        except LicenseOfflineError as exc:
            self.license.offline=True
            self.run_license_validate()
            self.fail(exc)
        except Exception as exc:self.fail(exc)

    def login(self):
        self.perform(
            lambda: self.engine.begin(
                "در انتظار ورود",
                self.engine.login,
                allow_pending_bind=True,
            )
        )
    def inspect_account(self):
        self.perform(lambda:self.engine.begin("مشاهده حساب",self.engine.inspect_account))
    def range_changed(self):
        if not hasattr(self,"people"):return
        n=self.last.value()-self.first.value()+1
        self.range_count.setText(
            f"{fa(n)} ردیف"
            if 1 <= n <= MAX_RANGE_SIZE and 1 <= self.first.value() <= self.last.value() <= MAX_RANGE_END
            else "بازه نامعتبر"
        )
        with self.engine.mutex:
            if not self.engine.busy:
                self.engine.preview=[];self.engine.preview_token=None;self.engine.preview_source="personal"
        self.preview_token=None;self.preview_items=[];self.checked_ids.clear();self.preview_page=0;self.rendered_preview_page=None;self.render_preview([])
        self.view_cache=self.engine.view(self.preview_page,self.status_page,PAGE_SIZE);self.update_controls()

    def confirm_phone_list_disclaimer(self, title="لیست شماره"):
        box=QMessageBox(self)
        box.setWindowTitle(title)
        box.setIcon(QMessageBox.Warning)
        box.setText(PHONE_LIST_DISCLAIMER)
        box.setStandardButtons(QMessageBox.Ok | QMessageBox.Cancel)
        ok_btn=box.button(QMessageBox.Ok)
        if ok_btn:
            ok_btn.setText("متوجه شدم")
        cancel_btn=box.button(QMessageBox.Cancel)
        if cancel_btn:
            cancel_btn.setText("انصراف")
        return box.exec()==QMessageBox.Ok

    def _template_path(self, filename: str) -> Path | None:
        local = RESOURCES / filename
        if local.is_file():
            return local.resolve()
        cache_dir = APP / "templates"
        cache_dir.mkdir(parents=True, exist_ok=True)
        cached = cache_dir / filename
        if cached.is_file():
            return cached.resolve()
        url = f"{API_BASE.rstrip('/')}/downloads/{filename}"
        try:
            import urllib.request

            req = urllib.request.Request(url, headers={"User-Agent": "EitaaSenderDesktop/1.0"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                cached.write_bytes(resp.read())
            return cached.resolve()
        except Exception as exc:
            self.fail(f"دانلود فایل نمونه از سرور ممکن نشد ({url}): {exc}")
            return None

    def open_phone_template(self):
        xlsx = self._template_path("phone-list-template.xlsx")
        if xlsx is None:
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(xlsx)))
        csv_hint = self._template_path("phone-list-template.csv")
        self.fail("")
        extra = ""
        if csv_hint is not None:
            extra = f"\nفایل CSV برای بارگذاری: {csv_hint}"
        QMessageBox.information(
            self,
            "فایل نمونه",
            "الگوی اکسل باز شد. می‌توانید همان .xlsx را ویرایش کنید و مستقیم در برنامه بارگذاری کنید، "
            "یا در صورت تمایل CSV UTF-8 ذخیره کنید."
            + extra,
        )

    def import_phone_list_csv(self):
        if getattr(self, "_app_phase", "main") == "main":
            self._select_send_mode("phone_list", clear_preview=True)
        if not self.license_allows_operations():
            self.fail("برای بارگذاری، لایسنس و اتصال اینترنت را بررسی کنید.")
            return
        if self.engine.view(self.preview_page,self.status_page,PAGE_SIZE).get("busy"):
            return
        if not self.confirm_phone_list_disclaimer("بارگذاری لیست شماره"):
            return
        dialog = QFileDialog(self, "بارگذاری لیست شماره")
        dialog.setFileMode(QFileDialog.ExistingFile)
        dialog.setNameFilters(PHONE_LIST_FILE_FILTERS)
        dialog.selectNameFilter(PHONE_LIST_FILE_FILTERS[0])
        if not dialog.exec():
            return
        chosen = dialog.selectedFiles()
        if not chosen:
            return
        path = chosen[0]
        try:
            self.engine.import_phone_list(path)
            self.preview_token=None
            self.preview_items=[]
            self.checked_ids.clear()
            self.preview_page=0
            self.rendered_preview_page=None
            self.fail("")
        except Exception as exc:
            self.fail(exc)
        self.refresh()

    def request_date_range_preview(self):
        if getattr(self, "_app_phase", "main") == "main":
            self._select_send_mode("by_date", clear_preview=True)
        if not self.license_allows_operations():
            self.fail("برای دریافت گیرندگان، لایسنس و اتصال اینترنت را بررسی کنید.")
            return
        if self.engine.view(self.preview_page, self.status_page, PAGE_SIZE).get("busy"):
            return
        try:
            start, end = self._parsed_by_date_range()
        except Exception as exc:
            self.fail(exc)
            return
        self.date_range_hint.setText(
            f"{format_date_range_filter(start, end)} · بر اساس روز محلی سیستم"
        )
        with self.engine.mutex:
            self.engine.preview = []
            self.engine.preview_token = None
            self.engine.preview_source = "personal_date_range"
        self.preview_token = None
        self.preview_items = []
        self.checked_ids.clear()
        self.preview_page = 0
        self.rendered_preview_page = None
        self.render_preview([])
        self.perform(
            lambda: self.engine.begin(
                "دریافت گیرندگان بازه تاریخ",
                lambda: self.engine.discover_date_range(start, end),
            )
        )

    def request_preview(self):
        first,last=self.first.value(),self.last.value()
        if not (1 <= first <= last <= MAX_RANGE_END and last - first + 1 <= MAX_RANGE_SIZE):
            self.fail(
                f"بازه باید صعودی باشد (از ۱ تا {fa(MAX_RANGE_END)}؛ حداکثر {fa(MAX_RANGE_SIZE)} ردیف در یک دریافت)."
            )
            return
        with self.engine.mutex:
            self.engine.preview=[];self.engine.preview_token=None;self.engine.preview_source="personal"
        self.preview_token=None;self.preview_items=[];self.checked_ids.clear();self.preview_page=0;self.rendered_preview_page=None;self.render_preview([])
        self.perform(lambda:self.engine.begin("دریافت بازه",lambda:self.engine.discover(first,last)))

    def request_admin_channels(self):
        if getattr(self, "_app_phase", "main") == "main":
            self._select_send_mode("channel", clear_preview=True)
        if not self.license_allows_operations():
            self.fail("برای دریافت کانال‌ها، لایسنس و اتصال اینترنت را بررسی کنید.")
            return
        if self.engine.view(self.preview_page, self.status_page, PAGE_SIZE).get("busy"):
            return
        with self.engine.mutex:
            self.engine.preview = []
            self.engine.preview_token = None
            self.engine.preview_source = "personal"
        self.preview_token = None
        self.preview_items = []
        self.checked_ids.clear()
        self.preview_page = 0
        self.rendered_preview_page = None
        self.render_preview([])
        self.perform(lambda: self.engine.begin("دریافت کانال‌های مدیر", self.engine.discover_admin_channels))

    def change_preview_page(self,delta):
        n=self.view_cache.get("preview_pages",1)
        self.preview_page=max(0,min(self.preview_page+delta,n-1));self.refresh()

    def change_status_page(self,delta):
        n=(self.view_cache.get("state") or {}).get("pages",1)
        self.status_page=max(0,min(self.status_page+delta,n-1));self.refresh()

    def jump_unknown(self):
        idx=(self.view_cache.get("state") or {}).get("unknown_page")
        if idx is not None:self.status_page=idx;self.refresh()

    def filter_people(self,value):
        term=value.strip().casefold()
        for i in range(self.people.count()):
            item=self.people.item(i);item.setHidden(bool(term) and term not in item.text().casefold())
        self.update_controls()

    def select_all_range(self):
        if self.engine.view(self.preview_page,self.status_page,PAGE_SIZE).get("busy") or not self.view_cache.get("preview_token"):return
        try:ids=self.engine.preview_ids(self.view_cache.get("preview_token"))
        except Exception as exc:self.fail(exc);return
        if not ids:return
        msg=f"همه {fa(len(ids))} ردیف فهرست، شامل تمام صفحه‌ها و موارد خارج از جست‌وجو، انتخاب شوند؟\nفقط در صورت انتظار دریافت پیام تأیید کنید."
        if QMessageBox.question(self,"انتخاب گیرندگان",msg)!=QMessageBox.Yes:return
        blocked=set(self.engine.blocked_ids())
        self.checked_ids.update(i for i in ids if i not in blocked);self.render_preview(self.preview_items)

    def unselect_all(self):
        self.checked_ids.clear();self.render_preview(self.preview_items)
    def kind(self):return self.mode_combo.currentData() or "text"
    def clear_media(self):
        self.media_file=None;self.media_kind=None;self.file_label.setText("فایلی انتخاب نشده است");self.image_preview.clear();self.image_preview.hide()
    def mode_changed(self):
        kind=self.kind();self.clear_media();self.media_box.setVisible(kind!="text");self.message_label.setText("کپشن (اختیاری)" if kind!="text" else "متن پیام")
        self.pick_media_btn.setText("انتخاب "+MEDIA_LABELS.get(kind,"فایل")+"…")
        notes={"image":"PNG، JPEG یا WEBP؛ حداکثر ۸ مگابایت؛ ارسال خودکار.","video":"MP4، WebM، MOV یا MKV؛ حداکثر ۱۰۰ مگابایت (محدودیت محلی برنامه).","audio":"MP3، M4A، AAC، WAV، OGG، OPUS یا FLAC؛ حداکثر ۱۰۰ مگابایت. صوت به‌صورت فایل پیوست، نه ویس ضبط‌شده، ارسال می‌شود."}
        self.media_note.setText(notes.get(kind,""));self.update_controls()
    def text_changed(self):
        text=self.message.toPlainText()
        if len(text)>4000:
            self.message.blockSignals(True);self.message.setPlainText(text[:4000]);self.message.blockSignals(False);text=text[:4000]
        extra=0
        if hasattr(self,"opt_out_footer_cb") and self.opt_out_footer_cb.isChecked():
            extra=len(OPT_OUT_FOOTER_JOIN+opt_out_footer_suffix(self.engine.effective_opt_out_token()))
        total=len(text)+extra
        suffix=f" (+{fa(extra)} متن لغو)" if extra else ""
        warn=" — بیش از حد!" if total>4000 else ""
        self.char_count.setText(f"{fa(len(text))} / ۴۰۰۰{suffix}{warn}");self.update_controls()
    def pick_media(self):
        kind=self.kind()
        filters={"image":"تصاویر (*.png *.jpg *.jpeg *.webp)","video":"ویدیو (*.mp4 *.webm *.mov *.mkv)","audio":"فایل صوتی (*.mp3 *.m4a *.aac *.wav *.ogg *.opus *.flac)"}
        if kind not in filters:return
        name,_=QFileDialog.getOpenFileName(self,"انتخاب "+MEDIA_LABELS[kind],"",filters[kind])
        if not name:return
        try:
            info=media_info(name,kind);path=info["path"]
            pix=None
            if kind=="image":
                pix=QPixmap(str(path))
                if pix.isNull():raise ValueError("تصویر قابل نمایش نیست.")
            self.media_file=path;self.media_kind=kind;size=info["size"]
            size_label=(fa(f"{size/(1024*1024):.1f}")+" مگابایت") if size>=1024*1024 else (fa(f"{size/1024:.1f}")+" کیلوبایت")
            self.file_label.setText(path.name+"  |  "+size_label)
            if pix is not None:self.image_preview.setPixmap(pix.scaled(430,135,Qt.KeepAspectRatio,Qt.SmoothTransformation));self.image_preview.show()
            else:self.image_preview.clear();self.image_preview.hide()
            self.fail("")
        except Exception as exc:self.fail(exc)
        self.update_controls()

    def selected_ids(self):
        return list(self.checked_ids)
    def selection_changed(self,item):
        pid=item.data(Qt.UserRole)
        if item.checkState()==Qt.Checked:self.checked_ids.add(pid)
        else:self.checked_ids.discard(pid)
        self.fail("");self.update_controls()
    def render_preview(self,items):
        blocked_set=set(self.view_cache.get("blocked_ids") or [])
        self.people.blockSignals(True);self.people.clear()
        for i,r in enumerate(items):
            rank=r.get("rank",i+1)
            pid=r["id"]
            is_blocked=bool(r.get("blocked")) or pid in blocked_set
            show_id=r.get("phone") or pid
            text=f"{fa(rank)}  |  {r['name']}  ·  {show_id}"
            if is_blocked:text+="  ·  مسدود"
            item=QListWidgetItem(text)
            item.setData(Qt.UserRole,pid)
            if is_blocked:
                self.checked_ids.discard(pid)
                item.setFlags(item.flags() & ~Qt.ItemIsUserCheckable)
                item.setToolTip("در لیست مسدودی برنامه؛ ارسال نمی‌شود.")
            else:
                item.setFlags(item.flags()|Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Checked if pid in self.checked_ids else Qt.Unchecked)
                if r.get("consent_at"):
                    item.setToolTip("رضایت: "+r["consent_at"]+" | "+r.get("consent_source",""))
                elif r.get("phone"):
                    tip="شماره: "+str(r["phone"])
                    if r.get("peer_id"):
                        tip+=" | شناسه ایتا: "+str(r["peer_id"])
                    item.setToolTip(tip)
                elif r.get("channel_name"):
                    item.setToolTip("کانال: "+str(r["channel_name"])+" | شناسه: "+str(r["id"]))
                elif r.get("last_msg_jalali"):
                    item.setToolTip("آخرین پیام: "+str(r["last_msg_jalali"]))
            self.people.addItem(item)
        self.people.blockSignals(False);self.empty_hint.setVisible(not items);self.people.setVisible(bool(items))
        self.filter_people(self.search_people.text());self.update_controls()
    def send(self):
        ids=self.selected_ids()
        if not ids:return
        imported=self.view_cache.get("preview_source")=="consent_csv"
        phone_list=self.view_cache.get("preview_source")=="phone_list"
        admin_channels=self.view_cache.get("preview_source")=="admin_channels"
        if admin_channels:
            prompt=(
                f"{fa(len(ids))} کانال انتخاب شده است.\n"
                f"{EITAA_CHANNEL_SUBSCRIBER_LIMIT_NOTE}\n\n"
                "برنامه برای هر مشترکِ قابل‌دیدن در فهرست ایتا، پیام خصوصی ارسال می‌کند.\n"
                "مسدودی برنامه و شاخص لغو (مثلاً ۱۲) رعایت می‌شود.\nادامه می‌دهید؟"
            )
            if QMessageBox.question(self,"شروع ارسال به مشترکین کانال",prompt)!=QMessageBox.Yes:
                return
            payload={
                "preview_token":self.view_cache.get("preview_token"),
                "channel_ids":ids,
                "reviewed_recipients":True,
                "message":self.message.toPlainText(),
                "media_type":self.kind(),
                "media_path":str(self.media_file) if self.kind()!="text" and self.media_file else None,
            }
            try:
                self.engine.prepare_channel_subscribers(payload)
            except Exception as exc:
                self.fail(exc)
            self.refresh()
            return
        if phone_list and not self.confirm_phone_list_disclaimer("شروع ارسال لیست شماره"):
            return
        action="پیام برای هر مخاطب به‌صورت خودکار در ایتا ارسال می‌شود."
        if phone_list:
            action+=" برای هر شماره، مخاطب در ایتا افزوده یا باز می‌شود."
        prompt=f"{fa(len(ids))} نفر انتخاب شده‌اند.\nآیا همه گیرندگان انتظار دریافت این پیام را دارند؟\n{action}\nپیش‌نویس قبلی همان گفت‌وگو پاک می‌شود."
        if QMessageBox.question(self,"بررسی گیرندگان",prompt)!=QMessageBox.Yes:return
        payload={"preview_token":self.view_cache.get("preview_token"),"ids":ids,"reviewed_recipients":True,"consent_roster_reviewed":imported,"phone_list_acknowledged":phone_list,"message":self.message.toPlainText(),"media_type":self.kind(),"media_path":str(self.media_file) if self.kind()!="text" and self.media_file else None}
        try:
            self.engine.prepare(payload)
        except DuplicateRecipientsError as exc:
            self.review_duplicates(payload,exc)
        except Exception as exc:
            self.fail(exc)
        self.refresh()

    def send_all(self):
        has_content=bool(self.media_file) if self.kind()!="text" else bool(self.message.toPlainText().strip())
        if not has_content:return
        prompt=("پیام به همه گفتگوهای شخصی واجد شرایط، از بالای فهرست تا انتها، بدون دریافت بازه ارسال می‌شود.\n"
                "اعلان رسمی، تبلیغ و پیام‌های ذخیره‌شده رد می‌شوند. گفتگوهایی که همین پیام را قبلاً گرفته‌اند رد می‌شوند.\n"
                "ادامه می‌دهید؟")
        if QMessageBox.question(self,"ارسال به همه پیوی‌ها",prompt)!=QMessageBox.Yes:return
        payload={"reviewed_recipients":True,"message":self.message.toPlainText(),"media_type":self.kind(),
                 "media_path":str(self.media_file) if self.kind()!="text" and self.media_file else None}
        try:
            self.engine.prepare_walk(payload)
        except Exception as exc:
            self.fail(exc)
        self.refresh()

    def _on_date_filter_toggled(self, *_args):
        use_from = self.date_use_from.isChecked()
        use_to = self.date_use_to.isChecked()
        if not use_from and not use_to:
            if self.sender() is self.date_use_from:
                self.date_use_to.blockSignals(True)
                self.date_use_to.setChecked(True)
                self.date_use_to.blockSignals(False)
                use_to = True
            else:
                self.date_use_from.blockSignals(True)
                self.date_use_from.setChecked(True)
                self.date_use_from.blockSignals(False)
                use_from = True
        self.date_range_from.setEnabled(use_from)
        self.date_range_to.setEnabled(use_to)
        self.update_controls()

    def _parsed_by_date_range(self):
        if not self.date_use_from.isChecked() and not self.date_use_to.isChecked():
            raise ValueError("حداقل یکی از «از تاریخ» یا «تا تاریخ» را فعال کنید.")
        start = end = None
        try:
            if self.date_use_from.isChecked():
                start = self.date_range_from.to_gregorian()
            if self.date_use_to.isChecked():
                end = self.date_range_to.to_gregorian()
        except ImportError as exc:
            raise ValueError(
                "ماژول jdatetime برای تاریخ شمسی در دسترس نیست. در محیط توسعه: pip install jdatetime"
            ) from exc
        except ValueError as exc:
            raise ValueError("تاریخ شمسی انتخاب‌شده نامعتبر است.") from exc
        if start is not None and end is not None and start > end:
            raise ValueError("تاریخ شروع نباید بعد از تاریخ پایان باشد.")
        return start, end

    def send_date_range_all(self):
        has_content = bool(self.media_file) if self.kind() != "text" else bool(self.message.toPlainText().strip())
        if not has_content:
            self.fail("ابتدا متن یا رسانهٔ پیام را بنویسید.")
            return
        if self.engine.view(self.preview_page, self.status_page, PAGE_SIZE).get("busy"):
            return
        try:
            start, end = self._parsed_by_date_range()
        except Exception as exc:
            self.fail(exc)
            return
        prompt = (
            f"پیام به پیوی‌هایی که آخرین پیامشان در بازه «{format_date_range_filter(start, end)}» است ارسال می‌شود.\n"
            "فهرست شخصی از بالا اسکن می‌شود (بدون «دریافت گیرندگان»).\n"
            "تاریخ از برچسب ردیف لیست خوانده می‌شود؛ مسدودی و سابقهٔ همین پیام اعمال می‌شود.\nادامه می‌دهید؟"
        )
        if QMessageBox.question(self, "ارسال به همه گیرندگان بازه", prompt) != QMessageBox.Yes:
            return
        payload = {
            "reviewed_recipients": True,
            "date_range_start": start.isoformat() if start else None,
            "date_range_end": end.isoformat() if end else None,
            "message": self.message.toPlainText(),
            "media_type": self.kind(),
            "media_path": str(self.media_file) if self.kind() != "text" and self.media_file else None,
        }
        try:
            self.engine.prepare_date_range_walk(payload)
        except Exception as exc:
            self.fail(exc)
        self.refresh()

    def review_duplicates(self,payload,exc):
        def names(rows):
            return "، ".join(r["name"] for r in rows[:8])+(" …" if len(rows)>8 else "")
        lines=[]
        if exc.submitted:lines.append(f"{fa(len(exc.submitted))} گیرنده با ارسال ثبت‌شده: {names(exc.submitted)}")
        if exc.uncertain:lines.append(f"{fa(len(exc.uncertain))} گیرنده با ارسال نامشخص: {names(exc.uncertain)}. ابتدا سابقه را بررسی کنید.")
        blocked={r["id"] for r in (*exc.submitted,*exc.uncertain)}
        remaining=[i for i in payload["ids"] if i not in blocked]
        prompt="\n\n".join(lines)
        if remaining:
            prompt+=f"\n\nاین گیرندگان رد شوند و فقط {fa(len(remaining))} مخاطب بدون سابقه در صف قرار بگیرند؟"
            if QMessageBox.question(self,"بررسی سابقه ارسال",prompt)!=QMessageBox.Yes:return
            payload=dict(payload,ids=remaining)
        elif len(payload["ids"])==1 and len(exc.submitted)==1 and not exc.uncertain:
            prompt+="\n\nآیا مخاطب مجدداً همین پیام را انتظار دارد؟ پیام دوباره به‌صورت خودکار ارسال می‌شود."
            if QMessageBox.question(self,"ارسال مجدد",prompt)!=QMessageBox.Yes:return
            payload=dict(payload,manual_repeat_id=payload["ids"][0])
        else:
            prompt+="\n\nبرنامه قبلاً برای این مخاطبان «ارسال شده» ثبت کرده (ممکن است در ایتا نرفته باشد).\nارسال مجدد همین پیام برای همهٔ انتخاب‌شده‌ها انجام شود؟"
            if QMessageBox.question(self,"ارسال مجدد",prompt)!=QMessageBox.Yes:return
            payload=dict(payload,force_repeat=True)
        try:self.engine.prepare(payload)
        except Exception as error:self.fail(error)

    def update_opt_out_footer_hint(self):
        if not hasattr(self, "opt_out_footer_hint"):
            return
        eff = self.engine.effective_opt_out_token()
        line = opt_out_footer_suffix(eff)
        if hasattr(self, "opt_out_footer_cb") and self.opt_out_footer_cb.isChecked():
            self.opt_out_footer_hint.setText(f"هنگام ارسال اضافه می‌شود: «{line}»")
        else:
            self.opt_out_footer_hint.setText("متن لغو به پیام اضافه نمی‌شود؛ فیلتر عددی همچنان فعال است.")

    def sync_opt_out_from_engine(self):
        if not hasattr(self, "opt_out_input"):
            return
        tok = self.engine.opt_out_token()
        self.opt_out_input.blockSignals(True)
        self.opt_out_input.setText(tok)
        self.opt_out_input.blockSignals(False)
        if hasattr(self, "opt_out_footer_cb"):
            self.opt_out_footer_cb.blockSignals(True)
            self.opt_out_footer_cb.setChecked(self.engine.opt_out_append_footer())
            self.opt_out_footer_cb.blockSignals(False)
        self.update_opt_out_footer_hint()

    def apply_opt_out(self):
        try:
            self.engine.set_opt_out_token(self.opt_out_input.text())
        except Exception as exc:
            self.fail(exc)
            self.sync_opt_out_from_engine()
            return
        self.fail("")
        self.update_opt_out_footer_hint()
        self.refresh()

    def apply_opt_out_footer(self, _checked=False):
        try:
            self.engine.set_opt_out_append_footer(self.opt_out_footer_cb.isChecked())
        except Exception as exc:
            self.fail(exc)
            return
        self.fail("")
        self.update_opt_out_footer_hint()
        self.text_changed()

    def block_selected(self):
        if not self.view_cache.get("preview_token"):return
        ids=[i for i in self.checked_ids if not self.engine.is_peer_blocked(i)]
        if not ids:self.fail("حداقل یک مخاطب انتخاب‌شده (غیرمسدود) لازم است.");return
        names={r["id"]: r.get("name") for r in self.preview_items}
        peers=[{"id": i, "name": names.get(i, i)} for i in ids]
        if QMessageBox.question(self,"مسدود کردن",f"{fa(len(peers))} مخاطب به لیست مسدودی این حساب افزوده شوند؟")!=QMessageBox.Yes:return
        def run():
            self.engine.block_peers_manual(peers)
            for pid in ids:self.checked_ids.discard(pid)
        self.perform(run)

    def manage_blocked(self):
        rows=list(self.view_cache.get("blocked") or [])
        dlg=QDialog(self);dlg.setWindowTitle("لیست مسدودی‌ها");dlg.setLayoutDirection(Qt.RightToLeft)
        lay=QVBoxLayout(dlg)
        lay.addWidget(label("مخاطبانی که برنامه برایشان پیام نمی‌فرستد.","muted",True))
        lst=QListWidget()
        for r in rows:
            reason="دستی" if r.get("reason")=="manual" else "شاخص انصراف" if r.get("reason")=="opt_out" else str(r.get("reason") or "")
            it=QListWidgetItem(f"{r.get('name')} · {r.get('id')}  ({reason})")
            it.setData(Qt.UserRole,r.get("id"));lst.addItem(it)
        lay.addWidget(lst)
        unblock=button("خروج از مسدودی")
        def do_unblock():
            cur=lst.currentItem()
            if not cur:return
            pid=cur.data(Qt.UserRole)
            try:self.engine.unblock_peer(pid)
            except Exception as exc:self.fail(exc);return
            lst.takeItem(lst.row(cur))
            self.refresh()
        unblock.clicked.connect(do_unblock)
        close_btn=button("بستن");close_btn.clicked.connect(dlg.accept)
        lay.addLayout(hrow(unblock, close_btn))
        dlg.resize(420,360);dlg.exec()
        self.refresh()

    def stop(self):self.engine.request_stop();self.refresh()
    def resume(self):
        if QMessageBox.question(self,"ادامه عملیات","آیا علت توقف را رفع کرده‌اید و حساب اجازه ارسال دارد؟") == QMessageBox.Yes:self.perform(self.engine.resume)
    def cancel(self):
        walking=(self.view_cache.get("state") or {}).get("source") in ("walk_personal", "walk_date_range")
        msg="ارسال به بقیه پیوی‌ها لغو شود؟ ارسال‌های موفق تا اینجا باقی می‌مانند." if walking else "گیرندگان ارسال‌نشده لغو شوند؟"
        if QMessageBox.question(self,"لغو باقیمانده",msg) == QMessageBox.Yes:self.perform(self.engine.cancel)
    def selected_unknown(self):
        row=self.status_table.currentRow();item=self.status_table.item(row,0) if row>=0 else None
        if not item:return None
        state=self.view_cache.get("state") or {};rid=item.data(Qt.UserRole)
        return next((r for r in state.get("recipients",[]) if r.get("id")==rid and r.get("status")=="unknown"),None)
    def resolve(self,outcome):
        person=self.selected_unknown()
        if person and QMessageBox.question(self,"بررسی دستی",f"گفت‌وگوی {person['name']} را بررسی کرده‌اید و از وضعیت ارسال مطمئن هستید؟") == QMessageBox.Yes:self.perform(lambda:self.engine.resolve({"id":person["id"],"outcome":outcome}))
    def copy_manual(self,key):
        manual=self.view_cache.get("manual")
        if manual:QApplication.clipboard().setText(str(manual.get(key,"")))
    def manual_result(self,outcome):
        with self.engine.mutex:
            if self.engine.manual_prompt:
                if self.engine.manual_prompt.get("consent_review"):
                    outcome="prepare" if outcome=="sent" else "skip"
                self.engine.manual_decision=outcome;self.engine.manual_event.set()
        self.refresh()

    def render_state(self,state):
        people=(state or {}).get("recipients",[])
        summary=(state or {}).get("summary",{})
        total=summary.get("total",0);sent=summary.get("submitted",0);pending=summary.get("pending",0)
        for metric,value in zip(self.metrics,(total,sent,pending)):metric.setText(fa(value))
        done=sent+summary.get("cancelled",0)
        self.progress.setValue(round(done*100/total) if total else 0)
        wr=(state or {}).get("walk_report") or {}
        if (state or {}).get("source") in ("walk_personal", "walk_date_range"):
            parts=[f"{fa(sent)} ارسال موفق"]
            if wr.get("last_ok_name"):
                parts.append("آخرین موفق: "+str(wr["last_ok_name"]))
            if (state or {}).get("paused") and wr.get("failed_name"):
                parts.append("توقف روی: "+str(wr["failed_name"]))
            self.progress_text.setText(" · ".join(parts) if sent or wr else "ارسال به پیوی‌ها هنوز شروع نشده است.")
        else:
            self.progress_text.setText(f"{fa(sent)} ثبت ارسال از {fa(total)} گیرنده" if total else "هنوز ارسال آغاز نشده است.")
        self.campaign_status.setText("بدون عملیات" if not state else "متوقف" if state.get("paused") else "در جریان" if pending or summary.get("sending",0) else "پایان‌یافته")
        selected=self.status_table.currentRow();old=self.status_table.item(selected,0) if selected>=0 else None;old_id=old.data(Qt.UserRole) if old else None
        self.status_table.blockSignals(True);self.status_table.setRowCount(len(people));new_idx=-1
        for i,r in enumerate(people):
            name=QTableWidgetItem(r["name"]);name.setData(Qt.UserRole,r["id"])
            st=r["status"];label=STATUS_LABEL.get(st,st)
            if st=="pending" and r.get("error") and (state or {}).get("paused"):label="ارسال نشد"
            status=QTableWidgetItem(label);status.setForeground(QColor("#b45309" if label=="ارسال نشد" else STATUS_COLOR.get(st,"#64748b")))
            if r.get("error"):name.setToolTip(str(r["error"])[:300])
            self.status_table.setItem(i,0,name);self.status_table.setItem(i,1,status)
            if r["id"]==old_id:new_idx=i
        if new_idx>=0:self.status_table.setCurrentCell(new_idx,0)
        elif people:
            unknown=next((i for i,r in enumerate(people) if r["status"]=="unknown"),-1)
            if unknown>=0:self.status_table.setCurrentCell(unknown,0)
        self.status_table.blockSignals(False);self.status_table.setVisible(bool(people));self.empty_status.setVisible(not people)
        paused=bool((state or {}).get("paused"))
        reason=(state or {}).get("pause_reason") or ""
        if paused:
            reason=(reason+"\n" if reason else "")+"برای همان پیام «ادامه پس از رفع مشکل»؛ برای پیام جدید ابتدا «لغو باقیمانده» را بزنید."
        self.pause_reason.setText(reason);self.pause_reason.setVisible(bool(reason))

    def update_controls(self):
        if not hasattr(self, "send_btn"):
            return
        if getattr(self, "_app_phase", "main") != "main":
            busy_ob = self.engine.view(self.preview_page, self.status_page, PAGE_SIZE).get("busy", False)
            if hasattr(self, "license_onboard_submit"):
                self.license_onboard_submit.setEnabled(not busy_ob)
            if hasattr(self, "license_key_input"):
                self.license_key_input.setEnabled(not busy_ob)
            login_ok = (
                self.license_allows_operations()
                or (
                    self.license.enforce
                    and not self.license.offline
                    and self.license.current_state(
                        self.active_account_id, local_row=self._active_account_row()
                    )
                    == "need_bind"
                )
            )
            if hasattr(self, "login_btn"):
                self.login_btn.setEnabled(login_ok and not busy_ob)
                lr = self.view_cache.get("login_ready") if hasattr(self, "view_cache") else False
                self.login_btn.setText("ورود به حساب (ذخیره شده)" if lr else "ورود به حساب")
            return
        licensed = self.license_allows_operations()
        if hasattr(self, "main_retry_license_btn"):
            show_retry = self.license.enforce and (self.license.offline or not licensed)
            self.main_retry_license_btn.setVisible(show_retry)
        v = self.view_cache
        busy = v.get("busy", False)
        if hasattr(self, "nav_menu"):
            self.nav_menu.setEnabled(not busy)
        if hasattr(self, "nav_sidebar"):
            tip = "در حال عملیات در مرورگر ایتا…" if busy else ""
            self.nav_sidebar.setToolTip(tip)
        state = v.get("state") or {}
        summary = state.get("summary", {})
        active = bool(summary.get("pending", 0) or summary.get("sending", 0) or summary.get("unknown", 0))
        unresolved = bool(summary.get("sending", 0) or summary.get("unknown", 0))
        has_content = bool(self.media_file) if self.kind() != "text" else bool(self.message.toPlainText().strip())
        sel = len(self.checked_ids)
        imported = v.get("preview_source") == "consent_csv"
        phone_list = v.get("preview_source") == "phone_list"
        admin_channels = v.get("preview_source") == "admin_channels"
        date_range = v.get("preview_source") == "personal_date_range"
        channel_active = state.get("source") == "channel_subscribers"
        mode = getattr(self, "current_send_mode", "send_all")
        self.selection_count.setText(f"{fa(sel)} انتخاب شده از {fa(v.get('preview_total', 0))} ردیف")
        list_mode = mode in ("range", "channel", "phone_list", "by_date")
        self.recipients_shared.setVisible(list_mode or bool(v.get("preview_token")) or channel_active)
        if mode == "by_date":
            self.empty_hint.setText(
                "بازه شمسی را وارد کنید؛ می‌توانید مستقیم «ارسال به همه گیرندگان این بازه» را بزنید "
                "یا برای انتخاب دستی «دریافت گیرندگان»."
            )
        elif mode == "range":
            self.empty_hint.setText("بازه را مشخص کنید و «دریافت بازه» را بزنید.")
        self.empty_hint.setVisible(
            (mode == "range" or mode == "by_date") and not v.get("preview_token") and not channel_active
        )
        if mode == "channel" or admin_channels:
            self.review_note.setText(
                "کانال‌های موردنظر را تیک بزنید و «شروع ارسال» را بزنید."
                if not channel_active
                else "ارسال به مشترکین در جریان است؛ جزئیات در جدول وضعیت است."
            )
        elif mode == "phone_list" or phone_list:
            self.review_note.setText("گیرندگان را انتخاب کنید و «شروع ارسال» را بزنید.")
        elif mode == "range":
            self.review_note.setText("بازه را بگیرید، گیرندگان را انتخاب کنید و «شروع ارسال» را بزنید.")
        elif mode == "by_date" or date_range:
            self.review_note.setText(
                "«ارسال به همه گیرندگان این بازه» بدون دریافت لیست؛ یا گیرندگان را دریافت کنید و دستی ارسال کنید."
            )
        elif imported:
            self.review_note.setText("رضایت فعال را پیش از ارسال بررسی کنید.")
        else:
            self.review_note.setText("")
        self.phone_disclaimer.setVisible(mode == "phone_list" or phone_list)
        walking = state.get("source") in ("walk_personal", "walk_date_range")
        by_date_ok = False
        if mode == "by_date" and hasattr(self, "date_range_from"):
            try:
                self._parsed_by_date_range()
                by_date_ok = True
            except Exception:
                by_date_ok = False
        range_ok = (
            1 <= self.first.value() <= self.last.value() <= MAX_RANGE_END
            and self.last.value() - self.first.value() + 1 <= MAX_RANGE_SIZE
        )
        paused = state.get("paused", False)
        has_queue = walking or bool(summary.get("pending", 0)) or bool(summary.get("unknown", 0))
        show_resume = paused and has_queue and not unresolved
        show_cancel = paused and has_queue and not summary.get("sending", 0)
        mode_send = mode in ("range", "channel", "phone_list", "by_date")
        self.send_all_btn.setVisible(mode == "send_all")
        self.send_date_range_all_btn.setVisible(mode == "by_date")
        self.send_btn.setVisible(mode_send or channel_active or imported)
        self.send_btn.setEnabled(
            licensed
            and not busy
            and not active
            and bool(v.get("preview_token"))
            and has_content
            and sel >= 1
            and (admin_channels or imported or phone_list or date_range or sel >= 1)
            and mode_send
        )
        self.send_all_btn.setEnabled(licensed and not busy and not active and has_content and mode == "send_all")
        date_range_send_blocked = busy or unresolved or (paused and has_queue)
        if state.get("source") not in ("walk_personal", "walk_date_range") and summary.get(
            "pending", 0
        ):
            date_range_send_blocked = True
        self.send_date_range_all_btn.setEnabled(
            licensed
            and not date_range_send_blocked
            and has_content
            and mode == "by_date"
            and by_date_ok
        )
        if paused:
            self.footer_state.setText(
                "ارسال متوقف شد؛ همان پیام: «ادامه» · پیام جدید: «لغو باقیمانده»"
                + (" (چند لحظه صبر کنید…)" if busy else "")
            )
        elif mode == "send_all":
            self.footer_state.setText(
                "پیام را بنویسید و «ارسال به همه پیوی‌ها» را بزنید."
                if has_content
                else "ابتدا متن یا رسانهٔ پیام را مشخص کنید."
            )
        elif mode == "by_date":
            if not by_date_ok:
                self.footer_state.setText(
                    "حداقل یکی از «از تاریخ» یا «تا تاریخ» را فعال کنید؛ در صورت هر دو، شروع قبل از پایان باشد."
                )
            elif has_content:
                self.footer_state.setText(
                    "«ارسال به همه گیرندگان این بازه» بدون دریافت لیست؛ یا «دریافت گیرندگان» برای انتخاب دستی."
                )
            else:
                self.footer_state.setText("ابتدا پیام را بنویسید.")
        elif sel:
            self.footer_state.setText(f"{fa(sel)} گیرنده منتخب · آماده ارسال")
        elif has_content:
            self.footer_state.setText("گیرندگان را مشخص کنید.")
        else:
            self.footer_state.setText("ابتدا پیام را بنویسید.")
        self.preview_btn.setEnabled(licensed and not busy and not active and range_ok and mode == "range")
        if hasattr(self, "date_range_preview_btn"):
            self.date_range_preview_btn.setEnabled(
                licensed and not busy and not active and mode == "by_date" and by_date_ok
            )
        if hasattr(self, "date_use_from"):
            date_en = licensed and not busy and not active and mode == "by_date"
            self.date_use_from.setEnabled(date_en)
            self.date_use_to.setEnabled(date_en)
            if hasattr(self, "date_range_from"):
                self.date_range_from.setEnabled(date_en and self.date_use_from.isChecked())
                self.date_range_to.setEnabled(date_en and self.date_use_to.isChecked())
        self.phone_import_btn.setEnabled(licensed and not busy and mode == "phone_list")
        self.phone_sample_btn.setEnabled(not busy and mode == "phone_list")
        self.admin_channels_btn.setEnabled(licensed and not busy and not active and mode == "channel")
        login_enabled = licensed or (
            self.license.enforce
            and not self.license.offline
            and self.license.current_state(self.active_account_id, local_row=self._active_account_row())
            == "need_bind"
        )
        login_label = "ورود به حساب (ذخیره شده)" if v.get("login_ready") else "ورود به حساب"
        for attr in ("login_btn_main",):
            btn = getattr(self, attr, None)
            if btn:
                btn.setEnabled(login_enabled and not busy)
                btn.setText(login_label)
        self.inspect_btn.setEnabled(licensed and not busy)
        self.stop_btn.setEnabled(busy)
        self.resume_btn.setVisible(show_resume)
        self.resume_btn.setEnabled(show_resume and not busy)
        self.cancel_btn.setVisible(show_cancel)
        self.cancel_btn.setEnabled(show_cancel and not busy)
        self.accounts.setEnabled(not busy)
        self.add_account_btn.setEnabled(licensed and not busy and not self.license.offline)
        self.send_key_combo.setEnabled(licensed and not busy)
        for w in (
            self.mode_combo,
            self.pick_media_btn,
            self.message,
            self.first,
            self.last,
            self.people,
            self.clear_selection,
            self.search_people,
        ):
            w.setEnabled(licensed and not busy and not active)
        self.select_all_btn.setEnabled(
            not busy and not active and bool(v.get("preview_token")) and v.get("preview_total", 0) > 0
        )
        blocked_n = len(v.get("blocked_ids") or [])
        self.blocked_count.setText(f"{fa(blocked_n)} مسدود")
        tok = v.get("opt_out_token") or ""
        if hasattr(self, "opt_out_input") and not self.opt_out_input.hasFocus():
            shown = self.opt_out_input.text().strip()
            if shown != tok:
                self.opt_out_input.blockSignals(True)
                self.opt_out_input.setText(tok)
                self.opt_out_input.blockSignals(False)
        if hasattr(self, "opt_out_footer_cb") and not self.opt_out_footer_cb.hasFocus():
            want = bool(v.get("opt_out_append_footer", True))
            if self.opt_out_footer_cb.isChecked() != want:
                self.opt_out_footer_cb.blockSignals(True)
                self.opt_out_footer_cb.setChecked(want)
                self.opt_out_footer_cb.blockSignals(False)
                self.update_opt_out_footer_hint()
        self.block_selected_btn.setEnabled(
            not busy and not active and bool(v.get("preview_token")) and len(self.checked_ids) > 0
        )
        self.blocked_list_btn.setEnabled(not busy)
        self.opt_out_input.setEnabled(not busy)
        if hasattr(self, "opt_out_footer_cb"):
            self.opt_out_footer_cb.setEnabled(not busy)
        pp = v.get("preview_page", 0)
        pn = v.get("preview_pages", 1)
        self.preview_pager.setVisible(pn > 1 and bool(v.get("preview_token")))
        self.preview_page_label.setText(f"صفحه {fa(pp + 1)} از {fa(pn)}")
        self.preview_prev.setEnabled(not busy and not active and pp > 0)
        self.preview_next.setEnabled(not busy and not active and pp + 1 < pn)
        sp = state.get("page", 0)
        sn = state.get("pages", 1)
        self.status_pager.setVisible(sn > 1 or bool(summary.get("unknown", 0)))
        self.status_page_label.setText(f"صفحه {fa(sp + 1)} از {fa(sn)}")
        self.status_prev.setEnabled(sp > 0)
        self.status_next.setEnabled(sp + 1 < sn)
        self.status_unknown.setVisible(bool(summary.get("unknown", 0)))
        self.status_unknown.setEnabled(state.get("unknown_page") is not None)

    def refresh(self):
        self.view_cache=self.engine.view(self.preview_page,self.status_page,PAGE_SIZE);v=self.view_cache
        self.phase.setText(v.get("phase","آماده"))
        if v.get("preview_token")!=self.preview_token:
            self.preview_token=v.get("preview_token");self.checked_ids.clear();self.preview_page=0;self.rendered_preview_page=None
            self.search_people.blockSignals(True);self.search_people.clear();self.search_people.blockSignals(False)
            self.view_cache=self.engine.view(0,self.status_page,PAGE_SIZE);v=self.view_cache
        self.preview_page=v.get("preview_page",0)
        self.status_page=(v.get("state") or {}).get("page",0)
        if self.rendered_preview_page!=self.preview_page or self.preview_items!=v.get("preview",[]):
            self.preview_items=v.get("preview",[]);self.rendered_preview_page=self.preview_page;self.render_preview(self.preview_items)
        signature=json.dumps(v.get("state"),ensure_ascii=False,sort_keys=True)
        if signature!=self.last_state_json:self.last_state_json=signature;self.render_state(v.get("state"))
        logs=v.get("logs",[])
        if logs!=self.last_logs:self.last_logs=logs;self.log.setPlainText("\n".join(logs) if logs else "آماده برای دریافت فهرست");sb=self.log.verticalScrollBar();sb.setValue(sb.maximum())
        manual=v.get("manual");self.manual_card.setVisible(bool(manual))
        if manual:
            consent_review=bool(manual.get("consent_review"))
            text_review=bool(manual.get("text_review"))
            self.manual_title.setText("بررسی رضایت مخاطب" if consent_review else "بررسی و ارسال پیام متنی" if text_review else "مرحله ارسال "+str(manual.get("kind","پیوست")))
            self.manual_name.setText("مخاطب: "+str(manual.get("name",""))+("  |  "+str(manual.get("file_name","")) if not text_review and not consent_review else ""))
            self.manual_attach_status.setText(str(manual.get("attachment_status","")))
            self.manual_instruction.setText("تاریخ و مرجع رضایت: "+str(manual.get("consent_at",""))+" · "+str(manual.get("consent_source","")) if consent_review else "تنها پس از ارسال واقعی در ایتا، نتیجه را ثبت کنید." if text_review else "روی گیره پیوست کلیک کنید و فایل، کپشن و پیش‌نمایش را در ایتا بررسی کنید.")
            self.manual_path.setText(str(manual.get("path","")));self.manual_path.setVisible(not text_review and not consent_review)
            self.copy_path_btn.setVisible(not text_review and not consent_review);self.copy_caption_btn.setVisible(not text_review and not consent_review);self.copy_caption_btn.setEnabled(bool(manual.get("caption")))
            self.manual_sent.setText("تأیید رضایت و آماده‌سازی" if consent_review else "پیام ارسال شد" if text_review else "فایل ارسال شد")
            self.manual_not.setText("رد و ادامه" if consent_review else "ارسال نکردم")
        self._set_nav_mode_from_preview()
        self._apply_app_phase()
        self.update_license_banner()
        self.update_license_action_hint()
        self.update_controls()
        if self.close_when_idle and not v.get("busy"):
            self.close()

    def closeEvent(self,event):
        if self.engine.view(self.preview_page,self.status_page,PAGE_SIZE).get("busy"):
            if self.close_when_idle:event.ignore();return
            if QMessageBox.question(self,"خروج","عملیات در جریان است. متوقف شود و پس از ذخیره گزارش خارج شویم؟") == QMessageBox.Yes:
                self.close_when_idle=True;self.engine.stop_event.set()
            event.ignore();return
        self.timer.stop();event.accept()


def _resolve_ui_font_family() -> str:
    for filename in UI_FONT_FILES:
        path = RESOURCES / "fonts" / filename
        if path.is_file():
            QFontDatabase.addApplicationFont(str(path))
    families = set(QFontDatabase().families())
    for candidate in SYSTEM_UI_FONT_CANDIDATES:
        if candidate in families:
            return candidate
    if UI_FONT_FAMILY in families:
        return UI_FONT_FAMILY
    for fam in families:
        if fam.startswith("Vazirmatn"):
            return fam
    return "Tahoma"


def make_app():
    app=QApplication(sys.argv[:1])
    app.setApplicationName("EitaaSender Desktop")
    app.setLayoutDirection(Qt.RightToLeft)
    family = _resolve_ui_font_family()
    font = QFont(family)
    font.setPixelSize(14)
    if QT_API == "PySide6" and (family == UI_FONT_FAMILY or family.startswith("Vazirmatn")):
        font.setHintingPreference(QFont.PreferFullHinting)
    app.setFont(font)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    app.setWindowIcon(QIcon(str(RESOURCES/"app.ico")))
    return app


def old_web_active():
    # Do not let the original browser-based edition edit the same saved ledger concurrently.
    p=APP/"instance.json"
    if not p.exists():return False
    try:
        import urllib.request
        url=read_json(p).get("url","")
        if not re.fullmatch(r"http://127\.0\.0\.1:\d+/[0-9a-f]{48}/",url):return False
        with urllib.request.urlopen(url+"state",timeout=1) as response:return response.status==200
    except Exception:return False


def main():
    app=make_app()
    if not _jdatetime_spec_ok():
        QMessageBox.warning(
            None,
            "تاریخ شمسی",
            "بسته jdatetime نصب نیست.\n\n"
            "در پوشهٔ برنامه اجرا کنید:\n"
            "  pip install jdatetime\n"
            "یا:\n"
            "  pip install -r requirements.txt\n\n"
            "برنامه باز می‌شود؛ تا زمان نصب، «ارسال با تاریخ» کار نمی‌کند.",
        )
    lock=QLockFile(str(APP/"desktop.lock"));lock.setStaleLockTime(30000)
    if not lock.tryLock(0):QMessageBox.information(None,"ارسال‌یار ایتا","نسخه دسکتاپ از قبل اجرا شده است.");return
    try:
        if old_web_active():QMessageBox.warning(None,"ارسال‌یار ایتا","نسخه قبلیِ تحت مرورگر هنوز فعال است. ابتدا دکمه خروج همان نسخه را بزنید و دوباره این برنامه را باز کنید.");return
        window=Window(AccountStore(), LicenseClient());window.show();app.exec() if hasattr(app,"exec") else app.exec_()
    except Exception as error:
        QMessageBox.critical(None,"خطای راه‌اندازی",str(error))
    finally:lock.unlock()


if __name__=="__main__":
    main()
