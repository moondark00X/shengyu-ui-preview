(() => {
  "use strict";

  const page = document.body.dataset.page;
  if (!["discover", "recommendations", "ratings", "analytics", "preferences", "auth"].includes(page)) return;

  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const precisePointer = window.matchMedia("(hover: hover) and (pointer: fine)");
  const hero = document.querySelector("[data-discovery-hero]");
  const fields = [];
  let animationFrame = 0;
  let lastPaint = 0;

  function randomAt(index, salt = 0) {
    const value = Math.sin(index * 127.1 + salt * 311.7) * 43758.5453;
    return value - Math.floor(value);
  }

  function makeField(canvas, type) {
    if (!canvas) return;
    const context = canvas.getContext("2d");
    if (!context) return;
    const field = {
      canvas,
      context,
      type,
      width: 0,
      height: 0,
      ratio: 1,
      visible: true,
      pointerX: 0,
      pointerY: 0,
      targetX: 0,
      targetY: 0,
    };

    const resize = () => {
      const bounds = canvas.getBoundingClientRect();
      if (!bounds.width || !bounds.height) return;
      field.width = bounds.width;
      field.height = bounds.height;
      field.ratio = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.round(bounds.width * field.ratio);
      canvas.height = Math.round(bounds.height * field.ratio);
      drawField(field, performance.now());
    };

    if ("ResizeObserver" in window) new ResizeObserver(resize).observe(canvas);
    else window.addEventListener("resize", resize, { passive: true });

    if ("IntersectionObserver" in window) {
      new IntersectionObserver(([entry]) => {
        field.visible = entry.isIntersecting;
      }, { rootMargin: "120px" }).observe(canvas);
    }

    fields.push(field);
    resize();
  }

  function drawHero(field, time) {
    const { context, width, height, ratio } = field;
    if (!width || !height) return;
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    context.clearRect(0, 0, width, height);

    field.pointerX += (field.targetX - field.pointerX) * .035;
    field.pointerY += (field.targetY - field.pointerY) * .035;

    const mobile = width < 650;
    const centerX = width * (mobile ? .53 : .735) + field.pointerX * 20;
    const centerY = height * (mobile ? .76 : .46) + field.pointerY * 16;
    const base = Math.min(width, height) * (mobile ? .14 : .17);
    const t = time * .00022;

    const halo = context.createRadialGradient(centerX, centerY, 0, centerX, centerY, base * 2.7);
    halo.addColorStop(0, "rgba(133, 190, 170, .055)");
    halo.addColorStop(.5, "rgba(95, 121, 145, .025)");
    halo.addColorStop(1, "rgba(5, 10, 12, 0)");
    context.fillStyle = halo;
    context.fillRect(0, 0, width, height);

    context.save();
    context.globalCompositeOperation = "lighter";
    for (let ring = 0; ring < 10; ring += 1) {
      const radius = base + ring * Math.max(13, base * .095);
      const flatten = .53 + ring * .018;
      const rotation = -.34 + ring * .035 + field.pointerX * .035;
      const gradient = context.createLinearGradient(centerX - radius, centerY, centerX + radius, centerY);
      gradient.addColorStop(0, "rgba(116, 151, 158, .015)");
      gradient.addColorStop(.35, `rgba(167, 216, 197, ${.065 + (ring % 3) * .018})`);
      gradient.addColorStop(.65, `rgba(207, 195, 163, ${.035 + (ring % 2) * .025})`);
      gradient.addColorStop(1, "rgba(126, 186, 165, .015)");
      context.strokeStyle = gradient;
      context.lineWidth = ring === 3 || ring === 7 ? .9 : .55;
      context.beginPath();
      for (let point = 0; point <= 220; point += 1) {
        const angle = point / 220 * Math.PI * 2;
        const wave = Math.sin(angle * (3 + ring % 4) + t * (ring % 2 ? 1 : -1)) * (2.2 + ring * .35)
          + Math.cos(angle * 7 - t * 1.4) * 1.2;
        const pulse = 1 + Math.sin(t * 1.7 + ring) * .007;
        const localX = Math.cos(angle) * (radius + wave) * pulse;
        const localY = Math.sin(angle) * (radius * flatten + wave) * pulse;
        const x = centerX + localX * Math.cos(rotation) - localY * Math.sin(rotation);
        const y = centerY + localX * Math.sin(rotation) + localY * Math.cos(rotation);
        if (point === 0) context.moveTo(x, y);
        else context.lineTo(x, y);
      }
      context.closePath();
      context.stroke();
    }

    for (let strand = 0; strand < 3; strand += 1) {
      context.beginPath();
      for (let point = 0; point <= 150; point += 1) {
        const progress = point / 150;
        const x = width * (.05 + progress * .9);
        const envelope = Math.sin(progress * Math.PI);
        const y = height * (.82 + strand * .018)
          + Math.sin(progress * 30 + t * 3 + strand) * 7 * envelope
          + Math.sin(progress * 9 - t) * 11 * envelope;
        if (point === 0) context.moveTo(x, y);
        else context.lineTo(x, y);
      }
      context.strokeStyle = `rgba(157, 206, 188, ${.035 + strand * .012})`;
      context.lineWidth = .6;
      context.stroke();
    }

    for (let index = 0; index < 74; index += 1) {
      const angle = randomAt(index, 1) * Math.PI * 2 + t * (.025 + randomAt(index, 2) * .045);
      const distance = base * (.7 + randomAt(index, 3) * 2.15);
      const x = centerX + Math.cos(angle) * distance;
      const y = centerY + Math.sin(angle) * distance * (.4 + randomAt(index, 4) * .35);
      const size = .35 + randomAt(index, 5) * 1.05;
      const alpha = .07 + (Math.sin(t * 2 + index) + 1) * .045;
      context.fillStyle = index % 9 === 0 ? `rgba(216, 198, 159, ${alpha})` : `rgba(172, 222, 202, ${alpha})`;
      context.beginPath();
      context.arc(x, y, size, 0, Math.PI * 2);
      context.fill();
    }
    context.restore();
  }

  function drawSpectrum(field, time) {
    const { context, width, height, ratio } = field;
    if (!width || !height) return;
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    context.clearRect(0, 0, width, height);
    const bars = Math.max(28, Math.floor(width / 4));
    const step = width / bars;
    const t = time * .001;
    for (let index = 0; index < bars; index += 1) {
      const position = index / (bars - 1);
      const envelope = Math.pow(Math.sin(position * Math.PI), .65);
      const amplitude = (.12 + Math.abs(Math.sin(index * .61 + t * 1.7)) * .36 + Math.abs(Math.sin(index * .17 - t)) * .32) * envelope;
      const barHeight = Math.max(1, amplitude * height);
      const gradient = context.createLinearGradient(0, height / 2 - barHeight / 2, 0, height / 2 + barHeight / 2);
      gradient.addColorStop(0, "rgba(196, 224, 213, .08)");
      gradient.addColorStop(.5, index % 7 === 0 ? "rgba(215, 196, 157, .7)" : "rgba(167, 224, 201, .6)");
      gradient.addColorStop(1, "rgba(196, 224, 213, .08)");
      context.fillStyle = gradient;
      context.fillRect(index * step, (height - barHeight) / 2, .65, barHeight);
    }
  }

  function drawField(field, time) {
    if (field.type === "hero") drawHero(field, time);
    else drawSpectrum(field, time);
  }

  function animate(time) {
    if (time - lastPaint > 32 && !document.hidden) {
      for (const field of fields) {
        if (field.visible) drawField(field, time);
      }
      lastPaint = time;
    }
    animationFrame = requestAnimationFrame(animate);
  }

  function syncAnimation() {
    cancelAnimationFrame(animationFrame);
    if (reducedMotion.matches) {
      for (const field of fields) drawField(field, 1200);
    } else {
      animationFrame = requestAnimationFrame(animate);
    }
  }

  makeField(document.querySelector("#sound-sculpture"), "hero");
  makeField(document.querySelector("#ambient-spectrum"), "spectrum");
  syncAnimation();
  reducedMotion.addEventListener("change", syncAnimation);

  if (hero && !reducedMotion.matches && precisePointer.matches) {
    const field = fields.find((item) => item.type === "hero");
    hero.addEventListener("pointermove", (event) => {
      if (!field) return;
      const bounds = hero.getBoundingClientRect();
      field.targetX = (event.clientX - bounds.left) / bounds.width - .5;
      field.targetY = (event.clientY - bounds.top) / bounds.height - .5;
    }, { passive: true });
    hero.addEventListener("pointerleave", () => {
      if (!field) return;
      field.targetX = 0;
      field.targetY = 0;
    });
  }

  if (hero) {
    let scrollFrame = 0;
    const updateDepth = () => {
      scrollFrame = 0;
      if (reducedMotion.matches || hero.hidden) {
        hero.style.removeProperty("--hero-copy-y");
        hero.style.removeProperty("--hero-art-y");
        hero.style.removeProperty("--hero-opacity");
        return;
      }
      const distance = Math.min(Math.max(window.scrollY, 0), hero.offsetHeight);
      const progress = distance / Math.max(hero.offsetHeight, 1);
      hero.style.setProperty("--hero-copy-y", `${progress * 90}px`);
      hero.style.setProperty("--hero-art-y", `${progress * -55}px`);
      hero.style.setProperty("--hero-opacity", String(1 - progress * .72));
    };
    const requestDepth = () => {
      if (!scrollFrame) scrollFrame = requestAnimationFrame(updateDepth);
    };
    window.addEventListener("scroll", requestDepth, { passive: true });
    window.addEventListener("resize", requestDepth, { passive: true });
    updateDepth();
  }

  const dock = document.querySelector(".navigation");
  if (dock && precisePointer.matches) {
    dock.addEventListener("pointermove", (event) => {
      if (reducedMotion.matches) return;
      for (const link of dock.querySelectorAll("a")) {
        const bounds = link.getBoundingClientRect();
        const x = event.clientX - (bounds.left + bounds.width / 2);
        const y = event.clientY - (bounds.top + bounds.height / 2);
        const proximity = Math.max(0, 1 - Math.hypot(x, y) / 130);
        link.style.setProperty("--dock-x", `${x * proximity * .055}px`);
        link.style.setProperty("--dock-y", `${y * proximity * .1}px`);
      }
    }, { passive: true });
    dock.addEventListener("pointerleave", () => {
      for (const link of dock.querySelectorAll("a")) {
        link.style.removeProperty("--dock-x");
        link.style.removeProperty("--dock-y");
      }
    });
  }

  document.addEventListener("pointerover", (event) => {
    if (reducedMotion.matches || event.pointerType !== "mouse") return;
    const card = event.target instanceof Element ? event.target.closest(".playlist-card, .recommendation-row, .rating-list li, .dashboard-stats > div, .chart-panel") : null;
    if (!card || (event.relatedTarget instanceof Node && card.contains(event.relatedTarget))) return;
    const bounds = card.getBoundingClientRect();
    const ripple = document.createElement("span");
    ripple.className = "sound-ripple";
    ripple.style.left = `${event.clientX - bounds.left}px`;
    ripple.style.top = `${event.clientY - bounds.top}px`;
    card.append(ripple);
    ripple.addEventListener("animationend", () => ripple.remove(), { once: true });
    window.setTimeout(() => ripple.remove(), 1100);
  }, { passive: true });

  if (page === "recommendations" && precisePointer.matches) {
    document.addEventListener("pointermove", (event) => {
      if (reducedMotion.matches) return;
      const card = event.target instanceof Element ? event.target.closest(".recommendation-row") : null;
      if (!card) return;
      const bounds = card.getBoundingClientRect();
      const x = (event.clientX - bounds.left) / bounds.width;
      const y = (event.clientY - bounds.top) / bounds.height;
      card.style.setProperty("--card-rx", `${(.5 - y) * 3.5}deg`);
      card.style.setProperty("--card-ry", `${(x - .5) * 3.5}deg`);
      card.style.setProperty("--shine-x", `${x * 100}%`);
      card.style.setProperty("--shine-y", `${y * 100}%`);
    }, { passive: true });
    document.addEventListener("pointerout", (event) => {
      const card = event.target instanceof Element ? event.target.closest(".recommendation-row") : null;
      if (!card || (event.relatedTarget instanceof Node && card.contains(event.relatedTarget))) return;
      for (const property of ["--card-rx", "--card-ry", "--shine-x", "--shine-y"]) card.style.removeProperty(property);
    }, { passive: true });
  }
})();
