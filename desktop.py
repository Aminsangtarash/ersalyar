# -*- coding: utf-8 -*-
"""Native Qt desktop interface for EitaaSender. PySide6 on Windows."""
from __future__ import annotations

import base64
import json
import os
import re
import sys
import tempfile
from pathlib import Path

try:
    from PySide6.QtCore import Qt, QTimer, QSize, QLockFile, QUrl
    from PySide6.QtGui import QFont, QFontDatabase, QIcon, QPixmap, QColor, QTextOption, QDesktopServices
    from PySide6.QtWidgets import (QApplication,QMainWindow,QWidget,QFrame,QVBoxLayout,QHBoxLayout,QGridLayout,QLabel,QPushButton,QComboBox,QSpinBox,QPlainTextEdit,QListWidget,QListWidgetItem,QTableWidget,QTableWidgetItem,QHeaderView,QAbstractItemView,QFileDialog,QInputDialog,QMessageBox,QScrollArea,QSizePolicy,QButtonGroup,QRadioButton,QLineEdit,QProgressBar,QDialog,QCheckBox)
    QT_API = "PySide6"
except ImportError:
    # Compatibility fallback used for local Linux UI validation; Windows setup installs PySide6.
    from PySide2.QtCore import Qt, QTimer, QSize, QLockFile, QUrl
    from PySide2.QtGui import QFont, QFontDatabase, QIcon, QPixmap, QColor, QTextOption, QDesktopServices
    from PySide2.QtWidgets import (QApplication,QMainWindow,QWidget,QFrame,QVBoxLayout,QHBoxLayout,QGridLayout,QLabel,QPushButton,QComboBox,QSpinBox,QPlainTextEdit,QListWidget,QListWidgetItem,QTableWidget,QTableWidgetItem,QHeaderView,QAbstractItemView,QFileDialog,QInputDialog,QMessageBox,QScrollArea,QSizePolicy,QButtonGroup,QRadioButton,QLineEdit,QProgressBar,QDialog,QCheckBox)
    QT_API = "PySide2"

from accounts import AccountStore
from core import (
    APP,
    DEFAULT_OPT_OUT_TOKEN,
    MAX_RECIPIENTS,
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
)
from licensing.client import LicenseAPIError, LicenseClient, LicenseOfflineError
from licensing.user_messages import explain_license_error, license_banner_for_state, license_offline_banner
from licensing.config import API_BASE

RESOURCES = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))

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
QPushButton { background: #ffffff; border: 1px solid #d5dce5; border-radius: 8px; padding: 6px 12px; min-height: 20px; font-weight: 700; }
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
"""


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


class Window(QMainWindow):
    def __init__(self, store, license_client: LicenseClient | None = None):
        super().__init__()
        self.store = store
        self.license = license_client or LicenseClient()
        self.active_account_id = store.current
        self.preview_token=None; self.preview_items=[];self.checked_ids=set();self.preview_page=0;self.status_page=0;self.rendered_preview_page=None;self.last_state_json=None;self.last_logs=None
        self.media_file=None;self.media_kind=None;self.view_cache={};self.close_when_idle=False
        self.rebuild_engine()
        self.setWindowTitle("ارسال‌یار ایتا | نسخه جدید")
        self.setWindowIcon(QIcon(str(RESOURCES/"app.ico")))
        self.setLayoutDirection(Qt.RightToLeft)
        self.resize(1250,890);self.setMinimumSize(850,640)
        self.build()
        self.reload_accounts()
        self.sync_opt_out_from_engine()
        self.run_license_validate()
        self.refresh()
        self.timer=QTimer(self);self.timer.timeout.connect(self.refresh);self.timer.start(550)

    def _on_license_bound(self, subject, license_id):
        self.store.set_license_meta(
            self.active_account_id,
            license_id=license_id,
            license_status="active",
            bound_eitaa_subject=subject,
        )
        self.store.clear_pending_license_token(self.active_account_id)
        self.license.clear_pending_token()
        self.license.account_states[str(self.active_account_id)] = "allowed"
        self.run_license_validate()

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
        )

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
        if not hasattr(self, "license_banner"):
            return
        if not self.license.enforce:
            self.license_banner.hide()
            return
        if self.license.offline:
            extra = self.license.last_connect_error or self.license.api_base
            self.license_banner.setText(
                license_offline_banner(api_base=self.license.api_base, extra=extra)
            )
            self.license_banner.show()
            return
        row = self._active_account_row()
        state = self.license.current_state(self.active_account_id, local_row=row)
        login_ready = bool(self.view_cache.get("login_ready")) if hasattr(self, "view_cache") else False
        text = license_banner_for_state(state, login_ready=login_ready)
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

    def build(self):
        root=QWidget();root.setObjectName("root");self.setCentralWidget(root)
        outer=QVBoxLayout(root);outer.setContentsMargins(18,13,18,12);outer.setSpacing(10)
        header,hl=card("header");hl.setContentsMargins(16,8,16,8);header.setMaximumHeight(82)
        h=QHBoxLayout();h.setSpacing(12)
        icon=QLabel();icon.setPixmap(QIcon(str(RESOURCES/"app.ico")).pixmap(45,45));icon.setFixedSize(45,45)
        titles=QVBoxLayout();titles.setSpacing(1);titles.addWidget(label("ارسال‌یار ایتا","brandTitle"));titles.addWidget(label("مدیریت پیام، گیرندگان و گزارش ارسال","brandSub"))
        h.addWidget(icon);h.addLayout(titles);h.addStretch(1)
        self.phase=label("آماده","statusPill");self.phase.setAlignment(Qt.AlignCenter);h.addWidget(self.phase)
        self.exit_btn=button("خروج");self.exit_btn.clicked.connect(self.close);h.addWidget(self.exit_btn)
        hl.addLayout(h);outer.addWidget(header)
        self.license_banner = label("", "error", True)
        self.license_banner.setWordWrap(True)
        self.license_banner.hide()
        outer.addWidget(self.license_banner)

        acc,al=card();al.setContentsMargins(16,7,16,7);acc.setMaximumHeight(61)
        arow=QHBoxLayout();arow.setSpacing(10)
        arow.addWidget(label("حساب ایتا"));self.accounts=QComboBox();self.accounts.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)
        self.accounts.currentIndexChanged.connect(self.change_account);arow.addWidget(self.accounts,1)
        self.add_account_btn=button("افزودن حساب");self.add_account_btn.clicked.connect(self.add_account);arow.addWidget(self.add_account_btn)
        self.login_btn=button("ورود به حساب","primary");self.login_btn.clicked.connect(self.login);arow.addWidget(self.login_btn)
        self.inspect_btn=button("مشاهده حساب");self.inspect_btn.clicked.connect(self.inspect_account);arow.addWidget(self.inspect_btn)
        al.addLayout(arow);outer.addWidget(acc)
        scroll=QScrollArea();scroll.setWidgetResizable(True);outer.addWidget(scroll,1)
        content=QWidget();content.setObjectName("content");scroll.setWidget(content)
        columns=QHBoxLayout(content);columns.setContentsMargins(0,0,0,0);columns.setSpacing(13)
        column_a=QVBoxLayout();column_a.setSpacing(12);column_b=QVBoxLayout();column_b.setSpacing(12)
        columns.addLayout(column_a,11);columns.addLayout(column_b,9)

        compose,cl=card();cl.addWidget(label("پیام","sectionTitle"))
        self.mode_combo=QComboBox();self.mode_combo.addItem("پیام متنی","text");self.mode_combo.addItem("تصویر","image");self.mode_combo.addItem("ویدیو","video");self.mode_combo.addItem("فایل صوتی / ویس","audio");self.mode_combo.setMinimumWidth(142)
        mode_row=hrow(label("نوع پیام"),self.mode_combo);mode_row.addStretch(1);mode_row.addWidget(label("کلید ارسال"));self.send_key_combo=QComboBox();self.send_key_combo.addItem("Enter", "Enter");self.send_key_combo.addItem("Ctrl + Enter", "Control+Enter");self.send_key_combo.setLayoutDirection(Qt.LeftToRight);self.send_key_combo.setMinimumWidth(112);self.send_key_combo.currentIndexChanged.connect(self.change_send_key);mode_row.addWidget(self.send_key_combo);cl.addLayout(mode_row)
        self.media_box=QWidget();media_l=QVBoxLayout(self.media_box);media_l.setContentsMargins(0,0,0,0);media_l.setSpacing(7)
        self.pick_media_btn=button("انتخاب فایل…");self.pick_media_btn.clicked.connect(self.pick_media);self.file_label=label("فایلی انتخاب نشده است","muted",True)
        media_l.addLayout(hrow(self.pick_media_btn,self.file_label));self.image_preview=QLabel();self.image_preview.setAlignment(Qt.AlignCenter);self.image_preview.setMaximumHeight(135);self.image_preview.hide();media_l.addWidget(self.image_preview)
        self.media_note=label("فایل به‌صورت خودکار در ایتا پیوست و ارسال می‌شود.","note",True);media_l.addWidget(self.media_note);cl.addWidget(self.media_box);self.media_box.hide();self.mode_combo.currentIndexChanged.connect(self.mode_changed)
        self.message_label=label("متن پیام");cl.addWidget(self.message_label)
        self.message=QPlainTextEdit();opt=QTextOption();opt.setAlignment(Qt.AlignRight);opt.setTextDirection(Qt.RightToLeft);self.message.document().setDefaultTextOption(opt);self.message.setPlaceholderText("متن پیام را وارد کنید…");self.message.setMinimumHeight(82);self.message.setMaximumHeight(104);self.message.textChanged.connect(self.text_changed);cl.addWidget(self.message)
        self.char_count=label("۰ / ۴۰۰۰","muted");cl.addWidget(self.char_count)
        self.opt_out_footer_cb = QCheckBox("افزودن متن لغو به انتهای پیام هنگام ارسال")
        self.opt_out_footer_cb.setChecked(True)
        self.opt_out_footer_cb.toggled.connect(self.apply_opt_out_footer)
        cl.addWidget(self.opt_out_footer_cb)
        self.opt_out_footer_hint = label("", "sectionHint", True)
        cl.addWidget(self.opt_out_footer_hint)
        column_b.addWidget(compose)

        filter_card, fl = card()
        fl.addWidget(label("فیلتر مخاطب (سراسری)", "sectionTitle"))
        fl.addWidget(label(
            f"پیش‌فرض: اگر مخاطب فقط عدد «{DEFAULT_OPT_OUT_TOKEN}» (یا کد دلخواه شما) را در چت بفرستد، دیگر پیام نمی‌گیرد. برای همه روش‌های ارسال اعمال می‌شود.",
            "sectionHint",
            True,
        ))
        opt_row = QHBoxLayout()
        opt_row.setSpacing(8)
        opt_row.addWidget(label("کد لغو"))
        self.opt_out_input = QLineEdit()
        self.opt_out_input.setPlaceholderText(f"پیش‌فرض {DEFAULT_OPT_OUT_TOKEN}")
        self.opt_out_input.setMaximumWidth(112)
        self.opt_out_input.setLayoutDirection(Qt.LeftToRight)
        self.opt_out_input.setToolTip(
            "۲ تا ۴ رقم؛ خالی بگذارید = پیش‌فرض «۱۲». Enter یا خروج از فیلد = ذخیره."
        )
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
        column_b.addWidget(filter_card)

        recipients,rl=card();row=QHBoxLayout();row.addWidget(label("گیرندگان پیام","sectionTitle"));row.addStretch(1)
        self.preview_btn=button("دریافت بازه","primary");self.preview_btn.clicked.connect(self.request_preview);row.addWidget(self.preview_btn);rl.addLayout(row)
        self.source_hint=label("شماره آغاز و پایان بر اساس ترتیب فهرست شخصی در زمان دریافت است.","sectionHint",True);rl.addWidget(self.source_hint)
        range_row=QHBoxLayout();range_row.setSpacing(8)
        self.first=QSpinBox();self.first.setRange(1,MAX_RANGE_END);self.first.setValue(1);self.first.setMinimumWidth(75)
        self.last=QSpinBox();self.last.setRange(1,MAX_RANGE_END);self.last.setValue(16);self.last.setMinimumWidth(75)
        range_row.addWidget(label("از شماره"));range_row.addWidget(self.first);range_row.addWidget(label("تا شماره"));range_row.addWidget(self.last);range_row.addStretch(1)
        self.range_count=label("۱۶ ردیف","muted");range_row.addWidget(self.range_count);rl.addLayout(range_row)
        self.first.valueChanged.connect(self.range_changed);self.last.valueChanged.connect(self.range_changed)
        phone_row=QHBoxLayout();phone_row.setSpacing(8)
        self.phone_sample_btn=button("فایل نمونه (اکسل)")
        self.phone_sample_btn.clicked.connect(self.open_phone_template)
        self.phone_import_btn=button("بارگذاری لیست شماره (CSV)")
        self.phone_import_btn.clicked.connect(self.import_phone_list_csv)
        phone_row.addWidget(self.phone_sample_btn);phone_row.addWidget(self.phone_import_btn,1)
        rl.addLayout(phone_row)
        channel_row=QHBoxLayout();channel_row.setSpacing(8)
        self.admin_channels_btn=button("دریافت کانال‌های مدیر")
        self.admin_channels_btn.clicked.connect(self.request_admin_channels)
        self.send_channel_subscribers_btn=button("ارسال به همه مشترکین کانال‌های انتخاب‌شده","primary")
        self.send_channel_subscribers_btn.clicked.connect(self.send_channel_subscribers)
        channel_row.addWidget(self.admin_channels_btn)
        channel_row.addWidget(self.send_channel_subscribers_btn,1)
        rl.addLayout(channel_row)
        self.channel_hint=label(
            "تب «مدیر» ایتا: کانال‌ها را انتخاب کنید، سپس بدون فهرست مشترک، پیام به همه مشترکین هر کانال ارسال می‌شود. مسدودی و شاخص لغو (مثلاً ۱۲) رعایت می‌شود.",
            "sectionHint",
            True,
        )
        rl.addWidget(self.channel_hint)
        self.phone_csv_hint=label(
            "فایل Excel (.xlsx) یا CSV UTF-8 — ستون phone؛ first_name، last_name و index (شاخص) اختیاری.",
            "sectionHint",
            True,
        )
        rl.addWidget(self.phone_csv_hint)
        self.phone_disclaimer=label(PHONE_LIST_DISCLAIMER,"note",True)
        self.phone_disclaimer.hide()
        rl.addWidget(self.phone_disclaimer)
        search_row=QHBoxLayout();self.search_people=QLineEdit();self.search_people.setPlaceholderText("جست‌وجو در صفحه فعلی…");self.search_people.textChanged.connect(self.filter_people);search_row.addWidget(self.search_people,1)
        rl.addLayout(search_row)
        select_row=QHBoxLayout();self.selection_count=label("۰ گیرنده انتخاب شده","sectionHint");select_row.addWidget(self.selection_count,1)
        self.select_all_btn=button("انتخاب همه");self.select_all_btn.clicked.connect(self.select_all_range);select_row.addWidget(self.select_all_btn)
        self.clear_selection=button("پاک‌کردن انتخاب");self.clear_selection.clicked.connect(self.unselect_all);select_row.addWidget(self.clear_selection);rl.addLayout(select_row)
        self.block_selected_btn=button("مسدود کردن انتخاب‌شده");self.block_selected_btn.clicked.connect(self.block_selected)
        block_sel_row=QHBoxLayout();block_sel_row.addStretch(1);block_sel_row.addWidget(self.block_selected_btn);rl.addLayout(block_sel_row)
        self.people=QListWidget();self.people.setMinimumHeight(180);self.people.setMaximumHeight(250);self.people.setAlternatingRowColors(True);self.people.itemChanged.connect(self.selection_changed);rl.addWidget(self.people);self.people.hide()
        self.preview_pager=QWidget();pr=QHBoxLayout(self.preview_pager);pr.setContentsMargins(0,0,0,0)
        self.preview_prev=button("قبلی");self.preview_next=button("بعدی");self.preview_page_label=label("","muted");self.preview_page_label.setAlignment(Qt.AlignCenter)
        self.preview_prev.clicked.connect(lambda:self.change_preview_page(-1));self.preview_next.clicked.connect(lambda:self.change_preview_page(1))
        pr.addWidget(self.preview_prev);pr.addWidget(self.preview_page_label,1);pr.addWidget(self.preview_next);rl.addWidget(self.preview_pager);self.preview_pager.hide()
        self.empty_hint=label("بازه مورد نظر را وارد کنید و «دریافت بازه» را بزنید.", "empty",True);self.empty_hint.setAlignment(Qt.AlignCenter);rl.addWidget(self.empty_hint)
        self.review_note=label("بازه بگیرید و انتخاب کنید، یا بدون بازه «ارسال به همه پیوی‌ها» را بزنید.","note",True)
        rl.addWidget(self.review_note)
        self.error=label("","error",True);self.error.hide()
        self.send_all_btn=button("ارسال به همه پیوی‌ها");self.send_all_btn.setMinimumHeight(34);self.send_all_btn.setMinimumWidth(160);self.send_all_btn.clicked.connect(self.send_all)
        self.send_btn=button("شروع ارسال","primary");self.send_btn.setMinimumHeight(34);self.send_btn.setMinimumWidth(170);self.send_btn.clicked.connect(self.send);column_a.addWidget(recipients)

        manual,ml=card("manualCard");self.manual_card=manual;self.manual_title=label("مرحله ارسال پیوست","sectionTitle");ml.addWidget(self.manual_title);self.manual_name=label("",None,True);ml.addWidget(self.manual_name)
        self.manual_attach_status=label("", "note", True);ml.addWidget(self.manual_attach_status)
        self.manual_instruction=label("پیش‌نمایش را بررسی کنید؛ سپس در ایتا ارسال کنید و نتیجه را در برنامه ثبت کنید.","muted",True);ml.addWidget(self.manual_instruction)
        self.manual_path=label("",None,True);self.manual_path.setTextInteractionFlags(Qt.TextSelectableByMouse);self.manual_path.setLayoutDirection(Qt.LeftToRight);ml.addWidget(self.manual_path)
        self.copy_path_btn=button("کپی مسیر فایل");self.copy_path_btn.clicked.connect(lambda:self.copy_manual("path"));self.copy_caption_btn=button("کپی کپشن");self.copy_caption_btn.clicked.connect(lambda:self.copy_manual("caption"));ml.addLayout(hrow(self.copy_path_btn,self.copy_caption_btn))
        self.manual_sent=button("فایل ارسال شد","primary");self.manual_sent.clicked.connect(lambda:self.manual_result("sent"));self.manual_not=button("ارسال نکردم");self.manual_not.clicked.connect(lambda:self.manual_result("not-sent"));ml.addLayout(hrow(self.manual_sent,self.manual_not));column_b.insertWidget(0,manual);manual.hide()

        status,sl=card();row=QHBoxLayout();row.addWidget(label("وضعیت ارسال","sectionTitle"));row.addStretch(1);self.campaign_status=label("بدون عملیات","statusPill");row.addWidget(self.campaign_status);sl.addLayout(row)
        metric_row=QHBoxLayout();self.metrics=[]
        for title,kind in (("گیرنده","total"),("ثبت ارسال","sent"),("در انتظار","pending")):
            metric=QFrame();metric.setObjectName("metric");metric.setProperty("metric",kind);layout=QVBoxLayout(metric);layout.setContentsMargins(8,9,8,9);layout.setSpacing(1)
            n=label("۰","metricValue");n.setProperty("metric",kind);n.setAlignment(Qt.AlignCenter);cap=label(title,"metricLabel");cap.setAlignment(Qt.AlignCenter);layout.addWidget(n);layout.addWidget(cap);metric_row.addWidget(metric);self.metrics.append(n)
        sl.addLayout(metric_row)
        self.progress=QProgressBar();self.progress.setRange(0,100);self.progress.setValue(0);self.progress.setTextVisible(False);sl.addWidget(self.progress)
        self.progress_text=label("هنوز ارسال آغاز نشده است.","sectionHint");sl.addWidget(self.progress_text)
        self.status_table=QTableWidget(0,2);self.status_table.setHorizontalHeaderLabels(["مخاطب","وضعیت"]);self.status_table.verticalHeader().hide();self.status_table.horizontalHeader().setSectionResizeMode(0,QHeaderView.Stretch);self.status_table.horizontalHeader().setSectionResizeMode(1,QHeaderView.ResizeToContents);self.status_table.setSelectionBehavior(QAbstractItemView.SelectRows);self.status_table.setSelectionMode(QAbstractItemView.SingleSelection);self.status_table.setEditTriggers(QAbstractItemView.NoEditTriggers);self.status_table.setMinimumHeight(100);self.status_table.setMaximumHeight(160);self.status_table.itemSelectionChanged.connect(self.update_controls);sl.addWidget(self.status_table);self.status_table.hide()
        self.status_pager=QWidget();sr=QHBoxLayout(self.status_pager);sr.setContentsMargins(0,0,0,0)
        self.status_prev=button("قبلی");self.status_next=button("بعدی");self.status_unknown=button("نامشخص");self.status_page_label=label("","muted");self.status_page_label.setAlignment(Qt.AlignCenter)
        self.status_prev.clicked.connect(lambda:self.change_status_page(-1));self.status_next.clicked.connect(lambda:self.change_status_page(1));self.status_unknown.clicked.connect(self.jump_unknown)
        sr.addWidget(self.status_prev);sr.addWidget(self.status_page_label,1);sr.addWidget(self.status_next);sr.addWidget(self.status_unknown);sl.addWidget(self.status_pager);self.status_pager.hide()
        self.empty_status=label("هنوز عملیاتی شروع نشده است.","empty",True);self.empty_status.setAlignment(Qt.AlignCenter);sl.addWidget(self.empty_status)
        self.pause_reason=label("","error",True);self.pause_reason.hide();sl.addWidget(self.pause_reason)
        self.stop_btn=button("توقف","danger");self.stop_btn.clicked.connect(self.stop)
        self.resume_btn=button("ادامه پس از رفع مشکل");self.resume_btn.clicked.connect(self.resume);self.resume_btn.hide()
        self.cancel_btn=button("لغو باقیمانده");self.cancel_btn.clicked.connect(self.cancel);self.cancel_btn.hide()
        column_b.addWidget(status)

        report,rep=card();rep.addWidget(label("گزارش عملیات","sectionTitle"));self.log=QPlainTextEdit();opt=QTextOption();opt.setAlignment(Qt.AlignRight);opt.setTextDirection(Qt.RightToLeft);self.log.document().setDefaultTextOption(opt);self.log.setObjectName("log");self.log.setReadOnly(True);self.log.setMinimumHeight(88);self.log.setMaximumHeight(135);self.log.setPlainText("آماده برای دریافت فهرست");rep.addWidget(self.log);column_a.addWidget(report);column_a.addStretch(1);column_b.addStretch(1)
        footer,fl=card();fl.setContentsMargins(12,7,12,7);fl.addWidget(self.error);fr=QHBoxLayout();self.footer_state=label("ابتدا پیام را بنویسید؛ می‌توانید بازه بگیرید یا مستقیم به همه پیوی‌ها بفرستید.","muted",True);fr.addWidget(self.footer_state,1)
        self.retry_license_btn=button("تلاش مجدد");self.retry_license_btn.clicked.connect(self.run_license_validate);fr.addWidget(self.retry_license_btn)
        self.activate_btn=button("فعال‌سازی کلید","primary");self.activate_btn.clicked.connect(self.activate_current_account);fr.addWidget(self.activate_btn)
        fr.addWidget(self.stop_btn);fr.addWidget(self.cancel_btn);fr.addWidget(self.resume_btn);fr.addWidget(self.send_all_btn);fr.addWidget(self.send_btn);fl.addLayout(fr);outer.addWidget(footer)

    def fail(self, message):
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
        self.accounts.blockSignals(True);self.accounts.clear()
        for r in self.store.list(): self.accounts.addItem(r["name"],r["id"])
        self.accounts.setCurrentIndex(self.accounts.findData(self.store.current)); self.accounts.blockSignals(False)
        self.send_key_combo.blockSignals(True);self.send_key_combo.setCurrentIndex(self.send_key_combo.findData(self.store.send_key()));self.send_key_combo.blockSignals(False)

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
        self.range_count.setText(f"{fa(n)} ردیف" if 1<=n<=MAX_RANGE_SIZE else "بازه نامعتبر")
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

    def request_preview(self):
        first,last=self.first.value(),self.last.value()
        if not (1<=first<=last<=MAX_RANGE_END and last-first+1<=MAX_RANGE_SIZE):
            self.fail(f"بازه باید صعودی و حداکثر {fa(MAX_RANGE_SIZE)} ردیف باشد.");return
        with self.engine.mutex:
            self.engine.preview=[];self.engine.preview_token=None;self.engine.preview_source="personal"
        self.preview_token=None;self.preview_items=[];self.checked_ids.clear();self.preview_page=0;self.rendered_preview_page=None;self.render_preview([])
        self.perform(lambda:self.engine.begin("دریافت بازه",lambda:self.engine.discover(first,last)))

    def request_admin_channels(self):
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

    def send_channel_subscribers(self):
        if not self.license_allows_operations():
            self.fail("برای ارسال، لایسنس را بررسی کنید.")
            return
        if self.view_cache.get("preview_source") != "admin_channels":
            self.fail("ابتدا «دریافت کانال‌های مدیر» را بزنید و کانال‌ها را انتخاب کنید.")
            return
        ids = self.selected_ids()
        if not ids:
            self.fail("حداقل یک کانال را انتخاب کنید.")
            return
        has_content = bool(self.media_file) if self.kind() != "text" else bool(self.message.toPlainText().strip())
        if not has_content:
            self.fail("ابتدا متن یا رسانه پیام را مشخص کنید.")
            return
        prompt = (
            f"{fa(len(ids))} کانال انتخاب شده است.\n"
            "برنامه برای هر کانال همه مشترکین را (با اسکرول) یکی‌یکی باز می‌کند و پیام را ارسال می‌کند.\n"
            "کسانی که در لیست مسدودی برنامه هستند یا آخرین پیامشان شاخص لغو است، رد می‌شوند.\nادامه می‌دهید؟"
        )
        if QMessageBox.question(self, "ارسال به مشترکین کانال", prompt) != QMessageBox.Yes:
            return
        payload = {
            "preview_token": self.view_cache.get("preview_token"),
            "channel_ids": ids,
            "reviewed_recipients": True,
            "message": self.message.toPlainText(),
            "media_type": self.kind(),
            "media_path": str(self.media_file) if self.kind() != "text" and self.media_file else None,
        }
        try:
            self.engine.prepare_channel_subscribers(payload)
        except Exception as exc:
            self.fail(exc)
        self.refresh()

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
            self.people.addItem(item)
        self.people.blockSignals(False);self.empty_hint.setVisible(not items);self.people.setVisible(bool(items))
        self.filter_people(self.search_people.text());self.update_controls()
    def send(self):
        ids=self.selected_ids()
        if not ids:return
        imported=self.view_cache.get("preview_source")=="consent_csv"
        phone_list=self.view_cache.get("preview_source")=="phone_list"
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
        walking=(self.view_cache.get("state") or {}).get("source")=="walk_personal"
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
        if (state or {}).get("source")=="walk_personal":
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
        if not hasattr(self,"send_btn"):return
        licensed=self.license_allows_operations()
        need_activate=self.license.enforce and not licensed and not self.license.offline
        if hasattr(self,"activate_btn"):
            self.activate_btn.setVisible(need_activate)
            self.activate_btn.setEnabled(not self.engine.view(self.preview_page,self.status_page,PAGE_SIZE).get("busy",False))
        if hasattr(self,"retry_license_btn"):
            show_retry=self.license.enforce and (self.license.offline or not licensed)
            self.retry_license_btn.setVisible(show_retry)
        v=self.view_cache;busy=v.get("busy",False);state=v.get("state") or {};summary=state.get("summary",{})
        active=bool(summary.get("pending",0) or summary.get("sending",0) or summary.get("unknown",0))
        unresolved=bool(summary.get("sending",0) or summary.get("unknown",0));has_content=bool(self.media_file) if self.kind()!="text" else bool(self.message.toPlainText().strip());sel=len(self.checked_ids)
        imported=v.get("preview_source")=="consent_csv"
        phone_list=v.get("preview_source")=="phone_list"
        admin_channels=v.get("preview_source")=="admin_channels"
        channel_active=(state.get("source")=="channel_subscribers")
        self.selection_count.setText(f"{fa(sel)} انتخاب شده از {fa(v.get('preview_total',0))} ردیف")
        if admin_channels:
            self.source_hint.setText("کانال‌های تب مدیر · کانال‌ها را تیک بزنید و «ارسال به همه مشترکین» را بزنید.")
            self.review_note.setText("لیست مشترک در برنامه نمایش داده نمی‌شود؛ مسدودی و شاخص لغو هنگام ارسال اعمال می‌شود.")
        elif channel_active:
            self.source_hint.setText("ارسال به مشترکین کانال در جریان یا گزارش‌شده است.")
            self.review_note.setText("جزئیات هر مشترک در گزارش وضعیت پایین نمایش داده می‌شود.")
        elif phone_list:
            self.source_hint.setText("لیست شماره CSV · افزودن مخاطب و ارسال خودکار در ایتا")
            self.review_note.setText("هشدار مسئولیت را بخوانید. گیرندگان را انتخاب کنید و «شروع ارسال» را بزنید.")
        elif imported:
            self.source_hint.setText("فهرست محلی رضایت‌داده · ارسال خودکار")
            self.review_note.setText("رضایت فعال را پیش از ارسال بررسی کنید. پیام‌ها به‌صورت خودکار ارسال می‌شوند.")
        else:
            self.source_hint.setText("شماره آغاز و پایان بر اساس ترتیب فهرست شخصی در زمان دریافت است.")
            self.review_note.setText("بازه بگیرید و انتخاب کنید، یا بدون بازه «ارسال به همه پیوی‌ها» را بزنید.")
        self.phone_disclaimer.setVisible(phone_list)
        self.send_btn.setText("شروع ارسال")
        walking=(state.get("source")=="walk_personal")
        self.footer_state.setText((f"{fa(sel)} گیرنده منتخب · ارسال خودکار") if sel else ("پیام آماده است؛ بازه بگیرید یا به همه پیوی‌ها بفرستید." if has_content else "ابتدا پیام را مشخص کنید."))
        range_ok=1<=self.first.value()<=self.last.value()<=MAX_RANGE_END and self.last.value()-self.first.value()+1<=MAX_RANGE_SIZE
        paused=state.get("paused",False)
        has_queue = walking or bool(summary.get("pending", 0)) or bool(summary.get("unknown", 0))
        show_resume = paused and has_queue and not unresolved
        show_cancel = paused and has_queue and not summary.get("sending", 0)
        self.send_btn.setEnabled(licensed and not busy and not active and bool(v.get("preview_token")) and has_content and sel>=1 and (imported or phone_list or sel<=MAX_RECIPIENTS) and not admin_channels)
        self.phone_import_btn.setEnabled(licensed and not busy)
        self.phone_sample_btn.setEnabled(not busy)
        if hasattr(self, "admin_channels_btn"):
            self.admin_channels_btn.setEnabled(licensed and not busy and not active)
        if hasattr(self, "send_channel_subscribers_btn"):
            self.send_channel_subscribers_btn.setEnabled(
                licensed and not busy and not active and has_content and admin_channels and bool(v.get("preview_token")) and sel >= 1
            )
        self.send_all_btn.setEnabled(licensed and not busy and not active and has_content)
        self.login_btn.setEnabled(
            licensed
            or (
                self.license.enforce
                and not self.license.offline
                and self.license.current_state(
                    self.active_account_id, local_row=self._active_account_row()
                )
                == "need_bind"
            )
        )
        self.inspect_btn.setEnabled(licensed and not busy);self.preview_btn.setEnabled(licensed and not busy and not active and range_ok);self.stop_btn.setEnabled(busy)
        self.resume_btn.setVisible(show_resume);self.resume_btn.setEnabled(show_resume and not busy)
        self.cancel_btn.setVisible(show_cancel);self.cancel_btn.setEnabled(show_cancel and not busy)
        if paused:
            self.footer_state.setText(
                "ارسال متوقف شد؛ همان پیام: «ادامه» · پیام جدید: «لغو باقیمانده»"
                + (" (چند لحظه صبر کنید…)" if busy else "")
            )
        self.accounts.setEnabled(not busy);self.add_account_btn.setEnabled(licensed and not busy and not self.license.offline);self.send_key_combo.setEnabled(licensed and not busy)
        for w in (self.mode_combo,self.pick_media_btn,self.message,self.first,self.last,self.people,self.clear_selection,self.search_people):w.setEnabled(licensed and not busy and not active)
        self.select_all_btn.setEnabled(not busy and not active and bool(v.get("preview_token")) and v.get("preview_total",0)>0)
        blocked_n=len(v.get("blocked_ids") or [])
        self.blocked_count.setText(f"{fa(blocked_n)} مسدود")
        tok=v.get("opt_out_token") or ""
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
        self.block_selected_btn.setEnabled(not busy and not active and bool(v.get("preview_token")) and len(self.checked_ids)>0)
        self.blocked_list_btn.setEnabled(not busy)
        self.opt_out_input.setEnabled(not busy)
        if hasattr(self, "opt_out_footer_cb"):
            self.opt_out_footer_cb.setEnabled(not busy)
        pp=v.get("preview_page",0);pn=v.get("preview_pages",1)
        self.preview_pager.setVisible(pn>1 and bool(v.get("preview_token")));self.preview_page_label.setText(f"صفحه {fa(pp+1)} از {fa(pn)}")
        self.preview_prev.setEnabled(not busy and not active and pp>0);self.preview_next.setEnabled(not busy and not active and pp+1<pn)
        sp=state.get("page",0);sn=state.get("pages",1)
        self.status_pager.setVisible(sn>1 or bool(summary.get("unknown",0)));self.status_page_label.setText(f"صفحه {fa(sp+1)} از {fa(sn)}")
        self.status_prev.setEnabled(sp>0);self.status_next.setEnabled(sp+1<sn)
        self.status_unknown.setVisible(bool(summary.get("unknown",0)));self.status_unknown.setEnabled(state.get("unknown_page") is not None)
        self.login_btn.setText("ورود به حساب (ذخیره شده)" if v.get("login_ready") else "ورود به حساب")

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
        self.update_license_banner()
        self.update_license_action_hint()
        self.update_controls()
        if self.close_when_idle and not v.get("busy"):self.close()

    def closeEvent(self,event):
        if self.engine.view(self.preview_page,self.status_page,PAGE_SIZE).get("busy"):
            if self.close_when_idle:event.ignore();return
            if QMessageBox.question(self,"خروج","عملیات در جریان است. متوقف شود و پس از ذخیره گزارش خارج شویم؟") == QMessageBox.Yes:
                self.close_when_idle=True;self.engine.stop_event.set()
            event.ignore();return
        self.timer.stop();event.accept()


def make_app():
    app=QApplication(sys.argv[:1])
    app.setApplicationName("EitaaSender Desktop")
    app.setLayoutDirection(Qt.RightToLeft)
    # Application-private OFL fonts: no changes to Windows' system fonts.
    family=None
    for filename in ("NotoSansArabic-Regular.ttf","NotoSansArabic-Bold.ttf"):
        path=RESOURCES/"fonts"/filename
        if path.is_file():
            fid=QFontDatabase.addApplicationFont(str(path))
            if fid>=0:
                families=QFontDatabase.applicationFontFamilies(fid)
                if families and family is None:family=families[0]
    font=QFont(family or "Tahoma")
    font.setPixelSize(14)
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
