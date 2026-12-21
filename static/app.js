const form = document.querySelector("#print-form");
const message = document.querySelector("#message");
const image = document.querySelector("#image");
const status = document.querySelector("#status");
const preview = document.querySelector("#preview");
const previewImage = document.querySelector("#preview-image");
const previewLoading = document.querySelector("#preview-loading");
const metadata = document.querySelector("#preview-metadata");
const send = document.querySelector("#send");

const MAX_FILE_BYTES = 20 * 1024 * 1024;
const MAX_ENCODED_LENGTH = Math.floor((2 * 1024 * 1024) / 3) * 4;
const MAX_IMAGE_SIDE = 1600;
let approvedSubmission = null;
let previewUrl = null;
let previewTimer = null;
let previewInFlight = false;
let revision = 0;
let busyRetries = 0;

function setStatus(text, isError = false) {
  status.textContent = text;
  status.dataset.kind = isError ? "error" : "notice";
}

function clearPreview() {
  approvedSubmission = null;
  send.disabled = true;
  preview.hidden = true;
  previewLoading.hidden = true;
  if (previewImage.naturalWidth && previewImage.naturalHeight) {
    previewLoading.style.aspectRatio = `${previewImage.naturalWidth} / ${previewImage.naturalHeight}`;
  }
  previewImage.hidden = true;
  previewImage.removeAttribute("src");
  metadata.textContent = "";
  if (previewUrl) URL.revokeObjectURL(previewUrl);
  previewUrl = null;
}

function hasContent() {
  return Boolean(message.value.trim() || image.files[0]);
}

function schedulePreview() {
  revision += 1;
  busyRetries = 0;
  clearPreview();
  clearTimeout(previewTimer);
  previewTimer = null;
  setStatus("");
  if (!hasContent()) return;
  preview.hidden = false;
  previewLoading.hidden = false;
  previewTimer = setTimeout(() => {
    previewTimer = null;
    void createPreview();
  }, 600);
}

message.addEventListener("input", schedulePreview);
image.addEventListener("change", schedulePreview);

async function loadImage(file) {
  const url = URL.createObjectURL(file);
  try {
    const source = new Image();
    await new Promise((resolve, reject) => {
      source.onload = resolve;
      source.onerror = () => reject(new Error("Could not read this image."));
      source.src = url;
    });
    return source;
  } finally {
    URL.revokeObjectURL(url);
  }
}

function drawImage(source) {
  const scale = Math.min(
    1,
    MAX_IMAGE_SIDE / source.naturalWidth,
    MAX_IMAGE_SIDE / source.naturalHeight,
  );
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.floor(source.naturalWidth * scale));
  canvas.height = Math.max(1, Math.floor(source.naturalHeight * scale));
  const context = canvas.getContext("2d");
  if (!context) throw new Error("Could not process this image.");
  context.fillStyle = "#fff";
  context.fillRect(0, 0, canvas.width, canvas.height);
  context.drawImage(source, 0, 0, canvas.width, canvas.height);
  return canvas;
}

function encodedCanvas(canvas, type, quality) {
  const url = canvas.toDataURL(type, quality);
  if (!url.startsWith(`data:${type};base64,`)) return "";
  const encoded = url.slice(url.indexOf(",") + 1);
  return encoded.length <= MAX_ENCODED_LENGTH ? encoded : "";
}

async function prepareImage(file) {
  if (!file) return "";
  if (file.size > MAX_FILE_BYTES) {
    throw new Error("Image is too large (maximum 20 MB).");
  }
  const source = await loadImage(file);
  const canvas = drawImage(source);
  if (file.type === "image/png" || /\.png$/i.test(file.name)) {
    const png = encodedCanvas(canvas, "image/png");
    if (png) return png;
  }
  for (const quality of [0.9, 0.75, 0.55]) {
    const jpeg = encodedCanvas(canvas, "image/jpeg", quality);
    if (jpeg) return jpeg;
  }
  throw new Error("Could not reduce this image to the upload limit.");
}

async function postJson(path, data) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  return { response, result: await response.json() };
}

function showError(response, result) {
  const wait = response.headers.get("Retry-After");
  setStatus(
    result.error + (wait ? ` Try again in ${wait} seconds.` : ""),
    true,
  );
}

function showPreview(data, result) {
  const bytes = Uint8Array.from(atob(result.image), (char) =>
    char.charCodeAt(0),
  );
  previewUrl = URL.createObjectURL(new Blob([bytes], { type: "image/png" }));
  previewImage.src = previewUrl;
  previewImage.hidden = false;
  previewLoading.hidden = true;
  const details = result.metadata;
  metadata.textContent = `Location: ${details.location}. Timestamp: ${details.timestamp}.`;
  approvedSubmission = { ...data, preview: result.token };
  preview.hidden = false;
  send.disabled = false;
  setStatus("");
}

function retryBusyPreview(response, result) {
  if (response.status !== 503 || !result.error.startsWith("Printer is busy")) {
    return false;
  }
  if (busyRetries >= 3) return false;
  busyRetries += 1;
  setStatus("Printer busy; retrying preview…");
  previewTimer = setTimeout(() => {
    previewTimer = null;
    void createPreview();
  }, 1200);
  return true;
}

async function createPreview() {
  if (previewInFlight || !hasContent()) return;
  previewInFlight = true;
  const currentRevision = revision;
  const text = message.value;
  const file = image.files[0];
  try {
    const data = { text, image: await prepareImage(file) };
    if (currentRevision !== revision) return;
    const { response, result } = await postJson("./api/preview", data);
    if (currentRevision !== revision) return;
    if (response.ok) showPreview(data, result);
    else if (!retryBusyPreview(response, result)) {
      clearPreview();
      showError(response, result);
    }
  } catch (error) {
    if (currentRevision === revision) {
      clearPreview();
      setStatus(error.message || "Could not create a preview.", true);
    }
  } finally {
    previewInFlight = false;
    if (currentRevision !== revision && previewTimer === null && hasContent()) {
      void createPreview();
    }
  }
}

function setPrinting(printing) {
  message.disabled = printing;
  image.disabled = printing;
  send.disabled = printing || !approvedSubmission;
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!approvedSubmission || send.disabled) return;
  setStatus("");
  setPrinting(true);
  try {
    const { response, result } = await postJson(
      "./api/print",
      approvedSubmission,
    );
    if (!response.ok) {
      if (
        response.status === 409 &&
        result.error.startsWith("Preview changed")
      ) {
        schedulePreview();
      } else {
        showError(response, result);
      }
      return;
    }
    form.reset();
    clearPreview();
    setStatus("Sent to the printer.");
  } catch {
    clearPreview();
    setStatus(
      "Could not confirm delivery. Your message may already have printed; please do not retry immediately.",
      true,
    );
  } finally {
    setPrinting(false);
  }
});
