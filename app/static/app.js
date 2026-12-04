/* Galti Finder frontend. Plain JS, no framework, no build step.
 * Talks to the FastAPI backend in app/main.py (see docs/BUILD_PLAN.md "Phase 4").
 * Three screens (upload -> confirm -> tutor) driven by one `state` object below.
 */

(function () {
  "use strict";

  // ------------------------------------------------------------------
  // State
  // ------------------------------------------------------------------

  const state = {
    mode: "photo",
    language: "English",
    questionPhoto: null, // a PhotoSlot or null
    workingPhotos: [],   // array of PhotoSlot (may contain empty slots, file === null)
    studentQuestion: "",
    questionText: "",

    sessionId: null,
    images: [],   // [{id, role, page, width, height, url}]
    question: null,
    lines: [],    // transcript lines, grows sympy_ok once confirmed
    location: null,
    phase: null,
    level: 0,
    levelName: "",
    done: false,

    spotActive: false, // "find it yourself first": true between confirm and the reveal
    spotTried: [],      // wrongly-guessed line indices this stage, so their buttons stay muted

    teacherOpen: false,
    lastFailedRetry: null, // function to call when the user presses Retry
  };

  let slotCounter = 0;
  let revealOpacity = 1; // fades 0->1 when the box is revealed after the spot stage
  const CHAT_PLACEHOLDER_DEFAULT = "Type your reply…";

  // ------------------------------------------------------------------
  // Small DOM helpers
  // ------------------------------------------------------------------

  const $ = (id) => document.getElementById(id);

  function setHidden(el, hidden) {
    if (hidden) el.setAttribute("hidden", "");
    else el.removeAttribute("hidden");
  }

  function showScreen(name) {
    setHidden($("screen-upload"), name !== "upload");
    setHidden($("screen-confirm"), name !== "confirm");
    setHidden($("screen-tutor"), name !== "tutor");
    window.scrollTo({ top: 0, behavior: "auto" });
  }

  // ------------------------------------------------------------------
  // Error banner
  // ------------------------------------------------------------------

  function showError(message, retry) {
    $("error-banner-text").textContent = message;
    state.lastFailedRetry = typeof retry === "function" ? retry : null;
    setHidden($("error-banner-retry"), !state.lastFailedRetry);
    setHidden($("error-banner"), false);
  }

  function hideError() {
    setHidden($("error-banner"), true);
    state.lastFailedRetry = null;
  }

  $("error-banner-dismiss").addEventListener("click", hideError);
  $("error-banner-retry").addEventListener("click", () => {
    const retry = state.lastFailedRetry;
    hideError();
    if (retry) retry();
  });

  // ------------------------------------------------------------------
  // Progress overlay (cycling messages while an API call is in flight)
  // ------------------------------------------------------------------

  let progressTimer = null;

  function showProgress(messages) {
    let i = 0;
    $("progress-text").textContent = messages[0];
    setHidden($("progress-overlay"), false);
    if (progressTimer) clearInterval(progressTimer);
    if (messages.length > 1) {
      progressTimer = setInterval(() => {
        i = (i + 1) % messages.length;
        $("progress-text").textContent = messages[i];
      }, 4000);
    }
  }

  function hideProgress() {
    setHidden($("progress-overlay"), true);
    if (progressTimer) {
      clearInterval(progressTimer);
      progressTimer = null;
    }
  }

  // ------------------------------------------------------------------
  // Fetch wrapper
  // ------------------------------------------------------------------

  async function apiCall(url, options) {
    let response;
    try {
      response = await fetch(url, options);
    } catch (networkErr) {
      throw new Error("Couldn't reach the server. Check it's running and try again.");
    }
    let body = null;
    try {
      body = await response.json();
    } catch (parseErr) {
      body = null;
    }
    if (!response.ok) {
      const detail = (body && body.detail) || `Something went wrong (status ${response.status}).`;
      throw new Error(detail);
    }
    return body;
  }

  // ==================================================================
  // Image rotation: loading a file, rotating it on a <canvas>, and
  // keeping a rotated JPEG Blob ready to upload (BUILD_PLAN Phase 4:
  // "applied via canvas before upload").
  // ==================================================================

  function loadImageFromFile(file) {
    return new Promise((resolve, reject) => {
      const url = URL.createObjectURL(file);
      const img = new Image();
      img.onload = () => resolve(img);
      img.onerror = () => {
        URL.revokeObjectURL(url);
        reject(new Error("unreadable"));
      };
      img.src = url;
    });
  }

  function rotateToCanvas(img, degreesCw) {
    const rad = (degreesCw * Math.PI) / 180;
    const swap = degreesCw === 90 || degreesCw === 270;
    const canvas = document.createElement("canvas");
    canvas.width = swap ? img.naturalHeight : img.naturalWidth;
    canvas.height = swap ? img.naturalWidth : img.naturalHeight;
    const ctx = canvas.getContext("2d");
    ctx.translate(canvas.width / 2, canvas.height / 2);
    ctx.rotate(rad);
    ctx.drawImage(img, -img.naturalWidth / 2, -img.naturalHeight / 2);
    return canvas;
  }

  function canvasToBlob(canvas) {
    return new Promise((resolve) => canvas.toBlob((b) => resolve(b), "image/jpeg", 0.9));
  }

  /** One photo (question or one working page): a file, its rotation, and a
   * ready-to-upload rotated blob + preview URL. `unreadable` is set when the
   * browser could not decode the file (e.g. some HEIC files) - we still let
   * the user upload it unrotated; the server can read HEIC even if the
   * browser can't preview it. */
  function makeEmptySlot() {
    return { id: `slot-${++slotCounter}`, file: null, img: null, rotation: 0, blob: null, previewUrl: null, unreadable: false };
  }

  async function setSlotFile(slot, file) {
    if (slot.previewUrl) URL.revokeObjectURL(slot.previewUrl);
    slot.file = file;
    slot.rotation = 0;
    slot.blob = file;
    slot.unreadable = false;
    try {
      slot.img = await loadImageFromFile(file);
      await applyRotationToSlot(slot);
    } catch (err) {
      slot.img = null;
      slot.unreadable = true;
      slot.previewUrl = null;
    }
  }

  async function applyRotationToSlot(slot) {
    if (!slot.img) return;
    const canvas = rotateToCanvas(slot.img, slot.rotation);
    const blob = await canvasToBlob(canvas);
    if (slot.previewUrl) URL.revokeObjectURL(slot.previewUrl);
    slot.blob = blob || slot.file;
    slot.previewUrl = blob ? URL.createObjectURL(blob) : null;
  }

  async function rotateSlot(slot, direction) {
    const delta = direction === "left" ? 270 : 90;
    slot.rotation = (slot.rotation + delta) % 360;
    await applyRotationToSlot(slot);
  }

  // Inline SVG icons for the rotate buttons (font glyphs like &#10554; render as
  // broken tofu boxes on some systems - SVG always renders). Paths are the
  // Feather "rotate-ccw" / "rotate-cw" icons.
  function rotateIconSvg(direction) {
    if (direction === "left") {
      return (
        '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2.2" ' +
        'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
        '<polyline points="1 4 1 10 7 10"></polyline>' +
        '<path d="M3.51 15a9 9 0 1 0 2.13-9.36L1 10"></path>' +
        "</svg>"
      );
    }
    return (
      '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2.2" ' +
      'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<polyline points="23 4 23 10 17 10"></polyline>' +
      '<path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"></path>' +
      "</svg>"
    );
  }

  function rotateButtonsHtml() {
    return (
      '<button type="button" class="icon-btn rotate-btn rotate-left-btn" title="Rotate left" aria-label="Rotate left">' +
      rotateIconSvg("left") +
      "</button>" +
      '<button type="button" class="icon-btn rotate-btn rotate-right-btn" title="Rotate right" aria-label="Rotate right">' +
      rotateIconSvg("right") +
      "</button>"
    );
  }

  function wireRotateButtons(actions, slot, rerender) {
    const leftBtn = actions.querySelector(".rotate-left-btn");
    const rightBtn = actions.querySelector(".rotate-right-btn");
    if (leftBtn) {
      leftBtn.addEventListener("click", async () => {
        await rotateSlot(slot, "left");
        rerender();
      });
    }
    if (rightBtn) {
      rightBtn.addEventListener("click", async () => {
        await rotateSlot(slot, "right");
        rerender();
      });
    }
  }

  // ------------------------------------------------------------------
  // Screen 1: upload form
  // ------------------------------------------------------------------

  const MODE_FIELDS = { photo: "mode-photo-field", same_page: "mode-same-page-field", typed: "mode-typed-field" };

  function setMode(mode) {
    state.mode = mode;
    document.querySelectorAll("#mode-segmented .segment").forEach((btn) => {
      const active = btn.dataset.mode === mode;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-checked", String(active));
    });
    Object.entries(MODE_FIELDS).forEach(([m, id]) => setHidden($(id), m !== mode));
  }

  $("mode-segmented").addEventListener("click", (e) => {
    const btn = e.target.closest(".segment");
    if (btn) setMode(btn.dataset.mode);
  });

  // -- question photo slot --

  function renderQuestionPhotoSlot() {
    const container = $("question-photo-slot");
    const slot = state.questionPhoto;
    if (!slot || !slot.file) {
      container.innerHTML =
        '<label class="photo-dropzone" for="question-photo-input"><span class="photo-dropzone-icon" aria-hidden="true">+</span>' +
        "<span>Add a photo of the question</span></label>" +
        '<input type="file" id="question-photo-input" accept="image/*" capture="environment" class="visually-hidden-input">';
      $("question-photo-input").addEventListener("change", onQuestionPhotoChange);
      return;
    }
    const src = slot.previewUrl || "";
    container.innerHTML =
      '<div class="photo-preview">' +
      (slot.unreadable
        ? '<p class="helper-box">Added: ' + escapeForAttr(slot.file.name) + " (preview unavailable, but it will still upload)</p>"
        : `<img src="${src}" alt="Question photo preview">`) +
      '<div class="photo-preview-actions">' +
      (slot.unreadable ? "" : rotateButtonsHtml()) +
      '<button type="button" class="icon-btn remove-btn" title="Remove" aria-label="Remove photo">&times;</button>' +
      "</div></div>";
    const actions = container.querySelector(".photo-preview-actions");
    wireRotateButtons(actions, slot, renderQuestionPhotoSlot);
    actions.querySelector(".remove-btn").addEventListener("click", () => {
      if (slot.previewUrl) URL.revokeObjectURL(slot.previewUrl);
      state.questionPhoto = null;
      renderQuestionPhotoSlot();
    });
  }

  async function onQuestionPhotoChange(e) {
    const file = e.target.files && e.target.files[0];
    if (!file) return;
    const slot = makeEmptySlot();
    await setSlotFile(slot, file);
    state.questionPhoto = slot;
    renderQuestionPhotoSlot();
  }

  // -- working photo slots (up to 3) --

  function renderWorkingPhotosList() {
    const list = $("working-photos-list");
    list.innerHTML = "";
    state.workingPhotos.forEach((slot, i) => {
      const row = document.createElement("div");
      row.className = "photo-slot-row";
      const pageLabel = document.createElement("span");
      pageLabel.className = "page-label";
      pageLabel.textContent = `Page ${i + 1}`;
      row.appendChild(pageLabel);

      const slotWrap = document.createElement("div");
      slotWrap.className = "photo-slot";

      if (!slot.file) {
        slotWrap.innerHTML =
          `<label class="photo-dropzone" for="${slot.id}">` +
          '<span class="photo-dropzone-icon" aria-hidden="true">+</span>' +
          `<span>Add page ${i + 1} of your working</span></label>` +
          `<input type="file" id="${slot.id}" accept="image/*" capture="environment" class="visually-hidden-input">`;
      } else {
        const src = slot.previewUrl || "";
        slotWrap.innerHTML =
          '<div class="photo-preview">' +
          (slot.unreadable
            ? '<p class="helper-box">Added: ' + escapeForAttr(slot.file.name) + " (preview unavailable, but it will still upload)</p>"
            : `<img src="${src}" alt="Working page ${i + 1} preview">`) +
          '<div class="photo-preview-actions">' +
          (slot.unreadable ? "" : rotateButtonsHtml()) +
          '<button type="button" class="icon-btn remove-btn" title="Remove" aria-label="Remove photo">&times;</button>' +
          "</div></div>";
      }
      row.appendChild(slotWrap);
      list.appendChild(row);

      if (!slot.file) {
        $(slot.id).addEventListener("change", async (e) => {
          const file = e.target.files && e.target.files[0];
          if (!file) return;
          await setSlotFile(slot, file);
          renderWorkingPhotosList();
        });
      } else {
        const actions = slotWrap.querySelector(".photo-preview-actions");
        wireRotateButtons(actions, slot, renderWorkingPhotosList);
        actions.querySelector(".remove-btn").addEventListener("click", () => {
          if (slot.previewUrl) URL.revokeObjectURL(slot.previewUrl);
          state.workingPhotos.splice(i, 1);
          if (state.workingPhotos.length === 0) state.workingPhotos.push(makeEmptySlot());
          renderWorkingPhotosList();
        });
      }
    });
    setHidden($("add-page-btn"), state.workingPhotos.length >= 3);
  }

  $("add-page-btn").addEventListener("click", () => {
    if (state.workingPhotos.length >= 3) return;
    state.workingPhotos.push(makeEmptySlot());
    renderWorkingPhotosList();
  });

  function escapeForAttr(text) {
    const div = document.createElement("div");
    div.textContent = text;
    return div.innerHTML;
  }

  function resetUploadForm() {
    state.mode = "photo";
    state.questionPhoto = null;
    state.workingPhotos = [makeEmptySlot()];
    $("question-text-input").value = "";
    $("student-question-input").value = "";
    $("language-select").value = "English";
    setHidden($("upload-validation-error"), true);
    setMode("photo");
    renderQuestionPhotoSlot();
    renderWorkingPhotosList();
  }

  // -- submit --

  $("upload-form").addEventListener("submit", (e) => {
    e.preventDefault();
    submitUpload();
  });

  async function submitUpload() {
    hideError();
    const errorEl = $("upload-validation-error");
    setHidden(errorEl, true);

    const workingSlots = state.workingPhotos.filter((s) => s.file);
    if (workingSlots.length === 0) {
      errorEl.textContent = "Please add at least one photo of your working.";
      setHidden(errorEl, false);
      return;
    }
    if (state.mode === "photo" && !(state.questionPhoto && state.questionPhoto.file)) {
      errorEl.textContent = "Please add a photo of the question, or switch to another mode.";
      setHidden(errorEl, false);
      return;
    }
    const typedQuestion = $("question-text-input").value.trim();
    if (state.mode === "typed" && !typedQuestion) {
      errorEl.textContent = "Please type the question.";
      setHidden(errorEl, false);
      return;
    }

    const form = new FormData();
    form.append("question_mode", state.mode);
    form.append("language", $("language-select").value);
    const studentQuestion = $("student-question-input").value.trim();
    if (studentQuestion) form.append("student_question", studentQuestion);
    if (state.mode === "typed") form.append("question_text", typedQuestion);
    if (state.mode === "photo" && state.questionPhoto && state.questionPhoto.file) {
      form.append("question_photo", state.questionPhoto.blob || state.questionPhoto.file, "question.jpg");
    }
    workingSlots.forEach((slot, i) => {
      form.append("working_photos", slot.blob || slot.file, `working-${i + 1}.jpg`);
    });

    showProgress(["Reading your handwriting…", "Separating the question from your working…", "Lining up each step…"]);
    $("upload-submit-btn").disabled = true;
    try {
      const data = await apiCall("/api/upload", { method: "POST", body: form });
      hideProgress();
      $("upload-submit-btn").disabled = false;
      onUploadSuccess(data);
    } catch (err) {
      hideProgress();
      $("upload-submit-btn").disabled = false;
      showError(err.message, submitUpload);
    }
  }

  function onUploadSuccess(data) {
    state.sessionId = data.session_id;
    state.images = data.images;
    state.question = data.question;
    state.lines = data.lines;
    setHidden($("teacher-toggle"), false);
    buildConfirmScreen();
    showScreen("confirm");
  }

  // ------------------------------------------------------------------
  // Overlay canvas drawing (shared by confirm + tutor screens)
  // ------------------------------------------------------------------

  const overlays = []; // { canvas, img, draw() } - redrawn on resize

  function registerOverlay(canvas, imgEl, drawFn) {
    const entry = { canvas, img: imgEl, draw: drawFn };
    overlays.push(entry);
    const resize = () => {
      resizeCanvasForElement(canvas, imgEl);
      drawFn();
    };
    if (imgEl.complete && imgEl.naturalWidth) resize();
    imgEl.addEventListener("load", resize);
    entry._resize = resize;
    return entry;
  }

  function resizeCanvasForElement(canvas, imgEl) {
    const dpr = window.devicePixelRatio || 1;
    const w = imgEl.clientWidth || imgEl.width || 1;
    const h = imgEl.clientHeight || imgEl.height || 1;
    canvas.width = Math.max(1, Math.round(w * dpr));
    canvas.height = Math.max(1, Math.round(h * dpr));
    canvas.style.width = w + "px";
    canvas.style.height = h + "px";
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  window.addEventListener("resize", () => overlays.forEach((o) => o._resize()));

  function boxToRect(box, canvas) {
    const dpr = window.devicePixelRatio || 1;
    const w = canvas.width / dpr;
    const h = canvas.height / dpr;
    const [ymin, xmin, ymax, xmax] = box;
    return {
      x: (xmin / 1000) * w,
      y: (ymin / 1000) * h,
      w: ((xmax - xmin) / 1000) * w,
      h: ((ymax - ymin) / 1000) * h,
    };
  }

  function drawRoundedRect(ctx, x, y, w, h, r, color, lineWidth) {
    const rad = Math.min(r, w / 2, h / 2);
    ctx.beginPath();
    ctx.moveTo(x + rad, y);
    ctx.arcTo(x + w, y, x + w, y + h, rad);
    ctx.arcTo(x + w, y + h, x, y + h, rad);
    ctx.arcTo(x, y + h, x, y, rad);
    ctx.arcTo(x, y, x + w, y, rad);
    ctx.closePath();
    ctx.strokeStyle = color;
    ctx.lineWidth = lineWidth;
    ctx.stroke();
  }

  function drawTick(ctx, rect, canvasWidth) {
    const r = 8;
    let cx = rect.x + rect.w + r + 6;
    if (cx + r > canvasWidth) cx = rect.x + rect.w - r - 2; // no room on the right: just inside
    const cy = rect.y + rect.h / 2;
    ctx.fillStyle = "rgba(47, 143, 82, 0.9)";
    ctx.beginPath();
    ctx.arc(cx, cy, r, 0, Math.PI * 2);
    ctx.fill();
    ctx.strokeStyle = "#fff";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(cx - 3.5, cy);
    ctx.lineTo(cx - 1, cy + 3);
    ctx.lineTo(cx + 4, cy - 3);
    ctx.stroke();
  }

  // The "Look here" tag goes beside the box (right, else left, else below),
  // never above it, where it covered the student's previous line.
  function drawSideTag(ctx, rect, text, color, canvasWidth) {
    ctx.font = "600 12px -apple-system, Arial, sans-serif";
    const tagW = ctx.measureText(text).width + 12;
    const tagH = 19;
    let x = rect.x + rect.w + 8;
    let y = rect.y + rect.h / 2 - tagH / 2;
    if (x + tagW > canvasWidth) {
      x = rect.x - tagW - 8;
      if (x < 0) {
        x = rect.x;
        y = rect.y + rect.h + 4;
      }
    }
    drawTag(ctx, x, y + tagH + 2, text, color);
  }

  function drawTag(ctx, x, y, text, color) {
    ctx.font = "600 12px -apple-system, Arial, sans-serif";
    const padX = 6, padY = 3;
    const metrics = ctx.measureText(text);
    const tagW = metrics.width + padX * 2;
    const tagH = 16 + padY;
    const tagY = Math.max(0, y - tagH - 2);
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.moveTo(x + 4, tagY);
    ctx.arcTo(x + tagW, tagY, x + tagW, tagY + tagH, 4);
    ctx.arcTo(x + tagW, tagY + tagH, x, tagY + tagH, 4);
    ctx.arcTo(x, tagY + tagH, x, tagY, 4);
    ctx.arcTo(x, tagY, x + tagW, tagY, 4);
    ctx.closePath();
    ctx.fill();
    ctx.fillStyle = "#fff";
    ctx.fillText(text, x + padX, tagY + tagH - padY - 3);
  }

  // ------------------------------------------------------------------
  // Screen 2: confirm
  // ------------------------------------------------------------------

  const lineHighlight = { imageId: null, index: null };

  function setLineHighlight(imageId, index) {
    lineHighlight.imageId = imageId;
    lineHighlight.index = index;
    redrawAllOverlays();
  }

  function buildConfirmScreen() {
    overlays.length = 0;
    $("confirm-question-text").value = state.question.text || "";

    const workingImages = state.images.filter((img) => img.role === "working");
    const container = $("confirm-images");
    container.innerHTML = "";

    workingImages.forEach((image) => {
      const wrap = document.createElement("div");
      wrap.className = "overlay-image-wrap";
      wrap.innerHTML =
        `<img data-image-id="${image.id}" src="${image.url}" alt="Working page ${image.page || ""}">` +
        "<canvas></canvas>" +
        `<span class="overlay-page-label">Page ${image.page || ""}</span>`;
      container.appendChild(wrap);
      const imgEl = wrap.querySelector("img");
      const canvas = wrap.querySelector("canvas");
      const linesForImage = state.lines.filter((l) => l.image_id === image.id);
      registerOverlay(canvas, imgEl, () => drawConfirmOverlay(canvas, linesForImage));
    });

    const list = $("confirm-lines-list");
    list.innerHTML = "";
    state.lines.forEach((line) => {
      const row = document.createElement("div");
      row.className = "confirm-line-row";
      row.dataset.index = String(line.index);
      row.innerHTML =
        `<span class="line-number">${line.index}.</span>` +
        `<input type="text" data-index="${line.index}" value="${escapeForAttr(line.written)}">`;
      list.appendChild(row);
      const input = row.querySelector("input");
      const highlight = () => {
        lineHighlight.imageId = line.image_id;
        lineHighlight.index = line.index;
        row.classList.add("active");
        redrawAllOverlays();
      };
      const unhighlight = () => {
        lineHighlight.imageId = null;
        lineHighlight.index = null;
        row.classList.remove("active");
        redrawAllOverlays();
      };
      input.addEventListener("focus", highlight);
      input.addEventListener("mouseenter", highlight);
      input.addEventListener("blur", unhighlight);
      input.addEventListener("mouseleave", unhighlight);
    });
  }

  function redrawAllOverlays() {
    overlays.forEach((o) => o.draw());
  }

  function drawConfirmOverlay(canvas, lines) {
    const dpr = window.devicePixelRatio || 1;
    const ctx = canvas.getContext("2d");
    ctx.clearRect(0, 0, canvas.width / dpr, canvas.height / dpr);
    lines.forEach((line) => {
      if (!line.box_2d) return;
      const rect = boxToRect(line.box_2d, canvas);
      const isActive = lineHighlight.index === line.index;
      drawRoundedRect(ctx, rect.x, rect.y, rect.w, rect.h, 6, isActive ? "#2c4d78" : "rgba(44, 77, 120, 0.35)", isActive ? 3 : 1.5);
      ctx.fillStyle = isActive ? "#2c4d78" : "rgba(44, 77, 120, 0.6)";
      ctx.font = "700 11px -apple-system, Arial, sans-serif";
      ctx.fillText(String(line.index), rect.x + 3, Math.max(10, rect.y - 3));
    });
  }

  $("confirm-submit-btn").addEventListener("click", submitConfirm);

  async function submitConfirm() {
    hideError();
    const lines = Array.from(document.querySelectorAll("#confirm-lines-list input")).map((input) => ({
      index: Number(input.dataset.index),
      written: input.value,
    }));
    const payload = {
      session_id: state.sessionId,
      question_text: $("confirm-question-text").value,
      lines,
    };
    showProgress(["Solving it myself first…", "Checking every step…", "Finding where it went wrong…"]);
    $("confirm-submit-btn").disabled = true;
    try {
      const data = await apiCall("/api/confirm", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      hideProgress();
      $("confirm-submit-btn").disabled = false;
      onConfirmSuccess(data);
    } catch (err) {
      hideProgress();
      $("confirm-submit-btn").disabled = false;
      showError(err.message, submitConfirm);
    }
  }

  function onConfirmSuccess(data) {
    state.lines = data.lines;
    state.location = data.location;
    state.phase = data.phase;
    state.level = data.level;
    state.levelName = data.level_name;
    state.spotActive = data.spot === true;
    state.spotTried = [];
    revealOpacity = 1;
    buildTutorScreen();
    appendChatBubble("tutor", data.message);
    showScreen("tutor");
    refreshTeacherViewIfOpen();
  }

  // ------------------------------------------------------------------
  // Screen 3: tutor
  // ------------------------------------------------------------------

  function buildTutorScreen() {
    overlays.length = 0;
    $("chat-messages").innerHTML = "";
    setHidden($("done-card"), true);
    setHidden($("found-badge"), true);

    $("tutor-question-text").textContent = state.question.text || "";
    const questionImage = state.images.find((img) => img.role === "question");
    const thumbBtn = $("tutor-question-thumb-btn");
    if (questionImage) {
      $("tutor-question-thumb").src = questionImage.url;
      setHidden(thumbBtn, false);
      thumbBtn.onclick = () => openLightbox(questionImage.url);
    } else {
      setHidden(thumbBtn, true);
    }

    renderTutorImages();

    // A finished session hides the chat box behind the done card; a new
    // session must bring both back to their starting state.
    setHidden($("chat-form"), false);
    setHidden($("done-card"), true);
    $("chat-input").value = "";

    if (state.spotActive) {
      enterSpotMode();
    } else {
      exitSpotMode();
      renderLocationBadge();
      updateHintMeter(state.level);
    }
  }

  // ------------------------------------------------------------------
  // "Find it yourself first" (spot stage, BUILD_PLAN "Phase 5b")
  // ------------------------------------------------------------------

  function enterSpotMode() {
    setHidden($("location-badge"), true);
    setHidden($("found-badge"), true);
    setHidden($("hint-meter"), true);
    setHidden($("hint-meter-spot"), false);
    setHidden($("spot-panel"), false);
    $("chat-input").disabled = true;
    $("chat-input").placeholder = "Tap the line you think went wrong";
    $("chat-send-btn").disabled = true;
    renderSpotLines();
  }

  function exitSpotMode() {
    setHidden($("hint-meter-spot"), true);
    setHidden($("hint-meter"), false);
    setHidden($("spot-panel"), true);
    $("chat-input").disabled = false;
    $("chat-input").placeholder = CHAT_PLACEHOLDER_DEFAULT;
    $("chat-send-btn").disabled = false;
  }

  function renderSpotLines() {
    const container = $("spot-lines");
    container.innerHTML = "";
    state.lines.forEach((line) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "spot-line-btn";
      btn.dataset.index = String(line.index);
      btn.innerHTML =
        `<span class="spot-line-number">Line ${line.index}:</span>` +
        `<span class="spot-line-text">$${line.written}$</span>`;
      if (state.spotTried.includes(line.index)) {
        btn.classList.add("tried");
        btn.disabled = true;
      }
      const onEnter = () => setLineHighlight(line.image_id, line.index);
      const onLeave = () => setLineHighlight(null, null);
      btn.addEventListener("mouseenter", onEnter);
      btn.addEventListener("focus", onEnter);
      btn.addEventListener("mouseleave", onLeave);
      btn.addEventListener("blur", onLeave);
      btn.addEventListener("click", () => submitSpotGuess(line.index));
      container.appendChild(btn);
      renderMath(btn);
    });
  }

  function disableSpotButtons(disabled) {
    document.querySelectorAll(".spot-line-btn").forEach((btn) => {
      const tried = state.spotTried.includes(Number(btn.dataset.index));
      btn.disabled = disabled || tried;
    });
    $("spot-not-sure-btn").disabled = disabled;
  }

  async function submitSpotGuess(line) {
    hideError();
    appendChatBubble("student", line === null ? "I'm not sure" : `I think it's line ${line}`);
    disableSpotButtons(true);

    const retry = () => submitSpotGuess(line);
    try {
      const data = await apiCall("/api/spot", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: state.sessionId, line }),
      });
      onSpotSuccess(data, line);
    } catch (err) {
      disableSpotButtons(false);
      showError(err.message, retry);
    }
  }

  $("spot-not-sure-btn").addEventListener("click", () => submitSpotGuess(null));

  function onSpotSuccess(data, guessedLine) {
    appendChatBubble("tutor", data.message);
    state.phase = data.phase;
    state.level = data.level;
    state.levelName = data.level_name;

    if (data.spot_result === "try_again") {
      if (guessedLine !== null) state.spotTried.push(guessedLine);
      renderSpotLines();
      setLineHighlight(null, null);
      return;
    }

    // "found" or "revealed": the mystery is over, show everything.
    state.location = data.location;
    state.lines = data.lines;
    state.spotActive = false;
    setLineHighlight(null, null);
    exitSpotMode();
    renderLocationBadge();
    revealErrorBox(data.spot_result === "found" && data.attempts === 0);  // badge only on a first-try find
    refreshTeacherViewIfOpen();
  }

  function prefersReducedMotion() {
    return window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  }

  function revealErrorBox(foundByStudent) {
    overlays.length = 0;
    renderTutorImages();
    updateHintMeter(state.level);
    setHidden($("found-badge"), !foundByStudent);

    if (prefersReducedMotion()) {
      revealOpacity = 1;
      redrawAllOverlays();
      return;
    }
    const duration = 320;
    const start = performance.now();
    revealOpacity = 0;
    const step = (now) => {
      revealOpacity = Math.min(1, (now - start) / duration);
      redrawAllOverlays();
      if (revealOpacity < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }

  function renderLocationBadge() {
    const badge = $("location-badge");
    const loc = state.location;
    if (!loc) {
      setHidden(badge, true);
      return;
    }
    badge.className = "location-badge mode-" + loc.mode;
    if (loc.mode === "no_error") {
      badge.textContent = "✓ All steps check out";
    } else if (loc.mode === "ask_to_explain") {
      badge.textContent = "Let's double-check this step together";
    } else {
      badge.textContent = "A step needs a closer look";
    }
    setHidden(badge, false);
  }

  function renderTutorImages() {
    const workingImages = state.images.filter((img) => img.role === "working");
    const container = $("tutor-images");
    container.innerHTML = "";
    const loc = state.location;

    workingImages.forEach((image) => {
      const wrap = document.createElement("div");
      wrap.className = "overlay-image-wrap";
      wrap.innerHTML =
        `<img data-image-id="${image.id}" src="${image.url}" alt="Working page ${image.page || ""}">` +
        "<canvas></canvas>" +
        `<span class="overlay-page-label">Page ${image.page || ""}</span>`;
      container.appendChild(wrap);
      const imgEl = wrap.querySelector("img");
      const canvas = wrap.querySelector("canvas");
      const linesForImage = state.lines.filter((l) => l.image_id === image.id);
      registerOverlay(canvas, imgEl, () => drawTutorOverlay(canvas, linesForImage, image.id, loc));
    });

    const hasBoxOnImage = loc && loc.line && loc.box_2d && loc.image_id && loc.mode !== "no_error";
    const needsFallback = loc && loc.line && loc.mode !== "no_error" && !hasBoxOnImage;
    setHidden($("no-box-fallback"), !needsFallback);
    if (needsFallback) {
      const list = $("fallback-lines-list");
      list.innerHTML = "";
      state.lines.forEach((line) => {
        const li = document.createElement("li");
        li.textContent = `${line.index}. ${line.written}`;
        if (line.index === loc.line) li.classList.add("flagged");
        list.appendChild(li);
      });
    }
  }

  function drawTutorOverlay(canvas, lines, imageId, loc) {
    const dpr = window.devicePixelRatio || 1;
    const ctx = canvas.getContext("2d");
    ctx.clearRect(0, 0, canvas.width / dpr, canvas.height / dpr);

    if (state.spotActive) {
      // No ticks, no "look here" box: that would give the mistake away.
      // Only a faint highlight on the line currently hovered/focused.
      lines.forEach((line) => {
        if (!line.box_2d) return;
        if (lineHighlight.index === line.index && lineHighlight.imageId === imageId) {
          const rect = boxToRect(line.box_2d, canvas);
          drawRoundedRect(ctx, rect.x, rect.y, rect.w, rect.h, 6, "#2c4d78", 3);
        }
      });
      return;
    }

    // A small tick beside each line SymPy checked as correct (not a box,
    // which read like a second highlighted mistake).
    lines.forEach((line) => {
      if (!line.box_2d || line.sympy_ok !== true) return;
      if (loc && loc.line === line.index) return;
      drawTick(ctx, boxToRect(line.box_2d, canvas), canvas.width / dpr);
    });

    if (loc && loc.line && loc.box_2d && loc.image_id === imageId && loc.mode !== "no_error") {
      const color = loc.mode === "ask_to_explain" ? "#b8791a" : "#c2342f";
      const rect = boxToRect(loc.box_2d, canvas);
      ctx.save();
      ctx.globalAlpha = revealOpacity; // gently fades in right after the spot reveal
      drawRoundedRect(ctx, rect.x, rect.y, rect.w, rect.h, 8, color, 3);
      drawSideTag(ctx, rect, "Look here", color, canvas.width / dpr);
      ctx.restore();
    }
  }

  function updateHintMeter(level) {
    document.querySelectorAll("#hint-meter .hint-step").forEach((step) => {
      const stepLevel = Number(step.dataset.level);
      step.classList.toggle("done", stepLevel < level);
      step.classList.toggle("current", stepLevel === level);
    });
  }

  // -- chat --

  function renderMath(el) {
    if (window.renderMathInElement) {
      window.renderMathInElement(el, {
        delimiters: [
          { left: "$$", right: "$$", display: true },
          { left: "$", right: "$", display: false },
        ],
        throwOnError: false,
      });
    }
  }

  function appendChatBubble(role, text) {
    const messages = $("chat-messages");
    const bubble = document.createElement("div");
    bubble.className = "chat-bubble " + role;
    bubble.textContent = text;
    messages.appendChild(bubble);
    renderMath(bubble);
    messages.scrollTop = messages.scrollHeight;
    return bubble;
  }

  function setChatBusy(busy) {
    $("chat-input").disabled = busy;
    $("chat-send-btn").disabled = busy;
    setHidden($("typing-indicator"), !busy);
    if (busy) $("chat-messages").scrollTop = $("chat-messages").scrollHeight;
  }

  $("chat-form").addEventListener("submit", (e) => {
    e.preventDefault();
    sendTurn();
  });

  $("chat-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendTurn();
    }
  });

  $("chat-input").addEventListener("input", (e) => {
    e.target.style.height = "auto";
    e.target.style.height = Math.min(96, e.target.scrollHeight) + "px";
  });

  async function sendTurn() {
    const input = $("chat-input");
    const message = input.value.trim();
    if (!message || $("chat-input").disabled) return;
    hideError();
    appendChatBubble("student", message);
    input.value = "";
    input.style.height = "auto";
    setChatBusy(true);

    const doSend = async () => {
      try {
        const data = await apiCall("/api/turn", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ session_id: state.sessionId, message }),
        });
        setChatBusy(false);
        onTurnSuccess(data);
      } catch (err) {
        setChatBusy(false);
        showError(err.message, doSend);
      }
    };
    await doSend();
  }

  function onTurnSuccess(data) {
    state.phase = data.phase;
    state.level = data.level;
    state.levelName = data.level_name;
    appendChatBubble("tutor", data.message);
    updateHintMeter(data.level);
    if (data.done) {
      state.done = true;
      setHidden($("chat-form"), true);
      $("done-takeaway").textContent = data.takeaway || data.message;
      renderMath($("done-takeaway"));
      setHidden($("done-card"), false);
      $("done-card").scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
    refreshTeacherViewIfOpen();
  }

  $("restart-btn").addEventListener("click", () => {
    state.sessionId = null;
    state.images = [];
    state.question = null;
    state.lines = [];
    state.location = null;
    state.phase = null;
    state.level = 0;
    state.done = false;
    state.spotActive = false;
    state.spotTried = [];
    revealOpacity = 1;
    overlays.length = 0;
    setHidden($("teacher-toggle"), true);
    closeTeacherPanel();
    resetUploadForm();
    showScreen("upload");
  });

  // ------------------------------------------------------------------
  // Teacher view
  // ------------------------------------------------------------------

  function openTeacherPanel() {
    state.teacherOpen = true;
    setHidden($("teacher-scrim"), false);
    setHidden($("teacher-panel"), false);
    refreshTeacherView();
  }

  function closeTeacherPanel() {
    state.teacherOpen = false;
    setHidden($("teacher-scrim"), true);
    setHidden($("teacher-panel"), true);
  }

  $("teacher-toggle").addEventListener("click", openTeacherPanel);
  $("teacher-close-btn").addEventListener("click", closeTeacherPanel);
  $("teacher-scrim").addEventListener("click", closeTeacherPanel);

  function refreshTeacherViewIfOpen() {
    if (state.teacherOpen) refreshTeacherView();
  }

  const SYMPY_MARK = { true: ["✓", "ok"], false: ["✗", "bad"] };

  async function refreshTeacherView() {
    if (!state.sessionId) return;
    try {
      const data = await apiCall(`/api/session/${state.sessionId}/teacher`, { method: "GET" });
      renderTeacherView(data);
    } catch (err) {
      $("teacher-panel-body").innerHTML = `<p class="helper">Couldn't load the teacher view: ${escapeForAttr(err.message)}</p>`;
    }
  }

  function section(title, innerHtml) {
    return `<div class="teacher-section"><h3>${title}</h3>${innerHtml}</div>`;
  }

  function kv(label, value) {
    return `<div class="teacher-kv"><dt>${label}</dt><dd>${value}</dd></div>`;
  }

  function renderTeacherView(data) {
    const body = $("teacher-panel-body");
    let html = "";

    html += section(
      "Lines",
      '<div class="teacher-lines">' +
        data.lines
          .map((line) => {
            const [mark, cls] = line.sympy_ok === null || line.sympy_ok === undefined ? ["?", "unk"] : SYMPY_MARK[line.sympy_ok];
            return (
              `<div class="teacher-line-row"><span class="mark ${cls}">${mark}</span>` +
              `<span>${line.index}. ${escapeForAttr(line.written)} <em>(${escapeForAttr(line.kind)})</em></span></div>`
            );
          })
          .join("") +
        "</div>"
    );

    if (data.location) {
      html += section(
        "Location",
        kv("Line", data.location.line === null ? "none" : data.location.line) +
          kv("Mode", escapeForAttr(data.location.mode)) +
          kv("Source", escapeForAttr(data.location.source)) +
          kv("Confident", data.location.confident ? "yes" : "no")
      );
    }

    if (data.diagnosis) {
      html += section(
        "Diagnosis",
        kv("Understanding", escapeForAttr(data.diagnosis.understanding_type)) +
          kv("Confidence", escapeForAttr(data.diagnosis.confidence)) +
          `<p class="helper">${escapeForAttr(data.diagnosis.error_description || "(no error)")}</p>` +
          `<p class="helper"><strong>Correct so far:</strong> ${escapeForAttr(data.diagnosis.correct_so_far)}</p>` +
          `<p class="teacher-hidden-note">Corrected step (hidden from student): ${escapeForAttr(data.diagnosis.corrected_step || "-")}</p>`
      );
    }

    const lastPlanItem = [...data.history].reverse().find((h) => h.role === "tutor" && h.plan);
    if (lastPlanItem) {
      html += section(
        "Current plan",
        kv("Error type", escapeForAttr(lastPlanItem.plan.error_type || "-")) +
          kv("Strategy", escapeForAttr(lastPlanItem.plan.strategy || "-")) +
          kv("Intention", escapeForAttr(lastPlanItem.plan.intention || "-"))
      );
    }

    html += section(
      "Ladder history",
      '<div class="teacher-history">' +
        data.history
          .map(
            (h) =>
              `<div class="teacher-history-item"><span class="role">${h.role}</span> ` +
              `<span class="meta">${h.level !== null && h.level !== undefined ? "L" + h.level : ""} ` +
              `${h.label ? h.label : ""} ${h.verified === null || h.verified === undefined ? "" : h.verified ? "verified" : "unverified"}</span>` +
              `<div>${escapeForAttr(h.text)}</div></div>`
          )
          .join("") +
        "</div>"
    );

    if (data.reference) {
      html += section(
        "Reference solution (hidden from student)",
        kv("Final answer", escapeForAttr(data.reference.final_answer)) +
          "<ol>" +
          data.reference.steps.map((s) => `<li>${escapeForAttr(s)}</li>`).join("") +
          "</ol>"
      );
    }

    html += section("Stats", kv("LLM calls", data.llm_calls) + kv("Phase", escapeForAttr(data.phase)) + kv("Stuck count", data.stuck_count));

    if (data.calls && data.calls.length) {
      html += section(
        "Call log",
        '<table class="teacher-calls-table"><thead><tr><th>Stage</th><th>Task</th><th>Model</th><th>s</th><th>Cached</th><th>Fallbacks</th></tr></thead><tbody>' +
          data.calls
            .map(
              (c) =>
                `<tr><td>${escapeForAttr(c.stage || "-")}</td><td>${escapeForAttr(c.task)}</td><td>${escapeForAttr(c.model)}</td>` +
                `<td>${Number(c.seconds).toFixed(2)}</td><td class="${c.cached ? "cached" : ""}">${c.cached ? "yes" : "no"}</td>` +
                `<td>${(c.fallbacks || []).join(", ") || "-"}</td></tr>`
            )
            .join("") +
          "</tbody></table>"
      );
    }

    body.innerHTML = html;
  }

  // ------------------------------------------------------------------
  // Lightbox
  // ------------------------------------------------------------------

  function openLightbox(url) {
    $("lightbox-img").src = url;
    setHidden($("image-lightbox"), false);
  }
  function closeLightbox() {
    setHidden($("image-lightbox"), true);
    $("lightbox-img").src = "";
  }
  $("lightbox-close").addEventListener("click", closeLightbox);
  $("image-lightbox").addEventListener("click", (e) => {
    if (e.target.id === "image-lightbox") closeLightbox();
  });

  // ------------------------------------------------------------------
  // Init
  // ------------------------------------------------------------------

  resetUploadForm();
  showScreen("upload");

  fetch("/api/mode")
    .then((res) => (res.ok ? res.json() : null))
    .then((mode) => {
      if (mode && mode.fake_ai) setHidden($("demo-banner"), false);
    })
    .catch(() => {});
})();
