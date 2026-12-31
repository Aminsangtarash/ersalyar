# -*- coding: utf-8 -*-
"""Persistent, reviewed Eitaa sending queue."""
from __future__ import annotations

import base64
import csv
import hashlib
import json
import mimetypes
import os
import queue
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

APP = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "EitaaSender" / "data"
APP.mkdir(parents=True, exist_ok=True)
PROFILE = Path.home() / "EitaaProfile"
CURRENT = APP / "current.json"
LOCK = APP / "instance.json"
AUTO_TEST_LIMIT = 4
# Numeric list range and per-campaign recipient cap (practical unlimited).
MAX_RANGE_END = 9_999_999
MAX_RANGE_SIZE = MAX_RANGE_END
MAX_RECIPIENTS = MAX_RANGE_END
PAGE_SIZE = 50
# Eitaa official FAQ: subscriber list shows at most ~100 members; no in-list search.
EITAA_CHANNEL_SUBSCRIBER_UI_LIMIT = 100
EITAA_CHANNEL_SUBSCRIBER_LIMIT_NOTE = (
    "ایتا در بخش «مشترکین» کانال فقط حدود ۱۰۰ عضو (معمولاً تازه‌ترین‌ها) را به مدیر نشان می‌دهد "
    "و جستجو در این فهرست ندارد؛ برنامه نمی‌تواند فراتر از همان لیست UI دسترسی داشته باشد."
)
CONSENT_FIELDS = ("peer_id","name","consent_status","consent_at","consent_source")
MAX_IMAGE = 8 * 1024 * 1024
MAX_MEDIA = 100 * 1024 * 1024
MEDIA_EXTENSIONS = {"image": {".png", ".jpg", ".jpeg", ".webp"}, "video": {".mp4", ".webm", ".mov", ".mkv"}, "audio": {".mp3", ".m4a", ".aac", ".wav", ".ogg", ".opus", ".flac"}}
MEDIA_LABELS = {"image": "تصویر", "video": "ویدیو", "audio": "فایل صوتی"}
DEFAULT_OPT_OUT_TOKEN = "12"
OPT_OUT_FOOTER_PREFIX = "برای لغو "
# Next line via insertLineBreak in write_editor — raw "\n" in insertText is dropped.
OPT_OUT_FOOTER_JOIN = "\n"


def opt_out_footer_suffix(token: str) -> str:
    t = digits_to_ascii((token or "").strip()) or DEFAULT_OPT_OUT_TOKEN
    return f"{OPT_OUT_FOOTER_PREFIX}{t} را ارسال کنید."


def compose_message_with_opt_out(body: str, token: str, append_footer: bool) -> str:
    body = (body or "").strip()
    if not append_footer:
        return body
    suffix = opt_out_footer_suffix(token)
    if suffix in body:
        return body
    return f"{body}{OPT_OUT_FOOTER_JOIN}{suffix}" if body else suffix


PERSONAL_FILTER_ID = "10"
ADMIN_FILTER_ID = "15"
TAB = f'[role="tab"][data-filter-id="{PERSONAL_FILTER_ID}"]'
PERSONAL_TAB = (
    f'[role="tab"][data-filter-id="{PERSONAL_FILTER_ID}"], '
    f'.menu-horizontal-div-item[data-filter-id="{PERSONAL_FILTER_ID}"]'
)
PERSONAL_TAB_SELECTED_JS = f"""() => {{
    const fid = "{PERSONAL_FILTER_ID}";
    const tab = document.querySelector(`[role="tab"][data-filter-id="${{fid}}"]`)
        || document.querySelector(`.menu-horizontal-div-item[data-filter-id="${{fid}}"]`);
    return !!(tab && tab.getAttribute('aria-selected') === 'true' && tab.getBoundingClientRect().width > 0);
}}"""
ADMIN_TAB = (
    f'[role="tab"][data-filter-id="{ADMIN_FILTER_ID}"], '
    f'.menu-horizontal-div-item[data-filter-id="{ADMIN_FILTER_ID}"]'
)
ADMIN_CHANNEL_ROW = (
    'ul.chatlist[aria-label*="مدیر"] a.chatlist-chat[data-peer-id^="-"], '
    'ul.chatlist[aria-label*="مدیر"] a.chatlist-chat[href^="#-"]'
)
CHANNEL_EDIT_SCROLL = ".scrollable.scrollable-y:visible"
SUBSCRIBER_CHAT_LIST = (
    "#column-right .selector-list-section-container ul.chatlist, "
    "#column-right ul.chatlist[aria-label*='گفتگو'], "
    ".selector-list-section-container ul.chatlist"
)
SUBSCRIBER_CHAT_ROW = f"{SUBSCRIBER_CHAT_LIST} a.chatlist-chat[data-peer-id]"
CHAT_LIST = 'ul[aria-label="Chats: شخصی"]:visible'
CHAT_LIST_FALLBACKS = (
    'ul[aria-label="Chats: شخصی"]:visible',
    'ul.chatlist[aria-label*="شخصی"]:visible',
)
ADMIN_CHAT_LIST = (
    'ul.chatlist.virtual-chatlist[aria-label*="Chats: مدیر"]:visible, '
    'ul.chatlist[aria-label*="مدیر"]:visible'
)
ROWS = 'a.chatlist-chat[data-peer-id]'
MAIN_SEARCH_TOGGLE = "#main-search"
SEARCH_INPUT = (
    "#search-container input, .search-super input.input-search-input, "
    "input.input-search-input, .search-input input"
)
DELETED_PEER_RE = re.compile(
    r"deleted\s*account|account\s*deleted|حساب\s*حذف|کاربر\s*حذف|حذف[\s-]*شده",
    re.I,
)
NO_SEND_PEER_RE = re.compile(
    r"نمی\s*توانید\s*پیام|امکان\s*ارسال\s*پیام\s*وجود\s*ندار|"
    r"you\s+can.?t\s+write|can.?t\s+send\s+messages|پیام\s*خصوصی\s*غیرفعال|کاربر\s*ناموجود",
    re.I,
)
PEER_SEND_BLOCK_JS = """(peerId) => {
    const pid = String(peerId || '');
    const deletedRe = /deleted\\s*account|account\\s*deleted|حساب\\s*حذف|کاربر\\s*حذف|حذف[\\s-]*شده/i;
    const banRe = /نمی[\\s-]*توانید|امکان\\s*ارسال|ارسال\\s*پیام\\s*وجود\\s*ندار|you can.?t write|can.?t send messages|پیام\\s*خصوصی\\s*غیرفعال/i;
    const row = document.querySelector('a.chatlist-chat[data-peer-id="' + pid + '"]');
    if (row && deletedRe.test((row.innerText || '').replace(/\\s+/g, ' '))) {
        return 'deleted';
    }
    const col = document.querySelector('#column-center');
    if (!col) return null;
    const blob = (col.innerText || '').replace(/\\s+/g, ' ');
    if (deletedRe.test(blob.slice(0, 4500))) return 'deleted';
    if (banRe.test(blob.slice(0, 4500))) return 'restricted';
    const ed = document.querySelector(
        'div.input-message-input[role="textbox"][data-peer-id="' + pid + '"]:not(.input-field-input-fake)'
    );
    if (col.querySelector('.chat, .bubbles, .bubbles-inner') && !ed) {
        if (banRe.test(blob) || deletedRe.test(blob)) return 'no_editor';
        const info = col.querySelector('.chat-info[data-peer-id="' + pid + '"], [data-peer-id="' + pid + '"]');
        if (info && !ed) return 'no_editor';
    }
    return null;
}"""
AUTH_PHONE_INPUT_SELECTORS = (
    "#sign-in-phone-number",
    "#phone-number",
    "input[type='tel']",
    "input[inputmode='tel']",
    ".input-field-phone .input-field-input",
    ".input-field-phone input",
)
CHAT_LIST_SCROLL_JS = """(ul, options) => {
    let e=ul, fallback=null, scroller=null;
    while (e && e!==document.documentElement) {
        if (e.clientHeight>0 && /auto|scroll|overlay/.test(getComputedStyle(e).overflowY)) {
            if (!fallback) fallback=e;
            if (e.scrollHeight>e.clientHeight+1) { scroller=e; break; }
        }
        e=e.parentElement;
    }
    scroller=scroller||fallback;
    if (!scroller) return null;
    const prev=scroller.scrollTop;
    const maximum=Math.max(0,scroller.scrollHeight-scroller.clientHeight);
    let next=prev;
    if (options.mode==='top') next=0;
    else if (options.mode==='bottom') next=maximum;
    else if (options.mode==='seek') next=Math.max(0,Math.min(maximum,options.target));
    else if (options.mode==='advance') next=Math.min(maximum,prev+Math.max(1,scroller.clientHeight*(options.stride||0.55)));
    if (next!==prev) scroller.scrollTo({top:next,behavior:'instant'});
    return {before:prev,after:scroller.scrollTop,max:maximum};
}"""
LIST_ROWS_JS = r"""ul => {
    const top=ul.getBoundingClientRect().top;
    return [...ul.querySelectorAll('a.chatlist-chat[data-peer-id]')]
        .filter(el => el.getBoundingClientRect().height>0)
        .map(el => {
            const id=el.dataset.peerId;
            const name=el.querySelector('.peer-title')?.innerText?.trim()||'';
            const text=(el.innerText||'').replace(/\u200c/g,'');
            const eligible=Boolean(name && /^\d+$/.test(id) && name !== 'ایتا' &&
                name !== 'پیام‌های ذخیره شده' && name !== 'پیام های ذخیره شده' &&
                !text.includes('تبلیغات') && !text.includes('پیامهای ذخیره شده'));
            const pickTime = () => {
                // تاریخ آخرین پیام ردیف: div.row-title.row-title-right.row-title-right-secondary.dialog-title-details
                //   > span.message-time > span.i18n  (مثل ۱۴۰۳/۰۸/۸)
                const preferred = el.querySelector(
                    '.row-title-right-secondary.dialog-title-details .message-time .i18n, '
                    + '.dialog-title-details .message-time .i18n'
                );
                if (preferred) {
                    const t = (preferred.innerText || preferred.textContent || '')
                        .replace(/\u200c/g, '').trim();
                    if (t) return t;
                }
                const nodes = el.querySelectorAll(
                    '.dialog-title-details .message-time .i18n, .dialog-title-details .message-time, '
                    + '.row-title-right-secondary .message-time, .row-time, .message-time, time'
                );
                for (const node of nodes) {
                    const t = (node.innerText || node.textContent || node.getAttribute('datetime') || '')
                        .replace(/\u200c/g, '').trim();
                    if (t) return t;
                }
                return '';
            };
            const rowTime = pickTime();
            return {id,name,eligible,pos:Math.round(el.getBoundingClientRect().top-top),rowTime};
        })
        .filter(p=>/^-?\d+$/.test(p.id))
        .sort((a,b)=>a.pos-b.pos);
}"""
PERSONAL_LIST_ROWS_PAGE_JS = r"""() => {
    const userPeer = (id) => /^[1-9]\d*$/.test(String(id || ''));
    const rowName = (el) => {
        const sels = [
            '.peer-title', '.user-title .peer-title', '.dialog-title .peer-title',
            '.row-title .peer-title', '.chat-title', '.title'
        ];
        for (const sel of sels) {
            const t = el.querySelector(sel);
            const n = (t?.innerText || t?.textContent || '').replace(/\u200c/g, '').trim();
            if (n) return n;
        }
        const labelled = (el.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean)[0];
        const node = labelled && document.getElementById(labelled);
        return (node?.innerText || node?.textContent || '').replace(/\u200c/g, '').trim();
    };
    const findUl = () => {
        let best = null, bestN = 0;
        const candidates = document.querySelectorAll(
            '#column-left ul.chatlist, ul.chatlist.virtual-chatlist, ul.chatlist[role="list"]'
        );
        for (const ul of candidates) {
            const lab = (ul.getAttribute('aria-label') || '').toLowerCase();
            if (lab.includes('مدیر') || lab.includes('admin')) continue;
            const r = ul.getBoundingClientRect();
            if (r.width < 16 || r.height < 32) continue;
            const n = [...ul.querySelectorAll('a.chatlist-chat[data-peer-id]')]
                .filter((el) => userPeer(el.getAttribute('data-peer-id'))).length;
            if (n > bestN) { bestN = n; best = ul; }
        }
        return best;
    };
    const ul = findUl();
    if (!ul) return [];
    const top = ul.getBoundingClientRect().top;
    return [...ul.querySelectorAll('a.chatlist-chat[data-peer-id]')]
        .filter((el) => el.getBoundingClientRect().height > 0)
        .map((el) => {
            const id = el.getAttribute('data-peer-id') || '';
            let name = rowName(el);
            const text = (el.innerText || '').replace(/\u200c/g, '');
            const deleted = /deleted\s*account|account\s*deleted|حساب\s*حذف|کاربر\s*حذف|حذف[\s-]*شده/i.test(text)
                || /حساب\s*حذف|حذف[\s-]*شده/i.test(name);
            if (!name && userPeer(id)) name = 'مخاطب ' + id;
            const eligible = Boolean(
                userPeer(id) && name && !deleted && name !== 'ایتا'
                && name !== 'پیام‌های ذخیره شده' && name !== 'پیام های ذخیره شده'
                && !text.includes('تبلیغات') && !text.includes('پیامهای ذخیره شده')
            );
            const pickTime = () => {
                const preferred = el.querySelector(
                    '.row-title-right-secondary.dialog-title-details .message-time .i18n, '
                    + '.dialog-title-details .message-time .i18n'
                );
                if (preferred) {
                    const t = (preferred.innerText || preferred.textContent || '')
                        .replace(/\u200c/g, '').trim();
                    if (t) return t;
                }
                const nodes = el.querySelectorAll(
                    '.dialog-title-details .message-time .i18n, .dialog-title-details .message-time, '
                    + '.row-title-right-secondary .message-time, .row-time, .message-time, time'
                );
                for (const node of nodes) {
                    const t = (node.innerText || node.textContent || node.getAttribute('datetime') || '')
                        .replace(/\u200c/g, '').trim();
                    if (t) return t;
                }
                return '';
            };
            return {
                id, name, eligible,
                pos: Math.round(el.getBoundingClientRect().top - top),
                rowTime: pickTime(),
            };
        })
        .filter((p) => userPeer(p.id))
        .sort((a, b) => a.pos - b.pos);
}"""
# پیمایش سریع فهرست شخصی برای بازهٔ تاریخ: صدها اسکرول در یک فراخوانی، بدون باز کردن چت.
PERSONAL_DATE_SCAN_JS = r"""async (opts) => {
    const personalList = () => {
        const fid = String(opts.filterId || '10');
        const tab = document.querySelector(`[role="tab"][data-filter-id="${fid}"]`)
            || document.querySelector(`.menu-horizontal-div-item[data-filter-id="${fid}"]`);
        if (!tab || tab.getAttribute('aria-selected') !== 'true') return null;
        const ul = document.querySelector('ul[aria-label="Chats: شخصی"]');
        if (!ul) return null;
        const r = ul.getBoundingClientRect();
        const s = getComputedStyle(ul);
        if (r.height < 20 || r.width < 20 || s.display === 'none' || s.visibility === 'hidden') return null;
        return ul;
    };
    const ul = personalList();
    // تب «همه» یا فهرست پنهان را اسکرول نکن؛ وگرنه جایگاه بازه از دست می‌رود.
    if (!ul) return {needPersonal: true, rows: [], steps: 0};
    let e = ul, fallback = null, scroller = null;
    while (e && e !== document.documentElement) {
        if (e.clientHeight > 0 && /auto|scroll|overlay/.test(getComputedStyle(e).overflowY)) {
            if (!fallback) fallback = e;
            if (e.scrollHeight > e.clientHeight + 1) { scroller = e; break; }
        }
        e = e.parentElement;
    }
    scroller = scroller || fallback;
    if (!scroller) return {error: 'no-scroller'};
    const skip = window.__eitaaSkip || new Set();
    const faDigits = '۰۱۲۳۴۵۶۷۸۹';
    const toAscii = (s) => (s || '').replace(/[۰-۹]/g, (d) => String(faDigits.indexOf(d)));
    // مقایسه دقیق: ابتدا سال، سپس ماه، سپس روز.
    const ymdOf = (raw) => {
        const t = toAscii((raw || '').replace(/\u200c/g, '')).trim();
        const m = t.match(/(\d{4})[\/.-](\d{1,2})[\/.-](\d{1,2})/);
        if (m) {
            const y = +m[1], mo = +m[2], d = +m[3];
            if (y >= 1300 && y <= 1500) return [y, mo, d];
            if (y > 1700) return [y - (mo > 3 || (mo === 3 && d >= 21) ? 621 : 622), 1, 1];
        }
        return [opts.refYear, 12, 31];
    };
    const cmp = (a, b) => (a[0] !== b[0] ? a[0] - b[0] : a[1] !== b[1] ? a[1] - b[1] : a[2] - b[2]);
    const pickTime = (el) => {
        const pref = el.querySelector(
            '.row-title-right-secondary.dialog-title-details .message-time .i18n, '
            + '.dialog-title-details .message-time .i18n'
        );
        if (pref) {
            const t = (pref.innerText || pref.textContent || '').replace(/\u200c/g, '').trim();
            if (t) return t;
        }
        const nodes = el.querySelectorAll(
            '.dialog-title-details .message-time .i18n, .dialog-title-details .message-time, '
            + '.row-title-right-secondary .message-time, .row-time, .message-time, time'
        );
        for (const n of nodes) {
            const t = (n.innerText || n.textContent || n.getAttribute('datetime') || '')
                .replace(/\u200c/g, '').trim();
            if (t) return t;
        }
        return '';
    };
    const readBatch = () => {
        const top = ul.getBoundingClientRect().top;
        return [...ul.querySelectorAll('a.chatlist-chat[data-peer-id]')]
            .filter((el) => el.getBoundingClientRect().height > 0)
            .map((el) => {
                const id = el.getAttribute('data-peer-id') || '';
                const title = el.querySelector('.peer-title');
                const name = (title?.innerText || title?.textContent || '').replace(/\u200c/g, '').trim();
                const text = (el.innerText || '').replace(/\u200c/g, '');
                const eligible = Boolean(
                    /^[1-9]\d*$/.test(id) && name && name !== 'ایتا'
                    && name !== 'پیام‌های ذخیره شده' && name !== 'پیام های ذخیره شده'
                    && !text.includes('تبلیغات') && !text.includes('پیامهای ذخیره شده')
                );
                return {id, name, eligible, rowTime: pickTime(el), pos: Math.round(el.getBoundingClientRect().top - top)};
            })
            .filter((r) => r.eligible && !skip.has(r.id))
            .sort((a, b) => a.pos - b.pos);
    };
    const found = [];
    const emitted = new Set();
    const limit = opts.limit || 1;
    let steps = 0, seen = 0, reachedOlder = false, bottom = false;
    const maxScroll = () => Math.max(0, scroller.scrollHeight - scroller.clientHeight);
    if (opts.keepScroll > 1 && scroller.scrollTop + 8 < opts.keepScroll) {
        for (let i = 0; i < 8 && maxScroll() + 1 < opts.keepScroll; i++) {
            await new Promise((r) => setTimeout(r, 40));
        }
        scroller.scrollTo({top: Math.min(maxScroll(), opts.keepScroll), behavior: 'instant'});
        await new Promise((r) => setTimeout(r, 40));
    }
    const skeletonCount = () => [...ul.querySelectorAll('[class*="skeleton"], [class*="placeholder"], .is-loading')]
        .filter((el) => el.getBoundingClientRect().height > 4 && getComputedStyle(el).display !== 'none').length;
    for (; steps < (opts.maxSteps || 250); steps++) {
        let batch = readBatch();
        if (batch.length === 0 && skeletonCount() > 0) {
            // اسکلتون‌ها هنوز لود نشده‌اند؛ جلو نرویم تا ردیف‌ها پر شوند.
            let waited = 0;
            while (waited < 3000 && skeletonCount() > 0 && readBatch().length === 0) {
                await new Promise((r) => setTimeout(r, 150));
                waited += 150;
            }
            batch = readBatch();
            if (batch.length === 0) {
                return {rows: found, steps, seen, waiting: true, skeletons: skeletonCount(), max: maxScroll(), after: scroller.scrollTop};
            }
        }
        if (batch.some((r) => !r.rowTime)) {
            await new Promise((r) => setTimeout(r, 150));
            batch = readBatch();
        }
        seen += batch.length;
        // فهرست تازه‌تر→قدیمی‌تر است؛ اول فقط آخرین (قدیمی‌ترین) ردیف صفحه را چک می‌کنیم.
        const oldest = batch[batch.length - 1];
        const oldestD = oldest ? ymdOf(oldest.rowTime) : null;
        // به محض رسیدن به «از» متوقف می‌شویم (نیازی به چند صفحه تحمل نیست).
        if (oldestD && opts.start && cmp(oldestD, opts.start) < 0) { reachedOlder = true; break; }
        if (oldestD && opts.end && cmp(oldestD, opts.end) > 0) {
            // همهٔ ردیف‌های این صفحه جدیدتر از «تا»اند؛ یک‌جا رد می‌شوند بدون بررسی تک‌تک.
            for (const r of batch) skip.add(r.id);
        } else {
            // قدیمی‌ترین ردیف در بازه است؛ به سمت بالا (تازه‌ترها) بررسی می‌کنیم و
            // به‌محض رسیدن به اولین ردیف جدیدتر از «تا»، بقیهٔ بالاترها را یک‌جا رد می‌کنیم.
            for (let i = batch.length - 1; i >= 0; i--) {
                const r = batch[i];
                const d = ymdOf(r.rowTime);
                if (opts.end && cmp(d, opts.end) > 0) {
                    for (let j = 0; j <= i; j++) skip.add(batch[j].id);
                    break;
                }
                if (opts.start && cmp(d, opts.start) < 0) { skip.add(r.id); continue; }
                if (emitted.has(r.id)) continue;
                emitted.add(r.id);
                skip.add(r.id);
                found.push(r);
                if (found.length >= limit) break;
            }
        }
        if (found.length >= limit || reachedOlder) {
            return {rows: found, steps, seen, reachedOlder, bottom, max: maxScroll(), after: scroller.scrollTop};
        }
        const before = scroller.scrollTop;
        const max = maxScroll();
        if (before >= max - 2) {
            await new Promise((r) => setTimeout(r, 35));
            if (maxScroll() <= max + 1) { bottom = true; break; }
        } else {
            scroller.scrollTo({top: Math.min(max, before + Math.max(1, scroller.clientHeight * (opts.stride || 1.1))), behavior: 'instant'});
            await new Promise((r) => setTimeout(r, 4));
        }
    }
    return {rows: found, steps, seen, reachedOlder, bottom, max: maxScroll(), after: scroller.scrollTop};
}"""
PERSONAL_CHAT_SCROLL_PAGE_JS = r"""(options) => {
    const userPeer = (id) => /^[1-9]\d*$/.test(String(id || ''));
    let best = null, bestN = 0;
    for (const ul of document.querySelectorAll(
        '#column-left ul.chatlist, ul.chatlist.virtual-chatlist, ul.chatlist[role="list"]'
    )) {
        const lab = (ul.getAttribute('aria-label') || '').toLowerCase();
        if (lab.includes('مدیر') || lab.includes('admin')) continue;
        const r = ul.getBoundingClientRect();
        if (r.width < 16 || r.height < 32) continue;
        const n = [...ul.querySelectorAll('a.chatlist-chat[data-peer-id]')]
            .filter((el) => userPeer(el.getAttribute('data-peer-id'))).length;
        if (n > bestN) { bestN = n; best = ul; }
    }
    if (!best) return null;
    let e = best, fallback = null, scroller = null;
    while (e && e !== document.documentElement) {
        if (e.clientHeight > 0 && /auto|scroll|overlay/.test(getComputedStyle(e).overflowY)) {
            if (!fallback) fallback = e;
            if (e.scrollHeight > e.clientHeight + 1) { scroller = e; break; }
        }
        e = e.parentElement;
    }
    scroller = scroller || fallback;
    if (!scroller) return null;
    const prev = scroller.scrollTop;
    const maximum = Math.max(0, scroller.scrollHeight - scroller.clientHeight);
    let next = prev;
    const mode = (options && options.mode) || 'advance';
    if (mode === 'top') next = 0;
    else if (mode === 'seek') next = Math.max(0, Math.min(maximum, options.target));
    else if (mode === 'advance') {
        next = Math.min(maximum, prev + Math.max(1, scroller.clientHeight * (options.stride || 0.55)));
    }
    if (next !== prev) scroller.scrollTo({ top: next, behavior: 'instant' });
    return { before: prev, after: scroller.scrollTop, max: maximum };
}"""
ADMIN_LIST_ROWS_JS = r"""ul => {
    const top = ul.getBoundingClientRect().top;
    const parseId = (el) => {
        let id = el.getAttribute('data-peer-id') || '';
        if (/^-\\d+$/.test(id)) return id;
        const h = el.getAttribute('href') || '';
        const m = h.match(/^#(-\\d+)$/);
        return m ? m[1] : '';
    };
    const rows = [];
    for (const el of ul.querySelectorAll('a.chatlist-chat')) {
        const id = parseId(el);
        if (!/^-\\d+$/.test(id)) continue;
        const title = el.querySelector('.dialog-title .peer-title, .user-title .peer-title, .peer-title');
        let name = (title?.innerText || title?.textContent || '').trim();
        if (!name) {
            const labelled = (el.getAttribute('aria-labelledby') || '').split(/\\s+/)[0];
            const node = labelled && document.getElementById(labelled);
            name = (node?.innerText || node?.textContent || '').trim();
        }
        if (!name) name = 'کانال ' + id;
        const box = el.getBoundingClientRect();
        rows.push({id, name, eligible: true, pos: Math.round((box.top || 0) - top)});
    }
    rows.sort((a, b) => a.pos - b.pos);
    return rows;
}"""
ADMIN_LIST_EVAL = r"""(req) => {
    const FILTER = '15';
    const vis = (el) => {
        const r = el.getBoundingClientRect(), s = getComputedStyle(el);
        return r.width > 2 && r.height > 2 && s.display !== 'none' && s.visibility !== 'hidden';
    };
    const adminContext = () => {
        const tab = document.querySelector(`[role="tab"][data-filter-id="${FILTER}"]`);
        const selected = tab && tab.getAttribute('aria-selected') === 'true';
        let panel = null;
        if (tab) {
            const pid = tab.getAttribute('aria-controls');
            if (pid) panel = document.getElementById(pid);
        }
        if (!panel) {
            panel = document.querySelector('.horizontal-menu-panel.active, .folders-container .active, #column-left');
        }
        if (!panel) panel = document.querySelector('#column-left');
        if (!panel) panel = document.body;
        const left = document.querySelector('#column-left');
        return {tab, selected, panel, left};
    };
    const parseChannelId = (el) => {
        let id = (el.getAttribute && el.getAttribute('data-peer-id')) || el.dataset?.peerId || '';
        if (id && /^-\\d+$/.test(id)) return id;
        const href = (el.getAttribute && el.getAttribute('href')) || '';
        const hm = href.match(/^#(-\\d+)$/);
        if (hm) return hm[1];
        const inner = el.querySelector && el.querySelector('[data-peer-id^="-"]');
        if (inner) {
            id = inner.getAttribute('data-peer-id') || '';
            if (/^-\\d+$/.test(id)) return id;
        }
        return '';
    };
    const rowName = (el) => {
        const pick = (sel) => {
            const node = el.querySelector(sel);
            if (!node) return '';
            return (node.innerText || node.textContent || '').trim();
        };
        let name = pick('.peer-title') || pick('.user-title .peer-title') || pick('.user-title')
            || pick('.dialog-title') || pick('.row-title') || '';
        if (!name) {
            const labelled = (el.getAttribute && el.getAttribute('aria-labelledby')) || '';
            for (const tid of labelled.split(/\\s+/)) {
                const tnode = tid && document.getElementById(tid);
                const t = (tnode?.innerText || tnode?.textContent || '').trim();
                if (t) { name = t; break; }
            }
        }
        if (!name) {
            const raw = (el.innerText || el.textContent || '').trim().replace(/\\s+/g, ' ');
            if (raw) name = raw.slice(0, 120);
        }
        return name;
    };
    const adminChatUl = () => {
        const left = document.querySelector('#column-left');
        if (!left) return null;
        const pick = (ul) => {
            if (!ul || ul.classList.contains('promo-container')) return false;
            const label = ul.getAttribute('aria-label') || '';
            return label.includes('مدیر') || /Chats:\\s*مدیر/i.test(label);
        };
        for (const ul of left.querySelectorAll('ul.chatlist.virtual-chatlist, ul.chatlist[role="list"]')) {
            if (pick(ul)) return ul;
        }
        const fallback = left.querySelector('ul[aria-label*="مدیر"]');
        return pick(fallback) ? fallback : null;
    };
    const listScope = () => {
        const ctx = adminContext();
        const ul = adminChatUl();
        const scopes = [];
        if (ul) scopes.push(ul);
        else {
            const left = ctx.left || document.querySelector('#column-left');
            if (left) scopes.push(left);
        }
        return {ctx, scopes};
    };
    const findScroller = (scope) => {
        const anchor = scope.querySelector('a.chatlist-chat[href^="#-"], a.chatlist-chat[data-peer-id^="-"]');
        let scroller = null;
        let node = anchor || scope;
        while (node && node !== document.documentElement) {
            const s = getComputedStyle(node);
            if (node.clientHeight > 0 && /auto|scroll|overlay/.test(s.overflowY)) {
                if (node.scrollHeight > node.clientHeight + 1) { scroller = node; break; }
                if (!scroller) scroller = node;
            }
            node = node.parentElement;
        }
        if (!scroller) {
            scroller = scope.querySelector('ul.chatlist, .chatlist, .scrollable, ul[aria-label*="مدیر"]') || scope;
        }
        return scroller;
    };
    const collectRows = (opts) => {
        const requireVisible = !(opts && opts.includeHidden);
        const {ctx, scopes} = listScope();
        const seen = new Set();
        const out = [];
        let top = 0;
        for (const scope of scopes) {
            if (!scope) continue;
            const box = scope.getBoundingClientRect();
            if (box && box.top) top = box.top;
            const nodes = scope.querySelectorAll('a.chatlist-chat[data-peer-id], a.chatlist-chat[href^="#-"]');
            for (const el of nodes) {
                if (requireVisible && !vis(el)) continue;
                const id = parseChannelId(el);
                if (!id || !/^-\\d+$/.test(id)) continue;
                if (seen.has(id)) continue;
                let name = rowName(el);
                if (!name) name = 'کانال ' + id;
                seen.add(id);
                out.push({id, name, eligible: true, pos: Math.round(el.getBoundingClientRect().top - top)});
            }
            if (out.length >= 1 && scope === scopes[0]) break;
        }
        out.sort((a, b) => a.pos - b.pos);
        return {rows: out, selected: !!ctx.selected, panelId: ctx.tab?.getAttribute('aria-controls') || ''};
    };
    const op = (req && req.op) || 'rows';
    const opts = (req && req.opts) || {};
    if (op === 'diag') {
        const {ctx} = listScope();
        const ul = adminChatUl();
        const promo = document.querySelector('#column-left ul.promo-container');
        const all = ul ? ul.querySelectorAll('a.chatlist-chat') : [];
        const neg = [...all].filter(el => parseChannelId(el));
        return {
            tabSelected: !!ctx.selected,
            panelId: ctx.tab?.getAttribute('aria-controls') || null,
            listAria: ul ? ul.getAttribute('aria-label') : null,
            promoPresent: !!promo,
            anchorsInPanel: all.length,
            anchorsVisible: [...all].filter(vis).length,
            anchorsNegative: neg.length,
            sample: neg.slice(0, 4).map(el => ({
                id: parseChannelId(el),
                name: rowName(el).slice(0, 40),
                href: (el.getAttribute('href') || '').slice(0, 24),
            })),
        };
    }
    if (op === 'scroll') {
        const ul = adminChatUl();
        if (!ul) return null;
        const anchor = ul.querySelector('a.chatlist-chat[data-peer-id^="-"], a.chatlist-chat[href^="#-"]');
        let scroller = null;
        let node = anchor || ul;
        while (node && node !== document.documentElement) {
            const s = getComputedStyle(node);
            if (node.clientHeight > 0 && /auto|scroll|overlay/.test(s.overflowY)) {
                if (node.scrollHeight > node.clientHeight + 1) { scroller = node; break; }
                if (!scroller) scroller = node;
            }
            node = node.parentElement;
        }
        if (!scroller) scroller = ul.parentElement || ul;
        if (!scroller) return null;
        const prev = scroller.scrollTop;
        const maximum = Math.max(0, scroller.scrollHeight - scroller.clientHeight);
        let next = prev;
        if (opts.mode === 'top') next = 0;
        else if (opts.mode === 'advance') {
            next = Math.min(maximum, prev + Math.max(1, scroller.clientHeight * (opts.stride || 0.55)));
        }
        if (next !== prev) scroller.scrollTo({top: next, behavior: 'instant'});
        return {before: prev, after: scroller.scrollTop, max: maximum};
    }
    const packed = collectRows(opts);
    return packed.rows;
}"""
SUBSCRIBER_PANEL_SCOPE_JS = r"""
    const userPeer = (id) => /^[1-9]\d*$/.test(id || '');
    const subscriberMemberLists = () => {
        const left = document.querySelector('#column-left');
        const out = [];
        const seen = new Set();
        const add = (ul) => {
            if (!ul || seen.has(ul)) return;
            if (left && left.contains(ul)) return;
            const ok = [...ul.querySelectorAll('a.chatlist-chat[data-peer-id]')]
                .some(n => userPeer(n.getAttribute('data-peer-id')));
            if (!ok) return;
            seen.add(ul);
            out.push(ul);
        };
        for (const ul of document.querySelectorAll('.selector-list-section-container ul.chatlist')) add(ul);
        for (const ul of document.querySelectorAll('ul.chatlist[aria-label*="گفتگو"]')) add(ul);
        return out;
    };
    const subscriberScope = () => {
        const left = document.querySelector('#column-left');
        const scopes = [];
        const seen = new Set();
        const push = (el) => {
            if (!el || seen.has(el)) return;
            if (left && left.contains(el)) return;
            seen.add(el);
            scopes.push(el);
        };
        for (const ul of subscriberMemberLists()) {
            push(ul);
            const scroll = ul.closest('.scrollable.scrollable-y');
            if (scroll) push(scroll);
        }
        if (scopes.length) return scopes;
        const pushScope = (el) => {
            if (!el || seen.has(el)) return;
            if (left && left.contains(el)) return;
            const hasUser = [...el.querySelectorAll('a.chatlist-chat[data-peer-id]')]
                .some(n => userPeer(n.getAttribute('data-peer-id')));
            if (!hasUser && el.id !== 'column-right') return;
            push(el);
        };
        pushScope(document.querySelector('#column-right'));
        for (const el of document.querySelectorAll('.sidebar-slider, .sidebar-content, .scrollable.scrollable-y')) {
            pushScope(el);
        }
        if (scopes.length) return scopes;
        const right = document.querySelector('#column-right');
        return right ? [right] : [];
    };
"""
SUBSCRIBER_PANEL_READY_JS = r"""() => {
    const userPeer = (id) => /^[1-9]\d*$/.test(id || '');
    const left = document.querySelector('#column-left');
    const lists = [
        ...document.querySelectorAll('.selector-list-section-container ul.chatlist'),
        ...document.querySelectorAll('ul.chatlist[aria-label*="گفتگو"]'),
    ];
    for (const ul of lists) {
        if (left && left.contains(ul)) continue;
        for (const el of ul.querySelectorAll('a.chatlist-chat[data-peer-id]')) {
            if (userPeer(el.getAttribute('data-peer-id'))) return true;
        }
    }
    for (const el of document.querySelectorAll('a.chatlist-chat[data-peer-id]')) {
        if (left && left.contains(el)) continue;
        if (userPeer(el.getAttribute('data-peer-id'))) return true;
    }
    return false;
}"""
SUBSCRIBER_PANEL_ROWS_JS = (
    r"""() => {"""
    + SUBSCRIBER_PANEL_SCOPE_JS
    + r"""
    const vis = (el) => {
        const r = el.getBoundingClientRect(), s = getComputedStyle(el);
        return r.width > 2 && r.height > 2 && s.display !== 'none' && s.visibility !== 'hidden';
    };
    const rowName = (el) => {
        const t = el.querySelector('.peer-title, .user-title .peer-title');
        const n = (t?.innerText || t?.textContent || '').trim();
        if (n) return n;
        const labelled = (el.getAttribute('aria-labelledby') || '').split(/\s+/)[0];
        const node = labelled && document.getElementById(labelled);
        return (node?.innerText || node?.textContent || '').trim();
    };
    const seen = new Set();
    const out = [];
    const pushRow = (el, top) => {
        const id = el.getAttribute('data-peer-id') || '';
        if (!userPeer(id) || seen.has(id)) return;
        seen.add(id);
        let name = rowName(el) || ('مشترک ' + id);
        let pos = 0;
        try { pos = Math.round((el.getBoundingClientRect().top || 0) - top); } catch (e) {}
        out.push({id, name, pos});
    };
    for (const ul of subscriberMemberLists()) {
        const top = ul.getBoundingClientRect ? ul.getBoundingClientRect().top : 0;
        for (const el of ul.querySelectorAll('a.chatlist-chat[data-peer-id]')) pushRow(el, top);
    }
    for (const scope of subscriberScope()) {
        const top = scope.getBoundingClientRect ? scope.getBoundingClientRect().top : 0;
        for (const el of scope.querySelectorAll('a.chatlist-chat[data-peer-id]')) {
            const id = el.getAttribute('data-peer-id') || '';
            if (!userPeer(id) || seen.has(id)) continue;
            if (!vis(el)) continue;
            pushRow(el, top);
        }
    }
    if (!out.length) {
        for (const scope of subscriberScope()) {
            const top = scope.getBoundingClientRect ? scope.getBoundingClientRect().top : 0;
            for (const el of scope.querySelectorAll('a.chatlist-chat[data-peer-id]')) pushRow(el, top);
        }
    }
    out.sort((a, b) => a.pos - b.pos);
    return out;
}"""
)
SUBSCRIBER_PANEL_DIAG_JS = (
    r"""() => {"""
    + SUBSCRIBER_PANEL_SCOPE_JS
    + r"""
    const countIn = (root) => {
        if (!root) return {pos: 0, neg: 0, all: 0};
        let pos = 0, neg = 0, all = 0;
        for (const el of root.querySelectorAll('a.chatlist-chat[data-peer-id]')) {
            all++;
            const id = el.getAttribute('data-peer-id') || '';
            if (userPeer(id)) pos++;
            else if (/^-\\d+$/.test(id)) neg++;
        }
        return {pos, neg, all};
    };
    const sampleIds = [];
    const left = document.querySelector('#column-left');
    for (const el of document.querySelectorAll('a.chatlist-chat[data-peer-id]')) {
        if (left && left.contains(el)) continue;
        const id = el.getAttribute('data-peer-id') || '';
        if (userPeer(id) && sampleIds.length < 5) sampleIds.push(id);
    }
    const memberUl = document.querySelector(
        '.selector-list-section-container ul.chatlist, ul.chatlist[aria-label*="گفتگو"]'
    );
    return {
        scopes: subscriberScope().map(s => s.id || (s.className || '').slice(0, 48)),
        memberList: countIn(memberUl),
        columnRight: countIn(document.querySelector('#column-right')),
        columnLeft: countIn(document.querySelector('#column-left')),
        sampleUserIds: sampleIds,
    };
}"""
)
SUBSCRIBER_PANEL_SCROLL_EVAL = (
    r"""(options) => {"""
    + SUBSCRIBER_PANEL_SCOPE_JS
    + r"""
    const vis = (el) => {
        const r = el.getBoundingClientRect(), s = getComputedStyle(el);
        return r.width > 4 && r.height > 4 && s.display !== 'none';
    };
    let scroller = null;
    const lists = subscriberMemberLists();
  if (lists.length) {
    const scroll = lists[0].closest('.scrollable.scrollable-y');
    if (scroll && scroll.scrollHeight > scroll.clientHeight + 1) scroller = scroll;
  }
    for (const scope of subscriberScope()) {
        const anchor = [...scope.querySelectorAll('a.chatlist-chat[data-peer-id]')]
            .find(el => userPeer(el.getAttribute('data-peer-id')));
        let node = anchor || scope;
        while (node && node !== document.documentElement) {
            const s = getComputedStyle(node);
            if (node.clientHeight > 0 && /auto|scroll|overlay/.test(s.overflowY)
                && node.scrollHeight > node.clientHeight + 1) {
                scroller = node;
                break;
            }
            node = node.parentElement;
        }
        if (scroller) break;
    }
    if (!scroller) {
        const roots = subscriberScope();
        scroller = roots.find(r => r.scrollHeight > r.clientHeight + 2) || roots[0];
    }
    if (!scroller) return null;
    let e = scroller;
    let fallback = null;
    while (e && e !== document.documentElement) {
        if (e.clientHeight > 0 && /auto|scroll|overlay/.test(getComputedStyle(e).overflowY)) {
            if (!fallback) fallback = e;
            if (e.scrollHeight > e.clientHeight + 1) { scroller = e; break; }
        }
        e = e.parentElement;
    }
    scroller = scroller || fallback;
    if (!scroller || scroller.scrollHeight <= scroller.clientHeight + 1) return {before:0,after:0,max:0};
    const opts = options || {};
    const prev = scroller.scrollTop;
    const maximum = Math.max(0, scroller.scrollHeight - scroller.clientHeight);
    let next = prev;
    if (opts.mode === 'top') next = 0;
    else if (opts.mode === 'bottom') next = maximum;
    else if (opts.mode === 'retreat') {
        next = Math.max(0, prev - Math.max(1, scroller.clientHeight * (opts.stride || 0.55)));
    } else if (opts.mode === 'advance') {
        next = Math.min(maximum, prev + Math.max(1, scroller.clientHeight * (opts.stride || 0.55)));
    }
    if (next !== prev) scroller.scrollTo({top: next, behavior: 'instant'});
    const domUsers = (() => {
        let n = 0;
        for (const ul of subscriberMemberLists()) {
            for (const el of ul.querySelectorAll('a.chatlist-chat[data-peer-id]')) {
                if (userPeer(el.getAttribute('data-peer-id') || '')) n++;
            }
        }
        return n;
    })();
    return {before: prev, after: scroller.scrollTop, max: maximum, domUsers};
}"""
)
LAST_MESSAGE_UNIX_JS = r"""() => {
    const vis = (el) => {
        const r = el.getBoundingClientRect(), s = getComputedStyle(el);
        return r.width > 4 && r.height > 4 && s.display !== 'none' && s.visibility !== 'hidden';
    };
    const root = document.querySelector('.bubbles-inner, .bubbles, .chat');
    if (!root) return null;
    const bubbles = [...root.querySelectorAll('.bubble[data-timestamp], .bubble')].filter(vis);
  const last = bubbles.length ? bubbles[bubbles.length - 1] : null;
    if (!last) return null;
    const raw = last.getAttribute('data-timestamp') || last.dataset?.timestamp;
    if (raw && /^\\d+$/.test(String(raw))) return Number(raw);
    const timeEl = last.querySelector('time[datetime]');
    if (timeEl) {
        const ms = Date.parse(timeEl.getAttribute('datetime') || '');
        if (Number.isFinite(ms)) return Math.floor(ms / 1000);
    }
    return null;
}"""

RESOLVE_SUBJECT_JS = r"""() => {
    const tryParse = (s) => { try { return JSON.parse(s); } catch { return null; } };
    const pick = (obj, depth = 0) => {
        if (!obj || depth > 10) return null;
        if (typeof obj === "number" && obj > 10000) return String(obj);
        if (typeof obj === "string" && /^\d{5,20}$/.test(obj)) return obj;
        if (Array.isArray(obj)) {
            for (const item of obj) {
                const got = pick(item, depth + 1);
                if (got) return got;
            }
            return null;
        }
        if (typeof obj === "object") {
            for (const key of ["id", "userId", "user_id", "selfId", "peerId", "peer_id"]) {
                const val = obj[key];
                if (val != null && /^\d{5,20}$/.test(String(val))) return String(val);
            }
            for (const val of Object.values(obj)) {
                const got = pick(val, depth + 1);
                if (got) return got;
            }
        }
        return null;
    };
    for (const store of [localStorage, sessionStorage]) {
        for (let i = 0; i < store.length; i++) {
            const value = store.getItem(store.key(i));
            if (!value) continue;
            const parsed = tryParse(value);
            const fromParsed = pick(parsed);
            if (fromParsed) return fromParsed;
            const fromRaw = pick(value);
            if (fromRaw) return fromRaw;
        }
    }
    const inputs = document.querySelectorAll('div.input-message-input[data-peer-id]');
    for (const node of inputs) {
        const pid = node.getAttribute('data-peer-id');
        if (pid && /^\d{5,20}$/.test(pid)) return pid;
    }
    return null;
}"""


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def norm(value):
    return (value or "").translate(dict.fromkeys(map(ord, "\u200b\u200c\u200d\u200e\u200f\ufeff"))).strip()


_PERSIAN_DIGITS = "۰۱۲۳۴۵۶۷۸۹"
_ASCII_DIGITS = "0123456789"
_DIGITS_TO_ASCII = str.maketrans(_PERSIAN_DIGITS, _ASCII_DIGITS)


def digits_to_ascii(value):
    return (value or "").translate(_DIGITS_TO_ASCII)


def parse_jalali_date_text(text: str) -> date:
    """Parse YYYY/MM/DD Jalali (Persian digits allowed) to Gregorian date."""
    raw = digits_to_ascii(norm(text)).replace("-", "/").strip()
    m = re.fullmatch(r"(\d{4})/(\d{1,2})/(\d{1,2})", raw)
    if not m:
        raise ValueError("تاریخ شمسی را به شکل ۱۴۰۳/۱۰/۰۱ (سال/ماه/روز) وارد کنید.")
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    try:
        import jdatetime as jdt
    except ImportError as exc:
        raise ValueError(
            "ماژول jdatetime برای تبدیل تاریخ شمسی نصب نیست. "
            "در محیط توسعه: pip install jdatetime"
        ) from exc
    try:
        return jdt.date(y, mo, d).togregorian()
    except ValueError as exc:
        raise ValueError("تاریخ شمسی نامعتبر است.") from exc


def format_jalali_date(d: date) -> str:
    try:
        import jdatetime as jdt
        j = jdt.date.fromgregorian(date=d)
        return f"{j.year:04d}/{j.month:02d}/{j.day:02d}"
    except Exception:
        return d.isoformat()


def try_parse_jalali_date_text(text: str) -> date | None:
    try:
        return parse_jalali_date_text(text)
    except ValueError:
        return None


_PERSIAN_MONTHS = {
    "فروردین": 1,
    "اردیبهشت": 2,
    "ارديبهشت": 2,
    "خرداد": 3,
    "تیر": 4,
    "تير": 4,
    "مرداد": 5,
    "شهریور": 6,
    "شهريور": 6,
    "مهر": 7,
    "آبان": 8,
    "ابان": 8,
    "آذر": 9,
    "اذر": 9,
    "دی": 10,
    "دي": 10,
    "بهمن": 11,
    "اسفند": 12,
}


def _is_time_only_label(compact: str) -> bool:
    """HH:MM در فهرست یعنی پیام امروز (روز جاری)، بدون سال/ماه/روز صریح."""
    return bool(re.match(r"\d{1,2}:\d{2}(?!\d)", compact))


def infer_last_msg_date_from_list_label(label: str, ref: date | None = None) -> date | None:
    """Parse Eitaa chat-list time label (Jalali/Gregorian, HH:MM, دیروز, …)."""
    raw = norm(label)
    if not raw:
        return None
    ref = ref or datetime.now().astimezone().date()
    compact = digits_to_ascii(raw).replace(".", "/").replace("-", "/").strip()
    # سال ۴ رقمی تعیین‌کنندهٔ تقویم است: ۱۳xx–۱۵xx شمسی، ۱۷xx به بعد میلادی.
    # برچسب فهرست گاهی تاریخ به‌همراه ساعت هم هست (مثل «۱۴۰۳/۰۸/۸ ۱۱:۲۰»).
    m = re.match(r"(\d{4})/(\d{1,2})/(\d{1,2})(?!\d)", compact)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1300 <= y <= 1500:
            try:
                import jdatetime as jdt
                return jdt.date(y, mo, d).togregorian()
            except Exception:
                pass
        elif y > 1700:
            try:
                return date(y, mo, d)
            except ValueError:
                pass
    jalali = try_parse_jalali_date_text(raw)
    if jalali is not None:
        return jalali
    if _is_time_only_label(compact):
        return ref
    if raw in ("دیروز", "ديروز"):
        return ref - timedelta(days=1)
    if raw in ("امروز",):
        return ref
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", compact)
    if m:
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1300 <= y <= 1500:
            try:
                import jdatetime as jdt
                for mo, day in ((a, b), (b, a)):
                    try:
                        return jdt.date(y, mo, day).togregorian()
                    except ValueError:
                        continue
            except ImportError:
                pass
        if y > 1700:
            for day, month in ((a, b), (b, a)):
                try:
                    return date(y, month, day)
                except ValueError:
                    continue
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})", compact)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        try:
            import jdatetime as jdt
            jy = jdt.date.fromgregorian(date=ref).year
            for day, month in ((a, b), (b, a)):
                if 1 <= month <= 12 and 1 <= day <= 31:
                    try:
                        return jdt.date(jy, month, day).togregorian()
                    except ValueError:
                        continue
        except Exception:
            pass
        for day, month in ((a, b), (b, a)):
            try:
                return date(ref.year, month, day)
            except ValueError:
                continue
    lowered = raw.replace("ی", "ي")
    for name, month_num in _PERSIAN_MONTHS.items():
        if name not in lowered and name.replace("ی", "ي") not in lowered:
            continue
        nums = [int(x) for x in re.findall(r"\d+", compact)]
        year_nums = [x for x in nums if 1300 <= x <= 1500 or x > 1700]
        day_nums = [x for x in nums if x not in year_nums]
        if not day_nums:
            continue
        day = day_nums[0]
        try:
            import jdatetime as jdt
            jy = year_nums[0] if year_nums else jdt.date.fromgregorian(date=ref).year
            return jdt.date(jy, month_num, day).togregorian()
        except Exception:
            continue
    # برچسب‌های نسبی («چند دقیقه پیش»، «دیروز ساعت …»، «۲ هفته پیش») روزهای اخیرند.
    if any(k in raw for k in ("پیش", "پيش", "دقیقه", "دقيقه", "ساعت", "هفته", "ماه پیش", "سال پیش")):
        return ref
    return None


def msg_day_for_date_range_filter(
    list_label: str,
    ref: date | None,
    start_date: date | None,
    end_date: date | None,
) -> date | None:
    """Map list time text to its real calendar day (year-less labels are from the current year)."""
    ref = ref or datetime.now().astimezone().date()
    return infer_last_msg_date_from_list_label(list_label, ref)


def msg_day_matches_date_filter(
    msg_day: date | None,
    list_label: str,
    *,
    start_date: date | None,
    end_date: date | None,
    ref: date | None = None,
) -> bool:
    ref = ref or datetime.now().astimezone().date()
    if start_date is None and end_date is None:
        return False
    if start_date is not None and end_date is not None and start_date > end_date:
        return False
    compact = digits_to_ascii(norm(list_label or ""))
    is_time_only = _is_time_only_label(compact)
    if msg_day is None and not is_time_only:
        return False
    if is_time_only:
        if start_date is not None and end_date is not None:
            if not (start_date <= ref <= end_date):
                return False
        elif start_date is not None and ref < start_date:
            return False
        elif end_date is not None and ref > end_date:
            return False
        msg_day = ref
    if msg_day is None:
        return False
    if start_date is not None and msg_day < start_date:
        return False
    if end_date is not None and msg_day > end_date:
        return False
    return True


def row_last_msg_in_date_range(
    row: dict,
    start_date: date | None,
    end_date: date | None,
    ref: date | None = None,
) -> bool:
    ref = ref or datetime.now().astimezone().date()
    list_label = row.get("rowTime") or ""
    msg_day = msg_day_for_date_range_filter(
        list_label, ref, start_date=start_date, end_date=end_date
    )
    return msg_day_matches_date_filter(
        msg_day, list_label, start_date=start_date, end_date=end_date, ref=ref
    )


def _fast_year_classify(
    label: str,
    start_date: date | None,
    end_date: date | None,
) -> str | None:
    """سال صریح ۴ رقمی بیرون از بازه را بی‌نیاز از بررسی ماه/روز رد می‌کند."""
    m = re.search(r"(?<!\d)(\d{4})(?!\d)", digits_to_ascii(norm(label or "")))
    if not m:
        return None
    y = int(m.group(1))
    if y > 1700:
        if end_date is not None and y > end_date.year:
            return "too_new"
        if start_date is not None and y < start_date.year:
            return "too_old"
        return None
    if not (1300 <= y <= 1500):
        return None
    try:
        import jdatetime as jdt
    except ImportError:
        return None
    if end_date is not None and y > jdt.date.fromgregorian(date=end_date).year:
        return "too_new"
    if start_date is not None and y < jdt.date.fromgregorian(date=start_date).year:
        return "too_old"
    return None


def classify_row_date_for_range(
    row: dict,
    start_date: date | None,
    end_date: date | None,
    ref: date | None = None,
) -> str:
    """in_range | too_new | too_old | unknown — list is newest-first, older when scrolling down."""
    ref = ref or datetime.now().astimezone().date()
    fast = _fast_year_classify(row.get("rowTime") or "", start_date, end_date)
    if fast is not None:
        return fast
    if row_last_msg_in_date_range(row, start_date, end_date, ref):
        return "in_range"
    list_label = row.get("rowTime") or ""
    compact = digits_to_ascii(norm(list_label))
    is_time_only = bool(re.fullmatch(r"\d{1,2}:\d{2}", compact))
    msg_day = infer_last_msg_date_from_list_label(list_label, ref)
    if is_time_only:
        # ساعت روی فهرست یعنی امروز.
        if end_date is not None and ref > end_date:
            return "too_new"
        if start_date is not None and ref < start_date:
            return "too_old"
        return "in_range"
    if msg_day is None:
        return "unknown"
    if end_date is not None and msg_day > end_date:
        return "too_new"
    if start_date is not None and msg_day < start_date:
        return "too_old"
    return "in_range"


def format_date_range_filter(start_date: date | None, end_date: date | None) -> str:
    if start_date is not None and end_date is not None:
        return f"از {format_jalali_date(start_date)} تا {format_jalali_date(end_date)}"
    if start_date is not None:
        return f"از {format_jalali_date(start_date)} به بعد (شامل همان روز)"
    if end_date is not None:
        return f"تا {format_jalali_date(end_date)} (شامل همان روز)"
    return "بدون بازه"


def atomic_json(path, obj):
    fd, temp = tempfile.mkstemp(prefix=path.stem + "_", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(obj, file, ensure_ascii=False, indent=2)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def fingerprint(message, image_hash):
    return hashlib.sha256(json.dumps([message, image_hash], ensure_ascii=False).encode()).hexdigest()


def check_image(data_url):
    if not data_url:
        return None, None, None
    if not isinstance(data_url, str) or len(data_url) > MAX_IMAGE * 2:
        raise ValueError("حجم تصویر بیش از حد مجاز است.")
    match = re.fullmatch(r"data:(image/(?:png|jpeg|webp));base64,([A-Za-z0-9+/=\r\n]+)", data_url)
    if not match:
        raise ValueError("فقط PNG، JPEG و WEBP پشتیبانی می‌شوند.")
    raw = base64.b64decode(match[2], validate=True)
    if not raw or len(raw) > MAX_IMAGE:
        raise ValueError("حجم تصویر حداکثر ۸ مگابایت است.")
    mime = match[1]
    valid = (mime == "image/png" and raw.startswith(b"\x89PNG\r\n\x1a\n")) or (mime == "image/jpeg" and raw.startswith(b"\xff\xd8\xff")) or (mime == "image/webp" and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP")
    if not valid:
        raise ValueError("ساختار تصویر با نوع اعلام‌شده سازگار نیست.")
    extension = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}[mime]
    return raw, extension, hashlib.sha256(raw).hexdigest()



def media_info(path_value, kind):
    if kind not in MEDIA_EXTENSIONS or not isinstance(path_value, (str, Path)):
        raise ValueError("نوع فایل پیوست نامعتبر است.")
    path = Path(path_value).resolve(strict=True)
    if not path.is_file() or path.suffix.lower() not in MEDIA_EXTENSIONS[kind]:
        raise ValueError("پسوند فایل با نوع رسانه انتخاب‌شده سازگار نیست.")
    limit = MAX_IMAGE if kind == "image" else MAX_MEDIA
    size = path.stat().st_size
    if not 0 < size <= limit:
        raise ValueError(f"حجم فایل باید بیشتر از صفر و حداکثر {limit // (1024*1024)} مگابایت باشد (محدودیت محلی برنامه).")
    digest = hashlib.sha256()
    count = 0
    with path.open("rb") as source:
        first = source.read(16)
        if kind == "image":
            suffix = path.suffix.lower()
            valid = ((suffix == ".png" and first.startswith(b"\x89PNG\r\n\x1a\n")) or
                     (suffix in (".jpg", ".jpeg") and first.startswith(b"\xff\xd8\xff")) or
                     (suffix == ".webp" and first[:4] == b"RIFF" and first[8:12] == b"WEBP"))
            if not valid:
                raise ValueError("ساختار تصویر با پسوند آن سازگار نیست.")
        source.seek(0)
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            count += len(chunk)
            if count > limit:
                raise ValueError("فایل در زمان خواندن از محدودیت حجم عبور کرد.")
            digest.update(chunk)
    if count != size:
        raise ValueError("فایل هنگام انتخاب تغییر کرد؛ دوباره انتخاب کنید.")
    return {"path":path, "size":size, "hash":digest.hexdigest(), "kind":kind, "suffix":path.suffix.lower(), "name":path.name}


def copy_media(info, target):
    # Copy to a campaign-specific immutable snapshot, checking bytes while copying.
    fd, temp = tempfile.mkstemp(prefix="media_copy_", suffix=".tmp", dir=target.parent)
    digest = hashlib.sha256(); count = 0
    try:
        with os.fdopen(fd,"wb") as out, info["path"].open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                count += len(chunk)
                if count > info["size"]:
                    raise ValueError("فایل اصلی تغییر کرده است؛ دوباره انتخاب کنید.")
                digest.update(chunk);out.write(chunk)
            out.flush();os.fsync(out.fileno())
        if count != info["size"] or digest.hexdigest() != info["hash"]:
            raise ValueError("فایل اصلی هنگام کپی تغییر کرده است؛ دوباره انتخاب کنید.")
        os.replace(temp,target)
    finally:
        if os.path.exists(temp):os.unlink(temp)


def attachment_path(state):
    return state.get("media_path") or state.get("image_path")


def attachment_kind(state):
    if state.get("media_type") in MEDIA_EXTENSIONS:return state["media_type"]
    return "image" if state.get("image_path") else None


def chooser_accepts(accept, kind, suffix):
    # Empty accept means a generic file chooser. File extension and MIME filters
    # must otherwise allow this format; never override the site's input filter.
    tokens = {x.strip().lower() for x in (accept or "").split(",") if x.strip()}
    if not tokens or "*/*" in tokens or suffix in tokens or kind+"/*" in tokens:
        return True
    guess = mimetypes.guess_type("file"+suffix)[0]
    compatible = {".mp3":{"audio/mpeg","audio/mp3"},".m4a":{"audio/mp4","audio/x-m4a"},".aac":{"audio/aac"},".wav":{"audio/wav","audio/x-wav","audio/vnd.wave"},".ogg":{"audio/ogg","application/ogg"},".opus":{"audio/opus","audio/ogg","application/ogg"},".flac":{"audio/flac","audio/x-flac"},".mp4":{"video/mp4"},".mov":{"video/quicktime"},".mkv":{"video/x-matroska"},".webm":{"video/webm"}}
    return bool(tokens.intersection(set(compatible.get(suffix,set()))|({guess} if guess else set())))


WARNING_JS = r"""
() => {
    const signals = /محدود|هرزنامه|اسپم|مسدود|خطای ارسال|ارسال ناموفق|امکان ارسال ندار|امکان ارسال پیام وجود ندار|تلاش مجدد|بعداً تلاش|تعداد درخواست|flood|rate.?limit|too many requests|spam|restricted|blocked|send failed|failed to send|try again later/i;
    for (const el of document.querySelectorAll('[role="alert"],[role="alertdialog"],[role="dialog"],[aria-live="assertive"],.toast,.popup,.notification,.snackbar')) {
        const r = el.getBoundingClientRect(), s = getComputedStyle(el);
        if (!r.width || !r.height || r.bottom <= 0 || r.top >= innerHeight || s.display === 'none' || s.visibility === 'hidden' || s.opacity === '0') continue;
        const text = (el.innerText || el.textContent || '').trim();
        if (text && signals.test(text)) return text.slice(0,250);
    }
    return null;
}
"""


def validate_consent(row):
    peer=row.get("id","")
    name=row.get("name","")
    source=row.get("consent_source","")
    date=row.get("consent_at","")
    if not isinstance(peer,str) or not re.fullmatch(r"[0-9]{1,24}",peer) or int(peer)==0:
        raise ValueError("شناسه مخاطب معتبر نیست.")
    if not isinstance(name,str) or not 1<=len(name)<=180 or any(ord(c)<32 for c in name):
        raise ValueError("نام مخاطب باید مشخص باشد.")
    if row.get("consent_status")!="granted" or not isinstance(source,str) or not 1<=len(source)<=300 or any(ord(c)<32 for c in source):
        raise ValueError("رضایت ثبت‌شده و مرجع آن لازم است.")
    if not isinstance(date,str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}",date):
        raise ValueError("تاریخ رضایت باید به شکل YYYY-MM-DD باشد.")
    try:day=datetime.strptime(date,"%Y-%m-%d").date()
    except ValueError:raise ValueError("تاریخ رضایت معتبر نیست.")
    if day>datetime.now().astimezone().date():
        raise ValueError("تاریخ رضایت در آینده است.")


def read_consent_csv(path, stop=None):
    """Read only a user-provided roster; do not collect browser contacts."""
    rows=[];seen=set();revoked=0
    with Path(path).open("r",encoding="utf-8-sig",newline="") as stream:
        reader=csv.DictReader(stream)
        if reader.fieldnames is None or any(k not in reader.fieldnames for k in CONSENT_FIELDS):
            raise ValueError("ستون‌های فایل CSV با الگوی رضایت سازگار نیست.")
        for ix,raw in enumerate(reader,2):
            if stop and stop.is_set():raise RuntimeError("دریافت فایل متوقف شد.")
            try:
                peer=(raw.get("peer_id") or "").strip()
                status=(raw.get("consent_status") or "").strip().lower()
                if not re.fullmatch(r"[0-9]{1,24}",peer) or int(peer)==0 or peer in seen:
                    raise ValueError("شناسه نامعتبر یا تکراری است.")
                seen.add(peer)
                if status=="revoked":
                    revoked+=1
                    continue
                row={"id":peer,"name":(raw.get("name") or "").strip(),"consent_status":status,
                     "consent_at":(raw.get("consent_at") or "").strip(),
                     "consent_source":(raw.get("consent_source") or "").strip()}
                validate_consent(row)
                row["rank"]=len(rows)+1
                rows.append(row)
            except ValueError as exc:
                raise ValueError(f"ردیف {ix}: {exc}")
    if not rows:raise ValueError("هیچ مخاطب دارای رضایت فعال در فایل نیست.")
    return rows,revoked


def normalize_phone(raw):
    digits = re.sub(r"\D", "", str(raw or ""))
    if not digits:
        raise ValueError("شماره تلفن خالی است.")
    if digits.startswith("00"):
        digits = digits[2:]
    # اکسل اغلب صفر ابتدای ۰۹… را حذف می‌کند؛ ۹۱۲… → ۰۹۱۲… — اگر قبلاً ۹۸ (کد ایران) باشد دست نزن.
    if not digits.startswith("98") and digits.startswith("9"):
        digits = "0" + digits
    if len(digits) == 10 and digits.startswith("9"):
        digits = "98" + digits
    elif len(digits) == 11 and digits.startswith("09"):
        digits = "98" + digits[1:]
    elif len(digits) == 12 and digits.startswith("989"):
        pass
    elif len(digits) == 13 and digits.startswith("989"):
        pass
    elif 10 <= len(digits) <= 15:
        pass
    else:
        raise ValueError("شماره با قالب ۰۹… یا ۹۸… سازگار نیست.")
    if not re.fullmatch(r"\d{10,15}", digits):
        raise ValueError("شماره فقط باید رقم باشد.")
    return digits


def phone_for_eitaa_form(normalized):
    if normalized.startswith("98") and len(normalized) >= 12:
        return "0" + normalized[2:]
    return normalized


def phone_for_eitaa_contact_suffix(phone_raw):
    """After fixed +98 in add-contact UI: 9xxxxxxxxx (no 0, no 98 prefix)."""
    stored = re.sub(r"\D", "", str(phone_raw or ""))
    if len(stored) >= 10 and re.fullmatch(r"\d{10,15}", stored):
        normalized = stored if stored.startswith("98") else normalize_phone(stored)
    else:
        normalized = normalize_phone(phone_raw)
    if normalized.startswith("98") and len(normalized) >= 12:
        tail = normalized[2:]
        if tail.startswith("0"):
            tail = tail[1:]
        if re.fullmatch(r"9\d{9}", tail):
            return tail
    if re.fullmatch(r"9\d{9}", normalized):
        return normalized
    raise ValueError("شماره برای فیلد +98 ایتا باید موبایل ۱۰ رقمی 9xxxxxxxxx باشد.")


def phone_for_eitaa_contact_intl(phone_raw) -> str:
    return "+98" + phone_for_eitaa_contact_suffix(phone_raw)


def _phone_list_index_column(fields: dict) -> str | None:
    for alias in ("index", "shakhis", "ref", "code", "شاخص", "ردیف"):
        col = fields.get(alias)
        if col:
            return col
    return None


def phone_list_shakhis_digits(normalized: str, raw_from_csv: str = "") -> str:
    """Per-row index number: from Excel column or full mobile 9xxxxxxxxx (not row 1,2,3)."""
    raw = (raw_from_csv or "").strip()
    if raw:
        digits = re.sub(r"\D", "", raw)
        return digits if digits else raw
    digits = re.sub(r"\D", "", str(normalized or ""))
    if digits.startswith("98") and len(digits) >= 12:
        tail = digits[2:]
    elif digits.startswith("0"):
        tail = digits[1:]
    else:
        tail = digits
    if re.fullmatch(r"9\d{9}", tail):
        return tail
    return tail if tail else digits


def phone_name_with_list_index(base: str, shakhis: str) -> str:
    """Append index digits to Eitaa first name for unique search."""
    base = (base or "").strip()
    idx = (shakhis or "").strip()
    if not idx:
        raise ValueError("عدد شاخص خالی است.")
    if not base:
        return f"کاربر{idx}"
    if re.search(r"[\s\-_]\d{3,15}$", base):
        return re.sub(r"([\s\-_])\d{3,15}$", rf"\1{idx}", base)
    return f"{base} {idx}"


def _excel_cell_text(value) -> str:
    if value is None or value is False:
        return ""
    if isinstance(value, bool):
        return ""
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if abs(value) >= 1e9 or value == int(value):
            return str(int(round(value)))
        text = f"{value:.15g}"
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        return text
    text = str(value).strip()
    if re.fullmatch(r"\d+\.0+", text):
        return text.split(".", 1)[0]
    return text


def _parse_phone_table_rows(fieldnames, row_dicts, stop=None, *, first_row_number=2, skipped=None):
    fields = {(f or "").strip().lower(): f for f in (fieldnames or []) if f}
    if "phone" not in fields:
        raise ValueError("ستون phone در فایل لازم است.")
    rows = []
    seen = set()
    first_key = fields.get("first_name") or fields.get("firstname")
    last_key = fields.get("last_name") or fields.get("lastname")
    index_col = _phone_list_index_column(fields)
    phone_key = fields["phone"]
    for ix, raw in enumerate(row_dicts, first_row_number):
        if stop and stop.is_set():
            raise RuntimeError("دریافت فایل متوقف شد.")
        try:
            phone_raw = (raw.get(phone_key) or "").strip()
            if not phone_raw:
                raise ValueError("شماره خالی است.")
            normalized = normalize_phone(phone_raw)
            if normalized in seen:
                raise ValueError("شماره تکراری است.")
            seen.add(normalized)
            first = (raw.get(first_key) or "").strip() if first_key else ""
            last = (raw.get(last_key) or "").strip() if last_key else ""
            raw_index = (raw.get(index_col) or "").strip() if index_col else ""
            rank = len(rows) + 1
            shakhis = phone_list_shakhis_digits(normalized, raw_index)
            first = phone_name_with_list_index(first, shakhis)
            display = first if not last else f"{first} {last}".strip()
            rows.append(
                {
                    "id": normalized,
                    "phone": normalized,
                    "first_name": first,
                    "last_name": last,
                    "name": display,
                    "rank": rank,
                    "shakhis": shakhis,
                }
            )
        except ValueError as exc:
            # ردیف نادرست یا تکراری را رد می‌کنیم و بقیهٔ فایل را ادامه می‌دهیم.
            if skipped is not None:
                skipped.append(
                    {
                        "row": ix,
                        "phone": (raw.get(phone_key) or "").strip(),
                        "reason": str(exc),
                    }
                )
            continue
    if not rows:
        suffix = f" ({len(skipped)} ردیف رد شد)" if skipped else ""
        raise ValueError("هیچ شمارهٔ معتبری در فایل نیست." + suffix)
    return rows


def read_phone_csv(path, stop=None, *, skipped=None):
    with Path(path).open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        return _parse_phone_table_rows(
            reader.fieldnames, reader, stop, first_row_number=2, skipped=skipped
        )


def read_phone_xlsx(path, stop=None, *, skipped=None):
    try:
        import openpyxl
    except ImportError as exc:
        raise ValueError(
            "خواندن فایل اکسل (.xlsx) در این نسخه فعال نیست. CSV UTF-8 بارگذاری کنید یا EXE را دوباره بسازید."
        ) from exc
    wb = openpyxl.load_workbook(Path(path), read_only=True, data_only=True)
    try:
        ws = wb.active
        iterator = ws.iter_rows(values_only=True)
        header_row = next(iterator, None)
        if not header_row:
            raise ValueError("برگه اکسل خالی است.")
        headers = [str(h or "").strip() for h in header_row]
        if not any(headers):
            raise ValueError("سطر عنوان (ستون‌ها) در اکسل پیدا نشد.")
        dict_rows = []
        for values in iterator:
            if stop and stop.is_set():
                raise RuntimeError("دریافت فایل متوقف شد.")
            raw = {}
            phone_val = ""
            for ci, key in enumerate(headers):
                if not key:
                    continue
                val = values[ci] if values and ci < len(values) else None
                text = _excel_cell_text(val)
                raw[key] = text
                if key.strip().lower() == "phone":
                    phone_val = text
            if not phone_val.strip():
                continue
            dict_rows.append(raw)
        return _parse_phone_table_rows(headers, dict_rows, stop, first_row_number=2, skipped=skipped)
    finally:
        wb.close()


def read_phone_list(path, stop=None, *, skipped=None):
    suffix = Path(path).suffix.lower()
    if suffix == ".csv":
        return read_phone_csv(path, stop, skipped=skipped)
    if suffix in (".xlsx", ".xlsm"):
        return read_phone_xlsx(path, stop, skipped=skipped)
    raise ValueError("فرمت فایل پشتیبانی نمی‌شود؛ CSV یا XLSX (.xlsx) انتخاب کنید.")


class DuplicateRecipientsError(ValueError):
    def __init__(self, submitted, uncertain):
        self.submitted=tuple(submitted)
        self.uncertain=tuple(uncertain)
        super().__init__("بعضی گیرندگان سابقه ارسال ثبت‌شده یا نامشخص دارند؛ پیش از ادامه بررسی کنید.")


def _chrome_executable() -> str | None:
    candidates = (
        os.environ.get("CHROME_EXE"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        str(Path.home() / "AppData" / "Local" / "Google" / "Chrome" / "Application" / "chrome.exe"),
    )
    for c in candidates:
        if c and Path(c).is_file():
            return c
    return shutil.which("chrome") or shutil.which("google-chrome")


def _cdp_alive(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{int(port)}/json/version", timeout=1.2) as resp:
            return resp.status == 200
    except Exception:
        return False


class Application:
    def __init__(
        self,
        data_dir=APP,
        profile=PROFILE,
        send_key="Enter",
        *,
        account_id="default",
        license_id=None,
        bound_eitaa_subject=None,
        license_client=None,
        on_license_bound=None,
        license_token_provider=None,
        on_login_finished=None,
    ):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.profile = Path(profile)
        if send_key not in ("Enter", "Control+Enter"):
            raise ValueError("کلید ارسال نامعتبر است.")
        self.send_key = send_key
        self.account_id = account_id
        self.license_id = license_id
        self.bound_eitaa_subject = bound_eitaa_subject
        self.license_client = license_client
        self.on_license_bound = on_license_bound
        self.license_token_provider = license_token_provider
        self.on_login_finished = on_login_finished
        self.current = self.data_dir / "current.json"
        self.mutex = threading.RLock()
        self.stop_event = threading.Event()
        self.browser_release = threading.Event()
        self.browser_hold = False
        self._browser_lock = threading.Lock()
        self._browser_queue = queue.Queue()
        self._browser_ready = threading.Event()
        self._browser_thread = None
        self._browser_page = None
        self._browser_proc_pid = None
        self._last_browser_reused = False
        self.manual_event = threading.Event()
        self.manual_decision = None
        self.manual_prompt = None
        self.busy = False
        self.phase = "آماده"
        self.logs = []
        self.preview = []
        self.preview_token = None
        self.preview_source = "personal"
        self.phone_list_skipped = []
        self.state = None
        self.login_ready = False
        self._phone_new_chat_ready = False
        self._channel_subscribers_channel = None
        self.load()

    def log(self, message):
        with self.mutex:
            self.logs.append(f"{datetime.now().strftime('%H:%M:%S')}  {str(message)[:600]}")
            self.logs = self.logs[-70:]

    def load(self):
        if not self.current.exists():
            return
        try:
            raw = read_json(self.current)
            cid = raw.get("id", "")
            if not re.fullmatch(r"[A-Za-z0-9_-]+", cid):
                raise RuntimeError("Invalid campaign record")
            self.state = read_json(self.data_dir / f"campaign_{cid}.json")
            people = self.state.get("recipients", [])
            ids = [r.get("id") for r in people]
            imported=self.state.get("source")=="consent_csv"
            phone_list=self.state.get("source")=="phone_list"
            channel_subscribers=self.state.get("source")=="channel_subscribers"
            walking=self.state.get("source") in ("walk_personal", "walk_date_range")
            if ((not people and not walking and not channel_subscribers)
                    or len(set(ids)) != len(ids)
                    or any(r.get("status") not in {"pending", "sending", "submitted", "unknown", "cancelled"} for r in people)):
                raise RuntimeError("Invalid campaign record. No messages will be sent.")
            if phone_list:
                if any(not isinstance(i, str) or not re.fullmatch(r"\d{10,15}", i) for i in ids):
                    raise RuntimeError("Invalid campaign record. No messages will be sent.")
            elif channel_subscribers:
                if ids and any(not isinstance(i, str) or not re.fullmatch(r"\d+", i) for i in ids):
                    raise RuntimeError("Invalid campaign record. No messages will be sent.")
            else:
                if any(not isinstance(i, str) or not re.fullmatch(r"\d+", i) for i in ids):
                    raise RuntimeError("Invalid campaign record. No messages will be sent.")
            if imported:
                for person in people:validate_consent(person)
        except Exception as exc:
            self.state = None
            self.log("گزارش ارسال قبلی خوانده نشد؛ برنامه بدون آن باز شد. " + str(exc)[:180])
            return
        changed = False
        for person in people:
            if person["status"] == "sending":
                person["status"] = "pending"
                person["error"] = "اجرای قبلی هنگام ارسال متوقف شده است؛ ارسال نشده در نظر گرفته می‌شود."
                self.state["paused"] = True
                self.state["pause_reason"] = "ارسال قطع شد"
                changed = True
        if changed:
            self.save()

    def save(self):
        with self.mutex:
            self.state["updated_at"] = now()
            atomic_json(self.data_dir / f"campaign_{self.state['id']}.json", self.state)
            atomic_json(self.current, {"id": self.state["id"]})

    def blocklist_path(self):
        return self.data_dir / "blocklist.json"

    def read_blocklist(self):
        path = self.blocklist_path()
        if not path.exists():
            return {"opt_out_token": "", "opt_out_append_footer": True, "blocked": {}}
        raw = read_json(path)
        blocked = raw.get("blocked") or {}
        if isinstance(blocked, list):
            blocked = {str(r.get("id")): r for r in blocked if r.get("id")}
        elif isinstance(blocked, dict):
            blocked = {str(k): v for k, v in blocked.items()}
        else:
            blocked = {}
        token = digits_to_ascii(str(raw.get("opt_out_token") or "").strip())
        if token and not re.fullmatch(r"\d{2,4}", token):
            token = ""
        append_footer = raw.get("opt_out_append_footer")
        if append_footer is None:
            append_footer = True
        else:
            append_footer = bool(append_footer)
        return {"opt_out_token": token, "opt_out_append_footer": append_footer, "blocked": blocked}

    def write_blocklist(self, doc):
        atomic_json(self.blocklist_path(), doc)

    def blocked_ids(self):
        return set(self.read_blocklist()["blocked"].keys())

    def blocked_rows(self):
        doc = self.read_blocklist()
        rows = []
        for pid, row in doc["blocked"].items():
            rows.append(
                {
                    "id": pid,
                    "name": (row or {}).get("name") or pid,
                    "reason": (row or {}).get("reason") or "manual",
                    "blocked_at": (row or {}).get("blocked_at"),
                    "note": (row or {}).get("note"),
                }
            )
        rows.sort(key=lambda r: r.get("blocked_at") or "", reverse=True)
        return rows

    def opt_out_token(self):
        return self.read_blocklist().get("opt_out_token") or ""

    def effective_opt_out_token(self):
        token = digits_to_ascii((self.opt_out_token() or "").strip())
        if token and re.fullmatch(r"\d{2,4}", token):
            return token
        return DEFAULT_OPT_OUT_TOKEN

    def opt_out_append_footer(self) -> bool:
        return bool(self.read_blocklist().get("opt_out_append_footer", True))

    def set_opt_out_append_footer(self, enabled: bool) -> None:
        with self.mutex:
            doc = self.read_blocklist()
            doc["opt_out_append_footer"] = bool(enabled)
            self.write_blocklist(doc)
        self.log("متن لغو در پیام " + ("فعال شد." if enabled else "غیرفعال شد."))

    def set_opt_out_token(self, token):
        token = digits_to_ascii((token or "").strip())
        if token and not re.fullmatch(r"\d{2,4}", token):
            raise ValueError("کد لغو باید ۲ تا ۴ رقم باشد (خالی = پیش‌فرض «۱۲»).")
        with self.mutex:
            doc = self.read_blocklist()
            doc["opt_out_token"] = token
            self.write_blocklist(doc)
        shown = token or DEFAULT_OPT_OUT_TOKEN
        self.log("کد لغو «" + shown + ("» (پیش‌فرض)" if not token else "»") + " تنظیم شد.")

    def message_for_send(self, text: str) -> str:
        return compose_message_with_opt_out(
            text,
            self.effective_opt_out_token(),
            self.opt_out_append_footer(),
        )

    def is_peer_blocked(self, peer_id):
        return str(peer_id) in self.read_blocklist()["blocked"]

    def block_peer(self, peer_id, name=None, reason="manual", note=None):
        peer_id = str(peer_id)
        with self.mutex:
            doc = self.read_blocklist()
            doc["blocked"][peer_id] = {
                "name": name or peer_id,
                "reason": reason,
                "note": (note or "")[:120] or None,
                "blocked_at": now(),
            }
            self.write_blocklist(doc)
        self.log(f"مسدود شد: {name or peer_id} (شناسه {peer_id}).")

    def unblock_peer(self, peer_id):
        peer_id = str(peer_id)
        with self.mutex:
            doc = self.read_blocklist()
            row = doc["blocked"].pop(peer_id, None)
            self.write_blocklist(doc)
        if row:
            self.log(f"از مسدودی خارج شد: {row.get('name') or peer_id}")

    def block_peers_manual(self, peers):
        if not peers:
            return 0
        count = 0
        for row in peers:
            pid = str(row.get("id") or "")
            if not pid or not re.fullmatch(r"\d+", pid):
                continue
            self.block_peer(pid, row.get("name"), reason="manual")
            count += 1
        return count

    def message_is_opt_out_token(self, text, token):
        token_a = digits_to_ascii((token or "").strip())
        if not token_a or not re.fullmatch(r"\d{1,4}", token_a):
            return False
        compact = re.sub(r"\s+", "", norm(text or ""))
        if not compact:
            return False
        if re.search(r"[A-Za-z\u0600-\u06FF]", compact):
            return False
        return digits_to_ascii(compact) == token_a

    def last_message_unix(self, page):
        try:
            ts = page.evaluate(LAST_MESSAGE_UNIX_JS)
            if ts is None:
                return None
            ts = int(ts)
            if ts > 10_000_000_000:
                ts //= 1000
            return ts if ts > 0 else None
        except Exception:
            return None

    def last_message_local_date(self, page) -> date | None:
        ts = self.last_message_unix(page)
        if ts is not None:
            return datetime.fromtimestamp(ts).astimezone().date()
        try:
            label = page.evaluate(
                """() => {
                    const vis = (el) => {
                        const r = el.getBoundingClientRect(), s = getComputedStyle(el);
                        return r.width > 4 && r.height > 4 && s.display !== 'none';
                    };
                    const root = document.querySelector('.bubbles-inner, .bubbles, .chat');
                    if (!root) return '';
                    const bubbles = [...root.querySelectorAll('.bubble')].filter(vis);
                    for (let i = bubbles.length - 1; i >= 0; i--) {
                        const b = bubbles[i];
                        const t = b.querySelector('.time, .message-time, .time-inner, time');
                        if (t) {
                            const txt = (t.innerText || t.getAttribute('datetime') || '').trim();
                            if (txt) return txt;
                        }
                    }
                    return '';
                }"""
            )
            if label:
                return infer_last_msg_date_from_list_label(label)
        except Exception:
            pass
        return None

    def _return_to_chat_list(self, page, network):
        self.dismiss_eitaa_search(page)
        try:
            tab = page.locator(TAB + ":visible")
            if tab.count() >= 1 and tab.first.get_attribute("aria-selected") != "true":
                tab.first.click(timeout=6000)
        except Exception:
            pass
        page.wait_for_timeout(280)
        self.check(page, network)

    def _resolve_personal_chats(self, page):
        """Personal chat list ul only — never a generic #column-left list (breaks scroll/send)."""
        for sel in CHAT_LIST_FALLBACKS:
            loc = page.locator(sel)
            if loc.count() >= 1:
                return loc.first
        return page.locator(CHAT_LIST).first

    def personal_list_rows(self, page) -> list:
        try:
            return page.evaluate(PERSONAL_LIST_ROWS_PAGE_JS) or []
        except Exception:
            return []

    def _personal_list_batch(self, page, chats) -> list:
        """Visible rows on the personal chat list element (same ul as scroll)."""
        try:
            return chats.evaluate(LIST_ROWS_JS) or []
        except Exception:
            return []

    def _personal_chat_scroll(self, page, chats, *, mode="advance", stride=0.55, target=None):
        arg: dict = {"mode": mode, "stride": stride}
        if target is not None:
            arg["target"] = target
        try:
            return chats.evaluate(CHAT_LIST_SCROLL_JS, arg=arg)
        except Exception:
            return None

    def _log_personal_list_diag(self, page):
        try:
            diag = page.evaluate(
                r"""() => [...document.querySelectorAll('#column-left ul.chatlist')].map((u) => ({
                    aria: u.getAttribute('aria-label'),
                    total: u.querySelectorAll('a.chatlist-chat').length,
                    users: [...u.querySelectorAll('a.chatlist-chat[data-peer-id]')].filter(
                        (e) => /^[1-9]\d*$/.test(e.getAttribute('data-peer-id') || '')
                    ).length,
                }))"""
            )
            self.log("اشکال‌یابی فهرست چپ: " + json.dumps(diag, ensure_ascii=False))
        except Exception as exc:
            self.log("اشکال‌یابی فهرست: " + str(exc)[:120])

    def _collect_all_personal_chats(self, page, network):
        """Scroll personal tab and return {peer_id: {id,name,rowTime,...}}."""
        chats = self.ensure_personal_tab(page, network)
        self._personal_chat_list_scroll_top(page, chats, hard=True)
        collected = {}
        idle_since = None
        restarted = False
        for step in range(2500):
            self.check(page, network)
            chats = self.ensure_personal_tab(page, network, wait_list=False)
            batch = chats.evaluate(LIST_ROWS_JS) or []
            if step == 0 and not batch:
                self._log_personal_list_diag(page)
            before = len(collected)
            for row in batch:
                if row.get("eligible") and row.get("id"):
                    collected.setdefault(row["id"], row)
            offset = chats.evaluate(CHAT_LIST_SCROLL_JS, arg={"mode": "advance", "stride": 0.55})
            moved = offset is not None and offset["after"] > offset["before"] + 0.5
            if moved or len(collected) > before:
                idle_since = None
                page.wait_for_timeout(260)
                continue
            if idle_since is None:
                idle_since = time.monotonic()
            if time.monotonic() - idle_since < 8:
                page.wait_for_timeout(450)
                continue
            if not restarted:
                restarted = True
                idle_since = None
                chats.evaluate(CHAT_LIST_SCROLL_JS, arg={"mode": "top"})
                page.wait_for_timeout(350)
                continue
            break
        if not collected:
            self._log_personal_list_diag(page)
        return collected, chats

    def _personal_chat_list_scroll_top(self, page, chats, *, hard: bool = False):
        """Reset virtual chat list to newest-first."""
        repeats = 3 if hard else 1
        for _ in range(repeats):
            chats.evaluate(CHAT_LIST_SCROLL_JS, arg={"mode": "top"})
            page.wait_for_timeout(400)

    def _restore_personal_scroll(self, page, chats, scroll_top: float):
        """Put the personal list back where the date-range walk left it."""
        target = max(0.0, float(scroll_top))
        last = None
        for _ in range(10):
            last = self._personal_chat_scroll(page, chats, mode="seek", target=target)
            if not last:
                page.wait_for_timeout(120)
                continue
            after = float(last.get("after") or 0)
            maximum = float(last.get("max") or 0)
            goal = min(target, maximum)
            if maximum + 1 >= target and abs(after - goal) <= 4:
                return last
            page.wait_for_timeout(120)
        return last

    def _rejoin_personal_list(self, page, network, scroll_top):
        """Stay on the personal tab and keep the list at the current date-range offset."""
        try:
            on_personal = bool(page.evaluate(PERSONAL_TAB_SELECTED_JS))
        except Exception:
            on_personal = False
        if not on_personal:
            self.log("بعد از ارسال به تب شخصی برگشتیم؛ از همان جا پیوی بعدی ارسال می‌شود.")
            chats = self.ensure_personal_tab(page, network, wait_list=False)
            page.wait_for_timeout(180)
        else:
            chats = self._resolve_personal_chats(page)
        if scroll_top is not None and float(scroll_top) > 1:
            self._restore_personal_scroll(page, chats, float(scroll_top))
        return chats

    def _date_range_msg_day_in_chat(self, page, network, chats, person: dict) -> date | None:
        try:
            chat = self.resolve_chat_row(page, network, chats, person, search_name=None)
            chat.first.click(timeout=8000)
        except RuntimeError as exc:
            if DELETED_PEER_RE.search(str(exc)) or "حذف" in str(exc) or "قابل ارسال" in str(exc):
                return None
            try:
                self.locate_via_search(page, person["id"], person["name"], network)
            except Exception:
                return None
        except Exception:
            try:
                self.locate_via_search(page, person["id"], person["name"], network)
            except Exception:
                return None
        page.wait_for_timeout(320)
        if self._peer_send_block_reason(page, person["id"]):
            self._return_to_chat_list(page, network)
            return None
        msg_day = self.last_message_local_date(page)
        self._return_to_chat_list(page, network)
        return msg_day

    def _match_personal_chats_for_date_range(
        self,
        page,
        network,
        collected: dict,
        start_date: date | None,
        end_date: date | None,
    ) -> tuple[list[dict], int]:
        """Chats whose last message is in the filter (opens chat when list has no date)."""
        matched: list[dict] = []
        verify_queue: list[tuple[str, dict]] = []
        today_ref = datetime.now().astimezone().date()
        for pid, row in collected.items():
            list_label = row.get("rowTime") or ""
            msg_day = msg_day_for_date_range_filter(
                list_label, today_ref, start_date, end_date
            )
            if msg_day is None:
                verify_queue.append((pid, row))
                continue
            if msg_day_matches_date_filter(
                msg_day, list_label, start_date=start_date, end_date=end_date, ref=today_ref
            ):
                matched.append(
                    {
                        "id": pid,
                        "name": row.get("name") or pid,
                        "rank": len(matched) + 1,
                        "last_msg_date": msg_day.isoformat(),
                        "last_msg_jalali": format_jalali_date(msg_day),
                        "list_time": list_label,
                    }
                )
        self.log(
            f"از روی تاریخ لیست پیوی: {len(matched)} گفتگو در بازه "
            f"({len(collected) - len(verify_queue)} تاریخ از لیست خوانده شد)."
        )
        skipped_no_ts = 0
        if verify_queue:
            self.log(f"{len(verify_queue)} گفتگو تاریخ لیست نداشت؛ بررسی داخل چت…")
            for checked, (pid, row) in enumerate(verify_queue, start=1):
                self.check(page, network)
                person = {"id": pid, "name": row.get("name") or pid}
                chats = self.ensure_personal_tab(page, network, wait_list=False)
                msg_day = self._date_range_msg_day_in_chat(page, network, chats, person)
                if msg_day is None:
                    skipped_no_ts += 1
                    continue
                if msg_day_matches_date_filter(
                    msg_day,
                    row.get("rowTime") or "",
                    start_date=start_date,
                    end_date=end_date,
                    ref=today_ref,
                ):
                    matched.append(
                        {
                            "id": pid,
                            "name": person["name"],
                            "rank": len(matched) + 1,
                            "last_msg_date": msg_day.isoformat(),
                            "last_msg_jalali": format_jalali_date(msg_day),
                            "list_time": row.get("rowTime") or "",
                        }
                    )
                if checked % 20 == 0:
                    self.log(
                        f"بررسی داخل چت: {checked}/{len(verify_queue)} · "
                        f"{len(matched)} در بازه"
                    )
        return matched, skipped_no_ts

    def discover_date_range(self, start_date: date | None, end_date: date | None):
        if start_date is not None and not isinstance(start_date, date):
            raise ValueError("تاریخ شروع نامعتبر است.")
        if end_date is not None and not isinstance(end_date, date):
            raise ValueError("تاریخ پایان نامعتبر است.")
        if start_date is None and end_date is None:
            raise ValueError("حداقل یکی از «از تاریخ» یا «تا تاریخ» را مشخص کنید.")
        if start_date is not None and end_date is not None and start_date > end_date:
            raise ValueError("تاریخ شروع نباید بعد از تاریخ پایان باشد.")
        with self.mutex:
            self.preview = []
            self.preview_token = None
            self.preview_source = "personal_date_range"

        range_label = format_date_range_filter(start_date, end_date)

        def action(page, network):
            self.personal(page, network)
            if start_date is not None or end_date is not None:
                parts = []
                if start_date is not None:
                    parts.append(f"از={format_jalali_date(start_date)} ({start_date.isoformat()})")
                if end_date is not None:
                    parts.append(f"تا={format_jalali_date(end_date)} ({end_date.isoformat()})")
                self.log("بازهٔ انتخاب‌شده: " + " · ".join(parts))
            matched: list[dict] = []

            def on_in_range(row, chats):
                matched.append(
                    {
                        "id": row["id"],
                        "name": row.get("name") or row["id"],
                        "rank": len(matched) + 1,
                        "list_time": row.get("rowTime") or "",
                    }
                )

            found = self._for_each_date_range_personal(
                page,
                network,
                start_d=start_date,
                end_d=end_date,
                skip=set(),
                range_label=range_label,
                on_in_range=on_in_range,
                mutates_list=False,
            )
            if not matched:
                raise RuntimeError(
                    f"هیچ گفتگویی با آخرین پیام در بازه {range_label} روی فهرست پیدا نشد."
                )
            with self.mutex:
                self.preview = matched
                self.preview_token = secrets.token_hex(16)
                self.login_ready = True
            self.log(f"بازه تاریخ: {found} گیرنده (آخرین پیام: {range_label}).")

        self.browser(action)

    def last_visible_chat_message(self, page):
        try:
            return page.evaluate("""() => {
                const vis = (el) => {
                    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
                    return r.width > 4 && r.height > 4 && s.display !== 'none' && s.visibility !== 'hidden';
                };
                const center = document.querySelector('.bubbles-inner, .bubbles, .chat');
                if (!center) return '';
                const bubbles = [...center.querySelectorAll('.bubble')].filter(vis);
                const last = bubbles[bubbles.length - 1];
                if (!last) return '';
                const pick = last.querySelector('.message, .text-content, .translatable-message, .bubble-content');
                return ((pick || last).innerText || '').replace(/\\u200c/g, ' ').trim();
            }""") or ""
        except Exception:
            return ""

    def chat_peer_id(self, person):
        if (self.state or {}).get("source") == "phone_list":
            peer = person.get("peer_id")
            if not peer:
                raise RuntimeError("شناسه گفتگوی ایتا هنوز ثبت نشده است.")
            return str(peer)
        return str(person["id"])

    def enforce_send_policy(self, page, network, person):
        self.check(page, network)
        pid = self.chat_peer_id(person)
        if self.is_peer_blocked(pid) or (
            (self.state or {}).get("source") == "phone_list" and self.is_peer_blocked(str(person["id"]))
        ):
            raise RuntimeError(f"مخاطب در لیست مسدودی برنامه است: {person.get('name') or pid}")
        token = self.effective_opt_out_token()
        last = self.last_visible_chat_message(page)
        if self.message_is_opt_out_token(last, token):
            self.block_peer(pid, person.get("name"), reason="opt_out", note=last[:80])
            raise RuntimeError(
                f"آخرین پیام گفتگو «{last}» با شاخص انصراف ({token}) یکی است؛ به لیست مسدودی اضافه شد."
            )

    def view(self, preview_page=None, status_page=None, page_size=PAGE_SIZE):
        with self.mutex:
            preview=self.preview
            preview_total=len(preview)
            preview_pages=max(1,(preview_total+page_size-1)//page_size)
            pp=max(0,min(preview_page or 0,preview_pages-1))
            if preview_page is not None:preview=preview[pp*page_size:(pp+1)*page_size]
            state=None
            if self.state:
                people=self.state.get("recipients",[])
                summary={k:0 for k in ("submitted","pending","sending","unknown","cancelled")}
                first_unknown=None
                for i,row in enumerate(people):
                    summary[row["status"]]+=1
                    if row["status"]=="unknown" and first_unknown is None:first_unknown=i//page_size
                total=len(people)
                pages=max(1,(total+page_size-1)//page_size)
                sp=max(0,min(status_page or 0,pages-1))
                state={k:v for k,v in self.state.items() if k not in ("media_path","image_path","recipients")}
                state.update(summary=dict(summary,total=total),page=sp,pages=pages,unknown_page=first_unknown)
                state["recipients"]=[dict(r) for r in (people if status_page is None else people[sp*page_size:(sp+1)*page_size])]
            bl = self.read_blocklist()
            blocked_ids = set(bl["blocked"].keys())
            preview_out = []
            for r in preview:
                row = dict(r)
                row["blocked"] = row.get("id") in blocked_ids
                preview_out.append(row)
            return {"busy":self.busy,"phase":self.phase,"preview":preview_out,
                    "preview_token":self.preview_token,"preview_source":self.preview_source,
                    "preview_total":preview_total,"preview_page":pp,"preview_pages":preview_pages,
                    "state":state,"logs":list(self.logs),"manual":dict(self.manual_prompt) if self.manual_prompt else None,
                    "login_ready":self.login_ready,
                    "blocked_ids": list(blocked_ids), "blocked": self.blocked_rows(),
                    "opt_out_token": bl.get("opt_out_token") or "",
                    "opt_out_token_effective": self.effective_opt_out_token(),
                    "opt_out_append_footer": bl.get("opt_out_append_footer", True)}

    def import_consent(self,path):
        with self.mutex:
            self.preview=[];self.preview_token=None;self.preview_source="consent_csv"
        rows,revoked=read_consent_csv(path,self.stop_event)
        with self.mutex:
            self.preview=rows
            self.preview_token=secrets.token_hex(16)
        self.log(f"فایل رضایت: {len(rows)} مخاطب فعال؛ {revoked} مخاطب لغو رضایت کنار گذاشته شد.")
        self.log("فهرست رضایت‌داده بارگذاری شد؛ ارسال به‌صورت خودکار انجام می‌شود.")

    def import_phone_list(self, path):
        with self.mutex:
            self.preview = []
            self.preview_token = None
            self.preview_source = "phone_list"
            self.phone_list_skipped = []
        skipped = []
        rows = read_phone_list(path, self.stop_event, skipped=skipped)
        with self.mutex:
            self.preview = rows
            self.preview_token = secrets.token_hex(16)
            self.phone_list_skipped = skipped
        self.log(f"لیست شماره: {len(rows)} مخاطب بارگذاری شد.")
        if skipped:
            sample = " · ".join(
                f"ردیف {s['row']}: {s['reason']}" for s in skipped[:8]
            )
            self.log(
                f"{len(skipped)} ردیف تکراری/نادرست رد شد و بقیه ادامه یافت ({sample})."
            )
        self.log("پس از انتخاب گیرندگان و تأیید هشدار، ارسال خودکار انجام می‌شود.")

    def discover_admin_channels(self):
        with self.mutex:
            self.preview = []
            self.preview_token = None
            self.preview_source = "admin_channels"

        def action(page, network):
            self.ensure_admin_tab(page, network)
            chats = self._admin_chat_list(page)
            chats.wait_for(state="visible", timeout=60000)
            chats.locator('a.chatlist-chat[data-peer-id^="-"]').first.wait_for(
                state="attached", timeout=15000
            )
            diag = self._admin_list_js(page, "diag")
            expected = int(diag.get("anchorsNegative") or 0)
            self.log(
                "تب مدیر · "
                + str(diag.get("listAria") or diag.get("panelId"))
                + f" · کانال‌ها: {expected}"
                + (f" · تبلیغات بالای لیست: {'بله' if diag.get('promoPresent') else 'خیر'}" if diag else "")
                + f" · نمونه: {diag.get('sample') or []}"
            )
            chats.evaluate(CHAT_LIST_SCROLL_JS, arg={"mode": "top"})
            observed = {}

            def absorb_rows(batch):
                added = 0
                for row in batch or []:
                    if row.get("eligible") and row["id"] not in observed:
                        observed[row["id"]] = row
                        added += 1
                return added

            def read_batch():
                batch = chats.evaluate(ADMIN_LIST_ROWS_JS) or []
                if not batch:
                    batch = self._collect_admin_channels_playwright(page)
                return batch

            absorb_rows(read_batch())
            if expected > 0 and len(observed) >= expected:
                self.log(f"همه {len(observed)} کانال از یک‌بار خواندن فهرست آماده شد.")
            else:
                stuck_since = None
                no_new_streak = 0
                load_grace = 8.0
                stuck_grace = 2.0
                empty_since = None
                started = time.monotonic()
                time_limit = 90.0
                max_steps = 120
                for step in range(max_steps):
                    self.check(page, network)
                    if time.monotonic() - started > time_limit:
                        break
                    batch = read_batch()
                    if not batch:
                        if empty_since is None:
                            empty_since = time.monotonic()
                            self.log("فهرست کانال‌ها در حال بارگذاری است…")
                        if time.monotonic() - empty_since >= load_grace:
                            if observed:
                                break
                            diag = self._admin_list_js(page, "diag")
                            raise RuntimeError(
                                "هیچ کانالی در تب مدیر پیدا نشد. "
                                f"تب انتخاب‌شده={diag.get('tabSelected')}; "
                                f"لیست={diag.get('listAria')}; "
                                f"ردیف در ul مدیر={diag.get('anchorsInPanel')}; "
                                f"شناسه منفی={diag.get('anchorsNegative')}; "
                                f"نمونه={diag.get('sample')}"
                            )
                        page.wait_for_timeout(300)
                        continue
                    empty_since = None
                    added = absorb_rows(batch)
                    offset = chats.evaluate(
                        CHAT_LIST_SCROLL_JS, arg={"mode": "advance", "stride": 0.55}
                    )
                    at_bottom = offset is not None and offset.get("max", 0) <= offset.get("after", 0) + 1
                    moved = offset is not None and offset.get("after", 0) > offset.get("before", 0) + 0.5
                    if expected > 0 and len(observed) >= expected:
                        break
                    if at_bottom and added == 0:
                        break
                    if added == 0 and not moved:
                        no_new_streak += 1
                        if no_new_streak >= 2:
                            break
                    else:
                        no_new_streak = 0
                    if not moved:
                        if stuck_since is None:
                            stuck_since = time.monotonic()
                        elif time.monotonic() - stuck_since >= stuck_grace:
                            break
                    else:
                        stuck_since = None
                    if step and step % 12 == 0:
                        self.log(f"کانال‌های مدیر: {len(observed)} مورد جمع‌آوری شد.")
                    page.wait_for_timeout(180)
            ordered = sorted(observed.values(), key=lambda r: r["pos"])
            if not ordered:
                diag = self._admin_list_js(page, "diag")
                pw = self._collect_admin_channels_playwright(page)
                if pw:
                    ordered = sorted(pw, key=lambda r: r["pos"])
                else:
                    raise RuntimeError(
                        "هیچ کانالی در تب مدیر پیدا نشد. "
                        f"تب={diag.get('tabSelected')}; منفی={diag.get('anchorsNegative')}; "
                        f"نمونه={diag.get('sample')}"
                    )
            subset = [
                {"id": r["id"], "name": r["name"], "rank": i + 1}
                for i, r in enumerate(ordered)
            ]
            with self.mutex:
                self.preview = subset
                self.preview_token = secrets.token_hex(16)
                self.login_ready = True
            self.log(f"تب مدیر: {len(subset)} کانال برای انتخاب آماده است.")

        self.browser(action)

    def prepare_channel_subscribers(self, payload):
        with self.mutex:
            if self.busy:
                raise ValueError("عملیات دیگری در حال اجراست.")
            if self.state and any(r["status"] in ("pending", "sending", "unknown") for r in self.state["recipients"]):
                raise ValueError("ابتدا عملیات قبلی را کامل یا متوقف و تعیین تکلیف کنید.")
            if payload.get("preview_token") != self.preview_token or not self.preview_token:
                raise ValueError("ابتدا کانال‌های مدیر را دریافت کنید.")
            if self.preview_source != "admin_channels":
                raise ValueError("فهرست فعلی کانال مدیر نیست؛ دوباره دریافت کنید.")
            channel_ids = payload.get("channel_ids")
            if not isinstance(channel_ids, list) or not channel_ids or len(set(channel_ids)) != len(channel_ids):
                raise ValueError("حداقل یک کانال انتخاب کنید.")
            if len(channel_ids) > 50:
                raise ValueError("در هر بار حداکثر ۵۰ کانال مجاز است.")
            if payload.get("reviewed_recipients") is not True:
                raise ValueError("پیام و کانال‌ها را قبل از شروع بررسی کنید.")
            by_id = {r["id"]: r for r in self.preview}
            channels = []
            for cid in channel_ids:
                if not isinstance(cid, str) or cid not in by_id:
                    raise ValueError("کانال انتخاب‌شده در فهرست فعلی نیست.")
                channels.append({"id": cid, "name": by_id[cid]["name"]})
            text, info, raw, extension, media_hash = self._store_media(payload)
            content_hash = fingerprint(text, media_hash)
            cid = datetime.now().strftime("%Y%m%d_%H%M%S_") + secrets.token_hex(4)
            media_path = None
            media_type = "text"
            media_name = None
            if info:
                media_folder = self.data_dir / ("media_" + cid)
                media_folder.mkdir()
                media_path = media_folder / info["name"]
                copy_media(info, media_path)
                media_type = info["kind"]
                media_name = info["name"]
            elif raw is not None:
                media_path = self.data_dir / ("media_" + cid + extension)
                media_path.write_bytes(raw)
                media_type = "image"
                media_name = media_path.name
            self.state = {
                "id": cid,
                "fingerprint": content_hash,
                "message": text,
                "media_type": media_type,
                "media_path": str(media_path) if media_path else None,
                "media_hash": media_hash,
                "media_name": media_name,
                "source": "channel_subscribers",
                "channel_targets": channels,
                "review_required": False,
                "manual_repeat": False,
                "image_path": str(media_path) if media_type == "image" else None,
                "image": media_type == "image",
                "created_at": now(),
                "paused": False,
                "pause_reason": None,
                "recipients": [],
            }
            self.save()
            self.preview = []
            self.preview_token = None
            self.preview_source = "personal"
        names = "، ".join(c["name"] for c in channels[:5])
        if len(channels) > 5:
            names += f" … (+{len(channels) - 5})"
        self.log(f"ارسال به همه مشترکین {len(channels)} کانال آغاز شد: {names}")
        self.begin("ارسال به مشترکین کانال", self.send_channel_subscribers)

    def preview_ids(self,token):
        with self.mutex:
            if not token or token!=self.preview_token:raise ValueError("پیش‌نمایش تغییر کرده است.")
            return [r["id"] for r in self.preview]

    def ensure_license_allowed(self, *, allow_pending_bind=False):
        client = self.license_client
        if client is None or not client.enforce:
            return
        if client.offline:
            raise ValueError("برای استفاده از برنامه اینترنت را وصل کنید و «تلاش مجدد» را بزنید.")
        local = {
            "id": self.account_id,
            "license_id": self.license_id,
            "bound_eitaa_subject": self.bound_eitaa_subject,
            "license_status": "",
        }
        state = client.current_state(self.account_id, local_row=local)
        if state == "allowed":
            return
        if state == "need_key":
            raise ValueError("برای این حساب کلید فعال‌سازی یکبارمصرف لازم است.")
        if state == "need_bind":
            if allow_pending_bind:
                return
            raise ValueError(
                "لایسنس هنوز وصل نشده است. «ورود به حساب» را بزنید؛ راهنمای مرحله‌به‌مرحله بالای صفحه را دنبال کنید."
            )
        if state == "identity_mismatch":
            raise ValueError("اکانت ایتا عوض شده است؛ کلید فعال‌سازی جدید لازم است.")
        if state == "revoked":
            raise ValueError("لایسنس این حساب لغو شده است.")
        raise ValueError("لایسنس معتبر نیست.")

    def resolve_signed_in_subject(self, page):
        try:
            subject = page.evaluate(RESOLVE_SUBJECT_JS)
        except Exception:
            subject = None
        if subject is not None:
            subject = str(subject).strip()
        if not subject or not re.fullmatch(r"\d{5,20}", subject):
            raise RuntimeError("شناسه حساب ایتا شناسایی نشد؛ ورود را کامل کنید و دوباره تلاش کنید.")
        return subject

    def verify_bound_identity(self, page):
        if not self.bound_eitaa_subject or not self.license_client or not self.license_client.enforce:
            return
        observed = self.resolve_signed_in_subject(page)
        expected = str(self.bound_eitaa_subject)
        if observed != expected:
            if self.license_id and self.license_client:
                self.license_client.report_identity_mismatch(self.license_id, observed, expected)
                self.license_client.account_states[str(self.account_id)] = "identity_mismatch"
            raise RuntimeError("اکانت ایتا با لایسنس این حساب یکی نیست؛ کلید فعال‌سازی جدید لازم است.")

    def _resolve_signed_in_subject_with_wait(self, page, network=None, *, timeout_s: float = 25):
        deadline = time.monotonic() + timeout_s
        last_err: Exception | None = None
        while time.monotonic() < deadline:
            if network is not None:
                self.check(page, network)
            try:
                return self.resolve_signed_in_subject(page)
            except RuntimeError as exc:
                last_err = exc
                page.wait_for_timeout(400)
        if last_err:
            raise last_err
        raise RuntimeError("شناسه حساب ایتا شناسایی نشد؛ ورود را کامل کنید و دوباره تلاش کنید.")

    def complete_license_bind(self, page, network=None):
        client = self.license_client
        if client is None or not client.enforce or not self.license_id:
            return
        subject = self._resolve_signed_in_subject_with_wait(page, network)
        local = {
            "id": self.account_id,
            "license_id": self.license_id,
            "bound_eitaa_subject": self.bound_eitaa_subject,
        }
        state = client.current_state(self.account_id, local_row=local)
        if state == "allowed":
            if self.bound_eitaa_subject and str(self.bound_eitaa_subject) == subject:
                self.verify_bound_identity(page)
                return
            if self.on_license_bound:
                self.on_license_bound(subject, self.license_id)
            return
        from licensing.client import LicenseAPIError

        try:
            result = client.bind(None, subject, license_id=self.license_id)
        except LicenseAPIError as exc:
            msg = str(exc)
            token = None
            if self.license_token_provider:
                try:
                    token = self.license_token_provider()
                except Exception:
                    token = None
            if token and ("توکن" in msg or "اتصال لایسنس با این دستگاه" in msg):
                result = client.bind(token, subject)
            else:
                raise
        bound = result.get("bound_eitaa_subject") or subject
        self.bound_eitaa_subject = bound
        client.clear_pending_token()
        client.account_states[str(self.account_id)] = "allowed"
        if self.on_license_bound:
            self.on_license_bound(bound, result.get("license_id") or self.license_id)

    def begin(self, name, job, *, allow_pending_bind=False):
        self.ensure_license_allowed(allow_pending_bind=allow_pending_bind)
        with self.mutex:
            if self.busy:
                raise ValueError("عملیات دیگری در حال اجراست.")
            self.busy = True
            self.phase = name
            self.stop_event.clear()
            self.manual_event.clear()
            self.manual_prompt = None
        def run():
            try:
                job()
            except Exception as exc:
                self.log("توقف: " + str(exc))
            finally:
                with self.mutex:
                    self.busy = False
                    self.phase = "آماده" if not self.state or not self.state.get("paused") else "متوقف"
                    self.manual_prompt = None
        threading.Thread(target=run, daemon=True).start()

    def check(self, page, network):
        if self.stop_event.is_set():
            raise RuntimeError("توقف توسط کاربر")
        if network:
            raise RuntimeError("HTTP 429: محدودیت تعداد درخواست‌ها؛ بدون تلاش مجدد")
        warning = page.evaluate(WARNING_JS)
        if warning:
            raise RuntimeError("هشدار ایتا: " + warning)

    def _focus_browser_page_for_user(self, page) -> bool:
        """Move keyboard focus from Chrome's address bar into the Eitaa page (phone field on login)."""
        try:
            page.bring_to_front()
        except Exception:
            pass
        try:
            cdp = page.context.new_cdp_session(page)
            cdp.send("Page.bringToFront")
        except Exception:
            pass
        try:
            page.evaluate(
                """() => {
                    window.focus();
                    const roots = ['#auth-pages', '#page-sign', '.auth', '#page-chats', '#root', 'body'];
                    for (const sel of roots) {
                        const el = document.querySelector(sel);
                        if (!el) continue;
                        const r = el.getBoundingClientRect();
                        if (r.width < 50 || r.height < 50) continue;
                        const x = Math.min(r.right - 12, r.left + Math.max(24, r.width * 0.35));
                        const y = Math.min(r.bottom - 12, r.top + Math.max(24, r.height * 0.25));
                        for (const type of ['mousedown', 'mouseup', 'click']) {
                            el.dispatchEvent(new MouseEvent(type, {bubbles: true, cancelable: true, clientX: x, clientY: y, view: window}));
                        }
                        break;
                    }
                }"""
            )
        except Exception:
            pass
        try:
            size = page.evaluate("() => ({ w: window.innerWidth, h: window.innerHeight })")
            w = int(size.get("w") or 900)
            h = int(size.get("h") or 700)
            page.mouse.click(min(w - 48, max(140, w // 2)), min(h - 48, max(220, h // 2)))
        except Exception:
            try:
                page.locator("body").click(position={"x": 48, "y": 120}, timeout=2500)
            except Exception:
                pass
        for sel in AUTH_PHONE_INPUT_SELECTORS:
            try:
                loc = page.locator(sel).first
                if not loc.is_visible(timeout=120):
                    continue
                loc.click(timeout=2500)
                loc.focus(timeout=2500)
                return True
            except Exception:
                continue
        return False

    def _prime_login_focus(self, page) -> None:
        if page.locator(PERSONAL_TAB).first.is_visible():
            return
        for wait_ms in (0, 350, 900):
            if wait_ms:
                page.wait_for_timeout(wait_ms)
            if page.locator(PERSONAL_TAB).first.is_visible():
                return
            self._focus_browser_page_for_user(page)

    def _browser_info_path(self):
        return self.data_dir / "browser_cdp.json"

    def _read_browser_info(self):
        try:
            data = read_json(self._browser_info_path())
            if isinstance(data, dict) and data.get("port"):
                return data
        except Exception:
            pass
        return {}

    def _spawn_detached_chrome(self, port: int) -> int:
        exe = _chrome_executable()
        if not exe:
            raise RuntimeError("Google Chrome پیدا نشد؛ برای باز نگه داشتن جداگانهٔ مرورگر، Chrome لازم است.")
        args = [
            exe,
            f"--user-data-dir={self.profile}",
            f"--remote-debugging-port={port}",
            "--remote-allow-origins=*",
            "--start-maximized", "--window-size=1440,900",
            "--no-first-run", "--no-default-browser-check",
            "https://web.eitaa.com",
        ]
        flags = 0
        if os.name == "nt":
            flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        proc = subprocess.Popen(args, creationflags=flags, close_fds=True)
        return proc.pid

    def _ensure_detached_chrome(self):
        """به کروم جداگانهٔ قبلی وصل می‌شود یا اگر بسته باشد، جداگانه راه می‌اندازد."""
        import socket
        info = self._read_browser_info()
        port = info.get("port")
        if port and _cdp_alive(port):
            return int(port), info.get("pid"), True
        chosen = None
        for p in range(9222, 9240):
            if _cdp_alive(p):
                continue
            try:
                with socket.socket() as s:
                    s.bind(("127.0.0.1", p))
                chosen = p
                break
            except OSError:
                continue
        if chosen is None:
            raise RuntimeError("پورت آزاد برای اتصال جداگانه به کروم پیدا نشد.")
        pid = self._spawn_detached_chrome(chosen)
        atomic_json(self._browser_info_path(), {"port": chosen, "pid": pid})
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline and not _cdp_alive(chosen):
            time.sleep(0.3)
        if not _cdp_alive(chosen):
            raise RuntimeError("کروم جداگانه راه‌اندازی نشد؛ اتصال CDP برقرار نشد.")
        return chosen, pid, False

    def _browser_worker(self):
        """به کروم مستقل متصل می‌شود؛ بسته شدن برنامه نه کروم را می‌بندد و نه اسکرول را از بین می‌برد."""
        from playwright.sync_api import sync_playwright
        pw = None
        try:
            port, pid, already_open = self._ensure_detached_chrome()
            self._browser_proc_pid = pid
            self._last_browser_reused = already_open
            pw = sync_playwright().start()
            browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
            page = None
            for ctx in browser.contexts:
                for p in ctx.pages:
                    if "eitaa.com" in (p.url or ""):
                        page = p
                        break
                if page is not None:
                    break
            if page is None:
                ctx = browser.contexts[0] if browser.contexts else browser.new_context()
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
            network = []
            page.on("response", lambda response: network.append(True) if response.status == 429 else None)
            if "eitaa.com" not in (page.url or ""):
                page.goto("https://web.eitaa.com", wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(250)
            try:
                self._focus_browser_page_for_user(page)
            except Exception:
                pass
            self._browser_page = page
            self._browser_ready.set()
            self.log(
                "مرورگر ایتا به‌صورت مستقل باز است؛ بستن برنامه آن را نمی‌بندد و موقعیت اسکرول حفظ می‌شود."
            )
            while True:
                task = self._browser_queue.get()
                if task is None:  # درخواست صریح بستن توسط کاربر
                    break
                action, done, box = task
                try:
                    if page.is_closed():
                        raise RuntimeError("مرورگر توسط کاربر بسته شد؛ برای ادامه، عملیات تازه بزنید.")
                    box["result"] = action(page, network)
                except BaseException as exc:
                    box["exc"] = exc
                finally:
                    done.set()
        except BaseException as exc:
            self.log("خطای راه‌اندازی مرورگر: " + str(exc))
            while True:
                try:
                    task = self._browser_queue.get_nowait()
                except queue.Empty:
                    break
                if task is None:
                    break
                _action, done, box = task
                box["exc"] = exc
                done.set()
        finally:
            self._browser_ready.clear()
            self._browser_page = None
            self._browser_thread = None
            # فقط قطع اتصال CDP؛ کروم مستقل باز می‌ماند.
            if pw is not None:
                try:
                    pw.stop()
                except Exception:
                    pass

    def browser(self, action):
        """اجرای عملیات روی همان مرورگر باز؛ در صورت بسته شدن توسط کاربر، برای عملیات بعدی دوباره باز می‌شود."""
        with self._browser_lock:
            reused = bool(
                self._browser_thread
                and self._browser_thread.is_alive()
                and self._browser_page is not None
                and not self._browser_page.is_closed()
            )
            self._last_browser_reused = reused
            if not (
                self._browser_thread
                and self._browser_thread.is_alive()
                and self._browser_page is not None
                and not self._browser_page.is_closed()
            ):
                old = self._browser_thread
                if old and old.is_alive():
                    try:
                        self._browser_queue.put(None)
                    except Exception:
                        pass
                    old.join(timeout=5)
                self._browser_ready.clear()
                self._browser_thread = threading.Thread(
                    target=self._browser_worker, daemon=True, name="eitaa-browser"
                )
                self._browser_thread.start()
                if not self._browser_ready.wait(timeout=90):
                    raise RuntimeError("مرورگر ایتا باز نشد؛ پنجرهٔ کروم/پروفایل را بررسی کنید.")
        done = threading.Event()
        box = {}
        self._browser_queue.put((action, done, box))
        done.wait()
        if "exc" in box:
            raise box["exc"]
        return box.get("result")

    def close_browser(self):
        """فقط با درخواست صریح کاربر کروم مستقل بسته می‌شود."""
        with self._browser_lock:
            thread = self._browser_thread
            if thread and thread.is_alive():
                self._browser_queue.put(None)
                thread.join(timeout=15)
        pid = (self._read_browser_info() or {}).get("pid") or getattr(self, "_browser_proc_pid", None)
        if pid:
            try:
                if os.name == "nt":
                    subprocess.run(
                        ["taskkill", "/PID", str(pid), "/T", "/F"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10,
                    )
                else:
                    os.kill(int(pid), 15)
            except Exception:
                pass
        try:
            self._browser_info_path().unlink()
        except Exception:
            pass
        self._browser_proc_pid = None

    def login(self):
        def action(page, network):
            bind_ok = False
            bind_err: BaseException | None = None
            session_saved = False
            try:
                self.log(
                    "مرورگر ایتا باز شد. اگر صفحه ورود است شماره را وارد کنید؛ "
                    "اگر قبلاً وارد شده‌اید چند ثانیه صبر کنید تا اتصال لایسنس تکمیل شود."
                )
                self._prime_login_focus(page)
                deadline = time.monotonic() + 600
                logged_progress = False
                while time.monotonic() < deadline:
                    self.check(page, network)
                    tab_vis = page.locator(PERSONAL_TAB + ":visible")
                    n = tab_vis.count()
                    if n > 1:
                        raise RuntimeError("تب شخصی یکتا نیست.")
                    if n == 1:
                        session_saved = True
                        if not logged_progress:
                            self.log("حساب ایتا شناسایی شد؛ در حال رفتن به تب شخصی…")
                            logged_progress = True
                        try:
                            self.ensure_personal_tab(
                                page, network, wait_list=True, wait_rows=False
                            )
                        except Exception as exc:
                            self.log("هنوز در حال بارگذاری تب شخصی… " + str(exc)[:100])
                            page.wait_for_timeout(600)
                            continue
                        try:
                            self.complete_license_bind(page, network)
                            bind_ok = True
                        except Exception as exc:
                            bind_err = exc
                            from licensing.user_messages import explain_license_error

                            self.log("ورود ایتا: OK | اتصال لایسنس: ناموفق")
                            self.log(explain_license_error(exc))
                        with self.mutex:
                            self.login_ready = True
                        if bind_ok:
                            self.log("✓ ورود و اتصال لایسنس تکمیل شد. می‌توانید ارسال را شروع کنید.")
                        else:
                            self.log(
                                "✓ نشست مرورگر ذخیره شد. اتصال لایسنس کامل نشد — "
                                "پیام خطا روی همین صفحه نمایش داده می‌شود."
                            )
                        page.wait_for_timeout(900)
                        return
                    page.wait_for_timeout(400)
                bind_err = RuntimeError("زمان انتظار ورود پایان یافت.")
                raise bind_err
            except BaseException as exc:
                if bind_err is None:
                    bind_err = exc
                raise
            finally:
                finished = self.on_login_finished
                if finished:
                    try:
                        finished(bind_ok, bind_err, session_saved)
                    except Exception:
                        pass

        self.browser(action)

    def inspect_account(self):
        """Open the signed-in Eitaa window with no send or range work."""
        def action(page, network):
            self.log("پنجره حساب باز شد. چیزی ارسال نمی‌شود؛ گفتگوها را خودتان بررسی و اسکرول کنید.")
            self.log(
                "مرورگر باز می‌ماند؛ هر عملیاتی را می‌توانید روی همان جای فعلی فهرست اجرا کنید، "
                "و برای بستن، دکمه «بستن مرورگر» یا خود پنجرهٔ کروم را ببندید."
            )
            try:
                tab = page.locator(PERSONAL_TAB + ":visible")
                deadline = time.monotonic() + 45
                while time.monotonic() < deadline and tab.count() == 0 and not page.is_closed() and not self.stop_event.is_set():
                    page.wait_for_timeout(300)
                    tab = page.locator(PERSONAL_TAB + ":visible")
                if tab.count() == 1:
                    try:
                        self.ensure_personal_tab(page, network, wait_list=True, wait_rows=False)
                        self.log("تب شخصی باز شد.")
                    except Exception as exc:
                        if tab.get_attribute("aria-selected") != "true":
                            tab.click(timeout=10000)
                        self.log("تب شخصی: " + str(exc)[:120])
                with self.mutex:
                    if tab.count() == 1:
                        self.login_ready = True
            except Exception as exc:
                self.log("صفحه ایتا باز است؛ تب شخصی خودکار فعال نشد: " + str(exc)[:200])
            self.log("مشاهده حساب پایان یافت؛ مرورگر باز نگه داشته شد.")
        self.browser(action)

    def personal(self, page, network):
        # The tab is rendered by the signed-in Eitaa client, not the initial HTML.
        self.log("در انتظار بارگذاری ایتا و تب شخصی… اگر صفحه ورود ظاهر شد، وارد حساب انتخاب‌شده شوید.")
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            self.check(page, network)
            tab = page.locator(PERSONAL_TAB + ":visible")
            if tab.count() == 1:
                break
            if tab.count() > 1:
                raise RuntimeError("تب شخصی یکتا نیست.")
            page.wait_for_timeout(300)
        else:
            raise RuntimeError("تب شخصی پس از انتظار پیدا نشد. وضعیت ورود یا ساختار ایتا را بررسی کنید.")
        self.verify_bound_identity(page)
        self.log("تب شخصی فعال است؛ در انتظار بارگذاری گفت‌وگوها…")
        chats = self.ensure_personal_tab(page, network, wait_list=True, wait_rows=True)
        self.check(page, network)
        return chats

    def ensure_personal_tab(self, page, network, *, wait_list=True, wait_rows=True):
        """Re-select personal filter after search or All tab; used during send only."""
        self.dismiss_eitaa_search(page)
        self.check(page, network)
        tab = page.locator(PERSONAL_TAB + ":visible")
        if tab.count() != 1:
            raise RuntimeError("تب شخصی پیدا نشد؛ فقط فهرست شخصی پشتیبانی می‌شود.")
        self._scroll_filter_tab_into_view(page, PERSONAL_FILTER_ID)
        if tab.get_attribute("aria-selected") != "true":
            tab.click(timeout=20000)
            page.wait_for_function(PERSONAL_TAB_SELECTED_JS, timeout=20000)
        elif not page.evaluate(PERSONAL_TAB_SELECTED_JS):
            tab.click(timeout=20000)
            page.wait_for_function(PERSONAL_TAB_SELECTED_JS, timeout=20000)
        chats = page.locator(CHAT_LIST)
        if wait_list:
            chats.wait_for(state="visible", timeout=20000)
            if wait_rows:
                chats.locator(ROWS).first.wait_for(state="attached", timeout=20000)
        self.check(page, network)
        return chats

    def _scroll_filter_tab_into_view(self, page, filter_id):
        page.evaluate(
            """(fid) => {
                const tab = document.querySelector(`[role="tab"][data-filter-id="${fid}"]`);
                if (!tab) return false;
                tab.scrollIntoView({inline: 'center', block: 'nearest', behavior: 'instant'});
                const row = tab.closest('.menu-horizontal-div, .scrollable, .tabs-container') || tab.parentElement;
                if (row && row.scrollWidth > row.clientWidth + 4) {
                    const left = tab.offsetLeft - row.clientWidth / 2;
                    row.scrollTo({left: Math.max(0, left), behavior: 'instant'});
                }
                return true;
            }""",
            filter_id,
        )
        page.wait_for_timeout(200)

    def _admin_chat_list(self, page):
        chats = page.locator(ADMIN_CHAT_LIST)
        if chats.count() == 0:
            raise RuntimeError(
                "فهرست «Chats: مدیر» در ایتا دیده نشد. تب مدیر را دستی بزنید و دوباره امتحان کنید."
            )
        return chats.first

    def _admin_list_js(self, page, op, opts=None):
        return page.evaluate(ADMIN_LIST_EVAL, {"op": op, "opts": opts or {}})

    def _collect_admin_channels_playwright(self, page):
        """DOM fallback when in-page admin list script returns nothing."""
        try:
            root = self._admin_chat_list(page)
            rows = root.locator('a.chatlist-chat[data-peer-id^="-"], a.chatlist-chat[href^="#-"]')
        except Exception:
            rows = page.locator(ADMIN_CHANNEL_ROW)
        n = rows.count()
        out = {}
        for i in range(n):
            el = rows.nth(i)
            try:
                pid = el.get_attribute("data-peer-id") or ""
                if not pid or not re.fullmatch(r"-\d+", pid):
                    href = el.get_attribute("href") or ""
                    m = re.fullmatch(r"#(-\d+)", href)
                    pid = m.group(1) if m else ""
                if not pid:
                    continue
                name = ""
                title = el.locator(".peer-title").first
                if title.count():
                    name = (title.inner_text(timeout=500) or "").strip()
                if not name:
                    name = f"کانال {pid}"
                out[pid] = {"id": pid, "name": name, "eligible": True, "pos": i}
            except Exception:
                continue
        return list(out.values())

    def _wait_admin_channel_rows(self, page, network, timeout_s=60):
        try:
            page.wait_for_function(
                """() => {
                    const tab = document.querySelector('[data-filter-id="15"][role="tab"], .menu-horizontal-div-item[data-filter-id="15"]');
                    if (!tab || tab.getAttribute('aria-selected') !== 'true') return false;
                    const left = document.querySelector('#column-left');
                    if (!left) return false;
                    const pick = (ul) => {
                        if (!ul || ul.classList.contains('promo-container')) return false;
                        const label = ul.getAttribute('aria-label') || '';
                        return label.includes('مدیر');
                    };
                    let list = null;
                    for (const ul of left.querySelectorAll('ul.chatlist.virtual-chatlist, ul.chatlist[role="list"]')) {
                        if (pick(ul)) { list = ul; break; }
                    }
                    if (!list) list = pick(left.querySelector('ul[aria-label*="مدیر"]')) ? left.querySelector('ul[aria-label*="مدیر"]') : null;
                    if (!list) return false;
                    for (const el of list.querySelectorAll('a.chatlist-chat')) {
                        let id = el.getAttribute('data-peer-id') || '';
                        if (!/^-\\d+$/.test(id)) {
                            const h = el.getAttribute('href') || '';
                            const m = h.match(/^#(-\\d+)$/);
                            id = m ? m[1] : '';
                        }
                        if (/^-\\d+$/.test(id)) return true;
                    }
                    return false;
                }""",
                timeout=int(timeout_s * 1000),
            )
            return
        except Exception:
            pass
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            self.check(page, network)
            diag = self._admin_list_js(page, "diag")
            if diag.get("tabSelected") and (diag.get("anchorsNegative") or 0) > 0:
                rows = self._admin_list_js(page, "rows") or []
                if not rows:
                    rows = self._admin_list_js(page, "rows", {"includeHidden": True}) or []
                if not rows:
                    rows = self._collect_admin_channels_playwright(page)
                if rows:
                    return
            page.wait_for_timeout(450)
        diag = self._admin_list_js(page, "diag")
        pw = self._collect_admin_channels_playwright(page)
        if pw:
            return
        raise RuntimeError(
            "فهرست کانال در تب مدیر پس از انتظار خالی ماند. "
            f"تشخیص: تب={diag.get('tabSelected')}, پنل={diag.get('panelId')}, "
            f"ردیف={diag.get('anchorsInPanel')}, منفی={diag.get('anchorsNegative')}, "
            f"نمونه={diag.get('sample')}"
        )

    def ensure_admin_tab(self, page, network, *, wait_list=True):
        self.log("در انتظار تب «مدیر» در ایتا…")
        deadline = time.monotonic() + 120
        tab = None
        while time.monotonic() < deadline:
            self.check(page, network)
            self._scroll_filter_tab_into_view(page, ADMIN_FILTER_ID)
            tab = page.locator(ADMIN_TAB + ":visible")
            if tab.count() == 1:
                break
            if tab.count() > 1:
                raise RuntimeError("تب مدیر یکتا نیست.")
            page.wait_for_timeout(300)
        else:
            raise RuntimeError("تب «مدیر» پیدا نشد. افقی اسکرول کنید یا ساختار ایتا را بررسی کنید.")
        if tab.get_attribute("aria-selected") != "true":
            tab.click(timeout=20000)
            page.wait_for_timeout(350)
            if tab.get_attribute("aria-selected") != "true":
                page.evaluate(
                    """(fid) => {
                        const t = document.querySelector(`[data-filter-id="${fid}"][role="tab"]`)
                            || document.querySelector(`.menu-horizontal-div-item[data-filter-id="${fid}"]`);
                        if (t) t.click();
                    }""",
                    ADMIN_FILTER_ID,
                )
        page.wait_for_timeout(600)
        page.wait_for_function(
            """sel => [...document.querySelectorAll(sel)].some(el => el.getAttribute('aria-selected') === 'true' && el.getBoundingClientRect().width > 0)""",
            arg=ADMIN_TAB,
            timeout=15000,
        )
        panel_id = tab.get_attribute("aria-controls") or ""
        if panel_id:
            try:
                page.locator(f"#{panel_id}").first.wait_for(state="attached", timeout=10000)
            except Exception:
                pass
        page.wait_for_timeout(400)
        self.verify_bound_identity(page)
        if wait_list:
            self._wait_admin_channel_rows(page, network, timeout_s=60)
            try:
                self._admin_chat_list(page).wait_for(state="visible", timeout=15000)
            except Exception:
                pass
        self.check(page, network)
        return self._admin_chat_list(page)

    def _open_channel_profile_sidebar(self, page, network):
        """Open right profile sidebar from the chat header. Do not Escape afterward (it closes the sidebar)."""
        self.check(page, network)
        info = page.locator(
            "#column-center .chat-info:visible, "
            ".middle-column-header .chat-info:visible, "
            "#middle-column .chat-info:visible"
        )
        if info.count() == 0:
            info = page.locator(".chat-info:visible")
        if info.count() == 0:
            raise RuntimeError("نوار اطلاعات کانال در صفحه چت دیده نشد.")
        edit = page.locator(
            '#column-right button.btn-icon[aria-label="ویرایش"]:visible, '
            '.sidebar-slider:visible button.btn-icon[aria-label="ویرایش"]'
        )
        if edit.count() >= 1:
            try:
                if edit.first.is_visible():
                    return edit.first
            except Exception:
                pass
        self.log("باز کردن سایدبار اطلاعات کانال…")
        header = info.first
        header.wait_for(state="visible", timeout=15000)
        try:
            header.click(timeout=6000)
        except Exception:
            header.click(timeout=6000, force=True)
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            self.check(page, network)
            if edit.count() >= 1:
                try:
                    if edit.first.is_visible():
                        return edit.first
                except Exception:
                    return edit.first
            page.wait_for_timeout(250)
        raise RuntimeError("سایدبار اطلاعات کانال باز نشد (دکمه ویرایش دیده نشد).")

    def _open_channel_subscribers_panel(self, page, network, channel_peer_id):
        channel_peer_id = str(channel_peer_id)
        if (
            self._channel_subscribers_channel == channel_peer_id
            and self._subscriber_panel_ready(page)
        ):
            return
        self.ensure_admin_tab(page, network)
        chats = self._admin_chat_list(page)
        row = chats.locator(
            f'a.chatlist-chat[data-peer-id="{channel_peer_id}"], '
            f'a.chatlist-chat[href="#{channel_peer_id}"]'
        )
        if row.count() == 0:
            raise RuntimeError(f"کانال {channel_peer_id} در فهرست مدیر دیده نشد.")
        row.first.scroll_into_view_if_needed(timeout=4000)
        try:
            row.first.click(timeout=6000)
        except Exception:
            row.first.click(timeout=6000, force=True)
        page.wait_for_timeout(650)
        page.locator(
            f'#column-center .input-message-input[data-peer-id="{channel_peer_id}"], '
            f'.input-message-input[data-peer-id="{channel_peer_id}"]'
        ).first.wait_for(state="attached", timeout=12000)
        edit = self._open_channel_profile_sidebar(page, network)
        self.log("ورود به ویرایش کانال…")
        try:
            edit.click(timeout=6000)
        except Exception:
            edit.click(timeout=6000, force=True)
        page.wait_for_timeout(800)
        if not self._click_channel_subscribers_entry(page):
            raise RuntimeError("گزینه «مشترکین» در ویرایش کانال پیدا نشد.")
        self.log("باز کردن فهرست مشترکین…")
        page.wait_for_timeout(600)
        try:
            page.locator(SUBSCRIBER_CHAT_ROW).first.wait_for(state="attached", timeout=20000)
        except Exception:
            pass
        try:
            page.wait_for_function(SUBSCRIBER_PANEL_READY_JS, timeout=28000)
        except Exception:
            pass
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            self.check(page, network)
            batch = page.evaluate(SUBSCRIBER_PANEL_ROWS_JS)
            if batch:
                self.log(f"فهرست مشترکین باز شد ({len(batch)} ردیف دیده شد).")
                self._channel_subscribers_channel = channel_peer_id
                return
            page.wait_for_timeout(200)
        diag = page.evaluate(SUBSCRIBER_PANEL_DIAG_JS)
        raise RuntimeError(
            "فهرست مشترکین پس از باز کردن کانال ظاهر نشد. "
            f"diag={diag}"
        )

    def _scroll_subscriber_panel(self, page, options):
        result = page.evaluate(SUBSCRIBER_PANEL_SCROLL_EVAL, options)
        mode = (options or {}).get("mode")
        if mode in ("advance", "retreat", "bottom", "top"):
            try:
                loc = page.locator(
                    ".selector-list-section-container .scrollable.scrollable-y:visible, "
                    ".selector-list-section-container ul.chatlist:visible"
                ).first
                if loc.count() >= 1:
                    loc.focus(timeout=1500)
                    key = {"advance": "PageDown", "retreat": "PageUp", "bottom": "End", "top": "Home"}.get(mode)
                    if key:
                        page.keyboard.press(key)
            except Exception:
                pass
        return result

    def _log_subscriber_ui_cap_if_needed(self, seen_count: int, moved: dict | None):
        if seen_count < EITAA_CHANNEL_SUBSCRIBER_UI_LIMIT - 5:
            return
        at_bottom = moved and moved.get("max", 0) > 0
        if at_bottom and moved.get("after", 0) >= moved.get("max", 0) - 2:
            self.log(EITAA_CHANNEL_SUBSCRIBER_LIMIT_NOTE)

    def _collect_channel_subscribers(self, page, network, channel_peer_id, channel_name):
        self._open_channel_subscribers_panel(page, network, channel_peer_id)
        observed = {}
        stuck_since = None
        load_grace = 12.0
        last_moved = None
        for step in range(800):
            self.check(page, network)
            batch = page.evaluate(SUBSCRIBER_PANEL_ROWS_JS)
            for row in batch or []:
                if row.get("id") and row.get("name"):
                    observed.setdefault(row["id"], row)
            last_moved = self._scroll_subscriber_panel(page, {"mode": "advance", "stride": 0.55})
            moved = last_moved
            advanced = moved and moved.get("after", 0) > moved.get("before", 0) + 0.5
            if not advanced:
                if stuck_since is None:
                    stuck_since = time.monotonic()
                elif time.monotonic() - stuck_since >= load_grace:
                    break
            else:
                stuck_since = None
            if step % 8 == 0:
                self.log(f"«{channel_name}»: {len(observed)} مشترک…")
            page.wait_for_timeout(280)
        self._log_subscriber_ui_cap_if_needed(len(observed), last_moved)
        self._scroll_subscriber_panel(page, {"mode": "top"})
        return [{"id": k, "name": v["name"]} for k, v in sorted(observed.items(), key=lambda x: x[1].get("pos", 0))]

    def _iter_channel_subscribers(self, page, network, channel_id, channel_name):
        self._open_channel_subscribers_panel(page, network, channel_id)
        self._channel_subscribers_channel = str(channel_id)
        self._scroll_subscriber_panel(page, {"mode": "top"})
        page.wait_for_timeout(350)
        seen = set()
        stuck_since = None
        load_grace = 12.0
        direction = "advance"
        for step in range(1200):
            self.check(page, network)
            batch = page.evaluate(SUBSCRIBER_PANEL_ROWS_JS) or []
            for row in batch:
                uid = row.get("id")
                if not uid or uid in seen or not row.get("name"):
                    continue
                seen.add(uid)
                yield {"id": uid, "name": row["name"], "channel_id": channel_id, "channel_name": channel_name}
            moved = self._scroll_subscriber_panel(page, {"mode": direction, "stride": 0.5})
            advanced = moved and moved.get("after", 0) > moved.get("before", 0) + 0.5
            retreated = moved and moved.get("after", 0) < moved.get("before", 0) - 0.5
            if direction == "advance" and moved and moved.get("max", 0) > 0:
                if moved.get("after", 0) >= moved.get("max", 0) - 2:
                    direction = "retreat"
                    stuck_since = None
                    page.wait_for_timeout(300)
                    continue
            if not advanced and not retreated:
                if stuck_since is None:
                    stuck_since = time.monotonic()
                elif time.monotonic() - stuck_since >= load_grace:
                    break
            else:
                stuck_since = None
            if step % 12 == 0 and seen:
                self.log(f"«{channel_name}»: {len(seen)} مشترک در حال پردازش…")
            page.wait_for_timeout(260)
        self._log_subscriber_ui_cap_if_needed(len(seen), moved)

    def _channel_recipient_row(self, person, status, error=None):
        return {
            "id": person["id"],
            "name": person.get("name") or person["id"],
            "channel_id": person.get("channel_id"),
            "channel_name": person.get("channel_name"),
            "status": status,
            "error": (error or None),
            "submitted_at": now() if status == "submitted" else None,
        }

    def _remember_channel_recipient(self, person, status, error=None):
        with self.mutex:
            people = self.state.setdefault("recipients", [])
            row = self._channel_recipient_row(person, status, error)
            for i, existing in enumerate(people):
                if existing.get("id") == row["id"]:
                    people[i] = {**existing, **row}
                    break
            else:
                people.append(row)
            self.save()

    def _subscriber_skip_before_send(self, person):
        if self.is_peer_blocked(person["id"]):
            return "در لیست مسدودی برنامه"
        return None

    def _subscriber_skip_after_pv_open(self, page, network, person):
        self.check(page, network)
        token = self.effective_opt_out_token()
        last = self.last_visible_chat_message(page)
        if self.message_is_opt_out_token(last, token):
            self.block_peer(person["id"], person.get("name"), reason="opt_out", note=(last or "")[:80])
            return f"آخرین پیام شاخص لغو ({token})"
        return None

    def _subscriber_panel_ready(self, page):
        try:
            return bool(page.evaluate(SUBSCRIBER_PANEL_READY_JS))
        except Exception:
            return False

    def _channel_after_pv(self, page, network=None, channel_id=None):
        """After PV: dismiss menus only — do not reset channel or Escape (closes subscribers sidebar)."""
        self._dismiss_context_menu(page, keep_subscribers_sidebar=True)
        channel_id = str(channel_id or self._channel_subscribers_channel or "")
        if not channel_id or not network:
            return
        if self._subscriber_panel_ready(page):
            return
        try:
            back = page.locator(
                "#column-center .sidebar-close, "
                "#column-center button.btn-icon[data-icon='back'], "
                "#column-center .chat-info .btn-back"
            )
            if back.count() >= 1:
                back.first.click(timeout=3000)
                page.wait_for_timeout(400)
        except Exception:
            pass
        if not self._subscriber_panel_ready(page):
            try:
                self._open_channel_subscribers_panel(page, network, channel_id)
            except Exception:
                pass

    def _dismiss_context_menu(self, page, *, keep_subscribers_sidebar=False):
        try:
            menu = page.locator(".btn-menu:visible, .btn-menu.contextmenu:visible")
            if menu.count() == 0:
                return
            page.evaluate(
                """() => {
                    const x = 12, y = 12;
                    document.dispatchEvent(new MouseEvent('mousedown', {bubbles: true, clientX: x, clientY: y}));
                    document.dispatchEvent(new MouseEvent('mouseup', {bubbles: true, clientX: x, clientY: y}));
                    document.dispatchEvent(new MouseEvent('click', {bubbles: true, clientX: x, clientY: y}));
                }"""
            )
            page.wait_for_timeout(120)
            if page.locator(".btn-menu:visible").count() >= 1:
                if keep_subscribers_sidebar or self._subscriber_panel_ready(page):
                    page.evaluate(
                        """() => {
                            const row = document.querySelector(
                                '.selector-list-section-container a.chatlist-chat[data-peer-id]'
                            );
                            if (row) row.dispatchEvent(new MouseEvent('click', {bubbles: true}));
                        }"""
                    )
                else:
                    page.keyboard.press("Escape")
                page.wait_for_timeout(80)
        except Exception:
            pass

    def _subscriber_row_locator(self, page, user_id):
        uid = str(user_id)
        return page.locator(
            f'.selector-list-section-container a.chatlist-chat[data-peer-id="{uid}"], '
            f'ul.chatlist[aria-label*="گفتگو"] a.chatlist-chat[data-peer-id="{uid}"], '
            f'#column-right a.chatlist-chat[data-peer-id="{uid}"]'
        )

    def _open_row_context_menu(self, page, row):
        row.scroll_into_view_if_needed(timeout=4000)
        row.evaluate(
            """el => {
                const r = el.getBoundingClientRect();
                const x = Math.round(r.left + Math.max(24, r.width * 0.45));
                const y = Math.round(r.top + r.height / 2);
                const base = {bubbles: true, cancelable: true, view: window, button: 2, buttons: 2, clientX: x, clientY: y};
                el.dispatchEvent(new PointerEvent('pointerdown', base));
                el.dispatchEvent(new MouseEvent('mousedown', base));
                el.dispatchEvent(new MouseEvent('mouseup', base));
                el.dispatchEvent(new MouseEvent('contextmenu', base));
            }"""
        )
        page.wait_for_timeout(280)

    def _click_send_message_menu(self, page):
        items = page.locator(
            ".btn-menu:visible .btn-menu-item, "
            ".btn-menu.contextmenu:visible .btn-menu-item, "
            '[role="menuitem"]:visible'
        )
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            if items.count() >= 1:
                send_item = items.filter(has_text=re.compile(r"ارسال\s*پیام"))
                if send_item.count() >= 1:
                    try:
                        send_item.first.click(timeout=4000)
                    except Exception:
                        send_item.first.click(timeout=4000, force=True)
                    return True
                clicked = page.evaluate(
                    r"""() => {
                        const vis = (el) => {
                            const r = el.getBoundingClientRect(), s = getComputedStyle(el);
                            return r.width > 8 && r.height > 8 && s.display !== 'none';
                        };
                        const re = /ارسال\s*پیام/;
                        for (const el of document.querySelectorAll('.btn-menu-item, [role="menuitem"]')) {
                            if (!vis(el)) continue;
                            const text = (el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim();
                            if (re.test(text)) { el.click(); return true; }
                        }
                        return false;
                    }"""
                )
                if clicked:
                    return True
            page.wait_for_timeout(200)
        return False

    def _open_channel_member_pv(self, page, network, person):
        channel_id = str(person.get("channel_id") or "")
        user_id = str(person["id"])
        if not channel_id:
            raise RuntimeError("شناسه کانال برای این مشترک ذخیره نشده است.")
        if self._channel_subscribers_channel != channel_id or not self._subscriber_panel_ready(page):
            self._open_channel_subscribers_panel(page, network, channel_id)
            self._channel_subscribers_channel = channel_id
        else:
            self.log(f"فهرست مشترکین باز است؛ شروع با «{person.get('name')}»…")
        row = self._subscriber_row_locator(page, user_id)
        deadline = time.monotonic() + 22
        while time.monotonic() < deadline:
            self.check(page, network)
            if row.count() >= 1:
                try:
                    if row.first.is_visible():
                        break
                except Exception:
                    break
            self._scroll_subscriber_panel(page, {"mode": "advance", "stride": 0.45})
            page.wait_for_timeout(220)
        if row.count() == 0:
            self._scroll_subscriber_panel(page, {"mode": "top"})
            row = self._subscriber_row_locator(page, user_id)
        if row.count() == 0:
            raise RuntimeError(f"مشترک {person.get('name')} (شناسه {user_id}) در فهرست کانال دیده نشد.")
        self.log(f"راست‌کلیک روی «{person.get('name')}»…")
        opened = False
        for attempt in range(3):
            self.check(page, network)
            self._dismiss_context_menu(page, keep_subscribers_sidebar=True)
            target = row.first
            try:
                target.scroll_into_view_if_needed(timeout=4000)
                target.click(button="right", timeout=5000, force=True)
            except Exception:
                try:
                    self._open_row_context_menu(page, target)
                except Exception:
                    continue
            page.wait_for_timeout(320)
            if self._click_send_message_menu(page):
                opened = True
                break
            self._dismiss_context_menu(page, keep_subscribers_sidebar=True)
            page.wait_for_timeout(200)
        if not opened:
            raise RuntimeError("منوی راست‌کلیک «ارسال پیام» را نشان نداد.")
        page.wait_for_timeout(450)
        editor = self._wait_chat_editor_for_peer(page, network, user_id, timeout_s=14)
        if not editor:
            raise RuntimeError(f"پس از «ارسال پیام» کادر چت برای {user_id} باز نشد.")

    def discover(self, first=1, last=16):
        if not (isinstance(first, int) and isinstance(last, int) and
                1 <= first <= last <= MAX_RANGE_END and last - first + 1 <= MAX_RANGE_SIZE):
            raise ValueError(f"بازه نامعتبر است؛ حداکثر {MAX_RANGE_SIZE} ردیف در هر مشاهده، تا شماره {MAX_RANGE_END}.")
        with self.mutex:
            self.preview = []
            self.preview_token = None
            self.preview_source = "personal"
        def action(page, network):
            chats = self.personal(page, network)
            # Read the currently rendered private list only. Freeze an ordered
            # snapshot before selection; no inferred identities or replacement.
            scroll = CHAT_LIST_SCROLL_JS
            rows = LIST_ROWS_JS
            chats.evaluate(scroll, arg={"mode":"top"})
            observed = {}
            anchors = {}
            previous = set()
            stride=.55
            last_verified_offset=None
            recoveries=0
            boundary_since = None
            empty_since = None
            empty_retries = 0
            load_grace = 10.0
            span = max(1, last - first + 1)
            max_steps = max(800, span * 4)
            time_limit = max(300.0, span * 0.55)
            started = time.monotonic()

            def enough_progress():
                return len(observed) >= first

            def commit_preview(partial_note=None):
                ordered = sorted(observed.values(), key=lambda row: row["pos"])
                subset = [{"id": r["id"], "name": r["name"], "rank": i + 1} for i, r in enumerate(ordered)
                          if first <= i + 1 <= last]
                if not subset:
                    raise RuntimeError("شماره آغاز خارج از فهرست قابل مشاهده است.")
                with self.mutex:
                    self.preview = subset
                    self.preview_token = secrets.token_hex(16)
                    self.login_ready = True
                self.log(
                    f"بازه {first} تا {last}: {len(subset)} گیرنده در پیش‌نمایش "
                    f"({len(observed)} ردیف واجد شرایط جمع‌آوری شد)."
                )
                want = last - first + 1
                if len(subset) < want:
                    note = partial_note or "بازه کامل پیدا نشد؛ فقط ردیف‌های جمع‌آوری‌شده نمایش داده شد."
                    self.log(note)

            for step in range(max_steps):
                self.check(page, network)
                if time.monotonic()-started>time_limit:
                    if enough_progress():
                        commit_preview(
                            f"مهلت {int(time_limit)} ثانیه تمام شد؛ پیش‌نمایش با {len(observed)} ردیف جمع‌آوری‌شده ساخته شد."
                        )
                        return
                    raise RuntimeError(
                        f"مهلت دریافت بازه ({int(time_limit)} ثانیه) تمام شد؛ بازه را دوباره امتحان کنید یا کوچک‌تر انتخاب کنید."
                    )
                page.wait_for_timeout(350)
                self.check(page, network)
                batch = chats.evaluate(rows)
                if not batch:
                    if empty_since is None:
                        empty_since=time.monotonic()
                        self.log("فهرست در حال رندر است؛ منتظر گفت‌وگوها می‌مانیم…")
                    grace = load_grace if len(observed) < 30 else (18.0 if len(observed) < 250 else 28.0)
                    if time.monotonic()-empty_since>=grace:
                        if enough_progress():
                            if empty_retries < 2 and last_verified_offset is not None:
                                empty_retries += 1
                                self.log("فهرست خالی ماند؛ بازگشت به آخرین موقعیت تأییدشده…")
                                chats.evaluate(scroll, arg={"mode":"seek", "target": last_verified_offset})
                                empty_since = None
                                page.wait_for_timeout(900)
                                continue
                            commit_preview(
                                "فهرست دیگر ردیفی نشان نداد؛ همان ردیف‌های جمع‌آوری‌شده در پیش‌نمایش قرار گرفت."
                            )
                            return
                        raise RuntimeError("ردیف قابل بررسی پس از انتظار در فهرست شخصی پیدا نشد.")
                    page.wait_for_timeout(500)
                    continue
                empty_since=None
                empty_retries=0
                current = {row["id"] for row in batch}
                if len(current) != len(batch):
                    raise RuntimeError("شناسه تکراری در فهرست رندرشده؛ دوباره فهرست را دریافت کنید.")
                if previous and not (current & previous):
                    # A virtual list may briefly render stale or disjoint rows.
                    # Never append them until a real previously observed anchor
                    # overlaps again. Re-read, then rewind and reduce the step.
                    for unused in range(2):
                        self.check(page,network)
                        page.wait_for_timeout(500)
                        batch=chats.evaluate(rows)
                        current={row["id"] for row in batch}
                        if len(current)!=len(batch):
                            raise RuntimeError("شناسه تکراری در فهرست رندرشده.")
                        if current & previous:break
                    if not (current & previous):
                        if last_verified_offset is None or recoveries>=3:
                            if enough_progress():
                                commit_preview(
                                    "پیوستگی فهرست قطع شد؛ پیش‌نمایش با ردیف‌های جمع‌آوری‌شده تا این نقطه ساخته شد."
                                )
                                return
                            raise RuntimeError("پیوستگی فهرست پس از بازخوانی قابل تأیید نیست؛ بازه را دوباره بررسی کنید.")
                        recoveries+=1
                        stride=max(.10,stride/2)
                        self.log("رندر فهرست پیوسته نبود؛ بازگشت به آخرین موقعیت تأییدشده و اسکرول کوتاه‌تر…")
                        chats.evaluate(scroll,arg={"mode":"seek","target":last_verified_offset})
                        boundary_since=None
                        continue
                count_before=len(observed)
                for row in batch:
                    old = anchors.get(row["id"])
                    if old is not None and abs(old["pos"]-row["pos"])>3:
                        raise RuntimeError("ترتیب گفت‌وگوها هنگام دریافت تغییر کرد. دوباره پیش‌نمایش بگیرید.")
                    if old is None:
                        if any(abs(row["pos"]-other["pos"])<=3 for other in anchors.values()):
                            raise RuntimeError("ترتیب فهرست تغییر کرد. هیچ گیرنده‌ای انتخاب نشد.")
                        anchors[row["id"]]=row
                    if row.get("eligible",True):
                        observed.setdefault(row["id"],row)
                if len(observed)>count_before:
                    recoveries=0
                measured=chats.evaluate(scroll,arg={"mode":"measure"})
                last_verified_offset=measured["after"] if measured is not None else None
                previous=current
                if len(observed) >= last:
                    break
                if step == 0 or step % 12 == 0 or (boundary_since is not None and len(observed)>count_before):
                    self.log(f"در حال خواندن فهرست شخصی: {len(observed)} ردیف بررسی شد.")
                # A stationary scroll position is not proof of the end. The
                # client can asynchronously render/fetch the next visible page.
                offset=chats.evaluate(scroll,arg={"mode":"advance","stride":stride})
                moved=offset is not None and offset["after"]>offset["before"]+0.5
                grew=len(observed)>count_before
                if moved or grew:
                    boundary_since=None
                if not moved:
                    if boundary_since is None:
                        boundary_since=time.monotonic()
                        self.log("انتهای بخش فعلی؛ منتظر بارگذاری ردیف‌های بعدی…")
                    if time.monotonic()-boundary_since>=load_grace:
                        self.log("پس از ۱۰ ثانیه انتظار در انتهای بخش، ردیف تازه‌ای ظاهر نشد.")
                        break
                    page.wait_for_timeout(500)
            else:
                if enough_progress():
                    commit_preview(
                        f"پس از {max_steps} گام اسکرول همهٔ بازه پر نشد ({len(observed)} ردیف جمع شد؛ هدف تا {last})؛ "
                        "پیش‌نمایش جزئی ساخته شد."
                    )
                    return
                raise RuntimeError(
                    f"پس از {max_steps} گام اسکرول، فقط {len(observed)} ردیف جمع شد (نیاز: تا شماره {last}). "
                    "بازه را دوباره دریافت کنید، یا «از/تا» را کوچک‌تر کنید."
                )
            commit_preview()
            if len(self.preview) >= last - first + 1:
                self.log("گیرندگان مورد انتظار را انتخاب کنید.")
        self.browser(action)

    def previous_statuses(self, content_hash):
        statuses={}
        for path in self.data_dir.glob("campaign_*.json"):
            state=read_json(path)
            if state.get("fingerprint")!=content_hash:continue
            for row in state.get("recipients",[]):
                status=row.get("status")
                if status in ("sending","unknown"):
                    statuses[row["id"]]="uncertain"
                elif status=="submitted" and row["id"] not in statuses:
                    statuses[row["id"]]="submitted"
        return statuses

    def previous_blocked(self, content_hash):
        return set(self.previous_statuses(content_hash))

    def prepare(self, payload):
        with self.mutex:
            if self.busy:
                raise ValueError("عملیات دیگری در حال اجراست.")
            if self.state and any(r["status"] in ("pending", "sending", "unknown") for r in self.state["recipients"]):
                raise ValueError("ابتدا عملیات قبلی را کامل یا متوقف و تعیین تکلیف کنید.")
            if payload.get("preview_token") != self.preview_token or not self.preview_token:
                raise ValueError("ابتدا پیش‌نمایش گیرندگان را دریافت کنید.")
            selected=payload.get("ids")
            imported=self.preview_source=="consent_csv"
            phone_list=self.preview_source=="phone_list"
            if (not isinstance(selected, list) or not selected
                or any(not isinstance(i, str) for i in selected)
                or len(set(selected)) != len(selected)):
                raise ValueError("گیرندگان باید متفاوت و از فهرست معتبر انتخاب شده باشند.")
            if imported and payload.get("consent_roster_reviewed") is not True:
                raise ValueError("فهرست رضایت و بررسی دستی هر پیام باید تأیید شود.")
            if phone_list and payload.get("phone_list_acknowledged") is not True:
                raise ValueError("هشدار مسئولیت لیست شماره را تأیید کنید.")
            if payload.get("reviewed_recipients") is not True:
                raise ValueError("گیرندگان مورد انتظار و پیام را قبل از شروع بررسی کنید.")
            allowed = {r["id"]: r for r in self.preview}
            if any(not isinstance(i, str) or i not in allowed for i in selected):
                raise ValueError("گیرنده خارج از فهرست پیش‌نمایش است.")
            # Keep original preview order, not list order after sending.
            blocked = self.blocked_ids()
            removed = sum(1 for i in selected if i in blocked)
            selected = [i for i in selected if i not in blocked]
            if removed:
                self.log(f"{removed} گیرنده مسدود از صف حذف شدند.")
            if not selected:
                raise ValueError("هیچ گیرندهٔ مجاز برای ارسال نیست (انتخاب‌ها مسدود هستند).")
            selected_set = set(selected)
            recipients = sorted((r for r in self.preview if r["id"] in selected_set), key=lambda r: r.get("rank", 0))
            if imported:
                for r in recipients:validate_consent(r)
            text = payload.get("message", "")
            if not isinstance(text, str):
                raise ValueError("حداکثر ۴۰۰۰ کاراکتر وارد کنید.")
            text = self.message_for_send(text.strip())
            if len(text) > 4000:
                raise ValueError("حداکثر ۴۰۰۰ کاراکتر وارد کنید.")
            selected_path = payload.get("media_path")
            selected_kind = payload.get("media_type") or "text"
            if selected_kind not in ("text", *MEDIA_EXTENSIONS):
                raise ValueError("نوع پیام نامعتبر است.")
            if selected_path and selected_kind == "text":
                raise ValueError("ابتدا نوع پیوست را انتخاب کنید.")
            if selected_kind != "text" and not selected_path and not payload.get("image"):
                raise ValueError("فایل رسانه را انتخاب کنید.")
            info = media_info(selected_path, selected_kind) if selected_path else None
            raw, extension, legacy_hash = check_image(payload.get("image")) if info is None else (None,None,None)
            media_hash = info["hash"] if info else legacy_hash
            if not text and media_hash is None:
                raise ValueError("متن یا فایل پیام را مشخص کنید.")
            content_hash = fingerprint(text, media_hash)
            history = self.previous_statuses(content_hash)
            submitted=[r for r in recipients if history.get(r["id"])=="submitted"]
            uncertain=[r for r in recipients if history.get(r["id"])=="uncertain"]
            repeat_id=payload.get("manual_repeat_id")
            manual_repeat=bool(repeat_id and len(recipients)==1 and len(submitted)==1 and
                               not uncertain and repeat_id==recipients[0]["id"])
            if repeat_id and not manual_repeat:
                raise ValueError("ارسال مجدد فقط برای یک گیرنده با سابقه ثبت‌شده و بررسی دستی مجاز است.")
            force_repeat=payload.get("force_repeat") is True
            if uncertain and not force_repeat:
                raise DuplicateRecipientsError(submitted,uncertain)
            if submitted and not manual_repeat and not force_repeat:
                raise DuplicateRecipientsError(submitted,uncertain)
            cid = datetime.now().strftime("%Y%m%d_%H%M%S_") + secrets.token_hex(4)
            media_path = None; media_type = "text"; media_name = None
            if info:
                media_folder = self.data_dir / ("media_" + cid)
                media_folder.mkdir()
                media_path = media_folder / info["name"]
                copy_media(info,media_path);media_type=info["kind"];media_name=info["name"]
            elif raw is not None:
                media_path = self.data_dir / ("media_" + cid + extension)
                media_path.write_bytes(raw);media_type="image";media_name=media_path.name
            if imported:
                source = "consent_csv"
            elif phone_list:
                source = "phone_list"
            elif self.preview_source == "personal_date_range":
                source = "personal_date_range"
            else:
                source = "personal"
            recipient_keys = ("id", "name", "rank")
            if imported:
                recipient_keys += ("consent_status", "consent_at", "consent_source")
            if phone_list:
                recipient_keys += ("phone", "first_name", "last_name", "peer_id", "shakhis")
            def _campaign_recipient(r):
                row = {k: r[k] for k in recipient_keys if k in r}
                row.setdefault("status", "pending")
                row.setdefault("error", None)
                return row
            self.state = {"id":cid, "fingerprint":content_hash, "message":text,
                          "media_type":media_type, "media_path":str(media_path) if media_path else None,
                          "media_hash":media_hash, "media_name":media_name,
                          "source":source,
                          "review_required":False,
                          "manual_repeat":manual_repeat,
                          "image_path":str(media_path) if media_type=="image" else None,
                          "image":media_type=="image", "created_at":now(), "paused":False, "pause_reason":None,
                          "recipients":[_campaign_recipient(r) for r in recipients]}
            self.save()
            self.preview_token = None
            self.preview=[]
            if manual_repeat:self.log("ارسال مجدد عمدی برای یک گیرنده ثبت شد.")
        self.begin("در حال ارسال", self.send)

    def _store_media(self, payload):
        text = payload.get("message", "")
        if not isinstance(text, str):
            raise ValueError("حداکثر ۴۰۰۰ کاراکتر وارد کنید.")
        text = self.message_for_send(text.strip())
        if len(text) > 4000:
            raise ValueError("حداکثر ۴۰۰۰ کاراکتر وارد کنید.")
        selected_path = payload.get("media_path")
        selected_kind = payload.get("media_type") or "text"
        if selected_kind not in ("text", *MEDIA_EXTENSIONS):
            raise ValueError("نوع پیام نامعتبر است.")
        if selected_path and selected_kind == "text":
            raise ValueError("ابتدا نوع پیوست را انتخاب کنید.")
        if selected_kind != "text" and not selected_path and not payload.get("image"):
            raise ValueError("فایل رسانه را انتخاب کنید.")
        info = media_info(selected_path, selected_kind) if selected_path else None
        raw, extension, legacy_hash = check_image(payload.get("image")) if info is None else (None, None, None)
        media_hash = info["hash"] if info else legacy_hash
        if not text and media_hash is None:
            raise ValueError("متن یا فایل پیام را مشخص کنید.")
        return text, info, raw, extension, media_hash

    def prepare_walk(self, payload):
        with self.mutex:
            if self.busy:
                raise ValueError("عملیات دیگری در حال اجراست.")
            if self._campaign_blocks_new_date_range_walk():
                raise ValueError("ابتدا عملیات قبلی را کامل یا متوقف و تعیین تکلیف کنید.")
            if payload.get("reviewed_recipients") is not True:
                raise ValueError("قبل از شروع ارسال به همه پیوی‌ها، پیام را بررسی کنید.")
            text, info, raw, extension, media_hash = self._store_media(payload)
            content_hash = fingerprint(text, media_hash)
            cid = datetime.now().strftime("%Y%m%d_%H%M%S_") + secrets.token_hex(4)
            media_path = None; media_type = "text"; media_name = None
            if info:
                media_folder = self.data_dir / ("media_" + cid)
                media_folder.mkdir()
                media_path = media_folder / info["name"]
                copy_media(info, media_path); media_type = info["kind"]; media_name = info["name"]
            elif raw is not None:
                media_path = self.data_dir / ("media_" + cid + extension)
                media_path.write_bytes(raw); media_type = "image"; media_name = media_path.name
            self.state = {"id": cid, "fingerprint": content_hash, "message": text,
                          "media_type": media_type, "media_path": str(media_path) if media_path else None,
                          "media_hash": media_hash, "media_name": media_name,
                          "source": "walk_personal", "review_required": False, "manual_repeat": False,
                          "image_path": str(media_path) if media_type == "image" else None,
                          "image": media_type == "image", "created_at": now(), "paused": False, "pause_reason": None,
                          "recipients": [], "walk_skipped": []}
            self.save()
            self.preview_token = None
            self.preview = []
        self.log("ارسال به همه گفتگوهای شخصی از بالای فهرست تا انتها آغاز شد.")
        self.begin("ارسال به همه پیوی‌ها", self.send_walk)

    def _campaign_blocks_new_date_range_walk(self) -> bool:
        state = self.state
        if not state:
            return False
        people = state.get("recipients") or []
        if any(r.get("status") in ("sending", "unknown") for r in people):
            return True
        if state.get("paused") and any(
            r.get("status") in ("pending", "sending", "unknown") for r in people
        ):
            return True
        src = state.get("source")
        if src not in ("walk_date_range", "walk_personal") and any(
            r.get("status") == "pending" for r in people
        ):
            return True
        return False

    def prepare_date_range_walk(self, payload):
        start_s = payload.get("date_range_start")
        end_s = payload.get("date_range_end")
        if not start_s and not end_s:
            raise ValueError("حداقل یکی از تاریخ شروع یا پایان لازم است.")
        start_d = end_d = None
        try:
            if start_s:
                start_d = date.fromisoformat(str(start_s))
            if end_s:
                end_d = date.fromisoformat(str(end_s))
        except ValueError as exc:
            raise ValueError("بازه تاریخ ذخیره‌شده نامعتبر است.") from exc
        if start_d is not None and end_d is not None and start_d > end_d:
            raise ValueError("تاریخ شروع نباید بعد از تاریخ پایان باشد.")
        with self.mutex:
            if self.busy:
                raise ValueError("عملیات دیگری در حال اجراست.")
            if self._campaign_blocks_new_date_range_walk():
                raise ValueError("ابتدا عملیات قبلی را کامل یا متوقف و تعیین تکلیف کنید.")
            if payload.get("reviewed_recipients") is not True:
                raise ValueError("قبل از ارسال، پیام را بررسی کنید.")
            text, info, raw, extension, media_hash = self._store_media(payload)
            content_hash = fingerprint(text, media_hash)
            cid = datetime.now().strftime("%Y%m%d_%H%M%S_") + secrets.token_hex(4)
            media_path = None
            media_type = "text"
            media_name = None
            if info:
                media_folder = self.data_dir / ("media_" + cid)
                media_folder.mkdir()
                media_path = media_folder / info["name"]
                copy_media(info, media_path)
                media_type = info["kind"]
                media_name = info["name"]
            elif raw is not None:
                media_path = self.data_dir / ("media_" + cid + extension)
                media_path.write_bytes(raw)
                media_type = "image"
                media_name = media_path.name
            self.state = {
                "id": cid,
                "fingerprint": content_hash,
                "message": text,
                "media_type": media_type,
                "media_path": str(media_path) if media_path else None,
                "media_hash": media_hash,
                "media_name": media_name,
                "source": "walk_date_range",
                "date_range_start": start_d.isoformat() if start_d else None,
                "date_range_end": end_d.isoformat() if end_d else None,
                "review_required": False,
                "manual_repeat": False,
                "image_path": str(media_path) if media_type == "image" else None,
                "image": media_type == "image",
                "created_at": now(),
                "paused": False,
                "pause_reason": None,
                "recipients": [],
                "walk_skipped": [],
            }
            self.save()
            self.preview_token = None
            self.preview = []
        self.log(
            "ارسال به پیوی‌هایی که آخرین پیامشان در بازه "
            f"{format_date_range_filter(start_d, end_d)} است (بدون پیش‌نمایش)…"
        )
        self.begin("ارسال بازه تاریخ", self.send_date_range_walk)

    def walk_report_text(self, failed=None, reason=None):
        people = (self.state or {}).get("recipients") or []
        submitted = [r for r in people if r.get("status") == "submitted"]
        last_ok = submitted[-1] if submitted else None
        problem = failed or next((r for r in people if r.get("status") in ("unknown", "sending")), None)
        report = {
            "ok_count": len(submitted),
            "last_ok_name": (last_ok or {}).get("name"),
            "last_ok_id": (last_ok or {}).get("id"),
            "last_ok_rank": (last_ok or {}).get("rank"),
            "failed_name": (problem or {}).get("name"),
            "failed_id": (problem or {}).get("id"),
            "failed_rank": (problem or {}).get("rank"),
            "reason": str(reason or "")[:400],
        }
        self.state["walk_report"] = report
        lines = [f"گزارش ارسال به پیوی‌ها: {len(submitted)} ارسال موفق."]
        if last_ok:
            lines.append(
                f"آخرین ارسال موفق: {last_ok.get('name')} (شناسه {last_ok.get('id')}"
                + (f"، ردیف {last_ok.get('rank')}" if last_ok.get("rank") else "")
                + ")."
            )
        else:
            lines.append("هنوز هیچ پیامی با موفقیت ارسال نشده بود.")
        if problem:
            lines.append(
                f"توقف روی: {problem.get('name')} (شناسه {problem.get('id')}"
                + (f"، ردیف {problem.get('rank')}" if problem.get("rank") else "")
                + ")."
            )
        if reason:
            lines.append("علت: " + str(reason)[:300])
        skipped = (self.state or {}).get("walk_skipped") or []
        if skipped:
            names = "، ".join(str(x.get("name") or x.get("id")) for x in skipped[:10])
            if len(skipped) > 10:
                names += f" … (+{len(skipped) - 10})"
            lines.append(f"{len(skipped)} مخاطب ارسال نشد: {names}.")
        return " ".join(lines)

    def _is_fatal_send_error(self, exc):
        text = str(exc)
        return any(marker in text for marker in ("توقف توسط کاربر", "HTTP 429", "هشدار ایتا:"))

    def _unreachable_reason_from_text(self, text: str) -> str | None:
        if not text:
            return None
        if DELETED_PEER_RE.search(text):
            return "حساب کاربری حذف شده"
        if NO_SEND_PEER_RE.search(text):
            return "امکان ارسال پیام به این گفتگو نیست"
        return None

    def _peer_send_block_reason(self, page, peer_id) -> str | None:
        try:
            code = page.evaluate(PEER_SEND_BLOCK_JS, str(peer_id))
        except Exception:
            return None
        return {
            "deleted": "حساب کاربری حذف شده",
            "restricted": "امکان ارسال پیام به این گفتگو نیست",
            "no_editor": "گفتگو قابل ارسال نیست (حساب حذف‌شده یا محدودیت ایتا)",
        }.get(code)

    def _raise_if_peer_blocked(self, page, peer_id, row_locator=None):
        if row_locator is not None:
            try:
                reason = self._unreachable_reason_from_text(row_locator.inner_text(timeout=2000))
                if reason:
                    raise RuntimeError(reason)
            except RuntimeError:
                raise
            except Exception:
                pass
        reason = self._peer_send_block_reason(page, peer_id)
        if reason:
            raise RuntimeError(reason)

    def _record_skip(self, person, exc):
        detail = str(exc)[:350]
        with self.mutex:
            person["status"] = "cancelled"
            person["error"] = f"ارسال نشد (رد خودکار): {detail}"
            if self.state.get("source") in ("walk_personal", "walk_date_range"):
                skips = self.state.setdefault("walk_skipped", [])
                skips.append(
                    {"id": person.get("id"), "name": person.get("name"), "error": detail[:200]}
                )
            self.save()
        self.log(
            f"{person.get('name') or person.get('id')}: ارسال نشد؛ رد شد و با مخاطب بعدی ادامه می‌دهیم. "
            + detail[:180]
        )

    def _log_skip_summary(self):
        skipped = [
            r
            for r in (self.state or {}).get("recipients", [])
            if r.get("status") == "cancelled"
            and str(r.get("error") or "").startswith("ارسال نشد (رد خودکار)")
        ]
        if not skipped:
            return
        names = "، ".join(r.get("name") or r.get("id") for r in skipped[:12])
        if len(skipped) > 12:
            names += f" … (+{len(skipped) - 12})"
        self.log(f"جمع‌بندی: {len(skipped)} نفر ارسال نشد — {names}")

    def _normalize_after_stop(self):
        if not self.state:
            return
        for person in self.state.get("recipients", []):
            if person.get("status") == "sending":
                person["status"] = "pending"
                person["error"] = "توقف توسط کاربر"

    def request_stop(self):
        self.stop_event.set()
        with self.mutex:
            if not self.state:
                return
            self._normalize_after_stop()
            self.state["paused"] = True
            self.state["pause_reason"] = "توقف توسط کاربر."
            self.save()
        self.log("درخواست توقف ثبت شد؛ پس از بستن مرحلهٔ جاری، «ادامه» یا «لغو باقیمانده» را بزنید.")

    def pause(self, message, failed=None):
        user_stop = "توقف توسط کاربر" in str(message)
        with self.mutex:
            if user_stop:
                self._normalize_after_stop()
            self.state["paused"] = True
            detail = str(message)[:400]
            if user_stop:
                detail = "توقف توسط کاربر."
            elif self.state.get("source") in ("walk_personal", "walk_date_range"):
                detail = self.walk_report_text(failed=failed, reason=message)[:800]
            self.state["pause_reason"] = detail
            self.save()
        self.log("توقف عملیات: " + detail)
        if self.state.get("source") in ("walk_personal", "walk_date_range"):
            report = self.state.get("walk_report") or {}
            if report.get("last_ok_name"):
                self.log(
                    f"تا اینجا {report.get('ok_count', 0)} نفر ارسال شد؛ "
                    f"آخرین موفق: {report['last_ok_name']} ({report.get('last_ok_id')})."
                )
            else:
                self.log("تا لحظه توقف هیچ ارسال موفقی ثبت نشده بود.")
            if report.get("failed_name"):
                self.log(f"مشکل از مخاطب «{report['failed_name']}» به بعد است.")

    def send(self):
        send_key = self.send_key
        if send_key not in ("Enter", "Control+Enter"):
            raise ValueError("کلید ارسال نامعتبر است.")
        self.log("کلید ارسال این حساب: " + send_key)
        def action(page, network):
            chats = self.personal(page, network)
            imported=self.state.get("source")=="consent_csv"
            phone_list=self.state.get("source")=="phone_list"
            if phone_list:
                self._phone_new_chat_ready = False
            for person in self.state["recipients"]:
                if person["status"] in ("submitted", "cancelled"):
                    continue
                if person["status"] != "pending":
                    self._record_skip(
                        person,
                        RuntimeError(
                            f"وضعیت «{person['status']}» — ارسال به این مخاطب انجام نشد؛ رد شد."
                        ),
                    )
                    try:
                        chats = self.ensure_personal_tab(page, network, wait_list=False)
                    except Exception:
                        pass
                    continue
                start = time.perf_counter()
                try:
                    self.check(page, network)
                    pid = person["id"]
                    rank=person.get("rank")
                    label=f"{person['name']}" + (f" · ردیف {rank}" if rank else "")
                    if phone_list:
                        chat = self.open_chat_for_phone_contact(page, network, person, chats)
                    else:
                        chat = self.resolve_chat_row(
                            page, network, chats, person, search_name=None,
                        )
                    if imported:
                        validate_consent(person)
                        actual=chat.locator(".peer-title").first.inner_text(timeout=3000)
                        if norm(actual)!=norm(person["name"]):
                            raise RuntimeError("نام مخاطب در ایتا با فهرست رضایت یکسان نیست؛ فهرست را بررسی کنید.")
                    self.deliver_open_chat(page, network, person, send_key, chat, chats=chats)
                    self.log(f"{person['name']}: ثبت ارسال در رابط کاربری، {time.perf_counter()-start:.2f} ثانیه")
                    if phone_list:
                        self._ensure_phone_list_add_screen(page, network)
                except Exception as exc:
                    if self._is_fatal_send_error(exc):
                        raise
                    self._record_skip(person, exc)
                    if phone_list:
                        try:
                            self._ensure_phone_list_add_screen(page, network)
                        except Exception as nav_exc:
                            self.log("بازگشت به صفحه افزودن مخاطب: " + str(nav_exc)[:120])
                    else:
                        chats = self.ensure_personal_tab(page, network, wait_list=False)
                    continue
            with self.mutex:
                self.state["paused"] = False
                self.state["pause_reason"] = None
                self.save()
            self._log_skip_summary()
            self.log("عملیات به پایان رسید.")
        try:
            self.browser(action)
        except Exception as exc:
            self.pause(exc)

    def send_channel_subscribers(self):
        send_key = self.send_key
        if send_key not in ("Enter", "Control+Enter"):
            raise ValueError("کلید ارسال نامعتبر است.")
        self.log("کلید ارسال این حساب: " + send_key)

        def action(page, network):
            self.ensure_admin_tab(page, network)
            self._channel_subscribers_channel = None
            done_ids = {
                r["id"]
                for r in (self.state or {}).get("recipients", [])
                if r.get("status") == "submitted"
            }
            processed = 0
            sent = 0
            skipped = 0
            channels = list((self.state or {}).get("channel_targets") or [])
            if not channels:
                raise RuntimeError("کانالی برای ارسال انتخاب نشده است.")
            global_seen = set(done_ids)

            for ch in channels:
                self.check(page, network)
                self.log(f"شروع مشترکین کانال «{ch['name']}»…")
                for person in self._iter_channel_subscribers(page, network, ch["id"], ch["name"]):
                    self.check(page, network)
                    uid = person["id"]
                    if uid in global_seen:
                        continue
                    global_seen.add(uid)
                    processed += 1
                    pre = self._subscriber_skip_before_send(person)
                    if pre:
                        skipped += 1
                        self._remember_channel_recipient(person, "cancelled", pre)
                        self.log(f"{person['name']}: رد شد ({pre})")
                        continue
                    start = time.perf_counter()
                    try:
                        self._open_channel_member_pv(page, network, person)
                        post = self._subscriber_skip_after_pv_open(page, network, person)
                        if post:
                            skipped += 1
                            self._remember_channel_recipient(person, "cancelled", post)
                            self.log(f"{person['name']}: رد شد ({post})")
                            self._channel_after_pv(page, network, ch["id"])
                            continue
                        editor = self._wait_chat_editor_for_peer(page, network, uid, timeout_s=12)
                        if not editor:
                            raise RuntimeError("کادر پیام گفتگوی خصوصی بعد از «ارسال پیام» دیده نشد.")
                        chat = page.locator(
                            f"#column-center .chat-info[data-peer-id='{uid}'], "
                            f"#column-center a.chatlist-chat[data-peer-id='{uid}']"
                        )
                        person["status"] = "pending"
                        self.deliver_open_chat(page, network, person, send_key, chat, chats=None)
                        sent += 1
                        self._remember_channel_recipient(person, "submitted")
                        self.log(
                            f"{person['name']}: ثبت ارسال، {time.perf_counter() - start:.2f} ثانیه"
                        )
                        self._channel_after_pv(page, network, ch["id"])
                    except Exception as exc:
                        if self._is_fatal_send_error(exc):
                            raise
                        skipped += 1
                        self._remember_channel_recipient(person, "cancelled", str(exc)[:200])
                        self.log(f"{person['name']}: رد شد ({str(exc)[:120]})")
                        self._channel_after_pv(page, network, ch["id"])
                        continue
                self.log(f"پایان کانال «{ch['name']}».")

            with self.mutex:
                self.state["paused"] = False
                self.state["pause_reason"] = None
                self.save()
            self.log(
                f"ارسال کانال تمام شد: {sent} ارسال، {skipped} رد/ردشده، {processed} مشترک بررسی‌شده."
            )

        try:
            self.browser(action)
        except Exception as exc:
            self.pause(exc)

    def _nudge_personal_dialogs_load_more(self, page, chats):
        """وقتی اسکرول به انتهای ردیف‌های بارگذاری‌شده رسید، بارگذاری قدیمی‌ترها را در ایتا وب تحریک کن."""
        try:
            chats.evaluate(CHAT_LIST_SCROLL_JS, arg={"mode": "bottom"})
        except Exception:
            pass
        try:
            return page.evaluate(
                """() => {
                    const tried = [];
                    try {
                        if (typeof appDialogsManager !== 'undefined' && appDialogsManager.loadMoreDialogs) {
                            appDialogsManager.loadMoreDialogs();
                            tried.push('loadMoreDialogs');
                        }
                    } catch (e) {}
                    try {
                        if (typeof appDialogsManager !== 'undefined' && appDialogsManager.loadDialogs) {
                            appDialogsManager.loadDialogs();
                            tried.push('loadDialogs');
                        }
                    } catch (e) {}
                    const ul = document.querySelector('ul[aria-label="Chats: شخصی"]');
                    let e = ul, scroller = null;
                    while (e && e !== document.documentElement) {
                        if (e.clientHeight > 0 && /auto|scroll|overlay/.test(getComputedStyle(e).overflowY)) {
                            scroller = e;
                            if (e.scrollHeight > e.clientHeight + 1) break;
                        }
                        e = e.parentElement;
                    }
                    return {
                        tried,
                        rows: ul ? ul.querySelectorAll('a.chatlist-chat[data-peer-id]').length : 0,
                        scrollHeight: scroller ? scroller.scrollHeight : 0,
                        clientHeight: scroller ? scroller.clientHeight : 0,
                    };
                }"""
            )
        except Exception:
            return None

    def _personal_list_diagnostics(self, page, chats):
        try:
            return page.evaluate(
                """() => {
                    const ul = document.querySelector('ul[aria-label="Chats: شخصی"]');
                    let e = ul, sc = null;
                    while (e && e !== document.documentElement) {
                        if (e.clientHeight > 0 && /auto|scroll|overlay/.test(getComputedStyle(e).overflowY)) {
                            sc = e;
                            if (e.scrollHeight > e.clientHeight + 1) break;
                        }
                        e = e.parentElement;
                    }
                    const rows = ul ? [...ul.querySelectorAll('a.chatlist-chat[data-peer-id]')] : [];
                    const timeOf = (el) => (el.querySelector('.dialog-title-details .message-time .i18n, .message-time')?.innerText || '').trim();
                    return {
                        loadedRows: rows.length,
                        scrollHeight: sc ? sc.scrollHeight : 0,
                        clientHeight: sc ? sc.clientHeight : 0,
                        scrollTop: sc ? sc.scrollTop : 0,
                        firstTime: rows.length ? timeOf(rows[0]) : '',
                        lastTime: rows.length ? timeOf(rows[rows.length - 1]) : '',
                        hasLoadMore: typeof appDialogsManager !== 'undefined'
                            && !!(appDialogsManager.loadMoreDialogs || appDialogsManager.loadDialogs),
                        skeletons: ul ? ul.querySelectorAll('[class*="skeleton"], [class*="placeholder"], .is-loading').length : 0,
                    };
                }"""
            )
        except Exception:
            return {}

    def send_walk(self):
        send_key = self.send_key
        if send_key not in ("Enter", "Control+Enter"):
            raise ValueError("کلید ارسال نامعتبر است.")
        self.log("کلید ارسال این حساب: " + send_key)
        def action(page, network):
            self.personal(page, network)
            history = self.previous_statuses(self.state.get("fingerprint"))
            skip = {r["id"] for r in self.state["recipients"] if r["status"] in ("submitted", "cancelled")}
            skip.update(pid for pid, st in history.items() if st in ("submitted", "uncertain"))
            blocked_now = self.blocked_ids()
            skip.update(blocked_now)
            history_skip = len(skip)
            if history_skip:
                self.log(f"طبق سابقه و مسدودی، {history_skip} گفتگو رد می‌شود.")
            if blocked_now:
                self.log(f"{len(blocked_now)} مخاطب در لیست مسدودی برنامه است.")
            chats = self.ensure_personal_tab(page, network)
            idle_since = None
            sent_here = 0
            while True:
                self.check(page, network)
                chats = self.ensure_personal_tab(page, network, wait_list=False)
                batch = chats.evaluate(LIST_ROWS_JS) or []
                nxt = next((row for row in batch if row.get("eligible") and row["id"] not in skip), None)
                if nxt:
                    idle_since = None
                    person = {"id": nxt["id"], "name": nxt["name"], "rank": sent_here + 1 + len(skip),
                              "status": "pending", "error": None}
                    with self.mutex:
                        existing = next((r for r in self.state["recipients"] if r["id"] == person["id"]), None)
                        if existing:
                            if existing["status"] != "pending":
                                skip.add(person["id"])
                                continue
                            person = existing
                        else:
                            self.state["recipients"].append(person)
                            self.save()
                    try:
                        chat = self.resolve_chat_row(
                            page, network, chats, person, search_name=None,
                        )
                        self.log(f"ارسال به {person['name']} (شناسه {person['id']})…")
                        self.deliver_open_chat(page, network, person, send_key, chat, chats=chats)
                        skip.add(person["id"])
                        sent_here += 1
                        with self.mutex:
                            self.walk_report_text()
                            self.save()
                        self.log(
                            f"{person['name']}: ارسال شد ({sent_here} نفر تا اینجا). "
                            f"آخرین موفق: {person['name']} · شناسه {person['id']}."
                        )
                    except Exception as exc:
                        if self._is_fatal_send_error(exc):
                            raise
                        self._record_skip(person, exc)
                        skip.add(person["id"])
                        chats = self.ensure_personal_tab(page, network, wait_list=False)
                        continue
                    page.wait_for_timeout(180)
                    continue
                offset = chats.evaluate(CHAT_LIST_SCROLL_JS, arg={"mode": "advance", "stride": 0.75})
                moved = offset is not None and offset["after"] > offset["before"] + 0.5
                if moved:
                    idle_since = None
                    page.wait_for_timeout(180)
                    continue
                # به انتهای بخش بارگذاری‌شده رسیدیم: بدون تعویض تب و بدون پرش اسکرول،
                # بارگذاری قدیمی‌ترها را تحریک می‌کنیم تا یا ردیف تازه بیاید یا کاربر توقف بزند.
                if idle_since is None:
                    idle_since = time.monotonic()
                    info = self._nudge_personal_dialogs_load_more(page, chats)
                    self.log(
                        "انتهای بخش فعلی فهرست؛ تلاش برای بارگذاری گفتگوهای قدیمی‌تر… "
                        + json.dumps(info or {}, ensure_ascii=False)
                    )
                waited = time.monotonic() - idle_since
                if int(waited) > 0 and int(waited) % 10 == 0:
                    diag = self._personal_list_diagnostics(page, chats)
                    self.log("در انتظار بارگذاری گفتگوهای قدیمی‌تر… " + json.dumps(diag or {}, ensure_ascii=False))
                    self._nudge_personal_dialogs_load_more(page, chats)
                page.wait_for_timeout(400)
                continue
        try:
            self.browser(action)
        except Exception as exc:
            self.pause(exc)

    def _for_each_date_range_personal(
        self,
        page,
        network,
        *,
        start_d: date | None,
        end_d: date | None,
        skip: set,
        range_label: str,
        on_in_range,
        mutates_list: bool = True,
    ) -> int:
        """اسکن سریع فهرست شخصی فقط از روی برچسب ردیف؛ هرگز چت باز نمی‌کند."""
        today_ref = datetime.now().astimezone().date()
        try:
            import jdatetime as jdt
            to_jalali = lambda d: jdt.date.fromgregorian(date=d)
            ref_year = to_jalali(today_ref).year
        except ImportError:
            to_jalali = lambda d: None
            ref_year = today_ref.year - 621
        start_ymd = (
            [to_jalali(start_d).year, to_jalali(start_d).month, to_jalali(start_d).day]
            if start_d and to_jalali(start_d) else None
        )
        end_ymd = (
            [to_jalali(end_d).year, to_jalali(end_d).month, to_jalali(end_d).day]
            if end_d and to_jalali(end_d) else None
        )

        chats = self.ensure_personal_tab(page, network, wait_list=False)
        if getattr(self, "_last_browser_reused", False):
            self.log("از همان جای فعلی فهرست شخصی (اسکرول‌شده در مرورگر باز) ادامه می‌دهیم.")
        else:
            self._personal_chat_list_scroll_top(page, chats, hard=True)
        try:
            page.evaluate("(ids) => { window.__eitaaSkip = new Set(ids); }", list(skip))
        except Exception:
            pass
        self.log(f"پیمایش سریع فهرست برای بازه {range_label} (فقط از روی ردیف‌ها، بدون باز کردن چت)…")

        handled = 0
        unknown_logged = 0
        bottom_since = None
        total_steps = 0
        list_scroll = None
        personal_misses = 0
        while True:
            self.check(page, network)
            if mutates_list and list_scroll is not None:
                chats = self._rejoin_personal_list(page, network, list_scroll)
            res = page.evaluate(
                PERSONAL_DATE_SCAN_JS,
                {
                    "start": start_ymd,
                    "end": end_ymd,
                    "refYear": ref_year,
                    "filterId": PERSONAL_FILTER_ID,
                    "maxSteps": 250,
                    "limit": 1 if mutates_list else 60,
                    "stride": 1.1,
                    "keepScroll": list_scroll if mutates_list and list_scroll else 0,
                },
            ) or {}
            if res.get("needPersonal"):
                personal_misses += 1
                if personal_misses > 8:
                    raise RuntimeError("تب شخصی بعد از ارسال دوباره فعال نشد.")
                chats = self._rejoin_personal_list(page, network, list_scroll)
                page.wait_for_timeout(220)
                continue
            personal_misses = 0
            if res.get("error"):
                raise RuntimeError("فهرست شخصی ایتا در دسترس نیست: " + str(res["error"]))
            if res.get("after") is not None:
                list_scroll = res.get("after")
            total_steps += int(res.get("steps") or 0)
            rows = res.get("rows") or []
            for row in rows:
                skip.add(row["id"])
                try:
                    page.evaluate(
                        "(id) => window.__eitaaSkip && window.__eitaaSkip.add(String(id))",
                        row["id"],
                    )
                except Exception:
                    pass
                kind = classify_row_date_for_range(row, start_d, end_d, today_ref)
                if kind == "unknown":
                    # برچسب ناخوانا: بدون باز کردن چت رد می‌شود تا سرعت حفظ شود.
                    if unknown_logged < 5:
                        unknown_logged += 1
                        self.log(
                            "برچسب تاریخ ناشناخته رد شد: "
                            f"{row.get('name') or row.get('id')}={row.get('rowTime') or '—'}"
                        )
                    continue
                if kind != "in_range":
                    continue
                if mutates_list:
                    chats = self._rejoin_personal_list(page, network, list_scroll)
                else:
                    chats = self.ensure_personal_tab(page, network, wait_list=False)
                on_in_range(row, chats)
                if mutates_list:
                    # ارسال، فهرست را به تب «همه» و بالای لیست برمی‌گرداند؛ همان جایگاه حفظ شود.
                    chats = self._rejoin_personal_list(page, network, list_scroll)
                handled += 1
                bottom_since = None
            if res.get("reachedOlder"):
                self.log(f"به تاریخ «از» رسیدیم؛ پایان ({total_steps} گام اسکرول، {handled} در بازه).")
                break
            if res.get("bottom") or res.get("waiting") or (not rows and not (res.get("steps") or 0)):
                # بدون تعویض تب و بدون پرش اسکرول؛ فقط بارگذاری قدیمی‌ترها را تحریک و صبر می‌کنیم.
                if bottom_since is None:
                    bottom_since = time.monotonic()
                    info = self._nudge_personal_dialogs_load_more(page, chats)
                    self.log(
                        "انتهای بخش فعلی فهرست؛ تلاش برای بارگذاری قدیمی‌ترها… "
                        + json.dumps(info or {}, ensure_ascii=False)
                    )
                waited = time.monotonic() - bottom_since
                if int(waited) > 0 and int(waited) % 10 == 0:
                    diag = self._personal_list_diagnostics(page, chats)
                    self.log("در انتظار بارگذاری گفتگوهای قدیمی‌تر… " + json.dumps(diag or {}, ensure_ascii=False))
                    self._nudge_personal_dialogs_load_more(page, chats)
                page.wait_for_timeout(400)
                continue
            bottom_since = None
        if handled == 0:
            sample = [
                (r.get("name"), r.get("rowTime"))
                for r in (chats.evaluate(LIST_ROWS_JS) or [])[:6]
                if r.get("eligible")
            ]
            if sample:
                self.log(
                    "نمونه تاریخ ردیف‌های فهرست (نام، تاریخ): "
                    + " · ".join(f"{n or '?'}={t or '—'}" for n, t in sample)
                )
        return handled

    def send_date_range_walk(self):
        send_key = self.send_key
        if send_key not in ("Enter", "Control+Enter"):
            raise ValueError("کلید ارسال نامعتبر است.")
        start_s = self.state.get("date_range_start")
        end_s = self.state.get("date_range_end")
        start_d = date.fromisoformat(start_s) if start_s else None
        end_d = date.fromisoformat(end_s) if end_s else None
        self.log(
            "کلید ارسال: "
            + send_key
            + f" · بازه {format_date_range_filter(start_d, end_d)}"
        )

        def action(page, network):
            self.personal(page, network)
            prior_same_text = self.previous_statuses(self.state.get("fingerprint"))
            skip = {r["id"] for r in self.state["recipients"] if r["status"] in ("submitted", "cancelled")}
            skip.update(self.blocked_ids())
            blocked_n = len(self.blocked_ids())
            if prior_same_text:
                self.log(
                    f"{len(prior_same_text)} گفتگو با همین متن در کمپین‌های قبل ارسال شده؛ "
                    f"برای ارسال بازهٔ تاریخ دوباره به آن‌ها هم پیام می‌رود."
                )
            if blocked_n:
                self.log(f"{blocked_n} مخاطب مسدود در برنامه رد می‌شوند.")
            range_label = format_date_range_filter(start_d, end_d)
            sent_here = 0

            def on_in_range(row, chats):
                nonlocal sent_here
                person = {
                    "id": row["id"],
                    "name": row.get("name") or row["id"],
                    "rank": sent_here + 1,
                    "status": "pending",
                    "error": None,
                }
                with self.mutex:
                    existing = next(
                        (r for r in self.state["recipients"] if r["id"] == person["id"]), None
                    )
                    if existing:
                        if existing["status"] != "pending":
                            return
                        person = existing
                    else:
                        self.state["recipients"].append(person)
                        self.save()
                try:
                    chat = self.resolve_chat_row(page, network, chats, person, search_name=None)
                    self.log(
                        f"ارسال به {person['name']} (زمان فهرست: {row.get('rowTime', '')})…"
                    )
                    self.deliver_open_chat(page, network, person, send_key, chat, chats=chats)
                    sent_here += 1
                    with self.mutex:
                        self.walk_report_text()
                        self.save()
                    self.log(f"{person['name']}: ارسال شد ({sent_here} نفر در بازه).")
                except Exception as exc:
                    if self._is_fatal_send_error(exc):
                        raise
                    self._record_skip(person, exc)
                page.wait_for_timeout(180)

            found = self._for_each_date_range_personal(
                page,
                network,
                start_d=start_d,
                end_d=end_d,
                skip=skip,
                range_label=range_label,
                on_in_range=on_in_range,
            )
            with self.mutex:
                self.state["paused"] = False
                self.state["pause_reason"] = None
                summary = self.walk_report_text()
                self.save()
            if sent_here == 0:
                self.log(f"در فهرست، گفتگویی در بازه {range_label} پیدا نشد یا ارسال ممکن نشد.")
            self.log(f"ارسال بازه تاریخ تمام شد. {sent_here} پیام ارسال شد (برخورد با {found} در بازه).")
            self.log(summary)
            self._log_skip_summary()

        try:
            self.browser(action)
        except Exception as exc:
            self.pause(exc)

    def _nudge_chat_list(self, page, chats, exclude_id):
        """Open another chat briefly so the next click on the target can stick."""
        rows = chats.evaluate(LIST_ROWS_JS) or []
        other = next((row for row in rows if row.get("eligible") and row.get("id") != exclude_id), None)
        if not other:
            return
        loc = chats.locator(f'a.chatlist-chat[data-peer-id="{other["id"]}"]')
        if loc.count() < 1:
            return
        try:
            loc.first.click(timeout=2000, force=True)
            page.wait_for_timeout(220)
        except Exception:
            pass

    def _pv_editor_locator(self, page, peer_id: str):
        pid = str(peer_id)
        center = page.locator(
            f"#column-center div.input-message-input[role='textbox'][data-peer-id='{pid}']"
            f":not(.input-field-input-fake)"
        )
        if center.count() >= 1:
            return center.first
        return page.locator(
            f"div.input-message-input[role='textbox'][data-peer-id='{pid}']"
            f":not(.input-field-input-fake)"
        ).first

    def _wait_chat_editor_for_peer(self, page, network, peer_id: str, *, timeout_s: float = 14):
        pid = str(peer_id)
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            self.check(page, network)
            editor = self._pv_editor_locator(page, pid)
            try:
                if editor.count() >= 1 and editor.is_visible():
                    return editor
            except Exception:
                pass
            page.wait_for_timeout(200)
        return None

    def _activate_phone_list_chat(self, page, network, peer_id: str, row=None):
        pid = str(peer_id)
        row = row or self._phone_list_chat_row(page, pid)
        last_error = "کادر پیام دیده نشد."
        for attempt in range(5):
            self.check(page, network)
            self.close_media_dialog(page)
            target = row if row and row.count() >= 1 else self._phone_list_chat_row(page, pid)
            try:
                if target.count() >= 1:
                    target.first.scroll_into_view_if_needed(timeout=3000)
                    target.first.click(timeout=5000, force=True)
                else:
                    page.evaluate(
                        """(id) => {
                            const row = document.querySelector(
                                `.new-chat a.chatlist-chat[data-peer-id="${id}"], `
                                + `a.chatlist-chat[data-peer-id="${id}"]`
                            );
                            if (row) row.click();
                        }""",
                        pid,
                    )
            except Exception as exc:
                last_error = str(exc)
            page.wait_for_timeout(550)
            editor = self._wait_chat_editor_for_peer(page, network, pid, timeout_s=6)
            if editor:
                self.log(f"گفتگوی خصوصی باز شد (شناسه {pid}).")
                return editor
            blocked = self._peer_send_block_reason(page, pid)
            if blocked:
                raise RuntimeError(blocked)
            page.wait_for_timeout(300)
        blocked = self._peer_send_block_reason(page, pid)
        if blocked:
            raise RuntimeError(blocked)
        raise RuntimeError(
            f"گفتگو باز نشد؛ کادر پیام برای شناسه {pid} آماده نشد. {last_error[:160]}"
        )

    def ensure_chat_editor(self, page, network, person, chat, chats=None):
        if (self.state or {}).get("source") == "channel_subscribers":
            pid = str(person["id"])
            editor = self._pv_editor_locator(page, pid)
            try:
                editor.wait_for(state="visible", timeout=10000)
                return editor
            except Exception as exc:
                raise RuntimeError(f"کادر پیام برای مشترک {pid} دیده نشد: {exc}") from exc
        if (self.state or {}).get("source") == "phone_list":
            pid = str(person.get("peer_id") or person["id"])
            person = dict(person, id=pid)
            if chat is None or chat.count() == 0:
                chat = self._phone_list_chat_row(page, pid)
        pid = person["id"]
        selector = f'div.input-message-input[role="textbox"][data-peer-id="{pid}"]:not(.input-field-input-fake)'
        last_error = "کادر پیام دیده نشد."
        current_chat = chat
        try:
            self._raise_if_peer_blocked(page, pid, current_chat if current_chat and current_chat.count() else None)
        except RuntimeError:
            raise
        except Exception:
            pass
        for attempt in range(3):
            self.check(page, network)
            self.close_media_dialog(page)
            # Escape در بازهٔ تاریخ تب را از «شخصی» به «همه» برمی‌گرداند و اسکرول از نو شروع می‌شود.
            if (self.state or {}).get("source") != "walk_date_range":
                try:
                    page.keyboard.press("Escape")
                except Exception:
                    pass
            page.wait_for_timeout(60 if attempt else 0)
            try:
                current_chat.click(timeout=3500, force=True)
            except Exception:
                try:
                    current_chat.evaluate("el => el.click()")
                except Exception as exc:
                    last_error = str(exc)
            page.wait_for_timeout(220)
            blocked = self._peer_send_block_reason(page, pid)
            if blocked:
                raise RuntimeError(blocked)
            wait_ms = 4500 if attempt else 3500
            editor = page.locator(selector)
            try:
                editor.wait_for(state="visible", timeout=wait_ms)
                if editor.count() == 1:
                    return editor
                last_error = "کادر واقعی پیام یکتا نیست."
            except Exception as exc:
                last_error = str(exc)
                blocked = self._peer_send_block_reason(page, pid)
                if blocked:
                    raise RuntimeError(blocked) from exc
            if attempt == 1 and chats is not None:
                self.log(f"{person.get('name')}: گفتگو باز نشد؛ یک گفتگوی دیگر باز می‌شود و دوباره تلاش می‌شود…")
                self._nudge_chat_list(page, chats, pid)
            if attempt >= 2 and chats is not None:
                current_chat = self.resolve_chat_row(page, network, chats, person, search_name=None)
            elif attempt >= 2:
                current_chat = page.locator(f'a.chatlist-chat[data-peer-id="{pid}"]').first
        raise RuntimeError(f"گفتگو باز نشد؛ کادر پیام برای شناسه {pid} آماده نشد. {last_error[:200]}")

    def deliver_open_chat(self, page, network, person, send_key, chat, chats=None):
        pid = person["id"]
        editor = self.ensure_chat_editor(page, network, person, chat, chats)
        draft = norm(editor.inner_text(timeout=3000))
        if draft:
            self.write_editor(page, editor, "", network)
            self.log(f"{person['name']}: پیش‌نویس قبلی پاک شد.")
        with self.mutex:
            person["status"] = "sending"
            person["attempted_at"] = now()
            self.save()
        if attachment_path(self.state):
            self.auto_media(page, network, person, editor, send_key)
            self.dismiss_compose_menus(page)
        elif self.state.get("review_required"):
            self.guided_text(page, network, person, editor)
        else:
            self.write_editor(page, editor, self.state["message"], network)
            self.check(page, network)
            how = self.submit_composer_text(page, editor, send_key, network)
            self.log("ارسال متن: " + ("دکمه ارسال" if how != "key" else "کلید " + send_key))
        with self.mutex:
            person["status"] = "submitted"
            person["submitted_at"] = now()
            person["error"] = None
            self.save()

    def _fail_person(self, page, network, person, exc):
        with self.mutex:
            person["status"] = "pending"
            person["error"] = str(exc)[:400]
        self.pause(exc, failed=person)
        self.log(
            f"{person.get('name') or person.get('id')}: ارسال نشد (ثبت خودکار). "
            "برای همان پیام «ادامه پس از رفع مشکل»؛ برای پیام تازه «لغو باقیمانده»."
        )
        if not self.stop_event.is_set() and not page.is_closed():
            self.log("مرورگر برای بررسی، حداکثر ۱۵ ثانیه باز می‌ماند؛ برای بستن، توقف را بزنید.")
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline and not self.stop_event.is_set() and not page.is_closed():
                page.wait_for_timeout(250)

    def _channel_edit_scrollable(self, page):
        panel = page.locator(CHANNEL_EDIT_SCROLL).filter(
            has=page.locator(".sidebar-left-section-container, label:has-text('نام کانال')")
        )
        if panel.count() == 0:
            panel = page.locator(CHANNEL_EDIT_SCROLL)
        if panel.count() == 0:
            raise RuntimeError("فرم ویرایش کانال (scrollable) باز نشد.")
        return panel.last

    def _click_channel_subscribers_entry(self, page):
        """Open subscribers list from channel edit (.sidebar-left-section rows)."""
        try:
            edit = self._channel_edit_scrollable(page)
            edit.wait_for(state="visible", timeout=15000)
        except Exception:
            edit = page.locator(CHANNEL_EDIT_SCROLL).last
            edit.wait_for(state="visible", timeout=12000)
        subs = edit.locator("div.row.row-clickable").filter(
            has=edit.locator(".row-title .i18n", has_text=re.compile(r"مشترکین", re.I))
        )
        if subs.count() == 0:
            subs = edit.locator('div.row.row-clickable:has([data-icon="newgroup"])')
        if subs.count() == 0:
            subs = page.locator("div.row.row-clickable").filter(
                has_text=re.compile(r"مشترکین", re.I)
            )
        if subs.count() >= 1:
            subs.first.wait_for(state="visible", timeout=12000)
            subs.first.scroll_into_view_if_needed(timeout=5000)
            try:
                subs.first.click(timeout=6000)
            except Exception:
                subs.first.click(timeout=6000, force=True)
            return True
        return self._click_sidebar_row(page, r"^\\s*مشترکین\\s*$")

    def _click_sidebar_row(self, page, pattern, flags="i"):
        """Click a settings row (e.g. مشترکین) in the right channel edit sidebar."""
        clicked = page.evaluate(
            """(args) => {
                const re = new RegExp(args.pattern, args.flags || 'i');
                const vis = (el) => {
                    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
                    return r.width > 8 && r.height > 8 && s.display !== 'none' && s.visibility !== 'hidden';
                };
                const roots = [...document.querySelectorAll(
                    '.scrollable.scrollable-y, .sidebar-left-section-container, .sidebar-left-section-content,'
                    + '.sidebar-slider, .sidebar-content, .profile-content, .profile-sliding, .edit-peer-sidebar'
                )].filter(vis);
                const scrollable = roots.filter(r => r.classList && r.classList.contains('scrollable-y'));
                const root = (scrollable.length ? scrollable[scrollable.length - 1] : null)
                    || (roots.length ? roots[roots.length - 1] : null);
                if (!root) return false;
                const pickText = (row) => {
                    const i18n = row.querySelector('.row-title .i18n');
                    if (i18n) return (i18n.innerText || i18n.textContent || '').replace(/\\s+/g, ' ').trim();
                    const title = row.querySelector('.row-title');
                    return ((title && (title.innerText || title.textContent)) || row.innerText || '')
                        .replace(/\\s+/g, ' ').trim();
                };
                const fire = (el) => {
                    if (!vis(el)) return false;
                    el.scrollIntoView({block: 'nearest', inline: 'nearest', behavior: 'instant'});
                    el.click();
                    return true;
                };
                for (const row of root.querySelectorAll('.row-clickable, .row.row-clickable, div.row.rp')) {
                    const text = pickText(row);
                    if (!text || text.length > 160) continue;
                    if (re.test(text) && fire(row)) return true;
                }
                for (const title of root.querySelectorAll('.row-title')) {
                    const text = (title.innerText || title.textContent || '').replace(/\\s+/g, ' ').trim();
                    if (!text || text.length > 80 || !re.test(text)) continue;
                    const row = title.closest('.row-clickable, .row.row-clickable, div.row.rp');
                    if (row && fire(row)) return true;
                }
                return false;
            }""",
            {"pattern": pattern, "flags": flags},
        )
        if clicked:
            return True
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            page.wait_for_timeout(280)
            if page.evaluate(
                """(args) => {
                    const re = new RegExp(args.pattern, args.flags || 'i');
                    const vis = (el) => {
                        const r = el.getBoundingClientRect(), s = getComputedStyle(el);
                        return r.width > 8 && r.height > 8 && s.display !== 'none';
                    };
                    const roots = [...document.querySelectorAll(
                        '.scrollable.scrollable-y, .sidebar-left-section-content, .sidebar-slider, .sidebar-content'
                    )].filter(vis);
                    const root = roots.length ? roots[roots.length - 1] : null;
                    if (!root) return false;
                    for (const row of root.querySelectorAll('.row.row-clickable, .row-clickable')) {
                        const i18n = row.querySelector('.row-title .i18n');
                        const text = ((i18n && i18n.innerText) || row.querySelector('.row-title')?.innerText || '')
                            .replace(/\\s+/g, ' ').trim();
                        if (text && re.test(text) && vis(row)) { row.scrollIntoView({block: 'center'}); row.click(); return true; }
                    }
                    return false;
                }""",
                {"pattern": pattern, "flags": flags},
            ):
                return True
        return False

    def _click_by_text(self, page, pattern, *, scope=None, flags="i"):
        return page.evaluate(
            """(args) => {
                const re = new RegExp(args.pattern, args.flags || 'i');
                const root = args.scope ? document.querySelector(args.scope) : document.body;
                if (!root) return false;
                const tags = 'button,a,[role="button"],.btn,.menu-item,.btn-menu-item,.ripple-container';
                for (const el of root.querySelectorAll(tags)) {
                    const text = (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim();
                    if (!text || text.length > 160) continue;
                    const r = el.getBoundingClientRect();
                    const s = getComputedStyle(el);
                    if (r.width < 6 || r.height < 6 || s.display === 'none' || s.visibility === 'hidden') continue;
                    if (re.test(text)) {
                        el.click();
                        return true;
                    }
                }
                return false;
            }""",
            {"pattern": pattern, "flags": flags, "scope": scope},
        )

    def _click_visible_selectors(self, page, selectors):
        for sel in selectors:
            loc = page.locator(sel)
            if loc.count() >= 1:
                try:
                    loc.first.click(timeout=4000)
                    return True
                except Exception:
                    continue
        return False

    def _capture_open_peer_id(self, page, timeout_ms=8000):
        deadline = time.monotonic() + timeout_ms / 1000
        while time.monotonic() < deadline:
            pid = page.evaluate(
                """() => {
                    const ed = document.querySelector('div.input-message-input[role="textbox"][data-peer-id]:not(.input-field-input-fake)');
                    if (ed) {
                        const pid = ed.getAttribute('data-peer-id');
                        if (pid && /^\\d+$/.test(pid)) return pid;
                    }
                    const row = document.querySelector('a.chatlist-chat[data-peer-id].active, a.chatlist-chat.active[data-peer-id]');
                    if (row && row.dataset.peerId) return row.dataset.peerId;
                    return null;
                }"""
            )
            if pid:
                return str(pid)
            page.wait_for_timeout(200)
        return None

    def _fill_visible_inputs(self, page, values):
        """Fill legacy input/textarea overlays."""
        page.evaluate(
            """([vals]) => {
                const vis = (el) => {
                    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
                    return r.width > 4 && r.height > 4 && s.display !== 'none' && s.visibility !== 'hidden';
                };
                const inputs = [...document.querySelectorAll('input,textarea')].filter(vis);
                const tel = inputs.find(el => el.type === 'tel' || el.inputMode === 'tel');
                const textish = inputs.filter(el => !['hidden','checkbox','radio','submit','button'].includes(el.type));
                if (vals.phone && tel) {
                    tel.focus();
                    tel.value = vals.phone;
                    tel.dispatchEvent(new Event('input', {bubbles: true}));
                    tel.dispatchEvent(new Event('change', {bubbles: true}));
                }
                const named = textish.filter(el => el !== tel);
                if (vals.first && named[0]) {
                    named[0].focus();
                    named[0].value = vals.first;
                    named[0].dispatchEvent(new Event('input', {bubbles: true}));
                }
                if (vals.last && named[1]) {
                    named[1].focus();
                    named[1].value = vals.last;
                    named[1].dispatchEvent(new Event('input', {bubbles: true}));
                }
            }""",
            values,
        )

    def _set_contenteditable(self, page, selector, text):
        text = str(text or "")
        page.evaluate(
            """([sel, value]) => {
                const el = document.querySelector(sel);
                if (!el) return false;
                el.focus();
                el.textContent = '';
                el.dispatchEvent(new InputEvent('input', {bubbles: true}));
                if (value) {
                    el.textContent = value;
                    el.dispatchEvent(new InputEvent('input', {bubbles: true}));
                    el.dispatchEvent(new Event('change', {bubbles: true}));
                }
                return true;
            }""",
            [selector, text],
        )

    def _fill_add_contact_popup(self, page, *, phone: str, first: str, last: str):
        popup = page.locator(".popup-container:visible")
        popup.first.wait_for(state="visible", timeout=12000)
        self._set_contenteditable(page, ".popup-container .input-field-name .input-field-input", first)
        page.wait_for_timeout(150)
        if last:
            self._set_contenteditable(page, ".popup-container .input-field-last-name .input-field-input", last)
            page.wait_for_timeout(150)
        self._fill_add_contact_phone_field(page, phone)

    def _fill_add_contact_phone_field(self, page, phone: str):
        full = phone_for_eitaa_contact_intl(phone)
        digits = full.replace("+", "")
        phone_el = page.locator(
            ".popup-container .input-field-phone .input-field-input, "
            ".popup-container .input-field-phone input"
        ).first
        phone_el.click(timeout=5000)
        page.wait_for_timeout(120)
        page.evaluate(
            """([intl, digits]) => {
                const root = document.querySelector('.popup-container .input-field-phone');
                if (!root) return;
                const inp = root.querySelector('input[type="tel"], input[inputmode="tel"], input');
                if (inp) {
                    inp.focus();
                    inp.value = intl;
                    inp.dispatchEvent(new Event('input', { bubbles: true }));
                    inp.dispatchEvent(new Event('change', { bubbles: true }));
                    return;
                }
                const el = root.querySelector('.input-field-input');
                if (!el) return;
                el.focus();
                const sel = window.getSelection();
                const range = document.createRange();
                range.selectNodeContents(el);
                sel.removeAllRanges();
                sel.addRange(range);
                document.execCommand('delete', false, null);
                if (!document.execCommand('insertText', false, intl)) {
                    el.textContent = intl;
                }
                el.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertText' }));
                el.dispatchEvent(new Event('change', { bubbles: true }));
            }""",
            [full, digits],
        )
        page.wait_for_timeout(250)
        got = page.evaluate(
            """() => {
                const root = document.querySelector('.popup-container .input-field-phone');
                if (!root) return '';
                return (root.innerText || root.textContent || '').replace(/\\D/g, '');
            }"""
        ) or ""
        if digits not in got and not got.endswith(digits):
            phone_el.click(timeout=3000)
            phone_el.press("Control+A")
            page.wait_for_timeout(80)
            phone_el.press_sequentially(full, delay=40)
            page.wait_for_timeout(300)
        page.wait_for_timeout(150)

    def _click_add_contact_confirm(self, page):
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            btn = page.locator(
                ".popup-container .popup-header button.btn-primary:not([disabled]), "
                ".popup-container button.btn-primary.btn-color-primary:not([disabled])"
            )
            if btn.count() >= 1:
                btn.first.click(timeout=5000)
                return True
            page.wait_for_timeout(250)
        if self._click_by_text(page, r"^افزودن$", scope=".popup-container"):
            return True
        raise RuntimeError("دکمه «افزودن» در دیالوگ مخاطب فعال نشد؛ نام و شماره را بررسی کنید.")

    def _visible_toast_text(self, page):
        try:
            return page.evaluate(
                """() => {
                    const t = document.querySelector('.toasts-container .toast.is-visible, .toast.is-visible');
                    return t ? (t.innerText || t.textContent || '').trim() : '';
                }"""
            )
        except Exception:
            return ""

    def _dismiss_add_contact_overlay(self, page):
        if page.locator(".popup-container:visible").count() == 0:
            return
        try:
            close = page.locator(".popup-container .popup-close:visible")
            if close.count() >= 1:
                close.first.click(timeout=2000)
                page.wait_for_timeout(250)
        except Exception:
            pass
        if page.locator(".popup-container:visible").count() >= 1:
            page.keyboard.press("Escape")
            page.wait_for_timeout(350)

    def _is_phone_new_chat_add_screen(self, page) -> bool:
        return page.locator(
            "button.contacts-add:visible, .contacts-add.is-visible:visible"
        ).count() >= 1

    def _ensure_phone_list_add_screen(self, page, network):
        """Stay on «گفتگوی خصوصی جدید» for the next contact — do not return to main chat list."""
        self.check(page, network)
        self._dismiss_add_contact_overlay(page)
        if self._is_phone_new_chat_add_screen(page):
            self._phone_new_chat_ready = True
            return
        open_editor = page.locator(
            'div.input-message-input[role="textbox"]:visible:not(.input-field-input-fake)'
        )
        if open_editor.count() >= 1:
            page.keyboard.press("Escape")
            page.wait_for_timeout(400)
        if self._is_phone_new_chat_add_screen(page):
            self._phone_new_chat_ready = True
            return
        tab = page.locator(TAB + ":visible")
        if tab.count() == 1 and tab.get_attribute("aria-selected") != "true":
            tab.click(timeout=8000)
            page.wait_for_timeout(450)
        self._phone_new_chat_ready = False
        self._open_phone_new_private_chat(page)

    def _wait_add_contact_after_submit(self, page, network):
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            self.check(page, network)
            toast = self._visible_toast_text(page)
            if toast:
                return toast
            if page.locator(".popup-container:visible").count() == 0:
                page.wait_for_timeout(250)
                toast = self._visible_toast_text(page)
                return toast
            page.wait_for_timeout(200)
        toast = self._visible_toast_text(page)
        if toast:
            return toast
        if page.locator(".popup-container:visible").count() >= 1:
            return self._visible_toast_text(page) or "افزودن مخاطب تکمیل نشد (دیالوگ باز مانده)."
        return ""

    def _open_phone_new_private_chat(self, page):
        if self._phone_new_chat_ready:
            return
        fab = page.locator(
            "#new-menu:visible, button#new-menu:visible, "
            "button.btn-new-menu.btn-circle:visible, button[aria-label*='گفتگوی خصوصی جدید']:visible"
        )
        if fab.count() == 0:
            if not self._click_visible_selectors(
                page,
                (".btn-new-menu:visible", "button.btn-circle.btn-menu-toggle:visible"),
            ):
                raise RuntimeError("دکمه شناور «منوی جدید» (#new-menu) پیدا نشد.")
        else:
            fab.first.click(timeout=8000)
        page.wait_for_timeout(500)
        private = page.locator(".menu-item-new-private-chat:visible, .btn-menu-item.menu-item-new-private-chat:visible")
        if private.count() >= 1:
            private.first.click(timeout=6000)
        elif not self._click_by_text(page, r"گفتگوی خصوصی جدید"):
            raise RuntimeError("گزینه «گفتگوی خصوصی جدید» در منو پیدا نشد.")
        page.wait_for_timeout(600)
        self._phone_new_chat_ready = True
        self.log("صفحه «گفتگوی خصوصی جدید» باز شد.")

    def _click_contacts_add_fab(self, page):
        add_btn = page.locator(
            "button.contacts-add:visible, .contacts-add.is-visible:visible, "
            "button[aria-label='افزودن']:visible, button[aria-label*='افزودن']:visible"
        )
        if add_btn.count() == 0:
            raise RuntimeError("دکمه شناور «افزودن مخاطب» (contacts-add) پیدا نشد.")
        add_btn.first.click(timeout=8000)
        page.wait_for_timeout(450)

    def _search_new_private_chat(self, page, network, query):
        query = norm(str(query))
        if not query:
            raise RuntimeError("عبارت جست‌وجو خالی است.")
        inp = page.locator(
            ".new-chat .input-search-input:visible, "
            ".new-chat .input-search .input-field-input:visible, "
            ".sidebar-slider .input-search-input:visible, "
            ".input-search-input:visible, .input-search .input-field-input:visible, "
            "#input-field-2:visible"
        ).first
        inp.wait_for(state="visible", timeout=10000)
        inp.click(timeout=4000)
        inp.fill("", timeout=3000)
        inp.fill(query, timeout=5000)
        page.wait_for_timeout(700)
        deadline = time.monotonic() + 22
        while time.monotonic() < deadline:
            self.check(page, network)
            target = page.locator(
                ".new-chat a.chatlist-chat[data-peer-id]:visible, "
                ".sidebar-slider:has(.input-search-input:visible) a.chatlist-chat[data-peer-id]:visible"
            )
            if target.count() >= 1:
                row = target.first
                peer_id = row.get_attribute("data-peer-id")
                row.scroll_into_view_if_needed(timeout=3000)
                row.click(timeout=5000, force=True)
                page.wait_for_timeout(600)
                peer_id = peer_id or self._capture_open_peer_id(page, 5000)
                if peer_id and self._wait_chat_editor_for_peer(page, network, str(peer_id), timeout_s=8):
                    return row, str(peer_id)
                if peer_id:
                    self._activate_phone_list_chat(page, network, str(peer_id), row)
                    return row, str(peer_id)
            page.wait_for_timeout(250)
        raise RuntimeError("مخاطب پس از افزودن در جست‌وجوی گفتگوی جدید دیده نشد.")

    def _phone_list_chat_row(self, page, peer_id):
        peer_id = str(peer_id)
        for scope in (
            f'.new-chat a.chatlist-chat[data-peer-id="{peer_id}"]',
            f'a.chatlist-chat[data-peer-id="{peer_id}"]',
        ):
            row = page.locator(scope)
            if row.count() >= 1:
                return row.first
        return page.locator(f'a.chatlist-chat[data-peer-id="{peer_id}"]').first

    def open_chat_for_phone_contact(self, page, network, person, chats):
        if person.get("peer_id"):
            proxy = dict(person)
            proxy["id"] = str(person["peer_id"])
            row = self._phone_list_chat_row(page, proxy["id"])
            if row.count() >= 1:
                row.click(timeout=5000, force=True)
                page.wait_for_timeout(500)
                return row
            return self.resolve_chat_row(
                page, network, chats, proxy, search_name=person.get("name"),
            )
        self.log(f"افزودن/باز کردن مخاطب برای {person.get('name')} · {person.get('phone') or person.get('id')}…")
        self._ensure_phone_list_add_screen(page, network)
        if page.locator(".popup-container:visible").count() == 0:
            self._click_contacts_add_fab(page)
        form_phone = phone_for_eitaa_form(person.get("phone") or person["id"])
        first = (person.get("first_name") or person.get("name") or "").strip()
        last = (person.get("last_name") or "").strip()
        self._fill_add_contact_popup(page, phone=person.get("phone") or person["id"], first=first, last=last)
        page.wait_for_timeout(350)
        self._click_add_contact_confirm(page)
        toast = self._wait_add_contact_after_submit(page, network)
        if toast:
            self._dismiss_add_contact_overlay(page)
            raise RuntimeError(toast)
        page.wait_for_timeout(400)
        toast = self._visible_toast_text(page)
        if toast:
            self._dismiss_add_contact_overlay(page)
            raise RuntimeError(toast)
        query = person.get("name") or first or form_phone
        try:
            row, peer_id = self._search_new_private_chat(page, network, query)
        except Exception as first_exc:
            self.log("جست‌وجو با نام ناموفق؛ با شماره دوباره امتحان می‌شود.")
            try:
                row, peer_id = self._search_new_private_chat(page, network, form_phone)
            except Exception as exc:
                raise RuntimeError(f"مخاطب پس از افزودن در جست‌وجو پیدا نشد: {first_exc}") from exc
        if not peer_id:
            peer_id = self._capture_open_peer_id(page) or row.get_attribute("data-peer-id")
        if not peer_id or not re.fullmatch(r"\d+", str(peer_id)):
            raise RuntimeError("شناسه گفتگو (peer_id) پس از باز کردن چت خوانده نشد.")
        person["peer_id"] = str(peer_id)
        with self.mutex:
            self.save()
        self.log(f"شناسه ایتا ثبت شد: {peer_id} برای {person.get('name')}")
        return row if row else self._phone_list_chat_row(page, peer_id)

    def _open_first_search_chat(self, page, network, query):
        self.check(page, network)
        query = norm(str(query))
        if not query:
            raise RuntimeError("عبارت جست‌وجو خالی است.")
        self.dismiss_eitaa_search(page)
        toggle = page.locator(MAIN_SEARCH_TOGGLE + ":visible")
        if toggle.count() == 0:
            raise RuntimeError("کادر جست‌وجوی ایتا در صفحه پیدا نشد.")
        toggle.first.click(timeout=8000)
        page.wait_for_timeout(450)
        search_input = page.locator(SEARCH_INPUT).first
        search_input.wait_for(state="visible", timeout=10000)
        search_input.click(timeout=4000)
        search_input.fill("", timeout=3000)
        search_input.fill(query, timeout=5000)
        page.wait_for_timeout(700)
        target = page.locator(".search-super a.chatlist-chat[data-peer-id], a.chatlist-chat[data-peer-id]")
        deadline = time.monotonic() + 22
        while time.monotonic() < deadline:
            self.check(page, network)
            if target.count() >= 1:
                row = target.first
                peer_id = row.get_attribute("data-peer-id")
                row.click(timeout=5000)
                page.wait_for_timeout(500)
                peer_id = peer_id or self._capture_open_peer_id(page, 4000)
                self.dismiss_eitaa_search(page)
                chats = self.ensure_personal_tab(page, network, wait_list=False)
                if peer_id:
                    personal = chats.locator(f'a.chatlist-chat[data-peer-id="{peer_id}"]')
                    if personal.count() >= 1:
                        return personal.first, str(peer_id)
                return row, str(peer_id) if peer_id else None
            page.wait_for_timeout(250)
        raise RuntimeError("جست‌وجوی ایتا گفتگوی موردنظر را نشان نداد.")

    def dismiss_eitaa_search(self, page):
        """Close only the Eitaa search overlay. Do not Escape chat editor or sidebars."""
        try:
            for _ in range(3):
                panel = page.locator(
                    ".search-super:visible, #search-container .search-super:visible, .search-super-content:visible"
                )
                if panel.count() == 0:
                    return
                page.keyboard.press("Escape")
                page.wait_for_timeout(220)
        except Exception:
            pass

    def locate_via_search(self, page, peer_id, name, network):
        """Open Eitaa global search and select the saved peer id. Send-path only."""
        self.check(page, network)
        query = norm(name)
        if not query:
            raise RuntimeError("نام گیرنده برای جست‌وجو موجود نیست.")
        try:
            js_text = page.evaluate(
                """(pid) => {
                    try {
                        if (typeof appPeersManager !== 'undefined' && appPeersManager.getPeerSearchText)
                            return appPeersManager.getPeerSearchText(Number(pid));
                    } catch (e) {}
                    return null;
                }""",
                peer_id,
            )
            if js_text:
                query = norm(str(js_text)) or query
        except Exception:
            pass
        self.log(f"جست‌وجو در ایتا: «{query[:80]}» (شناسه {peer_id})…")
        self.dismiss_eitaa_search(page)
        toggle = page.locator(MAIN_SEARCH_TOGGLE + ":visible")
        if toggle.count() == 0:
            raise RuntimeError("کادر جست‌وجوی ایتا در صفحه پیدا نشد.")
        toggle.first.click(timeout=8000)
        page.wait_for_timeout(450)
        picked = False
        for tab in page.locator(".search-super-tabs > div, .search-group-tab, .search-group__tab").all()[:10]:
            try:
                text = norm(tab.inner_text(timeout=500))
            except Exception:
                continue
            if not text or re.search(r"^همه$|^all$|پیام|message|کانال|channel|گروه|group|ربات|bot", text, re.I):
                continue
            if re.search(r"شخصی|گفتگو|گفت|گپ|چت|\bchat\b|\bprivate\b", text, re.I):
                tab.click(timeout=3000)
                page.wait_for_timeout(350)
                picked = True
                break
        if not picked:
            self.log("در جست‌وجو تب «همه» انتخاب نشد؛ فقط نتایج گفتگوی شخصی بررسی می‌شود.")
        search_input = page.locator(SEARCH_INPUT).first
        search_input.wait_for(state="visible", timeout=10000)
        search_input.click(timeout=4000)
        search_input.fill("", timeout=3000)
        search_input.fill(query, timeout=5000)
        page.wait_for_timeout(700)
        target = page.locator(
            f'.search-super a.chatlist-chat[data-peer-id="{peer_id}"], '
            f'a.chatlist-chat[data-peer-id="{peer_id}"]'
        )
        deadline = time.monotonic() + 22
        while time.monotonic() < deadline:
            self.check(page, network)
            count = target.count()
            if count == 1:
                self.log("گیرنده در جست‌وجو دیده شد؛ بازگشت به تب شخصی…")
                self.dismiss_eitaa_search(page)
                chats = self.ensure_personal_tab(page, network)
                personal_row = chats.locator(f'a.chatlist-chat[data-peer-id="{peer_id}"]')
                if personal_row.count() == 1:
                    return personal_row.first
                return self.locate_saved_chat(page, peer_id, network, search_name=None)
            if count > 1:
                raise RuntimeError("جست‌وجو بیش از یک گفت‌وگو با این شناسه نشان داد.")
            page.wait_for_timeout(250)
        raise RuntimeError("جست‌وجوی ایتا گفت‌وگوی موردنظر را نشان نداد.")

    def resolve_chat_row(self, page, network, chats, person, search_name=None):
        """Same chat resolution for range-send and walk: visible row first, then scroll in list."""
        peer_id = person["id"]
        if not re.fullmatch(r"\d+", str(peer_id)):
            raise RuntimeError("شناسه ذخیره‌شده نامعتبر است.")
        label = person.get("name") or str(peer_id)
        if chats is not None:
            scoped = chats.locator(f'a.chatlist-chat[data-peer-id="{peer_id}"]')
            count = scoped.count()
            if count >= 1:
                row = scoped.first
                # scrollIntoView روی ردیف، نوار تب را به «همه» برمی‌گرداند و فهرست از بالا شروع می‌شود.
                if (self.state or {}).get("source") != "walk_date_range":
                    try:
                        row.scroll_into_view_if_needed(timeout=2500)
                    except Exception:
                        pass
                if count > 1:
                    self.log(f"چند ردیف برای {label} در فهرست دیده شد؛ اولین ردیف قابل مشاهده انتخاب شد.")
                self._raise_if_peer_blocked(page, peer_id, row)
                return row
        row = self.locate_saved_chat(page, peer_id, network, label=label, search_name=search_name)
        self._raise_if_peer_blocked(page, peer_id, row)
        return row

    def locate_saved_chat(self, page, peer_id, network, label=None, search_name=None):
        """Find the saved ID without bouncing the chat list to the top."""
        if not re.fullmatch(r"\d+", str(peer_id)):
            raise RuntimeError("شناسه ذخیره‌شده نامعتبر است.")
        target = page.locator(f'a.chatlist-chat[data-peer-id="{peer_id}"]')
        self.check(page, network)
        if target.count() >= 1:
            return target.first
        chats = page.locator(CHAT_LIST)
        who = label or str(peer_id)
        self.log(f"جست‌وجوی آرام در فهرست برای {who}…")
        scroll_deadline = time.monotonic() + 12
        stuck_since = None
        while time.monotonic() < scroll_deadline:
            self.check(page, network)
            if target.count() >= 1:
                return target.first
            offset = chats.evaluate(CHAT_LIST_SCROLL_JS, arg={"mode": "advance", "stride": 0.7}) if chats.count() else None
            page.wait_for_timeout(160)
            moved = offset is not None and offset["after"] > offset["before"] + 0.5
            if moved:
                stuck_since = None
            else:
                if stuck_since is None:
                    stuck_since = time.monotonic()
                elif time.monotonic() - stuck_since >= 3:
                    break
        if target.count() >= 1:
            return target.first
        if search_name:
            self.log("در فهرست دیده نشد؛ جست‌وجوی سراسری ایتا…")
            try:
                return self.locate_via_search(page, peer_id, search_name, network)
            except Exception as exc:
                raise RuntimeError(
                    f"شناسه {peer_id} ({who}) نه در فهرست و نه در جست‌وجو پیدا نشد: {exc}"
                ) from exc
        raise RuntimeError(
            f"شناسه {peer_id} ({who}) در فهرست پیدا نشد. "
            "«دریافت بازه» را دوباره بزنید یا نام گیرنده را در پیش‌نمایش بررسی کنید."
        )

    def _editor_text_matches(self, actual_raw, desired_raw):
        actual = digits_to_ascii(norm(actual_raw))
        desired = digits_to_ascii(norm(desired_raw))
        if not desired:
            return not actual
        if actual == desired:
            return True
        if "\n" in desired and "\n" not in actual:
            return False
        collapse = lambda s: re.sub(r"\s+", " ", s).strip()
        if collapse(actual) == collapse(desired):
            return True
        if len(desired) < 120:
            return False
        return len(actual) >= int(len(desired) * 0.88) and actual[:160] == desired[:160]

    def write_editor(self, page, editor, value, network):
        """Put full text into Eitaa's contenteditable (long messages and emoji need insertText)."""
        if editor.count() != 1:
            raise RuntimeError("کادر واقعی همان گیرنده یکتا نیست؛ هیچ پیام جدیدی ارسال نشد.")
        peer_id = editor.get_attribute("data-peer-id") or ""
        last_error = "کادر واقعی پیام به مقدار موردنظر نرسید."
        fill_timeout = min(15000, 5000 + len(value) // 8)
        verify_deadline = min(12.0, 3.0 + len(value) / 280)
        for attempt in range(3):
            self.check(page, network)
            if editor.count() != 1:
                raise RuntimeError("کادر گیرنده تغییر کرد؛ هیچ پیام جدیدی ارسال نشد.")
            try:
                editor.click(timeout=2000, force=True)
            except Exception:
                pass
            inserted = page.evaluate(
                """(args) => {
                    const pid = args.pid;
                    const value = args.value;
                    let el = null;
                    if (pid) {
                        el = document.querySelector(
                            'div.input-message-input[role="textbox"][data-peer-id="' + pid + '"]:not(.input-field-input-fake)'
                        );
                    }
                    if (!el) {
                        el = document.querySelector(
                            '.chat-input .input-message-input[role="textbox"]:not(.input-field-input-fake)'
                        );
                    }
                    if (!el) return {ok: false, error: 'no-editor'};
                    el.focus();
                    el.innerHTML = '';
                    try {
                        document.execCommand('selectAll', false, null);
                    } catch (e) {}
                    const parts = String(value).split('\\n');
                    try {
                        for (let i = 0; i < parts.length; i++) {
                            if (i > 0) {
                                if (!document.execCommand('insertLineBreak')) {
                                    document.execCommand('insertHTML', false, '<br>');
                                }
                            }
                            if (parts[i]) {
                                document.execCommand('insertText', false, parts[i]);
                            }
                        }
                    } catch (e) {
                        el.textContent = value;
                    }
                    el.dispatchEvent(new InputEvent('input', {bubbles: true, data: value, inputType: 'insertText'}));
                    el.dispatchEvent(new Event('change', {bubbles: true}));
                    const text = el.innerText || el.textContent || '';
                    return {ok: true, len: text.length};
                }""",
                {"value": value, "pid": peer_id},
            )
            if not inserted or not inserted.get("ok"):
                try:
                    editor.fill(value, timeout=fill_timeout)
                except Exception as exc:
                    last_error = str(exc)
                    continue
            deadline = time.monotonic() + verify_deadline
            while time.monotonic() < deadline:
                self.check(page, network)
                try:
                    if self._editor_text_matches(editor.inner_text(timeout=2000), value):
                        return
                except Exception as exc:
                    last_error = str(exc)
                page.wait_for_timeout(120)
        raise RuntimeError("آماده‌سازی کادر پیام ناموفق بود؛ بدون ارسال متوقف شد: " + last_error[:250])

    def _editor_peer_id(self, editor):
        try:
            return str(editor.get_attribute("data-peer-id") or "")
        except Exception:
            return ""

    def click_composer_send(self, page, editor, send_key):
        peer_id = self._editor_peer_id(editor)
        try:
            editor.click(timeout=1500, force=True)
        except Exception:
            pass
        box = page.evaluate(
            """(pid) => {
                const vis = (el) => {
                    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
                    return r.width > 8 && r.height > 8 && s.display !== 'none' && s.visibility !== 'hidden';
                };
                let root = null;
                if (pid) {
                    const ed = document.querySelector(
                        'div.input-message-input[role="textbox"][data-peer-id="' + pid + '"]:not(.input-field-input-fake)'
                    );
                    if (ed) {
                        root = ed.closest(
                            '.chat-input, .new-message-wrapper, .middle-column-footer, .chat-input-wrapper'
                        );
                    }
                }
                if (!root) {
                    root = document.querySelector('#column-center .chat-input')
                        || document.querySelector('.chat-input')
                        || document.querySelector('.new-message-wrapper')
                        || document.querySelector('.middle-column-footer');
                }
                if (!root) return null;
                const btns = [...root.querySelectorAll('button.btn-send, button.send, .btn-circle.btn-send')]
                    .filter(b => vis(b) && !b.classList.contains('edit'));
                const btn = btns.find(b => !b.disabled) || btns[btns.length - 1];
                if (!btn) return null;
                const r = btn.getBoundingClientRect();
                return {x: r.x + r.width / 2, y: r.y + r.height / 2, disabled: !!btn.disabled};
            }""",
            peer_id,
        )
        if box and not box.get("disabled"):
            page.mouse.click(box["x"], box["y"])
            return "mouse"
        if peer_id:
            send = page.locator(
                f"div.input-message-input[data-peer-id='{peer_id}']"
            ).locator(
                "xpath=ancestor::*[contains(@class,'chat-input') or "
                "contains(@class,'middle-column-footer') or contains(@class,'new-message-wrapper')][1]"
            ).locator("button.btn-send:not(.edit)")
            if send.count() >= 1:
                try:
                    send.first.click(timeout=2000, force=True)
                    return "click"
                except Exception:
                    send.first.click(timeout=2000, force=True)
                    return "click"
        send = page.locator(
            "#column-center .chat-input button.btn-send:not(.edit), "
            ".chat-input button.btn-send:not(.edit), "
            ".new-message-wrapper button.btn-send:not(.edit), "
            ".middle-column-footer button.btn-send:not(.edit)"
        )
        if send.count():
            send.last.click(timeout=2000, force=True)
            return "click"
        editor.press(send_key)
        return "key"

    def wait_submit(self, page, editor, network, timeout=6, before=None, peer_id=None):
        channel_pv = (self.state or {}).get("source") == "channel_subscribers"
        peer_id = peer_id or self._editor_peer_id(editor)
        deadline = time.monotonic() + max(6, timeout)
        while time.monotonic() < deadline:
            self.check(page, network)
            try:
                cleared = editor.count() >= 1 and not norm(editor.inner_text(timeout=1000))
            except Exception:
                cleared = False
            if cleared:
                if before is not None:
                    snap = self.outgoing_snapshot(page, peer_id)
                    newer = (snap.get("n", 0) > (before or {}).get("n", 0)) or (
                        snap.get("mid") and snap.get("mid") != (before or {}).get("mid")
                    )
                    if newer:
                        return
                    if channel_pv:
                        return
                else:
                    page.wait_for_timeout(500)
                    self.check(page, network)
                    try:
                        if editor.count() >= 1 and not norm(editor.inner_text(timeout=1000)):
                            return
                    except Exception:
                        pass
            page.wait_for_timeout(100)
        raise RuntimeError("پیام در گفتگو دیده نشد؛ احتمالاً فقط پیش‌نویس مانده است.")

    def submit_composer_text(self, page, editor, send_key, network):
        peer_id = self._editor_peer_id(editor)
        before = self.outgoing_snapshot(page, peer_id)
        last = None
        for attempt in range(3):
            self.check(page, network)
            try:
                how = self.click_composer_send(page, editor, send_key)
                wait_for = min(20, max(10, 8 + len((self.state or {}).get("message") or "") // 200))
                self.wait_submit(
                    page, editor, network, timeout=wait_for, before=before, peer_id=peer_id,
                )
                return how
            except Exception as exc:
                last = exc
                if attempt < 2 and editor.count() == 1:
                    try:
                        if norm(editor.inner_text(timeout=800)):
                            page.wait_for_timeout(280)
                            continue
                    except Exception:
                        pass
                break
        raise RuntimeError(str(last)[:300] if last else "ارسال متن ناموفق بود.")

    def outgoing_snapshot(self, page, peer_id=None):
        try:
            return page.evaluate(
                """(pid) => {
                const vis = (el) => {
                    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
                    return r.width > 4 && r.height > 4 && s.display !== 'none' && s.visibility !== 'hidden';
                };
                let scope = document;
                const center = document.querySelector('#column-center');
                if (center) scope = center;
                const bubbles = [...scope.querySelectorAll('.bubble[data-mid], .bubble')].filter(vis);
                const out = bubbles.filter(b =>
                    b.classList.contains('is-out') || b.classList.contains('out') ||
                    b.classList.contains('own') || b.classList.contains('from-me')
                );
                const last = out[out.length - 1];
                return {
                    n: out.length,
                    mid: last ? (last.getAttribute('data-mid') || '') : '',
                    hasMedia: !!(last && last.querySelector('.attachment, .media-photo, .media-video, img, video, .document, audio')),
                    peer: pid || ''
                };
            }""",
                peer_id or "",
            ) or {"n": 0, "mid": "", "hasMedia": False}
        except Exception:
            return {"n": 0, "mid": "", "hasMedia": False}

    def media_preview_state(self, page):
        try:
            return page.evaluate("""() => {
                const vis = (el) => {
                    if (!el) return false;
                    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
                    return r.width > 8 && r.height > 8 && s.display !== 'none' && s.visibility !== 'hidden' && Number(s.opacity) !== 0;
                };
                const captionBar = document.querySelector('.popup-input-container');
                const popups = [...document.querySelectorAll('.popup, .popup-send-photo, .popup-new-media, .popup-send-media')]
                    .filter(el => vis(el));
                const popup = popups[popups.length - 1] || null;
                const popupHasMedia = !!(popup && popup.querySelector('img, video, canvas, .media, .photo, .document, .preview, audio'));
                const composer = document.querySelector('.chat-input, .new-message-wrapper, .middle-column-footer');
                const draft = !!(composer && [...composer.querySelectorAll('img, video, .document, .media, .attachment, .grouped-item, audio')]
                    .some(el => vis(el) && !el.closest('.btn-icon, .avatar')));
                return {popup: !!(vis(captionBar) || (popup && (popupHasMedia || popups.length))), draft};
            }""") or {"popup": False, "draft": False}
        except Exception:
            return {"popup": False, "draft": False}

    def close_media_dialog(self, page):
        for _ in range(2):
            state = self.media_preview_state(page)
            if not state.get("popup"):
                return
            try:
                page.keyboard.press("Escape")
            except Exception:
                pass
            page.wait_for_timeout(60)

    def dismiss_compose_menus(self, page):
        """Close caption popup, attach tooltip, or other overlays before a new attach."""
        self.close_media_dialog(page)
        for _ in range(3):
            open_items = page.evaluate("""() => {
                const vis = (el) => {
                    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
                    return r.width > 4 && r.height > 4 && s.display !== 'none' && s.visibility !== 'hidden';
                };
                return [...document.querySelectorAll('.btn-menu-item, .menu-item, [role="menuitem"]')].some(vis);
            }""")
            if not open_items:
                break
            try:
                page.keyboard.press("Escape")
            except Exception:
                pass
            page.wait_for_timeout(90)

    def wait_media_preview(self, page, network, timeout=10):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.check(page, network)
            state = self.media_preview_state(page)
            if state.get("popup") or state.get("draft"):
                return state
            page.wait_for_timeout(70)
        return {"popup": False, "draft": False}

    def wait_media_sent(self, page, editor, network, before, timeout=20):
        deadline = time.monotonic() + max(8, timeout)
        while time.monotonic() < deadline:
            self.check(page, network)
            now_snap = self.outgoing_snapshot(page)
            preview = self.media_preview_state(page)
            new_msg = (now_snap.get("n", 0) > (before or {}).get("n", 0)) or (
                now_snap.get("mid") and now_snap.get("mid") != (before or {}).get("mid")
            )
            if new_msg and not preview.get("popup"):
                return
            page.wait_for_timeout(80)
        raise RuntimeError(
            "ارسال فایل در گفت‌وگو دیده نشد (پیش‌نمایش بسته نشد یا پیام خروجی جدید نیامد). وضعیت ارسال‌شده ثبت نشد."
        )

    def file_inputs_for_kind(self, page, kind, suffix):
        rows = page.evaluate("""() => [...document.querySelectorAll('input[type="file"]')].map((el, i) => ({
            i, accept: el.accept || '', disabled: !!el.disabled
        }))""")
        matches = []
        others = []
        for row in rows or []:
            if row.get("disabled"):
                continue
            accept = row.get("accept") or ""
            if chooser_accepts(accept, kind, suffix):
                matches.append(row["i"])
            else:
                others.append(row["i"])
        return matches, others

    def attach_via_input(self, page, path, kind):
        suffix = path.suffix.lower()
        matches, others = self.file_inputs_for_kind(page, kind, suffix)
        generic = []
        for row in (page.evaluate("""() => [...document.querySelectorAll('input[type="file"]')].map((el, i) => ({
            i, accept: (el.accept || '').toLowerCase(), disabled: !!el.disabled
        }))""") or []):
            if row.get("disabled"):
                continue
            accept = row.get("accept") or ""
            if not accept or "*/*" in accept:
                generic.append(row["i"])
        order = list(dict.fromkeys(matches + generic))[:3]
        last = None
        for idx in order:
            loc = page.locator('input[type="file"]').nth(idx)
            try:
                loc.set_input_files(str(path), timeout=5000)
                self.log("فایل روی ورودی پنهان ایتا قرار گرفت.")
                return True
            except Exception as exc:
                last = exc
        if last:
            self.log("ورودی فایل آماده نبود: " + str(last)[:160])
        return False

    def trigger_attach(self, page, kind):
        """Open Eitaa's attach menu without clicking overflow/hidden items."""
        photo = kind == "image"
        return page.evaluate("""(photo) => {
            const root = document.querySelector('.chat-input')
                || document.querySelector('.new-message-wrapper')
                || document.querySelector('.middle-column-footer')
                || document.querySelector('.chat-input-main-wrapper')
                || document.body;
            const visible = (el) => {
                const r = el.getBoundingClientRect(), s = getComputedStyle(el);
                return r.width > 2 && r.height > 2 && s.display !== 'none' && s.visibility !== 'hidden';
            };
            const menuOpen = [...document.querySelectorAll('.btn-menu-item, .menu-item, [role="menuitem"]')]
                .some(el => visible(el));
            if (menuOpen) return {menu: true, photo, alreadyOpen: true};
            const selectors = [
                '.btn-icon.tgico-attach', '.tgico-attach', '.attach-file',
                'button.attach-file', '.btn-attach'
            ];
            for (const sel of selectors) {
                for (const el of root.querySelectorAll(sel)) {
                    if (!visible(el)) continue;
                    if ((el.className || '').includes('overflow')) continue;
                    el.click();
                    return {menu: true, photo};
                }
            }
            const labeled = [...root.querySelectorAll('button, .btn-icon')].find(el => {
                if (!visible(el)) return false;
                const t = ((el.getAttribute('aria-label') || '') + (el.title || '')).toLowerCase();
                return /attach|پیوست|فایل|clip/.test(t);
            });
            if (labeled) { labeled.click(); return {menu: true, photo}; }
            return {error: 'no-attach'};
        }""", photo)

    def pick_attach_menu(self, page, kind):
        """Click «عکس یا ویدیو» in the paperclip tooltip (Eitaa uses class rp-overflow on that row)."""
        wanted = "file" if kind == "audio" else "media"
        label = "سند" if wanted == "file" else "عکس یا ویدیو"
        deadline = time.monotonic() + 6
        picked = None
        media_loc = page.locator(".btn-menu-item.rp-overflow, .btn-menu-item").filter(has_text="عکس یا ویدیو")
        doc_loc = page.locator(".btn-menu-item").filter(has_text="سند")
        while time.monotonic() < deadline:
            picked = page.evaluate("""(wanted) => {
                const vis = (el) => {
                    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
                    return r.width > 2 && r.height > 2 && s.display !== 'none' && s.visibility !== 'hidden';
                };
                const items = [...document.querySelectorAll('.btn-menu-item, .menu-item, [role="menuitem"]')].filter(vis);
                const score = (el) => {
                    const icon = (el.querySelector('[data-icon]') || {}).getAttribute?.('data-icon') || '';
                    const text = (el.querySelector('.btn-menu-item-text, .i18n') || el).innerText || '';
                    const t = (text + ' ' + icon + ' ' + (el.getAttribute('aria-label') || '') + ' ' + (el.className || '')).trim();
                    if (wanted === 'media') {
                        if (icon === 'image' || /عکس یا ویدیو|تصویر یا ویدیو/.test(t)) return 8;
                        if (el.classList.contains('rp-overflow') && /عکس|ویدیو/.test(t)) return 7;
                        if (/عکس|تصویر|ویدیو|ویدئو|photo|video/.test(t) && !/سند|document/.test(t)) return 4;
                        return 0;
                    }
                    if (icon === 'document' || /سند/.test(t)) return 5;
                    return 0;
                };
                let best = null, bestScore = 0;
                for (const el of items) {
                    const s = score(el);
                    if (s > bestScore) { best = el; bestScore = s; }
                }
                if (!best) return {error: 'no-item', n: items.length};
                best.click();
                return {ok: true, text: (best.innerText || '').slice(0, 40)};
            }""", wanted)
            if picked and picked.get("ok"):
                break
            try:
                loc = media_loc if wanted == "media" else doc_loc
                if loc.count():
                    loc.first.click(timeout=1200, force=True)
                    picked = {"ok": True, "text": label}
                    break
            except Exception:
                pass
            page.wait_for_timeout(100)
        if not picked or not picked.get("ok"):
            raise RuntimeError("در تولتیپ گیره، گزینه «" + label + "» پیدا نشد.")
        self.log("در تولتیپ گیره، «" + label + "» انتخاب شد: " + str(picked.get("text") or label).replace("\n", " "))

    def confirm_media_popup(self, page, kind):
        if kind != "audio":
            return
        as_file = page.get_by_text("ارسال به صورت فایل", exact=False)
        if as_file.count():
            try:
                as_file.first.click(timeout=1200)
            except Exception:
                pass

    def fill_popup_caption(self, page, text):
        caption = norm(text)
        if not caption:
            return
        loc = page.locator(
            '.popup-input-container .input-message-input[role="textbox"]:not(.input-field-input-fake)'
        )
        if loc.count() == 0:
            loc = page.locator('.popup-input-inputs .input-message-input[contenteditable="true"]:not(.input-field-input-fake)')
        if loc.count() == 0:
            self.log("کادر توضیحات دیالوگ پیدا نشد.")
            return
        box = loc.first
        try:
            box.click(timeout=400, force=True)
        except Exception:
            pass
        filled = page.evaluate(
            """(value) => {
                const el = document.querySelector('.popup-input-container .input-message-input[role="textbox"]:not(.input-field-input-fake)')
                    || document.querySelector('.popup-input-inputs .input-message-input[contenteditable="true"]:not(.input-field-input-fake)');
                if (!el) return {ok: false};
                el.focus();
                el.innerHTML = '';
                try { document.execCommand('selectAll', false, null); } catch (e) {}
                const parts = String(value).split('\\n');
                try {
                    for (let i = 0; i < parts.length; i++) {
                        if (i > 0) {
                            if (!document.execCommand('insertLineBreak')) {
                                document.execCommand('insertHTML', false, '<br>');
                            }
                        }
                        if (parts[i]) document.execCommand('insertText', false, parts[i]);
                    }
                } catch (e) { el.textContent = value; }
                el.dispatchEvent(new InputEvent('input', {bubbles: true, data: value, inputType: 'insertText'}));
                el.dispatchEvent(new Event('change', {bubbles: true}));
                return {ok: true, text: (el.innerText || '').slice(0, 80)};
            }""",
            caption,
        )
        if filled and filled.get("ok"):
            self.log("کپشن در دیالوگ نوشته شد.")
        else:
            try:
                box.fill(caption, timeout=4000)
                self.log("کپشن با fill در دیالوگ نوشته شد.")
            except Exception as exc:
                self.log("نوشتن کپشن ناموفق بود: " + str(exc)[:120])

    def click_popup_send(self, page, send_key, editor, network, timeout=2.5):
        deadline = time.monotonic() + min(3, max(1.2, timeout))
        while time.monotonic() < deadline:
            self.check(page, network)
            box = page.evaluate("""() => {
                const vis = (el) => {
                    if (!el) return false;
                    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
                    return r.width > 8 && r.height > 8 && s.display !== 'none' && s.visibility !== 'hidden';
                };
                const bar = document.querySelector('.popup-input-container');
                if (!bar || !vis(bar)) return null;
                const btn = bar.querySelector('button.btn-primary.btn-color-primary')
                    || [...bar.querySelectorAll('button.btn-primary, button')].find(b =>
                        /ارسال|send/i.test((b.innerText || '') + (b.getAttribute('aria-label') || '')));
                if (!btn || !vis(btn) || btn.disabled) return null;
                const r = btn.getBoundingClientRect();
                return {x: r.x + r.width / 2, y: r.y + r.height / 2, text: (btn.innerText || 'ارسال').slice(0, 20)};
            }""")
            if box:
                page.mouse.click(box["x"], box["y"])
                self.log("ارسال پیش‌نمایش فایل زده شد: " + str(box.get("text") or "ارسال"))
                return "popup"
            preview = self.media_preview_state(page)
            if preview.get("draft") and not preview.get("popup"):
                editor.press(send_key)
                self.log("فایل در کادر پیام بود؛ ارسال کادر زده شد.")
                return "draft"
            page.wait_for_timeout(50)
        raise RuntimeError("پیش‌نمایش فایل آماده نشد یا دکمه ارسال داخل آن پیدا نشد.")

    def media_snapshot(self, path, kind):
        """Reuse size/hash after the first full read so each recipient does not re-hash the file."""
        path = Path(path)
        size = path.stat().st_size
        stored = self.state.get("media_hash")
        cache = getattr(self, "_media_cache", None) or {}
        if cache.get("path") == str(path) and cache.get("size") == size and cache.get("hash") == stored:
            return {"path": path, "size": size, "hash": stored, "kind": kind, "suffix": path.suffix.lower(), "name": path.name}
        info = media_info(path, kind)
        if stored and info["hash"] != stored:
            raise RuntimeError("محتوای فایل ذخیره‌شده تغییر کرده است.")
        self._media_cache = {"path": str(path), "size": size, "hash": info["hash"]}
        return info

    def auto_media(self, page, network, person, editor, send_key):
        self.check(page, network)
        path = Path(attachment_path(self.state))
        kind = attachment_kind(self.state)
        if not kind or not path.is_file():
            raise RuntimeError("فایل رسانه ذخیره‌شده پیدا نشد.")
        info = self.media_snapshot(path, kind)
        kind_label = MEDIA_LABELS[kind]
        self.log(f"{person['name']}: در حال پیوست و ارسال {kind_label}…")
        self.dismiss_compose_menus(page)
        page.wait_for_timeout(120)
        before = self.outgoing_snapshot(page)
        preview = {"popup": False, "draft": False}
        errors = []

        def preview_ready(state):
            return bool(state.get("popup") or state.get("draft"))

        def open_document_chooser():
            step = "سند" if kind == "audio" else "عکس یا ویدیو"
            self.dismiss_compose_menus(page)
            page.wait_for_timeout(100)
            self.log("گیره پیوست → " + step + "…")
            with page.expect_file_chooser(timeout=9000) as fc_info:
                result = self.trigger_attach(page, kind)
                if result.get("error"):
                    raise RuntimeError("دکمه گیره پیوست پیدا نشد.")
                page.wait_for_timeout(220)
                self.pick_attach_menu(page, kind)
            fc_info.value.set_files(str(path), timeout=12000)
            self.log("فایل در انتخاب‌گر ایتا قرار گرفت.")

        # فقط گیره ایتا و در صورت نیاز ورودی پنهان — بدون درگ‌ودراپ (روی نوار کناری اشتباه می‌افتاد).
        for step in ("clip", "input"):
            if preview_ready(preview):
                break
            try:
                if step == "input":
                    if self.attach_via_input(page, path, kind):
                        preview = self.wait_media_preview(page, network, timeout=2.5)
                else:
                    open_document_chooser()
                    preview = self.wait_media_preview(page, network, timeout=4)
            except Exception as exc:
                errors.append(exc)
                self.log(f"مسیر {step} کافی نبود: " + str(exc)[:160])
        if not preview_ready(preview):
            detail = " / ".join(str(e)[:120] for e in errors) if errors else ""
            raise RuntimeError("دیالوگ ارسال فایل باز نشد. " + detail)
        self.log("دیالوگ/پیش‌نمایش ارسال فایل باز شد؛ کپشن و ارسال…")
        self.confirm_media_popup(page, kind)
        self.fill_popup_caption(page, self.state.get("message") or "")
        self.check(page, network)
        self.click_popup_send(page, send_key, editor, network, timeout=2.5)
        upload_wait = min(45, max(6, int(info["size"] / (1024 * 1024)) + 6))
        self.wait_media_sent(page, editor, network, before, timeout=upload_wait)
        self.dismiss_compose_menus(page)
        if (self.state or {}).get("source") == "phone_list":
            try:
                self._ensure_phone_list_add_screen(page, network)
            except Exception:
                pass
        elif (self.state or {}).get("source") == "channel_subscribers":
            try:
                page.keyboard.press("Escape")
                page.wait_for_timeout(150)
            except Exception:
                pass
        else:
            try:
                self.ensure_personal_tab(page, network, wait_list=False)
            except Exception:
                pass
        self.log(f"{person['name']}: {kind_label} در گفت‌وگو دیده شد و ثبت شد.")

    def review_imported(self,page,network,person):
        return True

    def guided_text(self, page, network, person, editor):
        """For larger queues, never invoke a send command from Python."""
        self.write_editor(page, editor, self.state["message"], network)
        self.check(page, network)
        with self.mutex:
            person["status"]="sending"
            person["attempted_at"]=now()
            self.manual_event.clear()
            self.manual_decision=None
            self.manual_prompt={"name":person["name"],"kind":"متن","file_name":"","path":"",
                "caption":self.state["message"],"attachment_status":"متن در گفت‌وگوی گیرنده آماده شده است. در ایتا آن را بررسی و خودتان ارسال کنید؛ سپس نتیجه را ثبت کنید.",
                "text_review":True}
            self.phase="در انتظار بررسی پیام"
            self.save()
        self.log(f"{person['name']}: متن آماده است؛ ارسال فقط با اقدام شما در ایتا.")
        while not self.manual_event.is_set():
            self.check(page, network)
            page.wait_for_timeout(250)
        self.check(page, network)
        with self.mutex:
            decision=self.manual_decision
            self.manual_prompt=None
            self.phase="در حال ارسال"
        if decision=="sent":
            # Confirm the real editor cleared, while retaining explicit human review.
            self.wait_submit(page, editor, network)
        else:
            if decision=="not-sent":
                with self.mutex:person["status"]="pending"
            raise RuntimeError("بررسی دستی توسط کاربر متوقف شد.")

    def guided_media(self, page, network, person, editor):
        # The attachment modal's send action has not been verified. A human opens
        # Eitaa's actual file chooser, and the app supplies the saved media file.
        self.check(page, network)
        path = Path(attachment_path(self.state))
        kind = attachment_kind(self.state)
        if not kind or not path.is_file():
            raise RuntimeError("فایل رسانه ذخیره‌شده پیدا نشد.")
        info=media_info(path, kind)
        if self.state.get("media_hash") and info["hash"] != self.state["media_hash"]:
            raise RuntimeError("محتوای فایل ذخیره‌شده تغییر کرده است.")
        kind_label=MEDIA_LABELS[kind]
        with self.mutex:
            person["status"] = "sending"
            person["attempted_at"] = now()
            self.manual_event.clear()
            self.manual_decision = None
            self.manual_prompt = {"name":person["name"], "path":str(path), "caption":self.state["message"], "kind":kind_label, "file_name":self.state.get("media_name") or path.name, "attachment_status":"برای انتخاب خودکار فایل، در گفت‌وگوی بازشده روی پیوست (گیره) و گزینه مناسب کلیک کنید."}
            self.phase = "در انتظار تأیید پیوست"
            self.save()
        self.log(f"{kind_label}: در مرورگر گزینه پیوست همان گفت‌وگو را باز کنید؛ پس از پیش‌نمایش، خودتان ارسال را تأیید کنید.")

        def on_chooser(chooser):
            # This callback is triggered by the user's own action, once only.
            # Do not fill a chooser after stop, an account warning or a chat change.
            try:
                self.check(page, network)
                if self.manual_event.is_set() or editor.count() != 1 or not editor.is_visible():
                    raise RuntimeError("گفت‌وگو یا مرحله پیوست تغییر کرده است.")
                accept = chooser.element.get_attribute("accept") or ""
                if not chooser_accepts(accept,kind,path.suffix.lower()):
                    raise RuntimeError("نوع انتخاب فایل ایتا با این رسانه سازگار نیست.")
                chooser.set_files(str(path),timeout=12000)
                with self.mutex:
                    if self.manual_prompt:
                        self.manual_prompt["attachment_status"]="فایل در انتخاب‌گر ایتا قرار گرفت. پیش‌نمایش و کپشن را بررسی و سپس در ایتا ارسال کنید."
                self.log("فایل به انتخاب‌گر ایتا داده شد؛ ارسال هنوز تأیید نشده است.")
            except Exception as exc:
                with self.mutex:
                    if self.manual_prompt:
                        self.manual_prompt["attachment_status"]="انتخاب خودکار انجام نشد. دوباره پیوست را باز کنید و فایل را با مسیر زیر به صورت دستی انتخاب کنید."
                self.log("انتخاب خودکار پیوست انجام نشد: "+str(exc))

        page.once("filechooser", on_chooser)
        try:
            while not self.manual_event.is_set():
                self.check(page, network)
                page.wait_for_timeout(200)
            self.check(page, network)
        finally:
            try:page.remove_listener("filechooser",on_chooser)
            except Exception:pass
        with self.mutex:
            decision = self.manual_decision
            self.manual_prompt = None
            self.phase = "در حال ارسال"
        if decision != "sent":
            if decision == "not-sent":
                with self.mutex:person["status"] = "pending"
            raise RuntimeError("مرحله ارسال پیوست توسط کاربر متوقف شد.")

    def resume(self):
        with self.mutex:
            if self.busy or not self.state or not self.state.get("paused"):
                raise ValueError("عملیات متوقف‌شده برای ادامه وجود ندارد.")
            if any(r["status"] in ("sending", "unknown") for r in self.state["recipients"]):
                raise ValueError("ابتدا نتیجه ارسال نامشخص را در گفت‌وگوی همان مخاطب بررسی و ثبت کنید.")
            walking = self.state.get("source") in ("walk_personal", "walk_date_range")
            channel_subscribers = self.state.get("source") == "channel_subscribers"
            if not walking and not channel_subscribers and not any(r["status"] == "pending" for r in self.state["recipients"]):
                raise ValueError("گیرنده در انتظار باقی نمانده است.")
            self.state["paused"] = False
            self.state["pause_reason"] = None
            self.save()
        src = self.state.get("source")
        if src == "walk_personal":
            cont = self.send_walk
        elif src == "walk_date_range":
            cont = self.send_date_range_walk
        elif src == "channel_subscribers":
            cont = self.send_channel_subscribers
        else:
            cont = self.send
        self.begin("در حال ادامه", cont)

    def resolve(self, payload):
        with self.mutex:
            if self.busy or not self.state:
                raise ValueError("در حال اجرا یا بدون عملیات ذخیره‌شده است.")
            person = next((r for r in self.state["recipients"] if r["id"] == payload.get("id")), None)
            outcome = payload.get("outcome")
            if not person or person["status"] != "unknown" or outcome not in ("sent", "not-sent"):
                raise ValueError("نتیجه ارسال نامشخص معتبر نیست.")
            person["status"] = "submitted" if outcome == "sent" else "pending"
            person["submitted_at"] = now() if outcome == "sent" else None
            person["error"] = "بررسی و ثبت دستی توسط کاربر"
            self.save()
        self.log("نتیجه بررسی دستی ذخیره شد؛ ادامه فقط با انتخاب کاربر انجام می‌شود.")

    def cancel(self):
        with self.mutex:
            if self.busy or not self.state:
                raise ValueError("در حال اجرا یا بدون عملیات ذخیره‌شده است.")
            walking = self.state.get("source") in ("walk_personal", "walk_date_range")
            if any(r["status"] == "sending" for r in self.state["recipients"]):
                raise ValueError("ابتدا ارسال نامشخص را بررسی کنید یا منتظر پایان توقف بمانید.")
            if not walking and any(r["status"] == "unknown" for r in self.state["recipients"]):
                raise ValueError("ابتدا ارسال نامشخص را بررسی کنید یا منتظر پایان توقف بمانید.")
            if walking and not self.state.get("paused"):
                raise ValueError("ارسال به پیوی‌ها در جریان است؛ اول توقف بزنید.")
            ok = sum(1 for r in self.state["recipients"] if r["status"] == "submitted")
            last_ok = next((r for r in reversed(self.state["recipients"]) if r["status"] == "submitted"), None)
            for person in self.state["recipients"]:
                if person["status"] in ("pending", "unknown"):
                    person["status"] = "cancelled"
                    person["error"] = "باقیمانده پس از توقف لغو شد."
            self.state["paused"] = False
            self.state["pause_reason"] = None
            if walking:
                note = f"ارسال به بقیه پیوی‌ها لغو شد. {ok} ارسال موفق تا اینجا باقی ماند."
                if last_ok:
                    note += f" آخرین موفق: {last_ok.get('name')} (شناسه {last_ok.get('id')})."
                self.state["walk_report"] = dict(self.state.get("walk_report") or {}, cancelled=True, ok_count=ok)
            self.save()
        if walking:
            self.log(note)
        else:
            self.log("گیرندگان باقی‌مانده لغو شدند.")

