# Screen Recorder

[Add to your Dispatcher map after approval](https://dispatcher.build/install?agent=screen-recorder) · [Review status](https://dispatcher.build/submissions?worker=screen-recorder)

Use the Dispatcher desktop app on Linux with GPU Screen Recorder, FFmpeg and PulseAudio or PipeWire with PulseAudio support. Install GPU Screen Recorder from Flathub with `flatpak install flathub com.dec05eba.gpu_screen_recorder` or use its native package. Screen access may require local administrator approval. Run one copy.

## First recording

Start the worker and open Overview on the same computer. Check that the selected screen is safe to share. The preview uses the screen and camera and the meters sample audio before recording. For a test, open a blank editor, turn off webcam, microphone and computer sound, press Record, type a few words and select Stop and save. Expect a silent MKV under `~/Desktop/Recordings/YYYY-MM-DD/`. Select your microphone and repeat to check your voice. Space starts or stops and P pauses or resumes. Changing a source mid-recording saves the current file and starts another.

If the control room is unavailable, check that the worker is running and port 3490 is free. If no screen is detected, check display access and the capture engine. Use the status command to check for an existing recording before retrying. Stop the worker to release devices.

## Access and cost

The worker runs local capture, device and audio tools, reads process information and writes recordings and logs. Anyone with access to the local control page on this computer can see the preview and control capture. The selected display, camera, notifications and nearby conversations may include others. Get permission before recording. Videos stay local. Dispatcher receives status, file paths, timestamps, sizes, source settings and errors. No model or hosted recording fee applies. Video uses local disk space. Set `RECORDINGS_DIR` to change the folder and `RECORD_HEIGHT` or `RECORD_FPS` to change the default 1080p at 30 fps.

## Settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `RECORDINGS_DIR` | `~/Desktop/Recordings` | Where the dated folders go. Must be under the home folder (the recorder cannot see `/tmp`). |
| `RECORD_SCREEN` | `auto` | The starting screen: `auto` picks the largest; or a monitor name such as `DP-1`. |
| `RECORD_WEBCAM` | `auto` | `auto` uses the first camera; `off`; or a device path. |
| `RECORD_MIC` | `default_input` | The starting microphone: `off` or a device name. |
| `RECORD_SYSTEM_AUDIO` | `on` | Whether the computer's own sound is recorded. |
| `RECORD_FPS` / `RECORD_HEIGHT` | `30` / `1080` | Frame rate and the height the screen is scaled to. |
| `PREVIEW_PORT` | `3490` | The local port the control room is served on. |

These are starting values; what the user picks on the page is remembered and wins.
