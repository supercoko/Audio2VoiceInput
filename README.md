# Audio2QQVoice

把本地音频文件（MP3 / WAV / FLAC / OGG …）播放到一块**虚拟声卡**，让 **PC 版 QQ 语音/通话**把它当成麦克风输入——这样通话对方就能听到你播放的音频。

原理：QQ 只能从「麦克风」读取声音。我们用虚拟声卡 **VB-CABLE**（它同时是一个「播放设备」和一个「录音设备」）：本程序把音频播放到 `CABLE Input`，QQ 的麦克风选 `CABLE Output`，声音就这样「流」进了通话。

```
本程序 ──播放──▶ CABLE Input ╮
                            ├─(VB-CABLE 虚拟声卡)
QQ 麦克风 ◀──录音── CABLE Output ╯
```

---

## 一、安装 VB-CABLE（只需一次）

1. 打开官网下载：https://vb-audio.com/Cable/ （免费，"VB-CABLE Driver"）。
2. 解压压缩包，**右键 `VBCABLE_Setup_x64.exe` → 以管理员身份运行**，点 "Install Driver"。
3. 安装完成后**重启电脑**（重要，否则设备可能不出现）。
4. 重启后，Windows「声音」设置里会多出两个设备：
   - 播放设备：`CABLE Input (VB-Audio Virtual Cable)`
   - 录音设备：`CABLE Output (VB-Audio Virtual Cable)`

> 想要"自己边说话边放音乐"等更复杂的混音，可改用 VoiceMeeter（同一家），原理类似。

## 二、安装本程序依赖

```bat
pip install -r requirements.txt
```

（numpy / sounddevice / soundfile，均为纯 pip 安装，soundfile 自带的 libsndfile 已支持 MP3。）

## 三、运行

双击 `run.bat`，或命令行：

```bat
python audio2qqvoice.py
```

## 四、配置 QQ 麦克风

PC 版 QQ / TIM：
- **设置 → 音视频通话（或"语音视频"）→ 麦克风**，选择 **`CABLE Output (VB-Audio Virtual Cable)`**。
- 频道/群语音同理，把输入设备改成 `CABLE Output`。

> 配完后你自己的真麦克风就不再进通话了。需要恢复时把麦克风改回原来的设备即可。

## 五、使用步骤

1. 程序顶部「输出设备」选 **`CABLE Input (VB-Audio Virtual Cable)`**（程序会自动尝试帮你选好）。
2. 点「添加文件」选音频，或把多首加入列表。
3. 选中后点「▶ 播放」（或双击列表项）。QQ 通话对方即可听到。
4. 勾选「**同时用本机扬声器监听**」并选你的扬声器/耳机，可以自己也听到正在播什么。
5. 支持：暂停/停止、上一首/下一首、拖动进度条、音量、单曲/列表循环。

## 常见问题

- **程序里看不到 CABLE 设备 / 状态栏提示未检测到**：VB-CABLE 没装好或没重启。装完务必重启，再点程序里的「刷新设备」。
- **对方听不到声音**：检查 ① 输出设备是不是选了 `CABLE Input`；② QQ 麦克风是不是选了 `CABLE Output`（注意 Input/Output 别选反）；③ 音量不为 0；④ QQ 没把麦克风静音。
- **对方说太小声/破音**：调本程序音量滑块，或 Windows 声音设置里调 `CABLE Output` 的录制电平。
- **想边放音频边自己说话**：本工具只负责"放文件"。要混入真人语音，需要 VoiceMeeter 之类的混音方案（后续可扩展）。
- **MP3 打不开**：极少数旧环境的 soundfile 不带 MP3，`pip install -U soundfile` 升级即可（本机已确认支持）。

## 文件说明

| 文件 | 作用 |
|------|------|
| `audio2qqvoice.py` | GUI 主程序 |
| `requirements.txt` | Python 依赖 |
| `run.bat` | 双击启动 |
