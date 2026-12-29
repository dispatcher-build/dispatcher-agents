export async function request(source, device) {
  const video = {
    width: { ideal: 1920 },
    height: { ideal: 1080 },
    frameRate: { ideal: 30, max: 30 },
  };
  const wanted = device ? { deviceId: { exact: device } } : {};
  const stream =
    source === "screen"
      ? await navigator.mediaDevices.getDisplayMedia({
          video,
          audio: true,
          selfBrowserSurface: "exclude",
          monitorTypeSurfaces: "include",
          surfaceSwitching: "exclude",
        })
      : await navigator.mediaDevices.getUserMedia(
          source === "mic"
            ? { audio: { ...wanted, echoCancellation: true } }
            : { video: { ...video, ...wanted } },
        );
  const el = document.createElement("video");
  el.muted = true;
  el.playsInline = true;
  el.srcObject = stream;
  try {
    if (source !== "mic") await el.play();
  } catch (e) {
    stream.getTracks().forEach((t) => t.stop());
    throw e;
  }
  return { el, stream };
}
export function mixer(canvas, levels) {
  const ctx = canvas.getContext("2d", { alpha: false });
  const sources = {};
  let audio, out, timer, analyser, anim, buffer;
  const config = {
    x: 0.77,
    y: 0.61,
    w: 0.2,
    muted: false,
    system: false,
    zoom: 1,
    focus: [0.5, 0.5],
    hidden: false,
    scene: "demo",
  };
  const audioSetup = () => {
    if (!audio) {
      audio = new AudioContext({ sampleRate: 48000 });
      out = audio.createMediaStreamDestination();
      const silent = audio.createConstantSource();
      silent.offset.value = 0;
      silent.connect(out);
      silent.start();
    }
    if (audio.state === "suspended") audio.resume();
  };
  function remove(name) {
    const s = sources[name];
    if (!s) return;
    s.stream.getTracks().forEach((t) => {
      t.onended = null;
      t.stop();
    });
    s.input?.disconnect();
    s.gain?.disconnect();
    s.el.srcObject = null;
    delete sources[name];
    if (name === "mic") {
      analyser = null;
      levels(0);
    }
  }
  function attach(name, s, ended) {
    remove(name);
    sources[name] = s;
    const tracks = s.stream.getAudioTracks();
    if (tracks.length) {
      audioSetup();
      s.input = audio.createMediaStreamSource(s.stream);
      s.gain = audio.createGain();
      s.input.connect(s.gain).connect(out);
      if (name === "mic") {
        analyser = audio.createAnalyser();
        analyser.fftSize = 1024;
        buffer = new Float32Array(analyser.fftSize);
        s.gain.connect(analyser);
      }
    }
    s.stream.getTracks()[0].onended = ended;
    if (name === "screen") s.stream.getVideoTracks()[0].onended = ended;
    sync();
  }
  function sync() {
    if (sources.mic)
      sources.mic.gain.gain.value =
        config.muted || config.scene === "break" ? 0 : 1;
    if (sources.screen?.gain)
      sources.screen.gain.gain.value =
        config.system && config.scene !== "break" ? 0.65 : 0;
  }
  const W = 1280,
    H = 720;
  function camera(el, x, y, w, h, r) {
    if (!el?.videoWidth) return;
    ctx.save();
    ctx.beginPath();
    ctx.roundRect(x, y, w, h, r);
    ctx.clip();
    const scale = Math.max(w / el.videoWidth, h / el.videoHeight);
    const sw = w / scale,
      sh = h / scale;
    ctx.drawImage(
      el,
      (el.videoWidth - sw) / 2,
      (el.videoHeight - sh) / 2,
      sw,
      sh,
      x,
      y,
      w,
      h,
    );
    ctx.restore();
    if (r) {
      ctx.strokeStyle = "#ffffffaa";
      ctx.lineWidth = 3;
      ctx.stroke();
    }
  }
  let z = 1;
  function paint() {
    const { screen, cam } = sources;
    ctx.fillStyle = "#101317";
    ctx.fillRect(0, 0, W, H);
    if (config.scene === "break") {
      ctx.fillStyle = "#c2fb78";
      ctx.font = "bold 54px system-ui";
      ctx.textAlign = "center";
      ctx.fillText("Back in a moment", 640, 375);
      return;
    }
    if (screen && config.scene !== "face") {
      const v = screen.el;
      z += (config.zoom - z) * 0.2;
      if (v.videoWidth) {
        const scale = Math.min(W / v.videoWidth, H / v.videoHeight);
        const w = scale * v.videoWidth,
          h = scale * v.videoHeight;
        const [fx, fy] = config.focus;
        ctx.drawImage(
          v,
          (W - w) / 2 + (1 - z) * fx * W,
          (H - h) / 2 + (1 - z) * fy * H,
          w * z,
          h * z,
        );
      }
      if (cam && !config.hidden) {
        const side = config.w * W;
        camera(cam.el, config.x * W, config.y * H, side, side, side * 0.18);
      }
    } else if (cam) camera(cam.el, 0, 0, W, H, 0);
  }
  function meter() {
    if (!analyser) return;
    analyser.getFloatTimeDomainData(buffer);
    let sum = 0;
    for (const n of buffer) sum += n * n;
    levels(
      Math.min(
        100,
        Math.max(0, 100 + 18 * Math.log10(sum / buffer.length + 1e-10)),
      ),
    );
  }
  function start() {
    const url = URL.createObjectURL(
      new Blob(["setInterval(()=>postMessage(1),1000/30)"], {
        type: "text/javascript",
      }),
    );
    timer = new Worker(url);
    URL.revokeObjectURL(url);
    timer.onmessage = () => {
      if (sources.screen || sources.cam) paint();
    };
    anim = setInterval(meter, 100);
  }
  function capture() {
    audioSetup();
    paint();
    const stream = canvas.captureStream(30);
    stream.addTrack(out.stream.getAudioTracks()[0].clone());
    return stream;
  }
  start();
  return {
    sources,
    config,
    sync,
    remove,
    attach,
    capture,
    close() {
      timer.terminate();
      clearInterval(anim);
      Object.keys(sources).forEach(remove);
      audio?.close();
    },
  };
}
