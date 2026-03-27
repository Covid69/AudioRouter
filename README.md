# Multi-Output Audio Router

Play audio on **multiple output devices simultaneously** — hear your videos, music, and games on both your speakers and headphones at the same time.

Built with **PySide6** (Qt) and **sounddevice** (PortAudio). Works on Windows and Linux.

## How It Works

| Platform | Strategy |
|----------|----------|
| **Windows** | Uses WASAPI loopback to passively capture audio from your default output device, then mirrors it to all additional outputs you add. Your default device keeps working normally. |
| **Linux** | Creates a virtual PulseAudio/PipeWire sink called **"Audio Router"**, sets it as default, then routes audio from it to all real output devices you add. Restores original default on exit. |

No manual source configuration needed — it's fully automatic.

## Features

- Zero-config system audio capture (auto WASAPI loopback / virtual sink)
- Route to multiple outputs at once (speakers + headphones + more)
- Per-output volume sliders and mute toggles
- Real-time VU meter
- Dark themed UI

## Install

```bash
python -m venv venv

# Windows
venv\Scripts\activate
# Linux
source venv/bin/activate

pip install -r requirements.txt
```

### Linux extra: PortAudio system library

```bash
# Debian / Ubuntu
sudo apt install libportaudio2

# Fedora
sudo dnf install portaudio

# Arch
sudo pacman -S portaudio
```

## Run

```bash
python main.py
```

## Usage

1. Launch the app — system audio capture is set up automatically.
2. **Add output devices** — pick speakers, headphones, etc. and click **+ Add Output**.
3. Adjust per-output volume or mute as needed.
4. Click **▶ Start** — audio now plays on all added outputs simultaneously.
5. Click **■ Stop** to stop. On Linux, the original default sink is restored on exit.

### Windows note

Your default output device (e.g. speakers) keeps playing audio normally — WASAPI loopback is a passive tap. The output list shows your *other* devices (e.g. headphones) that you want to mirror audio to. The default device is excluded from the list to prevent feedback.

### Linux note

The app creates a virtual sink and sets it as default, so all apps automatically route through it. When the app exits, the original default is restored and audio streams are moved back.
