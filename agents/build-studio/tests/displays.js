const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const { spawn } = require("node:child_process");
const { once } = require("node:events");
const { createInterface } = require("node:readline");
const server = spawn(
  process.env.PYTHON || "python3",
  ["-B", "tests/server.py"],
  { stdio: ["pipe", "pipe", "inherit"] },
);
const read = createInterface({ input: server.stdout });
const run = async () => {
  const url = await Promise.race([
    once(read, "line").then(([url]) => url),
    once(server, "exit").then(() => {
      throw Error("Server stopped");
    }),
  ]);
  assert.equal(new URL(url).hostname, "127.0.0.1");
  const b = await chromium.launch({
    channel: "chromium",
    args: [
      "--screen-info={2560x1600}{2560,0 3840x2160}",
      "--auto-select-tab-capture-source-by-title=Build Studio Display B",
      "--enable-usermedia-screen-capturing",
    ],
  });
  try {
    const p = await b.newPage({ viewport: null });
    const o = await b.newPage({ viewport: null });
    p.setDefaultTimeout(12000);
    const errors = [];
    p.on("pageerror", (e) => errors.push(e.message));
    const phone = await b.newPage({ viewport: { width: 360, height: 800 } });
    await phone.goto(url);
    await phone.locator(".welcome").waitFor();
    assert(
      await phone
        .getByRole("button", { name: "Record", exact: true })
        .isDisabled(),
    );
    assert(
      await phone.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    );
    await phone.getByText(/Show the finished result first/).waitFor();
    await phone.getByRole("button", { name: "Talk", exact: true }).click();
    await phone.getByText(/Open with a question/).waitFor();
    await phone.getByLabel("Your topic").fill("How I got into hiking");
    await phone.reload();
    await phone.getByText(/Open with a question/).waitFor();
    assert.equal(await phone.getByLabel("Your topic").inputValue(), "How I got into hiking");
    await phone.context().grantPermissions(["clipboard-read", "clipboard-write"]);
    await phone.getByRole("button", { name: "Copy outline" }).click();
    await phone.getByText("Copied", { exact: true }).waitFor();
    const outline = await phone.evaluate(() => navigator.clipboard.readText());
    assert.match(outline, /^Talk · How I got into hiking\nHook/);
    assert.match(outline, /Takeaway .*Return to your opening question/);
    await phone.close();
    await p.goto(url);
    await o.setContent(
      '<title>Build Studio Display B</title><body style="background:rgb(200,20,20)">Demo window</body>',
    );
    const cdp = await o.context().newCDPSession(o);
    const { windowId } = await cdp.send("Browser.getWindowForTarget");
    await cdp.send("Browser.setWindowBounds", {
      windowId,
      bounds: { left: 2570, top: 40, width: 1400, height: 800 },
    });
    await o.waitForFunction(() => screen.width === 3840);
    assert.equal(await p.evaluate(() => screen.width), 2560);
    await p.bringToFront();
    const click = (name) =>
      p.getByRole("button", { name, exact: true }).click();
    const pixel = async (red, green) =>
      p.waitForFunction(
        ([red, green]) => {
          const c = document.querySelector("canvas");
          const rgb = c.getContext("2d").getImageData(640, 360, 1, 1).data;
          return Math.abs(rgb[0] - red) < 35 && Math.abs(rgb[1] - green) < 35;
        },
        [red, green],
      );
    await click("Share screen");
    await p
      .locator(".shareinfo")
      .getByText(/Browser tab/)
      .waitFor();
    await pixel(200, 20);
    await click("Switch source");
    await p.getByRole("button", { name: "Record", exact: true }).waitFor();
    await p.getByLabel("Your topic").fill("Painting a sunrise");
    await click("Record");
    await p.waitForTimeout(1200);
    await click("Mark");
    await click("Break");
    await pixel(16, 19);
    await o.bringToFront();
    await o.evaluate(() => (document.body.style.background = "rgb(20,200,30)"));
    await p.waitForTimeout(800);
    await pixel(16, 19);
    await p.bringToFront();
    await click("Demo");
    await pixel(20, 200);
    await click("Pause");
    await click("Resume");
    await p.waitForTimeout(1200);
    await click("Stop & save");
    await p.locator(".library video").waitFor();
    await p.getByRole("heading", { name: "Tutorial · Painting a sunrise" }).waitFor();
    await p.getByText("MP4").waitFor();
    const clip = await p.request.get(
      new URL(await p.getByText("MP4").getAttribute("href"), url).href,
    );
    assert.equal(clip.status(), 200);
    assert.equal((await clip.body()).subarray(4, 8).toString(), "ftyp");
    await p.waitForTimeout(600);
    const colors = await p.evaluate(async () => {
      const player = document.querySelector("video");
      const canvas = document.createElement("canvas");
      const ctx = canvas.getContext("2d");
      const result = new Set();
      player.muted = true;
      player.currentTime = 0;
      await player.play();
      const deadline = Date.now() + 12000;
      while (!player.ended && Date.now() < deadline) {
        ctx.drawImage(player, 0, 0, 160, 90);
        const [r, g] = ctx.getImageData(80, 45, 1, 1).data;
        if (r > 100 && r > g * 2) result.add("red");
        if (g > 100 && g > r * 2) result.add("green");
        if (r > 8 && r < 30 && g > 10 && g < 33) result.add("break");
        await new Promise((resolve) => setTimeout(resolve, 80));
      }
      return [...result];
    });
    assert.deepEqual(colors.sort(), ["break", "green", "red"]);
    await p.goto(url + "?practice=1");
    await p.locator("#reader").waitFor();
    assert.equal(await p.locator("#coach").isChecked(), false);
    assert.deepEqual(errors, []);
    console.log(
      "Two displays, live tab, source switching, break, save, replay colors, MP4 and practice passed",
    );
  } finally {
    await b.close();
  }
};
run()
  .catch((e) => {
    console.error(e);
    process.exitCode = 1;
  })
  .finally(() => server.stdin.end());
