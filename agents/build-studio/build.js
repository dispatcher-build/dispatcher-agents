const fs = require("fs");
const bundle = require("esbuild").buildSync({
  entryPoints: ["src/studio.jsx"],
  bundle: true,
  minify: true,
  write: false,
  legalComments: "none",
  define: { "process.env.NODE_ENV": '"production"' },
});
fs.writeFileSync(
  "ui/studio.html",
  `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Build Studio · Speech Coach</title><style>${fs.readFileSync("src/studio.css", "utf8")}</style></head><body><div id="root"></div><script>${bundle.outputFiles[0].text}</script></body></html>`,
);
