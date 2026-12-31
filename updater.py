# -*- coding: utf-8 -*-
"""
PomRecord Updater
- Checks GitHub for a newer version
- Compares local version.txt with remote version.txt
- Downloads and runs installer.sh if update available
"""
from __future__ import print_function

import os
import ssl
import threading
from time import sleep

from enigma import eTimer
from Screens.MessageBox import MessageBox

try:
    from urllib.request import Request, urlopen
except ImportError:
    from urllib2 import Request, urlopen

GITHUB_USER = "Shr776"
GITHUB_REPO = "PomRecord"
GITHUB_BRANCH = "main"
VERSION_URL = "https://raw.githubusercontent.com/%s/%s/%s/version.txt" % (
    GITHUB_USER, GITHUB_REPO, GITHUB_BRANCH)
INSTALLER_URL = "https://raw.githubusercontent.com/%s/%s/%s/installer.sh" % (
    GITHUB_USER, GITHUB_REPO, GITHUB_BRANCH)

PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))
LOCAL_VERSION_FILE = os.path.join(PLUGIN_DIR, "version.txt")


def _log(msg):
    try:
        with open("/tmp/pomrecord_update.log", "a") as f:
            f.write("[%s] %s\n" % (strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


def get_version():
    try:
        if os.path.exists(LOCAL_VERSION_FILE):
            with open(LOCAL_VERSION_FILE, "r") as f:
                return f.read().strip()
    except Exception:
        pass
    return "0.0"


def _http_get(url, timeout=10):
    try:
        req = Request(url, headers={"User-Agent": "PomRecord/1.0"})
        ctx = None
        if hasattr(ssl, "create_default_context"):
            try:
                ctx = ssl.create_default_context()
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
            except Exception:
                ctx = None
        if ctx is not None:
            try:
                resp = urlopen(req, timeout=timeout, context=ctx)
            except TypeError:
                resp = urlopen(req, timeout=timeout)
        else:
            resp = urlopen(req, timeout=timeout)
        raw = resp.read()
        if isinstance(raw, bytes):
            return raw.decode("utf-8", "ignore")
        return str(raw)
    except Exception as e:
        _log("HTTP error %s: %s" % (url, e))
        return None


def _parse_version(v):
    try:
        parts = v.strip().split(".")
        return tuple(int(p) for p in parts)
    except Exception:
        return (0,)


def _is_newer(remote, local):
    try:
        return _parse_version(remote) > _parse_version(local)
    except Exception:
        return False


def check_for_update(session, silent_if_no_update=True, on_no_update=None):
    local_ver = get_version()
    state = {"done": False, "remote": None, "error": None}

    def worker():
        try:
            remote = _http_get(VERSION_URL, timeout=8)
            if remote:
                remote = remote.strip()
            state["remote"] = remote
        except Exception as e:
            state["error"] = str(e)
        state["done"] = True

    th = threading.Thread(target=worker)
    th.daemon = True
    th.start()

    poll_t = eTimer()

    def check():
        if not state["done"]:
            return
        try:
            poll_t.stop()
        except Exception:
            pass

        remote = state["remote"]
        if state["error"] or not remote:
            if not silent_if_no_update:
                session.open(MessageBox, "Update check failed:\n%s" % (state["error"] or "no response"),
                             MessageBox.TYPE_ERROR, timeout=5)
            if on_no_update:
                on_no_update()
            return

        if _is_newer(remote, local_ver):
            msg = "New version available!\n\nInstalled: %s\nAvailable: %s\n\nUpdate now?" % (local_ver, remote)
            session.openWithCallback(
                lambda answer: _do_update(session, answer),
                MessageBox, msg, MessageBox.TYPE_YESNO, timeout=30)
        else:
            if not silent_if_no_update:
                session.open(MessageBox, "You have the latest version (%s)." % local_ver,
                             MessageBox.TYPE_INFO, timeout=4)
            if on_no_update:
                on_no_update()

    # start timer after creating it
    poll_t.timeout.connect(check) if hasattr(poll_t, "timeout") else poll_t.callback.append(check)
    poll_t.start(200, False)


def _do_update(session, answer):
    if not answer:
        return
    session.open(MessageBox, "Downloading installer...", MessageBox.TYPE_INFO, timeout=3)
    state = {"done": False, "ok": False}

    def worker():
        try:
            script = _http_get(INSTALLER_URL, timeout=10)
            if script:
                tmp = "/tmp/pomrecord_installer.sh"
                with open(tmp, "w") as f:
                    f.write(script)
                os.chmod(tmp, 0o755)
                state["ok"] = True
        except Exception as e:
            _log("download error: %s" % e)
        state["done"] = True

    th = threading.Thread(target=worker)
    th.daemon = True
    th.start()

    poll_t = eTimer()

    def check():
        if not state["done"]:
            return
        try:
            poll_t.stop()
        except Exception:
            pass
        if not state["ok"]:
            session.open(MessageBox, "Failed to download installer.", MessageBox.TYPE_ERROR, timeout=5)
            return
        try:
            os.system("sh /tmp/pomrecord_installer.sh &")
            session.open(MessageBox, "Installer started. Enigma2 will restart shortly.",
                         MessageBox.TYPE_INFO, timeout=4)
        except Exception as e:
            session.open(MessageBox, "Failed to run installer:\n%s" % e, MessageBox.TYPE_ERROR, timeout=5)

    poll_t.timeout.connect(check) if hasattr(poll_t, "timeout") else poll_t.callback.append(check)
    poll_t.start(200, False)
