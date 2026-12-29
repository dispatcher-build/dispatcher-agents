import React, { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  Monitor,
  Video,
  Mic,
  MicOff,
  Radio,
  BookOpen,
  ChevronRight,
  ArrowRight,
  Plus,
  Check,
  Pause,
  Play,
  Square,
  Flag,
  X,
  Volume2,
  Download,
  ZoomIn,
  Shield,
  Clock,
  ArrowUpRight,
  Lightbulb,
  Copy,
  Scissors,
  AlertTriangle,
} from "lucide-react";
import { mixer, request } from "./mixer";
const plans = {
  Dispatcher: [
    "Show the task you keep doing by hand. What does it cost you each week?",
    "Build one worker on screen. Explain the decision you’re making now.",
    "Ask chat which edge case to try. Run it before you explain the answer.",
    "Compare the old workflow with the result. What would you automate next?",
  ],
  "Atlas Research": [
    "Start with a question and a prediction. What would change your mind?",
    "Show one source and build a chart. Explain the axes in plain English.",
    "Ask chat to challenge one assumption. Change it and rerun the analysis.",
    "Return to the prediction. Show what held up and what surprised you.",
  ],
};
const steps = ["Hook", "Build", "Involve chat", "Payoff"];
const time = (s) => Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0");
const api = async (path, data) => {
  const res = await fetch(
    "api/" + path,
    data === undefined
      ? {}
      : {
          method: "POST",
          body: data instanceof Blob ? data : JSON.stringify(data),
        },
  );
  const json = await res.json();
  if (!res.ok) throw Error(json.error || "Studio unavailable");
  return json;
};
function Library({ state, refresh, alert }) {
  const [id, select] = useState(null),
    video = useRef(),
    [end, setEnd] = useState(0),
    [voice, setVoice] = useState("");
  const t = state.takes.find((t) => t.id === id) || state.takes[0];
  if (!t)
    return (
      <div className="empty">
        Your saved recordings and coaching notes will appear here.
      </div>
    );
  return (
    <div className="library">
      <aside>
        <h3>Recent recordings</h3>
        {state.takes.map((a) => (
          <button
            key={a.id}
            className={a === t ? "chosen" : ""}
            onClick={() => {
              select(a.id);
              setVoice("");
              setEnd(0);
            }}
          >
            <b>{a.topic}</b>
            <small>{a.date}</small>
          </button>
        ))}
      </aside>
      <section>
        <h2>{t.topic}</h2>
        <video
          controls
          playsInline
          key={t.id}
          ref={video}
          src={"take/" + t.id}
          onLoadedMetadata={(e) => {
            const v = e.target;
            if (v.duration === Infinity) {
              v.onseeked = () => {
                v.onseeked = null;
                v.currentTime = 0;
              };
              v.currentTime = 1e9;
            }
          }}
          onTimeUpdate={(e) => {
            if (end && e.target.currentTime >= end) {
              e.target.pause();
              setEnd(0);
            }
          }}
        />
        <div className="row">
          <a
            href={"take/" + t.id}
            download={t.topic.replace(/[^a-zA-Z0-9 -]/g, "")}
          >
            <Download /> Save video
          </a>
          <a href="?practice=1">
            <BookOpen /> Speech tools
          </a>
        </div>
        <h3>Highlights</h3>
        {(t.markers || []).map((m, i) => (
          <div className="row" key={i}>
            <button
              onClick={() => {
                video.current.currentTime = Math.max(0, m.at - 15);
                setEnd(m.at + 5);
                video.current.play();
              }}
            >
              <Scissors />
              {time(m.at)} · {m.label}
            </button>
            <a
              href={"clip/" + t.id + "/" + i}
              download={"highlight-" + m.at + ".mp4"}
            >
              <Download />
              MP4
            </a>
          </div>
        ))}
        {!t.markers?.length && (
          <p>Mark moments during a session to revisit them here.</p>
        )}
      </section>
      <aside>
        <h3>Delivery notes</h3>
        <b>{state.jobs[t.id] || t.notes || "Saved"}</b>
        <p>{t.tip || t.failed}</p>
        {t.feedback ? (
          <>
            <div className="row">
              {["maya", "ellis"].map((name) => (
                <button key={name} onClick={() => setVoice(name)}>
                  <Volume2 />
                  {name}
                </button>
              ))}
            </div>
            {voice && (
              <audio
                controls
                autoPlay
                src={"voice/" + t.id + "/" + voice}
                onError={() =>
                  alert(
                    "Voice unavailable. Check your connection on first use.",
                  )
                }
              />
            )}
            <p className="review">{t.feedback}</p>
          </>
        ) : t.spoken && state.assistant && !state.jobs[t.id] ? (
          <>
            <p>
              Send the transcript and voice measurements to {state.assistant}{" "}
              for coaching.{" "}
              {t.pictures
                ? "This take also sends saved still frames."
                : "No screen images will be sent."}
            </p>
            <button
              onClick={async () => {
                try {
                  await api("review/" + t.id, {});
                  refresh();
                } catch (e) {
                  alert(e.message);
                }
              }}
            >
              Request feedback
            </button>
          </>
        ) : null}
      </aside>
    </div>
  );
}
function Studio() {
  const canvas = useRef(),
    mix = useRef(),
    session = useRef(),
    bar = useRef(),
    dialog = useRef(),
    secret = useRef(),
    lastSound = useRef(Date.now()),
    drag = useRef();
  const [page, setPage] = useState("Studio"),
    [state, setState] = useState({ takes: [], jobs: {} }),
    [error, alert] = useState(""),
    [active, set] = useState({}),
    [devices, list] = useState([]),
    [busy, wait] = useState(false),
    [config, configure] = useState({}),
    [secs, tick] = useState(0),
    [quiet, silence] = useState(false),
    [mode, status] = useState(""),
    [stream, signal] = useState(""),
    [platform, platformTo] = useState("Twitch"),
    [server, setServer] = useState(""),
    [project, choose] = useState(
      Object.hasOwn(plans, localStorage.project)
        ? localStorage.project
        : "Dispatcher",
    ),
    [goal, write] = useState(localStorage.goal || ""),
    [step, advance] = useState(0),
    [marks, mark] = useState([]),
    [copied, copy] = useState(false);
  const recording = !!mode,
    paused = mode === "paused",
    live = !!stream && stream !== "Disconnected",
    ready = active.cam || active.screen;
  const refresh = async () => {
    try {
      setState(await api("state"));
    } catch {
      alert("Studio offline. Check Speech Coach in Dispatcher.");
    }
  };
  const change = (opts) => {
    const c = mix.current.config;
    Object.assign(c, opts);
    c.x = Math.max(0.005, Math.min(0.995 - c.w, c.x));
    c.y = Math.max(0.01, Math.min(0.99 - (c.w * 16) / 9, c.y));
    mix.current.sync();
    configure({ ...c });
  };
  useEffect(() => {
    mix.current = mixer(canvas.current, (n) => {
      bar.current.style.width = n + "%";
      if (n > 18) lastSound.current = Date.now();
    });
    change({});
    refresh();
    const timer = setInterval(() => {
      const s = session.current;
      if (!s || s.stopping) return;
      if (s.rec.state === "paused") {
        if (Date.now() - (s.ping || 0) > 10000) {
          s.ping = Date.now();
          api("chunk/" + s.id, new Blob()).catch(() =>
            alert("Worker unavailable during pause."),
          );
        }
        return;
      }
      tick(Math.floor((Date.now() - s.start) / 1000));
      silence(Date.now() - lastSound.current > 6500);
    }, 500);
    const unload = (e) => {
      if (session.current) {
        e.preventDefault();
        e.returnValue = "";
      }
    };
    window.addEventListener("beforeunload", unload);
    return () => {
      clearInterval(timer);
      mix.current.close();
      window.removeEventListener("beforeunload", unload);
    };
  }, []);
  useEffect(() => {
    if (page === "Library") {
      refresh();
      const id = setInterval(refresh, 3500);
      return () => clearInterval(id);
    }
  }, [page]);
  function drop(name) {
    mix.current.remove(name);
    set((a) => ({ ...a, [name]: null }));
    if (name === "screen") change({ system: false, zoom: 1, scene: "demo" });
    if (name === "cam") change({ scene: "demo" });
    if (name === "mic") change({ muted: false });
  }
  async function toggle(name, id) {
    if (busy || recording) return;
    if (active[name] && !id) {
      drop(name);
      return;
    }
    wait(true);
    alert("");
    try {
      if (name === "screen" && !navigator.mediaDevices?.getDisplayMedia)
        throw Error(
          "Screen sharing needs a desktop browser. Open Studio in Chrome or Edge on this computer.",
        );
      const s = await request(name, id);
      if (name === "screen") change({ system: false, zoom: 1, scene: "demo" });
      mix.current.attach(name, s, () => {
        if (session.current) change({ scene: "break" });
        else drop(name);
        alert("Source disconnected. Check your devices before restarting.");
        if (session.current) finish();
      });
      set((a) => ({ ...a, [name]: s }));
      if (name !== "screen")
        list(await navigator.mediaDevices.enumerateDevices());
    } catch (e) {
      alert(
        e.name === "NotAllowedError"
          ? "Access cancelled or blocked. Check browser permissions."
          : e.message || "Device unavailable.",
      );
    }
    wait(false);
  }
  async function begin(broadcast) {
    if (!ready || busy || session.current) return;
    wait(true);
    alert("");
    let output, created;
    try {
      const mime = [
        "video/webm;codecs=vp8,opus",
        "video/webm",
        "video/mp4",
      ].find((v) => MediaRecorder.isTypeSupported(v));
      if (!mime || (broadcast && !mime.startsWith("video/webm")))
        throw Error("Use Chrome or Edge for this recording format.");
      output = mix.current.capture();
      const rec = new MediaRecorder(output, {
        mimeType: mime,
        videoBitsPerSecond: 4300000,
        audioBitsPerSecond: 128000,
      });
      const { id } = (created = await api("begin", {
        mime,
        topic: project + " · " + (goal.trim() || "Build session"),
        coach: false,
        broadcast,
      }));
      const s = (session.current = {
        id,
        rec,
        start: Date.now(),
        queue: Promise.resolve(),
        broadcast: !!broadcast,
        output,
      });
      rec.ondataavailable = ({ data }) => {
        if (!data.size) return;
        s.queue = s.queue
          .then(async () => {
            const r = await api("chunk/" + id, data);
            if (s.broadcast) {
              signal(r.broadcast);
              if (r.broadcast === "Disconnected") {
                alert("Stream disconnected. Local recording continues.");
                s.broadcast = false;
              }
            }
          })
          .catch(() => {
            s.failed = true;
            alert("A recording chunk failed to save. Check the local file.");
            if (!s.stopping) finish();
          });
      };
      rec.onerror = () => {
        alert("Recording interrupted. Saving available footage.");
        finish();
      };
      rec.start(500);
      signal(broadcast ? "Connecting" : "");
      status("recording");
      tick(0);
      mark([]);
      silence(false);
      lastSound.current = Date.now();
    } catch (e) {
      output?.getTracks().forEach((t) => t.stop());
      session.current = null;
      if (created) await api("discard/" + created.id, {}).catch(() => {});
      alert(e.message);
    } finally {
      wait(false);
    }
  }
  async function finish() {
    const s = session.current;
    if (!s || s.stopping) return;
    s.stopping = true;
    wait(true);
    try {
      if (s.rec.state !== "inactive")
        await new Promise((done) => {
          s.rec.onstop = done;
          s.rec.stop();
        });
      s.output.getTracks().forEach((t) => t.stop());
      await s.queue;
      await api("finish/" + s.id, {});
      setPage("Library");
    } catch {
      alert("Save interrupted. Check your local recordings folder before retrying.");
    } finally {
      session.current = null;
      signal("");
      status("");
      wait(false);
      for (const n of ["screen", "mic", "cam"]) drop(n);
      change({ scene: "demo", hidden: false });
    }
  }
  function pause() {
    const s = session.current;
    if (paused) {
      s.rec.resume();
      s.start += Date.now() - s.pause;
      status("recording");
    } else {
      s.pause = Date.now();
      s.rec.pause();
      status("paused");
    }
  }
  async function flag() {
    const tag = { at: secs, label: steps[step] };
    try {
      await api("mark/" + session.current.id, tag);
      mark((a) => [...a, tag]);
    } catch {
      alert("Could not mark this moment.");
    }
  }
  function point(e) {
    const r = canvas.current.getBoundingClientRect();
    return [(e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height];
  }
  const display = active.screen?.stream.getVideoTracks()[0];
  const settings = display?.getSettings();
  const surface =
    { monitor: "Display", window: "Window", browser: "Browser tab" }[
      settings?.displaySurface
    ] || "Shared source";
  const demo = active.screen && config.scene === "demo";
  const plan = plans[project];
  const outline =
    project +
    " · " +
    goal +
    "\n" +
    plan.map((v, i) => steps[i] + " — " + v).join("\n");
  return (
    <>
      <header>
        <div className="brand">
          <svg
            role="img"
            aria-label="Build Studio producer"
            viewBox="0 0 64 64"
            width="44"
            height="44"
            xmlns="http://www.w3.org/2000/svg"
          >
            <rect width="64" height="64" rx="17" fill="#c0f68b" />
            <g
              stroke="#172730"
              strokeWidth="3"
              strokeLinecap="round"
              strokeLinejoin="round"
            >
              <path d="M12 35v-4a20 20 0 0 1 40 0v5" fill="none" />
              <rect
                x="14"
                y="20"
                width="36"
                height="28"
                rx="10"
                fill="#f3ffe6"
              />
              <rect
                x="19"
                y="26"
                width="26"
                height="16"
                rx="6"
                fill="#172730"
              />
              <path d="M26 32v4m12-4v4" stroke="#c0f68b" strokeWidth="4" />
              <rect x="7" y="30" width="8" height="14" rx="4" fill="#65c8a9" />
              <rect x="49" y="30" width="8" height="14" rx="4" fill="#65c8a9" />
              <path d="M53 43q0 11-16 10" fill="none" />
              <rect x="28" y="50" width="10" height="6" rx="3" fill="#172730" />
              <circle cx="45" cy="14" r="6" fill="#ff6558" />
            </g>
          </svg>
          Build Studio
        </div>
        <nav>
          {["Studio", "Library"].map((n) => (
            <button
              key={n}
              disabled={recording || busy}
              className={page === n ? "selected" : ""}
              onClick={() => {
                if (n === "Library") Object.keys(active).forEach(drop);
                setPage(n);
              }}
            >
              {n}
            </button>
          ))}
        </nav>
        {!recording && !busy && (
          <a href="?practice=1">
            Speech practice <ArrowUpRight />
          </a>
        )}
      </header>
      {error && (
        <div className="error">
          <AlertTriangle />
          {error}
          <button onClick={() => alert("")}>
            <X />
          </button>
        </div>
      )}
      {page === "Library" && <Library {...{ state, refresh, alert }} />}
      <main hidden={page !== "Studio"}>
        <section className="workspace">
          <div className="top">
            <span className="tag">
              <i className={recording ? "red" : ""} />
              {stream === "Sending"
                ? "Sending to " + platform
                : live
                  ? "Connecting"
                  : paused
                    ? "Paused"
                    : recording
                      ? "Recording"
                      : "Preview"}
            </span>
            <span>720p · 30 fps</span>
            <strong>
              <Clock />
              {time(recording ? secs : 0)}
            </strong>
          </div>
          <div className={"screen " + (ready ? "on" : "")}>
            <canvas
              width="1280"
              height="720"
              ref={canvas}
              onPointerDown={(e) => {
                if (!demo) return;
                const [x, y] = point(e);
                if (
                  active.cam &&
                  !config.hidden &&
                  x >= config.x &&
                  x <= config.x + config.w &&
                  y >= config.y &&
                  y <= config.y + (config.w * 16) / 9
                ) {
                  drag.current = [x - config.x, y - config.y];
                  e.currentTarget.setPointerCapture(e.pointerId);
                } else
                  change({ focus: [x, y], zoom: config.zoom === 1 ? 1.7 : 1 });
              }}
              onPointerMove={(e) => {
                if (drag.current) {
                  const [x, y] = point(e);
                  change({ x: x - drag.current[0], y: y - drag.current[1] });
                }
              }}
              onLostPointerCapture={() => (drag.current = null)}
            />
            {!ready && (
              <div className="welcome">
                <div className="icon">
                  <Monitor />
                </div>
                <h2>What are you building?</h2>
                <p>
                  Keep Studio here. Choose a window or your other display in the
                  share picker.
                </p>
                <div className="row">
                  <button
                    className="primary"
                    disabled={busy}
                    onClick={() => toggle("screen")}
                  >
                    <Monitor />
                    Share screen
                  </button>
                  <button disabled={busy} onClick={() => toggle("cam")}>
                    <Video />
                    Camera only
                  </button>
                </div>
              </div>
            )}
          </div>
          {display && (
            <div className="shareinfo">
              <span>
                {surface} · {display.label.startsWith("web-contents-") ? "Shared tab" : display.label || "Screen"} · {settings.width} ×{" "}
                {settings.height}
              </span>
              {!recording && (
                <button
                  disabled={busy}
                  onClick={() => toggle("screen", "switch")}
                >
                  Switch source
                </button>
              )}
            </div>
          )}
          <div className="scenes">
            <div className="row">
              {[
                ["demo", "Demo", Monitor],
                ["face", "Presenter", Video],
                ["break", "Break", Shield],
              ].map(([key, name, Icon]) => (
                <button
                  key={key}
                  disabled={!ready || (key === "face" && !active.cam)}
                  className={config.scene === key ? "chosen" : ""}
                  onClick={() => change({ scene: key })}
                >
                  <Icon />
                  {name}
                </button>
              ))}
            </div>
            {demo && (
              <button
                onClick={() =>
                  change({
                    zoom: config.zoom === 1 ? 1.7 : 1,
                    focus: [0.5, 0.5],
                  })
                }
              >
                <ZoomIn />
                {config.zoom === 1 ? "Zoom" : "Reset zoom"}
              </button>
            )}
          </div>
          <div className="sources">
            {[
              ["screen", "Screen", Monitor],
              ["cam", "Camera", Video],
              ["mic", "Microphone", Mic],
            ].map(([key, name, Icon]) => (
              <div key={key}>
                <button
                  className={active[key] ? "enabled" : ""}
                  disabled={busy || recording}
                  onClick={() => toggle(key)}
                >
                  <Icon />
                  {name}
                  {active[key] ? <Check /> : <Plus />}
                </button>
                {key === "mic" && (
                  <div className="meter">
                    <div ref={bar} />
                  </div>
                )}
                {key !== "screen" && active[key] && (
                  <select
                    aria-label={name}
                    disabled={recording || busy}
                    value={
                      active[key].stream.getTracks()[0].getSettings().deviceId
                    }
                    onChange={(e) => toggle(key, e.target.value)}
                  >
                    {devices
                      .filter(
                        (d) =>
                          d.kind ===
                          (key === "cam" ? "videoinput" : "audioinput"),
                      )
                      .map((d) => (
                        <option key={d.deviceId} value={d.deviceId}>
                          {d.label}
                        </option>
                      ))}
                  </select>
                )}
                {key === "screen" && active.screen && (
                  <label>
                    <input
                      type="checkbox"
                      disabled={!active.screen.gain}
                      checked={config.system}
                      onChange={(e) => change({ system: e.target.checked })}
                    />
                    {active.screen.gain
                      ? "Include shared audio"
                      : "No shared audio"}
                  </label>
                )}
              </div>
            ))}
          </div>
          {demo && active.cam && (
            <div className="row bubble">
              <label>
                <input
                  type="checkbox"
                  checked={!config.hidden}
                  onChange={(e) => change({ hidden: !e.target.checked })}
                />
                Camera overlay
              </label>
              <input
                aria-label="Overlay size"
                type="range"
                min=".1"
                max=".45"
                step=".01"
                value={config.w}
                onChange={(e) => change({ w: +e.target.value })}
              />
              <small>Drag to move · Click screen to zoom</small>
            </div>
          )}
          <div className="controls">
            {active.mic ? (
              <button
                className={config.muted ? "danger" : ""}
                onClick={() => change({ muted: !config.muted })}
              >
                {config.muted ? <MicOff /> : <Mic />}
                {config.muted ? "Unmute" : "Mute"}
              </button>
            ) : (
              <small>Mic off</small>
            )}
            <div className="row">
              {recording ? (
                <>
                  <button disabled={busy || paused} onClick={flag}>
                    <Flag />
                    Mark {marks.length || ""}
                  </button>
                  {!live && (
                    <button disabled={busy} onClick={pause}>
                      {paused ? <Play /> : <Pause />}
                      {paused ? "Resume" : "Pause"}
                    </button>
                  )}
                  <button className="stop" disabled={busy} onClick={finish}>
                    <Square />
                    {busy ? "Saving…" : live ? "End & save" : "Stop & save"}
                  </button>
                </>
              ) : (
                <>
                  <button
                    disabled={!ready || busy}
                    onClick={() => dialog.current.showModal()}
                  >
                    <Radio />
                    Stream setup
                  </button>
                  <button
                    disabled={!ready || busy}
                    className="primary"
                    onClick={() => begin(null)}
                  >
                    <i className="red" />
                    Record
                  </button>
                </>
              )}
            </div>
          </div>
        </section>
        <aside className="coach">
          <div className="row title">
            <Lightbulb />
            <h3>Producer notes</h3>
            <small>Off canvas</small>
          </div>
          <div className="tabs">
            {Object.keys(plans).map((p) => (
              <button
                key={p}
                disabled={recording}
                className={p === project ? "chosen" : ""}
                onClick={() => {
                  localStorage.project = p;
                  choose(p);
                  advance(0);
                }}
              >
                {p}
              </button>
            ))}
          </div>
          <label>
            Today’s build
            <input
              placeholder={
                project === "Dispatcher"
                  ? "Automate my morning inbox"
                  : "Explore a dataset live"
              }
              value={goal}
              maxLength={70}
              onChange={(e) => {
                localStorage.goal = e.target.value;
                write(e.target.value);
              }}
            />
          </label>
          <div className="cue">
            <small>
              {steps[step]} · {step + 1} / 4
            </small>
            <h2>{plan[step]}</h2>
            <button onClick={() => advance((step + 1) % 4)}>
              {step === 3 ? "Start over" : "Next cue"} <ArrowRight />
            </button>
          </div>
          {steps.map((v, i) => (
            <button
              key={v}
              className={"line " + (step === i ? "current" : "")}
              onClick={() => advance(i)}
            >
              <span>{step > i ? <Check /> : "0" + (i + 1)}</span>
              {v}
              <ChevronRight />
            </button>
          ))}
          <button
            className="copy"
            onClick={async () => {
              try {
                await navigator.clipboard.writeText(outline);
                copy(true);
                setTimeout(() => copy(false), 1800);
              } catch {
                alert("Clipboard blocked.");
              }
            }}
          >
            <Copy />
            {copied ? "Copied" : "Copy outline"}
          </button>
          <p className="hint">
            {recording
              ? config.muted
                ? "Your mic is muted."
                : !active.mic
                  ? "You are recording without a microphone."
                  : quiet
                    ? "Quiet mic. Check the meter, then explain what you’re trying next."
                    : secs > 0 && secs % 90 < 12 && secs >= 90
                      ? "Catch up new viewers. What changed, and what are you testing next?"
                      : "Mark the moment you get a result. It could become a short clip."
              : "Use a separate window or screen. Anything visible on the shared display can appear in the video."}
          </p>
        </aside>
      </main>
      <dialog
        ref={dialog}
        onClose={() => {
          secret.current.value = "";
          setServer("");
        }}
      >
        <form
          onSubmit={(e) => {
            e.preventDefault();
            let dest;
            try {
              dest = new URL(server);
              if (
                !["rtmp:", "rtmps:"].includes(dest.protocol) ||
                !dest.hostname ||
                dest.username ||
                dest.password ||
                dest.search ||
                dest.hash
              )
                throw Error();
            } catch {
              window.alert(
                "Enter just the RTMP server URL. Put the key in the separate field.",
              );
              return;
            }
            if (
              !window.confirm(
                "Start sending your preview to " +
                  platform +
                  " via " +
                  dest.host +
                  " now? This may go public immediately." +
                  (dest.protocol === "rtmp:"
                    ? " This connection is unencrypted."
                    : ""),
              )
            )
              return;
            const key = secret.current.value;
            dialog.current.close();
            begin({ server, key });
          }}
        >
          <div className="row title">
            <Radio />
            <h3>Stream setup</h3>
            <button type="button" onClick={() => dialog.current.close()}>
              <X />
            </button>
          </div>
          <p>
            Copy the server URL and key from your creator dashboard. One
            destination per session. A local recording is saved too.
          </p>
          <label>
            Destination
            <select
              value={platform}
              onChange={(e) => {
                platformTo(e.target.value);
                setServer("");
                secret.current.value = "";
              }}
            >
              {["Twitch", "Rumble", "Kick", "Custom RTMP"].map((n) => (
                <option key={n}>{n}</option>
              ))}
            </select>
          </label>
          <label>
            Server URL
            <input
              required
              pattern="rtmps?://.+"
              placeholder="rtmps://server/application"
              value={server}
              onChange={(e) => setServer(e.target.value)}
            />
          </label>
          <label>
            Stream key
            <input
              ref={secret}
              type="password"
              autoComplete="off"
              required
              placeholder="Used for this session only"
            />
          </label>
          <p>
            {!active.mic || config.muted ? "Your microphone is off. " : ""}Check
            your preview for secrets. Break mutes both audio sources and hides
            video. Use RTMPS when available.
          </p>
          <button className="primary">
            <Radio />
            Go live on {platform}
          </button>
        </form>
      </dialog>
    </>
  );
}
createRoot(document.getElementById("root")).render(<Studio />);
