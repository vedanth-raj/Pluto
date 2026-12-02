// Pluto website. Smooth by design: only transform/opacity animate, canvas work is tiny, everything pauses off-screen.
(() => {
  const DOWNLOAD = "https://github.com/vedanth-raj/Pluto/releases/latest/download/PlutoSetup.exe";
  const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;

  // Download buttons: the one-file installer (Chrome saves PlutoSetup.exe; double-click it to set everything up)
  document.querySelectorAll("[data-download]").forEach(a => { a.href = DOWNLOAD; a.setAttribute("download", "PlutoSetup.exe"); });
  if (!/Windows/i.test(navigator.userAgent)) {
    const n = document.getElementById("osnote");
    if (n) n.textContent = "Pluto is for Windows 10 & 11 PCs. Open this page on your Windows laptop to install it.";
  }

  // Nav gets a firmer glass once you scroll
  const nav = document.getElementById("nav");
  const onScroll = () => nav.classList.toggle("scrolled", scrollY > 8);
  addEventListener("scroll", onScroll, { passive: true }); onScroll();

  // Reveal on scroll (?static shows everything at once, for screenshots)
  if (/[?&]static\b/.test(location.search)) {
    document.querySelectorAll(".reveal").forEach(el => el.classList.add("in"));
  } else {
    const io = new IntersectionObserver(es => es.forEach(e => { if (e.isIntersecting) { e.target.classList.add("in"); io.unobserve(e.target); } }),
      { threshold: 0.08, rootMargin: "0px 0px -4% 0px" });
    document.querySelectorAll(".reveal").forEach(el => io.observe(el));
  }

  // The laptop: opens up as you scroll, follows the mouse a little
  const device = document.getElementById("device"), stage = document.getElementById("stage");
  let tilt = 12, yaw = 0, mouse = 0;
  const place = () => {
    const r = stage.getBoundingClientRect(), vh = innerHeight;
    const p = Math.min(1, Math.max(0, (vh - r.top) / (vh * 0.9)));
    tilt = 14 * (1 - p);
    device.style.setProperty("--tilt", (tilt + mouse * -2).toFixed(2));
    device.style.setProperty("--yaw", yaw.toFixed(2));
  };
  if (!reduced) {
    addEventListener("scroll", place, { passive: true });
    stage.addEventListener("pointermove", e => {
      const r = stage.getBoundingClientRect();
      yaw = ((e.clientX - r.left) / r.width - 0.5) * 6;
      mouse = ((e.clientY - r.top) / r.height - 0.5);
      place();
    });
    stage.addEventListener("pointerleave", () => { yaw = 0; mouse = 0; place(); });
  }
  place();

  // Pluto's glow on the laptop screen: its real colours flowing along the top and bottom, waving with the "voice"
  const PAL = [[66, 133, 244], [155, 114, 203], [217, 101, 112], [255, 166, 70], [90, 200, 250], [66, 133, 244]];
  const pal = u => { u = ((u % 1) + 1) % 1 * (PAL.length - 1); const i = Math.floor(u), f = u - i, a = PAL[i], b = PAL[Math.min(i + 1, PAL.length - 1)];
    return [a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, a[2] + (b[2] - a[2]) * f]; };
  const cv = document.getElementById("glow"), ctx = cv.getContext("2d");
  let W = 0, H = 0, visible = true, t0 = performance.now();
  const size = () => { const r = cv.getBoundingClientRect(), d = Math.min(devicePixelRatio || 1, 2); W = cv.width = Math.round(r.width * d); H = cv.height = Math.round(r.height * d); };
  new ResizeObserver(size).observe(cv); size();
  new IntersectionObserver(es => { visible = es[0].isIntersecting; }).observe(cv);
  const frame = now => {
    requestAnimationFrame(frame);
    if (!visible || !W) return;
    const t = (now - t0) / 1000;
    ctx.clearRect(0, 0, W, H);
    const voice = 0.35 + 0.35 * Math.max(0, Math.sin(t * 2.1) * Math.sin(t * 0.7 + 1)) + 0.12 * Math.sin(t * 7.3);  // talking rhythm
    const reach = H * 0.11, N = 90;
    const waveAt = xn => Math.max(0.2, 1 + voice * (0.6 * Math.sin(2 * Math.PI * (xn * 1.6 - t * 0.9)) + 0.4 * Math.sin(2 * Math.PI * (xn * 3.1 + t * 1.3))));
    ctx.save();
    ctx.filter = `blur(${Math.round(H * 0.018)}px)`;  // soft, like light rather than paint
    for (const top of [true, false]) {
      const colours = ctx.createLinearGradient(0, 0, W, 0);  // Pluto's colours flowing along the edge
      for (let k = 0; k <= 8; k++) {
        const [r, g, b] = pal(k / 16 + (top ? 0 : 0.5) + t * 0.08);
        colours.addColorStop(k / 8, `rgb(${r | 0},${g | 0},${b | 0})`);
      }
      ctx.beginPath();
      ctx.moveTo(-20, top ? -20 : H + 20);
      for (let i = 0; i <= N; i++) {
        const xn = i / N, h = reach * Math.min(1.7, waveAt(xn + (top ? 0 : 0.37)));
        ctx.lineTo(xn * W, top ? h : H - h);
      }
      ctx.lineTo(W + 20, top ? -20 : H + 20);
      ctx.closePath();
      ctx.globalAlpha = 0.55;
      ctx.fillStyle = colours;
      ctx.fill();
    }
    ctx.restore();
    // fade towards the middle of the screen, strongest right at the edges
    ctx.save();
    ctx.globalCompositeOperation = "destination-in";
    const fade = ctx.createLinearGradient(0, 0, 0, H);
    fade.addColorStop(0, "rgba(0,0,0,1)"); fade.addColorStop(0.2, "rgba(0,0,0,0.25)"); fade.addColorStop(0.32, "rgba(0,0,0,0)");
    fade.addColorStop(0.68, "rgba(0,0,0,0)"); fade.addColorStop(0.8, "rgba(0,0,0,0.25)"); fade.addColorStop(1, "rgba(0,0,0,1)");
    ctx.fillStyle = fade;
    ctx.fillRect(0, 0, W, H);
    ctx.restore();
  };
  if (!reduced) requestAnimationFrame(frame);

  // "Ask Pluto" bar: typing what people say
  const SAYS = ["Open WhatsApp", "Open the Design team group", "What's on my screen?", "Build me a habit tracker", "Check my latest emails", "Turn on Bluetooth"];
  const typed = document.getElementById("typed");
  if (!reduced && typed) {
    let i = 0;
    const type = async () => {
      const s = SAYS[i++ % SAYS.length];
      for (let k = typed.textContent.length; k >= 0; k--) { typed.textContent = typed.textContent.slice(0, k); await new Promise(r => setTimeout(r, 22)); }
      for (let k = 1; k <= s.length; k++) { typed.textContent = s.slice(0, k); await new Promise(r => setTimeout(r, 55 + Math.random() * 45)); }
      setTimeout(type, 2200);
    };
    setTimeout(type, 1800);
  }

  // Builder card: code writing itself
  const code = document.getElementById("code");
  const SRC = [['<span class="k">&lt;section</span> <span class="t">class</span>=<span class="s">"habits"</span><span class="k">&gt;</span>'],
    ['  <span class="k">&lt;h1&gt;</span>Today<span class="k">&lt;/h1&gt;</span>'],
    ['  <span class="k">&lt;ul</span> <span class="t">id</span>=<span class="s">"list"</span><span class="k">&gt;&lt;/ul&gt;</span>'],
    ['  <span class="k">&lt;canvas</span> <span class="t">id</span>=<span class="s">"week"</span><span class="k">&gt;&lt;/canvas&gt;</span>'],
    ['<span class="k">&lt;/section&gt;</span>'],
    ['<span class="k">&lt;script&gt;</span> renderWeek(<span class="s">"week"</span>) <span class="k">&lt;/script&gt;</span>']];
  if (code) {
    let shown = 0;
    const tick = () => { shown = (shown % (SRC.length + 3)) + 1; code.innerHTML = SRC.slice(0, Math.min(shown, SRC.length)).map(l => l[0]).join("\n"); };
    tick();
    if (!reduced) setInterval(tick, 900);
  }

  // Cards: a soft light follows the pointer
  document.querySelectorAll(".card").forEach(c => c.addEventListener("pointermove", e => {
    const r = c.getBoundingClientRect();
    c.style.setProperty("--mx", (e.clientX - r.left) + "px"); c.style.setProperty("--my", (e.clientY - r.top) + "px");
  }));

  // Pluto Control screenshots: smooth cross-fade between views
  const tabs = document.querySelectorAll(".tab"), imgs = document.querySelectorAll(".shots img");
  tabs.forEach(b => b.addEventListener("click", () => {
    tabs.forEach(x => { x.classList.toggle("on", x === b); x.setAttribute("aria-selected", x === b); });
    imgs.forEach(im => im.classList.toggle("on", im.dataset.name === b.dataset.shot));
  }));

  // FAQ: smooth open and close
  document.querySelectorAll("details").forEach(d => {
    const s = d.querySelector("summary"), body = d.querySelector("div");
    s.addEventListener("click", e => {
      if (reduced) return;
      e.preventDefault();
      if (d.open) {
        body.style.height = body.scrollHeight + "px";
        requestAnimationFrame(() => { body.style.height = "0px"; });
        body.addEventListener("transitionend", () => { d.open = false; body.style.height = ""; }, { once: true });
      } else {
        d.open = true;
        body.style.height = "0px";
        requestAnimationFrame(() => { body.style.height = body.scrollHeight + "px"; });
        body.addEventListener("transitionend", () => { body.style.height = ""; }, { once: true });
      }
    });
  });
})();
