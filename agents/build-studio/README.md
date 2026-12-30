# Build Studio · Screen Recorder

Rehearse a talk or tutorial, record a screen and camera, or send the preview to a single RTMP destination. Mark the best moments and save short MP4 clips. Runs on your computer. The first recording works without a streaming account or AI credentials.

[Add to Dispatcher after publication](https://dispatcher.build/install?agent=build-studio) · [Review status](https://dispatcher.build/submissions?worker=build-studio)

## First take

In Dispatcher choose a base and add Build Studio to your map. Allow the local worker in the desktop app. On that same computer open Overview and press **Open studio**. Use a current desktop Chrome or Edge browser. The browser asks which source to share and whether to allow your camera or microphone. Cancel to leave a device off. The button for recording needs a screen or camera.

For a sample, open a blank editor on your second display. Keep Studio on your first display. Click **Share screen** and choose the editor window or the other monitor. Check the source label and picture. Use **Switch source** before recording to pick a different one. A whole display includes notifications, windows, and anything you move over it. Keep private information outside the share. Turn on the mic, check the meter, and press **Record**. Say what you want to show. Type a sentence and press **Mark**. Try **Break**, which hides the picture and mutes both audio inputs. Return to **Demo**. Stop and save.

In Library, replay the result. The editor should appear around a dark break frame. Save the original or export up to 15 seconds before and 5 seconds after your marker as an MP4. Changing the shared window changes the video. Choose **Tutorial** or **Talk** for different prompts. Enter your own topic to name the recording and the copied outline. The camera overlay can be dragged and resized. Click the preview to zoom. The target output is 1280 × 720 at 30 fps. A slower computer or hidden tab can reduce frame rate.

**Speech practice** opens the script and camera rehearsal view. Paste your own script. Reading and recording need no assistant. A local English speech model estimates pace and long pauses. Short or silent takes can lack notes. Takes above 600 MiB skip automatic analysis. Speech practice stops at 20 minutes. The main studio has no scheduled stop.

## Access, costs and recovery

- The desktop runner installs the Python dependencies. PyAV handles video, MP4 and RTMP. Faster Whisper and Kokoro with SoundFile provide local speech tools. Expect several hundred MB plus model downloads from Hugging Face and GitHub on first use. Certifi provides TLS roots. The first launch can take a few minutes. The local worker uses your disk, CPU and network. No scheduled broadcast or paid model call runs on startup.
- The worker serves a private loopback page. Dispatcher receives its local launch link, recording title, timing, word count, pace and review status. Keep the link private. The browser remembers the format, topic, script and device preferences. Takes and reviews live under Videos/Build Studio in a folder for the worker instance. Use SPEECH_FOLDER to override it locally. The worker writes no linked outputs. Clear site data to forget preferences. Delete unwanted recordings from your computer when no session is active.
- Optional writing and review are off by default. Configure SPEECH_AI as codex or claude for a locally signed-in CLI, or key with your own ANTHROPIC_API_KEY and optional SPEECH_MODEL. Provider usage can cost money. A writing request sends your topic and can make up to three requests to meet length. A requested review sends transcript and measurements. Camera practice can also send up to 12 still frames when you opt in. Studio never samples screen frames for coaching. The news button requests BBC world headlines. An unavailable provider does not prevent recording.
- **Stream setup** takes the server URL and separate stream key from Twitch, Kick, Rumble or another provider. Confirm the hostname and preview. Prefer RTMPS. Plain RTMP can expose your key. Sending means the encoder is writing, so check the provider dashboard before relying on public availability. Captured participants, media and shared sound can reach other people. Get consent first. A failed connection leaves the local recording running. Use **End & save**, then check the provider. You cannot retract footage already received. The key goes to the local encoder through a pipe and is excluded from reports. Rotate it at the provider if exposed.
- Keep the tab open. If a device disconnects the studio attempts to finalize the take. An interrupted take may only be partially playable. Reopen through Overview after restart. Run one copy per computer. Stop the worker from its local runner to turn off the service.

## Development

The checked-in React bundle is self-contained. No Node installation is needed for use. For development, install the directory SDK and requirements in a disposable Python environment. Run the following in this folder with the environment active.

```sh
python3 -m pip install ../../dispatchkit-sdk -r requirements.txt
npm ci
npm run build
npx playwright install chromium
python3 tests/security.py
npm run e2e
```

The browser test captures a controlled tab on a second virtual display. It checks recorded colors, break, pause, replay, clip export and the practice view. Its recording folder is temporary and speech processing is stubbed. No public stream or real display is used. Physical display selection, OS permission prompts and public ingest must be tested separately. The React and Lucide license files cover the bundled UI.
