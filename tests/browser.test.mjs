import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { setImmediate } from "node:timers/promises";
import test from "node:test";
import { JSDOM } from "jsdom";

const html = readFileSync(
  new URL("../static/index.html", import.meta.url),
  "utf8",
);
const script = readFileSync(
  new URL("../static/app.js", import.meta.url),
  "utf8",
);

function previewResult() {
  return {
    image: "AA==",
    token: "preview-token",
    metadata: {
      location: "Example City, Example Region, Example Country",
      timestamp: "2026-12-21T12:34:56+00:00",
    },
  };
}

function response(result) {
  return { ok: true, json: async () => result };
}

function makePage(fetchOverride) {
  const dom = new JSDOM(html, {
    runScripts: "outside-only",
    url: "https://example.test/print/",
  });
  const { window } = dom;
  const requests = [];
  const timers = new Map();
  let nextTimer = 0;
  window.setTimeout = (callback) => {
    timers.set(++nextTimer, callback);
    return nextTimer;
  };
  window.clearTimeout = (timer) => timers.delete(timer);
  window.URL.createObjectURL = () => "blob:receipt";
  window.URL.revokeObjectURL = () => {};
  window.fetch = async (path, options) => {
    requests.push({ path, data: JSON.parse(options.body) });
    if (fetchOverride) return fetchOverride(path, requests);
    return response(path.endsWith("preview") ? previewResult() : { ok: true });
  };
  window.eval(script);
  return { dom, window, requests, timers };
}

async function runTimers(page) {
  const pending = [...page.timers.values()];
  page.timers.clear();
  for (const callback of pending) callback();
  await setImmediate();
}

async function previewMessage(page) {
  const message = page.window.document.querySelector("#message");
  message.value = "hello";
  message.dispatchEvent(new page.window.Event("input", { bubbles: true }));
  await runTimers(page);
}

function submit(window) {
  window.document
    .querySelector("#print-form")
    .dispatchEvent(
      new window.Event("submit", { bubbles: true, cancelable: true }),
    );
}

function mockImageDecoding(window, width, height) {
  const dimensions = [];
  window.Image = class {
    naturalWidth = width;
    naturalHeight = height;

    set src(value) {
      if (value) Promise.resolve().then(() => this.onload());
    }
  };
  window.HTMLCanvasElement.prototype.getContext = () => ({
    fillRect() {},
    drawImage(source, x, y, imageWidth, imageHeight) {
      dimensions.push({ width: imageWidth, height: imageHeight });
    },
  });
  window.HTMLCanvasElement.prototype.toDataURL = (type) =>
    `data:${type};base64,SU1BR0U=`;
  return dimensions;
}

async function chooseFile(page, name, type) {
  const input = page.window.document.querySelector("#image");
  const file = new page.window.File(["jpeg data"], name, { type });
  Object.defineProperty(input, "files", { configurable: true, value: [file] });
  input.dispatchEvent(new page.window.Event("change", { bubbles: true }));
  await runTimers(page);
}

test("preview appears automatically with printed metadata", async () => {
  const page = makePage();
  await previewMessage(page);
  const { window, requests } = page;
  assert.equal(requests.length, 1);
  assert.equal(requests[0].path, "./api/preview");
  assert.equal(window.document.querySelector("#preview").hidden, false);
  assert.equal(window.document.querySelector("#preview-loading").hidden, true);
  assert.equal(window.document.querySelector("#preview-image").hidden, false);
  assert.match(
    window.document.querySelector("#preview-metadata").textContent,
    /^Location: Example City, Example Region, Example Country\. Timestamp: 2026-12-21T12:34:56\+00:00\.$/,
  );
  assert.equal(window.document.querySelector("#send").disabled, false);
  page.dom.window.close();
});

test("preparing a preview shows a loading placeholder", async () => {
  const page = makePage();
  const message = page.window.document.querySelector("#message");
  message.value = "hello";
  message.dispatchEvent(new page.window.Event("input", { bubbles: true }));
  assert.equal(page.window.document.querySelector("#preview").hidden, false);
  const loading = page.window.document.querySelector("#preview-loading");
  assert.equal(loading.hidden, false);
  assert.match(loading.textContent, /Generating preview/);
  assert.equal(
    page.window.document.querySelector("#preview-image").hidden,
    true,
  );
  assert.equal(page.window.document.querySelector("#send").disabled, true);
  await runTimers(page);
  page.dom.window.close();
});

test("the placeholder remains visible while the preview is in flight", async () => {
  let finish;
  const pending = new Promise((resolve) => (finish = resolve));
  const page = makePage(() => pending);
  await previewMessage(page);
  assert.equal(
    page.window.document.querySelector("#preview-loading").hidden,
    false,
  );
  assert.equal(page.window.document.querySelector("#send").disabled, true);
  finish(response(previewResult()));
  await setImmediate();
  assert.equal(
    page.window.document.querySelector("#preview-loading").hidden,
    true,
  );
  assert.equal(page.window.document.querySelector("#send").disabled, false);
  page.dom.window.close();
});

test("only submit prints the previewed submission", async () => {
  const page = makePage();
  await previewMessage(page);
  submit(page.window);
  await setImmediate();
  assert.equal(page.requests.length, 2);
  assert.equal(page.requests[1].path, "./api/print");
  assert.equal(page.requests[1].data.text, "hello");
  assert.equal(page.requests[1].data.preview, "preview-token");
  assert.equal(page.window.document.querySelector("#preview").hidden, true);
  page.dom.window.close();
});

test("editing invalidates the preview and blocks printing", async () => {
  const page = makePage();
  await previewMessage(page);
  const message = page.window.document.querySelector("#message");
  message.value = "changed";
  message.dispatchEvent(new page.window.Event("input", { bubbles: true }));
  assert.equal(page.window.document.querySelector("#preview").hidden, false);
  assert.equal(
    page.window.document.querySelector("#preview-loading").hidden,
    false,
  );
  assert.equal(
    page.window.document.querySelector("#preview-image").hidden,
    true,
  );
  assert.equal(page.window.document.querySelector("#send").disabled, true);
  submit(page.window);
  await setImmediate();
  assert.equal(page.requests.length, 1);
  page.dom.window.close();
});

test("a large JPG with an empty browser MIME type is normalized", async () => {
  const page = makePage();
  const dimensions = mockImageDecoding(page.window, 6000, 4000);
  await chooseFile(page, "photo.JPG", "");
  assert.equal(page.requests.length, 1);
  assert.equal(page.requests[0].data.image, "SU1BR0U=");
  assert.deepEqual(dimensions[0], { width: 1600, height: 1066 });
  assert.equal(page.window.document.querySelector("#preview").hidden, false);
  page.dom.window.close();
});

test("a temporarily busy printer triggers a preview retry", async () => {
  const page = makePage((path, requests) => {
    if (requests.length > 1) return response(previewResult());
    return {
      ok: false,
      status: 503,
      json: async () => ({ error: "Printer is busy. Please try again." }),
    };
  });
  await previewMessage(page);
  assert.equal(page.window.document.querySelector("#send").disabled, true);
  assert.equal(
    page.window.document.querySelector("#preview-loading").hidden,
    false,
  );
  await runTimers(page);
  assert.equal(page.requests.length, 2);
  assert.equal(page.window.document.querySelector("#send").disabled, false);
  page.dom.window.close();
});

test("preview errors use the error status", async () => {
  const page = makePage(() => ({
    ok: false,
    status: 400,
    headers: { get: () => null },
    json: async () => ({ error: "Image could not be decoded." }),
  }));
  await previewMessage(page);
  const status = page.window.document.querySelector("#status");
  assert.equal(status.textContent, "Image could not be decoded.");
  assert.equal(status.dataset.kind, "error");
  assert.equal(page.window.document.querySelector("#send").disabled, true);
  assert.equal(page.window.document.querySelector("#preview").hidden, true);
  page.dom.window.close();
});

test("clearing content removes the loading placeholder", () => {
  const page = makePage();
  const message = page.window.document.querySelector("#message");
  message.value = "hello";
  message.dispatchEvent(new page.window.Event("input", { bubbles: true }));
  message.value = "";
  message.dispatchEvent(new page.window.Event("input", { bubbles: true }));
  assert.equal(page.window.document.querySelector("#preview").hidden, true);
  assert.equal(page.timers.size, 0);
  page.dom.window.close();
});

test("updated previews retain the last receipt dimensions while loading", async () => {
  const page = makePage();
  await previewMessage(page);
  const image = page.window.document.querySelector("#preview-image");
  Object.defineProperty(image, "naturalWidth", { value: 512 });
  Object.defineProperty(image, "naturalHeight", { value: 350 });
  const message = page.window.document.querySelector("#message");
  message.value = "changed";
  message.dispatchEvent(new page.window.Event("input", { bubbles: true }));
  const loading = page.window.document.querySelector("#preview-loading");
  assert.equal(loading.style.aspectRatio, "512 / 350");
  page.dom.window.close();
});

test("a stale response cannot approve an edited message", async () => {
  let finishFirst;
  const first = new Promise((resolve) => (finishFirst = resolve));
  const page = makePage((path, requests) =>
    requests.length === 1 ? first : response(previewResult()),
  );
  await previewMessage(page);
  const message = page.window.document.querySelector("#message");
  message.value = "changed";
  message.dispatchEvent(new page.window.Event("input", { bubbles: true }));
  await runTimers(page);
  assert.equal(page.requests.length, 1);
  finishFirst(response(previewResult()));
  await setImmediate();
  assert.equal(page.requests.length, 2);
  assert.equal(page.requests[1].data.text, "changed");
  assert.equal(page.window.document.querySelector("#send").disabled, false);
  page.dom.window.close();
});
