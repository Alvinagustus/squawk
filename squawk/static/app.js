"use strict";

const GREETING = "This is the tower. Say everything you have to do tonight, and I'll tell you what won't fit.";
const calm = matchMedia("(prefers-reduced-motion: reduce)");
const zone = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
const $ = (id) => document.getElementById(id);

let plan = null;
let mode = "plan";      // plan, typing, listening or thinking
let chosen = null;      // the id of the job being changed, or "stop"
let note = null;        // something to say instead of the tower's last line
let recording = null;
let pieces = null;
let test = null;        // when the 60 second test began, and how long it took
let arriving = false;
let device = null;      // this browser's address for notifications, once it has one
// Set when this night follows one the owner kept, as in /#next-<plan>.
const after = location.hash.startsWith("#next-") ? location.hash.slice(6) : "";

function make(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function button(text, className, action) {
  const node = make("button", className, text);
  node.type = "button";
  node.addEventListener("click", () => attempt(action, node));
  return node;
}

// A tappable piece of the sentence. A real button can't wrap across lines.
function phrase(text, className, action) {
  const node = make("span", className, text);
  node.role = "button";
  node.tabIndex = 0;
  node.addEventListener("click", () => attempt(action));
  node.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" && event.key !== " ") return;
    event.preventDefault();
    attempt(action);
  });
  return node;
}

async function attempt(action, node) {
  if (node) node.disabled = true;
  try {
    await action();
  } catch (error) {
    note = error.message;
    mode = "plan";
    draw();
  } finally {
    if (node) node.disabled = false;
  }
}

// Talking to the server

async function call(path, options) {
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new Error("The connection dropped. Try again.");
  }
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : "That didn't work. Try again.");
  }
  return response;
}

const post = (path, body) =>
  call(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

async function show(response, aloud = true) {
  const before = plan?.say;
  arriving = aloud;
  plan = await response.json();
  mode = "plan";
  note = chosen = null;
  history.replaceState(null, "", `#${plan.id}`);
  if (test && !test.took && plan.skipped && plan.state !== "short") test.took = Math.round((Date.now() - test.began) / 1000);
  draw();
  arriving = false;
  if (aloud) scrollTo({ top: 0, behavior: "smooth" });
  if (aloud && plan.say !== before) speak();
}

const change = (body) => post(`/api/plans/${plan.id}`, body).then(show);

function think(words) {
  mode = "thinking";
  chosen = null;
  note = words;
  draw();
}

async function begin(body, type) {
  think("Copy that. Adding it up.");
  await show(await call(`/api/plans?tz=${encodeURIComponent(zone)}${after && !test ? `&after=${encodeURIComponent(after)}` : ""}`, {
    method: "POST", headers: { "Content-Type": type }, body,
  }));
}

async function answer(body, type) {
  think("Copy that.");
  await show(await call(`/api/plans/${plan.id}/answer`, {
    method: "POST", headers: { "Content-Type": type }, body,
  }));
}

async function turnAway(id, node) {
  const answer = post(`/api/plans/${plan.id}/turn-away`, { task: id });
  answer.catch(() => {});
  if (node && !calm.matches) {
    const flight = node.animate(
      [{ transform: "none" }, { transform: "translate(-3vw, 0) rotate(-1deg)", offset: 0.25 }, { transform: "translate(115vw, -22vh) rotate(11deg)" }],
      { duration: 620, easing: "cubic-bezier(.5, 0, .9, .6)", fill: "forwards" },
    );
    // A hidden tab pauses animations, and the job must go either way.
    await Promise.race([flight.finished, new Promise((done) => setTimeout(done, 900))]);
  }
  think("Turning it away.");
  await show(await answer);
}

// The 60 second test: a real plan, with its times set from the visitor's own clock.
async function takeTest() {
  radio.wake();
  test = { began: Date.now() };
  const stop = new Date(Math.ceil((Date.now() + 95 * 60000) / 60000) * 60000).toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });
  await begin(`Pay my taxes, that's 60 minutes. Call the dentist, 10 minutes. Send the report to my boss, 15 minutes. Fix the printer, 30 minutes. I stop at ${stop}.`, "text/plain");
}

// Spin the clock forward, then let the tower react to where that leaves the night.
async function skipAhead() {
  const from = plan.now + plan.skipped * 60;
  // Far enough that the job under way has run over and the rest no longer fit, whatever was turned away.
  const waiting = plan.tasks.filter((task) => task.status === "waiting").reduce((sum, task) => sum + task.minutes, 0);
  const ahead = Math.min(180, Math.max(1, Math.ceil((plan.stop - plan.now) / 60) - waiting + 5));
  const answer = post(`/api/plans/${plan.id}`, { skip: ahead });
  answer.catch(() => {});
  radio.stop();
  think(time(from));
  const began = performance.now();
  const length = calm.matches || document.hidden ? 0 : 1800;
  await new Promise((done) => {
    (function step() {
      const part = Math.min(1, (performance.now() - began) / (length || 1));
      $("tower").textContent = time(from + ahead * 60 * (1 - (1 - part) ** 2));
      if (part < 1 && !document.hidden) requestAnimationFrame(step);
      else done();
    })();
  });
  await show(await answer);
}

// Notifications

const canNotify = "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
const onPhoneFromApple = /iPhone|iPad/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
const notified = () => device && plan.devices.includes(device.toJSON().keys.p256dh.replace(/=+$/, ""));

const setNotify = async (on) =>
  show(await post(`/api/plans/${plan.id}/notify`, { ...device.toJSON(), on }), false);

async function notifyMe() {
  if (await Notification.requestPermission() !== "granted") {
    throw new Error("Your browser is blocking my notifications. Allow them for this site, then ask me again.");
  }
  await navigator.serviceWorker.register("/worker.js");
  const { key } = await (await call("/api/push-key")).json();
  const { pushManager } = await navigator.serviceWorker.ready;
  try {
    device = await pushManager.getSubscription() ?? await pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
  } catch {
    throw new Error("Your browser couldn't set up notifications. Open this night's link when you want to check.");
  }
  await setNotify(true);
}

function notifyLine() {
  if (plan.state !== "clear" || plan.skipped) return [];
  if (!canNotify) return onPhoneFromApple ? [line("Add me to your home screen and I can notify you when this breaks.")] : [];
  return [notified()
    ? line("I'll notify you when this breaks. ", phrase("Don't", "choice", () => setNotify(false)), ".")
    : line(phrase("Notify me", "choice", notifyMe), " when this breaks, even if I close the page.")];
}

// Sound

async function speak() {
  const parts = plan.say.includes(". ") ? [0, 1] : [0];
  pieces = parts.map((piece) =>
    call(`/api/plans/${plan.id}/speech?piece=${piece}`).then((response) => response.arrayBuffer()));
  pieces.forEach((piece) => piece.catch(() => {}));
  $("tower").classList.add("waiting");
  await replay();
}

async function replay() {
  try {
    const late = setTimeout(() => $("tower").classList.remove("waiting"), 6000);
    await radio.play(pieces, (index, delay, duration) => {
      if (!index) {
        clearTimeout(late);
        follow();
      }
      light(index, delay, duration);
    });
  } catch {
    // The words are already on screen, so a silent tower is not a failure.
    $("tower").classList.remove("waiting");
  }
}

// Light up the tower's words as they are spoken.
function light(piece, delay, duration) {
  const words = [...$("tower").children].filter((word) => word.dataset.piece === String(piece));
  const letters = words.reduce((sum, word) => sum + word.textContent.length, 0);
  let before = 0;
  for (const word of words) {
    setTimeout(() => word.classList.add("said"), (delay + (duration * before) / letters) * 1000);
    before += word.textContent.length;
  }
}

function setTower(text) {
  if ($("tower").textContent === text) return;
  const first = text.indexOf(". ");
  let at = 0;
  $("tower").classList.remove("waiting");
  $("tower").replaceChildren(...text.split(/(?<= )/).map((word) => {
    const node = make("span", "", word);
    node.dataset.piece = first >= 0 && at > first ? 1 : 0;
    at += word.length;
    return node;
  }));
}

function flood(level) {
  $("flood").style.transform = `scaleY(${level})`;
}

function follow() {
  if (recording) return;
  const level = radio.level();
  flood(level === null ? 0 : Math.min(1, level * 3));
  if (level !== null) requestAnimationFrame(follow);
}

async function listen(send, seconds) {
  await radio.wake();
  radio.stop();
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch {
    throw new Error(plan ? "I can't reach your microphone. Tap your answer instead." : "I can't reach your microphone. Allow it in the browser, or type to me instead.");
  }
  const recorder = new MediaRecorder(stream);
  const parts = [];
  recorder.addEventListener("dataavailable", (event) => parts.push(event.data));
  recorder.addEventListener("stop", () => {
    stream.getTracks().forEach((track) => track.stop());
    recording = null;
    flood(0);
    attempt(() => send(new Blob(parts, { type: recorder.mimeType }), recorder.mimeType));
  });
  recorder.start();
  recording = { recorder, ends: performance.now() + seconds * 1000 };
  mode = "listening";
  chosen = null;
  note = plan ? "Go ahead." : "Go ahead, I'm listening. Every job, how long it takes if you know, and when you stop.";
  draw();
  scrollTo(0, 0);

  const meter = radio.context.createAnalyser();
  meter.fftSize = 1024;
  radio.context.createMediaStreamSource(stream).connect(meter);
  const wave = new Float32Array(meter.fftSize);
  let height = 0;
  (function step() {
    if (!recording) return;
    const left = Math.ceil((recording.ends - performance.now()) / 1000);
    if (left <= 0) return recorder.stop();
    if (left <= 10 && !plan) $("bar").firstChild.textContent = `I'm done, ${left} seconds left`;
    meter.getFloatTimeDomainData(wave);
    const loud = Math.min(1, Math.sqrt(wave.reduce((sum, v) => sum + v * v, 0) / wave.length) * 6);
    height = Math.max(loud, height * 0.92);
    flood(height);
    requestAnimationFrame(step);
  })();
}

// Drawing

function time(epoch) {
  return new Date(epoch * 1000)
    .toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit", timeZone: plan?.tz ?? zone })
    .replace(/\s/, "\u00a0");
}

// A time from the plan, as the clock reads after any skipping ahead.
const clock = (epoch) => time(epoch + plan.skipped * 60).replace(":00", "");

const minutes = (n) => `${n}\u00a0minute${n === 1 ? "" : "s"}`;

// Walk through the jobs from now. Whatever finishes past its limit is late.
function lateOnes(order) {
  let at = plan.now;
  return new Set(order.filter((task) => {
    at += task.left * 60;
    const due = task.deadline && task.deadline > plan.now ? Math.min(task.deadline, plan.stop) : plan.stop;
    return plan.stop && at > due + 59;
  }));
}

function choose(id) {
  chosen = chosen === id ? null : id;
  draw();
}

function stopChoices() {
  const next = new Date((plan.now + plan.skipped * 60) * 1000);
  next.setMinutes(next.getMinutes() < 30 ? 60 : 120, 0, 0);
  const at = [0, 1, 2, 3].map((n) => next.getTime() / 1000 + n * 3600);
  const set = (epoch) => change({
    stop: new Date(epoch * 1000).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: plan.tz }),
  });
  const other = phrase("another time", "choice", () => {
    const input = make("input");
    input.type = "time";
    input.setAttribute("aria-label", "Another time to stop");
    const set = phrase("Set\u00a0it", "choice", () => change({ stop: input.value }));
    set.hidden = true;
    input.addEventListener("input", () => { set.hidden = !input.value; });
    other.replaceWith(input, " ", set);
    input.focus();
    fit();
  });
  return [...at.flatMap((epoch) => [phrase(time(epoch).replace(":00", ""), "choice", () => set(epoch)), ", "]), "or ", other, "."];
}

function line(...parts) {
  const node = make("div", "line");
  node.append(...parts);
  return node;
}

function drawJobs(order, late) {
  const lines = [];
  if (plan.state === "needs_stop" || chosen === "stop") lines.push(line(...stopChoices()));
  const last = plan.log.at(-1);
  if (last && order.length) {
    const why = last.ended ? "Your night was over" : `${last.over} had run over`;
    const lost = last.late.length ? `, so ${last.late.length === 1 ? last.late[0] : `${last.late.length} jobs`} ${last.ended ? "didn't land" : "won't fit"}. I wrote down a new time for you below` : "";
    lines.push(line(`I woke myself at ${clock(last.at)}. ${why}${lost}.`));
  }
  // While something has to go, the jobs that don't fit come straight after the question.
  const listed = plan.state === "short" ? [...order.filter((t) => late.has(t)), ...order.filter((t) => !late.has(t))] : order;
  for (const task of listed) {
    const now = task.status === "cleared" && plan.state === "clear";
    const kind = ["job", late.has(task) && "late", now && "now", chosen === task.id && "chosen"].filter(Boolean).join(" ");
    const due = task.deadline ? `, due ${clock(task.deadline)}` : "";
    const tail = late.has(task) ? ", won't fit" : "";
    const node = phrase("", kind, () => choose(task.id));
    node.append(make("u", "", task.title), `, ${task.guessed ? "about " : ""}${minutes(task.minutes)}${due}${tail}.`);
    const recall = task.last && task.last !== task.minutes
      ? [` Last time it took ${task.last}, `, phrase("use that", "choice", () => change({ task: task.id, minutes: task.last })), "."]
      : [];
    lines.push(line(node, ...recall));
  }
  if (order.length && plan.stop && chosen !== "stop") {
    lines.push(line("You stop at ", phrase(clock(plan.stop), "choice", () => choose("stop")), "."));
  }
  for (const task of plan.tasks) {
    if (task.status === "landed") lines.push(line(make("span", "gone", `${task.title}, landed ${clock(task.landed_at)}.`)));
    if (task.status !== "away") continue;
    const parts = [make("span", "gone", `${task.title}, turned away.`)];
    if (task.message) {
      const copy = phrase("Copy the message", "choice", async () => {
        try {
          await navigator.clipboard.writeText(task.message);
          copy.textContent = "Copied";
        } catch {
          $("away").scrollIntoView();
        }
      });
      parts.push(" ", copy, ".");
    }
    lines.push(line(...parts));
  }
  lines.push(...notifyLine());
  if (order.length && !test) {
    const link = phrase("Copy this night's link", "choice", async () => {
      await navigator.clipboard.writeText(location.href);
      link.textContent = "Copied";
    });
    lines.push(line(link, " to come back to it."));
  }
  lines.forEach((node, i) => node.style.setProperty("--i", i));
  $("jobs").replaceChildren(...lines);
}

function drawAway() {
  const gone = plan?.tasks.filter((task) => task.status === "away") ?? [];
  const moved = plan?.tasks.filter((task) => task.proposal && ["waiting", "cleared"].includes(task.status)) ?? [];
  $("away").hidden = !(gone.length + moved.length) || mode !== "plan";
  $("away").replaceChildren(...[...moved, ...gone].map((task) => {
    const box = make("div");
    const open = moved.includes(task);
    const message = open ? task.proposal.message : task.message;
    const when = task.proposal ? `tomorrow at ${clock(task.proposal.at)}` : "";
    const back = open
      ? button("Move it", "", () => turnAway(task.id))
      : button("Bring it back", "", () => change({ task: task.id, back: true }));
    const title = open ? `${task.title}, not landed. Move it to ${when}?` : `${task.title}, turned away${when && ` until ${when}`}.`;
    if (!message) {
      box.append(make("h2", "", `${title} Nobody is waiting for it.`), back);
      return box;
    }
    const text = make("textarea");
    text.value = message;
    text.setAttribute("aria-label", `Message about: ${task.title}`);
    const copy = button("Copy it", "", async () => {
      try {
        await navigator.clipboard.writeText(text.value);
        copy.textContent = "Copied";
      } catch {
        text.select();
      }
    });
    box.append(make("h2", "", `${title} Send this to whoever is waiting.`), text, copy, back);
    return box;
  }));
}

function minutesControl(task) {
  const box = make("div", "minutes");
  const input = make("input");
  input.type = "number";
  input.min = 1;
  input.max = 600;
  input.value = task.minutes;
  input.setAttribute("aria-label", `Minutes for ${task.title}`);
  const set = (value) => change({ task: task.id, minutes: Math.min(600, Math.max(1, value)) });
  input.addEventListener("change", () => {
    if (input.value && input.reportValidity()) attempt(() => set(Math.round(Number(input.value))));
  });
  // Step in the field first, so several taps count as one change.
  let waiting;
  const step = (sign, by, name) => {
    const node = make("button", "", sign);
    node.type = "button";
    node.setAttribute("aria-label", name);
    node.addEventListener("click", () => {
      const from = Number(input.value) || 0;
      input.value = Math.min(600, Math.max(1, from + (by < 0 && from <= 5 ? -1 : by)));
      clearTimeout(waiting);
      waiting = setTimeout(() => { if (box.isConnected) attempt(() => set(Number(input.value))); }, 900);
    });
    return node;
  };
  box.append(input, make("span", "", "min"), step("\u2212", -5, "Less time"), step("+", 5, "More time"));
  return box;
}

function controls() {
  if (mode === "listening") return [button("I'm done", "main", () => recording?.recorder.stop())];
  if (mode === "thinking") return [];
  if (mode === "typing") {
    return [
      button("Send it", "main", async () => {
        const words = $("typed").value.trim();
        if (!words) return $("typed").focus();
        radio.wake();
        await begin(words, "text/plain");
      }),
      button("Talk instead", "side", () => listen(begin, 30)),
    ];
  }
  if (!plan || plan.state === "empty") {
    return [
      ...(after ? [] : [button("Take the 60 second test", "main", takeTest)]),
      button("Talk to the tower", after ? "main" : "side", () => listen(begin, 30)),
      button("Type it", "side", () => {
        mode = "typing";
        draw();
        scrollTo(0, 0);
        $("typed").focus();
      }),
    ];
  }
  const task = plan.tasks.find((t) => t.id === chosen);
  if (task) {
    return [
      minutesControl(task),
      button("Turn it away", "main", () => turnAway(task.id, document.querySelector(".chosen")?.parentNode)),
      button("Never mind", "side", () => choose(task.id)),
    ];
  }
  if (plan.state === "needs_stop") return [button("Say when", "main", () => listen(answer, 10))];
  if (test?.took) return [button(`You did it in ${test.took} seconds. Now try your own night`, "main", startAgain)];
  const running = plan.tasks.find((t) => t.status === "cleared");
  const land = (text, kind) => button(text, kind, () => change({ task: running.id, landed: true }));
  if (plan.state === "short") {
    return [
      button("Say which one, or tap it", "main", () => listen(answer, 10)),
      ...(running ? [land(`${running.title} is done`, "side wide")] : []),
    ];
  }
  if (plan.state === "clear") {
    if (test && !plan.skipped) return [button("Skip ahead to see it go wrong", "main", skipAhead)];
    return [land("It's done, bring in the next", "main")];
  }
  return [button("Start a new night", "main", startAgain)];
}

function draw() {
  const live = plan && plan.state !== "empty";
  document.body.dataset.state = mode === "listening" || mode === "thinking" ? mode : live ? plan.state : "idle";
  document.body.classList.toggle("typing", mode === "typing");
  $("typed").hidden = mode !== "typing";
  setTower(note ?? plan?.say ?? GREETING);
  $("steps").hidden = document.body.dataset.state !== "idle" || mode === "typing";
  $("clock").hidden = mode === "thinking";
  $("clock").textContent = time((plan?.now ?? Date.now() / 1000) + (plan?.skipped ?? 0) * 60);
  document.title = live && plan.state === "short" ? "The tower needs you" : "Squawk";

  if (live && mode === "plan") {
    const tasks = Object.fromEntries(plan.tasks.map((task) => [task.id, task]));
    const order = plan.order.map((id) => tasks[id]);
    drawJobs(order, lateOnes(order));
  } else $("jobs").replaceChildren();

  drawAway();
  $("bar").replaceChildren(...controls());
  $("kept").textContent = plan?.kept || after ? "your plans are kept so I can learn how long things take you" : "your plan is deleted after a day";
  $("again").hidden = !live || plan.state === "done" || mode !== "plan";
  // Measure the words where they will rest, then let them fly in.
  $("jobs").classList.remove("arriving");
  fit();
  $("jobs").classList.toggle("arriving", arriving);
  document.querySelector('meta[name="theme-color"]').content =
    getComputedStyle(document.body).getPropertyValue("--page").trim();
}

// The words are as big as the screen allows.
function fit() {
  const root = document.documentElement;
  const room = innerHeight - $("words").getBoundingClientRect().top - scrollY - $("bar").offsetHeight - 24;
  const largest = Math.min(innerWidth * 0.15, 128);
  const smallest = Math.max(30, Math.min(innerWidth * 0.036, 46));
  let size = largest;
  root.style.setProperty("--size", `${size}px`);
  while (size > smallest && ($("words").offsetHeight > room || $("words").scrollWidth > $("words").clientWidth)) {
    size -= 2;
    root.style.setProperty("--size", `${size}px`);
  }
}

// Page controls

function startAgain() {
  history.replaceState(null, "", plan?.kept ? `/#next-${plan.id}` : "/");
  location.reload();
}

$("again").addEventListener("click", startAgain);

$("sound").addEventListener("click", () => {
  const on = radio.toggle();
  $("sound").textContent = on ? "Turn radio off" : "Turn radio on";
  if (pieces) replay();
});

$("typed").addEventListener("input", fit);
addEventListener("resize", fit);
document.fonts.ready.then(fit);

// Time passes while the page is open, even in a background tab, so ask again every minute and
// speak up when the plan stops working. Not while someone is in the middle of something.
async function refresh() {
  if (!plan || mode !== "plan" || chosen || note) return;
  if (!["short", "clear"].includes(plan.state) || document.activeElement?.matches("input, textarea")) return;
  const before = plan.state;
  try {
    const response = await call(`/api/plans/${plan.id}`);
    if (mode !== "plan" || chosen) return;
    await show(response, false);
    if (plan.state !== before) speak();
  } catch {
    // The next tick will try again.
  }
}
setInterval(refresh, 60000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });

draw();
if (canNotify) {
  navigator.serviceWorker.getRegistration().then((worker) => worker?.pushManager.getSubscription()).then((found) => {
    device = found ?? null;
    if (device && plan && mode === "plan") draw();
  }).catch(() => {});
}
if (location.hash.length > 10 && !after) {
  call(`/api/plans/${encodeURIComponent(location.hash.slice(1))}`)
    .then((response) => show(response, false))
    .catch(() => history.replaceState(null, "", "/"));
}

// When the tower last woke by itself. Shown only if it really has.
call("/api/wakes").then((response) => response.json()).then(({ count, last, owner }) => {
  if (owner.jobs) {
    $("owner").textContent = `I remember how long things really take. I've timed ${owner.jobs === 1 ? "1 job" : `${owner.jobs} jobs`} for ${owner.name}. The plan said ${minutes(owner.said)}, and it took ${owner.took}. Next time the same job comes up, I say so.`;
    $("owner").hidden = false;
  }
  if (!count) return;
  const when = new Date(last * 1000).toLocaleString("en-US", { month: "long", day: "numeric", hour: "numeric", minute: "2-digit" });
  $("woke").textContent = `Close the page and I go to sleep. When your plan breaks or your night ends, I wake myself up and write down what to move. Ask me to notify you, or open the same link to see it. I've done that ${count === 1 ? "once" : `${count} times`}, last on ${when}.`;
  $("woke").hidden = false;
}).catch(() => {});
