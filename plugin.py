# -*- coding: utf-8 -*-
"""
PomRecord - FHD Event Screen Recorder for Enigma2
- Resolution selection: 1080p / 720p
- Record naming: rec_fhd_@Vusolo_<Box>_<Image>_YYYYMMDD_HHMMSS
- Intro/Outro PNG support (ffmpeg concat)
- Neon UI (matching PomBiss style)
- Python 2 & Python 3 compatible
"""
from __future__ import print_function

import hashlib
import os
import re
import sys
import shutil
import subprocess
import threading
from time import strftime, time

try:
    import io
    _open_text = lambda p, m: io.open(p, m, encoding="utf-8")
except Exception:
    _open_text = lambda p, m: open(p, m)

from enigma import addFont, eActionMap, eConsoleAppContainer, eTimer

try:
    from enigma import getBoxType
except ImportError:
    try:
        from boxbranding import getBoxType
    except ImportError:
        try:
            from Tools.HardwareInfo import getBoxType
        except ImportError:
            def getBoxType():
                return "UnknownBox"

from Components.ActionMap import ActionMap
from Components.ConfigList import ConfigListScreen
from Components.Label import Label
from Components.ScrollLabel import ScrollLabel
from Components.config import (
    ConfigSelection,
    ConfigSubsection,
    ConfigText,
    ConfigYesNo,
    config,
    getConfigListEntry,
)
from Plugins.Plugin import PluginDescriptor
from Screens.MessageBox import MessageBox
from Screens.Screen import Screen

PLUGIN_NAME = "PomRecord"
DEVELOPER = "@Shr776"
MAIN_CHANNEL = "@VuSolo"
SUPPORT_CHANNEL = "@PomSat"
FEED_CHANNELS = "@PomFeed / @FeedHunter"
YOUTUBE_HANDLE = "@VUSOLO"
WEB_URL = "http://192.168.1.176:8776"
LOG_PATH = "/tmp/pomrecord.log"

PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))
INTRO_PNG = os.path.join(PLUGIN_DIR, "intro.png")
OUTRO_PNG = os.path.join(PLUGIN_DIR, "outro.png")
addFont(os.path.join(PLUGIN_DIR, "fonts", "ChakraPetch-Bold.ttf"), "PomRec", 100, False)

config.plugins.pomrecord = ConfigSubsection()
config.plugins.pomrecord.save_dir = ConfigText(default="/media/hdd/PomRecord", fixed_size=False)
config.plugins.pomrecord.osd_only = ConfigYesNo(default=True)
config.plugins.pomrecord.resolution = ConfigSelection(
    default="1920x1080",
    choices=[
        ("1920x1080", "1080p (Full HD)"),
        ("1280x720", "720p (HD)"),
    ],
)
config.plugins.pomrecord.keep_frames = ConfigYesNo(default=False)
config.plugins.pomrecord.use_intro_outro = ConfigYesNo(default=True)
config.plugins.pomrecord.fps = ConfigSelection(
    default="2",
    choices=[("1", "1 fps"), ("2", "2 fps"), ("4", "4 fps"), ("5", "5 fps")],
)
config.plugins.pomrecord.mode = ConfigSelection(
    default="keys", choices=[("keys", "Remote keys only"), ("timer", "Continuous")])
config.plugins.pomrecord.hold = ConfigSelection(
    default="1.5", choices=[("1", "1 sec"), ("1.5", "1.5 sec"), ("2", "2 sec"), ("3", "3 sec"), ("real", "Real time")])
config.plugins.pomrecord.cut_frames = ConfigSelection(
    default="2", choices=[(str(n), str(n)) for n in range(7)])
config.plugins.pomrecord.skip_black = ConfigYesNo(default=True)
config.plugins.pomrecord.trim = ConfigSelection(
    default="3",
    choices=[("0", "Off"), ("2", "2 sec"), ("3", "3 sec"), ("5", "5 sec"), ("8", "8 sec")],
)
config.plugins.pomrecord.debounce_ms = ConfigSelection(
    default="250",
    choices=[("150", "150 ms"), ("250", "250 ms"), ("500", "500 ms")],
)


def _log(msg):
    try:
        with _open_text(LOG_PATH, "a") as fh:
            fh.write("[%s] %s\n" % (strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


def _safe_text(value):
    if value is None:
        return ""
    try:
        if isinstance(value, unicode):
            return value.encode("utf-8", "ignore")
    except NameError:
        pass
    if isinstance(value, bytes):
        return value.decode("utf-8", "ignore") if hasattr(value, "decode") else value
    try:
        return str(value)
    except Exception:
        return ""


def _get_box_model():
    try:
        box = getBoxType()
        if box:
            return _safe_text(box)
    except Exception:
        pass
    return "UnknownBox"


def _read_file_safe(path):
    try:
        if os.path.exists(path):
            with open(path, "r") as f:
                return f.read().lower()
    except Exception:
        pass
    return ""


def _get_image_name():
    combined = " ".join([
        _read_file_safe("/etc/issue"),
        _read_file_safe("/etc/image-version"),
        _read_file_safe("/etc/os-release"),
        _read_file_safe("/etc/version"),
    ])
    if "openbh" in combined or "blackhole" in combined or "openblackhole" in combined:
        return "OpenBH"
    if "openpli" in combined:
        return "OpenPLi"
    if "openatv" in combined or "atv" in combined:
        return "OpenATV"
    if "dreamos" in combined or "dreamelite" in combined or "newenigma" in combined:
        return "DreamOS"
    if "egami" in combined:
        return "EGAMI"
    return "Unknown"


def _sanitize_filename(name):
    name = _safe_text(name)
    name = re.sub(r'[\\/:*?"<>|\s]+', "_", name)
    name = name.replace("'", "")
    name = name.strip("._")
    return name[:200] if name else "Unknown"


def _build_session_name():
    box = _sanitize_filename(_get_box_model())
    image = _sanitize_filename(_get_image_name())
    stamp = strftime("%Y%m%d_%H%M%S")
    return "rec_fhd_@Vusolo_%s_%s_%s" % (box, image, stamp)


def _run_cmd(cmd, timeout=60):
    try:
        if hasattr(subprocess, "run"):
            res = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=timeout,
            )
            return res.returncode, res.stdout, res.stderr
    except Exception:
        pass
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        out, err = proc.communicate()
        return proc.returncode, out, err
    except Exception as exc:
        return 1, b"", str(exc).encode("utf-8", "ignore")


class PomRecordEngine:
    def __init__(self):
        self.recording = False
        self.rendering = False
        self.session_dir = None
        self.count = 0
        self.last_capture_ts = 0.0
        self.hooked = False
        self.last_video = ""
        self.last_message = "Ready (BMP -> MP4)"
        self._grab_bin = self._find_grab()
        self._ffmpeg_bin = shutil.which("ffmpeg")
        self._grab_supports_size = None
        self.frames = []          # (path, time taken)
        self.paused_at = None
        self.ext = "jpg"
        self._busy_since = None
        self._pending = None
        self._again = False
        self._last_digest = None
        self._grabber = eConsoleAppContainer()
        self._grabber.appClosed.append(self._grab_done)

        self._shot_timer = eTimer()
        self._shot_timer.callback.append(self._take_screenshot)

        self._auto_timer = eTimer()
        self._auto_timer.callback.append(self._take_screenshot)

        self._start_delay_timer = eTimer()
        self._start_delay_timer.callback.append(self._begin_capture_loop)

    def _find_grab(self):
        for cand in (shutil.which("grab"), "/usr/bin/grab", "/bin/grab", "/usr/local/bin/grab"):
            if cand and os.path.exists(cand):
                return cand
        return "/usr/bin/grab"

    def _hook_remote(self):
        if self.hooked:
            return
        try:
            eActionMap.getInstance().bindAction("", -0x7FFFFFFF, self._on_key_pressed)
            self.hooked = True
        except Exception as exc:
            _log("Hook error: %s" % exc)

    def _unhook_remote(self):
        if not self.hooked:
            return
        try:
            eActionMap.getInstance().unbindAction("", self._on_key_pressed)
        except Exception as exc:
            _log("Unhook error: %s" % exc)
        self.hooked = False

    def _makedirs(self, path):
        try:
            if not os.path.exists(path):
                os.makedirs(path)
        except OSError:
            pass

    def start(self):
        if self.recording or self.rendering:
            return
        base_dir = _safe_text(config.plugins.pomrecord.save_dir.value).strip() or "/media/hdd/PomRecord"
        self._makedirs(base_dir)
        session_name = _build_session_name()
        self.session_dir = os.path.join(base_dir, session_name)
        self._makedirs(self.session_dir)

        self.count = 0
        self.frames = []
        self.paused_at = None
        self.ext = "jpg"
        self._again = False
        self._last_digest = None
        self.last_capture_ts = 0.0
        self.recording = True
        self.last_message = "Recording: %s" % os.path.basename(self.session_dir)
        _log("Start recording in %s using %s" % (self.session_dir, self._grab_bin))
        self._hook_remote()
        self._start_delay_timer.start(350, True)

    def _begin_capture_loop(self):
        if not self.recording:
            return
        self._take_screenshot()
        if config.plugins.pomrecord.mode.value == "keys":
            return            # from now on only remote keys take pictures
        fps = max(1, int(config.plugins.pomrecord.fps.value))
        interval_ms = max(200, int(1000 / fps))
        self._auto_timer.start(interval_ms, False)

    def pause(self):
        """Called while the PomRecord screen is open, so its own menu is never recorded."""
        if self.recording and self.paused_at is None:
            self.paused_at = time()

    def resume(self):
        self.paused_at = None

    def stop_and_render_async(self):
        if not self.recording:
            self.last_message = "Not recording"
            return
        # drop the last seconds: they only show the way to the stop button
        end = (self.paused_at or time()) - int(config.plugins.pomrecord.trim.value)
        self.recording = False
        self.paused_at = None
        self._start_delay_timer.stop()
        self._shot_timer.stop()
        self._auto_timer.stop()
        self._unhook_remote()

        keys_mode = config.plugins.pomrecord.mode.value == "keys"
        if keys_mode:
            cut = int(config.plugins.pomrecord.cut_frames.value)
            frames = (self.frames[:-cut] if cut else self.frames) or self.frames[:1]
        else:
            frames = [f for f in self.frames if f[1] <= end] or self.frames[:1]
        hold = config.plugins.pomrecord.hold.value
        session_dir = self.session_dir
        if not session_dir or not frames:
            self.last_message = "Stopped (0 frames captured - check /tmp/pomrecord.log)"
            return
        fps = max(1, int(config.plugins.pomrecord.fps.value))
        w, h = config.plugins.pomrecord.resolution.value.split("x")
        self.rendering = True
        self.last_message = "Creating MP4 from %d frames..." % len(frames)

        def _worker():
            try:
                list_path = os.path.join(session_dir, "_frames.txt")
                with open(list_path, "w") as fh:
                    for i, (path, taken) in enumerate(frames):
                        # real time between frames; a pause never counts for more than 3 s
                        length = frames[i + 1][1] - taken if i + 1 < len(frames) else 1.0 / fps
                        if not keys_mode:
                            length = min(max(length, 0.04), 3.0)
                        elif hold == "real":   # your own pace, but a long wait never lasts over 5 s
                            length = min(max(length, 0.3), 5.0) if i + 1 < len(frames) else 2.0
                        else:
                            length = float(hold)
                        fh.write("file '%s'\nduration %.3f\n" % (path, length))
                vf = ("scale=%s:%s:force_original_aspect_ratio=decrease,"
                      "pad=%s:%s:(ow-iw)/2:(oh-ih)/2:black,format=yuv420p") % (w, h, w, h)
                frames_mp4 = os.path.join(session_dir, "_frames.mp4")
                self._render_frames(list_path, vf, frames_mp4)
                if os.path.exists(frames_mp4) and os.path.getsize(frames_mp4) > 0:
                    self._concat_intro_outro(frames_mp4, "%s.mp4" % session_dir, w, h, session_dir)
                else:
                    self.last_message = "ffmpeg failed; frames kept (check /tmp/pomrecord.log)"
                for tmp in (frames_mp4, list_path):
                    if os.path.exists(tmp):
                        os.remove(tmp)
                if not os.listdir(session_dir):
                    os.rmdir(session_dir)
            except Exception as exc:
                _log("Render error: %s" % exc)
                self.last_message = "Render error: %s" % exc
            self.rendering = False   # the screen reads this from its own timer

        t = threading.Thread(target=_worker)
        t.daemon = True
        t.start()

    def _render_frames(self, list_path, vf_chain, out_path):
        if not self._ffmpeg_bin:
            self.last_message = "ffmpeg not installed; frames saved"
            return
        for enc_args in (["-c:v", "libx264", "-preset", "ultrafast", "-crf", "20"], ["-c:v", "mpeg4", "-q:v", "3"]):
            cmd = [self._ffmpeg_bin, "-y", "-hide_banner", "-f", "concat", "-safe", "0", "-i", list_path,
                   "-vf", vf_chain, "-r", "25"] + enc_args + [out_path]
            rc, _out, err = _run_cmd(cmd, timeout=900)
            if rc == 0 and os.path.exists(out_path) and os.path.getsize(out_path) > 0:
                return
            _log("ffmpeg failed (%s): %s" % (enc_args[1], (err or b"").decode("utf-8", "ignore")[-400:]))

    def _concat_intro_outro(self, frames_mp4, out_mp4, w, h, session_dir):
        use_io = config.plugins.pomrecord.use_intro_outro.value
        has_intro = use_io and os.path.exists(INTRO_PNG)
        has_outro = use_io and os.path.exists(OUTRO_PNG)

        if not has_intro and not has_outro:
            try:
                shutil.move(frames_mp4, out_mp4)
                self.last_video = out_mp4
                self.last_message = "Saved MP4: %s" % os.path.basename(out_mp4)
                self._cleanup_frames(session_dir)
                _log("Saved MP4 without intro/outro: %s" % out_mp4)
            except Exception as exc:
                _log("Move error: %s" % exc)
            return

        intro_mp4 = os.path.join(session_dir, "_intro.mp4")
        outro_mp4 = os.path.join(session_dir, "_outro.mp4")
        vf_io = "scale=%s:%s:force_original_aspect_ratio=decrease,pad=%s:%s:(ow-iw)/2:(oh-ih)/2:black,format=yuv420p" % (w, h, w, h)

        if has_intro:
            self._make_image_video(INTRO_PNG, 3, vf_io, intro_mp4)
        if has_outro:
            self._make_image_video(OUTRO_PNG, 5, vf_io, outro_mp4)

        parts = []
        if has_intro and os.path.exists(intro_mp4):
            parts.append(intro_mp4)
        parts.append(frames_mp4)
        if has_outro and os.path.exists(outro_mp4):
            parts.append(outro_mp4)

        if len(parts) == 1:
            try:
                shutil.move(frames_mp4, out_mp4)
                self.last_video = out_mp4
                self.last_message = "Saved MP4: %s" % os.path.basename(out_mp4)
                self._cleanup_frames(session_dir)
            except Exception:
                pass
            return

        list_file = os.path.join(session_dir, "_concat.txt")
        try:
            with open(list_file, "w") as lf:
                for p in parts:
                    lf.write("file '%s'\n" % p)
            cmd = [
                self._ffmpeg_bin, "-y", "-hide_banner",
                "-f", "concat", "-safe", "0", "-i", list_file,
                "-c", "copy", out_mp4,
            ]
            rc, _out, err = _run_cmd(cmd, timeout=300)
            if rc != 0 or not os.path.exists(out_mp4) or os.path.getsize(out_mp4) == 0:
                cmd2 = [
                    self._ffmpeg_bin, "-y", "-hide_banner",
                    "-f", "concat", "-safe", "0", "-i", list_file,
                    "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18",
                    out_mp4,
                ]
                rc2, _out2, err2 = _run_cmd(cmd2, timeout=300)
                if rc2 != 0:
                    _log("Concat failed: %s" % ((err2 or b"").decode("utf-8", "ignore")[-300:]))
                    return
            self.last_video = out_mp4
            self.last_message = "Saved MP4 with Intro/Outro: %s" % os.path.basename(out_mp4)
            self._cleanup_frames(session_dir)
            _log("Saved MP4 with intro/outro: %s" % out_mp4)
        except Exception as exc:
            _log("Concat exception: %s" % exc)
        finally:
            for tmp in (intro_mp4, outro_mp4, list_file):
                if os.path.exists(tmp):
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass

    def _make_image_video(self, png_path, duration, vf_chain, out_mp4):
        if not self._ffmpeg_bin:
            return
        cmd = [
            self._ffmpeg_bin, "-y", "-hide_banner",
            "-loop", "1", "-i", png_path,
            "-t", str(duration),
            "-vf", vf_chain,
            "-r", "25",
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18",
            "-pix_fmt", "yuv420p",
            out_mp4,
        ]
        try:
            rc, _out, err = _run_cmd(cmd, timeout=120)
            if rc != 0:
                _log("image->video failed: %s" % ((err or b"").decode("utf-8", "ignore")[-300:]))
        except Exception as exc:
            _log("image->video exception: %s" % exc)

    def _cleanup_frames(self, session_dir):
        if config.plugins.pomrecord.keep_frames.value:
            return
        try:
            for name in os.listdir(session_dir):
                if name.endswith((".bmp", ".jpg")):
                    try:
                        os.remove(os.path.join(session_dir, name))
                    except OSError:
                        pass
        except Exception:
            pass

    def _on_key_pressed(self, key, flag=0):
        # flag 0 = key down, 2 = key held (scrolling). Always return 0 so the key still works.
        if self.recording and not self.paused_at and flag in (0, 2):
            delay = int(config.plugins.pomrecord.debounce_ms.value)
            if not self._shot_timer.isActive():
                self._shot_timer.start(delay, True)
            if config.plugins.pomrecord.mode.value == "keys":
                self._auto_timer.start(delay + 1200, True)   # one more look when the screen has settled
        return 0

    def _take_screenshot(self):
        """Starts grab in the background, so the receiver's menus never freeze."""
        if not self.recording or self.paused_at or not self.session_dir:
            return
        now = time()
        if self._busy_since:
            if now - self._busy_since < 6:
                self._again = True      # take it as soon as the running grab ends
                return
            self._grabber.kill()
        path = os.path.join(self.session_dir, "frame_%05d.%s" % (int(now * 1000), self.ext))
        args = [self._grab_bin]
        if config.plugins.pomrecord.osd_only.value:
            args.append("-o")
        if self.ext == "jpg":
            args += ["-j", "90", "-r", config.plugins.pomrecord.resolution.value.split("x")[0]]
        args.append(path)
        self._busy_since = now
        self._pending = (path, now)
        if self._grabber.execute(" ".join("'%s'" % a for a in args)):
            self._busy_since = None
            self.last_message = "Could not start grab (%s)" % self._grab_bin

    def _grab_done(self, retval):
        self._busy_since = None
        if not self.recording or not self._pending:
            return
        path, taken = self._pending
        if retval == 0 and os.path.exists(path) and os.path.getsize(path) > 0:
            self._keep_or_drop(path, taken)
        elif self.ext == "jpg" and not self.frames:
            self.ext = "bmp"      # old grab without JPEG support
        else:
            self.last_message = "grab error (check /tmp/pomrecord.log)"
            _log("grab failed: %s (%s)" % (path, retval))
        if self._again:
            self._again = False
            self._shot_timer.start(100, True)

    def _keep_or_drop(self, path, taken):
        """No repeated pictures and, if wanted, no empty black screens."""
        with open(path, "rb") as fh:
            data = fh.read()
        digest = hashlib.md5(data).hexdigest()
        w, h = config.plugins.pomrecord.resolution.value.split("x")
        black = self.ext == "jpg" and config.plugins.pomrecord.skip_black.value and len(data) < int(w) * int(h) // 48
        if digest == self._last_digest or black:
            os.remove(path)
            return
        self._last_digest = digest
        self.frames.append((path, taken))
        self.count += 1


recorder = PomRecordEngine()


def _scale_skin(skin_xml):
    """Adapt 1920x1080 skin down to 1280x720 on HD screens."""
    try:
        from enigma import getDesktop
        fullhd = getDesktop(0).size().width() > 1800
    except Exception:
        fullhd = True
    if fullhd:
        return skin_xml
    f = 0.667
    def scale_pair(m):
        attr = m.group(1)
        x = m.group(2).strip()
        y = m.group(3).strip()
        nx = x if not x.lstrip("-").isdigit() else str(int(round(int(x) * f)))
        ny = y if not y.lstrip("-").isdigit() else str(int(round(int(y) * f)))
        return '%s="%s,%s"' % (attr, nx, ny)
    def scale_font(m):
        fname = m.group(1)
        fsize = int(m.group(2))
        nsize = 1 if fsize <= 1 else max(11, int(round(fsize * f)))
        return 'font="%s;%d"' % (fname, nsize)
    out = re.sub(r'(position|size)="([^,"]+),([^"]+)"', scale_pair, skin_xml)
    out = re.sub(r'font="([^;"]+);(\d+)"', scale_font, out)
    return out


HELP_TEXT = """HOW TO USE POMRECORD

RED      Start recording. The plugin closes and you are back on TV.
YELLOW   Stop and create the MP4 video.
GREEN    Save your settings.
MENU     Show this help.

Quick start/stop: open the Extensions menu and choose "PomRecord: Start / Stop".
Recording is paused while the PomRecord screen is open.

RECORD MODE
Remote keys only: a picture is taken after each remote key. Idle time adds nothing.
Continuous: pictures are taken all the time (bigger files).

SECONDS PER PICTURE (keys mode)
1 - 3 sec: each picture stays this long. Use 2 or 3 sec for tutorials.
Real time: follows the pace of your key presses (longest wait 5 sec).

CUT LAST PICTURES ON STOP: removes your way to the stop button.
SKIP BLACK SCREENS: leaves out empty pictures.
OSD ONLY: yes = menus only, no = menus and the live channel picture.
DELAY AFTER KEY: use 500 ms if menus are captured before they finish opening.
USE INTRO/OUTRO: adds intro.png and outro.png to the video.
KEEP FRAMES: keeps the single pictures after the video is made.
VIDEO FPS (continuous): pictures per second in Continuous mode.
CUT END ON STOP (continuous): seconds removed from the end.

The video is saved in the Save folder. Log file: /tmp/pomrecord.log
GitHub: github.com/Shr776
"""


class PomRecordHelp(Screen):
    RAW_SKIN = """
    <screen name="PomRecordHelp" position="0,0" size="1920,1080" flags="wfNoBorder" backgroundColor="#0f0a20">
        <eLabel position="60,40" size="1800,6" backgroundColor="#ff1e96" />
        <widget name="text" position="100,80" size="1720,900" font="PomRec;30" foregroundColor="#ffffff" backgroundColor="#0f0a20" />
        <eLabel position="100,1000" size="1720,50" text="UP / DOWN : scroll          EXIT / OK : back" font="PomRec;28" foregroundColor="#00e5ff" halign="center" transparent="1" />
    </screen>
    """

    def __init__(self, session):
        self.skin = _scale_skin(self.RAW_SKIN)
        Screen.__init__(self, session)
        self["text"] = ScrollLabel(HELP_TEXT)
        self["actions"] = ActionMap(["OkCancelActions", "DirectionActions"], {
            "ok": self.close, "cancel": self.close,
            "up": self["text"].pageUp, "down": self["text"].pageDown}, -2)


class PomRecordScreen(ConfigListScreen, Screen):
    RAW_SKIN = """
    <screen name="PomRecordScreen" position="0,0" size="1920,1080" flags="wfNoBorder" backgroundColor="#07071a">
        <ePixmap position="0,0" size="1920,1080" pixmap="__PLUGIN_DIR__/bg.png" scale="1" zPosition="0" />
        <widget source="global.CurrentTime" render="Label" position="1500,45" size="360,72" font="PomRec;60" foregroundColor="#ffe600" halign="right" valign="center" transparent="1" zPosition="2"><convert type="ClockToText">Format:%H:%M:%S</convert></widget>
        <widget source="global.CurrentTime" render="Label" position="1400,118" size="460,40" font="PomRec;28" foregroundColor="#00e5ff" halign="right" valign="center" transparent="1" zPosition="2"><convert type="ClockToText">Format:%A %d-%m-%Y</convert></widget>
        <widget name="rec_blink" position="70,225" size="400,80" font="PomRec;48" foregroundColor="#ff2a4d" halign="center" valign="center" transparent="1" zPosition="2" />
        <widget name="status" position="500,225" size="1340,80" font="PomRec;28" foregroundColor="#ffffff" halign="left" valign="center" transparent="1" zPosition="2" />
        <widget name="config" position="80,370" size="1120,480" font="Regular;32" itemHeight="60" scrollbarMode="showOnDemand" transparent="1" foregroundColor="#e8ecff" backgroundColorSelected="#e0115f" foregroundColorSelected="#ffffff" zPosition="2" />
        <widget name="frames" position="1300,420" size="500,80" font="PomRec;64" foregroundColor="#00ff88" halign="center" valign="center" transparent="1" zPosition="2" />
        <widget name="duration" position="1300,580" size="500,80" font="PomRec;64" foregroundColor="#ffe600" halign="center" valign="center" transparent="1" zPosition="2" />
        <widget name="free" position="1300,740" size="500,80" font="PomRec;56" foregroundColor="#00e5ff" halign="center" valign="center" transparent="1" zPosition="2" />
        <widget name="btn_record" position="60,900" size="580,80" font="PomRec;36" foregroundColor="#ffffff" halign="center" valign="center" transparent="1" zPosition="2" />
        <widget name="btn_save" position="670,900" size="580,80" font="PomRec;36" foregroundColor="#ffffff" halign="center" valign="center" transparent="1" zPosition="2" />
        <widget name="btn_stop" position="1280,900" size="580,80" font="PomRec;36" foregroundColor="#111111" halign="center" valign="center" transparent="1" zPosition="2" />
        <widget name="hint" position="900,80" size="360,50" font="PomRec;30" foregroundColor="#ffe600" halign="center" valign="center" transparent="1" zPosition="2" />
        <widget name="footer" position="60,1010" size="1800,45" font="PomRec;26" foregroundColor="#b9c4ff" halign="center" valign="center" transparent="1" zPosition="2" />
    </screen>
    """

    def __init__(self, session):
        self.skin = _scale_skin(self.RAW_SKIN.replace("__PLUGIN_DIR__", PLUGIN_DIR))
        Screen.__init__(self, session)
        self.list = []
        ConfigListScreen.__init__(self, self.list, session=session)

        self._blink_on = True
        for name in ("rec_blink", "status", "frames", "duration", "free"):
            self[name] = Label("")
        self["btn_record"] = Label("RED  -  START RECORD")
        self["btn_save"] = Label("GREEN  -  SAVE SETTINGS")
        self["btn_stop"] = Label("YELLOW  -  STOP & SAVE VIDEO")
        self["hint"] = Label("MENU  -  HELP")
        self["footer"] = Label("Developer %s   |   %s   |   %s   |   YouTube %s   |   GitHub github.com/Shr776" % (DEVELOPER, MAIN_CHANNEL, SUPPORT_CHANNEL, YOUTUBE_HANDLE))
        recorder.pause()
        self.onClose.append(recorder.resume)

        self["actions"] = ActionMap(
            ["ColorActions", "OkCancelActions", "MenuActions"],
            {
                "red": self.ask_start_record,
                "menu": self.show_help,
                "yellow": self.ask_stop_record,
                "green": self.save_settings,
                "cancel": self.close,
            },
            -2,
        )

        self._ui_timer = eTimer()
        self._ui_timer.callback.append(self._tick_ui)
        self._ui_timer.start(500, False)

        self._build_list()
        self._refresh_status()

    def close(self):
        self._ui_timer.stop()
        Screen.close(self)

    def _build_list(self):
        self.list = [
            getConfigListEntry("Record mode", config.plugins.pomrecord.mode),
            getConfigListEntry("Seconds per picture (keys mode)", config.plugins.pomrecord.hold),
            getConfigListEntry("Cut last pictures on stop (keys)", config.plugins.pomrecord.cut_frames),
            getConfigListEntry("Skip black screens", config.plugins.pomrecord.skip_black),
            getConfigListEntry("Save folder", config.plugins.pomrecord.save_dir),
            getConfigListEntry("Resolution", config.plugins.pomrecord.resolution),
            getConfigListEntry("OSD only (-o)", config.plugins.pomrecord.osd_only),
            getConfigListEntry("Use Intro/Outro", config.plugins.pomrecord.use_intro_outro),
            getConfigListEntry("Keep BMP frames", config.plugins.pomrecord.keep_frames),
            getConfigListEntry("Video FPS (continuous)", config.plugins.pomrecord.fps),
            getConfigListEntry("Delay after key (ms)", config.plugins.pomrecord.debounce_ms),
            getConfigListEntry("Cut end on stop (continuous)", config.plugins.pomrecord.trim),
        ]
        self["config"].setList(self.list)

    def _tick_ui(self):
        self._blink_on = not self._blink_on
        self._refresh_status()

    def _refresh_status(self):
        if recorder.rendering:
            badge, state = "SAVING...", "Creating the video, please wait"
        elif recorder.recording:
            badge, state = ("\xe2\x97\x8f REC" if str is bytes else "\u25cf REC") if self._blink_on else "  REC", "Recording is paused while this screen is open"
        else:
            badge, state = "READY", "Press RED to start"
        self["rec_blink"].setText(badge)
        self["status"].setText(_safe_text("%s\n%s" % (state, recorder.last_message)))
        self["frames"].setText("%d" % recorder.count)
        if config.plugins.pomrecord.mode.value == "keys":
            hold = config.plugins.pomrecord.hold.value
            if hold == "real":
                times = [f[1] for f in recorder.frames]
                seconds = int(sum(min(max(b - a, 0.3), 5.0) for a, b in zip(times, times[1:])) + (2 if times else 0))
            else:
                seconds = int(recorder.count * float(hold))
        else:
            seconds = int(recorder.frames[-1][1] - recorder.frames[0][1]) if recorder.frames else 0
        self["duration"].setText("%02d:%02d" % (seconds // 60, seconds % 60))
        try:
            disk = os.statvfs(os.path.dirname(config.plugins.pomrecord.save_dir.value.rstrip("/")) or "/")
            self["free"].setText("%.1f GB" % (disk.f_bavail * disk.f_frsize / 1073741824.0))
        except OSError:
            self["free"].setText("-")

    def show_help(self):
        self.session.open(PomRecordHelp)

    def save_settings(self):
        for item in self["config"].list:
            item[1].save()
        config.plugins.pomrecord.save_dir.save()
        config.plugins.pomrecord.resolution.save()
        config.plugins.pomrecord.osd_only.save()
        config.plugins.pomrecord.use_intro_outro.save()
        config.plugins.pomrecord.keep_frames.save()
        config.plugins.pomrecord.fps.save()
        config.plugins.pomrecord.debounce_ms.save()
        config.plugins.pomrecord.trim.save()
        config.plugins.pomrecord.mode.save()
        config.plugins.pomrecord.hold.save()
        config.plugins.pomrecord.cut_frames.save()
        config.plugins.pomrecord.skip_black.save()
        recorder.last_message = "Settings saved"
        self._refresh_status()

    def ask_start_record(self):
        if recorder.recording:
            self.session.open(MessageBox, "Recording is already active.", MessageBox.TYPE_INFO, timeout=3)
            return
        self.session.openWithCallback(
            self._on_confirm_start,
            MessageBox,
            "Start FHD key-triggered screen recording?",
            MessageBox.TYPE_YESNO,
        )

    def _on_confirm_start(self, confirmed):
        if confirmed:
            self.save_settings()
            recorder.start()
            self.close()      # back to TV; recording begins

    def ask_stop_record(self):
        if not recorder.recording:
            self.session.open(MessageBox, "No active recording to stop.", MessageBox.TYPE_INFO, timeout=3)
            return
        recorder.stop_and_render_async()      # no question box: stop at once
        self._refresh_status()


def quick_toggle(session, **kwargs):
    """Extensions menu: start or stop without opening the plugin."""
    if recorder.recording:
        recorder.stop_and_render_async()
        text = "Recording stopped, creating the video"
    elif recorder.rendering:
        text = "Still creating the last video"
    else:
        recorder.start()
        text = "Recording started"
    session.open(MessageBox, text, MessageBox.TYPE_INFO, timeout=1)


def main(session, **kwargs):
    session.open(PomRecordScreen)


def Plugins(**kwargs):
    return [
        PluginDescriptor(
            name=PLUGIN_NAME,
            description="Key-triggered 1920x1080 screen recorder & MP4 builder",
            where=PluginDescriptor.WHERE_PLUGINMENU,
            icon="plugin.png",
            fnc=main,
        ),
        PluginDescriptor(name="PomRecord: Start / Stop", where=PluginDescriptor.WHERE_EXTENSIONSMENU, fnc=quick_toggle),
    ]