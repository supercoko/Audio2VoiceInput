# -*- coding: utf-8 -*-
"""
Audio2QQVoice —— 把本地音频文件播放到虚拟声卡(VB-CABLE)，让 QQ 语音/通话把它当成麦克风。

用法：
    1. 安装 VB-CABLE 虚拟声卡（见 README）。
    2. 运行本程序，"输出设备"选择 "CABLE Input (VB-Audio Virtual Cable)"。
    3. 在 QQ 设置里把"麦克风"改成 "CABLE Output (VB-Audio Virtual Cable)"。
    4. 添加音频文件，点播放 —— 通话对方就能听到。

依赖：numpy, sounddevice, soundfile (见 requirements.txt)
"""

import os
import threading
import traceback

import numpy as np
import sounddevice as sd
import soundfile as sf

import tkinter as tk
from tkinter import ttk, filedialog, messagebox


SUPPORTED_EXTS = (".mp3", ".wav", ".flac", ".ogg", ".aiff", ".aif", ".m4a", ".wma")
REPEAT_NONE, REPEAT_ONE, REPEAT_ALL = "none", "one", "all"


def fmt_time(seconds: float) -> str:
    if seconds is None or seconds < 0 or seconds != seconds:  # NaN guard
        seconds = 0
    seconds = int(seconds)
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def resample(data: np.ndarray, sr_in: int, sr_out: int) -> np.ndarray:
    """简单线性重采样（对语音/休闲播放足够）。data 形状 (N, ch)。"""
    if sr_in == sr_out:
        return data
    n_in = data.shape[0]
    if n_in == 0:
        return data
    n_out = int(round(n_in * sr_out / sr_in))
    x_old = np.linspace(0.0, 1.0, n_in, endpoint=False)
    x_new = np.linspace(0.0, 1.0, n_out, endpoint=False)
    out = np.empty((n_out, data.shape[1]), dtype=np.float32)
    for c in range(data.shape[1]):
        out[:, c] = np.interp(x_new, x_old, data[:, c]).astype(np.float32)
    return out


def adapt_channels(data: np.ndarray, target_ch: int) -> np.ndarray:
    """把 (N, src_ch) 适配成 (N, target_ch)。单声道复制到所有声道；多声道截断/补齐。"""
    src_ch = data.shape[1]
    if src_ch == target_ch:
        return data
    if src_ch == 1:
        return np.repeat(data, target_ch, axis=1)
    if src_ch > target_ch:
        return data[:, :target_ch].copy()
    # src_ch < target_ch（且 src_ch>1）：补最后一个声道
    pad = np.repeat(data[:, -1:], target_ch - src_ch, axis=1)
    return np.concatenate([data, pad], axis=1)


class StreamPlayer:
    """单个输出流 + 播放游标。供主输出和监听各持有一个实例。"""

    def __init__(self, buf: np.ndarray, samplerate: int, device, channels: int,
                 gain_getter, on_finish=None):
        self.buf = buf
        self.samplerate = samplerate
        self.device = device
        self.channels = channels
        self.gain_getter = gain_getter
        self.on_finish = on_finish
        self.pos = 0
        self._lock = threading.Lock()
        self.stream = sd.OutputStream(
            samplerate=samplerate,
            device=device,
            channels=channels,
            dtype="float32",
            callback=self._callback,
            finished_callback=self._finished,
        )

    def _callback(self, outdata, frames, time_info, status):
        with self._lock:
            pos = self.pos
            end = min(pos + frames, len(self.buf))
            n = end - pos
            gain = self.gain_getter()
            if n > 0:
                outdata[:n] = self.buf[pos:end] * gain
            if n < frames:
                outdata[n:] = 0
            self.pos = end
        if end >= len(self.buf):
            raise sd.CallbackStop

    def _finished(self):
        if self.on_finish:
            self.on_finish()

    def start(self):
        self.stream.start()

    def stop(self):
        try:
            self.stream.stop()
        except Exception:
            pass

    def close(self):
        try:
            self.stream.close()
        except Exception:
            pass

    def seek_frame(self, frame: int):
        with self._lock:
            self.pos = max(0, min(frame, len(self.buf)))


class Player:
    """播放引擎：加载文件、驱动主输出流（必选）和监听流（可选）。"""

    def __init__(self):
        self.raw = None          # 原始数据 (N, ch) float32
        self.file_sr = None
        self.duration = 0.0
        self.path = None

        self.main = None         # StreamPlayer -> 虚拟声卡
        self.monitor = None      # StreamPlayer -> 本机扬声器(可选)
        self.gain = 1.0
        self._finished_flag = threading.Event()

    # ---- 加载 ----
    def load(self, path):
        data, sr = sf.read(path, dtype="float32", always_2d=True)
        self.raw = data
        self.file_sr = sr
        self.duration = len(data) / sr if sr else 0.0
        self.path = path

    # ---- 播放控制 ----
    def _build_buf(self, device):
        info = sd.query_devices(device)
        max_out = int(info["max_output_channels"]) or 2
        target_ch = min(2, max_out) if max_out >= 1 else 2
        target_ch = max(1, target_ch)

        # 选采样率：优先用文件原始采样率，不支持则退回设备默认采样率并重采样
        target_sr = self.file_sr
        try:
            sd.check_output_settings(device=device, samplerate=self.file_sr,
                                     channels=target_ch, dtype="float32")
        except Exception:
            target_sr = int(info.get("default_samplerate") or 48000)

        buf = adapt_channels(self.raw, target_ch)
        buf = resample(buf, self.file_sr, target_sr)
        return np.ascontiguousarray(buf, dtype=np.float32), target_sr, target_ch

    def start(self, device, monitor_device=None):
        self.stop()
        self._finished_flag.clear()

        buf, sr, ch = self._build_buf(device)
        self.main = StreamPlayer(buf, sr, device, ch,
                                 gain_getter=lambda: self.gain,
                                 on_finish=self._on_main_finish)
        self.main.start()

        if monitor_device is not None:
            try:
                mbuf, msr, mch = self._build_buf(monitor_device)
                self.monitor = StreamPlayer(mbuf, msr, monitor_device, mch,
                                            gain_getter=lambda: self.gain)
                self.monitor.start()
            except Exception:
                # 监听失败不影响主输出
                traceback.print_exc()
                self.monitor = None

    def _on_main_finish(self):
        # 仅当确实播到结尾才算自然结束（stop() 也会触发 finished_callback）
        if self.main and self.main.pos >= len(self.main.buf):
            self._finished_flag.set()

    def pause(self):
        if self.main:
            self.main.stop()
        if self.monitor:
            self.monitor.stop()

    def resume(self):
        if self.main:
            self.main.start()
        if self.monitor:
            self.monitor.start()

    def stop(self):
        if self.main:
            self.main.stop()
            self.main.close()
            self.main = None
        if self.monitor:
            self.monitor.stop()
            self.monitor.close()
            self.monitor = None

    def seek_fraction(self, frac):
        if not self.main:
            return
        frame = int(frac * len(self.main.buf))
        self.main.seek_frame(frame)
        if self.monitor:
            mframe = int(frac * len(self.monitor.buf))
            self.monitor.seek_frame(mframe)

    @property
    def position_seconds(self):
        if self.main and self.main.samplerate:
            return self.main.pos / self.main.samplerate
        return 0.0

    @property
    def is_active(self):
        return self.main is not None and self.main.stream.active

    @property
    def finished(self):
        return self._finished_flag.is_set()


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Audio2QQVoice —— 把音频送进 QQ 语音")
        self.geometry("680x560")
        self.minsize(620, 520)

        self.player = Player()
        self.playlist = []          # 文件路径列表
        self.current_index = -1
        self.repeat_mode = tk.StringVar(value=REPEAT_NONE)
        self.monitor_enabled = tk.BooleanVar(value=False)
        self.volume = tk.DoubleVar(value=100.0)
        self._seeking = False
        self._paused = False

        self.output_devices = []    # [(index, label)]
        self.monitor_devices = []

        self._build_ui()
        self.refresh_devices()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(50, self._tick)

    # ---------- UI ----------
    def _build_ui(self):
        pad = dict(padx=8, pady=4)

        # 设备区
        dev = ttk.LabelFrame(self, text="① 输出设备（选 CABLE Input → 送进 QQ）")
        dev.pack(fill="x", **pad)

        row = ttk.Frame(dev); row.pack(fill="x", padx=6, pady=4)
        ttk.Label(row, text="输出到：").pack(side="left")
        self.device_combo = ttk.Combobox(row, state="readonly", width=46)
        self.device_combo.pack(side="left", padx=4)
        ttk.Button(row, text="刷新设备", command=self.refresh_devices).pack(side="left", padx=4)

        row2 = ttk.Frame(dev); row2.pack(fill="x", padx=6, pady=4)
        ttk.Checkbutton(row2, text="同时用本机扬声器监听", variable=self.monitor_enabled,
                        command=self._on_monitor_toggle).pack(side="left")
        self.monitor_combo = ttk.Combobox(row2, state="disabled", width=40)
        self.monitor_combo.pack(side="left", padx=4)

        # 播放列表
        plist = ttk.LabelFrame(self, text="② 音频文件")
        plist.pack(fill="both", expand=True, **pad)

        btns = ttk.Frame(plist); btns.pack(fill="x", padx=6, pady=4)
        ttk.Button(btns, text="添加文件", command=self.add_files).pack(side="left", padx=2)
        ttk.Button(btns, text="移除选中", command=self.remove_selected).pack(side="left", padx=2)
        ttk.Button(btns, text="清空", command=self.clear_list).pack(side="left", padx=2)
        ttk.Label(btns, text="（双击列表项播放）").pack(side="left", padx=8)

        body = ttk.Frame(plist); body.pack(fill="both", expand=True, padx=6, pady=4)
        self.listbox = tk.Listbox(body, activestyle="dotbox")
        sb = ttk.Scrollbar(body, orient="vertical", command=self.listbox.yview)
        self.listbox.configure(yscrollcommand=sb.set)
        self.listbox.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.listbox.bind("<Double-Button-1>", lambda e: self.play_selected())

        # 进度
        prog = ttk.Frame(self); prog.pack(fill="x", **pad)
        self.time_cur = ttk.Label(prog, text="00:00", width=6)
        self.time_cur.pack(side="left")
        self.progress = ttk.Scale(prog, from_=0.0, to=1.0, orient="horizontal")
        self.progress.pack(side="left", fill="x", expand=True, padx=6)
        self.progress.bind("<ButtonPress-1>", lambda e: setattr(self, "_seeking", True))
        self.progress.bind("<ButtonRelease-1>", self._on_seek_release)
        self.time_tot = ttk.Label(prog, text="00:00", width=6)
        self.time_tot.pack(side="left")

        # 控制
        ctrl = ttk.Frame(self); ctrl.pack(fill="x", **pad)
        ttk.Button(ctrl, text="⏮", width=4, command=self.prev_track).pack(side="left", padx=2)
        self.play_btn = ttk.Button(ctrl, text="▶ 播放", width=10, command=self.toggle_play)
        self.play_btn.pack(side="left", padx=2)
        ttk.Button(ctrl, text="⏹ 停止", width=8, command=self.stop).pack(side="left", padx=2)
        ttk.Button(ctrl, text="⏭", width=4, command=self.next_track).pack(side="left", padx=2)

        ttk.Label(ctrl, text="  重复：").pack(side="left")
        rep = ttk.Frame(ctrl); rep.pack(side="left")
        ttk.Radiobutton(rep, text="否", value=REPEAT_NONE, variable=self.repeat_mode).pack(side="left")
        ttk.Radiobutton(rep, text="单曲", value=REPEAT_ONE, variable=self.repeat_mode).pack(side="left")
        ttk.Radiobutton(rep, text="列表", value=REPEAT_ALL, variable=self.repeat_mode).pack(side="left")

        vol = ttk.Frame(self); vol.pack(fill="x", **pad)
        ttk.Label(vol, text="音量：").pack(side="left")
        self.vol_scale = ttk.Scale(vol, from_=0, to=150, orient="horizontal",
                                   variable=self.volume, command=self._on_volume)
        self.vol_scale.pack(side="left", fill="x", expand=True, padx=6)
        self.vol_label = ttk.Label(vol, text="100%", width=5)
        self.vol_label.pack(side="left")

        # 状态栏
        self.status = ttk.Label(self, anchor="w", relief="sunken",
                                text="提示：QQ → 设置 → 音视频通话 → 麦克风 选 “CABLE Output”。")
        self.status.pack(fill="x", side="bottom")

    # ---------- 设备 ----------
    def refresh_devices(self):
        devices = sd.query_devices()
        try:
            hostapis = sd.query_hostapis()
        except Exception:
            hostapis = []

        self.output_devices = []
        for i, d in enumerate(devices):
            if d["max_output_channels"] > 0:
                api = hostapis[d["hostapi"]]["name"] if hostapis else ""
                label = f"{i}: {d['name']} [{api}]"
                self.output_devices.append((i, label))

        labels = [lbl for _, lbl in self.output_devices]
        self.device_combo["values"] = labels
        self.monitor_combo["values"] = labels

        # 自动选中 CABLE Input
        cable_idx = next((k for k, (_, lbl) in enumerate(self.output_devices)
                          if "cable input" in lbl.lower()), None)
        if cable_idx is not None:
            self.device_combo.current(cable_idx)
            self.status.config(text="已检测到 VB-CABLE。QQ 麦克风请选 “CABLE Output”。")
        elif labels:
            self.device_combo.current(0)
            self.status.config(
                text="未检测到 VB-CABLE！请先安装（见 README），否则 QQ 收不到声音。")

        # 监听默认选系统默认输出
        try:
            default_out = sd.default.device[1]
        except Exception:
            default_out = None
        mon_idx = next((k for k, (idx, _) in enumerate(self.output_devices)
                        if idx == default_out), 0 if labels else None)
        if mon_idx is not None:
            self.monitor_combo.current(mon_idx)

    def _selected_device(self, combo, devlist):
        sel = combo.current()
        if sel < 0 or sel >= len(devlist):
            return None
        return devlist[sel][0]

    def _on_monitor_toggle(self):
        self.monitor_combo.config(state="readonly" if self.monitor_enabled.get() else "disabled")

    # ---------- 播放列表 ----------
    def add_files(self):
        paths = filedialog.askopenfilenames(
            title="选择音频文件",
            filetypes=[("音频文件", " ".join("*" + e for e in SUPPORTED_EXTS)),
                       ("所有文件", "*.*")])
        for p in paths:
            self.playlist.append(p)
            self.listbox.insert("end", os.path.basename(p))

    def remove_selected(self):
        sel = list(self.listbox.curselection())
        for i in reversed(sel):
            self.listbox.delete(i)
            del self.playlist[i]
            if i == self.current_index:
                self.current_index = -1
            elif i < self.current_index:
                self.current_index -= 1

    def clear_list(self):
        self.stop()
        self.listbox.delete(0, "end")
        self.playlist.clear()
        self.current_index = -1

    # ---------- 播放控制 ----------
    def play_selected(self):
        sel = self.listbox.curselection()
        if sel:
            self.play_index(sel[0])

    def play_index(self, index):
        if index < 0 or index >= len(self.playlist):
            return
        device = self._selected_device(self.device_combo, self.output_devices)
        if device is None:
            messagebox.showwarning("没有输出设备", "请先选择输出设备。")
            return
        monitor = None
        if self.monitor_enabled.get():
            monitor = self._selected_device(self.monitor_combo, self.output_devices)

        try:
            self.player.load(self.playlist[index])
            self.player.gain = self.volume.get() / 100.0
            self.player.start(device, monitor)
        except Exception as e:
            traceback.print_exc()
            messagebox.showerror("播放失败", f"{e}")
            return

        self.current_index = index
        self._paused = False
        self.listbox.selection_clear(0, "end")
        self.listbox.selection_set(index)
        self.listbox.activate(index)
        self.play_btn.config(text="⏸ 暂停")
        self.time_tot.config(text=fmt_time(self.player.duration))
        self.status.config(text=f"正在播放：{os.path.basename(self.playlist[index])}")

    def toggle_play(self):
        if self.player.main is None:
            # 没有在播 -> 播放选中项或第一项
            sel = self.listbox.curselection()
            idx = sel[0] if sel else (0 if self.playlist else -1)
            self.play_index(idx)
            return
        if self._paused:
            self.player.resume()
            self._paused = False
            self.play_btn.config(text="⏸ 暂停")
        else:
            self.player.pause()
            self._paused = True
            self.play_btn.config(text="▶ 播放")

    def stop(self):
        self.player.stop()
        self._paused = False
        self.play_btn.config(text="▶ 播放")
        self.progress.set(0)
        self.time_cur.config(text="00:00")

    def next_track(self):
        if not self.playlist:
            return
        nxt = (self.current_index + 1) % len(self.playlist)
        self.play_index(nxt)

    def prev_track(self):
        if not self.playlist:
            return
        prv = (self.current_index - 1) % len(self.playlist)
        self.play_index(prv)

    def _auto_advance(self):
        mode = self.repeat_mode.get()
        if mode == REPEAT_ONE:
            self.play_index(self.current_index)
        elif mode == REPEAT_ALL:
            self.next_track()
        else:
            if self.current_index + 1 < len(self.playlist):
                self.next_track()
            else:
                self.stop()

    # ---------- 进度/音量 ----------
    def _on_seek_release(self, _event):
        if self.player.main is not None:
            self.player.seek_fraction(self.progress.get())
        self._seeking = False

    def _on_volume(self, _value):
        v = self.volume.get()
        self.vol_label.config(text=f"{int(v)}%")
        self.player.gain = v / 100.0

    def _tick(self):
        if self.player.main is not None and not self._paused:
            if self.player.finished:
                self._auto_advance()
            else:
                dur = self.player.duration or 1
                frac = min(1.0, self.player.position_seconds / dur)
                if not self._seeking:
                    self.progress.set(frac)
                self.time_cur.config(text=fmt_time(self.player.position_seconds))
        self.after(50, self._tick)

    def _on_close(self):
        try:
            self.player.stop()
        finally:
            self.destroy()


if __name__ == "__main__":
    App().mainloop()
